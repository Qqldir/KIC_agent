# LLM 판정 공급자 비교

평가 쌍 14개 — 정답 쌍(관계 있음)과 **검색이 상위로 올린 어려운 오답**(none).
오답을 none 으로 거부하지 못하면 연결 DB에 쓰레기가 쌓인다.

| 판정기 | 정확도(유형) | 관계 탐지 | 오답 거부 | 근거 원문대조 | 호출 | 입력토큰 | 출력토큰 | 초 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rule(문자겹침+규범요소) | 0.643 | 0.625 | 1.0 | - | 0 | 0 | 0 | 0.0 |

## 쌍별 판정 (+ 는 정답 쌍, - 는 어려운 오답)

| 쌍 | 정답 | rule(문자겹침+규범요소) |
| --- | --- | --- |
| G1+ | benchmark | wording |
| G1-1 | none | none |
| G1-2 | none | none |
| G2+ | benchmark | benchmark |
| G3-14+ | wording | benchmark |
| G3-15+ | wording | none |
| G3-16+ | wording | none |
| G3-18+ | wording | none |
| G4-14+ | wording | wording |
| G4-14-1 | none | none |
| G4-14-2 | none | none |
| G4-15+ | wording | wording |
| G4-15-1 | none | none |
| G4-15-2 | none | none |

> LLM 공급자 키가 없어 규칙 기준선만 돌렸다. `.env` 에 ANTHROPIC_API_KEY /
> OPENAI_API_KEY / GOOGLE_API_KEY 중 하나를 넣고 `--all` 로 다시 돌리면 비교된다.