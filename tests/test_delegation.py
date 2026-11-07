"""위임 사슬 간선과 그래프 전파 (계획서 §4.4 경로 ②, DEVLOG #018).

측정 결과와 설계 결정은 DEVLOG #018. 여기서는 그 결론이 깨지지 않게 고정한다.
간선 적재는 법제처 API가 필요하므로, DB에 간선이 없으면 건너뛴다:
    python -m kic_agent.link.delegation
"""
import json

import pytest

from kic_agent import config
from kic_agent.link import delegation
from kic_agent.store import db


@pytest.fixture(scope='module')
def conn():
    if not config.DB_PATH.exists():
        pytest.skip('data/kic.db 없음')
    c = db.connect()
    if c.execute('SELECT count(*) FROM law_edges').fetchone()[0] == 0:
        c.close()
        pytest.skip('law_edges 비어 있음 (python -m kic_agent.link.delegation)')
    yield c
    c.close()


def test_parse_edges_direction():
    """`조정보`·`조항호목`이 출처, `위임법령조문번호`가 대상이다 (#009·#018에서 확인).

    한국투자공사법 제10조(운영위원회의 구성) 제2항제1호가 '대통령령으로 정하는'으로
    시행령 제2조에 위임하는 예를 그대로 넣었다.
    """
    data = {'lsDelegated': {'법령': {'위임조문정보': [{
        '조정보': {'조문번호': '10', '조문제목': '운영위원회의 구성'},
        '위임정보': {'위임구분': '시행령', '위임법령제목': '한국투자공사법 시행령',
                   '위임법령일련번호': '280917',
                   '위임법령조문정보': {'라인텍스트': '대통령령으로 정하는',
                                  '위임법령조문번호': '2', '조항호목': '제10조제2항제1호',
                                  '링크텍스트': '대통령령',
                                  '위임법령조문제목': '운영위원회의 위원이 되는 위탁기관의 범위 등'}}}]}}}
    edges = delegation.parse_edges(data, '009920', '한국투자공사법')
    assert len(edges) == 1
    e = edges[0]
    assert (e.src_jo, e.src_hang, e.src_ho) == (10, 2, 1)      # 출처
    assert e.dst_jo == 2 and e.dst_name == '한국투자공사법 시행령'   # 대상
    assert e.kind == '시행령' and e.dst_kind == 'law'


def test_parse_edges_handles_list_fields():
    """참조가 여러 개면 제목·일련번호·위임구분도 리스트로 온다 (#018에서 TypeError)."""
    data = {'lsDelegated': {'법령': {'위임조문정보': [{
        '조정보': {'조문번호': '2', '조문제목': '정의'},
        '위임정보': {'위임구분': ['인용법령', '인용법령'],
                   '위임법령제목': ['기금관리기본법', '국가재정법'],
                   '위임법령일련번호': ['72647', '1'],
                   '위임법령조문정보': [
                       {'라인텍스트': '「기금관리기본법」', '위임법령조문번호': '0',
                        '조항호목': '제2조', '링크텍스트': '「기금관리기본법」'},
                       {'라인텍스트': '「국가재정법」', '위임법령조문번호': '0',
                        '조항호목': '제2조', '링크텍스트': '「국가재정법」'}]}}]}}}
    edges = delegation.parse_edges(data, '009920', '한국투자공사법')
    assert [e.dst_name for e in edges] == ['기금관리기본법', '국가재정법']
    assert all(e.dst_jo is None for e in edges), '조문번호 0 = 법 전체 인용 -> None'


def test_edges_loaded(conn):
    total = conn.execute('SELECT count(*) FROM law_edges').fetchone()[0]
    assert total > 10000, total
    kinds = {r[0] for r in conn.execute('SELECT DISTINCT kind FROM law_edges')}
    assert {'인용법령', '시행령', '위임규정'} <= kinds, kinds


def test_propagation_is_delegation_only(conn):
    """'인용법령' 간선으로는 전파하지 않는다.

    전파하면 뜻이 안 맞는 경로가 나왔다(#018): 공무원보수규정 변경 → 국가공무원법 제47조
    → 공직자의 이해충돌 방지법 제2조. 뒤 칸은 '인용'이라 번지지 않는다.
    """
    assert '인용법령' not in delegation.DELEGATION_KINDS
    for _, _, route in delegation.propagate(conn, '002298', 5, hops=2):
        assert all(h.via_kind in delegation.DELEGATION_KINDS for h in route), route


def test_no_self_loop_hops(conn):
    """같은 법 같은 조문으로 가는 간선은 전파에 쓰지 않는다 (1홉 헛경로, #018)."""
    for law_id, jo in (('014082', 2), ('009920', 26)):
        for reached_law, reached_jo, route in delegation.propagate(conn, law_id, jo):
            assert (reached_law, reached_jo) != (law_id, jo)


def test_indirect_coverage_is_additive(conn):
    """위임 사슬이 **직접 연결로는 안 잡히는** KIC 조문을 잡는다.

    한국투자공사법 시행령 제4조(전문가 위촉 등)는 공사법 제12조가 위임한 조문이다.
    위탁자산 평가세칙 제8조은 공사법 제12조를 인용하지만 시행령 제4조에는 직접 연결이 없다.
    """
    hits = delegation.affected_kic(conn, '009989', 4)
    found = {(h['reg_id'], h['article_key']) for h in hits}
    assert ('entrusted_asset_valu_rule', '제8조') in found, hits
    assert all(h['hops'] >= 1 for h in hits)
    # 직접 연결이 있는 것은 간접 결과에서 빠져야 한다
    direct = {(r['reg_id'], r['article_key']) for r in conn.execute(
        "SELECT reg_id, article_key FROM links WHERE law_id='009989' AND jo=4")}
    assert not (found & direct)


def _as_list(value):
    if value is None:
        return []
    return list(value) if isinstance(value, list) else [value]


def delegation_targets() -> list[tuple[str, str]]:
    """캐시된 lsDelegated 응답에서 (조회한 법령, 위임규정 제목)들을 모은다."""
    out = []
    for path in (config.LAW_DIR / 'delegated').glob('*.json'):
        text = path.read_text(encoding='utf-8')
        if '위임규정제목' not in text:
            continue
        law = (json.loads(text).get('lsDelegated') or {}).get('법령') or {}
        base = (law.get('법령정보') or {}).get('법령명', '')
        for item in _as_list(law.get('위임조문정보')):
            for info in _as_list(item.get('위임정보')):
                if not info:
                    continue
                titles = _as_list(info.get('위임규정제목'))
                titles += [(ref or {}).get('위임규정제목')
                           for ref in _as_list(info.get('위임규정조문정보'))]
                out += [(base, str(t)) for t in titles if t]
    return out


def test_delegation_registry_has_kic_and_peers():
    """법제처 위임규정 등록부에 무엇이 있나 (#018).

    처음엔 'KIC 내규는 등록되지 않았다'고 봤는데, 전체 적재를 끝내고 다시 세니
    **한국투자공사 정관과 (한국투자공사) 내부통제기준이 등록돼 있었다.**
    특히 한국투자공사법 **제26조(내부통제기준)** → (한국투자공사) 내부통제기준 간선은
    B3이 정규식으로 찾은 연결(내부통제기준 제1조 ← 공사법 제26조)과 같은 것을
    법제처가 이미 제공하고 있다는 뜻이다.
    동종기관(한국도로공사·한국자산관리공사 등)의 이해충돌 운영지침도 많이 등록돼 있다.
    """
    targets = delegation_targets()
    if not targets:
        pytest.skip('위임 응답 캐시 없음 (python -m kic_agent.link.delegation)')
    kic = [t for _, t in targets if '한국투자공사' in t]
    peers = [t for _, t in targets if '이해충돌' in t and '한국투자공사' not in t]
    assert any('내부통제기준' in t for t in kic), kic
    assert any('정관' in t for t in kic), kic
    assert len(peers) > 50, len(peers)


def test_kic_subsidiary_rules_not_registered():
    """세칙급 내규는 등록돼 있지 않다 — ALIO PDF 수집이 여전히 필요한 이유(#018)."""
    targets = delegation_targets()
    if not targets:
        pytest.skip('위임 응답 캐시 없음')
    names = ' '.join(t for _, t in targets)
    for rule in ('휴가세칙', '보안세칙', '업무분장세칙', '위탁자산 평가세칙'):
        assert rule not in names, f'{rule} 가 등록됐다면 수집 경로를 바꿀 수 있다 — 확인 필요'
