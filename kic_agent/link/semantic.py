"""의미 검색: KIC 조문 -> 관련 법령 조문 (B13, 계획서 §4.6).

목적: 내규 본문에 법령명이 적혀 있지 않은 연결(준용·문구 차용)을 찾는다. 명시적 인용(B3)이
     못 잡는 G1·G2·G3·G4가 여기 대상이다.
사용: `from kic_agent.link import semantic`
      `pool = semantic.law_corpus(['국가공무원 복무규정', ...], as_of='20240702')`
      `semantic.search(query_unit, pool, retriever, topk=20)`
입력: data/kic.db(내규 조문), data/law/(법령 본문), config/law_pool.json(분야별 풀)
출력: [(점수, Unit)] 순위

**검색기를 갈아 끼울 수 있게 만들었다.** 어느 조합이 제일 나은지는 측정해서 고른다
(`scripts/eval_retrieval.py`, 결과는 DEVLOG #015).
토크나이저: 문자 n-gram / 공백 / Kiwi 형태소.  점수: BM25 / 문자 TF-IDF / 임베딩 / 규범 요소.
여러 개를 RRF로 합칠 수 있다.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field as dc_field
from functools import lru_cache

from .. import config
from ..parse import law_json
from ..parse.regulation_pdf import parse, split_hang, version_date
from . import norms

DELETED = re.compile(r'^\s*(①|②|③|④|⑤|⑥|⑦|⑧|⑨|⑩|<\d+>)?\s*삭제')


# ---------- 검색 단위 ----------

@dataclass
class Unit:
    """검색 대상 한 조각. 양쪽(내규·법령) 모두 같은 모양으로 담는다."""
    side: str                 # 'reg' | 'law'
    source: str               # reg_id 또는 법령명
    label: str                # '제20조 제5항'
    text: str                 # 원문
    title: str = ''           # 조문 제목
    law_id: str | None = None
    key: tuple = ()
    version: str = ''

    @property
    def context(self) -> str:
        """`[규정명] 제N조(제목) 본문` — 앞에 문맥을 붙인다 (계획서 §4.6-1)."""
        name = config.REGULATIONS.get(self.source, {}).get('name', self.source)
        head = f'[{name}] {self.label}'
        if self.title:
            head += f'({self.title})'
        return f'{head} {self.text}'

    def ident(self) -> tuple:
        return (self.side, self.source, self.key)


def _useful(text: str) -> bool:
    body = re.sub(r'<[^>]*>', '', text or '').strip()
    return len(re.sub(r'\s+', '', body)) >= 12 and not DELETED.match(body)


@lru_cache(maxsize=64)
def law_corpus(law_names: tuple[str, ...], as_of: str = '') -> tuple[Unit, ...]:
    """법령 풀 -> 항·호 단위 Unit 목록. `as_of`(YYYYMMDD)면 그 시점 시행 버전을 쓴다."""
    out: list[Unit] = []
    for name in law_names:
        version = (law_json.version_on(name, as_of) if as_of
                   else (law_json.load(law_json.versions(name)[-1][2])
                         if law_json.versions(name) else None))
        if version is None:
            continue
        for u in version.units:
            if not _useful(u.text):
                continue
            out.append(Unit(side='law', source=version.name or name, label=u.label,
                            text=u.body, title=u.jo_title, law_id=version.law_id,
                            key=u.key, version=version.effective))
    return tuple(out)


def reg_units(reg_id: str, version: str | None = None, strict: bool = False) -> list[Unit]:
    """내규 한 버전의 조문 -> Unit 목록. version 은 'YYYY-MM'. 없으면 최신판.

    `strict=True` 면 그 시점에 버전이 없으면 **빈 목록**을 돌려준다. 재생에 필수다 —
    느슨하게 두면 2021-05-18 재생에서 2022-05에 제정된 이해충돌 세칙이 후보에 섞여
    '그때 없던 내규'를 찾아낸 것처럼 보였다(#016 재생 누수).
    """
    pdfs = sorted((version_date(p.name), p) for p in (config.DATA / reg_id).glob('*.pdf')
                  if version_date(p.name))
    if not pdfs:
        return []
    available = [p for v, p in pdfs if version is None or v <= version]
    if not available:
        if strict:
            return []
        available = [pdfs[0][1]]
    pick = available[-1]
    ver = version_date(pick.name)
    parsed = parse(pick)
    out = []
    for key in parsed['order']:
        art = parsed['articles'][key]
        for hang, text in split_hang(art['text']):
            if not _useful(text):
                continue
            label = key + (f' 제{hang}항' if hang else '')
            out.append(Unit(side='reg', source=reg_id, label=label, text=text,
                            title=art['title'], key=(key, hang), version=ver))
    return out


def reg_article(reg_id: str, article_key: str, version: str | None = None) -> Unit | None:
    """조문 하나를 항까지 이어 붙인 Unit (준용 관계는 조문 단위로 맞댄다)."""
    units = [u for u in reg_units(reg_id, version) if u.key[0] == article_key]
    if not units:
        return None
    return Unit(side='reg', source=reg_id, label=article_key,
                text=''.join(u.text for u in units), title=units[0].title,
                key=(article_key, 0), version=units[0].version)


def field_pool(reg_id: str) -> tuple[str, ...]:
    """규정 -> 그 분야의 후보 법령 이름들 (계획서 §4.6-2). 받아 둔 것만 돌려준다."""
    from .explicit import vocabulary
    field = config.REGULATIONS.get(reg_id, {}).get('field', '')
    names = vocabulary()['fields'].get(field, [])
    return tuple(n for n in names if law_json.versions(n))


# ---------- 토크나이저 ----------

def tok_char(text: str, n: int = 3) -> list[str]:
    s = re.sub(r'\s+', '', text)
    return [s[i:i + n] for i in range(max(0, len(s) - n + 1))]


def tok_space(text: str) -> list[str]:
    return [t for t in re.split(r'[\s,.·ㆍ()「」\[\]]+', text) if t]


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi
    return Kiwi()


def tok_kiwi(text: str) -> list[str]:
    """Kiwi 형태소 중 내용어만 (명사·동사·형용사·부사·숫자). 조사·어미를 떼어 낸다."""
    keep = ('NNG', 'NNP', 'NNB', 'NR', 'NP', 'VV', 'VA', 'MAG', 'MAJ', 'MM', 'SN', 'SL')
    return [t.form for t in _kiwi().tokenize(text) if t.tag in keep]


TOKENIZERS = {'char3': tok_char, 'space': tok_space, 'kiwi': tok_kiwi}


# ---------- 점수 매기기 ----------

class Retriever:
    """문서 묶음을 받아 질의마다 점수를 돌려준다."""
    name = 'base'

    def fit(self, docs: list[str]):
        self.docs = docs
        return self

    def scores(self, query: str) -> list[float]:
        raise NotImplementedError


class BM25(Retriever):
    def __init__(self, tokenizer='kiwi', normalize=True):
        self.tok = TOKENIZERS[tokenizer] if isinstance(tokenizer, str) else tokenizer
        self.normalize = normalize
        self.name = f'bm25-{tokenizer}' + ('-norm' if normalize else '')

    def _prep(self, text):
        return self.tok(norms.normalize_terms(text) if self.normalize else text)

    def fit(self, docs):
        from rank_bm25 import BM25Okapi
        self.model = BM25Okapi([self._prep(d) for d in docs])
        return self

    def scores(self, query):
        return list(self.model.get_scores(self._prep(query)))


class TfidfChar(Retriever):
    """문자 n-gram TF-IDF 코사인. #004의 '3-gram 겹침' 지표를 제대로 만든 것."""

    def __init__(self, n=3, normalize=True):
        self.n, self.normalize = n, normalize
        self.name = f'tfidf-char{n}' + ('-norm' if normalize else '')

    def _prep(self, text):
        return tok_char(norms.normalize_terms(text) if self.normalize else text, self.n)

    def fit(self, docs):
        self.vecs = [Counter(self._prep(d)) for d in docs]
        df = Counter()
        for v in self.vecs:
            df.update(v.keys())
        n = len(docs) or 1
        self.idf = {t: math.log(1 + n / (1 + c)) for t, c in df.items()}
        self.norms_ = [self._norm(v) for v in self.vecs]
        return self

    def _norm(self, vec):
        return math.sqrt(sum((c * self.idf.get(t, 0)) ** 2 for t, c in vec.items())) or 1e-9

    def scores(self, query):
        q = Counter(self._prep(query))
        qn = self._norm(q)
        out = []
        for vec, dn in zip(self.vecs, self.norms_):
            small, big = (q, vec) if len(q) < len(vec) else (vec, q)
            dot = sum(c * big.get(t, 0) * self.idf.get(t, 0) ** 2 for t, c in small.items())
            out.append(dot / (qn * dn))
        return out


class NormElements(Retriever):
    """규범 요소(나이·기간·시간·금액·비율) 자카드. 수치가 같으면 문장이 달라도 끌어올린다."""
    name = 'norm-elements'

    def fit(self, docs):
        self.sets = [norms.elements(d).quantities() for d in docs]
        return self

    def scores(self, query):
        q = norms.elements(query).quantities()
        if not q:
            return [0.0] * len(self.sets)
        return [len(q & s) / len(q | s) if (q | s) else 0.0 for s in self.sets]


class Embedding(Retriever):
    """HuggingFace 문장 임베딩 코사인. transformers 로 평균 풀링한다."""

    def __init__(self, model_name: str, prefix_query: str = '', prefix_doc: str = '',
                 batch: int = 32, max_len: int = 256):
        self.model_name, self.batch, self.max_len = model_name, batch, max_len
        self.pq, self.pd = prefix_query, prefix_doc
        self.name = 'embed-' + model_name.split('/')[-1]

    def _load(self):
        import torch
        from transformers import AutoModel, AutoTokenizer
        if not hasattr(self, 'model'):
            self.tokenizer = AutoTokenizer.from_pretrained(self.model_name)
            self.model = AutoModel.from_pretrained(self.model_name).eval()
            self.torch = torch
        return self

    def _encode(self, texts: list[str]):
        self._load()
        import numpy as np
        out = []
        for i in range(0, len(texts), self.batch):
            chunk = texts[i:i + self.batch]
            enc = self.tokenizer(chunk, padding=True, truncation=True,
                                 max_length=self.max_len, return_tensors='pt')
            with self.torch.no_grad():
                hidden = self.model(**enc).last_hidden_state
            mask = enc['attention_mask'].unsqueeze(-1).float()
            vec = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            vec = self.torch.nn.functional.normalize(vec, dim=-1)
            out.append(vec.numpy())
        return np.vstack(out)

    def fit(self, docs):
        self.matrix = self._encode([self.pd + d for d in docs])
        return self

    def scores(self, query):
        q = self._encode([self.pq + query])[0]
        return list(self.matrix @ q)


class RRF(Retriever):
    """여러 검색기의 순위를 Reciprocal Rank Fusion 으로 합친다 (계획서 §4.6-3)."""

    def __init__(self, parts: list[Retriever], k: int = 60, weights=None):
        self.parts, self.k = parts, k
        self.weights = weights or [1.0] * len(parts)
        self.name = 'rrf(' + '+'.join(p.name for p in parts) + ')'

    def fit(self, docs):
        for p in self.parts:
            p.fit(docs)
        self.n = len(docs)
        return self

    def scores(self, query):
        total = [0.0] * self.n
        for part, weight in zip(self.parts, self.weights):
            for i, rank in enumerate(_rank(part.scores(query))):
                total[i] += weight / (self.k + rank + 1)
        return total


def _rank(scores: list[float]) -> list[int]:
    """점수 -> 각 문서의 0부터 시작하는 등수."""
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    rank = [0] * len(scores)
    for position, i in enumerate(order):
        rank[i] = position
    return rank


# ---------- 검색 ----------

def search(query: Unit | str, pool: list[Unit] | tuple[Unit, ...], retriever: Retriever,
           topk: int = 20, fitted: bool = False) -> list[tuple[float, Unit]]:
    pool = list(pool)
    if not fitted:
        retriever.fit([u.context for u in pool])
    text = query.context if isinstance(query, Unit) else query
    scores = retriever.scores(text)
    ranked = sorted(zip(scores, pool), key=lambda x: -x[0])
    return ranked[:topk]


def default_retriever() -> Retriever:
    """측정해서 고른 기본 검색기 (#015).

    문자 3-gram BM25 + 용어 정규화. 형태소(Kiwi)와 성능이 같은데 의존성이 없고 15배 빠르다.
    임베딩은 이 과제에서 어휘 검색을 넘지 못했다(#015 표).
    """
    return BM25('char3', True)


# ---------- 연결 후보 만들기 (계획서 §4.6-6) ----------

@dataclass
class Candidate:
    reg_id: str
    article_key: str
    law_name: str
    law_id: str | None
    jo: int
    jo_branch: int
    hang_law: int | None
    relation_type: str
    score: float
    rank: int
    confidence: float
    rationale: str
    evidence_reg: str
    evidence_law: str


def rule_relation(reg_text: str, law_text: str) -> tuple[str, float, str]:
    """LLM 없이 관계 유형을 찍는 기준선 -> (relation_type, 확신도, 근거 한 줄).

    문턱값은 #004의 3-gram 겹침 분포에서 잡았다(문구 차용 84%·77%, 준용 25~40%).
    **한계를 알고 쓴다**: #015 측정에서 오답 거부는 1.0이지만 실제 관계 8건 중 3건을
    'none'으로 버렸다. LLM 키가 있으면 `kic_agent.llm.judge_json` 으로 대체한다.
    """
    a, b = norms.normalize_terms(reg_text), norms.normalize_terms(law_text)
    ga, gb = set(tok_char(a, 3)), set(tok_char(b, 3))
    overlap = len(ga & gb) / len(ga | gb) if (ga | gb) else 0.0
    quant = norms.compare(reg_text, law_text, quantities_only=True)
    if overlap >= 0.30:
        relation = 'wording'
    elif quant.score >= 0.5 or overlap >= 0.15:
        relation = 'benchmark'
    else:
        relation = 'none'
    return (relation, round(min(1.0, overlap * 2), 2),
            f'문자 3-gram 겹침 {overlap:.2f}, 규범 요소 일치 {quant.score:.2f}')


def propose_links(reg_id: str, version: str | None = None, topk: int = 5,
                  retriever: Retriever | None = None,
                  judge=None, pool_names: tuple[str, ...] | None = None) -> list[Candidate]:
    """내규 한 버전의 조문마다 상위 후보를 찾아 관계가 있다고 본 것만 돌려준다.

    `judge(reg_text, law_text) -> (relation_type, confidence, rationale)` 를 갈아 끼울 수 있다.
    기본은 규칙(`rule_relation`). LLM 키가 있으면 LLM 판정으로 바꾼다.
    `relation_type == 'none'` 은 버린다 — 안 버리면 연결 DB가 쓰레기로 찬다.
    """
    retriever = retriever or default_retriever()
    judge = judge or rule_relation
    names = pool_names or field_pool(reg_id)
    if not names:
        return []
    pool = list(law_corpus(names, ''))
    retriever.fit([u.context for u in pool])
    out: list[Candidate] = []
    seen_articles = {u.key[0] for u in reg_units(reg_id, version)}
    for article_key in sorted(seen_articles, key=_article_order):
        query = reg_article(reg_id, article_key, version)
        if query is None or not _useful(query.text):
            continue
        for rank, (score, unit) in enumerate(search(query, pool, retriever, topk, fitted=True), 1):
            relation, confidence, why = judge(query.text, unit.text)
            if relation == 'none':
                continue
            out.append(Candidate(
                reg_id=reg_id, article_key=article_key, law_name=unit.source,
                law_id=unit.law_id, jo=unit.key[0], jo_branch=unit.key[1],
                hang_law=unit.key[2] or None, relation_type=relation, score=round(score, 3),
                rank=rank, confidence=confidence,
                rationale=f'{rank}위(점수 {score:.2f}), {why}',
                evidence_reg=query.text[:300], evidence_law=unit.text[:300]))
    return out


def _article_order(key: str) -> tuple[int, int]:
    m = re.match(r'제(\d+)조(?:의(\d+))?', key)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (9999, 0)


@lru_cache(maxsize=1)
def vocabulary_names() -> tuple[str, ...]:
    """연결 DB 어휘의 법령명들. 갈래 C의 '인용 그래프' 점수에 쓴다."""
    from .explicit import vocabulary
    return tuple(vocabulary()['laws'])
