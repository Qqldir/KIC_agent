"""명시적 인용 추출 (B3, 계획서 §4.4) — 연결 DB의 자동 확정분.

목적: KIC 내규 조문이 글로 밝혀 놓은 상위 법령·내규 참조를 뽑아 `links`에 넣는다.
     법령이 바뀔 때 '어느 KIC 조문이 영향받나'를 바로 조회할 수 있게 하는 첫 경로다.
사용: `from kic_agent.link.explicit import extract_citations, extract_regulation`
      python -m kic_agent.link.explicit            # 받아 둔 8개 규정 최신판 요약
      python -m kic_agent.link.explicit --db       # data/kic.db 의 links 에 적재
입력: 내규 PDF (regulation_pdf.parse 결과), config/law_pool.json 의 법령명 어휘
출력: Citation 목록 / links 행

**법제처에 없는 쪽만 정규식으로 뽑는다.** 법령↔법령 인용은 법제처 `lsDelegated`가
`조항호목`까지 구조화해 주므로(#009) 우리가 할 일이 아니다. 여기서 다루는 것은 KIC 내규 PDF다.

원문에서 확인한 표기 다섯 가지 (#011):
  1. 「공직자의 이해충돌 방지법」            꺾쇠 — 법령인지 내규인지만 가리면 된다
  2. 한국투자공사법(이하“공사법”이라 한다)   꺾쇠 없는 맨 법령명 + 별칭 정의
  3. 같은 법 시행령(이하 “영”이라 한다) / 동법 시행령 제10조   앞에 나온 법령을 가리키는 말
  4. 법 제2조제6호아목 / 영 제31조 / 공사법 제26조             별칭으로 쓴 짧은 참조
  5. 직제규정 제3조(조직편제) 제4항          내규 → 내규
  그리고 `법 제5조제1항, 제6조, 제8조제1항ㆍ제2항`처럼 앞 참조에 이어 붙는 열거.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field as dc_field
from functools import lru_cache

from .. import config
from ..parse.regulation_pdf import parse, split_hang, version_date

# ---------- 어휘 ----------


@lru_cache(maxsize=1)
def vocabulary() -> dict:
    """config/law_pool.json -> {laws, aliases, fields}. 법령명은 공백을 지운 형태로도 색인한다."""
    data = json.loads(config.LAW_POOL.read_text(encoding='utf-8'))
    laws = {k: v for k, v in data['laws'].items()}
    aliases = {k: v for k, v in data.get('aliases', {}).items() if not k.startswith('_')}
    # 법제처가 준 법령명약칭도 별칭으로 쓴다
    for name, info in laws.items():
        short = (info or {}).get('short_name')
        if short:
            aliases.setdefault(short, name)
    by_nospace = {nospace(k): k for k in laws}
    return {'laws': laws, 'aliases': aliases, 'by_nospace': by_nospace,
            'fields': data.get('fields', {})}


def nospace(s: str) -> str:
    return re.sub(r'\s+', '', s or '')


def _squeeze(text: str) -> tuple[str, list[int]]:
    """공백을 지운 글과, 그 글의 i번째 글자가 원문 몇 번째였는지 적은 표.

    내규 원문은 줄바꿈 때문에 `공공기관의운영에관한법률`처럼 띄어쓰기가 사라지거나
    `자본시장과 금융투자업에 관한 법률 시행령`처럼 길게 띄어 있다. 사전의 법령명과 맞추려면
    양쪽 공백을 지우고 비교한 뒤 원문 위치로 되돌려야 한다.
    """
    chars, idx = [], []
    for i, ch in enumerate(text):
        if not ch.isspace():
            chars.append(ch)
            idx.append(i)
    return ''.join(chars), idx


def _find_names(text: str, names: dict[str, str]) -> list[tuple[int, int, str, str]]:
    """사전의 이름들을 원문에서 찾는다 -> [(시작, 끝, 원문표기, 표준이름)] 긴 이름 우선, 겹치면 하나만.

    정규식 스캔(`finditer`)으로는 안 된다. 비탐욕 패턴이 가장 왼쪽 매치를 먼저 삼켜
    `은 한국투자공사법`을 잡고 끝내 버려서 `한국투자공사법`을 놓쳤다(#011).
    """
    squeezed, idx = _squeeze(text)
    hits: list[tuple[int, int, str, str]] = []
    for raw_name, canon in sorted(names.items(), key=lambda kv: -len(nospace(kv[0]))):
        needle = nospace(raw_name).replace('ㆍ', '·')
        if not needle:
            continue
        hay = squeezed.replace('ㆍ', '·')
        pos = 0
        while True:
            at = hay.find(needle, pos)
            if at < 0:
                break
            s, e = idx[at], idx[at + len(needle) - 1] + 1
            if not any(not (e <= a or s >= b) for a, b, *_ in hits):
                hits.append((s, e, text[s:e], canon))
            pos = at + 1
    return sorted(hits)


def canonical_law(name: str) -> str | None:
    """인용에 쓰인 이름 -> law_pool.json 의 표준 법령명. 못 찾으면 None.

    '·'와 'ㆍ'를 섞어 쓰고 띄어쓰기가 흔들리므로 둘 다 지우고 맞춘다.
    """
    key = nospace(name).replace('ㆍ', '·')
    table = {k.replace('ㆍ', '·'): v for k, v in vocabulary()['by_nospace'].items()}
    return table.get(key)


def law_id_of(name: str) -> str | None:
    """표준 법령명 -> 법제처 법령ID. scripts/resolve_law_names.py 가 채운 값."""
    return (vocabulary()['laws'].get(name) or {}).get('law_id')


def canonical_reg(name: str) -> tuple[str, str | None] | None:
    """인용에 쓰인 이름 -> (KIC 내규명, reg_id). 못 찾으면 None."""
    key = nospace(name)
    for reg_name, reg_id in config.KIC_REG_NAMES.items():
        if nospace(reg_name) == key:
            return reg_name, reg_id
    return None


# ---------- 정규식 ----------

# 조·항·호·목 지정. `제26조(내부통제기준) 및` 처럼 조문 제목이 붙어도 항으로 오해하지 않는다.
SPEC = re.compile(r'제\s*(\d+)\s*조(?:\s*의\s*(\d+))?'
                  r'(?:\s*\([^)0-9][^)]{0,28}\))?'          # 조문 제목 (숫자로 시작하지 않는 괄호)
                  r'(?:\s*제\s*(\d+)\s*항)?'
                  r'(?:\s*제\s*(\d+)\s*호)?'
                  r'(?:\s*([가-하])\s*목)?')

# 법령명으로 쓰일 수 있는 맨 이름: 끝이 법/법률/시행령/시행규칙
BARE_LAW = re.compile(r'[가-힣A-Za-z0-9·ㆍ\s]{2,45}?(?:법률|법)(?:\s*시행령|\s*시행규칙)?')

BRACKET = re.compile(r'「([^」]{2,60})」')

# `(이하 “법”이라 한다)` / `(이하'공사법'이라 한다)` — 따옴표 종류가 섞여 있다
ALIAS_DEF = re.compile(r'\(\s*이하\s*[“”"\'‘’]?\s*([^”"\'’()]{1,16}?)\s*[“”"\'‘’]?\s*(?:이)?라\s*(?:고\s*)?한다\s*\)')

SAME_LAW = re.compile(r'(같은\s*법|동법|동\s*법)(\s*시행령|\s*시행규칙)?')

JUNYONG = re.compile(r'준용')


@dataclass
class Citation:
    """내규 조문 하나가 가리키는 상위 규범 한 곳."""
    reg_id: str
    article_key: str
    hang: int
    law_name: str                 # 표준화된 대상 이름
    target_kind: str              # 'law' | 'regulation'
    law_id: str | None = None
    target_reg_id: str | None = None     # 내규 -> 내규 연결의 대상 reg_id
    jo: int | None = None
    jo_branch: int = 0
    hang_law: int | None = None
    ho_law: int | None = None
    mok_law: str | None = None
    relation_type: str = 'direct_ref'
    method: str = 'explicit'
    status: str = 'auto_confirmed'
    evidence_reg: str = ''
    via: str = ''                 # bracket | bare | alias | same_law | regulation | continuation
    confidence: float = 1.0
    raw_name: str = ''            # 원문에 쓰인 그대로의 이름
    span: tuple[int, int] = dc_field(default=(0, 0), compare=False)

    def key(self):
        return (self.reg_id, self.article_key, self.hang, self.law_name,
                self.jo, self.jo_branch, self.hang_law, self.ho_law, self.mok_law)


# ---------- 별칭 사전 ----------

def alias_table(doc_text: str) -> dict[str, str]:
    """문서 전체에서 `(이하 “X”라 한다)` 정의를 모은다 -> {별칭: 표준 법령명}.

    정의 바로 앞에 오는 이름을 본다. 세 가지 경우:
      「공직자의 이해충돌 방지법」(이하“법”이라 한다)   -> 꺾쇠 안
      한국투자공사법(이하“공사법”이라 한다)             -> 맨 법령명
      같은 법 시행령(이하 “영”이라 한다)                -> 앞에 나온 법령 + ' 시행령'
    문서 안 별칭이라 법령이 아닌 정의('공사', '임직원', '기준')는 법령명을 못 찾으면 버린다.
    """
    table: dict[str, str] = {}
    for m in ALIAS_DEF.finditer(doc_text):
        alias = m.group(1).strip()
        before = doc_text[:m.start()].rstrip()
        target = None
        # ① `같은 법 시행령(이하 "영"이라 한다)` — 정의 바로 앞이 '같은 법'·'동법'
        tail = re.search(r'(같은\s*법|동\s*법)(\s*시행령|\s*시행규칙)?$', before)
        if tail:
            base = _last_law_before(doc_text, m.start() - len(tail.group(0)))
            if base:
                suffix = tail.group(2) or ''
                target = base + (' 시행령' if '시행령' in suffix
                                 else ' 시행규칙' if '시행규칙' in suffix else '')
        # ② 정의 바로 앞이 꺾쇠 인용 또는 맨 법령명
        if target is None:
            target = _law_ending_at(before)
        target = canonical_law(target) if target else None
        if target:
            table[alias] = target
    return table


def _law_ending_at(before: str) -> str | None:
    """`before` 가 끝나는 지점에서 끝나는 법령명 (꺾쇠 안이든 맨 이름이든)."""
    if before.endswith('」'):
        m = re.search(r'「([^」]{2,60})」$', before)
        if m and canonical_law(m.group(1)):
            return canonical_law(m.group(1))
    for m in BARE_LAW.finditer(before[-60:]):
        if m.end() == len(before[-60:]) and canonical_law(m.group(0).strip()):
            return canonical_law(m.group(0).strip())
    return None


def _last_law_before(text: str, pos: int) -> str | None:
    """`pos` 앞에서 가장 가까이 언급된 표준 법령명. '같은 법'·'동법'을 풀 때 쓴다."""
    hits = _find_names(text[:pos], {k: k for k in vocabulary()['laws']})
    return hits[-1][3] if hits else None


# ---------- 문장 잘라내기 (근거 인용) ----------

SENT_END = re.compile(r'다\.|\.\s')


def sentence_at(text: str, start: int, end: int) -> str:
    """인용이 들어 있는 문장. verify.py 가 원문 대조할 근거라 원문 그대로 자른다."""
    left = 0
    for m in SENT_END.finditer(text[:start]):
        left = m.end()
    right = len(text)
    m = SENT_END.search(text, end)
    if m:
        right = m.end()
    return text[left:right].strip()


# ---------- 본체 ----------

#   이름과 조문 지정 사이에 끼는 것: 조사·공백 몇 글자, 그리고 별칭 정의 괄호.
#   `한국투자공사법(이하“공사법”이라 한다) 제26조` 처럼 괄호가 끼면 제26조를 놓쳤다(#011).
#   '및'·'또는'은 허용하지 않는다 — 그 뒤 조문은 다른 법령 것일 수 있다.
GAP = re.compile(r'(?:[\s의·ㆍ,]{0,3})(?:\([^)]{0,40}\))?(?:[\s의·ㆍ,]{0,3})')


def _spec_at(text: str, pos: int) -> tuple[re.Match | None, int]:
    """`pos` 바로 뒤에서 시작하는 조·항·호 지정."""
    gap = GAP.match(text, pos)
    m = SPEC.match(text, gap.end() if gap else pos)
    return (m, m.end()) if m else (None, pos)


def _fill(cit: Citation, m: re.Match | None) -> Citation:
    if m:
        cit.jo = int(m.group(1))
        cit.jo_branch = int(m.group(2) or 0)
        cit.hang_law = int(m.group(3)) if m.group(3) else None
        cit.ho_law = int(m.group(4)) if m.group(4) else None
        cit.mok_law = m.group(5)
    return cit


def extract_citations(text: str, reg_id: str, article_key: str, hang: int,
                      aliases: dict[str, str], doc_text: str = '') -> list[Citation]:
    """조문(또는 항) 본문 하나에서 명시적 인용을 모두 뽑는다."""
    doc_text = doc_text or text
    found: list[Citation] = []
    taken: list[tuple[int, int]] = []       # 이미 이름으로 쓴 구간 (겹쳐 잡기 방지)

    def overlaps(s, e):
        return any(not (e <= a or s >= b) for a, b in taken)

    def add(raw_name, s, e, kind, name, via, status='auto_confirmed', law_id=None):
        spec, after = _spec_at(text, e)
        if law_id is None and kind == 'law':
            law_id = law_id_of(name)
        cit = Citation(reg_id=reg_id, article_key=article_key, hang=hang,
                       law_name=name, target_kind=kind, law_id=law_id,
                       evidence_reg=sentence_at(text, s, after), via=via,
                       status=status, raw_name=raw_name, span=(s, after))
        _fill(cit, spec)
        window = text[max(0, s - 40):after + 40]
        if JUNYONG.search(window):
            cit.relation_type = 'benchmark'
        found.append(cit)
        taken.append((s, e))
        return cit, after

    # 1. 꺾쇠 인용 「X」
    for m in BRACKET.finditer(text):
        raw = m.group(1).strip()
        law = canonical_law(raw)
        reg = canonical_reg(raw)
        if law:
            add(raw, m.start(), m.end(), 'law', law, 'bracket')
        elif reg:
            cit, _ = add(raw, m.start(), m.end(), 'regulation', reg[0], 'bracket')
            cit.target_reg_id = reg[1]
        else:
            # 꺾쇠로 묶였으니 인용은 분명하다. 어휘에 없으면 사람이 볼 후보로 남긴다.
            add(raw, m.start(), m.end(), 'law', raw, 'bracket', status='candidate')

    # 2. 같은 법 / 동법 (+ 시행령)
    for m in SAME_LAW.finditer(text):
        if overlaps(m.start(), m.end()):
            continue
        base = _last_law_before(text, m.start())
        if not base:
            continue
        suffix = m.group(2) or ''
        name = base + (' 시행령' if '시행령' in suffix else ' 시행규칙' if '시행규칙' in suffix else '')
        if canonical_law(name):
            add(m.group(0), m.start(), m.end(), 'law', canonical_law(name), 'same_law')

    # 3. 꺾쇠 없는 맨 법령명 (긴 이름 우선)
    for s, e, raw, name in _find_names(text, {k: k for k in vocabulary()['laws']}):
        if not overlaps(s, e):
            add(raw, s, e, 'law', name, 'bare')

    # 4. 별칭 짧은 참조 (법 제2조제6호 / 영 제31조 / 공사법 제26조).
    #    별칭은 짧아서('법', '영') 다른 낱말에 섞이므로 뒤에 조문 지정이 붙은 것만 쓴다.
    for alias, name in sorted(aliases.items(), key=lambda kv: -len(kv[0])):
        for m in re.finditer(re.escape(alias) + r'(?=\s*제\s*\d+\s*조)', text):
            if not overlaps(m.start(), m.end()):
                add(alias, m.start(), m.end(), 'law', name, 'alias')

    # 5. 내규 → 내규 (직제규정 제3조 제4항). 자기 자신 인용은 연결이 아니다.
    self_name = nospace(config.REGULATIONS.get(reg_id, {}).get('name', ''))
    reg_names = {k: k for k in config.KIC_REG_NAMES if nospace(k) != self_name}
    for s, e, raw, name in _find_names(text, reg_names):
        if not overlaps(s, e):
            cit, _ = add(raw, s, e, 'regulation', name, 'regulation')
            cit.target_reg_id = config.KIC_REG_NAMES[name]

    # 6. 열거 이어짐 (`법 제5조제1항, 제6조, 제8조제1항ㆍ제2항`)
    #    앞 참조와 같은 법령으로 보되, 글에 법령명이 다시 안 적혀 있으니 사람 확인 후보로 둔다.
    for cit in [c for c in found if c.jo is not None]:
        pos = cit.span[1]
        while True:
            gap = re.match(r'\s*(?:,|ㆍ|·|또는|및)\s*', text[pos:])
            if not gap:
                break
            m = SPEC.match(text, pos + gap.end())
            if not m:
                # `제8조제1항ㆍ제2항` 처럼 같은 조의 다른 항·호가 이어지면 건너뛰고 계속 본다.
                skip = re.match(r'제\s*\d+\s*(?:항|호)', text[pos + gap.end():])
                if skip:
                    pos = pos + gap.end() + skip.end()
                    continue
                break
            extra = Citation(reg_id=reg_id, article_key=article_key, hang=hang,
                             law_name=cit.law_name, target_kind=cit.target_kind,
                             law_id=cit.law_id, target_reg_id=cit.target_reg_id,
                             relation_type=cit.relation_type,
                             status='candidate', via='continuation', confidence=0.7,
                             raw_name=m.group(0), span=(m.start(), m.end()),
                             evidence_reg=sentence_at(text, m.start(), m.end()))
            _fill(extra, m)
            found.append(extra)
            pos = m.end()

    # 같은 연결이 여러 경로로 잡히면 하나만 (자동 확정 > 후보)
    best: dict[tuple, Citation] = {}
    for c in found:
        old = best.get(c.key())
        if old is None or (old.status == 'candidate' and c.status == 'auto_confirmed'):
            best[c.key()] = c
    return sorted(best.values(), key=lambda c: (c.span[0], c.law_name))


def extract_regulation(pdf_path, reg_id: str) -> list[Citation]:
    """규정 PDF 한 버전의 모든 조문에서 인용을 뽑는다. 항 단위로 자른 뒤 조문별로 돈다."""
    parsed = parse(pdf_path)
    doc_text = ' '.join(a['text'] for a in parsed['articles'].values())
    aliases = alias_table(doc_text)
    out: list[Citation] = []
    for key in parsed['order']:
        for hang, hang_text in split_hang(parsed['articles'][key]['text']):
            out += extract_citations(hang_text, reg_id, key, hang, aliases, doc_text)
    return out


def latest_pdf(reg_id: str):
    folder = config.DATA / reg_id
    pdfs = [(version_date(p.name), p) for p in folder.glob('*.pdf')]
    return max((d, p) for d, p in pdfs if d)


if __name__ == '__main__':
    import sys

    from ..store import db

    use_db = '--db' in sys.argv
    conn = None
    if use_db:
        conn = db.connect()
        db.init_schema(conn)
        db.load_regulations(conn)

    total = 0
    for reg_id in sorted(config.REGULATIONS):
        ver, pdf = latest_pdf(reg_id)
        cits = extract_regulation(pdf, reg_id)
        total += len(cits)
        auto = sum(1 for c in cits if c.status == 'auto_confirmed')
        config.say(f'{reg_id:28s} {ver}  인용 {len(cits):3d}개 (자동확정 {auto}, 후보 {len(cits) - auto})')
        if conn:
            parsed = parse(pdf)
            conn.execute('INSERT OR REPLACE INTO reg_versions '
                         '(reg_id, version_date, rev_no, file) VALUES (?, ?, ?, ?)',
                         (reg_id, ver, parsed['rev_no'], pdf.name))
            for key in parsed['order']:
                art = parsed['articles'][key]
                for hang, hang_text in split_hang(art['text']):
                    conn.execute(
                        'INSERT OR REPLACE INTO reg_units '
                        '(reg_id, version_date, article_key, title, hang, text) '
                        'VALUES (?, ?, ?, ?, ?, ?)',
                        (reg_id, ver, key, art['title'], hang, hang_text))
            for c in cits:
                db.add_link(conn, reg_id=c.reg_id, article_key=c.article_key, hang=c.hang,
                            law_id=c.law_id, target_reg_id=c.target_reg_id,
                            law_name=c.law_name, jo=c.jo,
                            jo_branch=c.jo_branch, hang_law=c.hang_law, ho_law=c.ho_law,
                            mok_law=c.mok_law, target_kind=c.target_kind,
                            relation_type=c.relation_type, method=c.method, status=c.status,
                            evidence_reg=c.evidence_reg, confidence=c.confidence,
                            note=f'via={c.via}; raw={c.raw_name}')
            conn.commit()
    config.say(f'합계 {total}개')
    if conn:
        config.say(db.counts(conn))
        conn.close()
