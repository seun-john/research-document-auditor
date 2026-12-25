from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .models import Document, Paragraph

BIBLIOGRAPHY_HEADINGS = {
    "references",
    "reference list",
    "bibliography",
    "works cited",
    "literature cited",
}

# Headings that open a list of numbered notes rather than a bibliography.
NOTE_HEADINGS = {"endnotes", "end notes", "notes", "footnotes", "foot notes"}

BibliographyRanges = list[tuple[int, int]]

# Every upper-case Latin letter, including Latin Extended Additional, so that
# Yoruba names such as "Ọlátúnjí" and "Ṣóyínká" start a narrative citation.
_UPPER = "".join(
    re.escape(char)
    for block in ((0x41, 0x250), (0x1E00, 0x1F00))
    for char in map(chr, range(*block))
    if char.isupper()
)
_LETTER = r"(?:[^\W\d_]|[\u0300-\u036f'’-])"
_NAME = rf"[{_UPPER}]{_LETTER}+"

# Words that mark a multi-word author as an organisation rather than a person.
_ORGANISATION_WORDS = {
    "ministry", "commission", "organization", "organisation", "centre", "center",
    "council", "agency", "programme", "program", "department", "bureau", "institute",
    "office", "fund", "bank", "association", "society", "board", "service", "services",
    "authority", "corporation", "foundation", "government", "committee", "survey",
    "statistics", "nations", "federal", "national", "state", "university", "hospital",
    "group", "network", "alliance", "initiative", "project", "union", "federation",
    "consortium", "icf", "unit", "agencies", "trust", "college", "control", "development",
}
_CONNECTORS = {"of", "for", "and", "the", "on", "in", "to", "de", "des", "du", "la", "&"}
_ACRONYM = re.compile(r"^(?=(?:[^a-z]*[A-Z]){2})[A-Z][A-Za-z]{0,3}(?:[A-Z][A-Za-z]{0,3})*$")


@dataclass(frozen=True, order=True)
class CitationKey:
    author: str
    year: str
    # Not part of identity: how to show the key and whether it is an organisation.
    label: str = field(default="", compare=False)
    corporate: bool = field(default=False, compare=False)

    def display(self) -> str:
        return f"{self.label or self.author.title()} ({self.year})"


@dataclass(frozen=True)
class CitationOccurrence:
    key: CitationKey
    paragraph: int
    raw: str


@dataclass(frozen=True)
class ReferenceEntry:
    key: CitationKey | None
    paragraph: int
    raw: str
    doi: str | None = None


def _is_bibliography_heading(text: str) -> bool:
    stripped = text.strip()
    normalized = re.sub(r"[^a-z ]", " ", stripped.casefold())
    normalized = " ".join(normalized.split())
    if normalized in BIBLIOGRAPHY_HEADINGS:
        return True
    # A section label is not a sentence. Without this, prose such as "See the
    # references section" would open a bibliography range and hide the rest of
    # the document from every body check.
    if re.search(r"[.,;:!?]$", stripped):
        return False
    words = normalized.split()
    return len(words) <= 5 and (
        any(word.startswith("bibliograph") for word in words)
        or "references" in words
        or ("reference" in words and any(word in {"list", "cited"} for word in words))
    )


def _is_note_heading(text: str) -> bool:
    normalized = " ".join(re.sub(r"[^a-z ]", " ", text.casefold()).split())
    return normalized in NOTE_HEADINGS


def note_ranges(document: Document) -> BibliographyRanges:
    """Paragraph ranges of "Endnotes"/"Notes" sections typed into the body."""
    ranges: BibliographyRanges = []
    heading_by_index = {heading.paragraph_index: heading for heading in document.headings}
    document_end = max((paragraph.index for paragraph in document.paragraphs), default=0) + 1
    for paragraph in document.paragraphs:
        if not _is_note_heading(paragraph.text):
            continue
        heading = heading_by_index.get(paragraph.index)
        level = heading.level if heading else 1
        end = min(
            (
                item.paragraph_index for item in document.headings
                if item.paragraph_index > paragraph.index and item.level <= level
            ),
            default=document_end,
        )
        ranges.append((paragraph.index, end))
    return ranges


def endnote_list(document: Document, ranges: BibliographyRanges | None = None) -> list[tuple[int, str, int]]:
    """Numbered notes as (number, text, paragraph); paragraph 0 = Word notes part."""
    selected = note_ranges(document) if ranges is None else ranges
    notes = [(number, text, 0) for number, text in document.notes]
    for paragraph in document.paragraphs:
        if not any(start < paragraph.index < end for start, end in selected):
            continue
        match = re.match(r"^\s*\[?\^?(\d{1,3})(?:[.)\]:]|\s)\s*(.+)$", paragraph.text)
        if match:
            notes.append((int(match.group(1)), match.group(2).strip(), paragraph.index))
    return notes


def note_references(document: Document, excluded: BibliographyRanges | None = None) -> list[tuple[int, int]]:
    """Endnote numbers used in the body as (number, paragraph), in reading order."""
    output: list[tuple[int, int]] = []
    for paragraph in document.paragraphs:
        if excluded and _inside_ranges(paragraph.index, excluded):
            continue
        output.extend((number, paragraph.index) for _, number in paragraph.notes)
    return output


def _is_appendix_boundary(text: str) -> bool:
    normalized = re.sub(r"[^a-z0-9 ]+", " ", text.casefold()).strip()
    return bool(re.match(r"^(?:appendix|annex)\b", normalized))


YEAR_PATTERN = re.compile(r"\b(?:19|20)\d{2}[a-z]?\b", re.I)


def bibliography_ranges(document: Document) -> BibliographyRanges:
    candidates: list[tuple[int, int]] = []
    # Paragraph indexes are contiguous from 1, so the lookahead window is a
    # slice. Rescanning the whole document per candidate made this quadratic.
    ordered = list(document.paragraphs)
    for position, paragraph in enumerate(ordered):
        if _is_bibliography_heading(paragraph.text):
            if re.search(r"\d\s*$", paragraph.text):
                continue
            if paragraph.style.casefold().startswith(("toc", "tm")):
                continue
            following = ordered[position + 1 : position + 26]
            reference_like = sum(
                1
                for item in following
                if len(item.text) >= 20 and YEAR_PATTERN.search(item.text)
            )
            candidates.append((reference_like, paragraph.index))
    if not candidates:
        return []

    positive = sorted(index for score, index in candidates if score > 0)
    starts = positive or [max(candidates)[1]]
    heading_by_index = {heading.paragraph_index: heading for heading in document.headings}
    ranges: BibliographyRanges = []
    document_end = max((paragraph.index for paragraph in document.paragraphs), default=0) + 1
    for position, start in enumerate(starts):
        heading = heading_by_index.get(start)
        level = heading.level if heading else 1
        structural_end = min(
            (
                item.paragraph_index
                for item in document.headings
                if item.paragraph_index > start and item.level <= level
            ),
            default=document_end,
        )
        next_bibliography = starts[position + 1] if position + 1 < len(starts) else document_end
        end = min(structural_end, next_bibliography)
        appendix = next(
            (
                paragraph.index for paragraph in document.paragraphs
                if start < paragraph.index < end and _is_appendix_boundary(paragraph.text)
            ),
            None,
        )
        if appendix is not None:
            end = appendix
        ranges.append((start, end))
    return ranges


def bibliography_start(document: Document) -> int | None:
    ranges = bibliography_ranges(document)
    return ranges[0][0] if ranges else None


def _inside_ranges(paragraph_index: int, ranges: BibliographyRanges) -> bool:
    return any(start <= paragraph_index < end for start, end in ranges)


def fold(text: str) -> str:
    """Case- and accent-free form: "Ògúnṣọlá" and "Ogunsola" both give "ogunsola"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


_CORPORATE_ALIASES = {
    "who": "who",
    "world health organization": "who",
    "world health organisation": "who",
    "usgs": "usgs",
    "united states geological survey": "usgs",
    "unep": "unep",
    "united nations environment programme": "unep",
    "united nations environmental programme": "unep",
    "world bank": "world bank",
    "world bank group": "world bank",
}


def _initials(name: str) -> str:
    words = re.findall(r"(?:[^\W\d_]|[\u0300-\u036f])+", name)
    return fold("".join(word[0] for word in words if fold(word) not in _CONNECTORS))


def _acronym_key(token: str) -> str:
    """"FMoH" -> "fmh", "NCDC" -> "ncdc": the capitals are the name's initials."""
    return fold("".join(char for char in token if char.isupper()))


def author_key(value: str) -> CitationKey:
    """Key for the first author in an in-text citation or a reference entry.

    Organisations keep their identity: "Federal Ministry of Health [FMoH]",
    "Federal Ministry of Health" and "FMoH" all key to "fmh"; a person keys on
    the accent-folded surname. The year is filled in by the caller.
    """
    value = re.sub(r"^(?:see|e\.g\.,?|cf\.)\s+", "", value.strip(), flags=re.I)
    value = re.sub(r"\bet\s+al\.?\s*$", "", value, flags=re.I).strip()
    corporate_text = re.sub(r"[^a-z0-9]+", " ", fold(value)).strip()
    for name, canonical in _CORPORATE_ALIASES.items():
        if corporate_text == name or corporate_text.startswith(name + " "):
            return CitationKey(canonical, "", canonical.upper() if " " not in canonical else canonical.title(), True)
    first = re.split(r"\s*&\s*|\s+and\s+|\s*,\s*", value, maxsplit=1)[0].strip(" .;:")
    abbreviation = None
    for bracket in re.findall(r"[\[(]([^\])]+)[\])]", first):
        if _ACRONYM.match(bracket.strip()):
            abbreviation = abbreviation or bracket.strip()
    name = re.sub(r"\s*[\[(][^\])]*[\])]", "", first).strip(" .;:")
    words = re.findall(r"(?:[^\W\d_]|[\u0300-\u036f'’-])+", name)
    if not words:
        return CitationKey("", "")
    if len(words) == 1 and _ACRONYM.match(words[0]) and len(words[0]) <= 10 and not abbreviation:
        return CitationKey(_acronym_key(words[0]), "", words[0], True)
    if len(words) >= 2 and any(fold(word) in _ORGANISATION_WORDS for word in words):
        key = _acronym_key(abbreviation) if abbreviation else _initials(name)
        return CitationKey(key, "", abbreviation or name, True)
    surname = fold(words[-1]).replace("’", "'")
    return CitationKey(re.sub(r"'s$", "", surname), "")


def _surname(value: str) -> str:
    return author_key(value).author


NON_AUTHOR_WORDS = {
    "a", "an", "the", "to", "from", "since", "between", "until", "through", "during",
    "appendix", "annex", "edition", "table", "figure", "chapter", "section", "version",
    "model", "method", "source", "phase", "classification", "range", "period",
    "vol", "volume", "no", "pp", "p", "ed", "eds", "trans", "para", "fig",
}

# Structure words that never appear inside a real author position. A citation
# such as "(Ministry of Health, 2020)" keeps "of", so only the framing words
# that signal a cross-reference or a date range are rejected here.
_NON_AUTHOR_PATTERN = re.compile(
    r"\b(?:appendix|annex|edition|table|figure|chapter|section|see\s+also|"
    r"from|to|between|until|through)\b",
    re.I,
)


def _valid_parenthetical_author(value: str) -> bool:
    cleaned = re.sub(r"^(?:see|e\.g\.|i\.e\.|cf\.)\s+", "", value.strip(), flags=re.I)
    if not cleaned or not cleaned[0].isupper():
        return False
    # A leading digit means the segment is a number, not a name; a second
    # four-digit year means this is a range such as "(2010 to 2020)". Interior
    # digits are kept so standards like "ISO 14001" still parse.
    if re.match(r"^\d", cleaned) or re.search(r"\b(?:19|20)\d{2}\b", cleaned):
        return False
    if _NON_AUTHOR_PATTERN.search(cleaned):
        return False
    surname = _surname(cleaned)
    return len(surname) >= 2 and surname not in NON_AUTHOR_WORDS


_NARRATIVE = re.compile(
    rf"(?<![{_UPPER}\w])("
    rf"{_NAME}(?:,\s+{_NAME})+,?\s+(?:and|&)\s+{_NAME}"
    rf"|{_NAME}\s+(?:and|&)\s+{_NAME}"
    rf"|{_NAME}(?:\s+et\s+al\.?)?"
    rf")\s*\(((?:19|20)\d{{2}}[a-z]?)\)"
)
_CORPORATE_NARRATIVE = re.compile(
    rf"((?:{_NAME}\s+)(?:(?:of|for|and|on|the|in|&)\s+|{_NAME}\s+){{0,7}}{_NAME})"
    rf"\s*(?:[\[(]([A-Z][A-Za-z]{{1,9}})[\])]\s*)?\(((?:19|20)\d{{2}}[a-z]?)\)"
)
_SENTENCE_OPENERS = {"the", "in", "according", "as", "by", "from", "a", "an", "this", "however", "also", "while"}


def _with_year(key: CitationKey, year: str) -> CitationKey:
    return CitationKey(key.author, year.lower(), key.label, key.corporate)


def parse_in_text_citations(
    document: Document,
    before: int | None = None,
    ranges: BibliographyRanges | None = None,
) -> list[CitationOccurrence]:
    occurrences: list[CitationOccurrence] = []
    limit = before or 10**9
    source_paragraphs = list(document.paragraphs)
    source_paragraphs.extend(Paragraph(0, text, "Table") for text in document.table_text if text)
    for paragraph in source_paragraphs:
        if ranges is not None and paragraph.index and _inside_ranges(paragraph.index, ranges):
            continue
        if ranges is None and paragraph.index >= limit:
            continue
        text = unicodedata.normalize("NFC", paragraph.text)
        # Parenthetical author-date groups: (Smith, 2020; Doe & Roe, 2021).
        for group in re.findall(r"\(([^()]*?(?:19|20)\d{2}[a-z]?[^()]*)\)", text):
            for part in re.split(r"\s*;\s*", group):
                # Harvard omits the comma as often as APA includes it, so accept
                # either separator and let the author test reject non-citations.
                match = re.match(r"\s*(.+?)\s*(?:,\s*|\s+)((?:19|20)\d{2}[a-z]?)\b", part)
                if match and _valid_parenthetical_author(match.group(1)):
                    key = author_key(match.group(1))
                    if key.author:
                        occurrences.append(CitationOccurrence(_with_year(key, match.group(2)), paragraph.index, part.strip()))
        # Narrative organisation: "Federal Ministry of Health (2016) reported".
        corporate_years: set[int] = set()
        for match in _CORPORATE_NARRATIVE.finditer(text):
            words = match.group(1).split()
            while words and fold(words[0]) in _SENTENCE_OPENERS:
                words.pop(0)
            name = " ".join(words)
            if len(words) < 2 or not any(fold(word) in _ORGANISATION_WORDS for word in words):
                continue
            suffix = f" [{match.group(2)}]" if match.group(2) else ""
            key = author_key(name + suffix)
            if key.corporate:
                corporate_years.add(match.end())
                occurrences.append(CitationOccurrence(_with_year(key, match.group(3)), paragraph.index, match.group(0)))
        # Narrative form: Smith (2020), Smith et al. (2020), Smith and Doe (2020),
        # Adewuyi, Auta and Khanal (2019). The key is always the first author.
        for match in _NARRATIVE.finditer(text):
            if match.end() in corporate_years:
                continue
            key = author_key(re.split(r"\s*,\s*|\s+(?:and|&)\s+", match.group(1))[0])
            if len(key.author) < 2 or key.author in NON_AUTHOR_WORDS:
                continue
            occurrences.append(CitationOccurrence(_with_year(key, match.group(2)), paragraph.index, match.group(0)))

    unique: dict[tuple[CitationKey, int], CitationOccurrence] = {}
    for occurrence in occurrences:
        unique[(occurrence.key, occurrence.paragraph)] = occurrence
    return list(unique.values())


def parse_references(
    document: Document, start: int | None = None, ranges: BibliographyRanges | None = None
) -> list[ReferenceEntry]:
    selected = ranges if ranges is not None else bibliography_ranges(document)
    if ranges is None and start is not None:
        selected = [item for item in selected if item[0] == start] or [(start, 10**9)]
    if not selected:
        return []
    entries: list[ReferenceEntry] = []
    heading_indexes = {heading.paragraph_index for heading in document.headings}
    paragraphs = [
        paragraph for paragraph in document.paragraphs
        if any(section_start < paragraph.index < section_end for section_start, section_end in selected)
    ]
    for paragraph in paragraphs:
        raw = paragraph.text.strip()
        if len(raw) < 8:
            continue
        # Appendices are commonly formatted as ordinary paragraphs rather than
        # Word headings, so style metadata alone cannot close the bibliography.
        if _is_appendix_boundary(raw):
            continue
        year_match = re.search(r"\(?((?:19|20)\d{2}[a-z]?)\)?", raw, re.I)
        # Category sub-headings ("Journal Articles", "Reports") inside a
        # bibliography are labels, not entries.
        if not year_match and (
            paragraph.index in heading_indexes
            or (len(raw.split()) <= 6 and not re.search(r"[.,:;/]", raw.rstrip(".:")))
        ):
            continue
        author_text = raw[: year_match.start()] if year_match else raw[:80]
        author = author_key(unicodedata.normalize("NFC", author_text))
        key = _with_year(author, year_match.group(1)) if author.author and year_match else None
        entries.append(ReferenceEntry(key, paragraph.index, raw, extract_doi(raw)))
    return entries


def extract_doi(raw: str) -> str | None:
    """Extract a DOI up to the next whitespace.

    Older Wiley/SICI DOIs contain "<", ">", "[" and "]"; stopping at those
    characters produced truncated DOIs that the registries then reported as
    unregistered. Trailing sentence punctuation and an unbalanced closing
    bracket (a DOI written inside parentheses) are removed.
    """
    # Word processors often autocorrect ASCII hyphens inside pasted DOI
    # URLs. Registries use ASCII, so normalise dash variants before parsing.
    doi_text = raw.translate(str.maketrans({"–": "-", "—": "-", "−": "-", "‐": "-"}))
    match = re.search(r"10\.\d{4,9}/\S+", doi_text)
    if not match:
        return None
    doi = match.group(0)
    pairs = {")": "(", "]": "[", "}": "{", ">": "<"}
    while doi:
        last = doi[-1]
        if last in ".,;:\"'”’":
            doi = doi[:-1]
        elif last in pairs and doi.count(pairs[last]) < doi.count(last):
            doi = doi[:-1]
        else:
            break
    return doi or None


def detect_citation_style(
    document: Document,
    ranges: BibliographyRanges | None = None,
    citations: list[CitationOccurrence] | None = None,
) -> str:
    selected = ranges if ranges is not None else bibliography_ranges(document)
    body = "\n".join(
        paragraph.text for paragraph in document.paragraphs
        if not _inside_ranges(paragraph.index, selected)
    )
    numeric = len(re.findall(r"\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]", body))
    # Reuse the caller's parse when it has one; parsing a thesis twice is the
    # single largest avoidable cost in an offline audit.
    author_date = len(citations if citations is not None else parse_in_text_citations(document, ranges=selected))
    # Superscript, Word endnote and Markdown footnote markers are numeric
    # citations too (the endnote layout many Nigerian universities require).
    notes = len(note_references(document, selected + note_ranges(document)))
    if notes and notes >= author_date:
        return "numeric"
    return "numeric" if numeric > 0 and author_date == 0 else "author-date"


def citation_data(
    document: Document, ranges: BibliographyRanges | None = None
) -> tuple[list[CitationOccurrence], list[ReferenceEntry], int | None]:
    selected = bibliography_ranges(document) if ranges is None else ranges
    start = selected[0][0] if selected else None
    return (
        # Endnote lists are sources, not body text, so their "(Abuja: FMoH,
        # 2018)" imprints must not be read as in-text citations.
        parse_in_text_citations(document, ranges=selected + note_ranges(document)),
        parse_references(document, ranges=selected),
        start,
    )
