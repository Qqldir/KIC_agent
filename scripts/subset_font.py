"""깍두기 도면체(Kkakdugi Drafting) TTF 를 화면용 woff2 서브셋으로 줄인다.

목적
    web/app.html 은 외부 요청 0건이 원칙이라 글꼴을 base64 로 파일 안에 넣는다.
    원본 TTF 는 한 벌에 3.6~5.5MB(현대 한글 11,172자 전량)라 그대로는 못 넣는다.
    실제 화면에 나올 수 있는 글자만 남겨 woff2 로 압축한다.

남기는 글자
    인자로 글자를 주면 그 글자만 남긴다. 지금 화면은 로고 '정' 한 글자에만 이 글꼴을
    쓰므로 `정` 만 남긴다 (5.3MB → 1KB 남짓).
    인자를 생략하면 화면 전체용으로 넓게 남긴다 — 현대 한글 11,172자 + ASCII +
    호환 자모 + 약물 (5.3MB → 179KB). 본문까지 이 글꼴로 바꾸고 싶을 때 쓴다.

라이선스
    SIL Open Font License 1.1. 'Kkakdugi Drafting' 은 예약 글꼴 이름(RFN)이라
    서브셋(=수정본)은 그 이름을 쓸 수 없다. 그래서 내부 이름을 'Kkakdugi Drafting Sub'
    로 바꾼다. OFL.txt 는 web/fonts/ 에 함께 둔다.

사용법
    python scripts/subset_font.py <원본 TTF 폴더> [출력 폴더] [남길 글자]
    예) python scripts/subset_font.py C:/temp/font web/fonts 정   ← 지금 쓰는 것
        python scripts/subset_font.py C:/temp/font web/fonts      ← 화면 전체용

입력  KkakdugiDrafting-{Regular,Bold}.ttf
출력  <출력 폴더>/KkakdugiDraftingSub-{Regular,Bold}.woff2  + 크기 보고
      넣는 방법은 web/app.html 의 @font-face 주석 참고 (base64 로 파일 안에 둔다)
"""
from __future__ import annotations

import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

WEIGHTS = {"Regular": 400, "Bold": 700}

# 화면에서 쓰는 약물·기호 (목록 글머리, 화살표, 닫기 표시, 단위 등)
EXTRA = "·—–…“”‘’→←↑↓⇒✕×÷±°％‰≥≤≠∙▲▼◀▶■□●○◇◆★☆①②③④⑤⑥⑦⑧⑨⑩「」『』〈〉《》【】～"


def charset() -> set[int]:
    """현대 한글 전량 + ASCII + 호환 자모 + 약물."""
    cps = set(range(0x20, 0x7F))
    cps |= {ord(c) for c in EXTRA}
    cps |= set(range(0x3131, 0x3164))   # 한글 호환 자모 ㄱ~ㅣ
    cps |= set(range(0xAC00, 0xD7A4))   # 현대 한글 음절 11,172자
    return cps


def rename(font: TTFont, style: str) -> None:
    """예약 글꼴 이름을 피해 내부 이름을 바꾼다 (OFL 요구사항)."""
    family, full = "Kkakdugi Drafting Sub", f"Kkakdugi Drafting Sub {style}"
    ps = f"KkakdugiDraftingSub-{style}"
    for rec in font["name"].names:
        if rec.nameID == 1:
            rec.string = family
        elif rec.nameID == 4:
            rec.string = full
        elif rec.nameID == 6:
            rec.string = ps


def build(src: Path, out_dir: Path, style: str, cps: set[int]) -> tuple[int, int]:
    font = TTFont(src)
    opts = subset.Options()
    opts.layout_features = ["*"]          # 한글 조판에 필요한 feature 유지
    opts.drop_tables += ["MATH"]          # 수식 조판 테이블은 화면에서 안 쓴다
    opts.notdef_outline = True
    opts.recalc_bounds = True
    sub = subset.Subsetter(options=opts)
    sub.populate(unicodes=cps)
    sub.subset(font)
    rename(font, style)
    font.flavor = "woff2"
    out = out_dir / f"KkakdugiDraftingSub-{style}.woff2"
    font.save(out)
    return src.stat().st_size, out.stat().st_size


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    src_dir = Path(sys.argv[1])
    out_dir = Path(sys.argv[2] if len(sys.argv) > 2 else "web/fonts")
    out_dir.mkdir(parents=True, exist_ok=True)

    cps = charset()
    print(f"남기는 글자 {len(cps)}자 (한글 {sum(1 for c in cps if 0xAC00 <= c <= 0xD7A3)}자)")
    for style in WEIGHTS:
        src = src_dir / f"KkakdugiDrafting-{style}.ttf"
        if not src.exists():
            print(f"  건너뜀 — {src} 없음")
            continue
        before, after = build(src, out_dir, style, cps)
        print(f"  {style:8s} {before/1e6:5.2f}MB → {after/1024:6.1f}KB "
              f"({after/before*100:.1f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
