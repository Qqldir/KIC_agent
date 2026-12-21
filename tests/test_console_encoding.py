"""콘솔 인코딩 — 못 찍는 글자 하나로 긴 작업이 죽지 않게 (#037).

**세 번 물린 함정이다.** Windows 콘솔 기본 코드페이지(cp949)는 `—`(em dash)·`→` 를 못 찍고
`UnicodeEncodeError` 를 **예외로 올린다**. 사람이 보는 터미널에서는 '글자가 깨졌네'로 끝나지만,
긴 작업이나 스케줄러에서는 **거기서 통째로 멈춘다.**

  #034  `scripts/daily.py` — 매일 스케줄러에서 아무 기록 없는 실패가 될 뻔했다
  #037  `kic_agent.brief` CLI — **12년 브리핑 재생성이 2021-05-18에서 끊겼다.** em dash 는
        #034에서 내가 넣은 제목('… — 대응 내규 없음')에서 왔고, 처음엔 **타임아웃으로 오진**했다

그래서 여기서는 **진짜 프로세스를 cp949로 돌린다.** `config.say` 를 직접 부르는 것만으로는
'호출부가 아직 `print` 를 쓰고 있다'를 못 잡는다 — #033에서 배운 것이다.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config  # noqa: E402

# 재생해 보면 갈래 C 판정이 나오는 날 = 제목에 em dash 가 들어가는 날 (#037이 실제로 죽은 날)
CRASH_DAY = '2021-05-18'


class _Cp949Stdout:
    """cp949 콘솔 흉내. `—` 를 쓰려 하면 진짜 콘솔처럼 예외를 올린다."""

    encoding = 'cp949'

    def __init__(self):
        self.written: list[str] = []

    def write(self, s: str) -> int:
        s.encode('cp949')            # 못 찍는 글자면 UnicodeEncodeError
        self.written.append(s)
        return len(s)

    def flush(self) -> None:
        pass


def test_cp949에서_em_dash를_찍어도_안_죽는다(monkeypatch):
    out = _Cp949Stdout()
    monkeypatch.setattr(sys, 'stdout', out)
    config.say('공직자의 이해충돌 방지법 — 대응 내규 없음 → 내규 신설 필요')
    assert out.written, '아무것도 안 찍혔다'
    assert '공직자의 이해충돌 방지법' in ''.join(out.written)


def test_찍을_수_있는_글자는_그대로_나온다(monkeypatch):
    out = _Cp949Stdout()
    monkeypatch.setattr(sys, 'stdout', out)
    config.say('휴가세칙 제18조 수정 필요')
    assert '휴가세칙 제18조 수정 필요' in ''.join(out.written)


def test_순수_print는_같은_자리에서_죽는다(monkeypatch):
    """`config.say` 가 하는 일이 실제로 필요한 일인지 **반대편을 확인한다.**"""
    out = _Cp949Stdout()
    monkeypatch.setattr(sys, 'stdout', out)
    with pytest.raises(UnicodeEncodeError):
        print('공직자의 이해충돌 방지법 — 대응 내규 없음')


@pytest.mark.skipif(not config.DB_PATH.exists(), reason='data/kic.db 가 없다')
def test_브리핑_CLI가_cp949_콘솔에서_끝까지_돈다():
    """**#037이 실제로 죽은 그 날짜**를 진짜 프로세스로 돌린다.

    `PYTHONIOENCODING=cp949` 로 자식 프로세스의 stdout 을 Windows 기본 콘솔과 같게 만든다.
    호출부가 `print` 로 되돌아가면 여기서 종료 코드가 1이 된다.
    """
    env = dict(os.environ, PYTHONIOENCODING='cp949')
    r = subprocess.run([sys.executable, '-m', 'kic_agent.brief', CRASH_DAY, CRASH_DAY],
                       cwd=ROOT, env=env, capture_output=True, timeout=900)
    assert r.returncode == 0, r.stderr.decode('cp949', 'replace')[-800:]
    assert b'UnicodeEncodeError' not in r.stderr
