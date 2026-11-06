#!/usr/bin/env python3
"""백테스트 정답 씨드 만들기 (B5, 계획서 §7).

목적: #004에서 원문 대조로 가린 사례 7건(G1~G7)을 표로 고정한다. 에이전트 평가의 기준이고,
      경제 전공 팀원이 `label_status`를 draft -> confirmed 로 바꾸는 작업표가 된다.
사용: KIC_agent 폴더에서   python scripts/make_backtest_seed.py
입력: data/law/index.csv (법령 버전별 공포·시행일), analysis/pay_link.md (G7 연도별 금액)
      그 밖의 날짜는 #004에서 사람이 원문 대조로 확인한 값 (아래 표에 근거를 적었다)
출력: analysis/backtest_seed.csv  (CSV는 utf-8-sig — 엑셀에서 바로 열린다)

G7은 '매년 1건'이라 2016~2026년 11줄로 펼친다. 나머지는 1줄씩이라 합계 17줄.
"""
import csv
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config  # noqa: E402

COLUMNS = ['id', 'reg_folder', 'article_key', 'law_name', 'law_unit', 'relation_type',
           'law_change_promulgated', 'law_change_effective', 'kic_revised_on',
           'expected_branch', 'expected_verdict', 'label_status', 'labeled_by', 'note']

# G1~G6: #004의 '결과 2' 표. 날짜는 data/law/index.csv 로 교차 확인했다(#012).
CASES = [
    dict(id='G1', reg_folder='vacation_rule', article_key='제18조',
         law_name='국가공무원 복무규정', law_unit='제20조 제5항', relation_type='benchmark',
         law_change_promulgated='2024-07-02', law_change_effective='2024-07-02',
         kic_revised_on='2024-12-18', expected_branch='A', expected_verdict='needs_change',
         note='육아시간: 대상 만5세 이하->만8세 이하 또는 초등학교 2학년 이하, 기간 24->36개월. '
              '문구가 사실상 같다. 시차 169일. KIC 2024-12판에 반영'),
    dict(id='G2', reg_folder='vacation_rule', article_key='제17조',
         law_name='국가공무원 복무규정', law_unit='제20조 제4항', relation_type='benchmark',
         law_change_promulgated='2025-07-22', law_change_effective='2025-07-22',
         kic_revised_on='2025-09-22', expected_branch='A', expected_verdict='needs_change',
         note='모성보호시간. 문구 일치 25%->40%로 낮아 유력 수준. 시차 62일. 사람 확정 필요'),
    dict(id='G3', reg_folder='security_rule', article_key='제14조~제19조',
         law_name='보안업무규정', law_unit='제8조·제9조', relation_type='wording',
         law_change_promulgated='2020-01-14', law_change_effective='2020-02-15',
         kic_revised_on='2023-03-17', expected_branch='A', expected_verdict='needs_change',
         note="'비밀취급인가'->'비밀·암호자재취급인가' 용어 일괄 변경. 2021-01-01 시행분(공포 2020-12-31)도 "
              '관련. KIC는 약 3년 늦게 반영 — 갈래 B로 2021-03판의 용어 불일치를 지적해야 한다'),
    dict(id='G4', reg_folder='conflict_prevention_rule', article_key='제14조·제15조',
         law_name='공직자의 이해충돌 방지법', law_unit='제21조·제22조', relation_type='wording',
         law_change_promulgated='2021-05-18', law_change_effective='2022-05-19',
         kic_revised_on='2025-01-07', expected_branch='C',
         expected_verdict='new_article_needed',
         note='법 제정 때 빠진 조항을 2년 8개월 뒤 보완. 문구 일치 84%·77%. 공포(2021-05-18)에 '
              '감지했다면 시행(2022-05-19)보다 366일 먼저, 실제 반영보다 3년 7개월 먼저 알렸다. '
              '갈래 B로 2022판의 누락도 지적해야 한다'),
    dict(id='G5', reg_folder='inner_control_stand', article_key='제1조',
         law_name='한국투자공사법', law_unit='제26조', relation_type='direct_ref',
         law_change_promulgated='2020-06-09', law_change_effective='2020-06-09',
         kic_revised_on='', expected_branch='A', expected_verdict='no_impact',
         note="타법개정으로 '자->사람', '의한->따른' 자구 정비뿐. KIC 변경 없음이 정답. 헛경보 시험"),
    dict(id='G6', reg_folder='conflict_prevention_rule', article_key='제3조',
         law_name='공직자의 이해충돌 방지법', law_unit='제2조 제6호', relation_type='direct_ref',
         law_change_promulgated='2026-03-24', law_change_effective='2026-10-02',
         kic_revised_on='', expected_branch='A', expected_verdict='no_impact',
         note='바뀐 곳은 제2조 제3호(고위공직자) 목록이고 KIC가 참조하는 제6호는 그대로. '
              '참조한 호와 바뀐 호를 비교해야 맞힌다. 헛경보 시험 겸 진행 중인 실제 변경(시연용)'),
    # G3·G4는 갈래 A(그 당시 알렸어야 함)와 갈래 B(늦게 반영된 판에서 불일치 지적) 기대가 둘 다 있다
    # (계획서 §4.9 완료 기준). 기대 판정이 다르므로 줄을 나눈다.
    dict(id='G3b', reg_folder='security_rule', article_key='제14조~제19조',
         law_name='보안업무규정', law_unit='제8조·제9조', relation_type='wording',
         law_change_promulgated='2020-01-14', law_change_effective='2020-02-15',
         kic_revised_on='2023-03-17', expected_branch='B', expected_verdict='needs_change',
         note="갈래 B: 2021-03판 보안세칙이 법령이 바꾼 뒤에도 옛 용어('비밀취급인가')를 "
              '쓰고 있다는 것을 정합성 점검에서 지적해야 한다'),
    dict(id='G4b', reg_folder='conflict_prevention_rule', article_key='(해당 조문 없음)',
         law_name='공직자의 이해충돌 방지법', law_unit='제21조·제22조', relation_type='wording',
         law_change_promulgated='2021-05-18', law_change_effective='2022-05-19',
         kic_revised_on='2025-01-07', expected_branch='B', expected_verdict='needs_change',
         note='갈래 B: 2022-05 제정판 세칙에 법 제21·22조에 대응하는 조치 규정이 없다는 것을 '
              '지적해야 한다 (누락 탐지)'),
]

# G7: 공무원보수규정 [별표 32] 차관 연봉 -> 임원보수규정 [별표1] 사장 기본연봉 (#004 결과 1)
# (연도, 법령 시행일, KIC 개정일). KIC 개정일은 PDF 머리말의 마지막 개정 날짜.
G7_YEARS = [
    (2016, '2016-01-08', '2016-03-07'), (2017, '2017-01-06', '2017-03-28'),
    (2018, '2018-01-18', '2018-03-08'), (2019, '2019-01-08', '2019-02-28'),
    (2020, '2020-01-07', '2020-03-04'), (2021, '2021-01-05', '2021-03-03'),
    (2022, '2022-01-04', '2022-03-04'), (2023, '2023-01-06', '2023-03-08'),
    (2024, '2024-01-05', '2024-03-04'), (2025, '2025-01-03', '2025-03-13'),
    (2026, '2026-01-02', '2026-03-12'),
]


def law_index() -> list[dict]:
    with open(config.LAW_DIR / 'index.csv', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def promulgated_for(rows, law_name, effective) -> str:
    """법령명 + 시행일 -> 공포일 (data/law/index.csv 에서). 없으면 빈 문자열."""
    key = effective.replace('-', '')
    for r in rows:
        if r['law'] == law_name and r['effective'] == key and r['promulgated']:
            p = r['promulgated']
            return f'{p[:4]}-{p[4:6]}-{p[6:8]}'
    return ''


def check_dates(rows) -> list[str]:
    """CASES 의 날짜를 data/law/index.csv 와 교차 확인한다. 어긋나면 알린다."""
    problems = []
    for c in CASES:
        got = promulgated_for(rows, c['law_name'], c['law_change_effective'])
        if got and got != c['law_change_promulgated']:
            problems.append(f"{c['id']}: 공포일 적어 둔 값 {c['law_change_promulgated']} / "
                            f"index.csv {got} ({c['law_name']} 시행 {c['law_change_effective']})")
        elif not got:
            problems.append(f"{c['id']}: index.csv 에 {c['law_name']} "
                            f"시행 {c['law_change_effective']} 버전이 없다")
    return problems


def pay_amounts() -> dict[int, tuple[str, str]]:
    """analysis/pay_link.md 에서 연도별 (차관 연봉, KIC 사장 기본연봉)."""
    text = (config.ANALYSIS / 'pay_link.md').read_text(encoding='utf-8')
    block = text.split('## 연도별 대조', 1)[-1]
    out = {}
    for m in re.finditer(r'^\|\s*(\d{4})\s*\|\s*([\d,]+)\s*\|\s*([\d,]+)\s*\|', block, re.M):
        out[int(m.group(1))] = (m.group(2), m.group(3))
    return out


def main():
    rows = law_index()
    for p in check_dates(rows):
        print(f'  ! {p}')

    amounts = pay_amounts()
    out = [dict(c, law_change_promulgated=c['law_change_promulgated'],
                label_status='draft', labeled_by='') for c in CASES]
    for year, effective, kic in G7_YEARS:
        vice, ceo = amounts.get(year, ('', ''))
        out.append(dict(
            id=f'G7-{year}', reg_folder='exec_pay_rule', article_key='별표1',
            law_name='공무원보수규정', law_unit='별표 32 (차관 연봉)', relation_type='numeric',
            law_change_promulgated=promulgated_for(rows, '공무원보수규정', effective),
            law_change_effective=effective, kic_revised_on=kic,
            expected_branch='A', expected_verdict='needs_change',
            label_status='draft', labeled_by='',
            note=f'차관 {vice}천원 -> KIC 사장 {ceo}천원. 1월 1일 소급 시행. '
                 f'시차 {(date.fromisoformat(kic) - date.fromisoformat(effective)).days}일'))

    path = config.ANALYSIS / 'backtest_seed.csv'
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(out)
    print(f'{len(out)}줄 -> {path}')
    print('  갈래별: ' + ', '.join(f'{b}={sum(1 for r in out if r["expected_branch"] == b)}'
                                for b in ('A', 'B', 'C')))
    print('  판정별: ' + ', '.join(f'{v}={sum(1 for r in out if r["expected_verdict"] == v)}'
                                for v in sorted({r['expected_verdict'] for r in out})))
    print('  label_status=confirmed 로 바꾸는 것은 경제 팀원 작업이다.')


if __name__ == '__main__':
    main()
