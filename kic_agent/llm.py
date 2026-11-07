"""LLM 호출 래퍼 — JSON 강제 + 디스크 캐시 (계획서 §6).

목적: 판정·수정안처럼 규칙으로 안 되는 곳에만 LLM을 쓰되, 공급자를 갈아 끼울 수 있게 하고
     재생·백테스트가 재현되도록 응답을 디스크에 캐시한다.
사용: `from kic_agent import llm`
      `client = llm.get_client('anthropic:claude-sonnet-5')`
      `client.judge_json(system, user, schema_hint)` -> dict
입력: .env 의 공급자별 키 (ANTHROPIC_API_KEY / OPENAI_API_KEY / GOOGLE_API_KEY)
출력: dict (JSON 파싱 결과). 캐시는 analysis/llm_cache/<공급자>/<입력해시>.json

**어느 공급자가 나은지는 측정해서 고른다** — `scripts/eval_llm_judge.py`.
키가 없으면 `available()` 이 False 를 돌려주고, 파이프라인은 규칙 판정만으로 돈다.
temperature 0, 출력은 JSON 스키마 강제(계획서 §6).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field

from . import config

# 공급자별 환경 변수 이름과 기본 모델.
# key=None 인 공급자는 키가 필요 없다(이 PC에서 모델을 직접 돌린다).
PROVIDERS = {
    'anthropic': {'key': 'ANTHROPIC_API_KEY', 'default': 'claude-sonnet-5'},
    'openai': {'key': 'OPENAI_API_KEY', 'default': 'gpt-4.1-mini'},
    'google': {'key': 'GOOGLE_API_KEY', 'default': 'gemini-2.5-flash'},
    # transformers 로 이 PC에서 돌리는 모델. API 키·비용이 없고 데모 서버에서도 같이 돈다.
    # 이 PC는 CPU 전용 + RAM 8GB라 1.5B급까지만 현실적이다(#015).
    'local': {'key': None, 'default': 'Qwen/Qwen2.5-1.5B-Instruct'},
}


def parse_spec(spec: str) -> tuple[str, str]:
    """'anthropic:claude-sonnet-5' -> ('anthropic', 'claude-sonnet-5')."""
    provider, _, model = spec.partition(':')
    provider = provider.strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(f'모르는 공급자: {provider} (쓸 수 있는 것: {", ".join(PROVIDERS)})')
    return provider, (model.strip() or PROVIDERS[provider]['default'])


def available(spec: str) -> bool:
    provider, _ = parse_spec(spec)
    key = PROVIDERS[provider]['key']
    return True if key is None else bool(config.env(key))


def configured_specs() -> list[str]:
    """실제로 부를 수 있는 공급자 목록 (키가 있거나, 키가 필요 없는 로컬)."""
    return [p for p, info in PROVIDERS.items()
            if info['key'] is None or config.env(info['key'])]


@dataclass
class Usage:
    calls: int = 0
    cached: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


@dataclass
class Client:
    provider: str
    model: str
    temperature: float = 0.0
    max_tokens: int = 2000
    usage: Usage = field(default_factory=Usage)

    @property
    def spec(self) -> str:
        return f'{self.provider}:{self.model}'

    # ---------- 캐시 ----------
    def _cache_path(self, payload: str):
        digest = hashlib.sha256(payload.encode('utf-8')).hexdigest()[:40]
        folder = config.LLM_CACHE / f'{self.provider}_{re.sub(r"[^A-Za-z0-9._-]", "_", self.model)}'
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f'{digest}.json'

    # ---------- 호출 ----------
    def complete(self, system: str, user: str) -> str:
        payload = json.dumps({'m': self.model, 't': self.temperature, 's': system, 'u': user},
                             ensure_ascii=False, sort_keys=True)
        path = self._cache_path(payload)
        if path.exists():
            self.usage.cached += 1
            return json.loads(path.read_text(encoding='utf-8'))['text']

        started = time.time()
        text, usage = getattr(self, f'_call_{self.provider}')(system, user)
        elapsed = time.time() - started
        self.usage.calls += 1
        self.usage.seconds += elapsed
        self.usage.input_tokens += usage.get('input', 0)
        self.usage.output_tokens += usage.get('output', 0)
        path.write_text(json.dumps({'text': text, 'usage': usage, 'seconds': round(elapsed, 2)},
                                   ensure_ascii=False), encoding='utf-8')
        return text

    def judge_json(self, system: str, user: str, retries: int = 1) -> dict:
        """JSON 하나를 받아 dict 로. 앞뒤에 설명이 붙어 와도 중괄호 구간만 떼어 낸다."""
        for attempt in range(retries + 1):
            text = self.complete(system, user if attempt == 0 else
                                 user + '\n\n(JSON 객체 하나만, 다른 글 없이 출력하세요.)')
            parsed = extract_json(text)
            if parsed is not None:
                return parsed
        return {}

    # ---------- 공급자별 ----------
    def _call_anthropic(self, system, user):
        import anthropic
        client = anthropic.Anthropic(api_key=config.require_env('ANTHROPIC_API_KEY'))
        r = client.messages.create(model=self.model, max_tokens=self.max_tokens,
                                   temperature=self.temperature, system=system,
                                   messages=[{'role': 'user', 'content': user}])
        text = ''.join(b.text for b in r.content if getattr(b, 'type', '') == 'text')
        return text, {'input': r.usage.input_tokens, 'output': r.usage.output_tokens}

    def _call_openai(self, system, user):
        from openai import OpenAI
        client = OpenAI(api_key=config.require_env('OPENAI_API_KEY'))
        r = client.chat.completions.create(
            model=self.model, temperature=self.temperature, max_tokens=self.max_tokens,
            response_format={'type': 'json_object'},
            messages=[{'role': 'system', 'content': system},
                      {'role': 'user', 'content': user}])
        return r.choices[0].message.content, {
            'input': r.usage.prompt_tokens, 'output': r.usage.completion_tokens}

    def _call_local(self, system, user):
        """transformers 로 이 PC에서 생성. 모델은 한 번만 올려 두고 재사용한다.

        RAM 8GB·CPU 전용이라 bfloat16 + low_cpu_mem_usage 로 올린다. 1.5B 모델이 ~3GB다.
        그래도 한 번 생성에 수십 초가 걸리므로, 디스크 캐시(complete)가 특히 중요하다.
        """
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        cache = globals().setdefault('_LOCAL_MODELS', {})
        if self.model not in cache:
            tokenizer = AutoTokenizer.from_pretrained(self.model)
            model = AutoModelForCausalLM.from_pretrained(
                self.model, dtype=torch.bfloat16, low_cpu_mem_usage=True).eval()
            cache[self.model] = (tokenizer, model)
        tokenizer, model = cache[self.model]
        text = tokenizer.apply_chat_template(
            [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
            tokenize=False, add_generation_prompt=True)
        enc = tokenizer([text], return_tensors='pt')
        with torch.no_grad():
            out = model.generate(**enc, max_new_tokens=self.max_tokens, do_sample=False,
                                 pad_token_id=tokenizer.eos_token_id)
        generated = out[0][enc['input_ids'].shape[1]:]
        answer = tokenizer.decode(generated, skip_special_tokens=True)
        return answer, {'input': int(enc['input_ids'].shape[1]), 'output': int(len(generated))}

    def _call_google(self, system, user):
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=config.require_env('GOOGLE_API_KEY'))
        r = client.models.generate_content(
            model=self.model, contents=user,
            config=types.GenerateContentConfig(system_instruction=system,
                                               temperature=self.temperature,
                                               response_mime_type='application/json'))
        meta = getattr(r, 'usage_metadata', None)
        return r.text, {'input': getattr(meta, 'prompt_token_count', 0),
                        'output': getattr(meta, 'candidates_token_count', 0)}


def get_client(spec: str, **kwargs) -> Client:
    provider, model = parse_spec(spec)
    return Client(provider=provider, model=model, **kwargs)


JSON_BLOCK = re.compile(r'\{.*\}', re.S)


def extract_json(text: str) -> dict | None:
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    m = JSON_BLOCK.search(text)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


# ---------- 판정 프롬프트 (계획서 §6 스키마) ----------

JUDGE_SYSTEM = """당신은 국부펀드 한국투자공사(KIC)의 준법감시 담당자를 돕는 분석가입니다.
KIC 내부규정 조문과 상위 법령 조문을 받아, 둘 사이에 실제 관계가 있는지와 그 종류를 판정합니다.

관계 유형(relation_type)
  direct_ref : KIC 조문이 그 법령 조문을 직접 인용하거나 위임받는다
  wording    : KIC 조문이 그 법령 조문의 문구를 가져다 썼다
  benchmark  : KIC 직원은 공무원이 아니지만 그 법령 기준을 준용·참고한다
  numeric    : 금액·비율 같은 수치가 연동된다
  none       : 관계 없다

규칙
- 근거(evidence)는 주어진 원문에서 **그대로 복사**합니다. 글자를 바꾸거나 요약하지 마세요.
- 원문에 없는 내용을 지어내지 마세요. 애매하면 confidence 를 낮추세요.
- JSON 객체 하나만 출력합니다."""

JUDGE_SCHEMA = """{"relation_type": "direct_ref|wording|benchmark|numeric|none",
 "evidence_reg": ["KIC 원문 그대로 인용"],
 "evidence_law": ["법령 원문 그대로 인용"],
 "rationale": "한두 문장",
 "confidence": 0.0}"""


def judge_prompt(reg_label: str, reg_text: str, law_label: str, law_text: str) -> str:
    return (f'[KIC 내규] {reg_label}\n{reg_text}\n\n'
            f'[상위 법령] {law_label}\n{law_text}\n\n'
            f'다음 형식의 JSON 하나로 답하세요:\n{JUDGE_SCHEMA}')
