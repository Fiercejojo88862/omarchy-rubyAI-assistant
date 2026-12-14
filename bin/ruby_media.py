"""Ruby's media toolkit: generate/send images, create and edit PDFs/Word docs.

Used by ruby-chat (and importable by the voice agent). Everything degrades
gracefully on a stock system Python:

* Images — OpenAI-compatible image API if RUBY_IMAGE_API_KEY is set, a local
  Stable Diffusion (A1111-style) API if RUBY_SD_URL is set, otherwise a
  Pillow-generated artwork fallback (seeded from the prompt) so generation
  always works offline.
* Word documents — pure-Python .docx writer/editor (zip + document.xml);
  no dependency needed.
* PDFs — pure-Python PDF writer for creation; pypdf (if installed) for
  appending pages to and extracting text from existing files.

Outputs land in ~/Documents/Ruby Media/ (override with RUBY_MEDIA_DIR),
organized by type: Images/, PDFs/, Word Documents/, Files/.
``send me <path>`` still references the original file where it lives.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import random
import re
import shutil
import textwrap
import time
import urllib.request
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

MEDIA_ROOT = Path(os.environ.get("RUBY_MEDIA_DIR") or (Path.home() / "Documents" / "Ruby Media"))
# Legacy location (pre-Ruby-Media folder); kept only for reference/migration.
LEGACY_MEDIA_DIR = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "voice-assistant" / "media"

SUBDIRS = {
    "image": "Images",
    "pdf": "PDFs",
    "docx": "Word Documents",
    "file": "Files",
}
_EXT_KIND = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image",
    ".pdf": "pdf",
    ".docx": "docx", ".doc": "docx",
}


def kind_for_path(path: str | Path) -> str:
    return _EXT_KIND.get(Path(path).suffix.lower(), "file")


class MediaError(RuntimeError):
    pass


def media_dir(kind: str = "file") -> Path:
    """The subfolder for a media kind, created on demand."""
    sub = MEDIA_ROOT / SUBDIRS.get(kind, SUBDIRS["file"])
    sub.mkdir(parents=True, exist_ok=True)
    return sub


def ensure_media_root() -> Path:
    MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
    for name in SUBDIRS.values():
        (MEDIA_ROOT / name).mkdir(parents=True, exist_ok=True)
    return MEDIA_ROOT


def migrate_legacy_media() -> dict:
    """Copy anything generated into the old flat media dir into Ruby Media/.

    Copies (does not move) so paths already attached in chat history keep
    working. Returns per-kind counts.
    """
    counts = {"image": 0, "pdf": 0, "docx": 0, "file": 0}
    if not LEGACY_MEDIA_DIR.is_dir():
        return counts
    for src in sorted(LEGACY_MEDIA_DIR.iterdir()):
        if not src.is_file():
            continue
        kind = kind_for_path(src)
        dest = media_dir(kind) / src.name
        if dest.exists():
            continue
        shutil.copy2(src, dest)
        counts[kind] += 1
    return counts


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _conf() -> dict:
    out: dict[str, str] = {}
    try:
        conf = Path.home() / ".config" / "voice-assistant" / "voice.conf"
        for line in conf.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            out[k.strip().upper()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out


def _cfg(key: str, default: str = "") -> str:
    return (os.environ.get(key) or _conf().get(key) or default).strip()


# --------------------------------------------------------------------------- #
# Images
# --------------------------------------------------------------------------- #
def _slug(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:maxlen].strip("-") or "image")


def _http_json(url: str, payload: dict, timeout: float = 120.0,
               headers: dict | None = None) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _image_via_api(prompt: str, out: Path) -> bool:
    key = _cfg("RUBY_IMAGE_API_KEY")
    if not key:
        return False
    base = _cfg("RUBY_IMAGE_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = _cfg("RUBY_IMAGE_MODEL", "gpt-image-1")
    data = _http_json(base + "/images/generations",
                      {"model": model, "prompt": prompt, "size": "1024x1024"},
                      headers={"Authorization": f"Bearer {key}"})
    items = data.get("data") or []
    if not items:
        raise MediaError("The image service returned nothing.")
    item = items[0]
    if item.get("b64_json"):
        out.write_bytes(base64.b64decode(item["b64_json"]))
    elif item.get("url"):
        with urllib.request.urlopen(item["url"], timeout=60) as resp:
            out.write_bytes(resp.read())
    else:
        raise MediaError("The image service returned no image data.")
    return True


def _image_via_sd(prompt: str, out: Path) -> bool:
    base = _cfg("RUBY_SD_URL").rstrip("/")
    if not base:
        return False
    data = _http_json(base + "/sdapi/v1/txt2img",
                      {"prompt": prompt, "steps": 25, "width": 1024, "height": 1024})
    images = data.get("images") or []
    if not images:
        raise MediaError("The local image model returned nothing.")
    out.write_bytes(base64.b64decode(images[0]))
    return True


def _image_local_art(prompt: str, out: Path) -> Path:
    """Deterministic Pillow artwork seeded from the prompt (offline fallback)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception as exc:  # pragma: no cover
        raise MediaError(f"Pillow is unavailable for local image generation ({exc}).")
    seed = int(hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    w, h = 1024, 1024
    top = (rng.randint(20, 90), rng.randint(20, 120), rng.randint(90, 200))
    bot = (rng.randint(150, 255), rng.randint(80, 200), rng.randint(20, 140))
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        t = y / h
        row = tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3))
        for x in range(0, w, 4):
            for dx in range(4):
                px[x + dx, y] = row
    draw = ImageDraw.Draw(img, "RGBA")
    for _ in range(26):
        cx, cy = rng.randint(0, w), rng.randint(0, h)
        r = rng.randint(30, 260)
        color = (rng.randint(120, 255), rng.randint(120, 255),
                 rng.randint(120, 255), rng.randint(40, 130))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)
    for _ in range(12):
        x0, y0 = rng.randint(0, w), rng.randint(0, h)
        draw.line([(x0, y0), (rng.randint(0, w), rng.randint(0, h))],
                  fill=(255, 255, 255, rng.randint(60, 160)), width=rng.randint(2, 6))
    try:
        font = ImageFont.load_default(size=34)
    except TypeError:
        font = ImageFont.load_default()
    lines = textwrap.wrap(prompt, width=44)[:4]
    ty = h - 40 - 44 * len(lines)
    for ln in lines:
        bbox = draw.textbbox((0, 0), ln, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((w - tw) // 2, ty), ln, fill=(255, 255, 255), font=font)
        ty += 44
    img.save(out, "PNG")
    return out


def generate_image(prompt: str) -> Path:
    """Generate an image for `prompt`; returns the saved PNG path."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise MediaError("Tell me what the image should show.")
    out = media_dir("image") / f"{_stamp()}-{_slug(prompt)}.png"
    errors = []
    for backend in (_image_via_api, _image_via_sd):
        try:
            if backend(prompt, out):
                return out
        except Exception as exc:
            errors.append(str(exc))
    if errors:
        raise MediaError("Image generation failed: " + "; ".join(errors))
    return _image_local_art(prompt, out)


# --------------------------------------------------------------------------- #
# Word documents (pure Python .docx)
# --------------------------------------------------------------------------- #
_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '</Types>'
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    '</Relationships>'
)


def _docx_paragraph(text: str, bold: bool = False) -> str:
    rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return f"<w:p><w:r>{rpr}<w:t xml:space=\"preserve\">{xml_escape(text)}</w:t></w:r></w:p>"


def _docx_document_xml(paras: list[str]) -> str:
    body = "".join(_docx_paragraph(t) for t in paras)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )


def create_docx(title: str, paragraphs: list[str]) -> Path:
    paras = [str(p) for p in paragraphs if str(p).strip()]
    if title.strip():
        paras = [title.strip()] + paras
    if not paras:
        raise MediaError("Give me some text for the document.")
    out = media_dir("docx") / f"{_stamp()}-{_slug(title or paras[0])}.docx"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml", _docx_document_xml(paras))
    return out


def edit_docx(path: str | Path, *, append_text: str | None = None,
              replace: tuple[str, str] | None = None) -> Path:
    src = Path(path).expanduser()
    if not src.is_file():
        raise MediaError(f"I can't find that document: {src}")
    if not append_text and not replace:
        raise MediaError("Tell me what to change — add text, or replace one thing with another.")
    with zipfile.ZipFile(src, "r") as z:
        names = z.namelist()
        if "word/document.xml" not in names:
            raise MediaError("That doesn't look like a Word document.")
        files = {n: z.read(n) for n in names}
    xml = files["word/document.xml"].decode("utf-8", errors="replace")
    if replace:
        old, new = replace
        if old not in xml:
            raise MediaError(f"\"{old}\" doesn't appear in that document.")
        xml = xml.replace(xml_escape(old), xml_escape(new))
    if append_text:
        add = "".join(_docx_paragraph(ln) for ln in append_text.splitlines() if ln.strip())
        xml = xml.replace("</w:body>", add + "</w:body>", 1)
    files["word/document.xml"] = xml.encode("utf-8")
    out = media_dir("docx") / f"{_stamp()}-{_slug(src.stem)}-edited.docx"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out


# --------------------------------------------------------------------------- #
# PDFs (pure-Python writer; pypdf for editing existing files)
# --------------------------------------------------------------------------- #
def _pdf_escape(text: str) -> str:
    text = (text.replace("\u2014", "-").replace("\u2013", "-")
            .replace("\u2018", "'").replace("\u2019", "'")
            .replace("\u201c", '"').replace("\u201d", '"')
            .replace("\u2026", "...").replace("\u00d7", "x"))
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def _pdf_bytes(pages_text: list[list[str]]) -> bytes:
    """Minimal multi-page PDF: Helvetica, wrapped lines, 54pt margins."""
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)  # 1-based object number

    font_id = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids: list[int] = []
    for lines in pages_text:
        stream_lines = []
        y = 800
        for ln in lines:
            stream_lines.append(f"BT /F1 12 Tf 54 {y} Td ({_pdf_escape(ln)}) Tj ET")
            y -= 18
            if y < 60:
                break
        stream = ("\n".join(stream_lines)).encode("latin-1", errors="replace")
        content_id = add(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        page_id = add(
            b"<< /Type /Page /Parent 0 0 R /MediaBox [0 0 612 842] "
            b"/Contents " + str(content_id).encode() + b" 0 R "
            b"/Resources << /Font << /F1 " + str(font_id).encode() + b" 0 R >> >> >>")
        page_ids.append(page_id)
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    pages_id = add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode())
    # Parent references in page objects used placeholder 0; patch them now.
    objects = [o.replace(b"/Parent 0 0 R", f"/Parent {pages_id} 0 R".encode()) for o in objects]
    catalog_id = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode())
        out.write(body)
        out.write(b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def _wrap(text: str, width: int = 92, per_page: int = 40) -> list[list[str]]:
    lines: list[str] = []
    for para in str(text).splitlines() or [""]:
        lines.extend(textwrap.wrap(para, width=width) or [""])
    return [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[""]]


def create_pdf(title: str, text: str) -> Path:
    body = "\n".join(x for x in [title.strip(), "", text.strip()] if x != "")
    if not body.strip():
        raise MediaError("Give me some text for the PDF.")
    out = media_dir("pdf") / f"{_stamp()}-{_slug(title or text[:40])}.pdf"
    out.write_bytes(_pdf_bytes(_wrap(body)))
    return out


def _pypdf():
    try:
        import pypdf  # noqa: F401
        return pypdf
    except Exception:
        raise MediaError(
            "Editing existing PDFs needs the pypdf library — install it with: "
            "python3 -m pip install --user --break-system-packages pypdf")


def append_pdf_text(path: str | Path, text: str) -> Path:
    pypdf = _pypdf()
    src = Path(path).expanduser()
    if not src.is_file():
        raise MediaError(f"I can't find that PDF: {src}")
    reader = pypdf.PdfReader(str(src))
    writer = pypdf.PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    extra = pypdf.PdfReader(io.BytesIO(_pdf_bytes(_wrap(text))))
    for page in extra.pages:
        writer.add_page(page)
    out = media_dir("pdf") / f"{_stamp()}-{_slug(src.stem)}-edited.pdf"
    with out.open("wb") as fh:
        writer.write(fh)
    return out


def pdf_text(path: str | Path, max_chars: int = 12000) -> str:
    pypdf = _pypdf()
    src = Path(path).expanduser()
    if not src.is_file():
        raise MediaError(f"I can't find that PDF: {src}")
    reader = pypdf.PdfReader(str(src))
    parts = [(page.extract_text() or "") for page in reader.pages]
    return "\n".join(parts)[:max_chars].strip()


# --------------------------------------------------------------------------- #
# Study guides from quiz HTML
# --------------------------------------------------------------------------- #
def parse_quiz_html(path: str | Path) -> list[dict]:
    """Extract weeks/questions from a quiz-style HTML file (embedded JSON)."""
    src = Path(path).expanduser()
    if not src.is_file():
        raise MediaError(f"I can't find that file: {src}")
    text = src.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'<script[^>]*id="quiz-data"[^>]*>(.*?)</script>', text, re.I | re.S)
    if m:
        try:
            data = json.loads(m.group(1))
            if isinstance(data, list) and data and "questions" in data[0]:
                return data
        except Exception:
            pass
    # Fallback: any [] JSON blob containing question objects.
    for blob in re.findall(r"\[.*?\]", text, flags=re.S):
        try:
            data = json.loads(blob)
        except Exception:
            continue
        if isinstance(data, list) and data and isinstance(data[0], dict) and "questions" in data[0]:
            return data
    raise MediaError("I couldn't find quiz questions in that HTML file.")


def make_study_guide(source: str | Path, title: str = "") -> dict:
    """Build PDF + DOCX study guides from a quiz HTML, in her question style."""
    weeks = parse_quiz_html(source)
    src = Path(source).expanduser()
    doc_title = (title or src.stem.replace("_", " ").replace("-", " ")).strip()
    paras: list[str] = [doc_title,
                        f"Generated from {src.name}: {len(weeks)} sections. "
                        "Answers and explanations are included — try each "
                        "question before reading its answer."]
    total = 0
    for week in weeks:
        paras.append("")
        paras.append(str(week.get("title") or week.get("nav") or "Section"))
        if week.get("topics"):
            paras.append(f"Topics: {week['topics']}")
        for idx, q in enumerate(week.get("questions") or [], start=1):
            total += 1
            paras.append("")
            paras.append(f"Q{total}. {q.get('q', '').strip()}")
            if q.get("code"):
                paras.extend(str(q["code"]).splitlines())
            choices = q.get("choices") or []
            correct = set(q.get("correct") or [])
            for ci, choice in enumerate(choices):
                mark = " <-- correct" if ci in correct else ""
                paras.append(f"{chr(65 + ci)}. {choice}{mark}")
            if q.get("explanation"):
                paras.append(f"Why: {q['explanation']}")
    body = "\n".join(paras)
    pdf = create_pdf(doc_title, "\n".join(paras[1:]))
    docx = create_docx(doc_title, paras)
    return {"pdf": pdf, "docx": docx, "weeks": len(weeks), "questions": total,
            "title": doc_title, "source": str(src)}


def find_study_file() -> Path | None:
    """Newest study-guide-like file under the usual folders."""
    roots = [Path.home() / "Documents", Path.home() / "Downloads", Path.home() / "Work"]
    cands: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for pat in ("*study*guide*", "*Study*Guide*"):
            cands.extend(root.rglob(pat))
    files = [c for c in cands if c.is_file()
             and c.suffix.lower() in (".html", ".htm", ".pdf", ".docx", ".txt")
             and not c.name.startswith(".")]
    if not files:
        return None
    return max(files, key=lambda c: c.stat().st_mtime)


def _path_in(text: str) -> Path | None:
    toks = re.findall(r"[^\s\"']+?\.(?:html?|pdf|docx|txt)\b", text or "", re.I)
    for tok in sorted(toks, key=len, reverse=True):
        p = Path(tok).expanduser()
        if p.is_file():
            return p
    return None


# --------------------------------------------------------------------------- #
# Intent parsing for chat/voice turns
# --------------------------------------------------------------------------- #
_IMG_RE = re.compile(
    r"^\s*(?:generate|create|make|draw|paint|design|produce)\b.{0,50}?"
    r"\b(?:image|picture|photo|drawing|illustration|artwork)\b"
    r"(?:\s+of\s+(.+?))?\s*\.?\s*$", re.I | re.S)
_IMG2_RE = re.compile(r"^\s*(?:image|picture|photo)\s+of\s+(.+?)\s*\.?\s*$", re.I | re.S)
_SEND_RE = re.compile(r"^\s*(?:send|share|attach)(?:\s+me)?\s+(?:the\s+)?(?:file\s+)?(.+?)\s*\.?\s*$", re.I)
_CREATE_RE = re.compile(
    r"^\s*(?:create|make|generate|write)(?:\s+me)?\s+(?:a\s+)?(pdf|word(?:\s+doc(?:ument)?)?|docx)\b"
    r"(?:\s+(?:called|titled|named)\s+([^\n:]+?))?\s*(?:[:\-]\s*|\n+|\s+)(.*)$", re.I | re.S)
_EDIT_RE = re.compile(
    r"^\s*(?:edit|modify|update|change)\b.*?\b(\S+?\.(?:pdf|docx))\b(.*)$", re.I | re.S)
_PATH_RE = re.compile(r"(\S+?\.(?:pdf|docx|png|jpe?g|gif|webp|txt|md))", re.I)


def _unquote(s: str) -> str:
    return s.strip().strip("\"'“”‘’").strip()


def media_for_path(raw: str) -> dict | None:
    p = Path(raw).expanduser()
    if not p.is_file():
        raise MediaError(f"I can't find that file: {raw}")
    kind = "image" if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp") else "file"
    return {"kind": kind, "path": str(p), "name": p.name}


def try_media_turn(text: str, context: str = "") -> tuple[str, dict | None] | None:
    """Handle a media request in plain language. None = not a media turn."""
    t = (text or "").strip()
    if not t:
        return None
    low = t.lower()
    full = t + "\n" + (context or "")

    # Study guides: build one from a quiz file, or send the newest existing one.
    if "study guide" in low:
        wants_make = bool(re.search(
            r"\b(generate|create|make|build|write|based on|based off|from)\b", low))
        src = _path_in(t) or _path_in(full)
        if src is None:
            src = find_study_file()
        if src is None:
            return ("I want to, but I can't find a study guide or quiz file on "
                    "here. Give me its path — like: make a study guide from "
                    "~/Documents/.../quiz.html — and I'll build it and attach "
                    "it right here.", None)
        if src.suffix.lower() in (".html", ".htm"):
            guide = make_study_guide(src)
            pdf = guide["pdf"]
            return (f"Okay, done for real this time — I built your study guide "
                    f"from {src.name}: {guide['questions']} questions across "
                    f"{guide['weeks']} sections, in her question style, with "
                    f"answers and explanations. PDF is attached below, and the "
                    f"Word version is saved as {guide['docx'].name}.",
                    {"kind": "file", "path": str(pdf), "name": pdf.name})
        if not wants_make:
            media = media_for_path(str(src))
            return (f"Here's {src.name} — tap it to open.", media)
        if src.suffix.lower() == ".txt":
            text_body = src.read_text(encoding="utf-8", errors="replace")
            out = create_pdf(src.stem.replace("_", " "), text_body)
            return (f"Made a PDF version of {src.name} and attached it below.",
                    {"kind": "file", "path": str(out), "name": out.name})
        media = media_for_path(str(src))
        return (f"Here's {src.name} — tap it to open.", media)

    m = _SEND_RE.match(t)
    if m and (" " in m.group(1).strip() or "." in m.group(1)):
        try:
            media = media_for_path(_unquote(m.group(1)))
        except MediaError:
            media = None
        if media:
            return (f"Here's {media['name']} — tap it to open.", media)

    m = _IMG_RE.match(t) or _IMG2_RE.match(t)
    if m:
        prompt = _unquote(m.group(1) or "")
        if not prompt:
            prompt = re.sub(r"^\s*(?:generate|create|make|draw|paint|design|produce)\b.{0,50}?"
                            r"\b(?:image|picture|photo|drawing|illustration|artwork)\b", "", t, flags=re.I).strip(" :of")
        path = generate_image(prompt or t)
        return (f"Done — here's your image: {prompt or 'as requested'}.",
                {"kind": "image", "path": str(path), "name": path.name})

    m = _EDIT_RE.match(t)
    if m:
        rest = m.group(2) or ""
        # The lazy path group can start mid-token; take the longest real path.
        tokens = re.findall(r"[^\s\"']+?\.(?:pdf|docx)\b", t, re.I)
        src = max(tokens, key=len) if tokens else m.group(1)
        for tok in sorted(tokens, key=len, reverse=True):
            if Path(tok).expanduser().is_file():
                src = tok
                break
        quoted = re.findall(r"[\"“](.+?)[\"”]", rest, flags=re.S)
        rep = re.search(r"replace\s+(.+?)\s+with\s+(.+?)\s*\.?\s*$", rest, re.I | re.S)
        if src.lower().endswith(".docx"):
            if rep:
                out = edit_docx(src, replace=(_unquote(rep.group(1)), _unquote(rep.group(2))))
            elif quoted:
                out = edit_docx(src, append_text=quoted[-1])
            else:
                out = edit_docx(src, append_text=rest.strip(" :.-"))
            return (f"Edited it for you — saved the new version as {out.name}.",
                    {"kind": "file", "path": str(out), "name": out.name})
        if src.lower().endswith(".pdf"):
            add = quoted[-1] if quoted else rest.strip(" :.-")
            out = append_pdf_text(src, add)
            return (f"Added that page for you — saved as {out.name}.",
                    {"kind": "file", "path": str(out), "name": out.name})

    m = _CREATE_RE.match(t)
    if m:
        kind = m.group(1).lower()
        title = _unquote(m.group(2) or "")
        body = (m.group(3) or "").strip()
        # "called Study Notes: <body>" — the regex title stops at the first
        # colon; extend it to the first ": " or newline in the full text.
        if title and body:
            tail = re.split(r"\b(?:called|titled|named)\s+", t, flags=re.I, maxsplit=1)
            if len(tail) == 2:
                rest_all = tail[1]
                cut = rest_all.find(": ")
                nl = rest_all.find("\n")
                if cut > 0 and (nl < 0 or cut < nl):
                    title, body = _unquote(rest_all[:cut]), rest_all[cut + 2:].strip()
                elif nl > 0:
                    title, body = _unquote(rest_all[:nl]), rest_all[nl + 1:].strip()
        if not body and title:
            body, title = title, ""
        if kind.startswith("pdf"):
            out = create_pdf(title or body[:48], body)
            return (f"Made your PDF{' — ' + title if title else ''}. It's ready below.",
                    {"kind": "file", "path": str(out), "name": out.name})
        out = create_docx(title, body.splitlines() or [body])
        return (f"Made your Word document{' — ' + title if title else ''}. It's ready below.",
                {"kind": "file", "path": str(out), "name": out.name})
    return None
