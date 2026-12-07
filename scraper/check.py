#!/usr/bin/env python3
"""Compare each Adobe source page with the built site (run scripts/build.sh first).

Checks per page: words of text, headings, list items, images, external links, videos.
Prints only pages/metrics that differ beyond a small tolerance; exit code 1 if any.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".scrape-cache"
SITE = ROOT / "site" / "guides"
manifest = yaml.safe_load((ROOT / "scraper" / "pages.yml").read_text(encoding="utf-8"))

WORD = re.compile(r"\w+", re.U)


def ext_links(root) -> set[str]:
    out = set()
    for a in root.select("a[href]"):
        h = a["href"].strip()
        if h.startswith(("http", "mailto:")) and "adobe.com" not in h and "youtube" not in h:
            out.add(h.rstrip("/"))
    return out


def source_assets(root) -> set[str]:
    out = set()
    for e in root.select("[href*=resources], [data-href*=resources], [data-src*=resources]"):
        for k in ("href", "data-href", "data-src"):
            m = re.search(r"asset_id=([\w-]+)", e.get(k) or "")
            if m:
                out.add(m.group(1))
    return out


def metrics_source(soup):
    art = soup.select_one(".article")
    for junk in art.select(".brand-header-section, .author-section, .navigation-hint, .bumper-section"):
        junk.decompose()
    return {
        "words": len(WORD.findall(art.get_text(" "))),
        "headings": len(art.select(".content-container h2, .content-container h3, .content-container h4")),
        "list items": len(art.select(".content-container li:not(.table-of-contents li)")),
        "images": source_assets(art),
        "videos": len(art.select("iframe")),
        "links": ext_links(art),
    }


def metrics_built(soup):
    art = soup.select_one("article.md-content__inner")
    for junk in art.select(".headerlink, .gsc-source, .gsc-mirror-info, .gsc-video-link, .md-source-file"):
        junk.decompose()
    return {
        "words": len(WORD.findall(art.get_text(" "))),
        "headings": len(art.select("h2, h3, h4")),
        "list items": len(art.select("li:not(.gsc-toc li)")),
        "images": {Path(i["src"]).stem for i in art.select("img")},
        "videos": len(art.select("iframe")),
        "links": ext_links(art),
    }


def main():
    problems = 0
    for pid, meta in manifest.items():
        src_file = CACHE / f"{pid}.html"
        built = SITE / ("" if meta["slug"] == "index" else meta["slug"]) / "index.html"
        if not src_file.exists() or not built.exists():
            print(f"{meta['slug']}: missing {'source' if not src_file.exists() else 'build'}")
            problems += 1
            continue
        a = metrics_source(BeautifulSoup(src_file.read_text(encoding="utf-8"), "html.parser"))
        b = metrics_built(BeautifulSoup(built.read_text(encoding="utf-8"), "html.parser"))
        diffs = []
        if a["images"] - b["images"]:
            diffs.append(f"images missing: {sorted(a['images'] - b['images'])}")
        for k in ("headings", "list items", "videos"):
            if a[k] != b[k]:
                diffs.append(f"{k} {a[k]}→{b[k]}")
        if abs(a["words"] - b["words"]) > max(5, a["words"] * 0.01):
            diffs.append(f"words {a['words']}→{b['words']}")
        missing = a["links"] - b["links"]
        if missing:
            diffs.append(f"{len(missing)} links missing: {sorted(missing)[:3]}")
        if diffs:
            problems += 1
            print(f"{meta['slug']}: " + "; ".join(diffs))
    print(f"\n{len(manifest) - problems}/{len(manifest)} pages match the source")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
