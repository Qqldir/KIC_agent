#!/usr/bin/env python3
"""의미 검색 변형별 성능 비교 (B13, 계획서 §4.6 완료 기준).

목적: '어떤 검색기가 제일 나은가'를 짐작하지 않고 측정해서 고른다.
     토크나이저(문자 n-gram / 공백 / Kiwi 형태소) × 점수(BM25 / TF-IDF / 임베딩 / 규범 요소)
     × 용어 정규화 유무 × RRF 조합을 같은 정답 집합에 돌린다.
사용: python scripts/eval_retrieval.py                 분야 풀, 임베딩 빼고 (빠름)
      python scripts/eval_retrieval.py --pool-all      받아 둔 법령 32개 전체 (어려운 조건)
      python scripts/eval_retrieval.py --embed         임베딩 포함 (HuggingFace 모델 내려받음)
      python scripts/eval_retrieval.py --embed --only bm25-kiwi-norm,embed-KURE-v1
입력: data/law/(법령 본문), data/<규정>/(내규 PDF), config/law_pool.json
출력: analysis/retrieval_eval.md, analysis/retrieval_eval.csv

**평가 조건을 일부러 어렵게 잡았다.**
  - 질의는 **개정 전** KIC 조문이다. G1이면 휴가세칙 2024-01판('5세 이하', '24개월')으로
    2024-07-02 시행 복무규정 제20조⑤('8세 이하', '36개월')를 찾아야 한다. 수치가 이미 같으면
    규범 요소만으로 쉽게 맞아 버려서, 실제 운영(아직 반영 전)과 다른 쉬운 시험이 된다.
  - 후보 풀은 분야별 법령 전체의 항·호 단위다(수천 개). #004처럼 사람이 고른 두 조문을
    맞대는 것이 아니다.
  - 법령 버전은 그 시점 시행분을 쓴다(재생과 같은 조건).
"""
import csv
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config  # noqa: E402
from kic_agent.link import semantic  # noqa: E402

# ---------- 정답 집합 ----------
# (id, reg_id, 조문키, KIC 버전, 법령 시점, 법령명, 조 단위 정답, 항 단위 정답|None)
# 정답은 (조, 가지)로 적는다 — 그 조문의 항·호 중 하나라도 걸리면 맞은 것으로 센다.
#
# 근거와 정답을 정한 방식 (#015에서 원문 대조):
#  G1·G2  휴가세칙 제18·17조 ↔ 복무규정 제20조 (#004 결과 2). 질의는 **개정 전** KIC 판.
#  G3     #004는 '보안세칙 제14~19조 ← 보안업무규정 제8·9조 등'으로 뭉뚱그렸다. 원문을 보니
#         제14조(비밀취급인가권자) ↔ 제9조(비밀·암호자재취급 인가권자),
#         제15조(인가 대상)·제16조(인가 및 관리)·제18조(인가 해제) ↔ 제10조(인가 및 인가해제)가
#         대응한다. 제17조(서약)·제19조(인가증 재발급)는 보안업무규정에 대응 조문이 확인되지
#         않아 **정답표에서 뺐다** — 정답이 없는 질의를 넣으면 지표가 거짓으로 낮아진다.
#         용어 일괄 변경이라 제8조(비밀·암호자재의 취급)도 맞는 것으로 인정한다.
#  G4     2022-05 제정판 세칙에는 제14·15조가 아예 없다(그게 G4의 요점이다). 검색 평가는
#         조문이 생긴 **2025-01판**을 질의로 쓴다. 법 제21·22조는 제정 이후 바뀌지 않았다.
GOLD = [
    ('G1', 'vacation_rule', '제18조', '2024-01', '20240702',
     '국가공무원 복무규정', [(20, 0)], [(20, 0, 5)]),
    ('G2', 'vacation_rule', '제17조', '2025-02', '20250722',
     '국가공무원 복무규정', [(20, 0)], [(20, 0, 4)]),
    ('G3-14', 'security_rule', '제14조', '2021-03', '20200215',
     '보안업무규정', [(8, 0), (9, 0), (10, 0)], None),
    ('G3-15', 'security_rule', '제15조', '2021-03', '20200215',
     '보안업무규정', [(8, 0), (9, 0), (10, 0)], None),
    ('G3-16', 'security_rule', '제16조', '2021-03', '20200215',
     '보안업무규정', [(8, 0), (9, 0), (10, 0)], None),
    ('G3-18', 'security_rule', '제18조', '2021-03', '20200215',
     '보안업무규정', [(8, 0), (9, 0), (10, 0)], None),
    ('G4-14', 'conflict_prevention_rule', '제14조', '2025-01', '20220519',
     '공직자의 이해충돌 방지법', [(21, 0)], None),
    ('G4-15', 'conflict_prevention_rule', '제15조', '2025-01', '20220519',
     '공직자의 이해충돌 방지법', [(22, 0)], [(22, 0, 1), (22, 0, 2), (22, 0, 3)]),
]

KS = (1, 5, 10, 20)


def build_variants(with_embed: bool) -> list:
    from kic_agent.link.semantic import RRF, BM25, Embedding, NormElements, TfidfChar
    bm_kiwi = BM25('kiwi', True)
    tfidf = TfidfChar(3, True)
    norm_el = NormElements()
    variants = [
        BM25('char3', False),
        BM25('char3', True),
        BM25('space', True),
        BM25('kiwi', False),
        bm_kiwi,
        tfidf,
        norm_el,
        RRF([BM25('kiwi', True), NormElements()]),
        RRF([BM25('kiwi', True), TfidfChar(3, True)]),
        RRF([BM25('kiwi', True), TfidfChar(3, True), NormElements()]),
    ]
    if with_embed:
        models = [
            Embedding('jhgan/ko-sroberta-multitask'),
            Embedding('intfloat/multilingual-e5-base',
                      prefix_query='query: ', prefix_doc='passage: '),
            Embedding('nlpai-lab/KURE-v1'),
        ]
        variants += models
        for m in models:
            variants.append(RRF([BM25('kiwi', True), m]))
        variants.append(RRF([BM25('kiwi', True), models[-1], NormElements()]))
    return variants


def all_laws() -> tuple[str, ...]:
    """받아 둔 법령 전체. 분야 풀로 좁히는 것이 실제로 필요한지 보려고 쓴다."""
    from kic_agent.link.explicit import vocabulary
    from kic_agent.parse import law_json
    return tuple(n for n in vocabulary()['laws'] if law_json.versions(n))


def evaluate(variants, pool_mode='field', verbose=True) -> dict:
    """변형별 {metric: value}. 질의를 (풀, as_of)로 묶어 말뭉치를 한 번만 만든다.

    pool_mode='field' 는 계획서 §4.6-2의 분야별 좁히기, 'all' 은 받아 둔 법령 전체다.
    """
    groups: dict[tuple, list] = {}
    for row in GOLD:
        groups.setdefault((row[1], row[4]), []).append(row)

    per_query: dict[str, dict[str, int | None]] = {}   # variant -> {gold_id: 1부터 센 등수}
    strict_rank: dict[str, dict[str, int | None]] = {}  # 항 단위 정답의 등수
    pool_sizes = {}
    for (reg_id, as_of), rows in groups.items():
        names = semantic.field_pool(reg_id) if pool_mode == 'field' else all_laws()
        pool = list(semantic.law_corpus(names, as_of))
        pool_sizes[(reg_id, as_of)] = (len(names), len(pool))
        if verbose:
            print(f'[{reg_id} @ {as_of}] 후보 법령 {len(names)}개 / 단위 {len(pool)}개')
        docs = [u.context for u in pool]
        queries = []
        for gid, _, article_key, reg_version, _, law_name, targets, strict in rows:
            q = semantic.reg_article(reg_id, article_key, version=reg_version)
            if q is None:
                print(f'  ! {gid}: {article_key} ({reg_version}판) 를 못 찾음')
                continue
            queries.append((gid, q, law_name, set(targets),
                            set(strict) if strict else None))
        for variant in variants:
            t0 = time.time()
            variant.fit(docs)
            for gid, q, law_name, targets, strict in queries:
                scores = variant.scores(q.context)
                order = sorted(range(len(pool)), key=lambda i: -scores[i])
                rank = rank_strict = None
                for position, i in enumerate(order, start=1):
                    u = pool[i]
                    if u.source != law_name:
                        continue
                    if rank is None and (u.key[0], u.key[1]) in targets:
                        rank = position
                    if strict and rank_strict is None and u.key[:3] in strict:
                        rank_strict = position
                    if rank is not None and (rank_strict is not None or not strict):
                        break
                per_query.setdefault(variant.name, {})[gid] = rank
                strict_rank.setdefault(variant.name, {})[gid] = (
                    rank_strict if strict else None)
            if verbose:
                print(f'   {variant.name:38s} {time.time() - t0:6.1f}초')
    return per_query, strict_rank, pool_sizes


def _ym(yyyymmdd: str) -> str:
    return f'{yyyymmdd[:4]}-{yyyymmdd[4:6]}'


def summarize(per_query: dict, strict_rank: dict | None = None) -> list[dict]:
    out = []
    for name, ranks in per_query.items():
        values = list(ranks.values())
        row = {'variant': name, 'queries': len(values)}
        for k in KS:
            hit = sum(1 for r in values if r is not None and r <= k)
            row[f'recall@{k}'] = round(hit / len(values), 3) if values else 0
        mrr = sum(1 / r for r in values if r) / len(values) if values else 0
        row['MRR'] = round(mrr, 3)
        found = [r for r in values if r]
        row['median_rank'] = sorted(found)[len(found) // 2] if found else ''
        row['missed'] = ','.join(g for g, r in ranks.items() if r is None or r > 20)
        if strict_rank:
            sv = [r for g, r in strict_rank.get(name, {}).items() if r is not None or
                  g in {x[0] for x in GOLD if x[7]}]
            sv = [r for r in sv]
            if sv:
                row['항recall@5'] = round(sum(1 for r in sv if r and r <= 5) / len(sv), 3)
                row['항MRR'] = round(sum(1 / r for r in sv if r) / len(sv), 3)
        out.append(row)
    return sorted(out, key=lambda r: (-r.get('항MRR', 0), -r['recall@5'], -r['MRR']))


def main():
    with_embed = '--embed' in sys.argv
    only = None
    if '--only' in sys.argv:
        only = set(sys.argv[sys.argv.index('--only') + 1].split(','))
    pool_mode = 'all' if '--pool-all' in sys.argv else 'field'
    variants = [v for v in build_variants(with_embed) if only is None or v.name in only]
    print(f'변형 {len(variants)}개, 질의 {len(GOLD)}개, 후보 풀 = {pool_mode}\n')
    per_query, strict_rank, pool_sizes = evaluate(variants, pool_mode)
    rows = summarize(per_query, strict_rank)

    suffix = '_all' if pool_mode == 'all' else ''
    csv_path = config.ANALYSIS / f'retrieval_eval{suffix}.csv'
    with open(csv_path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    md = [f'# 의미 검색 변형별 성능 (B13) — 후보 풀 = {pool_mode}', '',
          f'질의 {len(GOLD)}개 (G1·G2·G3 6건·G4 2건). 질의는 **개정 전** KIC 조문,',
          '후보는 분야별 법령 전체의 항·호 단위, 법령 버전은 그 시점 시행분.', '',
          '| 분야 풀 | 법령 수 | 후보 단위 수 |', '| --- | --- | --- |']
    md += [f'| {reg_id} @ {as_of} | {n} | {m} |' for (reg_id, as_of), (n, m) in pool_sizes.items()]
    md += ['', '## 결과 (recall@5 내림차순)', '',
           '조 단위 = 정답 조문의 아무 항이나 걸리면 정답. '
           '항 단위 = 지정한 항(G1 제20조⑤ 등 3건)까지 맞아야 정답.', '',
           '| 검색기 | recall@1 | recall@5 | recall@10 | recall@20 | MRR | 중앙 등수 '
           '| 항recall@5 | 항MRR | 놓친 질의 |',
           '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    md += [f"| {r['variant']} | {r['recall@1']} | {r['recall@5']} | {r['recall@10']} | "
           f"{r['recall@20']} | {r['MRR']} | {r['median_rank']} | "
           f"{r.get('항recall@5', '-')} | {r.get('항MRR', '-')} | {r['missed'] or '-'} |"
           for r in rows]
    md += ['', '## 질의별 등수 (1이 제일 좋다, 빈칸은 20위 밖)', '',
           '| 검색기 | ' + ' | '.join(g[0] for g in GOLD) + ' |',
           '| --- | ' + ' | '.join('---' for _ in GOLD) + ' |']
    for r in rows:
        ranks = per_query[r['variant']]
        md.append(f"| {r['variant']} | "
                  + ' | '.join(str(ranks.get(g[0]) or '-') for g in GOLD) + ' |')
    (config.ANALYSIS / f'retrieval_eval{suffix}.md').write_text('\n'.join(md), encoding='utf-8')

    print('\n' + '\n'.join(md[md.index('## 결과 (recall@5 내림차순)'):]))
    print(f'\n-> {csv_path}')


if __name__ == '__main__':
    main()
