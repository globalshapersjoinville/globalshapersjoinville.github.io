#!/usr/bin/env python3
"""Check that PT translations keep the structure of the EN pages.

Compares, per page: link targets, image paths, heading anchors and levels,
HTML tags, list items, blockquotes, attribute lists and video embeds.
Text is free to change; everything else must match.

Usage: python scraper/check_translation.py [docs/pt/page.md ...]
"""
from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EN, PT = ROOT / "docs" / "en", ROOT / "docs" / "pt"


def body(text: str) -> str:
    return text.split("---\n", 2)[2] if text.startswith("---\n") else text


def skeleton(text: str) -> dict[str, collections.Counter]:
    b = body(text)
    b = re.sub(r'!!! note "Tradução pendente"\n    .*\n', "", b)
    b = re.sub(r"<!-- GENERATED.*?-->", "", b)
    lines = b.splitlines()
    return {
        "links": collections.Counter(re.findall(r"\]\((\S+?)\)", b)),
        "anchors": collections.Counter(re.findall(r"\{ (#[^ }]+)", b)),
        "headings": collections.Counter(len(m) for m in re.findall(r"^(#{1,6}) ", b, re.M)),
        "html tags": collections.Counter(re.findall(r"<(/?[a-z][a-z0-9]*)", b)),
        "attr lists": collections.Counter(re.findall(r"\{ \.[^}]*\}", b)),
        "list items": collections.Counter(
            "ol" if re.match(r"\s*\d+\.", l) else "ul" for l in lines if re.match(r"\s*(-|\d+\.) ", l)
        ),
        "blockquote lines": collections.Counter(l.startswith(">") for l in lines if l.startswith(">")),
        "iframes": collections.Counter(re.findall(r'<iframe src="([^"]+)"', b)),
    }


def front(text: str) -> str:
    return text.split("---\n", 2)[1] if text.startswith("---\n") else ""


def check(pt: Path) -> list[str]:
    rel = pt.relative_to(PT)
    en = EN / rel
    if not en.exists():
        return [f"no EN source for {rel}"]
    a, b = skeleton(en.read_text(encoding="utf-8")), skeleton(pt.read_text(encoding="utf-8"))
    errors = []
    for key in a:
        if a[key] != b[key]:
            missing = a[key] - b[key]
            extra = b[key] - a[key]
            parts = []
            if missing:
                parts.append("missing " + ", ".join(f"{k}×{v}" if v > 1 else str(k) for k, v in list(missing.items())[:4]))
            if extra:
                parts.append("extra " + ", ".join(f"{k}×{v}" if v > 1 else str(k) for k, v in list(extra.items())[:4]))
            errors.append(f"{key}: " + "; ".join(parts))
    fm = front(pt.read_text(encoding="utf-8"))
    if "Tradução pendente" in pt.read_text(encoding="utf-8") and "translated: true" in fm:
        errors.append("marked translated but still has the 'Tradução pendente' notice")
    return errors


def main(argv: list[str]) -> int:
    files = [Path(p).resolve() for p in argv] or sorted(PT.rglob("*.md"))
    bad = 0
    for f in files:
        if "assets" in f.parts:
            continue
        errs = check(f)
        if errs:
            bad += 1
            print(f"✗ {f.relative_to(PT)}")
            for e in errs:
                print(f"    {e}")
        elif argv:
            print(f"✓ {f.relative_to(PT)}")
    if not argv:
        print(f"\n{len(files) - bad}/{len(files)} PT pages structurally match EN")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
