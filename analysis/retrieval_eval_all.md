# 의미 검색 변형별 성능 (B13) — 후보 풀 = all

질의 8개 (G1·G2·G3 6건·G4 2건). 질의는 **개정 전** KIC 조문,
후보는 분야별 법령 전체의 항·호 단위, 법령 버전은 그 시점 시행분.

| 분야 풀 | 법령 수 | 후보 단위 수 |
| --- | --- | --- |
| vacation_rule @ 20240702 | 32 | 2216 |
| vacation_rule @ 20250722 | 32 | 2309 |
| security_rule @ 20200215 | 32 | 1060 |
| conflict_prevention_rule @ 20220519 | 32 | 1423 |

## 결과 (recall@5 내림차순)

조 단위 = 정답 조문의 아무 항이나 걸리면 정답. 항 단위 = 지정한 항(G1 제20조⑤ 등 3건)까지 맞아야 정답.

| 검색기 | recall@1 | recall@5 | recall@10 | recall@20 | MRR | 중앙 등수 | 항recall@5 | 항MRR | 놓친 질의 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bm25-char3-norm | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1 | 1.0 | 1.0 | - |
| bm25-kiwi-norm | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1 | 1.0 | 1.0 | - |
| embed-multilingual-e5-base | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1 | 1.0 | 1.0 | - |
| rrf(bm25-kiwi-norm+embed-ko-sroberta-multitask) | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1 | 1.0 | 1.0 | - |
| rrf(bm25-kiwi-norm+embed-multilingual-e5-base) | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1 | 1.0 | 1.0 | - |
| embed-ko-sroberta-multitask | 0.75 | 1.0 | 1.0 | 1.0 | 0.854 | 1 | 1.0 | 1.0 | - |

## 질의별 등수 (1이 제일 좋다, 빈칸은 20위 밖)

| 검색기 | G1 | G2 | G3-14 | G3-15 | G3-16 | G3-18 | G4-14 | G4-15 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bm25-char3-norm | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| bm25-kiwi-norm | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| embed-multilingual-e5-base | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| rrf(bm25-kiwi-norm+embed-ko-sroberta-multitask) | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| rrf(bm25-kiwi-norm+embed-multilingual-e5-base) | 1 | 1 | 1 | 1 | 1 | 1 | 1 | 1 |
| embed-ko-sroberta-multitask | 1 | 1 | 1 | 1 | 3 | 2 | 1 | 1 |