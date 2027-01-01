"""
Files dropped into Chat with DISHA during setup (Zero UI, 1 Jan 2027): read safely, whatever the format.

Every reader turns a file into the same shape, so the classifier (setup_classify) never cares where it
came from:

    {"format": "xlsx", "tables": [{"name", "headers", "rows"}], "text": "...", "lists": [[...]],
     "headings": [...], "notes": ["what was left out and why"], "truncated": bool}

Formats: Excel (.xlsx, .xlsm, .xls), CSV/TSV/TXT (encoding and delimiter sniffed), HTML (every <table>,
lists and text; scripts and styles dropped unread), Markdown (pipe tables, lists, headings), JSON, Word
(.docx) and PDF (text). The kind is taken from the file's first bytes as well as its name, so a renamed
file is still read for what it is.

Safety: nothing in a file is ever run or evaluated. Excel is read values-only (data_only: a formula gives
its last saved value, never re-calculated; macros in .xlsm are not loaded); zip-based files (xlsx, docx)
are refused when they would unpack to more than MAX_UNZIPPED or at a suspicious ratio (zip bombs); XML is
parsed with defusedxml (no entities, no DTDs, no network); HTML <script>/<style> content is skipped; every
reader stops at MAX_ROWS rows, MAX_CELLS cells and MAX_TEXT characters and says so in `notes`.
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from html.parser import HTMLParser
from typing import Dict, List, Optional

MAX_BYTES = 5 * 1024 * 1024          # what one chat upload may be
MAX_ROWS = 5000                      # rows kept per file (as sheet_import.MAX_ROWS)
MAX_COLS = 60
MAX_CELLS = 200_000
MAX_TEXT = 200_000                   # characters of text kept
MAX_TABLES = 20
MAX_UNZIPPED = 60 * 1024 * 1024      # an xlsx/docx may unpack to at most this
MAX_RATIO = 120                      # ... and at most this many times its packed size
MAX_ZIP_MEMBERS = 3000
MAX_PDF_PAGES = 60

EXTENSIONS = {
    ".xlsx": "xlsx", ".xlsm": "xlsx", ".xls": "xls", ".csv": "csv", ".tsv": "tsv", ".txt": "txt",
    ".html": "html", ".htm": "html", ".md": "md", ".markdown": "md", ".json": "json", ".docx": "docx",
    ".pdf": "pdf",
}
ACCEPT = sorted(EXTENSIONS)


class FileProblem(ValueError):
    """The file cannot be read; the message says why, for the person."""


def _empty(fmt: str) -> dict:
    return {"format": fmt, "tables": [], "text": "", "lists": [], "headings": [], "notes": [], "truncated": False}


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).replace("\r\n", "\n").replace("\r", "\n").strip()
    return s[:1000]


def _table(name: str, grid: List[list], out: dict) -> None:
    """Adds a grid (first non-empty row = headers) to the result, within the caps."""
    rows = [[_cell(c) for c in r[:MAX_COLS]] for r in grid]
    while rows and not any(rows[0]):
        rows.pop(0)
    rows = [r for r in rows if any(r)]
    if not rows:
        return
    if len(out["tables"]) >= MAX_TABLES:
        out["truncated"] = True
        if not any("tables were read" in n for n in out["notes"]):
            out["notes"].append(f"Only the first {MAX_TABLES} tables were read.")
        return
    headers = rows[0]
    width = max(len(r) for r in rows)
    headers = headers + [""] * (width - len(headers))
    headers = [h or f"Column {i + 1}" for i, h in enumerate(headers)]
    body = [r + [""] * (width - len(r)) for r in rows[1:]]
    used = sum(len(t["rows"]) for t in out["tables"])
    room = max(0, MAX_ROWS - used)
    if len(body) > room or len(body) * width > MAX_CELLS:
        keep = min(room, MAX_CELLS // max(width, 1))
        out["notes"].append(f"“{name}” has {len(body):,} rows; the first {keep:,} were read.")
        out["truncated"] = True
        body = body[:keep]
    out["tables"].append({"name": name, "headers": headers, "rows": body})


def _add_text(out: dict, text: str) -> None:
    text = (text or "").strip()
    if not text:
        return
    room = MAX_TEXT - len(out["text"])
    if room <= 0:
        out["truncated"] = True
        return
    if len(text) > room:
        text = text[:room]
        out["truncated"] = True
        out["notes"].append(f"Only the first {MAX_TEXT:,} characters of text were read.")
    out["text"] = (out["text"] + "\n" + text).strip()


# --- Which kind of file ---------------------------------------------------------------------------

def sniff(data: bytes, file_name: str) -> str:
    """The format, from the first bytes where they tell, else from the name."""
    name = (file_name or "").lower()
    ext = next((fmt for e, fmt in EXTENSIONS.items() if name.endswith(e)), None)
    head = data[:8]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls"           # an old Excel (OLE) file, whatever its name
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist()[:MAX_ZIP_MEMBERS])
        except zipfile.BadZipFile:
            raise FileProblem("The file looks like a damaged zip/Office file.")
        if "word/document.xml" in names:
            return "docx"
        if any(n.startswith("xl/") for n in names):
            return "xlsx"
        raise FileProblem("This zip file is not an Excel or Word file. Upload the sheet itself.")
    if ext in (None, "txt"):
        start = data[:512].lstrip().lower()
        if start.startswith((b"<!doctype html", b"<html", b"<table")):
            return "html"
        if start[:1] in (b"{", b"["):
            return "json"
    if ext is None:
        raise FileProblem("DISHA reads Excel, CSV, TSV, TXT, HTML, Markdown, JSON, Word (.docx) and PDF files. "
                          "Save the file as one of those and upload it again.")
    return ext


def _check_zip(data: bytes) -> None:
    """Refuses a zip that would unpack to far more than it weighs (a zip bomb), before any reader opens it."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
    except zipfile.BadZipFile:
        raise FileProblem("The file is damaged and cannot be opened.")
    if len(infos) > MAX_ZIP_MEMBERS:
        raise FileProblem("The file holds too many parts to be a normal sheet or document.")
    total = sum(i.file_size for i in infos)
    packed = max(1, sum(i.compress_size for i in infos))
    if total > MAX_UNZIPPED or total / packed > MAX_RATIO and total > 5 * 1024 * 1024:
        raise FileProblem("The file unpacks to far more than its size (it may be a zip bomb), so it was not opened.")
    for i in infos:
        if i.compress_size and i.file_size / i.compress_size > MAX_RATIO * 10 and i.file_size > 1024 * 1024:
            raise FileProblem("A part of the file unpacks to far more than its size, so it was not opened.")


def _decode(data: bytes) -> str:
    """Text in whatever encoding it was saved: BOMs first, then UTF-8, then a best guess, then cp1252."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(data[:200_000]).best()
        if best is not None and best.encoding:
            return data.decode(best.encoding, errors="replace")
    except Exception:  # the guesser is optional
        pass
    return data.decode("cp1252", errors="replace")


# --- Readers ------------------------------------------------------------------------------------------

def _read_delimited(data: bytes, fmt: str) -> dict:
    out = _empty(fmt)
    text = _decode(data)
    if fmt == "txt" and not _looks_delimited(text):
        _read_plain_text(text, out)
        return out
    delimiter = "\t" if fmt == "tsv" else None
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    grid = []
    try:
        for i, row in enumerate(csv.reader(io.StringIO(text), delimiter=delimiter)):
            if i > MAX_ROWS + 1:
                out["truncated"] = True
                break
            grid.append(row)
    except csv.Error as e:
        raise FileProblem(f"The file could not be read as a table ({e}).")
    _table("Sheet", grid, out)
    return out


def _looks_delimited(text: str) -> bool:
    lines = [l for l in text.splitlines()[:20] if l.strip()]
    if len(lines) < 2:
        return False
    for d in ("\t", ",", ";", "|"):
        counts = [l.count(d) for l in lines]
        if counts[0] >= 1 and all(c == counts[0] for c in counts):
            return True
    return False


_BULLET = re.compile(r"^\s*(?:[-*•▪◦]|\d{1,3}[.)])\s+(.*\S)\s*$")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*\S)\s*$")


def _read_plain_text(text: str, out: dict) -> None:
    current: List[str] = []
    for line in text.splitlines():
        m = _BULLET.match(line)
        if m:
            current.append(m.group(1)[:1000])
            continue
        if current:
            out["lists"].append(current)
            current = []
    if current:
        out["lists"].append(current)
    _add_text(out, text)


def _read_excel(data: bytes) -> dict:
    _check_zip(data)
    import openpyxl
    out = _empty("xlsx")
    try:
        # data_only: a formula's last saved value, never evaluated; keep_vba off: macros are not loaded.
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_vba=False)
    except Exception:
        raise FileProblem("The Excel file could not be opened. Save it again as .xlsx and retry.")
    try:
        for sheet in book.worksheets[:MAX_TABLES]:
            grid = []
            for i, row in enumerate(sheet.iter_rows(values_only=True, max_col=MAX_COLS)):
                if i > MAX_ROWS + 1:
                    out["truncated"] = True
                    break
                grid.append(list(row))
            _table(sheet.title, grid, out)
    finally:
        book.close()
    return out


def _read_xls(data: bytes) -> dict:
    try:
        import xlrd
    except ImportError:
        raise FileProblem("Old .xls files cannot be read on this server. Save it as .xlsx and upload again.")
    out = _empty("xls")
    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True, formatting_info=False)
    except Exception:
        raise FileProblem("The .xls file could not be opened. Save it again as .xlsx and retry.")
    try:
        for idx in range(min(book.nsheets, MAX_TABLES)):
            sheet = book.sheet_by_index(idx)
            grid = [sheet.row_values(r, 0, min(sheet.ncols, MAX_COLS)) for r in range(min(sheet.nrows, MAX_ROWS + 1))]
            if sheet.nrows > MAX_ROWS + 1:
                out["truncated"] = True
            _table(sheet.name, grid, out)
    finally:
        book.release_resources()
    return out


class _Html(HTMLParser):
    """Tables, list items, headings and text; anything inside <script>, <style> or <template> is never kept."""
    SKIP = {"script", "style", "template", "noscript", "iframe", "object", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: List[List[list]] = []
        self.stack: List[List[list]] = []
        self.row: Optional[list] = None
        self.cell: Optional[List[str]] = None
        self.lists: List[List[str]] = []
        self.list_stack: List[List[str]] = []
        self.item: Optional[List[str]] = None
        self.headings: List[str] = []
        self.heading: Optional[List[str]] = None
        self.text: List[str] = []
        self.skip = 0

    # Block elements start a new line of text, so a minified page still reads line by line (a rulebook's
    # headings and items, 1 Jan 2027).
    BLOCKS = {"p", "div", "br", "li", "tr", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
              "header", "footer", "blockquote", "pre", "dt", "dd", "hr"}

    def _newline(self, tag):
        if tag in self.BLOCKS and not self.skip and self.text and not self.text[-1].endswith("\n"):
            self.text.append("\n")

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        self._newline(tag)
        if tag == "table":
            self.stack.append([])
        elif tag == "tr" and self.stack:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        elif tag in ("ul", "ol"):
            self.list_stack.append([])
        elif tag == "li" and self.list_stack:
            self.item = []
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.heading = []
        elif tag in ("br", "p", "div") and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        self._newline(tag)
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None and self.stack:
            self.stack[-1].append(self.row)
            self.row = None
        elif tag == "table" and self.stack:
            self.tables.append(self.stack.pop())
        elif tag == "li" and self.item is not None and self.list_stack:
            self.list_stack[-1].append(re.sub(r"\s+", " ", "".join(self.item)).strip())
            self.item = None
        elif tag in ("ul", "ol") and self.list_stack:
            items = [i for i in self.list_stack.pop() if i]
            if items:
                self.lists.append(items)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and self.heading is not None:
            self.headings.append(re.sub(r"\s+", " ", "".join(self.heading)).strip())
            self.heading = None

    def handle_data(self, data):
        if self.skip:
            return
        if self.cell is not None:
            self.cell.append(data)
        if self.item is not None:
            self.item.append(data)
        if self.heading is not None:
            self.heading.append(data)
        if sum(len(t) for t in self.text) < MAX_TEXT:
            self.text.append(data)


def _read_html(data: bytes) -> dict:
    out = _empty("html")
    parser = _Html()
    try:
        parser.feed(_decode(data))
        parser.close()
    except Exception:
        raise FileProblem("The HTML file could not be read.")
    for i, grid in enumerate(parser.tables):
        _table(f"Table {i + 1}", grid, out)
    out["lists"] = parser.lists[:50]
    out["headings"] = [h for h in parser.headings if h][:100]
    _add_text(out, re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", "".join(parser.text))))
    return out


_MD_ROW = re.compile(r"^\s*\|?(.+?)\|?\s*$")
_MD_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _read_markdown(data: bytes) -> dict:
    out = _empty("md")
    text = _decode(data)
    lines = text.splitlines()
    i, n = 0, 0
    current: List[str] = []
    while i < len(lines):
        line = lines[i]
        if "|" in line and i + 1 < len(lines) and _MD_RULE.match(lines[i + 1]):
            grid = [[c.strip() for c in _MD_ROW.match(line).group(1).split("|")]]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                grid.append([c.strip() for c in _MD_ROW.match(lines[i]).group(1).split("|")])
                i += 1
            n += 1
            heading = out["headings"][-1] if out["headings"] else f"Table {n}"
            _table(heading, grid, out)
            continue
        h = _HEADING.match(line)
        if h:
            out["headings"].append(h.group(2)[:200])
        b = _BULLET.match(line)
        if b:
            current.append(re.sub(r"[*_`]", "", b.group(1))[:1000])
        elif current and line.strip() == "":
            out["lists"].append(current)
            current = []
        i += 1
    if current:
        out["lists"].append(current)
    _add_text(out, re.sub(r"[*_`#>]", "", text))
    return out


def _read_json(data: bytes) -> dict:
    out = _empty("json")
    try:
        value = json.loads(_decode(data))
    except ValueError:
        raise FileProblem("The JSON file is not valid JSON.")
    if isinstance(value, dict):
        lists = [(k, v) for k, v in value.items() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if lists:
            for k, v in lists:
                _json_table(str(k), v, out)
        else:
            _table("Values", [["key", "value"]] + [[k, json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list))
                                                    else v] for k, v in list(value.items())[:MAX_ROWS]], out)
    elif isinstance(value, list):
        if value and all(isinstance(x, dict) for x in value[:50]):
            _json_table("Items", value, out)
        else:
            out["lists"].append([_cell(x) for x in value[:MAX_ROWS]])
    return out


def _json_table(name: str, items: list, out: dict) -> None:
    headers: List[str] = []
    for it in items[:200]:
        for k in it:
            if k not in headers and len(headers) < MAX_COLS:
                headers.append(str(k))
    grid = [headers] + [[(json.dumps(it.get(h), ensure_ascii=False) if isinstance(it.get(h), (dict, list))
                          else it.get(h)) for h in headers] for it in items[:MAX_ROWS] if isinstance(it, dict)]
    _table(name, grid, out)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _read_docx(data: bytes) -> dict:
    _check_zip(data)
    from defusedxml import ElementTree as SafeET
    out = _empty("docx")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_UNZIPPED:
                raise FileProblem("The Word file is too large to read.")
            root = SafeET.fromstring(z.read(info))
    except FileProblem:
        raise
    except Exception:
        raise FileProblem("The Word file could not be read. Save it again as .docx and retry.")
    body = root.find(f"{_W}body")
    if body is None:
        return out
    paragraphs: List[str] = []
    current: List[str] = []
    n = 0
    for el in body:
        if el.tag == f"{_W}tbl":
            n += 1
            grid = []
            for tr in el.iter(f"{_W}tr"):
                grid.append([" ".join("".join(t.text or "" for t in p.iter(f"{_W}t")) for p in tc.iter(f"{_W}p")).strip()
                             for tc in tr.findall(f"{_W}tc")])
            _table(f"Table {n}", grid, out)
        elif el.tag == f"{_W}p":
            txt = "".join(t.text or "" for t in el.iter(f"{_W}t")).strip()
            style = el.find(f"{_W}pPr/{_W}pStyle")
            style_name = (style.get(f"{_W}val") if style is not None else "") or ""
            is_list = el.find(f"{_W}pPr/{_W}numPr") is not None or style_name.lower().startswith("list")
            if is_list and txt:
                current.append(txt[:1000])
            else:
                if current:
                    out["lists"].append(current)
                    current = []
                if txt and style_name.lower().startswith(("heading", "title")):
                    out["headings"].append(txt[:200])
            if txt:
                paragraphs.append(txt)
    if current:
        out["lists"].append(current)
    _add_text(out, "\n".join(paragraphs))
    return out


def _read_pdf(data: bytes) -> dict:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise FileProblem("PDF files cannot be read on this server. Copy the text into a .txt or .docx file.")
    out = _empty("pdf")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise FileProblem("The PDF is password-protected. Upload a copy without a password.")
        pages = reader.pages
        for i, page in enumerate(pages):
            if i >= MAX_PDF_PAGES:
                out["truncated"] = True
                out["notes"].append(f"Only the first {MAX_PDF_PAGES} pages were read.")
                break
            _add_text(out, page.extract_text() or "")
            if len(out["text"]) >= MAX_TEXT:
                break
    except FileProblem:
        raise
    except Exception:
        raise FileProblem("The PDF could not be read. If it is a scan, type the details instead.")
    if not out["text"].strip():
        out["notes"].append("The PDF has no text DISHA can read (it may be a scanned image).")
    # Lines that line up in columns (two or more spaces apart) are read as a table too.
    lines = [l for l in out["text"].splitlines() if l.strip()]
    grid = [re.split(r"\s{2,}|\t", l.strip()) for l in lines]
    widths = [len(r) for r in grid]
    if len(grid) >= 3 and widths[0] >= 2 and sum(1 for w in widths if w == widths[0]) >= max(3, len(grid) * 0.6):
        _table("Table 1", [r for r in grid if len(r) == widths[0]], out)
    bullets = [m.group(1)[:1000] for m in (_BULLET.match(l) for l in lines) if m]
    if bullets:
        out["lists"].append(bullets)
    return out


READERS = {"xlsx": _read_excel, "xls": _read_xls, "html": _read_html, "md": _read_markdown, "json": _read_json,
           "docx": _read_docx, "pdf": _read_pdf}


def read(data: bytes, file_name: str) -> dict:
    """The file as tables, lists and text (see the module's docstring); FileProblem when it cannot be read."""
    if not data:
        raise FileProblem("The file is empty.")
    if len(data) > MAX_BYTES:
        raise FileProblem(f"The file is over {MAX_BYTES // (1024 * 1024)} MB. Split it into smaller files.")
    fmt = sniff(data, file_name)
    if fmt in ("csv", "tsv", "txt"):
        out = _read_delimited(data, fmt)
    else:
        out = READERS[fmt](data)
    if not out["tables"] and not out["lists"] and not out["text"].strip():
        raise FileProblem("DISHA found nothing to read in the file.")
    return out


def table_csv(headers: List[str], rows: List[List[str]]) -> bytes:
    """A table as CSV bytes, as sheet_import reads them."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


def summary(parsed: dict) -> Dict[str, object]:
    """Counts for the file chip: tables, rows, lists, characters."""
    return {"format": parsed["format"], "tables": len(parsed["tables"]),
            "rows": sum(len(t["rows"]) for t in parsed["tables"]),
            "lists": len(parsed["lists"]), "chars": len(parsed["text"]), "truncated": parsed["truncated"],
            "notes": parsed["notes"][:6]}
