from __future__ import annotations

import re
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .models import Document, Heading, Paragraph

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# A real thesis document.xml is a few megabytes. The cap stops a crafted
# archive (a "zip bomb") from exhausting memory before parsing starts.
MAX_PART_BYTES = 200 * 1024 * 1024

_NUMBER_WORDS = (
    "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    "fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty"
)
_UNIT = r"(?:m|cm|mm|km|nm|µm|μm|g|kg|mg|µg|s|ms|ha|l|ml|ft|yd|mi)"
_NOTE_MARK = re.compile(r"^\d{1,3}(?:\s*[,–-]\s*\d{1,3})*$")
_SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def _note_numbers(mark: str) -> list[int]:
    """Expand an endnote mark such as "3", "1,2" or "4-6" into numbers."""
    numbers: list[int] = []
    for part in re.split(r"\s*,\s*", mark.strip()):
        bounds = re.split(r"\s*[–-]\s*", part)
        if len(bounds) == 2 and bounds[0].isdigit() and bounds[1].isdigit():
            low, high = int(bounds[0]), int(bounds[1])
            if low <= high and high - low <= 50:
                numbers.extend(range(low, high + 1))
                continue
        if part.isdigit():
            numbers.append(int(part))
    return numbers


def _is_exponent(preceding: str) -> bool:
    """True when a superscript number is a power (m², 10⁶), not an endnote."""
    if re.search(rf"\d\s?{_UNIT}$", preceding):
        return True
    if re.search(r"\d$", preceding):
        # "... in 2018²." is an endnote after a year; "10⁶" is a power.
        return not re.search(r"\b(?:19|20)\d{2}$", preceding)
    return False


def _run_parts(run: ET.Element):
    """Yield (kind, value) for the visible pieces of a run in order."""
    for node in run:
        tag = node.tag
        if tag == f"{W}t":
            yield "text", unicodedata.normalize("NFC", node.text or "")
        elif tag in {f"{W}tab", f"{W}br", f"{W}cr"}:
            yield "text", " "
        elif tag == f"{W}noBreakHyphen":
            yield "text", "-"
        elif tag in {f"{W}endnoteReference", f"{W}footnoteReference"}:
            yield "note", f"{tag}:{node.get(f'{W}id', '')}"


def _paragraph_content(paragraph: ET.Element, note_order: dict[str, int] | None = None):
    """Return paragraph text and the endnote markers removed from it.

    Soft line breaks and tabs become spaces, so a heading typed as
    "CHAPTER ONE" + soft return + "INTRODUCTION" is not glued together.
    Superscript numbers and Word endnote references are recorded as note
    markers rather than appended to the last word of the sentence.
    """
    text = ""
    notes: list[tuple[int, int]] = []
    for run in paragraph.iter(f"{W}r"):
        align = run.find(f"{W}rPr/{W}vertAlign")
        superscript = align is not None and align.get(f"{W}val") == "superscript"
        pieces = list(_run_parts(run))
        if superscript:
            visible = "".join(value for kind, value in pieces if kind == "text")
            if _NOTE_MARK.match(visible.strip()) and not _is_exponent(text):
                notes.extend((len(text), number) for number in _note_numbers(visible))
                pieces = [(kind, value) for kind, value in pieces if kind != "text"]
        for kind, value in pieces:
            if kind == "text":
                text += value
            elif note_order is not None:
                number = note_order.setdefault(value, len(note_order) + 1)
                notes.append((len(text), number))
    stripped = text.strip()
    offset = len(text) - len(text.lstrip())
    adjusted = tuple(
        (min(max(0, position - offset), len(stripped)), number) for position, number in notes
    )
    return stripped, adjusted


def _read_part(archive: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_PART_BYTES:
        raise ValueError(f"Cannot read DOCX file: {name} is larger than {MAX_PART_BYTES // (1024 * 1024)} MB")
    data = archive.read(info)
    # Word never writes a DTD. Refusing one blocks entity-expansion attacks.
    if b"<!DOCTYPE" in data[:4096].upper():
        raise ValueError(f"Cannot read DOCX file: {name} contains a DOCTYPE declaration")
    return ET.fromstring(data)


def _read_notes(archive: zipfile.ZipFile, note_order: dict[str, int]) -> list[tuple[int, str]]:
    texts: dict[str, str] = {}
    for part, element, reference in (
        ("word/endnotes.xml", "endnote", "endnoteReference"),
        ("word/footnotes.xml", "footnote", "footnoteReference"),
    ):
        root = _read_part(archive, part)
        if root is None:
            continue
        for note in root.iter(f"{W}{element}"):
            if note.get(f"{W}type") in {"separator", "continuationSeparator", "continuationNotice"}:
                continue
            body = " ".join(
                _paragraph_content(paragraph)[0] for paragraph in note.iter(f"{W}p")
            ).strip()
            texts[f"{W}{reference}:{note.get(f'{W}id', '')}"] = body
    return [
        (number, texts[key])
        for key, number in sorted(note_order.items(), key=lambda item: item[1])
        if key in texts
    ]


def _iter_docx_blocks(container: ET.Element):
    """Yield visible paragraphs and tables through common Word wrappers."""
    for child in container:
        if child.tag in {f"{W}p", f"{W}tbl"}:
            yield child
            continue
        # Structured document tags, custom XML and similar wrappers can hold
        # ordinary visible body content. Recurse without descending into a
        # paragraph or table that has already been yielded.
        yield from _iter_docx_blocks(child)


def _heading_level(text: str, style: str) -> int | None:
    style_match = re.search(r"heading\s*([1-9])", style, re.I)
    if style_match:
        return int(style_match.group(1))
    chapter = re.match(r"^chapter\s+([0-9ivxlcdm]+)\b", text.strip(), re.I)
    if chapter:
        return 1
    # "Chapter One" / "CHAPTER TWO: Literature Review" as a short label line,
    # not a sentence such as "Chapter One presents the background."
    worded = re.match(
        rf"^chapter\s+(?:{_NUMBER_WORDS})\b(?:\s*[:.\-–]?\s*(.*))?$", text.strip(), re.I
    )
    if worded and not re.search(r"[.!?]$", text.strip()) and len(text.split()) <= 10:
        rest = (worded.group(1) or "").strip()
        if not rest or rest[0].isupper():
            return 1
    numbered = re.match(r"^(\d+(?:\.\d+)*)\s+\S", text.strip())
    if numbered:
        return min(numbered.group(1).count(".") + 1, 9)
    return None


def _plain_markers(text: str) -> tuple[str, tuple[tuple[int, int], ...]]:
    """Remove Markdown ``[^n]`` and Unicode superscript note markers."""
    clean = ""
    notes: list[tuple[int, int]] = []
    position = 0
    pattern = re.compile(r"\[\^(\d{1,3})\]|([⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:[,⁻–-][⁰¹²³⁴⁵⁶⁷⁸⁹]+)*)")
    for match in pattern.finditer(text):
        clean += text[position:match.start()]
        position = match.end()
        if match.group(1):
            notes.append((len(clean), int(match.group(1))))
        elif _is_exponent(clean):
            clean += match.group(2).translate(_SUPERSCRIPT_DIGITS)
        else:
            mark = match.group(2).translate(_SUPERSCRIPT_DIGITS).replace("⁻", "-")
            notes.extend((len(clean), number) for number in _note_numbers(mark))
    clean += text[position:]
    return clean, tuple(notes)


def _plain_document(path: Path) -> Document:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    paragraphs: list[Paragraph] = []
    headings: list[Heading] = []
    notes: list[tuple[int, str]] = []
    for raw in lines:
        text = unicodedata.normalize("NFC", raw.strip())
        if not text:
            continue
        definition = re.match(r"^\[\^(\d{1,3})\]:\s*(.*)$", text)
        if definition:
            notes.append((int(definition.group(1)), definition.group(2).strip()))
            continue
        text, markers = _plain_markers(text)
        style = ""
        level = None
        md = re.match(r"^(#{1,6})\s+(.+)$", text)
        if md:
            level, text, style = len(md.group(1)), md.group(2).strip(), f"Heading {len(md.group(1))}"
        else:
            level = _heading_level(text, style)
        index = len(paragraphs) + 1
        paragraphs.append(Paragraph(index, text, style, markers))
        if level:
            headings.append(Heading(index, text, level))
    return Document(path, paragraphs, headings, notes=notes)


def _docx_document(path: Path) -> Document:
    note_order: dict[str, int] = {}
    try:
        with zipfile.ZipFile(path) as archive:
            root = _read_part(archive, "word/document.xml")
            if root is None:
                raise KeyError("There is no item named 'word/document.xml' in the archive")
            body = root.find(f"{W}body")
            blocks = list(_iter_docx_blocks(body)) if body is not None else []
            contents = {
                id(child): _paragraph_content(child, note_order)
                for child in blocks if child.tag == f"{W}p"
            }
            notes = _read_notes(archive, note_order)
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
        raise ValueError(f"Cannot read DOCX file: {exc}") from exc

    if body is None:
        raise ValueError("DOCX has no document body")

    paragraphs: list[Paragraph] = []
    headings: list[Heading] = []
    table_text: list[str] = []
    table_positions: list[int] = []
    table_count = 0

    for child in blocks:
        if child.tag == f"{W}p":
            text, markers = contents[id(child)]
            if not text:
                continue
            style_node = child.find(f"{W}pPr/{W}pStyle")
            style = style_node.get(f"{W}val", "") if style_node is not None else ""
            index = len(paragraphs) + 1
            paragraphs.append(Paragraph(index, text, style, markers))
            level = _heading_level(text, style)
            if level:
                headings.append(Heading(index, text, level))
        elif child.tag == f"{W}tbl":
            table_count += 1
            table_positions.append(len(paragraphs))
            cells: list[str] = []
            for cell in child.iter(f"{W}tc"):
                value = " ".join(
                    _paragraph_content(paragraph)[0] for paragraph in cell.iter(f"{W}p")
                ).strip()
                if value:
                    cells.append(value)
            table_text.append(" | ".join(cells))

    drawing_count = len(root.findall(f".//{W}drawing"))
    raw_text = " ".join(node.text or "" for node in root.iter(f"{W}t"))
    raw_word_count = len(raw_text.split())
    extracted_text = " ".join([*(paragraph.text for paragraph in paragraphs), *table_text])
    # Superscript endnote numbers are separate w:t tokens in the raw count but
    # are held as note markers, so count them as recovered.
    extracted_word_count = len(extracted_text.split()) + sum(
        len({position for position, _ in paragraph.notes}) for paragraph in paragraphs
    )
    extraction_coverage = min(1.0, extracted_word_count / max(1, raw_word_count))
    return Document(
        path, paragraphs, headings, table_count, drawing_count, table_text,
        raw_word_count, extraction_coverage, notes, table_positions,
    )


def load_document(filename: str | Path) -> Document:
    path = Path(filename).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Document not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return _docx_document(path)
    if suffix in {".txt", ".md"}:
        return _plain_document(path)
    raise ValueError("Supported input formats are .docx, .md, and .txt")
