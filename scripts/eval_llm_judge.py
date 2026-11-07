#!/usr/bin/env python3
"""LLM 판정 공급자 비교 (계획서 §4.6-5, §6).

목적: 검색이 올려 보낸 (KIC 조문, 법령 조문) 쌍의 관계 유형을 누가 제일 잘 맞히는지 측정해서
     공급자를 고른다. 정확도만이 아니라 비용(토큰)과 시간도 같이 잰다.
사용: python scripts/eval_llm_judge.py                       규칙 기준선만 (키 없이 됨)
      python scripts/eval_llm_judge.py --specs anthropic:claude-sonnet-5,openai:gpt-4.1-mini
      python scripts/eval_llm_judge.py --all                 .env 에 키가 있는 공급자 전부
입력: scripts/eval_retrieval.py 의 정답 집합 + 검색 상위 결과(어려운 오답)
출력: analysis/llm_judge_eval.md / .csv, 응답 캐시는 analysis/llm_cache/

**평가 쌍을 이렇게 만든다.**
  정답 쌍 : G1·G2(benchmark) · G3(wording) · G4(wording) — 사람이 원문 대조로 확인한 관계
  오답 쌍 : 같은 질의로 검색한 상위 결과 중 정답이 아닌 것. 무작위 조문이 아니라
            **검색기가 헷갈린 조문**이라야 실제 파이프라인 입력과 같다.
  오답의 정답 라벨은 'none' 이다. 여기서 'none' 을 못 내면 연결 DB에 쓰레기가 쌓인다.
"""
import csv
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

from eval_retrieval import GOLD, all_laws  # noqa: E402

from kic_agent import config, llm  # noqa: E402
from kic_agent.link import norms, semantic  # noqa: E402

# 정답 쌍의 관계 유형 (계획서 §7, #004 결과 2에서 사람이 가린 것)
RELATION = {'G1': 'benchmark', 'G2': 'benchmark', 'G3': 'wording', 'G4': 'wording'}
HARD_NEGATIVES_PER_QUERY = 2


def build_pairs(verbose=True):
    """[(쌍 id, KIC Unit, 법령 Unit, 정답 relation_type)]."""
    retriever = semantic.BM25('kiwi', True)
    pairs = []
    groups = {}
    for row in GOLD:
        groups.setdefault((row[1], row[4]), []).append(row)
    for (reg_id, as_of), rows in groups.items():
        pool = list(semantic.law_corpus(all_laws(), as_of))
        retriever.fit([u.context for u in pool])
        for gid, _, article_key, reg_version, _, law_name, targets, _ in rows:
            q = semantic.reg_article(reg_id, article_key, version=reg_version)
            if q is None:
                continue
            gold_relation = RELATION[gid.split('-')[0]]
            ranked = semantic.search(q, pool, retriever, topk=8, fitted=True)
            taken_gold, negatives = False, 0
            for _, u in ranked:
                is_gold = u.source == law_name and (u.key[0], u.key[1]) in set(targets)
                if is_gold and not taken_gold:
                    pairs.append((f'{gid}+', q, u, gold_relation))
                    taken_gold = True
                elif not is_gold and negatives < HARD_NEGATIVES_PER_QUERY:
                    pairs.append((f'{gid}-{negatives + 1}', q, u, 'none'))
                    negatives += 1
    if verbose:
        pos = sum(1 for p in pairs if p[3] != 'none')
        print(f'평가 쌍 {len(pairs)}개 (정답 {pos} / 어려운 오답 {len(pairs) - pos})')
    return pairs


# ---------- 규칙 기준선 (LLM 없이) ----------

def rule_judge(reg: semantic.Unit, law: semantic.Unit) -> dict:
    """LLM 없이 관계 유형을 찍는 기준선. 비교 대상이 있어야 LLM 값을 가늠할 수 있다.

    규범 요소가 겹치고 문자 겹침이 높으면 wording, 수치만 겹치면 benchmark,
    둘 다 약하면 none. 문턱값은 #004의 3-gram 겹침 분포(차용 84%·77%, 준용 25~40%)에서 잡았다.
    """
    a, b = norms.normalize_terms(reg.text), norms.normalize_terms(law.text)
    ga, gb = set(semantic.tok_char(a, 3)), set(semantic.tok_char(b, 3))
    overlap = len(ga & gb) / len(ga | gb) if (ga | gb) else 0.0
    quant = norms.compare(reg.text, law.text, quantities_only=True)
    if overlap >= 0.30:
        relation = 'wording'
    elif quant.score >= 0.5:
        relation = 'benchmark'
    elif overlap >= 0.15:
        relation = 'benchmark'
    else:
        relation = 'none'
    return {'relation_type': relation, 'confidence': round(min(1.0, overlap * 2), 2),
            'rationale': f'문자 3-gram 겹침 {overlap:.2f}, 규범 요소 일치 {quant.score:.2f}'}


def verify_evidence(result: dict, reg: semantic.Unit, law: semantic.Unit) -> tuple[int, int]:
    """근거 인용이 원문에 실제로 있나 (계획서 §4.11). -> (확인된 수, 전체 수)."""
    ok = total = 0
    for key, source in (('evidence_reg', reg.text), ('evidence_law', law.text)):
        for quote in result.get(key) or []:
            total += 1
            if norms.normalize_terms(quote).replace(' ', '') and \
                    _squash(quote) in _squash(source):
                ok += 1
    return ok, total


def _squash(s: str) -> str:
    import re
    return re.sub(r'\s+', '', s or '')


def run_judge(spec, pairs):
    client = llm.get_client(spec)
    rows = []
    for pid, reg, law, gold in pairs:
        prompt = llm.judge_prompt(f'{reg.source} {reg.label}({reg.title})', reg.text,
                                  f'{law.source} {law.label}', law.text)
        result = client.judge_json(llm.JUDGE_SYSTEM, prompt)
        ok, total = verify_evidence(result, reg, law)
        rows.append({'pair': pid, 'gold': gold, 'pred': result.get('relation_type', '?'),
                     'confidence': result.get('confidence', ''),
                     'evidence_ok': f'{ok}/{total}' if total else '-',
                     'rationale': (result.get('rationale') or '')[:90]})
    return rows, client.usage


def score(rows):
    n = len(rows)
    exact = sum(1 for r in rows if r['pred'] == r['gold'])
    pos = [r for r in rows if r['gold'] != 'none']
    neg = [r for r in rows if r['gold'] == 'none']
    # 관계가 있는 쌍을 'none' 이 아니라고 본 비율 / 없는 쌍을 'none' 이라고 본 비율
    recall = sum(1 for r in pos if r['pred'] != 'none') / len(pos) if pos else 0
    reject = sum(1 for r in neg if r['pred'] == 'none') / len(neg) if neg else 0
    ev = [r['evidence_ok'] for r in rows if r['evidence_ok'] != '-']
    ev_ok = sum(int(e.split('/')[0]) for e in ev)
    ev_all = sum(int(e.split('/')[1]) for e in ev)
    return {'정확도(유형)': round(exact / n, 3) if n else 0,
            '관계 탐지': round(recall, 3), '오답 거부': round(reject, 3),
            '근거 원문대조': f'{ev_ok}/{ev_all}' if ev_all else '-'}


def main():
    specs = []
    if '--specs' in sys.argv:
        specs = sys.argv[sys.argv.index('--specs') + 1].split(',')
    elif '--all' in sys.argv:
        specs = [f'{p}:{llm.PROVIDERS[p]["default"]}' for p in llm.configured_specs()]
    missing = [s for s in specs if not llm.available(s)]
    if missing:
        print(f'키가 없어 건너뜀: {", ".join(missing)}')
        specs = [s for s in specs if llm.available(s)]

    pairs = build_pairs()
    results = {}

    t0 = time.time()
    rule_rows = [{'pair': pid, 'gold': gold, **{k: v for k, v in
                                                _as_row(rule_judge(reg, law)).items()}}
                 for pid, reg, law, gold in pairs]
    results['rule(문자겹침+규범요소)'] = (rule_rows, None, time.time() - t0)

    for spec in specs:
        print(f'■ {spec}')
        t0 = time.time()
        rows, usage = run_judge(spec, pairs)
        results[spec] = (rows, usage, time.time() - t0)

    md = ['# LLM 판정 공급자 비교', '',
          f'평가 쌍 {len(pairs)}개 — 정답 쌍(관계 있음)과 **검색이 상위로 올린 어려운 오답**(none).',
          '오답을 none 으로 거부하지 못하면 연결 DB에 쓰레기가 쌓인다.', '',
          '| 판정기 | 정확도(유형) | 관계 탐지 | 오답 거부 | 근거 원문대조 | 호출 | 입력토큰 | 출력토큰 | 초 |',
          '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    csv_rows = []
    for name, (rows, usage, seconds) in results.items():
        s = score(rows)
        md.append(f"| {name} | {s['정확도(유형)']} | {s['관계 탐지']} | {s['오답 거부']} | "
                  f"{s['근거 원문대조']} | {usage.calls if usage else 0} | "
                  f"{usage.input_tokens if usage else 0} | "
                  f"{usage.output_tokens if usage else 0} | {seconds:.1f} |")
        csv_rows.append({'판정기': name, **s,
                         '호출': usage.calls if usage else 0,
                         '입력토큰': usage.input_tokens if usage else 0,
                         '출력토큰': usage.output_tokens if usage else 0,
                         '초': round(seconds, 1)})
    md += ['', '## 쌍별 판정 (+ 는 정답 쌍, - 는 어려운 오답)', '',
           '| 쌍 | 정답 | ' + ' | '.join(results) + ' |',
           '| --- | --- | ' + ' | '.join('---' for _ in results) + ' |']
    for i, (pid, _, _, gold) in enumerate(pairs):
        md.append(f'| {pid} | {gold} | '
                  + ' | '.join(results[n][0][i]['pred'] for n in results) + ' |')
    if not specs:
        md += ['', '> LLM 공급자 키가 없어 규칙 기준선만 돌렸다. `.env` 에 ANTHROPIC_API_KEY /',
               '> OPENAI_API_KEY / GOOGLE_API_KEY 중 하나를 넣고 `--all` 로 다시 돌리면 비교된다.']

    (config.ANALYSIS / 'llm_judge_eval.md').write_text('\n'.join(md), encoding='utf-8')
    with open(config.ANALYSIS / 'llm_judge_eval.csv', 'w', newline='',
              encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(csv_rows[0].keys()))
        w.writeheader()
        w.writerows(csv_rows)
    print('\n'.join(md))


def _as_row(result):
    return {'pred': result.get('relation_type', '?'), 'confidence': result.get('confidence', ''),
            'evidence_ok': '-', 'rationale': (result.get('rationale') or '')[:90]}


if __name__ == '__main__':
    main()
