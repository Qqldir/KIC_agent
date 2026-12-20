"""파이프라인 입구~출구 (end-to-end, DEVLOG #033).

**왜 이 파일이 따로 있나 — 같은 자리에서 두 번 깨졌다.**

  #030  `store.build --reset` 이 #018부터 12일간 깨져 있었다(`delegated/` 캐시를 법령 본문으로
        읽음). 테스트가 **이미 만들어 둔 `kic.db` 를 읽고 생성 과정을 돌리지 않아** 초록이었다.
  #032  G4b(이해충돌 세칙 2022-05 제정판)가 12년 재생에서 **통째로 빠져 있었다**. 제정판은
        '개정(N)' 표기가 없어 `revised_on` 이 비었고 flow 2 트리거가 그날을 안 돌았다.
        테스트는 `B.analyze(..., '2022-05')` 를 **직접 호출**해 초록이었다.

둘 다 '산출물을 읽는 테스트'와 '모듈을 직접 부르는 테스트'가 지켜 주지 못하는 자리다.
그래서 여기서는 **적재 결과가 온전한지**와 **정답 사례가 파이프라인을 통해 실제로 도달하는지**를
본다 — `run_day` 와 `brief.build` 만 부르고 갈래 모듈은 직접 부르지 않는다.

사용: python -m pytest tests/test_pipeline_e2e.py -q
"""
import pytest

from kic_agent import brief, config
from kic_agent.detect import changes
from kic_agent.pipeline import run_day
from kic_agent.store import db

# 정답 사례가 파이프라인에 도달하는 날짜. flow 를 섞어 둔 것이 중요하다 —
# #032는 flow 2 트리거가 한 버전에 도달하지 못한 것이었다.
GOLD_DAYS = {
    'G1  flow 1a 휴가세칙 제18조': ('2024-07-02', 'vacation_rule', '제18조', 'needs_change'),
    'G2  flow 1a 휴가세칙 제17조': ('2025-07-22', 'vacation_rule', '제17조', 'needs_change'),
    'G7  flow 1a 임원보수 별표1': ('2024-01-05', 'exec_pay_rule', '별표1', 'needs_change'),
}


@pytest.fixture(scope='module')
def conn():
    with db.connect() as c:
        yield c


# ---------- 1. 적재가 온전한가 (#030) ----------

def test_db_has_every_regulation_version(conn):
    """받아 둔 내규 PDF 수와 `reg_versions` 수가 같다. 적재가 중간에 멈추면 어긋난다."""
    from kic_agent.parse.regulation_pdf import version_date
    for reg_id in config.REGULATIONS:
        pdfs = [p for p in (config.DATA / reg_id).glob('*.pdf') if version_date(p.name)]
        rows = conn.execute('SELECT COUNT(*) n FROM reg_versions WHERE reg_id = ?',
                            (reg_id,)).fetchone()['n']
        assert rows == len(pdfs), f'{reg_id}: PDF {len(pdfs)}개 vs DB {rows}개'


def test_parser_reads_revision_date_from_every_pdf():
    """**PDF를 직접 파싱해** 모든 버전에서 개정일이 나오는지 본다 — flow 2 의 트리거다 (#032).

    **DB를 읽으면 안 된다.** 처음에 `reg_versions.revised_on IS NULL` 로 썼더니 파서를
    되돌려도 초록이었다 — DB에는 이미 적재된 값이 남아 있기 때문이다. #030·#032가 난 자리를
    또 밟은 셈이다. **산출물이 아니라 과정을 돌려야** 회귀를 잡는다.

    제정판('제 정 2022.5. 11')은 '개정(N)' 표기가 없어 비어 있었고, 그래서 이해충돌 세칙
    2022-05판이 12년 재생에서 통째로 빠졌다.
    """
    from kic_agent.parse.regulation_pdf import parse, version_date
    missing = []
    for reg_id in config.REGULATIONS:
        for pdf in sorted((config.DATA / reg_id).glob('*.pdf')):
            if not version_date(pdf.name):
                continue
            if not parse(pdf).get('revised_on'):
                missing.append(f'{reg_id}/{pdf.name}')
    assert not missing, f'개정일을 못 읽은 버전: {missing}'


def test_db_revision_dates_match_parser(conn):
    """적재된 개정일이 파서 결과와 같다 — 적재가 그 값을 흘리지 않았나."""
    rows = conn.execute(
        'SELECT COUNT(*) n FROM reg_versions WHERE revised_on IS NULL').fetchone()['n']
    assert rows == 0, f'{rows}개 버전에 개정일이 비어 있다 (재적재가 필요하다)'


def test_law_corpus_is_loaded(conn):
    """법령 적재가 비어 있지 않다. #030에서 `--reset` 이 죽어 0건이 된 적이 있다."""
    counts = {t: conn.execute(f'SELECT COUNT(*) n FROM "{t}"').fetchone()['n']
              for t in ('laws', 'law_versions', 'law_units', 'links')}
    assert counts['laws'] >= 30, counts
    assert counts['law_versions'] >= 1000, counts     # #020에서 1,121개 버전을 받았다
    assert counts['law_units'] >= 500_000, counts
    assert counts['links'] >= 150, counts


def test_non_law_folders_are_excluded():
    """`data/law/` 의 **법령 본문이 아닌 폴더**가 적재에서 빠진다 (#030의 회귀).

    `delegated/`(위임·인용 응답 캐시)는 `lsDelegated` 키이고 `법령` 이 없다. 이것을 안 거르면
    `store.build --reset` 이 KeyError 로 죽는다.

    **적재가 실제로 보는 폴더 목록을 그대로 돌려 본다.** 제외 목록에서 `delegated` 를 빼면
    이 시험이 그 자리에서 깨진다 — `NON_LAW_DIRS` 가 무엇을 담았는지 묻는 것으로는 부족하다
    (그렇게 썼다가 되돌려도 초록이었다).
    """
    from kic_agent.parse import law_json

    targets = sorted(p for p in config.LAW_DIR.iterdir()
                     if p.is_dir() and p.name not in config.NON_LAW_DIRS)
    assert targets, '적재 대상 폴더가 없다'
    bad = []
    for folder in targets:
        files = sorted(folder.glob('*.json'))
        if not files:
            continue
        try:
            law_json.load(files[0])        # 적재가 하는 것과 같은 호출
        except (KeyError, ValueError) as e:
            bad.append(f'{folder.name}: {type(e).__name__}')
    assert not bad, f'법령 본문이 아닌 폴더가 적재 대상에 들어 있다: {bad}'

    # 거르는 폴더가 실제로 '법령 본문이 아님'을 확인한다 — 시험이 헛돌지 않게
    proved = 0
    for name in config.NON_LAW_DIRS:
        files = sorted((config.LAW_DIR / name).glob('*.json'))
        if files:
            with pytest.raises((KeyError, ValueError)):
                law_json.load(files[0])
            proved += 1
    assert proved, '제외 폴더에 json 이 하나도 없다 — 이 회귀 시험이 무의미해졌다'


# ---------- 2. 정답 사례가 파이프라인을 통해 도달하는가 (#032) ----------

@pytest.mark.parametrize('label', sorted(GOLD_DAYS))
def test_flow1_gold_reaches_pipeline(conn, label):
    """flow 1 정답 사례가 **`run_day` 를 통해** 나온다 (갈래 모듈을 직접 부르지 않는다)."""
    day, reg_id, article, verdict = GOLD_DAYS[label]
    hit = [f for f in run_day(day, conn=conn)
           if f.reg_id == reg_id and f.article_key == article and f.verdict == verdict]
    assert hit, f'{label}: {day} 재생에 {reg_id} {article} {verdict} 가 없다'
    assert hit[0].branch == 'A'


def test_flow1b_new_law_reaches_pipeline(conn):
    """G4 — 새 법령(제정)이 flow 1b 로 파이프라인에 도달한다."""
    found = run_day('2021-05-18', conn=conn)
    c = [f for f in found if f.branch == 'C' and f.verdict == 'new_article_needed']
    assert c, [f'{f.branch}/{f.verdict}' for f in found]
    assert any('이해충돌' in f.law_name for f in c), [f.law_name for f in c]


def test_flow2_trigger_reaches_every_revised_version(conn):
    """**내규가 개정된 날마다 flow 2 트리거가 그 버전을 집는다** (#032의 핵심).

    `reg_versions.revised_on` 이 있는데 `reg_revised_on(day)` 이 그 버전을 안 돌려주면,
    그 개정은 영원히 점검되지 않는다. 54개 버전 전부 확인한다.
    """
    rows = conn.execute(
        'SELECT reg_id, version_date, revised_on FROM reg_versions '
        'WHERE revised_on IS NOT NULL').fetchall()
    assert len(rows) == 54, len(rows)
    for r in rows:
        got = changes.reg_revised_on(conn, r['revised_on'])
        assert any(c.reg_id == r['reg_id'] and c.version == r['version_date'] for c in got), \
            f"{r['reg_id']} {r['version_date']} (개정일 {r['revised_on']}) 가 트리거에 안 잡힌다"


def test_g4b_reaches_pipeline(conn):
    """G4b — 이해충돌 세칙 **2022-05 제정판**이 flow 2 로 도달하고 법 제21·22조를 지적한다.

    #032 전에는 이 버전이 12년 재생에서 통째로 빠져 있었다. 제정일(2022-05-11)을 읽게 한 뒤
    법 제21조(위법한 직무처리)·제22조(부당이득 환수)가 '내규 신설 필요'로 나온다.
    """
    found = [f for f in run_day('2022-05-11', conn=conn)
             if f.branch == 'B' and f.reg_id == 'conflict_prevention_rule']
    assert found, '2022-05-11 에 flow 2 가 돌지 않았다'
    units = ' '.join(f.law_unit for f in found if f.verdict == 'needs_change')
    assert '제21조' in units, units
    assert '제22조' in units, units


def test_g3b_reaches_pipeline(conn):
    """G3b — 보안세칙 2021-03판이 flow 2 로 도달하고 용어 불일치를 지적한다."""
    found = [f for f in run_day('2021-03-17', conn=conn)
             if f.branch == 'B' and f.reg_id == 'security_rule']
    assert found, '2021-03-17 에 flow 2 가 돌지 않았다'
    drift = [f for f in found if f.link_method == 'term_drift']
    assert drift and '암호자재' in drift[0].law_unit, [f.law_unit for f in found]
    for n in (15, 16, 17, 18, 19):
        assert f'제{n}조' in drift[0].article_key, drift[0].article_key


# ---------- 3. 출구까지 (브리핑) ----------

def test_briefing_end_to_end(conn, tmp_path, monkeypatch):
    """입구(수집·감지)에서 출구(브리핑 파일)까지 한 번에 통과한다."""
    monkeypatch.setattr(config, 'BRIEFINGS', tmp_path)
    b = brief.build(conn, '2024-07-02')
    assert not b.empty
    assert b.actions and b.actions[0].reg_id == 'vacation_rule'
    assert (tmp_path / '2024-07-02.md').exists()
    assert (tmp_path / '2024-07-02.html').exists()
    md = (tmp_path / '2024-07-02.md').read_text(encoding='utf-8')
    assert '휴가세칙 제18조' in md and '수정안 초안' in md


def test_briefing_shows_both_flows(conn, tmp_path, monkeypatch):
    """브리핑이 flow 1 과 flow 2 를 **둘 다** 표시한다 (#031 배선의 출구 확인)."""
    monkeypatch.setattr(config, 'BRIEFINGS', tmp_path)
    md1 = brief.to_markdown(brief.collect(conn, '2024-07-02'))
    md2 = brief.to_markdown(brief.collect(conn, '2022-05-11'))
    assert 'flow 1' in md1
    assert 'flow 2 · 내규 개정' in md2, md2[:400]
