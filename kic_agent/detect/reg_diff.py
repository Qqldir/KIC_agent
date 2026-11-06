"""KIC 내규 두 버전 비교 -> 바뀐 조문 목록.

목적: 같은 규정의 이웃한 두 버전을 조문 단위로 맞춰 신설·삭제·실질 변경·자구 수정·번호 이동을 가린다.
     갈래 B(내규가 바뀜)의 입력이고, 백테스트 정답 재료다.
     `scripts/revision_diff.py` v2.4의 비교 로직을 이관한 것이다(계획서 §4.7 내규 쪽).
사용: `from kic_agent.detect.reg_diff import compare, compare_folder`
입력: regulation_pdf.parse() 결과 두 개 (또는 규정 폴더 경로)
출력: compare() -> dict (지표·조문 목록), compare_folder() -> list[dict] (analysis/revision_detail.json 한 규정 몫)

조문 짝은 조 번호가 아니라 **제목 순서열**로 맞춘다. 조문 하나가 신설·삭제되면 뒤 번호가 다 밀리기 때문이다(#001).
띄어쓰기 차이는 개정으로 세지 않고, 문자 2% 미만 변경은 '자구 수정'으로 분리한다.
"""
from __future__ import annotations

import difflib
from pathlib import Path

from ..parse.regulation_pdf import HEAD, nospace, parse, version_date

MINOR_RATIO = 0.02      # 이 미만이면 자구 수정 (실질 변경과 분리)
PAIR_SIM_MIN = 0.4      # 제목 정렬이 안 되는 구간을 본문 유사도로 짝지을 때의 최소 유사도


def change_ratio(a: str, b: str) -> float:
    a, b = nospace(a), nospace(b)          # 띄어쓰기 차이는 개정으로 보지 않는다
    if not a and not b:
        return 0.0
    return 1 - difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def changed_chars(a: str, b: str) -> int:
    """두 문자열에서 바뀐 글자 수(공백 제외). 본문 전체를 통째로 비교하면 느려서 조문 단위로 센다(v2.3)."""
    a, b = nospace(a), nospace(b)
    return sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in
               difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op != 'equal')


def line_change_ratio(old_lines: list[str], new_lines: list[str]) -> float:
    """별표·별지 변경률을 줄 단위로 (바뀐 줄의 글자 수 / 전체 글자 수) (v2.3)."""
    tot = max(sum(map(len, old_lines)), sum(map(len, new_lines)))
    if tot == 0:
        return 0.0
    ch = sum(max(sum(map(len, old_lines[i1:i2])), sum(map(len, new_lines[j1:j2]))) for op, i1, i2, j1, j2 in
             difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_opcodes() if op != 'equal')
    return min(1.0, ch / tot)


def body_wo_no(text: str) -> str:
    """조 번호만 뗀 본문. 번호만 밀린 조문을 변경으로 세지 않기 위해."""
    return HEAD.sub('', text, count=1)


def align(old: dict, new: dict):
    """조문 짝 맞추기: 1) 제목 순서열 정렬  2) 정렬 안 되는 구간은 본문 유사도 0.4 이상끼리 짝."""
    ok, nk = old['order'], new['order']
    oa, na = old['articles'], new['articles']
    ot = [nospace(oa[k]['title']) for k in ok]
    nt = [nospace(na[k]['title']) for k in nk]
    pairs, added, deleted = [], [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ot, nt, autojunk=False).get_opcodes():
        if op == 'equal':
            pairs += list(zip(range(i1, i2), range(j1, j2)))
        elif op == 'insert':
            added += range(j1, j2)
        elif op == 'delete':
            deleted += range(i1, i2)
        else:
            cand = sorted(((1 - change_ratio(body_wo_no(oa[ok[i]]['text']), body_wo_no(na[nk[j]]['text'])), i, j)
                           for i in range(i1, i2) for j in range(j1, j2)), reverse=True)
            ui, uj = set(), set()
            for sim, i, j in cand:
                if sim < PAIR_SIM_MIN:
                    break
                if i in ui or j in uj:
                    continue
                pairs.append((i, j))
                ui.add(i)
                uj.add(j)
            deleted += [i for i in range(i1, i2) if i not in ui]
            added += [j for j in range(j1, j2) if j not in uj]
    return ([(ok[i], nk[j]) for i, j in sorted(pairs)],
            [nk[j] for j in sorted(added)], [ok[i] for i in sorted(deleted)])


def compare(old: dict, new: dict) -> dict:
    oa, na = old['articles'], new['articles']
    pairs, added, deleted = align(old, new)
    modified, renumbered = [], []
    for ko, kn in pairs:
        a_t, b_t = body_wo_no(oa[ko]['text']), body_wo_no(na[kn]['text'])
        if nospace(a_t) != nospace(b_t):
            modified.append((ko, kn, change_ratio(a_t, b_t)))
        elif ko != kn:
            renumbered.append((ko, kn))
    # 본문 변경률 = (변경 조문의 바뀐 글자 + 신설·삭제 조문 글자) / 본문 글자 수 (v2.3)
    tot = max(sum(len(nospace(body_wo_no(oa[k]['text']))) for k in old['order']),
              sum(len(nospace(body_wo_no(na[k]['text']))) for k in new['order'])) or 1
    ch = sum(changed_chars(body_wo_no(oa[ko]['text']), body_wo_no(na[kn]['text'])) for ko, kn, _ in modified)
    ch += sum(len(nospace(na[k]['text'])) for k in added) + sum(len(nospace(oa[k]['text'])) for k in deleted)
    body_r = min(1.0, ch / tot)
    annex_r = line_change_ratio(old['annex_lines'], new['annex_lines'])
    annex_diff = [(op, old['annex_lines'][i1:i2], new['annex_lines'][j1:j2]) for op, i1, i2, j1, j2 in
                  difflib.SequenceMatcher(None, old['annex_lines'], new['annex_lines'], autojunk=False).get_opcodes()
                  if op != 'equal']
    old_b = {nospace(x) for x in old['buchik_items']}
    new_buchik = [x for x in new['buchik_items'] if nospace(x) not in old_b]
    minor = [m for m in modified if m[2] < MINOR_RATIO]
    real = [m for m in modified if m[2] >= MINOR_RATIO]
    n_real = len(added) + len(deleted) + len(real)
    if n_real == 0 and not minor and annex_r < 0.01:
        level = '형식'
    elif n_real == 0 and not minor:
        level = '별표만'                                   # 본문 그대로, 별표·별지만 변경 (v2.2)
    elif len(added) + len(deleted) >= 3 or body_r >= 0.10 or (n_real >= 10 and body_r >= 0.03):
        level = '대'
    elif n_real >= 3 or body_r >= 0.02:
        level = '중'
    else:
        level = '소'
    return {'n_old': len(oa), 'n_new': len(na), 'added': added, 'deleted': deleted,
            'real': real, 'minor': minor, 'renumbered': renumbered,
            'body_change_pct': round(body_r * 100, 1), 'annex_change_pct': round(annex_r * 100, 1), 'level': level,
            'annex_diff': annex_diff, 'new_buchik': new_buchik,
            'laws_added': sorted(set(new['laws']) - set(old['laws'])),
            'laws_removed': sorted(set(old['laws']) - set(new['laws'])),
            'law_arts_added': sorted(set(new['law_arts']) - set(old['law_arts'])),
            'law_arts_removed': sorted(set(old['law_arts']) - set(new['law_arts']))}


def versions(reg_dir) -> list[tuple[str, Path]]:
    """규정 폴더 -> [(버전 'YYYY-MM', PDF 경로)] 날짜 순. 날짜를 못 읽는 파일은 뺀다."""
    pairs = [(version_date(p.name), p) for p in Path(reg_dir).glob('*.pdf')]
    return sorted((d, p) for d, p in pairs if d)


def compare_folder(reg_dir, backend: str = 'pymupdf') -> list[dict]:
    """규정 폴더의 이웃 버전 쌍을 모두 비교. analysis/revision_detail.json 의 한 규정 몫과 같은 구조."""
    parsed = [(d, p, parse(p, backend)) for d, p in versions(reg_dir)]
    out = []
    for (d0, p0, a), (d1, p1, b) in zip(parsed, parsed[1:]):
        c = compare(a, b)
        out.append({
            'old': d0, 'new': d1, 'old_file': p0.name, 'new_file': p1.name, 'level': c['level'],
            'body_change_pct': c['body_change_pct'], 'annex_change_pct': c['annex_change_pct'],
            'annex_diff': [{'op': op, 'old': o, 'new': n} for op, o, n in c['annex_diff']],
            'new_buchik': c['new_buchik'],
            'added': [{'key': k, 'title': b['articles'][k]['title'], 'new': b['articles'][k]['text']}
                      for k in c['added']],
            'deleted': [{'key': k, 'title': a['articles'][k]['title'], 'old': a['articles'][k]['text']}
                        for k in c['deleted']],
            'modified': [{'old_key': ko, 'new_key': kn, 'title': b['articles'][kn]['title'],
                          'change_pct': round(r * 100, 1), 'minor': r < MINOR_RATIO,
                          'old': a['articles'][ko]['text'], 'new': b['articles'][kn]['text']}
                         for ko, kn, r in c['real'] + c['minor']]})
    return out
