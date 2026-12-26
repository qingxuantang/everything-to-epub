#!/usr/bin/env python3
"""万物书架 · Everything to EPUB — core CLI.

Phase 1 slice 1: library init, markdown intake, dedup, list.
Stdlib only. Web/PDF/docx adapters, index site and EPUB export land in
later slices behind the same normalization core.

Library layout:
    <library>/
      library.json
      categories/<category>/<slug>.md
      categories/<category>/assets/<slug>/...
      index/    (generated, later slice)
      epubs/    (generated, later slice)
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_CATEGORY = "未分类"
FRONTMATTER_FIELDS = [
    "title", "source_type", "source", "author", "date",
    "category", "content_hash", "created_at",
]


class IntakeError(Exception):
    """Loud, user-facing intake failure. Never swallowed."""


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def slugify(title, content_hash):
    slug = re.sub(r"[^\w\u4e00-\u9fff]+", "-", title.strip().lower()).strip("-")
    slug = slug[:60].strip("-") or "untitled"
    return f"{slug}-{content_hash[:8]}"


def content_hash_of(body):
    normalized = re.sub(r"\s+", " ", body).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def dump_frontmatter(meta):
    lines = ["---"]
    for key in FRONTMATTER_FIELDS:
        value = str(meta.get(key, "")).replace("\n", " ")
        lines.append(f"{key}: {value}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def parse_frontmatter(text):
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    meta = {}
    for line in text[4:end].splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta[key.strip()] = value.strip()
    return meta, text[end + 5:].lstrip("\n")


def library_paths(library):
    root = Path(library).expanduser()
    return {
        "root": root,
        "config": root / "library.json",
        "categories": root / "categories",
        "index": root / "index",
        "epubs": root / "epubs",
    }


def cmd_init(args):
    paths = library_paths(args.library)
    for key in ("root", "categories", "index", "epubs"):
        paths[key].mkdir(parents=True, exist_ok=True)
    (paths["categories"] / DEFAULT_CATEGORY).mkdir(exist_ok=True)
    if not paths["config"].exists():
        config = {
            "name": "万物书架",
            "version": 1,
            "created_at": now_iso(),
            "default_category": DEFAULT_CATEGORY,
            "image_max_bytes": 5_000_000,
            "item_image_total_max_bytes": 50_000_000,
            "kindle": {"enabled": False, "address": "", "smtp": {}},
            "delivery": {"cloud_dir": "", "cloud_name": ""},
        }
        paths["config"].write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return {"ok": True, "library": str(paths["root"])}


def require_library(library):
    paths = library_paths(library)
    if not paths["config"].exists():
        raise IntakeError(
            f"library not initialized: {paths['root']} (run init first)"
        )
    return paths


def iter_items(paths):
    items = []
    if not paths["categories"].exists():
        return items
    for md in sorted(paths["categories"].rglob("*.md")):
        if "assets" in md.parts:
            continue
        meta, _ = parse_frontmatter(md.read_text(encoding="utf-8"))
        meta["_path"] = str(md)
        items.append(meta)
    return items


def find_by_hash(paths, content_hash):
    for item in iter_items(paths):
        if item.get("content_hash") == content_hash:
            return item
    return None


def extract_title(body, fallback):
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()
        if line:
            break
    return fallback


IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def localize_images(body, source_dir, assets_dir, config, download_remote=False):
    """Copy relative local images into assets_dir; report skips loudly."""
    report = {"copied": [], "skipped": []}
    total = 0
    total_ref = [0]
    max_one = config.get("image_max_bytes", 5_000_000)
    max_total = config.get("item_image_total_max_bytes", 50_000_000)

    def replace(match):
        nonlocal total
        alt, target = match.group(1), match.group(2)
        if target.startswith("data:"):
            report["skipped"].append({"image": target[:60], "reason": "data URI, not localized"})
            return match.group(0)
        if re.match(r"^(https?:)?//", target):
            if not download_remote:
                report["skipped"].append({"image": target, "reason": "remote, not localized"})
                return match.group(0)
            return download_image(match, alt, target, assets_dir, report,
                                  max_one, max_total, total_ref)
        src = (source_dir / target).resolve()
        if not src.is_file():
            report["skipped"].append({"image": target, "reason": "file not found"})
            return match.group(0)
        size = src.stat().st_size
        if size > max_one or total + size > max_total:
            report["skipped"].append({"image": target, "reason": f"size {size} over cap"})
            return match.group(0)
        assets_dir.mkdir(parents=True, exist_ok=True)
        dest = assets_dir / src.name
        shutil.copy2(src, dest)
        total += size
        total_ref[0] = total
        report["copied"].append(src.name)
        return f"![{alt}](assets/{assets_dir.name}/{src.name})"

    return IMAGE_RE.sub(replace, body), report


def download_image(match, alt, url, assets_dir, report, max_one, max_total,
                   total_ref):
    """Download one remote image into assets_dir; report and keep the
    original link on any failure (never silently drop)."""
    import urllib.request
    if url.startswith("//"):
        url = "https:" + url
    name = re.sub(r"[^\w.\-]+", "_", url.rsplit("/", 1)[-1].split("?")[0])
    if not name or "." not in name:
        name = (name or "image") + ".jpg"
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": WEB_UA})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read(max_one + 1)
    except Exception as exc:  # noqa: BLE001 - reported, not swallowed
        report["skipped"].append(
            {"image": url, "reason": f"download failed: {exc}"})
        return match.group(0)
    if len(data) > max_one or total_ref[0] + len(data) > max_total:
        report["skipped"].append(
            {"image": url, "reason": f"size {len(data)} over cap"})
        return match.group(0)
    assets_dir.mkdir(parents=True, exist_ok=True)
    dest = assets_dir / name
    dest.write_bytes(data)
    total_ref[0] += len(data)
    report["copied"].append(name)
    return f"![{alt}](assets/{assets_dir.name}/{name})"


def add_item(paths, *, title, body, source_type, source, author, date,
             category, source_dir=None, download_remote=False):
    config = json.loads(paths["config"].read_text(encoding="utf-8"))
    category = (category or config.get("default_category")
                or DEFAULT_CATEGORY).strip()
    if "/" in category or category in (".", ".."):
        raise IntakeError(f"invalid category: {category!r}")
    body = body.strip() + "\n"
    if not body.strip():
        raise IntakeError("empty content, nothing to save")
    digest = content_hash_of(body)
    existing = find_by_hash(paths, digest)
    if existing:
        return {"ok": True, "duplicate": True, "title": existing.get("title"),
                "path": existing["_path"], "content_hash": digest}
    slug = slugify(title, digest)
    cat_dir = paths["categories"] / category
    cat_dir.mkdir(parents=True, exist_ok=True)
    image_report = {"copied": [], "skipped": []}
    if source_dir is not None:
        assets_dir = cat_dir / "assets" / slug
        body, image_report = localize_images(
            body, Path(source_dir), assets_dir, config,
            download_remote=download_remote)
    meta = {
        "title": title,
        "source_type": source_type,
        "source": source,
        "author": author or "",
        "date": date or "",
        "category": category,
        "content_hash": digest,
        "created_at": now_iso(),
    }
    dest = cat_dir / f"{slug}.md"
    dest.write_text(dump_frontmatter(meta) + body, encoding="utf-8")
    return {"ok": True, "duplicate": False, "title": title,
            "category": category, "path": str(dest),
            "content_hash": digest, "images": image_report}


def cmd_add_md(args):
    paths = require_library(args.library)
    src = Path(args.file).expanduser()
    if not src.is_file():
        raise IntakeError(f"file not found: {src}")
    text = src.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(text)
    title = args.title or meta.get("title") or extract_title(body, src.stem)
    return add_item(
        paths, title=title, body=body, source_type="markdown",
        source=str(src), author=args.author or meta.get("author", ""),
        date=args.date or meta.get("date", ""),
        category=args.category or meta.get("category", ""),
        source_dir=src.parent,
    )


# ------------------------------------------------------------------ web ----

WEB_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
THIN_CONTENT_CHARS = 1200
EMPTY_CONTENT_CHARS = 100


def fetch_url(url):
    """Fetch a page or raise IntakeError with a user-actionable reason."""
    try:
        import requests
    except ImportError:
        raise IntakeError(
            "web adapter needs requests: pip install requests beautifulsoup4")
    try:
        resp = requests.get(url, headers={"User-Agent": WEB_UA}, timeout=30)
    except Exception as exc:  # noqa: BLE001
        raise IntakeError(f"fetch failed for {url}: {exc}")
    if resp.status_code in (401, 403):
        raise IntakeError(
            f"HTTP {resp.status_code} for {url}: site requires login or "
            "blocks automated access; save the page locally and add it as "
            "a file instead (paywall/login walls are never bypassed)")
    if resp.status_code == 404:
        raise IntakeError(f"HTTP 404 for {url}: page not found")
    if resp.status_code == 429:
        raise IntakeError(
            f"HTTP 429 for {url}: rate limited, try again later")
    if resp.status_code >= 400:
        raise IntakeError(f"HTTP {resp.status_code} for {url}")
    ctype = resp.headers.get("Content-Type", "")
    if "html" not in ctype and "xml" not in ctype and ctype:
        raise IntakeError(
            f"not an HTML page ({ctype}): {url}; download it and use the "
            "file adapter for its type")
    resp.encoding = resp.apparent_encoding or resp.encoding
    return resp.text, resp.url


def extract_with_trafilatura(html):
    import trafilatura
    md = trafilatura.extract(
        html, output_format="markdown", include_images=True,
        include_links=True)
    meta = {}
    try:
        m = trafilatura.extract_metadata(html)
        if m:
            meta = {"title": m.title or "", "author": m.author or "",
                    "date": m.date or ""}
    except Exception:  # noqa: BLE001 - metadata is best-effort
        pass
    return (md or "").strip(), meta


def _inline_md(node):
    parts = []
    for child in node.children:
        name = getattr(child, "name", None)
        if name is None:
            parts.append(str(child))
        elif name in ("strong", "b"):
            parts.append(f"**{_inline_md(child).strip()}**")
        elif name in ("em", "i"):
            parts.append(f"*{_inline_md(child).strip()}*")
        elif name == "code":
            parts.append(f"`{child.get_text()}`")
        elif name == "a" and child.get("href"):
            parts.append(f"[{_inline_md(child).strip()}]"
                         f"({child['href']})")
        elif name == "img" and (child.get("src") or child.get("data-src")):
            src = child.get("src") or child.get("data-src")
            parts.append(f"![{child.get('alt', '')}]({src})")
        elif name == "br":
            parts.append("\n")
        else:
            parts.append(_inline_md(child))
    return "".join(parts)


def extract_with_bs4(html, base_url=""):
    """Fallback extractor: strip chrome, take article/main or the
    densest block, convert block elements to markdown."""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise IntakeError(
            "web adapter needs beautifulsoup4: "
            "pip install requests beautifulsoup4")
    from urllib.parse import urljoin
    soup = BeautifulSoup(html, "html.parser")
    meta = {}
    og = soup.find("meta", property="og:title")
    if og and og.get("content"):
        meta["title"] = og["content"].strip()
    elif soup.title:
        meta["title"] = soup.title.get_text(strip=True)
    author = soup.find("meta", attrs={"name": "author"})
    if author and author.get("content"):
        meta["author"] = author["content"].strip()
    for tag in soup(["script", "style", "nav", "header", "footer",
                     "aside", "form", "noscript", "iframe"]):
        tag.decompose()
    root = soup.find("article") or soup.find("main")
    if root is None:
        candidates = soup.find_all(["div", "section"])
        root = max(candidates,
                   key=lambda d: len(d.get_text(strip=True)),
                   default=soup.body or soup)
    for img in root.find_all("img"):
        src = img.get("src") or img.get("data-src")
        if src and base_url:
            img["src"] = urljoin(base_url, src)
    blocks = []
    for node in root.find_all(
            ["h1", "h2", "h3", "h4", "p", "li", "blockquote", "pre"],
            recursive=True):
        if node.name == "pre":
            text = node.get_text().strip()
            if text:
                blocks.append(f"```\n{text}\n```")
            continue
        text = _inline_md(node).strip()
        text = re.sub(r"[ \t]+", " ", text)
        if not text:
            continue
        if node.name.startswith("h"):
            blocks.append("#" * int(node.name[1]) + " " + text)
        elif node.name == "li":
            blocks.append("- " + text)
        elif node.name == "blockquote":
            blocks.append("> " + text.replace("\n", "\n> "))
        else:
            blocks.append(text)
    # drop exact-duplicate consecutive blocks (nested p/li double-count)
    deduped = []
    for block in blocks:
        if not deduped or deduped[-1] != block:
            deduped.append(block)
    return "\n\n".join(deduped).strip(), meta


def extract_web(html, base_url="", extractor="auto"):
    """Return (markdown, meta, extractor_used)."""
    errors = []
    if extractor in ("auto", "trafilatura"):
        try:
            md, meta = extract_with_trafilatura(html)
            if len(md) >= EMPTY_CONTENT_CHARS:
                return md, meta, "trafilatura"
            errors.append("trafilatura: empty/thin extraction")
        except ImportError:
            errors.append("trafilatura: not installed")
        if extractor == "trafilatura":
            raise IntakeError("; ".join(errors))
    md, meta = extract_with_bs4(html, base_url)
    if len(md) < EMPTY_CONTENT_CHARS:
        raise IntakeError(
            "could not extract article text from this page "
            f"({len(md)} chars; {'; '.join(errors) or 'bs4 fallback'}). "
            "The page may be script-rendered or behind a login; save it "
            "locally and add it as a file instead.")
    return md, meta, "bs4"


def cmd_add_url(args):
    paths = require_library(args.library)
    if args.html_file:
        html_path = Path(args.html_file).expanduser()
        if not html_path.is_file():
            raise IntakeError(f"file not found: {html_path}")
        html = html_path.read_text(encoding="utf-8", errors="replace")
        final_url = args.url
    else:
        html, final_url = fetch_url(args.url)
    body, meta, extractor = extract_web(html, final_url, args.extractor)
    title = args.title or meta.get("title") or extract_title(body, final_url)
    if not body.lstrip().startswith("# "):
        body = f"# {title}\n\n{body}"
    body += f"\n\n---\n\n原文链接：{final_url}\n"
    result = add_item(
        paths, title=title, body=body, source_type="web",
        source=final_url, author=args.author or meta.get("author", ""),
        date=args.date or meta.get("date", ""),
        category=args.category, source_dir=paths["root"],
        download_remote=True)
    result["extractor"] = extractor
    result["chars"] = len(body)
    if len(body) < THIN_CONTENT_CHARS:
        result["warning"] = (
            f"extracted text is thin ({len(body)} chars); the page may be "
            "script-rendered and content may be incomplete")
    return result


# ------------------------------------------------------------- pdf/docx ----


SECTION_RE = re.compile(r"^\[\s*Section\s+\d+\s*\]$", re.I)
LESSON_RE = re.compile(r'^(?:lesson|title)\s*:\s*"?(.+?)"?$', re.I)
NUMBERED_RE = re.compile(r"^(\d+\.\d+(?:\.\d+)?)\s+(\S.{2,60})$")
CHAPTER_RE = re.compile(r"^(第[一二三四五六七八九十百\d]+[章节]|Chapter\s+\d+.*)$", re.I)


def detect_pdf_headings(text):
    """Conservative heading detection for PDFs without an outline.
    Returns text with markdown ## headings inserted. Only explicit
    section markers, lesson/title metadata and numbered short titles."""
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        heading = None
        if SECTION_RE.match(stripped) or CHAPTER_RE.match(stripped):
            heading = stripped.strip("[] ").strip()
        else:
            m = LESSON_RE.match(stripped)
            if m and len(stripped) <= 90:
                heading = m.group(1).strip()
            else:
                m = NUMBERED_RE.match(stripped)
                if m and len(stripped) <= 70 and not stripped.endswith(
                        ("。", ".", "，", ",", "；", ";", "：", ":")):
                    heading = stripped
        if heading and heading != getattr(detect_pdf_headings, "_last", None):
            detect_pdf_headings._last = heading
            out.append("")
            out.append(f"## {heading}")
            out.append("")
        out.append(line)
    return "\n".join(out)

def cmd_add_pdf(args):
    paths = require_library(args.library)
    src = Path(args.file).expanduser()
    if not src.is_file():
        raise IntakeError(f"file not found: {src}")
    try:
        from pypdf import PdfReader
    except ImportError:
        raise IntakeError("PDF adapter needs pypdf: pip install pypdf")
    try:
        reader = PdfReader(str(src))
    except Exception as exc:  # noqa: BLE001
        raise IntakeError(f"cannot read PDF {src}: {exc}")
    if reader.is_encrypted:
        raise IntakeError(
            f"PDF is encrypted: {src}; remove the password first")
    meta = reader.metadata
    meta_title = (getattr(meta, "title", None) or "").strip()
    meta_author = (getattr(meta, "author", None) or "").strip()
    title = args.title or meta_title or src.stem
    # outline -> chapter start pages
    chapters = []
    try:
        def walk(outline, depth=0):
            for entry in outline:
                if isinstance(entry, list):
                    walk(entry, depth + 1)
                else:
                    try:
                        page_no = reader.get_destination_page_number(entry)
                        chapters.append((page_no, depth, entry.title))
                    except Exception:  # noqa: BLE001
                        pass
        walk(reader.outline)
    except Exception:  # noqa: BLE001 - outline is best-effort
        chapters = []
    chapter_by_page = {}
    for page_no, depth, name in chapters:
        chapter_by_page.setdefault(page_no, []).append((depth, name))
    blocks = [f"# {title}"]
    total_chars = 0
    empty_pages = 0
    detected = 0
    for i, page in enumerate(reader.pages):
        for depth, name in chapter_by_page.get(i, []):
            blocks.append("#" * min(2 + depth, 4) + f" {name}")
        text = (page.extract_text() or "").strip()
        if not text:
            empty_pages += 1
            continue
        total_chars += len(text)
        if not chapters:
            text = detect_pdf_headings(text)
            detected += text.count("\n## ")
        blocks.append(text)
    if total_chars < EMPTY_CONTENT_CHARS:
        raise IntakeError(
            f"no extractable text in {src} ({total_chars} chars over "
            f"{len(reader.pages)} pages); this looks like a scanned PDF "
            "without a text layer and needs OCR first")
    result = add_item(
        paths, title=title, body="\n\n".join(blocks),
        source_type="pdf", source=str(src),
        author=args.author or meta_author,
        date=args.date, category=args.category)
    result["pages"] = len(reader.pages)
    result["chapters"] = len(chapters) or detected
    result["chars"] = total_chars
    if not chapters and not detected:
        result["warning"] = (
            "no outline and no chapter headings detected; "
            "the EPUB will be a single chapter")
    if empty_pages:
        result["warning"] = (
            f"{empty_pages}/{len(reader.pages)} pages had no text "
            "(scanned pages or images); those pages are missing")
    return result


def cmd_add_docx(args):
    paths = require_library(args.library)
    src = Path(args.file).expanduser()
    if not src.is_file():
        raise IntakeError(f"file not found: {src}")
    try:
        import docx
    except ImportError:
        raise IntakeError(
            "docx adapter needs python-docx: pip install python-docx")
    try:
        document = docx.Document(str(src))
    except Exception as exc:  # noqa: BLE001
        raise IntakeError(f"cannot read docx {src}: {exc}")
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="e2e-docx-"))
    # extract embedded images, map rId -> filename
    image_names = {}
    for rel in document.part.rels.values():
        if "image" in rel.reltype:
            ext = Path(rel.target_ref).suffix or ".png"
            name = f"img-{len(image_names) + 1}{ext}"
            (tmp / name).write_bytes(rel.target_part.blob)
            image_names[rel.rId] = name
    blocks = []
    title = args.title
    for para in document.paragraphs:
        style = (para.style.name or "").lower()
        # inline images in this paragraph
        for run in para.runs:
            for blip in run._element.iter():
                if blip.tag.endswith("}blip"):
                    rid = blip.get(
                        "{http://schemas.openxmlformats.org/officeDocument/"
                        "2006/relationships}embed")
                    if rid in image_names:
                        blocks.append(f"![]({image_names[rid]})")
        text = para.text.strip()
        if not text:
            continue
        if style.startswith("heading"):
            level = int(style.split()[-1]) if style.split()[-1].isdigit() else 1
            blocks.append("#" * min(level + 1, 4) + f" {text}")
            if not title and level == 1:
                title = text
        elif "list" in style:
            blocks.append(f"- {text}")
        else:
            blocks.append(text)
    for table in document.tables:
        rows = []
        for row in table.rows:
            rows.append("| " + " | ".join(
                c.text.strip().replace("|", "/") for c in row.cells) + " |")
        if rows:
            blocks.append("\n".join(rows))
    body = "\n\n".join(blocks).strip()
    if len(body) < EMPTY_CONTENT_CHARS:
        raise IntakeError(
            f"no extractable text in {src} ({len(body)} chars)")
    title = title or src.stem
    if not body.startswith("# "):
        body = f"# {title}\n\n{body}"
    core = document.core_properties
    result = add_item(
        paths, title=title, body=body, source_type="docx",
        source=str(src),
        author=args.author or (core.author or ""),
        date=args.date, category=args.category, source_dir=tmp)
    result["chars"] = len(body)
    return result


# -------------------------------------------------------------- exports ----

def load_items_with_body(paths):
    items = []
    for item in iter_items(paths):
        meta, body = parse_frontmatter(
            Path(item["_path"]).read_text(encoding="utf-8"))
        item["_body"] = body
        items.append(item)
    return items


def md_to_html(body):
    try:
        import markdown
        return markdown.markdown(
            body, extensions=["tables", "fenced_code"])
    except ImportError:
        import html as html_mod
        return f"<pre>{html_mod.escape(body)}</pre>"


INDEX_CSS = """
body{font-family:system-ui,sans-serif;max-width:860px;margin:2em auto;
padding:0 1em;line-height:1.7;color:#222}
input{width:100%;padding:.6em;font-size:1em;box-sizing:border-box}
.cat{color:#666;font-size:.85em} a{color:#1456a0;text-decoration:none}
li{margin:.4em 0} img{max-width:100%} pre{white-space:pre-wrap}
"""

INDEX_JS = """
const q=document.getElementById('q');
q.addEventListener('input',()=>{
  const needle=q.value.trim().toLowerCase();
  document.querySelectorAll('#items li').forEach(li=>{
    li.style.display=!needle||li.dataset.search.includes(needle)?'':'none';
  });
});
"""


def cmd_build_index(args):
    """Single self-contained index.html. Book titles link to the item's
    own EPUB file; no per-item reading pages are generated."""
    paths = require_library(args.library)
    items = load_items_with_body(paths)
    out_dir = paths["index"]
    out_dir.mkdir(parents=True, exist_ok=True)
    import html as html_mod
    entries = []
    for item in items:
        epub_name = f"{item.get('title', '未命名')}.epub"
        search_text = (item.get("title", "") + " " + item.get("category", "")
                       + " " + item["_body"][:2000]).lower()
        entries.append(
            f"<li data-search='{html_mod.escape(search_text, quote=True)}'>"
            f"<a href='../epubs/{html_mod.escape(epub_name, quote=True)}'>"
            f"{html_mod.escape(item.get('title', ''))}</a> "
            f"<span class='cat'>{html_mod.escape(item.get('category', ''))} · "
            f"{html_mod.escape(item.get('source_type', ''))}</span></li>")
    index_html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>万物书架</title>"
        f"<style>{INDEX_CSS}</style></head><body>"
        "<h1>万物书架</h1>"
        f"<p>共 {len(items)} 篇</p>"
        "<input id='q' placeholder='搜索标题或正文…'>"
        f"<ul id='items'>{''.join(entries)}</ul>"
        f"<script>{INDEX_JS}</script></body></html>")
    (out_dir / "index.html").write_text(index_html, encoding="utf-8")
    return {"ok": True, "items": len(items),
            "index": str(out_dir / "index.html")}


def verify_epub(path, expected_chapters):
    """Post-write gate (doc-index proposal #7 lesson): nav and ncx must
    exist and nav must link every chapter; never publish a broken book."""
    import zipfile
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        nav = [n for n in names if n.endswith("nav.xhtml")]
        ncx = [n for n in names if n.endswith("toc.ncx")]
        if not nav:
            raise IntakeError(f"EPUB verify failed: no nav.xhtml in {path}")
        if not ncx:
            raise IntakeError(f"EPUB verify failed: no toc.ncx in {path}")
        nav_text = zf.read(nav[0]).decode("utf-8", errors="replace")
        links = nav_text.count("<a ")
        if links < expected_chapters:
            raise IntakeError(
                f"EPUB verify failed: nav has {links} links, "
                f"expected at least {expected_chapters}")


def split_chapters(body):
    """Split markdown body into (title, markdown) chapters on ## headings.
    Content before the first ## is the opening chapter."""
    parts = re.split(r"(?m)^##\s+(.+)$", body)
    chapters = []
    intro = parts[0].strip()
    if intro:
        chapters.append((None, intro))
    for i in range(1, len(parts), 2):
        chapters.append((parts[i].strip(), parts[i + 1].strip()))
    return chapters or [(None, body)]


def cmd_build_epub(args):
    """One EPUB per item, named after the item title. Category is a
    folder-like grouping for the index, never the book title."""
    paths = require_library(args.library)
    try:
        from ebooklib import epub
    except ImportError:
        raise IntakeError(
            "EPUB export needs EbookLib: pip install EbookLib markdown")
    items = load_items_with_body(paths)
    if args.category:
        items = [i for i in items
                 if (i.get("category") or DEFAULT_CATEGORY) == args.category]
        if not items:
            raise IntakeError(f"no items in category: {args.category}")
    state_file = paths["epubs"] / ".build-state.json"
    state = {}
    if state_file.exists():
        state = json.loads(state_file.read_text(encoding="utf-8"))
    paths["epubs"].mkdir(parents=True, exist_ok=True)
    built, skipped = [], []
    for item in items:
        title = item.get("title", "未命名")
        out = paths["epubs"] / f"{title}.epub"
        digest = item.get("content_hash", "")
        if state.get(title) == digest and out.exists() and not args.force:
            skipped.append(title)
            continue
        book = epub.EpubBook()
        book.set_identifier(f"everything-to-epub-{digest[:16]}")
        book.set_title(title)
        book.set_language("zh")
        if item.get("author"):
            book.add_author(item["author"])
        embedded = set()
        item_dir = Path(item["_path"]).parent

        def embed(match):
            src = match.group(1)
            asset = item_dir / src
            if not asset.is_file():
                return match.group(0)
            in_book = f"images/{asset.parent.name}-{asset.name}"
            if in_book not in embedded:
                mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                        ".png": "image/png", ".gif": "image/gif",
                        ".webp": "image/webp",
                        ".svg": "image/svg+xml"}.get(
                            asset.suffix.lower(), "image/jpeg")
                book.add_item(epub.EpubItem(
                    uid=in_book, file_name=in_book, media_type=mime,
                    content=asset.read_bytes()))
                embedded.add(in_book)
            return f'src="{in_book}"'

        chapters = []
        for idx, (chap_title, chap_md) in enumerate(
                split_chapters(item["_body"])):
            name = chap_title or title
            chapter = epub.EpubHtml(
                title=name, file_name=f"chap_{idx:03d}.xhtml", lang="zh")
            body_html = md_to_html(chap_md)
            body_html = re.sub(r"<!--.*?-->", "", body_html, flags=re.S)
            body_html = re.sub(r'src="(assets/[^"]+)"', embed, body_html)
            if chap_title:
                import html as html_mod
                body_html = (f"<h2>{html_mod.escape(chap_title)}</h2>"
                             + body_html)
            chapter.content = body_html
            book.add_item(chapter)
            chapters.append(chapter)
        book.toc = chapters
        book.spine = ["nav"] + chapters
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        tmp_out = out.with_suffix(".epub.tmp")
        epub.write_epub(str(tmp_out), book,
                        {"epub3_pages": False, "raise_exceptions": True})
        verify_epub(tmp_out, len(chapters))
        tmp_out.replace(out)
        state[title] = digest
        built.append({"title": title, "category": item.get("category"),
                      "chapters": len(chapters), "path": str(out),
                      "bytes": out.stat().st_size})
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    result = {"ok": True, "built": built, "skipped_unchanged": skipped}
    delivery = deliver_to_cloud(paths, sorted(paths["epubs"].glob("*.epub")))
    if delivery is not None:
        result["delivery"] = delivery
    return result


# --------------------------------------------------------------- kindle ----

KINDLE_MAX_BYTES = 50_000_000  # Send to Kindle attachment limit


def cmd_send_kindle(args):
    """Send category EPUBs to the user's Kindle address via their own SMTP.

    Config lives in library.json:
      "kindle": {"enabled": true, "address": "you@kindle.com",
                 "smtp": {"host": "smtp.example.com", "port": 465,
                          "user": "you@example.com",
                          "password_env": "E2E_SMTP_PASSWORD",
                          "use_ssl": true}}
    The password is read from the named environment variable, never stored
    in the library. Note: Send to Kindle creates a new book per send; it
    does not overwrite the previous edition on the device.
    """
    import os
    paths = require_library(args.library)
    config = json.loads(paths["config"].read_text(encoding="utf-8"))
    kindle = config.get("kindle") or {}
    if not kindle.get("enabled") or not kindle.get("address"):
        raise IntakeError(
            "Kindle delivery is not configured: set kindle.enabled=true "
            "and kindle.address in library.json (your Send to Kindle "
            "address), plus kindle.smtp for your own mail server")
    smtp_cfg = kindle.get("smtp") or {}
    for field in ("host", "user"):
        if not smtp_cfg.get(field):
            raise IntakeError(f"kindle.smtp.{field} is not configured")
    password_env = smtp_cfg.get("password_env", "E2E_SMTP_PASSWORD")
    password = os.environ.get(password_env, "")
    if not password and not args.dry_run:
        raise IntakeError(
            f"SMTP password env var {password_env} is not set; "
            "export it before sending (it is never stored in the library)")
    # build first so what we send is current
    build_args = argparse.Namespace(
        library=args.library, category=args.category, force=False)
    cmd_build_epub(build_args)
    epubs = sorted(paths["epubs"].glob("*.epub"))
    if args.category:
        epubs = [e for e in epubs if e.stem == args.category]
    if not epubs:
        raise IntakeError("no EPUBs to send; library may be empty")
    sent = []
    for epub_path in epubs:
        size = epub_path.stat().st_size
        if size > KINDLE_MAX_BYTES:
            raise IntakeError(
                f"{epub_path.name} is {size} bytes, over the Send to "
                f"Kindle {KINDLE_MAX_BYTES}-byte limit; split the category")
        if args.dry_run:
            sent.append({"file": epub_path.name, "bytes": size,
                         "to": kindle["address"], "dry_run": True})
            continue
        sent.append(_send_epub_mail(epub_path, kindle, smtp_cfg, password))
    return {"ok": True, "sent": sent,
            "note": "Send to Kindle creates a new book per send; "
                    "previous editions are not overwritten"}


def _send_epub_mail(epub_path, kindle, smtp_cfg, password):
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["From"] = smtp_cfg["user"]
    msg["To"] = kindle["address"]
    msg["Subject"] = epub_path.stem
    msg.set_content("Sent by 万物书架 · Everything to EPUB")
    msg.add_attachment(
        epub_path.read_bytes(), maintype="application",
        subtype="epub+zip", filename=epub_path.name)
    host = smtp_cfg["host"]
    port = int(smtp_cfg.get("port", 465))
    try:
        if smtp_cfg.get("use_ssl", True):
            server = smtplib.SMTP_SSL(host, port, timeout=60)
        else:
            server = smtplib.SMTP(host, port, timeout=60)
            server.starttls()
        with server:
            server.login(smtp_cfg["user"], password)
            server.send_message(msg)
    except Exception as exc:  # noqa: BLE001
        raise IntakeError(f"Kindle send failed for {epub_path.name}: {exc}")
    return {"file": epub_path.name, "bytes": epub_path.stat().st_size,
            "to": kindle["address"]}


# -------------------------------------------------------- cloud delivery ----

CLOUD_CANDIDATES = [
    ("iCloud Drive", "Library/Mobile Documents/com~apple~CloudDocs"),
    ("OneDrive", "OneDrive"),
    ("坚果云", "Nutstore Files"),
    ("Dropbox", "Dropbox"),
    ("百度网盘", "BaiduNetdisk"),
    ("Google Drive", "Google Drive"),
]


def detect_cloud_dirs(home=None):
    """Find cloud-sync folders already on this machine.

    The skill never syncs by itself: it writes finished EPUBs into a folder
    the user's cloud client already watches, and the client does the sync.
    """
    home = Path(home) if home else Path.home()
    found = []
    env_onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    if env_onedrive and Path(env_onedrive).is_dir():
        found.append({"name": "OneDrive", "path": str(Path(env_onedrive))})
    for name, rel in CLOUD_CANDIDATES:
        path = home / rel
        if path.is_dir() and all(f["path"] != str(path) for f in found):
            found.append({"name": name, "path": str(path)})
    return found


def cmd_detect_cloud(args):
    found = detect_cloud_dirs()
    return {"cloud_dirs": found,
          "note": "把 EPUB 交付到其中一个云盘的『万物书架』文件夹，手机装对应云盘 App 即可读"
                  if found else
                  "未检测到云盘同步文件夹：可安装坚果云/OneDrive/iCloud 后重试，"
                  "或用微信文件传输等手动方式传 EPUB"}


def cmd_set_cloud(args):
    paths = require_library(args.library)
    config = json.loads(paths["config"].read_text(encoding="utf-8"))
    cloud = Path(args.path).expanduser()
    if not cloud.is_dir():
        raise IntakeError(
            f"云盘文件夹不存在：{cloud}。请确认云盘客户端已安装并登录，"
            "或先运行 detect-cloud 看本机有哪些云盘")
    target = cloud / "万物书架"
    target.mkdir(parents=True, exist_ok=True)
    config.setdefault("delivery", {})["cloud_dir"] = str(target)
    config["delivery"]["cloud_name"] = args.name or cloud.name
    paths["config"].write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"cloud_dir": str(target),
          "note": "之后每次 build-epub 会自动把更新的 EPUB 放入此文件夹，"
                  "云盘客户端负责同步到手机"}


def deliver_to_cloud(paths, epub_files):
    """Copy finished EPUBs into the configured cloud folder, atomically.

    Returns a report dict, or None when cloud delivery is not configured.
    Raises IntakeError when configured but the folder is gone or unwritable:
    never pretend a sync happened.
    """
    config = json.loads(paths["config"].read_text(encoding="utf-8"))
    delivery = config.get("delivery") or {}
    cloud_dir = delivery.get("cloud_dir") or ""
    if not cloud_dir:
        return None
    target = Path(cloud_dir).expanduser()
    if not target.is_dir():
        raise IntakeError(
            f"云盘交付文件夹不存在：{target}。云盘客户端可能未登录或文件夹被移动；"
            "EPUB 已在本地生成，但没有放入云盘")
    copied = []
    for epub in epub_files:
        epub = Path(epub)
        tmp = target / (epub.name + ".tmp")
        try:
            shutil.copyfile(epub, tmp)
            os.replace(tmp, target / epub.name)
        except OSError as exc:
            raise IntakeError(f"放入云盘失败：{epub.name}（{exc}）")
        copied.append(epub.name)
    return {"cloud_dir": str(target),
            "cloud_name": delivery.get("cloud_name") or target.parent.name,
            "copied": copied,
            "note": "已放入云盘同步文件夹，客户端将自动同步到手机"}


def cmd_deliver(args):
    paths = require_library(args.library)
    epubs = sorted(paths["epubs"].glob("*.epub"))
    if not epubs:
        raise IntakeError("还没有 EPUB：先运行 build-epub")
    report = deliver_to_cloud(paths, epubs)
    if report is None:
        raise IntakeError(
            "未配置云盘交付：先运行 detect-cloud，再用 set-cloud 指定云盘文件夹")
    return report

def cmd_list(args):
    paths = require_library(args.library)
    items = iter_items(paths)
    return {"ok": True, "count": len(items),
            "items": [{k: v for k, v in i.items()} for i in items]}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="everything-to-epub")
    parser.add_argument("--json", action="store_true",
                        help="emit machine-readable JSON report")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="initialize a library")
    p.add_argument("--library", required=True)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("add-md", help="add a local markdown file")
    p.add_argument("file")
    p.add_argument("--library", required=True)
    p.add_argument("--category", default="")
    p.add_argument("--title", default="")
    p.add_argument("--author", default="")
    p.add_argument("--date", default="")
    p.set_defaults(func=cmd_add_md)

    p = sub.add_parser("add-url", help="add a webpage by URL")
    p.add_argument("url")
    p.add_argument("--library", required=True)
    p.add_argument("--category", default="")
    p.add_argument("--title", default="")
    p.add_argument("--author", default="")
    p.add_argument("--date", default="")
    p.add_argument("--extractor", default="auto",
                   choices=["auto", "trafilatura", "bs4"])
    p.add_argument("--html-file", default="",
                   help="extract from a saved HTML file instead of fetching")
    p.set_defaults(func=cmd_add_url)

    for name, func, help_text in [
            ("add-pdf", cmd_add_pdf, "add a PDF file"),
            ("add-docx", cmd_add_docx, "add a docx file")]:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("file")
        p.add_argument("--library", required=True)
        p.add_argument("--category", default="")
        p.add_argument("--title", default="")
        p.add_argument("--author", default="")
        p.add_argument("--date", default="")
        p.set_defaults(func=func)

    p = sub.add_parser("build-index", help="build the searchable index site")
    p.add_argument("--library", required=True)
    p.set_defaults(func=cmd_build_index)

    p = sub.add_parser("build-epub", help="build one EPUB per category")
    p.add_argument("--library", required=True)
    p.add_argument("--category", default="")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_build_epub)

    p = sub.add_parser("send-kindle",
                       help="send category EPUBs to Kindle via user SMTP")
    p.add_argument("--library", required=True)
    p.add_argument("--category", default="")
    p.add_argument("--dry-run", action="store_true",
                   help="validate config and files without sending")
    p.set_defaults(func=cmd_send_kindle)

    p = sub.add_parser("detect-cloud", help="detect cloud-sync folders")
    p.set_defaults(func=cmd_detect_cloud)
    p = sub.add_parser("set-cloud", help="set cloud delivery folder")
    p.add_argument("path")
    p.add_argument("--name", default="")
    p.add_argument("--library", required=True)
    p.set_defaults(func=cmd_set_cloud)
    p = sub.add_parser("deliver", help="copy EPUBs to cloud folder")
    p.add_argument("--library", required=True)
    p.set_defaults(func=cmd_deliver)
    p = sub.add_parser("list", help="list library items")
    p.add_argument("--library", required=True)
    p.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except IntakeError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)},
                             ensure_ascii=False))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result.get("duplicate"):
        print(f"已存在，未重复收藏：{result['title']} -> {result['path']}")
    elif "built" in result:
        for book in result["built"]:
            print(f"已生成：{book['path']}（{book['items']} 篇，{book['bytes']} 字节）")
        for category in result["skipped_unchanged"]:
            print(f"未变化，跳过：{category}")
        if not result["built"] and not result["skipped_unchanged"]:
            print("书库为空，没有可生成的 EPUB")
    elif "index" in result:
        print(f"索引站已生成：{result['index']}（共 {result['items']} 篇）")
    elif "sent" in result:
        for item in result["sent"]:
            tag = "（dry-run，未发送）" if item.get("dry_run") else ""
            print(f"Kindle：{item['file']} -> {item['to']}{tag}")
        print(result["note"])
    elif "count" in result:
        print(f"共 {result['count']} 篇")
        for item in result["items"]:
            print(f"- [{item.get('category')}] {item.get('title')}")
    else:
        print(f"OK: {result.get('title') or result.get('library')}")
        if result.get("path"):
            print(result["path"])
        if result.get("warning"):
            print(f"警告：{result['warning']}", file=sys.stderr)
        for skipped in result.get("images", {}).get("skipped", []):
            print(f"图片未本地化：{skipped['image']}（{skipped['reason']}）",
                  file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
