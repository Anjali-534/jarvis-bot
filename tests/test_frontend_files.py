"""The chat window's files: what's accepted (checked by content), limits, storage, deletion, text extraction for
every document type, splitting long documents to fit the model, and saying when only part was read."""
import io
import zipfile

import pytest
from PIL import Image

import config
from jarvis.frontend import documents, uploads


def png(size=(40, 30), color="orange"):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def jpg():
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, "JPEG")
    return out.getvalue()


def webp():
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, "WEBP")
    return out.getvalue()


def text_pdf(pages):
    """A small real PDF with one line of text per page (hand-built: no PDF writer needed)."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream.decode()}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objects)} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def scanned_pdf():
    """A PDF that's only a picture (like a scan): no text layer."""
    out = io.BytesIO()
    Image.new("RGB", (300, 400), "white").save(out, "PDF")
    return out.getvalue()


def docx_bytes(*paragraphs, heading=None, table=None):
    import docx

    document = docx.Document()
    if heading:
        document.add_heading(heading, level=1)
    for p in paragraphs:
        document.add_paragraph(p)
    if table:
        t = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                t.cell(r, c).text = value
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def pptx_bytes(*slides):
    from pptx import Presentation

    deck = Presentation()
    for title, body in slides:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
        slide.notes_slide.notes_text_frame.text = f"notes for {title}"
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def xlsx_bytes(rows, sheet="Sales"):
    import openpyxl

    book = openpyxl.Workbook()
    book.active.title = sheet
    for row in rows:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def stored(name, data, tmp_path):
    path = tmp_path / name
    path.write_bytes(data)
    return path


# ---------------------------------------------------------------- the allow-list and content checks
@pytest.mark.parametrize("name, make", [("photo.png", png), ("photo.JPG", jpg), ("photo.jpeg", jpg),
                                        ("photo.webp", webp), ("notes.pdf", lambda: text_pdf(["Hello"])),
                                        ("letter.docx", lambda: docx_bytes("Hi")),
                                        ("deck.pptx", lambda: pptx_bytes(("A", "B"))),
                                        ("sheet.xlsx", lambda: xlsx_bytes([["a", 1]])),
                                        ("todo.txt", lambda: b"buy milk"), ("readme.md", lambda: b"# Title\n\ntext"),
                                        ("data.csv", lambda: b"name,score\nasha,9\n")])
def test_allowed_types_are_accepted(name, make):
    kind, mime = uploads.check(name, make())
    assert kind in ("image", "document") and mime


@pytest.mark.parametrize("name", ["setup.exe", "script.js", "page.html", "archive.zip", "photo.gif", "clip.mp4",
                                  "macro.docm", "noextension", ".env", "photo.svg"])
def test_other_types_are_refused(name):
    with pytest.raises(uploads.Rejected, match="can't open"):
        uploads.check(name, b"anything")


@pytest.mark.parametrize("name, data", [
    ("photo.png", b"MZ\x90\x00 this is really a program"),
    ("photo.jpg", png()),                                   # a PNG named .jpg
    ("notes.pdf", b"<html>not a pdf</html>"),
    ("letter.docx", b"PK\x03\x04 not really a zip"),
    ("letter.docx", None),                                  # a real zip, but not a Word document
    ("notes.txt", b"\x00\x01\x02\x03binary\x00junk" * 10),
    ("photo.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 50),     # a PNG header and nothing behind it
])
def test_content_must_match_the_extension(name, data):
    if data is None:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("hello.txt", "hi")
        data = out.getvalue()
    with pytest.raises(uploads.Rejected, match="doesn't look like"):
        uploads.check(name, data)


def test_size_limits_per_kind(monkeypatch):
    monkeypatch.setitem(uploads.LIMITS, "image", 100)
    with pytest.raises(uploads.Rejected, match="too big"):
        uploads.check("big.png", png((200, 200), "red") + b"\x00" * 200)
    with pytest.raises(uploads.Rejected, match="empty"):
        uploads.check("empty.txt", b"")
    assert uploads.LIMITS["document"] == 25 * uploads.MB


def test_huge_pictures_are_refused(monkeypatch):
    monkeypatch.setattr(uploads, "MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(uploads.Rejected, match="megapixels"):
        uploads.check("wide.png", png((100, 100)))


def test_names_are_cleaned():
    assert uploads.clean_name("C:\\Users\\me\\..\\secret\\report<1>.pdf") == "report1.pdf"
    assert uploads.clean_name("../../etc/passwd") == "passwd"
    assert uploads.clean_name("") == "file"


# ---------------------------------------------------------------- storing and deleting
def test_saved_in_the_data_folder_by_random_id(tmp_path):
    meta = uploads.save("My Photo.png", png())
    assert uploads.folder() == config.LOCAL_DIR / "uploads"
    assert uploads.path_of(meta).parent == uploads.folder()
    assert uploads.path_of(meta).name == f"{meta['id']}.png"   # the name never becomes a path
    assert meta["name"] == "My Photo.png" and meta["consent"] is None
    assert uploads.get(meta["id"])["size"] == len(png())
    assert "path" not in uploads.public(meta) and uploads.public(meta)["may_send"] is None


def test_delete_one_and_all():
    a, b = uploads.save("a.txt", b"first"), uploads.save("b.txt", b"second")
    (uploads.folder() / f"{a['id']}.text.json").write_text("{}")   # made from it: goes too
    assert uploads.delete(a["id"]) and uploads.get(a["id"]) is None
    assert not list(uploads.folder().glob(f"{a['id']}*"))
    assert uploads.get(b["id"])
    assert uploads.delete_all() == 1 and uploads.all_files() == []


@pytest.mark.parametrize("bad", ["../../config", "..\\x", "abc", "0123456789abcdeg", ""])
def test_ids_can_never_reach_outside_the_folder(bad):
    assert uploads.get(bad) is None
    assert uploads.delete(bad) is False


def test_the_folder_has_a_total_limit(monkeypatch):
    monkeypatch.setattr(uploads, "FOLDER_LIMIT", 20)
    uploads.save("a.txt", b"0123456789")
    with pytest.raises(uploads.Rejected, match="full"):
        uploads.save("b.txt", b"0123456789abcdef")


def test_old_uploads_are_cleared(monkeypatch):
    meta = uploads.save("old.txt", b"old")
    meta["at"] -= 8 * 86400
    uploads._write(meta)
    fresh = uploads.save("new.txt", b"new")
    assert uploads.clear_old(7) == 1
    assert uploads.get(fresh["id"]) and uploads.get(meta["id"]) is None


def test_consent_follows_the_setting(monkeypatch):
    meta = uploads.save("a.txt", b"hello")
    assert uploads.may_send(meta) is None           # ask
    meta = uploads.set_consent(meta["id"], True)
    assert uploads.may_send(meta) is True
    monkeypatch.setattr(config, "UPLOAD_SEND", "never")
    assert uploads.may_send(meta) is False          # "never" wins over a yes
    monkeypatch.setattr(config, "UPLOAD_SEND", "always")
    assert uploads.may_send(uploads.set_consent(meta["id"], False)) is True


# ---------------------------------------------------------------- reading every document type
def test_pdf_text_per_page(tmp_path):
    doc = documents.extract(stored("a.pdf", text_pdf(["Photosynthesis basics", "Light reactions"]), tmp_path), ".pdf")
    assert doc.unit == "page" and doc.total == 2
    assert "Photosynthesis basics" in doc.parts[0].text and doc.parts[1].label == "page 2"
    assert doc.scanned == []


def test_a_scanned_pdf_is_noticed(tmp_path):
    doc = documents.extract(stored("scan.pdf", scanned_pdf(), tmp_path), ".pdf")
    assert doc.scanned == [1] and not doc.parts[0].text


def test_scanned_pages_render_as_pictures(tmp_path):
    path = stored("scan.pdf", scanned_pdf(), tmp_path)
    [page] = documents.render_pages(path, [1], longest_side=400)
    assert page.startswith(b"\x89PNG") and Image.open(io.BytesIO(page)).size[1] == 400


def test_broken_pdfs_are_unreadable(tmp_path):
    with pytest.raises(documents.Unreadable):
        documents.extract(stored("bad.pdf", b"%PDF-1.4\nnot really", tmp_path), ".pdf")


def test_docx_paragraphs_headings_and_tables(tmp_path):
    data = docx_bytes("Plants make food from sunlight.", heading="Photosynthesis",
                      table=[["Input", "Output"], ["CO2", "Oxygen"]])
    doc = documents.extract(stored("a.docx", data, tmp_path), ".docx")
    text = doc.text()
    assert "Photosynthesis" in text and "Plants make food" in text and "CO2 | Oxygen" in text
    assert doc.unit == "section"


def test_pptx_slides_and_notes(tmp_path):
    doc = documents.extract(stored("a.pptx", pptx_bytes(("Intro", "Hello class"), ("Plan", "Step one")), tmp_path),
                            ".pptx")
    assert doc.unit == "slide" and doc.total == 2
    assert "Hello class" in doc.parts[0].text and "Speaker notes: notes for Plan" in doc.parts[1].text


def test_xlsx_rows_by_sheet(tmp_path):
    rows = [["Month", "Sales"]] + [[f"M{i}", i * 10] for i in range(1, 151)]
    doc = documents.extract(stored("a.xlsx", xlsx_bytes(rows), tmp_path), ".xlsx")
    assert doc.parts[0].label == "sheet Sales, rows 1 to 100" and doc.parts[1].label == "sheet Sales, rows 101 to 151"
    assert "Month, Sales" in doc.parts[0].text and "M150, 1500" in doc.parts[1].text


def test_csv_and_its_delimiter(tmp_path):
    doc = documents.extract(stored("a.csv", b"name;score\nasha;9\nravi;7\n", tmp_path), ".csv")
    assert doc.total == 3 and "asha, 9" in doc.parts[0].text


@pytest.mark.parametrize("data", ["Namaste dosto. Aaj hum padhenge.".encode("utf-8"),
                                  "Caf\u00e9 menu".encode("cp1252"), "\ufeffHello".encode("utf-16")])
def test_text_files_in_any_common_encoding(tmp_path, data):
    doc = documents.extract(stored("a.txt", data, tmp_path), ".txt")
    assert doc.text().strip() and "\ufffd" not in doc.text()


def test_markdown_headings_start_sections(tmp_path):
    doc = documents.extract(stored("a.md", b"# One\n\nfirst\n\n# Two\n\nsecond", tmp_path), ".md")
    assert [p.text.splitlines()[0] for p in doc.parts] == ["# One", "# Two"]


# ---------------------------------------------------------------- fitting the model's limit
def long_doc(pages=40, words=400):
    parts = [documents.Part("page", n, " ".join(f"word{n}x{i}" for i in range(words))) for n in range(1, pages + 1)]
    return documents.Doc("big.pdf", "page", parts, total=pages)


def test_chunks_fit_the_budget_and_keep_order():
    doc = long_doc()
    chunks = documents.chunks(doc.parts, 3000)
    assert len(chunks) > 1 and all(c.tokens <= 3000 for c in chunks)
    numbers = [p.number for c in chunks for p in c.parts]
    assert numbers == sorted(numbers) and set(numbers) == set(range(1, 41))


def test_a_huge_page_is_split_into_numbered_pieces():
    part = documents.Part("page", 7, "This is a sentence. " * 2000)
    pieces = documents.fit([part], 500)
    assert len(pieces) > 1 and all(documents.tokens(p.text) <= 500 for p in pieces)
    assert pieces[0].label == f"page 7 (1/{len(pieces)})"
    assert "".join(p.text for p in pieces).replace(" ", "") == part.text.replace(" ", "")


def test_pick_finds_the_matching_pages():
    doc = long_doc(30, 200)
    doc.parts[16].text += " The mitochondria is the powerhouse of the cell."
    chosen = documents.pick(doc.parts, "what is the powerhouse of the cell?", 800)
    assert 17 in [p.number for p in chosen]
    assert sum(documents.tokens(p.text) for p in chosen) <= 800


def test_pick_with_nothing_to_match_reads_from_the_start():
    chosen = documents.pick(long_doc(10, 200).parts, "summary please", 1200)
    assert [p.number for p in chosen][0] == 1


def test_coverage_says_what_was_read():
    doc = long_doc(40)
    assert documents.coverage(doc, doc.parts) is None
    assert documents.coverage(doc, doc.parts[:12]) == ("pages 1 to 12", "40 pages")
    assert documents.coverage(doc, [doc.parts[2], doc.parts[8], doc.parts[9]]) == ("pages 3 and 9 to 10", "40 pages")
    assert documents.coverage(doc, [doc.parts[4]]) == ("page 5", "40 pages")


def test_coverage_counts_pages_beyond_the_reading_limit():
    doc = long_doc(5)
    doc.total = 400  # only MAX_PAGES were extracted
    assert documents.coverage(doc, doc.parts) == ("pages 1 to 5", "400 pages")


def test_doc_survives_its_cache():
    doc = long_doc(3, 5)
    doc.scanned = [2]
    again = documents.Doc.from_json(doc.to_json())
    assert again.text() == doc.text() and again.scanned == [2] and again.total == 3
