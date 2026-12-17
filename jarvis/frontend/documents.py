"""Text out of documents, on this laptop: pdf, docx, pptx, xlsx, csv, txt, md. Then pieces that fit the AI.

    doc = documents.extract(path, ".pdf")      # Doc: parts (a page, slide, sheet block or section each), total
    doc.scanned                                 # PDF pages with no text layer (scans): read by the AI or OCR
    documents.chunks(doc.parts, budget)        # consecutive parts packed into pieces of <= budget tokens
    documents.pick(doc.parts, question, budget) # the parts that best match a question, in document order
    documents.coverage(doc, parts)             # ("pages 1 to 12", "40 pages") when only part was read, else None

Nothing here talks to the network.
"""
import csv
import io
import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

MAX_PAGES = 300          # pages / slides read from one file
MAX_ROWS = 20_000        # spreadsheet and CSV rows
ROWS_PER_PART = 100
SECTION_CHARS = 3000     # docx / txt / md: a part is about this long
SCANNED_BELOW = 25       # a PDF page with fewer characters of text than this is a scan (or a picture)


class Unreadable(Exception):
    """The file couldn't be opened (damaged, or protected with a password)."""


@dataclass
class Part:
    unit: str      # "page", "slide", "sheet", "section", "rows"
    number: int    # 1-based position (page 3, slide 2, the 4th section...)
    text: str
    label: str = ""  # "page 3", "sheet Sales, rows 1 to 100"

    def __post_init__(self):
        self.label = self.label or f"{self.unit} {self.number}"


@dataclass
class Doc:
    name: str
    unit: str                 # what the parts are: "page", "slide", "sheet", "section", "rows"
    parts: list = field(default_factory=list)
    total: int = 0            # how many units the file has (pages, even beyond MAX_PAGES)
    scanned: list = field(default_factory=list)  # PDF page numbers with no text layer
    ocr: bool = False         # some text came from OCR

    def text(self, parts=None):
        return "\n\n".join(f"[{p.label}]\n{p.text}" for p in (self.parts if parts is None else parts) if p.text)

    def to_json(self):
        return {"name": self.name, "unit": self.unit, "total": self.total, "scanned": self.scanned, "ocr": self.ocr,
                "parts": [[p.unit, p.number, p.text, p.label] for p in self.parts]}

    @classmethod
    def from_json(cls, data):
        return cls(data["name"], data["unit"], [Part(*row) for row in data["parts"]], data["total"],
                   data.get("scanned", []), data.get("ocr", False))


def tokens(text):
    """About how many tokens (4 characters each, the usual rule of thumb; Hindi takes more)."""
    return max(1, len(text or "") // 4)


def decode(data):
    for encoding in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean(text):
    text = (text or "").replace("\r\n", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ---------------------------------------------------------------- per format
def _has_picture(page):
    """Does this PDF page draw a picture (a scan, a photo of text)? Looks at its resources, decodes nothing."""
    try:
        xobjects = (page.get("/Resources") or {}).get("/XObject") or {}
        xobjects = xobjects.get_object() if hasattr(xobjects, "get_object") else xobjects
        for ref in xobjects.values():
            item = ref.get_object() if hasattr(ref, "get_object") else ref
            if item.get("/Subtype") == "/Image" or (item.get("/Subtype") == "/Form" and _has_picture(item)):
                return True
    except Exception:
        return True  # can't tell: let OCR or the vision model have a look
    return False


def _pdf(path, name):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise Unreadable("password")
        pages = reader.pages
        doc = Doc(name, "page", total=len(pages))
        for number, page in enumerate(pages, 1):
            if number > MAX_PAGES:
                break
            try:
                text = _clean(page.extract_text() or "")
            except Exception:  # one broken page shouldn't lose the rest
                text = ""
            if len(text) < SCANNED_BELOW and _has_picture(page):  # a short title page isn't a scan
                doc.scanned.append(number)
            doc.parts.append(Part("page", number, text))
    except (PdfReadError, ValueError, KeyError, OSError) as exc:
        raise Unreadable(str(exc)) from exc
    return doc


def _sections(name, blocks):
    """Paragraph-ish blocks -> sections of about SECTION_CHARS, starting a new one at each heading."""
    doc, current = Doc(name, "section"), []

    def close():
        text = _clean("\n".join(current))
        if text:
            doc.parts.append(Part("section", len(doc.parts) + 1, text))
        current.clear()

    for text, heading in blocks:
        if (heading and current) or sum(len(t) for t in current) + len(text) > SECTION_CHARS:
            close()
        if len(text) > SECTION_CHARS:  # one huge paragraph: split it at sentence ends
            for piece in _split(text, SECTION_CHARS):
                current.append(piece)
                close()
        else:
            current.append(text)
    close()
    doc.total = len(doc.parts)
    return doc


def _docx(path, name):
    import docx
    from docx.table import Table

    try:
        document = docx.Document(str(path))
    except Exception as exc:
        raise Unreadable(str(exc)) from exc
    blocks = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            for row in item.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    blocks.append((" | ".join(cells), False))
        elif item.text.strip():
            style = (getattr(item.style, "name", "") or "").lower()
            blocks.append((item.text.strip(), style.startswith(("heading", "title"))))
    return _sections(name, blocks)


def _pptx(path, name):
    from pptx import Presentation

    try:
        deck = Presentation(str(path))
    except Exception as exc:
        raise Unreadable(str(exc)) from exc
    slides = list(deck.slides)
    doc = Doc(name, "slide", total=len(slides))
    for number, slide in enumerate(slides[:MAX_PAGES], 1):
        lines = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                lines.append(shape.text_frame.text.strip())
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    lines.append(" | ".join(c.text.strip() for c in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            lines.append("Speaker notes: " + slide.notes_slide.notes_text_frame.text.strip())
        doc.parts.append(Part("slide", number, _clean("\n".join(lines))))
    return doc


def _rows_parts(doc, rows, prefix=""):
    """Rows (lists of cell texts) -> parts of ROWS_PER_PART rows, labelled 'rows 1 to 100'."""
    block, first = [], 1
    for index, row in enumerate(rows, 1):
        block.append(", ".join(row))
        if len(block) == ROWS_PER_PART:
            doc.parts.append(Part(doc.unit, len(doc.parts) + 1, "\n".join(block),
                                  f"{prefix}rows {first} to {index}"))
            block, first = [], index + 1
    if block:
        doc.parts.append(Part(doc.unit, len(doc.parts) + 1, "\n".join(block),
                              f"{prefix}rows {first} to {first + len(block) - 1}"))


def _xlsx(path, name):
    import openpyxl

    try:
        book = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    except Exception as exc:
        raise Unreadable(str(exc)) from exc
    doc, left = Doc(name, "sheet", total=len(book.sheetnames)), MAX_ROWS
    try:
        for sheet in book.worksheets:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if v is None else str(v).strip() for v in row]
                while cells and not cells[-1]:
                    cells.pop()
                if any(cells):
                    rows.append(cells)
                if len(rows) >= left:
                    break
            left -= len(rows)
            _rows_parts(doc, rows, f"sheet {sheet.title}, ")
            if left <= 0:
                break
    finally:
        book.close()
    return doc


def _csv(data, name):
    text = decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in row)]
    doc = Doc(name, "rows", total=len(rows))
    _rows_parts(doc, rows[:MAX_ROWS])
    return doc


def _plain(data, name):
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", decode(data)) if p.strip()]
    blocks = [(p, bool(re.match(r"^#{1,6}\s", p))) for p in paragraphs]  # markdown headings start sections
    return _sections(name, blocks)


def extract(path, ext, name=None):
    """The document's text as a Doc. Raises Unreadable."""
    name = name or path.name
    ext = ext.lower()
    if ext == ".pdf":
        return _pdf(path, name)
    if ext == ".docx":
        return _docx(path, name)
    if ext == ".pptx":
        return _pptx(path, name)
    if ext == ".xlsx":
        return _xlsx(path, name)
    if ext == ".csv":
        return _csv(path.read_bytes(), name)
    if ext in (".txt", ".md"):
        return _plain(path.read_bytes(), name)
    raise Unreadable(f"not a document: {ext}")


# ---------------------------------------------------------------- scanned PDF pages
def render_pages(path, numbers, longest_side=1600):
    """PNG bytes of these PDF pages (1-based), for the vision model or OCR. Needs pypdfium2."""
    import pypdfium2 as pdfium

    out = []
    pdf = pdfium.PdfDocument(str(path))
    try:
        for number in numbers:
            page = pdf[number - 1]
            width, height = page.get_size()
            scale = min(3.0, longest_side / max(width, height, 1))
            image = page.render(scale=scale).to_pil().convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, "PNG")
            out.append(buffer.getvalue())
            page.close()
    finally:
        pdf.close()
    return out


# ---------------------------------------------------------------- fitting the AI's limit
def _split(text, max_chars):
    """Text cut into pieces of at most max_chars, at paragraph, then sentence, then word ends."""
    pieces, rest = [], text.strip()
    while len(rest) > max_chars:
        window = rest[:max_chars]
        cut = max(window.rfind("\n\n"), window.rfind("\n"))
        if cut < max_chars // 3:
            cut = max(window.rfind(". "), window.rfind("? "), window.rfind("! "), window.rfind("। "))
            cut = cut + 1 if cut >= max_chars // 3 else window.rfind(" ")
        if cut < max_chars // 3:
            cut = max_chars
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return pieces


def fit(parts, budget):
    """Parts no bigger than `budget` tokens each (a huge page becomes 'page 3 (1/2)', 'page 3 (2/2)')."""
    out = []
    for part in parts:
        if tokens(part.text) <= budget:
            out.append(part)
            continue
        pieces = _split(part.text, budget * 4)
        for index, piece in enumerate(pieces, 1):
            out.append(Part(part.unit, part.number, piece, f"{part.label} ({index}/{len(pieces)})"))
    return out


@dataclass
class Chunk:
    parts: list

    @property
    def text(self):
        return "\n\n".join(f"[{p.label}]\n{p.text}" for p in self.parts if p.text)

    @property
    def tokens(self):
        return tokens(self.text)


def chunks(parts, budget):
    """Consecutive parts packed into chunks of at most `budget` tokens (the document split to fit the model)."""
    out, current, used = [], [], 0
    for part in fit([p for p in parts if p.text], budget):
        size = tokens(f"[{part.label}]\n{part.text}") + 1
        if current and used + size > budget:
            out.append(Chunk(current))
            current, used = [], 0
        current.append(part)
        used += size
    if current:
        out.append(Chunk(current))
    return out


_STOP = set("""a an the and or but of to in on at for with by from is are was were be been it this that these those
what which who whom how why when where do does did can could should would will shall may might me my i you your
we our they their he she his her its as about into over than then so if not no yes please tell explain give show
list find summary summarize summarise key points document file pdf doc page pages slide slides sheet ka ki ke ko
mein me se hai hain tha thi kya kaun kaise kyun batao bata isme iske yeh ye wo woh""".split())


def _terms(text):
    return {w for w in re.findall(r"[a-z0-9ऀ-ॿ]{3,}", (text or "").lower()) if w not in _STOP}


def pick(parts, question, budget):
    """The parts that best match the question (shared words, rarer words count more), as many as fit `budget`
    tokens, in document order. No useful words in the question (or no matches): from the start."""
    parts = fit([p for p in parts if p.text], budget)
    wanted = _terms(question)
    words = [_terms(f"{p.label} {p.text}") for p in parts]
    have = {t: sum(t in w for w in words) for t in wanted}  # rarer words matter more
    scores = [(sum(1.0 / have[t] for t in wanted & w if have[t]), index) for index, w in enumerate(words)]
    order = [i for score, i in sorted(scores, key=lambda s: (-s[0], s[1])) if score > 0]
    seen = set(order)
    order += [i for i in range(len(parts)) if i not in seen]  # then from the start
    chosen, used = set(), 0
    for index in order:
        size = tokens(f"[{parts[index].label}]\n{parts[index].text}") + 1
        if used + size > budget:
            continue
        chosen.add(index)
        used += size
    return [parts[i] for i in sorted(chosen)]


# ---------------------------------------------------------------- saying what was read
def _ranges(numbers):
    numbers = sorted(set(numbers))
    spans, start = [], None
    for index, n in enumerate(numbers):
        if start is None:
            start = n
        if index == len(numbers) - 1 or numbers[index + 1] != n + 1:
            spans.append(f"{start}" if start == n else f"{start} to {n}")
            start = None
    if len(spans) > 4:
        return f"{len(numbers)} of them"
    return spans[0] if len(spans) == 1 else ", ".join(spans[:-1]) + " and " + spans[-1]


_PLURAL = {"page": "pages", "slide": "slides", "sheet": "sheets", "section": "sections", "rows": "rows"}


def coverage(doc, used_parts):
    """(what was read, the whole) when only part of the document was read, e.g. ("pages 1 to 12", "40 pages");
    None when everything with text was read."""
    with_text = {p.number for p in doc.parts if p.text}
    read = {p.number for p in used_parts if p.text}
    whole = max(doc.total, len(doc.parts))
    if read >= with_text and len(doc.parts) >= whole:
        return None
    unit = _PLURAL.get(doc.unit, doc.unit + "s")
    if doc.unit == "rows":
        lines = sum(p.text.count("\n") + 1 for p in used_parts)
        return f"{lines} rows", f"{doc.total} rows"
    noun = unit if len(read) != 1 else doc.unit
    return f"{noun} {_ranges(read)}", f"{whole} {unit}"
