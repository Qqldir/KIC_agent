"""pytest 공통 설정.

PDF 파싱이 느려서(규정 84개) 규정 폴더별 비교 결과를 세션 동안 한 번만 만들어 캐시한다.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config                                   # noqa: E402
from kic_agent.detect.reg_diff import compare_folder           # noqa: E402


@pytest.fixture(scope='session')
def baseline() -> dict:
    """#001~#004를 리눅스 poppler로 돌려 만든 기준 결과 (analysis/revision_detail.json)."""
    return json.loads((config.ANALYSIS / 'revision_detail.json').read_text(encoding='utf-8'))


@pytest.fixture(scope='session')
def current(baseline) -> dict:
    """지금 코드(pymupdf 백엔드)로 다시 만든 같은 구조의 결과."""
    return {folder: compare_folder(config.DATA / folder) for folder in sorted(baseline)}
