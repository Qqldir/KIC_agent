#!/usr/bin/env python3
"""법령 개정 때문에 내규가 바뀐 사례를 찾는다 — 정답 표본 늘리기 (#020).

목적: 정답 사례가 7건(G1~G7)뿐이라 지표가 포화돼 변별력이 없다(#015·브리핑). 받아 둔 자료
     안에서 '법령 따라 반영' 사례를 더 찾아 정답표를 늘린다.
     #001·#003이 '개정 원인 라벨링'으로 남겨 둔 일이다.
사용: python scripts/find_backtest_cases.py            상위 후보 출력
      python scripts/find_backtest_cases.py --all      점수 낮은 것까지 전부
출력: analysis/backtest_candidates.md / .csv

**핵심 아이디어: 문구가 법령 쪽으로 다가갔는가(gain).**
내규 조문이 바뀌었을 때, 바뀐 문구가 특정 법령 조문과 **더 비슷해졌다면** 그 개정은 법령을
따라간 것으로 볼 수 있다. 반대로 비슷함이 그대로거나 줄었으면 내부 사유다.

    gain_text = 닮음(신 KIC, 법령) − 닮음(구 KIC, 법령)
    gain_norm = 규범요소 일치(신 KIC, 법령) − 규범요소 일치(구 KIC, 법령)

G1이 이 지표의 교과서다. 휴가세칙 제18조가 `5세·24개월` → `8세 이하 또는 초등학교 2학년
이하·36개월`로 바뀌면서 복무규정 제20조⑤와 규범 요소 일치가 0.29 → 1.00으로 뛴다.

**왜 이 방법이 #004보다 나은가**: #004는 사람이 고른 두 조문을 맞댔다. 여기서는 바뀐 조문
전부(46개 버전 쌍)에 대해 분야별 법령 전체를 검색해 후보를 찾는다. 사람이 짝을 미리 알 필요가 없다.

**한계를 먼저 적는다**: 이 점수가 높아도 '법령 때문'이라는 증명은 아니다. 같은 사회적 요구가
법령과 내규를 동시에 바꿨을 수도 있다. 그래서 출력은 **후보**이고, 경제 팀원의 확정 라벨이
있어야 정답표에 들어간다(계획서 §7 label_status).
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config  # noqa: E402
from kic_agent.link import norms, semantic  # noqa: E402
from kic_agent.parse import law_json  # noqa: E402
from kic_agent.parse.regulation_pdf import pdf_lines, version_date  # noqa: E402

TOPK = 5                  # 바뀐 조문마다 볼 법령 후보 수
MIN_GAIN = 0.02           # 이만큼은 가까워져야 '법령 따라 반영' 후보로 본다
MAX_GAIN_NEG = 0.005      # 이 아래면 '법령과 무관한 내부 개정'(음성 사례)으로 본다
LOOKBACK_MONTHS = 36      # 내규 개정일로부터 거꾸로 이 기간 안의 법령 개정을 본다

REV = re.compile(r'(제\s*정|개\s*정)\s*(?:\(\s*(\d+)\s*\))?\s*(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})')


def nospace(s: str) -> str:
    return re.sub(r'\s+', '', s or '')


def jaccard3(a: str, b: str) -> float:
    """문자 3-gram 자카드. #004의 '겹침'을 대칭 지표로 만든 것."""
    ga, gb = set(semantic.tok_char(nospace(a), 3)), set(semantic.tok_char(nospace(b), 3))
    return len(ga & gb) / len(ga | gb) if (ga | gb) else 0.0


def revision_dates(reg_id: str) -> dict[str, str]:
    """내규 버전('YYYY-MM') -> 정확한 개정일('YYYY-MM-DD'). PDF 머리말 이력에서 읽는다."""
    pdfs = sorted((version_date(p.name), p) for p in (config.DATA / reg_id).glob('*.pdf')
                  if version_date(p.name))
    if not pdfs:
        return {}
    head = ' '.join(pdf_lines(pdfs[-1][1])[:70])
    dates = sorted({f'{int(m.group(3)):04d}-{int(m.group(4)):02d}-{int(m.group(5)):02d}'
                    for m in REV.finditer(head)})
    out = {}
    for ver, _ in pdfs:
        same = [d for d in dates if d[:7] == ver]
        out[ver] = same[-1] if same else f'{ver}-15'      # 못 찾으면 그 달 중간으로
    return out


def law_unit_changed_before(law_name: str, jo: int, until: str,
                            months: int = LOOKBACK_MONTHS) -> list[tuple[str, str]]:
    """그 법령 조문이 `until` 이전 `months` 개월 안에 바뀐 시점들 -> [(시행일, 공포일)].

    받아 둔 버전이 하나뿐인 법령은 확인할 수 없어 빈 목록을 돌려준다(한계).
    """
    versions = law_json.versions(law_name)
    if len(versions) < 2:
        return []
    y, m = int(until[:4]), int(until[5:7])
    total = y * 12 + m - months
    since = f'{total // 12:04d}{total % 12 or 12:02d}01'
    key = until.replace('-', '')
    out, prev_text = [], None
    for eff, _, path in versions:
        if eff > key:
            break
        version = law_json.load(path)
        unit = version.units_of_article(jo)
        text = ' '.join(u.body for u in unit)
        if prev_text is not None and text != prev_text and eff >= since:
            out.append((eff, version.promulgated))
        prev_text = text
    return out


def scan(verbose: bool = True) -> list[dict]:
    detail = json.loads((config.ANALYSIS / 'revision_detail.json').read_text(encoding='utf-8'))
    retriever = semantic.default_retriever()
    rows: list[dict] = []
    for reg_id, pairs in sorted(detail.items()):
        pool_names = semantic.field_pool(reg_id)
        if not pool_names:
            continue
        dates = revision_dates(reg_id)
        if verbose:
            print(f'[{reg_id}] 버전 쌍 {len(pairs)} / 후보 법령 {len(pool_names)}개')
        for pair in pairs:
            kic_date = dates.get(pair['new'], f'{pair["new"]}-15')
            # **그 시점에 시행 중이던 법령 버전**으로 맞댄다. 최신판으로 비교하면
            # 내규 개정 당시에 없던 문구와 견주게 된다(재생 누수와 같은 종류의 오류).
            pool = list(semantic.law_corpus(pool_names, kic_date.replace('-', '')))
            if not pool:
                continue
            retriever.fit([u.context for u in pool])
            for mod in pair['modified']:
                old_text, new_text = mod['old'], mod['new']
                if len(nospace(new_text)) < 30:
                    continue
                hits = semantic.search(new_text, pool, retriever, TOPK, fitted=True)
                best_gain = 0.0
                for score, unit in hits:
                    gain_text = jaccard3(new_text, unit.text) - jaccard3(old_text, unit.text)
                    before = norms.compare(old_text, unit.text, quantities_only=True).score
                    after = norms.compare(new_text, unit.text, quantities_only=True).score
                    gain_norm = after - before
                    gain = max(gain_text, gain_norm)
                    best_gain = max(best_gain, gain)
                    if gain < MIN_GAIN:
                        continue
                    changes = law_unit_changed_before(unit.source, unit.key[0], kic_date)
                    rows.append({
                        'kind': 'positive',
                        'reg_id': reg_id, 'kic_version': pair['new'],
                        'kic_revised_on': kic_date, 'article_key': mod['new_key'],
                        'article_title': mod['title'],
                        'change_pct': mod['change_pct'],
                        'law_name': unit.source, 'law_unit': unit.label,
                        'law_jo': unit.key[0],
                        'gain_text': round(gain_text, 3), 'gain_norm': round(gain_norm, 3),
                        'gain': round(gain, 3),
                        'sim_after': round(jaccard3(new_text, unit.text), 3),
                        'norm_after': round(after, 3),
                        'law_changed_before': ';'.join(f'{e}/{p}' for e, p in changes),
                        'law_history': len(law_json.versions(unit.source)),
                        'old': old_text[:200], 'new': new_text[:200],
                        'law_text': unit.text[:200]})
                # 상위 후보 어느 것과도 가까워지지 않았다 -> 법령과 무관한 내부 개정.
                # 갈래 B(내규가 바뀜 -> 정합성 점검)의 **음성 표본**이다.
                if best_gain <= MAX_GAIN_NEG and hits:
                    top = hits[0][1]
                    rows.append({
                        'kind': 'negative',
                        'reg_id': reg_id, 'kic_version': pair['new'],
                        'kic_revised_on': kic_date, 'article_key': mod['new_key'],
                        'article_title': mod['title'], 'change_pct': mod['change_pct'],
                        'law_name': top.source, 'law_unit': top.label, 'law_jo': top.key[0],
                        'gain_text': 0.0, 'gain_norm': 0.0, 'gain': round(best_gain, 3),
                        'sim_after': round(jaccard3(new_text, top.text), 3),
                        'norm_after': 0.0, 'law_changed_before': '', 'law_history': 0,
                        'old': old_text[:200], 'new': new_text[:200],
                        'law_text': top.text[:200]})
    rows.sort(key=lambda r: (r['kind'] != 'positive',
                             -bool(r['law_changed_before']), -r['gain']))
    return rows


def _iso(yyyymmdd: str) -> str:
    s = (yyyymmdd or '').replace('-', '')
    return f'{s[:4]}-{s[4:6]}-{s[6:8]}' if len(s) == 8 else ''


def main():
    show_all = '--all' in sys.argv
    rows = scan()
    positives = [r for r in rows if r['kind'] == 'positive']
    negatives = [r for r in rows if r['kind'] == 'negative']
    confirmed = [r for r in positives if r['law_changed_before']]
    print(f'\n양성 후보 {len(positives)}건 (법령 변경 확인 {len(confirmed)}건) / '
          f'음성 사례 {len(negatives)}건')

    path_csv = config.ANALYSIS / 'backtest_candidates.csv'
    with open(path_csv, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    md = ['# 법령 개정 → 내규 반영 후보 (정답 표본 늘리기, #020)', '',
          '바뀐 내규 조문마다 분야별 법령 전체를 검색해, **바뀐 문구가 그 법령 조문 쪽으로',
          '다가갔는지**(gain)를 쟀다. gain이 클수록 법령을 따라간 개정일 가능성이 높다.', '',
          '- `gain_text` = 문자 3-gram 자카드 증가분, `gain_norm` = 규범 요소 일치 증가분',
          '- `법령이 그 전에 바뀜` = 내규 개정일 기준 36개월 안에 그 법령 조문이 실제로 바뀐 시점',
          '  (받아 둔 버전이 하나뿐인 법령은 확인 불가 — 빈칸)', '',
          f'**양성 후보 {len(positives)}건**(법령 변경 확인 {len(confirmed)}건) / '
          f'**음성 사례 {len(negatives)}건**.', '',
          '음성 사례 = 상위 법령 후보 어느 것과도 가까워지지 않은 내규 개정. 내부 사유로 본다.',
          '갈래 B(내규가 바뀜 → 정합성 점검)에서 **문제없음**을 내야 하는 정밀도 표본이다.', '',
          '## 법령 변경이 확인된 후보 (정답표 1순위)', '',
          '| KIC | 조문 | 개정일 | 상위 법령 | gain | 문구닮음 | 규범일치 | 법령 변경(시행/공포) |',
          '| --- | --- | --- | --- | --- | --- | --- | --- |']
    for r in confirmed:
        md.append(f"| {config.REGULATIONS[r['reg_id']]['name']} | {r['article_key']}"
                  f"({r['article_title']}) | {r['kic_revised_on']} | {r['law_name']} "
                  f"{r['law_unit']} | **{r['gain']}** | {r['sim_after']} | {r['norm_after']} | "
                  f"{r['law_changed_before']} |")
    rest = [r for r in positives if not r['law_changed_before']]
    md += ['', '## 법령 변경을 확인하지 못한 후보 (버전 1개만 받아 둔 법령)', '',
           '| KIC | 조문 | 개정일 | 상위 법령 | gain | 받아 둔 법령 버전 수 |',
           '| --- | --- | --- | --- | --- | --- |']
    for r in (rest if show_all else rest[:25]):
        md.append(f"| {config.REGULATIONS[r['reg_id']]['name']} | {r['article_key']}"
                  f"({r['article_title']}) | {r['kic_revised_on']} | {r['law_name']} "
                  f"{r['law_unit']} | {r['gain']} | {r['law_history']} |")
    if not show_all and len(rest) > 25:
        md.append(f'| … 외 {len(rest) - 25}건 | | | | | |')
    md += ['', f'## 음성 사례 {len(negatives)}건 (갈래 B 정밀도 표본)', '',
           '| KIC | 조문 | 개정일 | 변경% | 가장 가까운 법령(그래도 멀다) |',
           '| --- | --- | --- | --- | --- |']
    for r in (negatives if show_all else negatives[:30]):
        md.append(f"| {config.REGULATIONS[r['reg_id']]['name']} | {r['article_key']}"
                  f"({r['article_title']}) | {r['kic_revised_on']} | {r['change_pct']} | "
                  f"{r['law_name']} {r['law_unit']} (닮음 {r['sim_after']}) |")
    if not show_all and len(negatives) > 30:
        md.append(f'| … 외 {len(negatives) - 30}건 | | | | |')

    md += ['', '## 상위 후보 원문 대조', '']
    for r in (confirmed + rest)[:12]:
        md += [f"### {config.REGULATIONS[r['reg_id']]['name']} {r['article_key']}"
               f"({r['article_title']}) — {r['kic_revised_on']}",
               f"- 상위 법령: **{r['law_name']} {r['law_unit']}**  gain {r['gain']} "
               f"(문구 {r['gain_text']} / 규범 {r['gain_norm']})",
               f"- 구 KIC: {r['old']}", f"- 신 KIC: {r['new']}", f"- 법령: {r['law_text']}", '']
    (config.ANALYSIS / 'backtest_candidates.md').write_text('\n'.join(md), encoding='utf-8')

    # 팀원이 확정 라벨을 달 수 있게 backtest_seed.csv 와 **같은 컬럼**으로도 낸다.
    # label_status=draft 로 두고, 확정된 줄만 정답표에 옮긴다(계획서 §7).
    seed_cols = ['id', 'reg_folder', 'article_key', 'law_name', 'law_unit', 'relation_type',
                 'law_change_promulgated', 'law_change_effective', 'kic_revised_on',
                 'expected_branch', 'expected_verdict', 'label_status', 'labeled_by', 'note']
    seed_rows = []
    for i, r in enumerate(confirmed, 1):
        parts = (r['law_changed_before'].split(';')[0].split('/')
                 if r['law_changed_before'] else ['', ''])
        eff, prom = (parts + ['', ''])[:2]
        seed_rows.append({
            'id': f'C{i}', 'reg_folder': r['reg_id'], 'article_key': r['article_key'],
            'law_name': r['law_name'], 'law_unit': r['law_unit'],
            'relation_type': 'wording' if r['gain_text'] >= r['gain_norm'] else 'benchmark',
            'law_change_promulgated': _iso(prom), 'law_change_effective': _iso(eff),
            'kic_revised_on': r['kic_revised_on'], 'expected_branch': 'A',
            'expected_verdict': 'needs_change', 'label_status': 'draft', 'labeled_by': '',
            'note': f"자동 발굴(#020) gain={r['gain']} (문구 {r['gain_text']}/규범 "
                    f"{r['gain_norm']}), 내규 변경 {r['change_pct']}%. "
                    f"**짝이 맞는지 원문 확인 필요** — gain 0.1 미만은 엉뚱한 조문을 집을 수 있다"})
    for i, r in enumerate(negatives, 1):
        seed_rows.append({
            'id': f'N{i}', 'reg_folder': r['reg_id'], 'article_key': r['article_key'],
            'law_name': r['law_name'], 'law_unit': r['law_unit'],
            'relation_type': 'wording', 'law_change_promulgated': '',
            'law_change_effective': '', 'kic_revised_on': r['kic_revised_on'],
            'expected_branch': 'B', 'expected_verdict': 'no_impact',
            'label_status': 'draft', 'labeled_by': '',
            'note': f"자동 발굴(#020) 음성 사례 — 상위 법령과 가까워지지 않음(gain {r['gain']}). "
                    f"내부 사유 개정으로 본다. 갈래 B가 '문제없음'을 내야 한다"})
    path_seed = config.ANALYSIS / 'backtest_seed_candidates.csv'
    with open(path_seed, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=seed_cols)
        w.writeheader()
        w.writerows(seed_rows)
    print(f'-> {path_seed} ({len(seed_rows)}줄: 양성 {len(confirmed)} + 음성 {len(negatives)})')
    print(f'-> {path_csv}')
    for r in confirmed[:12]:
        print(f"  {r['reg_id']:26s} {r['article_key']:9s} {r['kic_revised_on']} "
              f"gain={r['gain']:.2f} <- {r['law_name']} {r['law_unit']} "
              f"[{r['law_changed_before']}]")


if __name__ == '__main__':
    main()
