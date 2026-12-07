#!/usr/bin/env python3
"""Mirror the GSC Official Guides (Adobe Express pages) into Zensical Markdown.

Usage:
    python scraper/scrape.py            # crawl (cached), convert, download images
    python scraper/scrape.py --refresh  # ignore the HTML cache and re-download pages
    python scraper/scrape.py status     # list PT translations that are missing/outdated
    python scraper/scrape.py mark docs/pt/x.md   # flag a finished translation

Output:
    docs/en/**.md               generated English pages (do not edit by hand)
    docs/en/assets/images/      downloaded images
    docs/pt/**.md               stubs (translated: false) refreshed on every run;
                                pages marked translated: true are never touched
    scraper/pages.yml           id -> slug manifest (edit to rename pages; it wins)
    reports/dead-links.md       Adobe pages that are linked but no longer published
    zensical*.toml              nav block between the BEGIN/END NAV markers
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import mimetypes
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qs, unquote

import requests
import yaml
from bs4 import BeautifulSoup, NavigableString, Tag
from markdown.extensions.toc import slugify

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".scrape-cache"
DOCS_EN = ROOT / "docs" / "en"
DOCS_PT = ROOT / "docs" / "pt"
IMAGES = DOCS_EN / "assets" / "images"
MANIFEST = ROOT / "scraper" / "pages.yml"
REPORT = ROOT / "reports" / "dead-links.md"

BASE = "https://new.express.adobe.com"
HOME_ID = "vnOKwPijAc0by"
NEWSLETTER_REPO_ID = "CcwFGJlYSDe0q"
IMAGE_SIZE = 2048  # originals are up to ~9 MB; 2048px is sharp on retina screens
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; gsc-guides-mirror)"}
DELAY = 0.5

# Any reference to an Adobe Express / Spark page.
PAGE_RE = re.compile(
    r"https?://(?:new\.)?(?:express|spark)\.adobe\.com/(?:webpage|page)/([A-Za-z0-9]+)/?([?#].*)?$"
)
RESOURCE_RE = re.compile(r"/webpage/([A-Za-z0-9]+)/resources/([^?\"]+)")
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]
MONTH_RE = re.compile(r"^(?:.*\b)?(%s)\s+(\d{4})(?:\s+newsletter)?$" % "|".join(MONTHS), re.I)

NAV_LABELS = {
    "en": {"home": "Home", "guides": "Guides", "newsletter": "Newsletter", "other": "More"},
    "pt": {"home": "Início", "guides": "Guias", "newsletter": "Newsletter", "other": "Mais"},
}

# Heading anchors per page id, filled by the first conversion pass.
ANCHORS: dict[str, set[str]] = {}
BROKEN_ANCHORS: list[tuple[str, str, str]] = []


def adobe_slug(text: str) -> str:
    """Anchor ids the way Adobe Express builds them (each space -> '-', unicode kept)."""
    text = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.U)
    return re.sub(r"\s", "-", text.strip())


session = requests.Session()
session.headers.update(HEADERS)


# --------------------------------------------------------------------------- fetch

# Legacy ids (express.adobe.com/page/OLD, spark.adobe.com/page/OLD) redirect to new ids.
ALIASES_FILE = CACHE / "aliases.json"
ALIASES: dict[str, str | None] = {}


def canonical(pid: str) -> str:
    return ALIASES.get(pid) or pid


def fetch_url(url: str, path: Path, refresh: bool) -> str:
    if path.exists() and not refresh:
        return path.read_text(encoding="utf-8")
    r = session.get(url, timeout=60)
    r.raise_for_status()
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(r.text, encoding="utf-8")
    time.sleep(DELAY)
    return r.text


def fetch_page(pid: str, refresh: bool) -> tuple[str, str]:
    """Return (canonical id, html). Falls back to the legacy URL, which may redirect."""
    html = fetch_url(f"{BASE}/webpage/{pid}", CACHE / f"{pid}.html", refresh)
    if is_alive(html):
        return pid, html
    if pid not in ALIASES or refresh:
        r = session.get(f"https://express.adobe.com/page/{pid}/", timeout=60)
        time.sleep(DELAY)
        m = re.search(r"/webpage/([A-Za-z0-9]+)", r.url) if r.ok else None
        ALIASES[pid] = m.group(1) if m and m.group(1) != pid and is_alive(r.text) else None
    target = ALIASES.get(pid)
    if target:
        return target, fetch_url(f"{BASE}/webpage/{target}", CACHE / f"{target}.html", refresh)
    return pid, html


def is_alive(html: str) -> bool:
    # Unpublished pages return only the JS app shell.
    return 'data-section-behavior=' in html


def page_refs(soup: BeautifulSoup) -> list[str]:
    ids = []
    for a in soup.find_all(["a", "iframe"]):
        for attr in ("href", "src", "data-href"):
            m = PAGE_RE.match(a.get(attr) or "")
            if m:
                ids.append(m.group(1))
    return ids


def crawl(refresh: bool):
    pages: dict[str, BeautifulSoup] = {}
    dead: dict[str, set[str]] = collections.defaultdict(set)
    order: list[str] = []
    parents: dict[str, str] = {}
    if ALIASES_FILE.exists() and not refresh:
        ALIASES.update(json.loads(ALIASES_FILE.read_text()))
    queue = collections.deque([HOME_ID])
    seen = {HOME_ID}
    while queue:
        pid = queue.popleft()
        try:
            pid, html = fetch_page(pid, refresh)
        except requests.RequestException as e:
            print(f"  ! {pid}: {e}", file=sys.stderr)
            continue
        if not is_alive(html) or pid in pages:
            continue
        soup = BeautifulSoup(html, "html.parser")
        pages[pid] = soup
        order.append(pid)
        print(f"  {pid}  {page_title(soup)}")
        for ref in page_refs(soup):
            if ref not in seen:
                seen.add(ref)
                parents[ref] = pid
                queue.append(ref)
    CACHE.mkdir(parents=True, exist_ok=True)
    ALIASES_FILE.write_text(json.dumps(ALIASES, indent=1, sort_keys=True))
    # Second pass: who links to what is dead.
    for pid, soup in pages.items():
        for ref in page_refs(soup):
            if canonical(ref) not in pages:
                dead[ref].add(pid)
    return pages, order, parents, dead


# --------------------------------------------------------------------------- manifest

def page_title(soup: BeautifulSoup) -> str:
    h1 = soup.select_one(".title-section .title")
    sub = soup.select_one(".title-section .subtitle")
    if h1 and h1.get_text(strip=True):
        text = " ".join(h1.get_text(" ", strip=True).split())
        # Newsletters all share the generic title; the edition is in the subtitle.
        if text == "Global Shapers Community" and sub and sub.get_text(strip=True):
            return " ".join(sub.get_text(" ", strip=True).split())
        return text
    t = soup.title.get_text(strip=True) if soup.title else ""
    return re.sub(r"\s*-\s*GSC$", "", t)


def build_manifest(pages, order, parents):
    manifest = {}
    if MANIFEST.exists():
        manifest = yaml.safe_load(MANIFEST.read_text(encoding="utf-8")) or {}
    used = {v["slug"] for v in manifest.values()}
    home_links = {canonical(r) for r in page_refs(pages[HOME_ID])}
    for pid in order:
        if pid in manifest:
            continue
        soup = pages[pid]
        title = page_title(soup)
        doc_title = re.sub(r"\s*-\s*GSC$", "", soup.title.get_text(strip=True)) if soup.title else title
        m = MONTH_RE.match(doc_title) or MONTH_RE.match(title)
        if pid == HOME_ID:
            slug, section = "index", "home"
        elif m:
            slug = f"newsletter/{m.group(2)}-{MONTHS.index(m.group(1).lower()) + 1:02d}"
            section = "newsletter"
        else:
            slug = slugify(doc_title if doc_title not in ("Global Shapers Community", "Adobe Express") else title, "-")
            section = "guides" if pid in home_links else "other"
        base, n = slug, 2
        while slug in used:
            slug = f"{base}-{n}"
            n += 1
        used.add(slug)
        manifest[pid] = {"slug": slug, "title": title, "section": section}
    for pid in list(manifest):
        manifest[pid]["source"] = f"{BASE}/webpage/{pid}"
    MANIFEST.write_text(
        "# id -> slug. Generated on first run; edit freely, the scraper respects it.\n"
        + yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return manifest


# --------------------------------------------------------------------------- images

_downloaded: dict[str, str] = {}


def download_image(url: str) -> str | None:
    """Download an Adobe resource and return its file name under assets/images."""
    full = urljoin(BASE, url)
    qs = parse_qs(urlparse(full).query)
    m = RESOURCE_RE.search(full)
    if not m:
        return None
    asset = qs.get("asset_id", [m.group(2)])[0]
    if asset == "rendition":
        asset = f"{m.group(1)}-{m.group(2)}"
    if asset in _downloaded:
        return _downloaded[asset]
    existing = list(IMAGES.glob(f"{asset}.*"))
    if existing:
        _downloaded[asset] = existing[0].name
        return existing[0].name
    base = full.split("?")[0] + f"?asset_id={qs.get('asset_id', [''])[0]}"
    r = None
    for candidate in (f"{base}&size={IMAGE_SIZE}", base, full):
        try:
            r = session.get(candidate, timeout=120)
            if r.ok and r.headers.get("content-type", "").startswith("image/"):
                break
        except requests.RequestException:
            r = None
    if r is None or not r.ok:
        print(f"  ! image failed: {full}", file=sys.stderr)
        return None
    ctype = r.headers.get("content-type", "image/jpeg").split(";")[0]
    ext = {"image/jpeg": ".jpg", "image/svg+xml": ".svg"}.get(ctype) or mimetypes.guess_extension(ctype) or ".img"
    IMAGES.mkdir(parents=True, exist_ok=True)
    name = f"{asset}{ext}"
    (IMAGES / name).write_bytes(r.content)
    _downloaded[asset] = name
    time.sleep(DELAY / 2)
    return name


# --------------------------------------------------------------------------- conversion

class Converter:
    def __init__(self, pid: str, soup: BeautifulSoup, manifest: dict):
        self.pid = pid
        self.soup = soup
        self.manifest = manifest
        self.slug = manifest[pid]["slug"]
        self.depth = self.slug.count("/")
        self.used_ids: set[str] = set()
        self.toc_ids: dict[str, str] = {}  # adobe toc item id -> heading anchor

    # ---- paths
    def rel(self, target: str) -> str:
        return "../" * self.depth + target

    def img(self, url: str) -> str | None:
        name = download_image(url)
        return self.rel(f"assets/images/{name}") if name else None

    def resolve_anchor(self, pid: str, frag: str, text: str) -> str:
        frag = re.split(r"https?:", unquote(unquote(frag)))[0]  # some source hrefs are glued together
        if not frag:
            return ""
        known = ANCHORS.get(pid)
        if known is None or frag in known:
            return "#" + frag
        guess = adobe_slug(text)
        if guess in known:
            return "#" + guess
        BROKEN_ANCHORS.append((self.manifest[self.pid]["slug"], self.manifest[pid]["slug"], frag))
        return ""

    def link(self, href: str, text: str = "") -> str:
        href = (href or "").strip()
        m = PAGE_RE.match(href)
        if m and canonical(m.group(1)) in self.manifest:
            tid = canonical(m.group(1))
            frag = ""
            if m.group(2) and "#" in m.group(2):
                frag = self.resolve_anchor(tid, m.group(2).split("#", 1)[1], text)
            target = self.manifest[tid]["slug"] + ".md"
            if tid == self.pid:
                return frag or target.rsplit("/", 1)[-1]
            return self.rel(target) + frag
        if href.startswith("/webpage/") and "/resources/" in href:
            local = self.img(href)
            return local or urljoin(BASE, href)
        if href.startswith("/"):
            return urljoin(BASE, href)
        return href

    # ---- inline
    @staticmethod
    def esc(text: str) -> str:
        text = text.replace("\\", "\\\\")
        for ch in "*_[]`":
            text = text.replace(ch, "\\" + ch)
        return text.replace("<", "&lt;")

    def inline(self, node) -> str:
        if isinstance(node, NavigableString):
            if node.__class__.__name__ in ("Comment", "Doctype"):
                return ""
            return self.esc(re.sub(r"[ \t\r\f\v]+", " ", str(node)))
        if not isinstance(node, Tag):
            return ""
        name = node.name
        inner = "".join(self.inline(c) for c in node.children)
        if name == "br":
            return "\n"
        if name in ("b", "strong", "i", "em"):
            mark = "**" if name in ("b", "strong") else "*"
            core = inner.strip()
            if not core:
                return inner
            lead = inner[: len(inner) - len(inner.lstrip())]
            trail = inner[len(inner.rstrip()):]
            return f"{lead}{mark}{core}{mark}{trail}"
        if name == "a":
            href = node.get("href")
            if not href:
                return inner
            core = inner.strip() or self.esc(href)
            lead = inner[: len(inner) - len(inner.lstrip())]
            trail = inner[len(inner.rstrip()):]
            target = self.link(href, node.get_text(" ", strip=True)).replace(" ", "%20").replace(")", "%29")
            return f"{lead}[{core}]({target}){trail}"
        if name in ("div", "iframe") and (node.select_one("iframe") or name == "iframe"):
            return ""  # handled as block
        return inner

    def text_block(self, node) -> str:
        """Inline content of a block; blank lines in source text become paragraphs."""
        raw = "".join(self.inline(c) for c in node.children)
        paras = []
        for para in re.split(r"\n\s*\n", raw):
            lines = [ln.strip() for ln in para.split("\n")]
            lines = [ln for ln in lines if ln]
            if lines:
                paras.append("  \n".join(lines))  # hard line break
        return "\n\n".join(paras)

    # ---- blocks
    def align(self, node) -> str:
        cls = node.get("class") or []
        if "text-center" in cls or "link-center" in cls:
            return "{ .gsc-center }"
        return ""

    def heading(self, node) -> str:
        level = {"h1": 2, "h2": 2, "h3": 3, "h4": 4}[node.name]
        text = self.text_block(node).replace("  \n", " ").replace("\n\n", " ")
        if not text:
            return ""
        anchor = adobe_slug(node.get_text(" ", strip=True)) or "section"
        base, n = anchor, 1
        while anchor in self.used_ids:
            anchor = f"{base}_{n}"
            n += 1
        self.used_ids.add(anchor)
        if node.get("data-toc-item-id"):
            self.toc_ids[node["data-toc-item-id"]] = anchor
        attrs = f"#{anchor}"
        if self.align(node):
            attrs += " .gsc-center"
        return f"{'#' * level} {text} {{ {attrs} }}"

    def paragraph(self, node) -> str:
        out = []
        text = self.text_block(node)
        if text:
            al = self.align(node)
            out.append(text + ("\n" + al if al else ""))
        for emb in node.select("iframe"):
            out.append(self.embed(emb))
        return "\n\n".join(out)

    def blockquote(self, node) -> str:
        text = self.text_block(node)
        return "\n".join(("> " + ln) if ln else ">" for ln in text.split("\n")) if text else ""

    def lst(self, node, indent: int = 0) -> str:
        ordered = node.name == "ol"
        lines = []
        pad = " " * indent
        n = 1
        for li in node.find_all("li", recursive=False):
            nested = li.find_all(["ul", "ol"], recursive=False)
            for sub in nested:
                sub.extract()
            text = self.text_block(li).replace("\n\n", "  \n").replace("\n", "\n" + pad + "    ")
            marker = f"{n}." if ordered else "-"
            lines.append(f"{pad}{marker} {text}" if text else f"{pad}{marker} &nbsp;")
            n += 1
            for sub in nested:
                lines.append(self.lst(sub, indent + 4))
        return "\n".join(lines)

    def toc_list(self, node) -> str:
        lines = []
        for li in node.find_all("li", recursive=False):
            anchor = self.toc_ids.get(li.get("id"), "")
            text = self.esc(li.get_text(" ", strip=True))
            lines.append(f"- [{text}](#{anchor})" if anchor else f"- {text}")
        return '<div class="gsc-toc" markdown>\n\n' + "\n".join(lines) + "\n\n</div>"

    def figure(self, href: str, caption: str = "", cls: str = "gsc-image",
               width: str | None = None, height: str | None = None) -> str:
        src = self.img(href)
        if not src:
            return ""
        size = ""
        if width and height:
            size = f" width={width} height={height}"
        out = [f'<figure class="{cls}" markdown="span">',
               f"  [![]({src}){{ loading=lazy{size} }}]({src})"]
        if caption:
            out.append(f"  <figcaption>{caption}</figcaption>")
        out.append("</figure>")
        return "\n".join(out)

    def image_block(self, node) -> str:
        ph = node.select_one("[data-href]") or node.select_one("a[href]")
        href = ph.get("data-href") or ph.get("href") if ph else None
        if not href:
            return ""
        cap = node.select_one(".caption")
        caption = self.text_block(cap).replace("\n\n", "<br>") if cap else ""
        return self.figure(href, caption, width=ph.get("data-image-width"), height=ph.get("data-image-height"))

    def embed(self, iframe) -> str:
        src = iframe.get("src") or ""
        m = re.search(r"youtube(?:-nocookie)?\.com/embed/([\w-]+)", src)
        if m:
            vid = m.group(1)
            watch = iframe.get("data-href") or f"https://www.youtube.com/watch?v={vid}"
            return (
                '<div class="gsc-video">'
                f'<iframe src="https://www.youtube-nocookie.com/embed/{vid}" title="YouTube video" loading="lazy" '
                'allow="accelerometer; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" '
                'allowfullscreen></iframe></div>\n\n'
                f"[Watch on YouTube]({watch}){{ .gsc-video-link }}"
            )
        href = iframe.get("data-href") or src
        return f"[{self.esc(href)}]({href})"

    def button(self, node) -> str:
        out = []
        for a in node.select("a.link-button"):
            label = self.text_block(a) or self.esc(a.get("href", ""))
            out.append(f"[{label}]({self.link(a.get('href', ''), a.get_text(" ", strip=True))}){{ .md-button }}")
        for emb in node.select("iframe"):
            out.append(self.embed(emb))
        text = " ".join(o for o in out if "md-button" in o)
        blocks = [t for t in out if "md-button" not in t]
        res = []
        if text:
            res.append(text + ("\n" + self.align(node) if self.align(node) else ""))
        res.extend(blocks)
        return "\n\n".join(res)

    def content_container(self, cc) -> list[str]:
        out = []
        for ch in cc.find_all(recursive=False):
            cls = ch.get("class") or []
            if ch.name in ("h1", "h2", "h3", "h4"):
                out.append(self.heading(ch))
            elif ch.name == "p":
                out.append(self.paragraph(ch))
            elif ch.name == "blockquote":
                out.append(self.blockquote(ch))
            elif ch.name == "ul" and "table-of-contents" in cls:
                out.append(("TOC", ch))
            elif ch.name in ("ul", "ol"):
                out.append(self.lst(ch))
            elif "image" in cls:
                out.append(self.image_block(ch))
            elif "link-button-wrapper" in cls:
                out.append(self.button(ch))
            elif ch.select_one("iframe"):
                out.extend(self.embed(i) for i in ch.select("iframe"))
            else:
                text = self.text_block(ch)
                if text:
                    print(f"  ? {self.pid}: unhandled <{ch.name} class={cls}>", file=sys.stderr)
                    out.append(text)
        return out

    # ---- sections
    def hero(self, sec) -> str:
        bg = sec.select_one(".background-image-placeholder-link")
        title = sec.select_one(".title")
        sub = sec.select_one(".subtitle")
        out = ['<div class="gsc-hero" markdown>']
        if bg is not None:
            src = self.img(bg.get("href") or bg.get("data-href"))
            if src:
                out.append(f"![]({src}){{ .gsc-hero-bg }}")
        if title:
            out.append(f"# {self.text_block(title).replace(chr(10), ' ')}")
        if sub and sub.get_text(strip=True):
            out.append(f'<p class="gsc-hero-subtitle">{self.text_block(sub)}</p>')
        out.append("</div>")
        return "\n\n".join(out)

    def window(self, sec) -> str:
        iframes = sec.select("iframe")
        if iframes:
            return "\n\n".join(self.embed(i) for i in iframes)
        bg = sec.select_one(".background-image-placeholder-link")
        if bg is None:
            return ""
        cap = sec.select_one(".caption, .pull-quote")
        caption = self.text_block(cap) if cap else ""
        return self.figure(bg.get("href") or bg.get("data-href"), caption, cls="gsc-window",
                           width=bg.get("data-image-width"), height=bg.get("data-image-height"))

    def photo_grid(self, sec) -> str:
        out = []
        for group in sec.select(".photo-group-container, .photo-grid > figure"):
            if group.name == "figure":
                continue
            pg = group.select_one(".photo-group")
            m = re.search(r"\bt(\d)-layout", " ".join(pg.get("class", []))) if pg else None
            cols = m.group(1) if m else "3"
            items = []
            for a in group.select("a.photo-image"):
                src = self.img(a.get("data-src") or a.get("href"))
                if src:
                    items.append(f"[![]({src}){{ loading=lazy }}]({src})")
            if items:
                out.append(f'<div class="gsc-photo-grid gsc-cols-{cols}" markdown>\n\n'
                           + "\n".join(items) + "\n\n</div>")
            cap = group.find_next_sibling()
            if cap is not None and "grid-caption" in (cap.get("class") or []):
                out.append(f'<p class="gsc-grid-caption">{self.text_block(cap)}</p>')
        for fig in sec.select(".photo-grid > figure.image, figure.image"):
            ph = fig.select_one("[data-href], a[href]")
            if ph:
                cap = fig.select_one("figcaption")
                out.append(self.figure(ph.get("data-src") or ph.get("data-href") or ph.get("href"),
                                       self.text_block(cap) if cap else ""))
        for cap in sec.select(".grid-caption"):
            if not cap.find_previous_sibling(class_="photo-group-container"):
                out.append(f'<p class="gsc-grid-caption">{self.text_block(cap)}</p>')
        return "\n\n".join(out)

    def credits(self, sec) -> str:
        ps = [self.text_block(p) for p in sec.select(".photo-credits p")]
        ps = [p for p in ps if p]
        if not ps:
            return ""
        return '<div class="gsc-credits" markdown>\n\n' + "\n\n".join(ps) + "\n\n</div>"

    def convert(self) -> str:
        blocks: list = []
        for sec in self.soup.select(".article .section"):
            beh = sec.get("data-section-behavior", "")
            if beh == "default-title":
                blocks.append(self.hero(sec))
            elif beh == "default-single-column":
                for cc in sec.select(".content-container"):
                    blocks.extend(self.content_container(cc))
            elif beh == "default-window":
                blocks.append(self.window(sec))
            elif beh == "default-photo-grid":
                blocks.append(self.photo_grid(sec))
            elif beh == "default-credits":
                blocks.append(self.credits(sec))
            elif beh in ("brand-header", "default-author", ""):
                continue
            else:
                print(f"  ? {self.pid}: unhandled section {beh}", file=sys.stderr)
        # TOC lists need heading anchors, which exist only after the whole page is converted.
        body = [self.toc_list(b[1]) if isinstance(b, tuple) else b for b in blocks]
        body = "\n\n".join(b for b in body if b and b.strip())
        meta = self.manifest[self.pid]
        sub = self.soup.select_one(".title-section .subtitle")
        fm = {
            "title": meta["title"],
            "source_url": meta["source"],
            "source_id": self.pid,
            "scraped_at": scraped_at(self.pid),
        }
        if sub and sub.get_text(strip=True):
            fm["description"] = " ".join(sub.get_text(" ", strip=True).split())
        front = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True)
        # Source link, scrape date and "Last update" are shown by overrides/main.html.
        return f"---\n{front}---\n\n<!-- GENERATED by scraper/scrape.py - do not edit; edit the PT version instead. -->\n\n{body}\n"


# --------------------------------------------------------------------------- outputs

def scraped_at(pid: str) -> str:
    """Date the page's HTML was downloaded (mtime of its cache file)."""
    f = CACHE / f"{pid}.html"
    ts = f.stat().st_mtime if f.exists() else time.time()
    return datetime.date.fromtimestamp(ts).isoformat()


def body_hash(text: str) -> str:
    # A new scrape date alone must not flag translations as outdated.
    text = re.sub(r"^scraped_at:.*\n", "", text, flags=re.M)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def split_page(text: str):
    _, front, body = text.split("---\n", 2)
    return yaml.safe_load(front) or {}, body


def join_page(fm: dict, body: str) -> str:
    return "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True) + "---\n" + body


def write_pt_stub(slug: str, en_text: str):
    path = DOCS_PT / f"{slug}.md"
    if path.exists():
        current, cur_body = split_page(path.read_text(encoding="utf-8"))
        if current.get("translated", True):
            # A human translation: only keep its scrape date in sync with EN.
            en_date = split_page(en_text)[0].get("scraped_at")
            if en_date and current.get("scraped_at") != en_date:
                current["scraped_at"] = en_date
                path.write_text(join_page(current, cur_body), encoding="utf-8")
            return False
    _, front, body = en_text.split("---\n", 2)
    fm = yaml.safe_load(front)
    fm["translation_of_hash"] = body_hash(en_text)
    fm["translated"] = False
    body = body.replace(
        "<!-- GENERATED by scraper/scrape.py - do not edit; edit the PT version instead. -->",
        '!!! note "Tradução pendente"\n    Esta página ainda não foi traduzida. O conteúdo abaixo está em inglês.',
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True) + "---\n" + body,
                    encoding="utf-8")
    return True


def write_nav(manifest, home_order: list[str]):
    groups = collections.defaultdict(list)
    for pid, m in manifest.items():
        groups[m["section"]].append(m["slug"])
    # Guides follow the order in which the home page lists them.
    rank = {manifest[p]["slug"]: i for i, p in reversed(list(enumerate(home_order))) if p in manifest}
    groups["guides"].sort(key=lambda s: rank.get(s, len(rank)))
    groups["newsletter"].sort(reverse=True)
    repo = manifest.get(NEWSLETTER_REPO_ID)
    for lang, cfg in (("en", ROOT / "zensical.toml"), ("pt", ROOT / "zensical.pt.toml")):
        L = NAV_LABELS[lang]
        lines = ["nav = [", f'  {{ "{L["home"]}" = "index.md" }},']
        lines.append(f'  {{ "{L["guides"]}" = [')
        for s in groups["guides"]:
            if repo and s == repo["slug"]:
                continue
            lines.append(f'    "{s}.md",')
        lines.append("  ] },")
        lines.append(f'  {{ "{L["newsletter"]}" = [')
        if repo:
            lines.append(f'    "{repo["slug"]}.md",')
        by_year = collections.defaultdict(list)
        for s in groups["newsletter"]:
            by_year[s.split("/")[1][:4]].append(s)
        for year in sorted(by_year, reverse=True):
            lines.append(f'    {{ "{year}" = [' + ", ".join(f'"{s}.md"' for s in by_year[year]) + "] },")
        lines.append("  ] },")
        if groups["other"]:
            lines.append(f'  {{ "{L["other"]}" = [')
            lines.extend(f'    "{s}.md",' for s in groups["other"])
            lines.append("  ] },")
        lines.append("]")
        text = cfg.read_text(encoding="utf-8")
        new = re.sub(r"(# BEGIN NAV\n).*?(\n# END NAV)", lambda m: m.group(1) + "\n".join(lines) + m.group(2),
                     text, flags=re.S)
        cfg.write_text(new, encoding="utf-8")


def write_report(dead, manifest):
    lines = ["# Dead Adobe links", "",
             "Pages referenced by the guides that Adobe no longer serves (unpublished or deleted).",
             "Links to them keep pointing at the original URL. Generated by `scraper/scrape.py`.", "",
             "| Adobe ID | Original URL | Linked from |", "|---|---|---|"]
    for pid in sorted(dead):
        froms = ", ".join(f"`{manifest[f]['slug']}`" for f in sorted(dead[pid]) if f in manifest)
        lines.append(f"| `{pid}` | {BASE}/webpage/{pid} | {froms} |")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def status():
    rows = []
    for en in sorted(DOCS_EN.rglob("*.md")):
        rel = en.relative_to(DOCS_EN)
        pt = DOCS_PT / rel
        if not pt.exists():
            rows.append(("missing", rel))
            continue
        fm = yaml.safe_load(pt.read_text(encoding="utf-8").split("---\n", 2)[1]) or {}
        if not fm.get("translated"):
            rows.append(("untranslated", rel))
        elif fm.get("translation_of_hash") != body_hash(en.read_text(encoding="utf-8")):
            rows.append(("outdated", rel))
    for state, rel in rows:
        print(f"{state:13} {rel}")
    total = len(list(DOCS_EN.rglob("*.md")))
    print(f"\n{total - len(rows)}/{total} pages translated and up to date")


def mark(paths: list[str]):
    """Flag PT pages as translated and record which EN version they match."""
    for raw in paths:
        pt = Path(raw).resolve()
        rel = pt.relative_to(DOCS_PT.resolve())
        en = DOCS_EN / rel
        _, front, body = pt.read_text(encoding="utf-8").split("---\n", 2)
        fm = yaml.safe_load(front) or {}
        fm["translated"] = True
        fm["translation_of_hash"] = body_hash(en.read_text(encoding="utf-8"))
        pt.write_text("---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True) + "---\n" + body,
                      encoding="utf-8")
        print(f"marked {rel} as translated")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="?", default="scrape", choices=["scrape", "status", "mark"])
    ap.add_argument("paths", nargs="*", help="for 'mark': docs/pt/... files whose translation is done")
    ap.add_argument("--refresh", action="store_true", help="re-download HTML instead of using .scrape-cache/")
    args = ap.parse_args()
    if args.command == "status":
        return status()
    if args.command == "mark":
        return mark(args.paths)

    print("Crawling…")
    pages, order, parents, dead = crawl(args.refresh)
    manifest = build_manifest(pages, order, parents)
    print(f"{len(pages)} live pages, {len(dead)} dead links")

    print("Converting…")
    stubs = 0
    written = set()
    for pid in order:  # pass 1: collect heading anchors of every page
        conv = Converter(pid, pages[pid], manifest)
        conv.convert()
        ANCHORS[pid] = conv.used_ids
    BROKEN_ANCHORS.clear()
    for pid in order:
        conv = Converter(pid, pages[pid], manifest)
        text = conv.convert()
        out = DOCS_EN / f"{manifest[pid]['slug']}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        written.add(out)
        stubs += write_pt_stub(manifest[pid]["slug"], text)
    for stale in DOCS_EN.rglob("*.md"):
        if stale not in written:
            print(f"  removing stale {stale.relative_to(ROOT)}")
            stale.unlink()
    logo = pages[HOME_ID].select_one("img.header-logo")
    if logo is not None and logo.get("src"):
        # safeMode=true keeps the original PNG with transparency (white logo).
        r = session.get(urljoin(BASE, logo["src"].split("&role")[0]) + "&safeMode=true", timeout=60)
        if r.ok and r.headers.get("content-type") == "image/png":
            (IMAGES / "logo.png").write_bytes(r.content)
    write_nav(manifest, [canonical(r) for r in page_refs(pages[HOME_ID])])
    write_report(dead, manifest)
    for src, dst, frag in BROKEN_ANCHORS:
        print(f"  anchor #{frag} not found in {dst} (linked from {src}); link kept without anchor")
    print(f"Done: {len(written)} pages, {len(_downloaded)} images, {stubs} PT stubs written.")


if __name__ == "__main__":
    main()
