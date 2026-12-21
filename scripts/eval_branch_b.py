#!/usr/bin/env python3
"""갈래 B 성능 측정 — 양성(G3b·G4b) 재현율과 음성 55건 헛경보율 (#021).

목적: 갈래 B가 '지적해야 할 것을 지적하고, 아닌 것은 그냥 두는지' 숫자로 확인한다.
사용: python scripts/eval_branch_b.py
입력: analysis/backtest_seed.csv(정답 G3b·G4b), analysis/backtest_seed_candidates.csv(음성 55건),
      data/kic.db
출력: analysis/branch_b_eval.md + 화면 요약

음성 55건은 #020에서 gain(내규가 법령 쪽으로 다가간 정도)이 0.01 미만인 개정들이다.
법령과 무관한 내부 사유 개정으로 보므로, 갈래 B는 **no_impact**를 내야 한다.
변형 시험은 정답 조문의 수치를 가짜로 바꿔 넣고 잡아내는지 본다(계획서 §4.9).
"""
import csv
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config  # noqa: E402
from kic_agent.branches import b_reg_change as B  # noqa: E402
from kic_agent.store import db  # noqa: E402

SEED = config.ANALYSIS / 'backtest_seed.csv'
CAND = config.ANALYSIS / 'backtest_seed_candidates.csv'


def versions_of(conn, reg_id):
    return [r[0] for r in conn.execute(
        'SELECT DISTINCT version_date FROM reg_units WHERE reg_id = ? ORDER BY 1',
        (reg_id,))]


def version_for(conn, reg_id, date):
    """개정일(YYYY-MM-DD)에 해당하는 내규 버전. 같은 달 우선, 없으면 그 이후 첫 버전."""
    vers = versions_of(conn, reg_id)
    month = (date or '')[:7]
    if month in vers:
        return month
    later = [v for v in vers if v >= month]
    return later[0] if later else (vers[-1] if vers else None)


def flags(findings):
    return [f for f in findings if f.verdict != 'no_impact']


UNIT = __import__('re').compile(
    r'제(\d+)조(?:의(\d+))?(?:\s*제(\d+)항)?(?:\s*제(\d+)호)?')


def fake_link(row):
    """음성 사례의 (내규 조문 ↔ 법령 단위) 짝을 **임시 연결**로 만든다.

    #020이 찾아낸 짝은 links 테이블에 저장된 연결이 아니다(의미 검색 후보였다).
    그대로 `analyze`에 넣으면 '그 조문에 연결이 없다'로 55건 중 45건이 점검조차 되지
    않아 헛경보 0%가 공짜로 나온다. 그래서 짝을 강제로 물려 **판정을 실제로 돌린다**.
    """
    m = UNIT.match(row['law_unit'] or '')
    if not m:
        return None
    return {'reg_id': row['reg_folder'], 'article_key': row['article_key'], 'hang': 0,
            'law_name': row['law_name'], 'jo': int(m.group(1)),
            'jo_branch': int(m.group(2) or 0),
            'hang_law': int(m.group(3)) if m.group(3) else None,
            'ho_law': int(m.group(4)) if m.group(4) else None,
            'relation_type': row['relation_type'] or 'wording', 'method': 'semantic'}


def negatives(conn, rows, lines):
    """음성 사례: 지적이 나오면 헛경보."""
    lines += ['## 음성 55건 (법령과 무관한 내부 개정) — 지적이 없어야 한다', '',
              '#020이 찾아낸 짝을 임시 연결로 물려 판정을 강제로 돌린 결과다.', '',
              '| id | 내규 | 조문 | 버전 | 법령 단위 | 결과 |',
              '| --- | --- | --- | --- | --- | --- |']
    bad = judged = 0
    for r in rows:
        reg_id, key = r['reg_folder'], r['article_key']
        version = version_for(conn, reg_id, r['kic_revised_on'])
        link = fake_link(r)
        reg_text = B.reg_article_text(conn, reg_id, version, key) if version else ''
        if not version or link is None or not reg_text.strip():
            lines.append(f'| {r["id"]} | {config.REGULATIONS[reg_id]["name"]} | {key} | '
                         f'{version or "?"} | {r["law_unit"]} | '
                         f'그 버전에 조문 없음 — 판정 못 함 |')
            continue
        as_of = r['kic_revised_on'] or f'{version}-15'
        found = B.check_link(link, reg_text, as_of)
        judged += 1
        hit = found is not None and found.verdict != 'no_impact'
        bad += hit
        mark = (f'**헛경보** {found.verdict}' if hit else
                '문제없음' if found else '법령 버전 없음')
        lines.append(f'| {r["id"]} | {config.REGULATIONS[reg_id]["name"]} | {key} | '
                     f'{version} | {r["law_name"]} {r["law_unit"]} | {mark} |')
    rate = bad / judged if judged else 0
    lines += ['', f'**판정한 {judged}건 중 헛경보 {bad}건 = {rate:.1%}** '
                  f'(나머지 {len(rows) - judged}건은 그 버전에 조문이 없어 판정 불가)', '']
    return bad, judged


def positives(conn, lines):
    """양성 사례 G3b·G4b: 지적이 나와야 한다."""
    lines += ['## 양성 사례 (갈래 B 정답)', '']
    ok = 0
    cases = [('G3b', 'security_rule', '2021-03', '보안업무규정', ('제15조', '제16조', '제17조',
                                                             '제18조', '제19조')),
             ('G4b', 'conflict_prevention_rule', '2022-05', '공직자의 이해충돌 방지법',
              ('제21조', '제22조'))]
    for case_id, reg_id, version, law_name, wanted in cases:
        found = B.analyze(conn, reg_id, version)
        hit = [f for f in flags(found)
               if f.law_name == law_name
               and any(w in f.article_key or w in f.law_unit for w in wanted)]
        ok += bool(hit)
        lines.append(f'- **{case_id}** {config.REGULATIONS[reg_id]["name"]} {version}판 — '
                     f'{"잡음 ✅" if hit else "놓침 ❌"} (전체 지적 {len(flags(found))}건 / '
                     f'점검 {len(found)}건)')
        for f in hit[:3]:
            lines.append(f'    - [{f.verdict}] {f.article_key or "(신설 필요)"} ↔ '
                         f'{f.law_name} {f.law_unit}')
    lines.append('')
    return ok, len(cases)


def mutation(conn, lines):
    """변형 시험: 정답 조문 수치를 가짜로 바꿔 넣고 잡아내는지 (계획서 §4.9)."""
    lines += ['## 변형 시험 — 가짜 수치를 잡아내나', '',
              '| 변형 | 지적 | 근거 |', '| --- | --- | --- |']
    real = B.reg_article_text(conn, 'vacation_rule', '2025-09', '제18조')
    cases = [('원문 그대로 (대조군)', real, False),
             ('36개월 → 24개월', real.replace('36개월', '24개월'), True),
             ('만 8세 → 만 5세', real.replace('만 8세', '만 5세'), True),
             ('둘 다', real.replace('36개월', '24개월').replace('만 8세', '만 5세'), True)]
    ok = 0
    for name, text, want in cases:
        found = flags(B.analyze(conn, 'vacation_rule', '2025-09', articles=['제18조'],
                                text_override={'제18조': text}, check_missing=False))
        got = bool(found)
        ok += (got == want)
        why = found[0].rationale.split('기준이 다르다.')[-1][:90] if found else '—'
        lines.append(f'| {name} | {"있음" if got else "없음"}'
                     f'{" ✅" if got == want else " ❌"} | {why} |')
    lines.append('')
    return ok, len(cases)


def main():
    cand = [r for r in csv.DictReader(CAND.open(encoding='utf-8-sig'))
            if r['expected_verdict'] == 'no_impact']
    lines = ['# 갈래 B 성능 측정 (#021)', '']
    with db.connect() as conn:
        pos_ok, pos_n = positives(conn, lines)
        mut_ok, mut_n = mutation(conn, lines)
        bad, total = negatives(conn, cand, lines)
    summary = [f'- 양성 재현율: **{pos_ok}/{pos_n}**',
               f'- 변형 시험: **{mut_ok}/{mut_n}**',
               f'- 음성 헛경보: **{bad}/{total} = {bad / total:.1%}**' if total else '']
    lines = lines[:2] + ['## 요약', ''] + summary + [''] + lines[2:]
    path = config.ANALYSIS / 'branch_b_eval.md'
    path.write_text('\n'.join(lines), encoding='utf-8')
    config.say('\n'.join(summary))
    config.say(f'-> {path}')


if __name__ == '__main__':
    main()
