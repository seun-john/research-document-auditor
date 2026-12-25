from __future__ import annotations

import re
from bisect import bisect_right
from collections import defaultdict

from .citations import _NARRATIVE, BibliographyRanges, CitationOccurrence, ReferenceEntry, _is_appendix_boundary
from .models import Document, Finding, Location

BibliographyScope = int | BibliographyRanges | None


def _in_bibliography(paragraph_index: int, bibliography: BibliographyScope) -> bool:
    if bibliography is None:
        return False
    if isinstance(bibliography, int):
        return paragraph_index >= bibliography
    return any(start <= paragraph_index < end for start, end in bibliography)


def _body_paragraphs(document: Document, bibliography: BibliographyScope):
    return [
        paragraph for paragraph in document.paragraphs
        if not _in_bibliography(paragraph.index, bibliography)
    ]


def check_endnotes(
    references: list[tuple[int, int]], notes: list[tuple[int, str, int]]
) -> list[Finding]:
    """Match endnote numbers in the text to the Endnotes list."""
    findings: list[Finding] = []
    if not references:
        return findings
    first_paragraph: dict[int, int] = {}
    for number, paragraph in references:
        first_paragraph.setdefault(number, paragraph)
    used = list(first_paragraph)
    missing = sorted(set(range(1, max(used) + 1)) - set(used))
    if missing:
        findings.append(Finding(
            "CIT008", "medium", "Endnote numbering skips numbers",
            f"Endnote number(s) {', '.join(map(str, missing))} never appear in the text; numbering should run 1, 2, 3 without gaps.",
            Location(first_paragraph[min(number for number in used if number > missing[0])]),
            [f"Numbers used in the text: {', '.join(map(str, used[:30]))}"],
            "Renumber the endnotes so they run continuously.",
        ))
    out_of_order = [
        number for position, number in enumerate(used)
        if position and number < max(used[:position])
    ]
    if out_of_order:
        findings.append(Finding(
            "CIT008", "medium", "Endnote numbers are out of sequence",
            f"Endnote number(s) {', '.join(map(str, out_of_order))} first appear after a higher number.",
            Location(first_paragraph[out_of_order[0]]),
            [f"Order in the text: {', '.join(map(str, used[:30]))}"],
            "Renumber the endnotes in reading order.",
        ))
    listed: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for number, text, paragraph in notes:
        listed[number].append((text, paragraph))
    if not listed:
        findings.append(Finding(
            "CIT009", "high", "Endnotes list not found",
            f"{len(used)} endnote number(s) are used in the text but no Endnotes or Notes list was found.",
            Location(first_paragraph[used[0]]),
            suggestion="Add an Endnotes section listing each numbered source.",
            confidence="medium",
        ))
        return findings
    for number in used:
        if number not in listed:
            findings.append(Finding(
                "CIT009", "high", "Endnote number has no entry in the Endnotes list",
                f"Endnote {number} is used in the text but there is no note {number} in the Endnotes list.",
                Location(first_paragraph[number]),
                suggestion="Add the missing note or correct the number in the text.",
            ))
    for number in sorted(listed):
        if number not in first_paragraph:
            text, paragraph = listed[number][0]
            findings.append(Finding(
                "CIT010", "medium", "Endnote is listed but never cited",
                f"Note {number} is in the Endnotes list but its number does not appear in the text.",
                Location(paragraph or None, "Endnotes"), [text[:200]],
                "Cite the note in the text or remove it from the list.",
            ))
        elif len(listed[number]) > 1:
            findings.append(Finding(
                "CIT011", "medium", "Endnote number is listed more than once",
                f"Note {number} appears {len(listed[number])} times in the Endnotes list.",
                Location(listed[number][1][1] or None, "Endnotes"),
                [text[:200] for text, _ in listed[number]],
                "Give each note its own number.",
            ))
    return findings


def check_citation_integrity(
    citations: list[CitationOccurrence], references: list[ReferenceEntry], bibliography: BibliographyScope,
    citation_style: str = "author-date", has_notes: bool = False,
) -> list[Finding]:
    findings: list[Finding] = []
    if bibliography is None and has_notes:
        return findings
    if bibliography is None:
        return [
            Finding(
                "CIT001",
                "high",
                "Bibliography section not found",
                "No heading named References, Bibliography, Works Cited, or Literature Cited was found.",
                suggestion="Add or correctly label the bibliography section.",
            )
        ]

    if citation_style == "numeric" and has_notes:
        # Endnote numbering is matched by check_endnotes; author-date matching
        # would report every bibliography entry as uncited.
        return findings
    if citation_style == "numeric":
        return [
            Finding(
                "CIT007", "info", "Numeric citation style detected",
                "Author–date citation matching was not applied because bracketed numeric citations were detected.",
                suggestion="Use a numeric-style parser or review citation-to-reference numbering manually.",
                confidence="high",
            )
        ]

    cited = {item.key for item in citations}
    listed = {item.key for item in references if item.key}
    ref_by_key = {item.key: item for item in references if item.key}

    def matches(citation_key, reference_key) -> bool:
        if citation_key.author != reference_key.author:
            return False
        if citation_key.year == reference_key.year:
            return True
        return citation_key.year[:4] == reference_key.year[:4] and (
            len(citation_key.year) == 4 or len(reference_key.year) == 4
        )

    for key in sorted(key for key in cited if not any(matches(key, reference) for reference in listed)):
        samples = [item for item in citations if item.key == key]
        if samples[0].key.corporate:
            # An organisation may be listed under a name the abbreviation does
            # not spell (UNAIDS, UNICEF). Report it for a look, not as an error.
            findings.append(
                Finding(
                    "CIT002",
                    "low",
                    "Organisation citation not matched to the bibliography",
                    f"{samples[0].key.display()} appears in the text; no bibliography entry with that organisation name or abbreviation was found.",
                    Location(samples[0].paragraph),
                    [sample.raw for sample in samples[:3]],
                    "Check that the organisation is listed under its full name, and add the abbreviation in brackets after the name to make the link explicit.",
                    "low",
                )
            )
            continue
        findings.append(
            Finding(
                "CIT002",
                "high",
                "In-text citation missing from bibliography",
                f"{key.display()} appears in the text but no matching bibliography entry was found.",
                Location(samples[0].paragraph),
                [sample.raw for sample in samples[:3]],
                "Add the source to the bibliography or correct the in-text citation.",
            )
        )

    for key in sorted(key for key in listed if not any(matches(citation, key) for citation in cited)):
        entry = ref_by_key[key]
        findings.append(
            Finding(
                "CIT003",
                "medium",
                "Bibliography entry is not cited",
                f"{key.display()} is listed in the bibliography but was not found in the body text.",
                Location(entry.paragraph, "References"),
                [entry.raw],
                "Cite the source in the text or remove it from the bibliography.",
                "medium",
            )
        )

    for key in sorted(cited):
        matching = [reference for reference in listed if matches(key, reference)]
        if len(key.year) == 4 and len(matching) > 1:
            samples = [item for item in citations if item.key == key]
            findings.append(
                Finding(
                    "CIT006",
                    "medium",
                    "Citation needs a year suffix",
                    f"{key.display()} matches multiple bibliography entries with year suffixes.",
                    Location(samples[0].paragraph),
                    [reference.display() for reference in sorted(matching)],
                    "Use the correct suffix, such as 2024a or 2024b, in the in-text citation.",
                )
            )

    unparsed = [entry for entry in references if entry.key is None]
    for entry in unparsed:
        findings.append(
            Finding(
                "CIT004",
                "low",
                "Bibliography entry could not be parsed",
                "The entry has no recognisable author–year key, so citation matching may be incomplete.",
                Location(entry.paragraph, "References"),
                [entry.raw],
                "Check the entry format or review this item manually.",
                "medium",
            )
        )

    duplicates: dict[object, list[ReferenceEntry]] = defaultdict(list)
    for entry in references:
        if entry.key:
            duplicates[entry.key].append(entry)
    for key, entries in duplicates.items():
        if len(entries) > 1:
            findings.append(
                Finding(
                    "CIT005",
                    "medium",
                    "Possible duplicate bibliography entries",
                    f"{key.display()} occurs {len(entries)} times in the bibliography.",
                    Location(entries[0].paragraph, "References"),
                    [entry.raw for entry in entries],
                    "Merge duplicates, or add year suffixes such as 2024a and 2024b where appropriate.",
                    "medium",
                )
            )
    return findings


_ROMAN = re.compile(r"^M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$")


def _abbreviation_list(document: Document) -> tuple[set[int], set[str]]:
    """Paragraphs of a "List of Abbreviations" section and the terms it defines."""
    paragraphs: set[int] = set()
    terms: set[str] = set()
    for heading in document.headings:
        if not re.search(r"abbreviation|acronym", heading.text, re.I):
            continue
        end = next(
            (item.paragraph_index for item in document.headings
             if item.paragraph_index > heading.paragraph_index and item.level <= heading.level),
            10**9,
        )
        for paragraph in document.paragraphs:
            if heading.paragraph_index <= paragraph.index < end:
                paragraphs.add(paragraph.index)
                match = re.match(r"^\s*([A-Za-z][A-Za-z0-9&/-]{1,9})\b", paragraph.text)
                if match:
                    terms.add(match.group(1))
        for position, text in zip(document.table_positions, document.table_text):
            if heading.paragraph_index <= position < end:
                terms.update(re.findall(r"\b[A-Z][A-Za-z0-9-]{1,9}\b", text))
    return paragraphs, terms


def check_abbreviations(document: Document, bibliography: BibliographyScope) -> list[Finding]:
    body_paragraphs = []
    listed_paragraphs, listed_terms = _abbreviation_list(document)
    heading_indexes = {heading.paragraph_index for heading in document.headings}
    for paragraph in document.paragraphs:
        if _in_bibliography(paragraph.index, bibliography):
            continue
        if paragraph.index in listed_paragraphs or paragraph.index in heading_indexes:
            continue
        letters = [char for char in paragraph.text if char.isalpha()]
        uppercase_ratio = sum(char.isupper() for char in letters) / max(1, len(letters))
        if uppercase_ratio >= 0.65 or paragraph.style.casefold().startswith(("toc", "tm")):
            continue
        body_paragraphs.append(paragraph)
    body = "\n".join(p.text for p in body_paragraphs)
    definitions = {
        match.group(1)
        for match in re.finditer(r"\b[A-Za-z][A-Za-z /&-]{3,80}\s+[(\[]([A-Z][A-Z0-9-]{1,7})[)\]]", body)
    }
    definitions.update(
        match.group(1)
        for match in re.finditer(r"\b([A-Z][A-Z0-9-]{1,7})\s+\([A-Za-z][A-Za-z /&-]{3,80}\)", body)
    )
    tokens = list(re.finditer(r"\b[A-Z][A-Z0-9-]{0,5}[A-Z0-9]\b", body))
    ignored = {
        "AI", "APA", "DOI", "URL", "PDF", "HTML", "XML", "OR", "AND", "CI", "SD",
        "UK", "US", "USA", "EU", "UN", "WHO", "IBM", "SPSS", "ANOVA", "COVID-19",
        "THE", "OF", "IN", "ON", "TO", "FOR", "HEALTH", "CHAPTER", "LIST", "DR",
    }
    counts: dict[str, int] = defaultdict(int)
    first_offset: dict[str, int] = {}
    for match in tokens:
        token = match.group(0)
        counts[token] += 1
        first_offset.setdefault(token, match.start())

    # Map an offset in the joined body back to its paragraph by binary search,
    # rather than re-scanning every paragraph once per undefined abbreviation.
    boundaries: list[int] = []
    running = 0
    for paragraph in body_paragraphs:
        boundaries.append(running)
        running += len(paragraph.text) + 1

    definitions |= listed_terms

    def exempt(token: str) -> bool:
        # Hypothesis labels (H01, H1) and Roman numerals (II, IV) are not abbreviations.
        return bool(re.fullmatch(r"H0?\d{1,2}[a-z]?", token, re.I) or _ROMAN.match(token))

    undefined = sorted(
        token for token, count in counts.items()
        if token not in definitions | ignored and count >= 2 and not exempt(token)
    )
    findings: list[Finding] = []
    for token in undefined:
        position = bisect_right(boundaries, first_offset[token]) - 1
        paragraph = body_paragraphs[position].index if 0 <= position < len(body_paragraphs) else None
        findings.append(
            Finding(
                "ABR001",
                "low",
                "Possibly undefined abbreviation",
                f"{token} appears {counts[token]} times but no expansion in parentheses was found.",
                Location(paragraph),
                [token],
                "Define the abbreviation at first use or add it to the institutional allow-list.",
                "medium",
            )
        )
    return findings


def check_headings(document: Document) -> list[Finding]:
    findings: list[Finding] = []
    previous = None
    seen: dict[str, int] = {}
    for heading in document.headings:
        normalized = heading.text.casefold().strip()
        if normalized in seen:
            findings.append(
                Finding(
                    "STR002",
                    "low",
                    "Duplicate heading",
                    f'The heading “{heading.text}” also occurs at paragraph {seen[normalized]}.' ,
                    Location(heading.paragraph_index, heading.text),
                    suggestion="Rename or consolidate duplicate sections.",
                    confidence="medium",
                )
            )
        else:
            seen[normalized] = heading.paragraph_index
        if previous is not None and heading.level > previous.level + 1:
            findings.append(
                Finding(
                    "STR001",
                    "medium",
                    "Heading level is skipped",
                    f'“{heading.text}” is level {heading.level} immediately after a level {previous.level} heading.',
                    Location(heading.paragraph_index, heading.text),
                    suggestion="Use consecutive heading levels to preserve document hierarchy.",
                )
            )
        previous = heading
    if not document.headings:
        findings.append(
            Finding(
                "STR003",
                "medium",
                "No heading structure detected",
                "The document contains no Word Heading styles, Markdown headings, chapter headings, or numbered headings.",
                suggestion="Apply semantic heading styles so structure can be checked reliably.",
                confidence="medium",
            )
        )
    return findings


def _appendix_start(document: Document) -> int:
    """Index of the first appendix label, or a number past the end."""
    headings = {heading.paragraph_index for heading in document.headings}
    for paragraph in document.paragraphs:
        if _is_appendix_boundary(paragraph.text) and (
            paragraph.index in headings or len(paragraph.text.split()) <= 8
        ):
            return paragraph.index
    return 10**9


def check_tables_and_figures(document: Document, bibliography: BibliographyScope) -> list[Finding]:
    findings: list[Finding] = []
    appendix = _appendix_start(document)
    abbreviation_paragraphs, _ = _abbreviation_list(document)
    body_paragraphs = [
        paragraph for paragraph in _body_paragraphs(document, bibliography) if paragraph.index < appendix
    ]
    caption_re = re.compile(r"^(Table|Figure)\s+([A-Za-z]?\d+(?:\.\d+)*)\b", re.I)
    captions: list[tuple[str, str, int, str]] = []
    for paragraph in body_paragraphs:
        match = caption_re.match(paragraph.text.strip())
        if match:
            captions.append((match.group(1).title(), match.group(2), paragraph.index, paragraph.text))

    for kind, number, paragraph_index, raw in captions:
        mention = re.compile(rf"\b{kind}\s+{re.escape(number)}\b", re.I)
        elsewhere = [p for p in body_paragraphs if p.index != paragraph_index and mention.search(p.text)]
        mentioned_in_table = any(mention.search(text) for text in document.table_text)
        if not elsewhere and not mentioned_in_table:
            findings.append(
                Finding(
                    "VIS001",
                    "medium",
                    f"{kind} is not mentioned in the text",
                    f"{kind} {number} has a caption but no cross-reference elsewhere in the manuscript.",
                    Location(paragraph_index),
                    [raw],
                    f"Discuss {kind} {number} in the body text.",
                )
            )

    table_captions = sum(1 for kind, *_ in captions if kind == "Table")
    # Questionnaire tables in an appendix and a tabulated list of
    # abbreviations are not research tables and carry no caption.
    if document.table_positions:
        body_tables = sum(
            1 for position in document.table_positions
            if position < appendix and position not in abbreviation_paragraphs
        )
    else:
        body_tables = document.table_count
    if body_tables > table_captions:
        findings.append(
            Finding(
                "VIS002",
                "medium",
                "Possible table without a caption",
                f"The DOCX contains {body_tables} table(s) before the appendices but only {table_captions} table caption(s) were detected.",
                suggestion="Add a numbered caption to every data table; exclude layout tables in a custom profile.",
                confidence="medium",
            )
        )
    figure_captions = sum(1 for kind, *_ in captions if kind == "Figure")
    if document.drawing_count > figure_captions:
        findings.append(
            Finding(
                "VIS003",
                "low",
                "Possible figure without a caption",
                f"The DOCX contains {document.drawing_count} drawing object(s) but only {figure_captions} figure caption(s) were detected.",
                suggestion="Review drawing objects and caption every research figure; decorative graphics may be ignored.",
                confidence="low",
            )
        )
    return findings


def check_numeric_consistency(document: Document, bibliography: BibliographyScope) -> list[Finding]:
    body = _body_paragraphs(document, bibliography)
    findings: list[Finding] = []
    sample_values: dict[int, list[int]] = defaultdict(list)
    sample_pattern = re.compile(
        r"\b(?:sample(?:\s+size)?)(?:\s+(?:was|is|of|included|comprised|consisted\s+of)|\s*[:=])\s*(?:n\s*=\s*)?(\d{2,7})"
        r"|\b(?:participants?|respondents?|subjects?)\s+(?:were|was|included|numbered|totalled)\s+(\d{2,7})",
        re.I,
    )
    for paragraph in body:
        for match in sample_pattern.finditer(paragraph.text):
            value = int(match.group(1) or match.group(2))
            sample_values[value].append(paragraph.index)
    if len(sample_values) > 1:
        evidence = [f"n={value} at paragraph(s) {', '.join(map(str, locations[:4]))}" for value, locations in sorted(sample_values.items())]
        findings.append(
            Finding(
                "NUM001",
                "medium",
                "Conflicting sample-size candidates",
                f"The manuscript appears to report {len(sample_values)} different sample sizes.",
                evidence=evidence,
                suggestion="Confirm whether these values describe recruited, eligible, analysed, or subgroup samples and label them explicitly.",
                confidence="medium",
            )
        )

    metric_pattern = re.compile(
        r"\b(response rate|prevalence|incidence|completion rate|retention rate|attrition rate)\b[^\d.%\n]{0,45}(\d+(?:\.\d+)?)\s*%",
        re.I,
    )
    metric_values: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    for paragraph in body:
        for start, end, sentence in _sentences(paragraph.text):
            # A value quoted from another study is not this study's result,
            # unless the sentence says it is ("72.1% in this study ...").
            cited = _sentence_is_cited(sentence) or any(start <= offset <= end for offset, _ in paragraph.notes)
            if cited and not _OWN_STUDY.search(sentence):
                continue
            for match in metric_pattern.finditer(sentence):
                metric_values[match.group(1).casefold()][match.group(2)].append(paragraph.index)
    for metric, values in metric_values.items():
        if len(values) > 1:
            findings.append(
                Finding(
                    "NUM002",
                    "medium",
                    "Conflicting percentage candidates",
                    f"Different values are reported for {metric}: {', '.join(value + '%' for value in values)}.",
                    evidence=[f"{value}% at paragraph(s) {', '.join(map(str, locations))}" for value, locations in values.items()],
                    suggestion="Confirm whether the percentages use different populations or time points and label the denominator for each.",
                    confidence="medium",
                )
            )

    # Response rate recomputed from "N questionnaires were distributed and M
    # were returned ... response rate of X%".
    for paragraph in body:
        for match in _RESPONSE.finditer(paragraph.text):
            distributed = int(match.group(1).replace(",", ""))
            returned = int(match.group(2).replace(",", ""))
            if not distributed:
                continue
            rate = _RATE.match(paragraph.text[match.end():])
            reported = float(rate.group(1)) if rate else None
            expected = returned / distributed * 100
            decimals = len(rate.group(1).partition(".")[2]) if rate else 0
            tolerance = 0.5 * 10 ** -decimals + 0.05
            if returned > distributed or (reported is not None and abs(reported - expected) > tolerance):
                findings.append(Finding(
                    "NUM003", "medium", "Response rate does not match the counts",
                    f"{returned} of {distributed} is {expected:.1f}%"
                    + (f", but the text reports {reported:g}%." if reported is not None else ", which is more than all of them."),
                    Location(paragraph.index), [match.group(0) + (rate.group(0) if rate else "")],
                    "Recompute the response rate from the numbers distributed and returned.",
                ))
    return findings


_OWN_STUDY = re.compile(r"\b(?:this|the present|the current|our) (?:study|survey|research|sample)\b", re.I)
_RESPONSE = re.compile(
    r"(\d[\d,]*)\s+(?:copies\s+of\s+(?:the\s+)?)?(?:questionnaires?|copies|surveys?|forms?|instruments?)\s+"
    r"(?:were|was)\s+(?:distributed|administered|issued|given\s+out|sent\s+out|shared)\b"
    r"[^.]{0,80}?\b(\d[\d,]*)\s+(?:\w+\s+){0,3}?(?:were|was)\s+(?:returned|retrieved|completed|collected|recovered|valid)",
    re.I,
)
_RATE = re.compile(r"^(?:[^.]|\.\d){0,100}?response\s+rate\s+(?:of|was|is|=)?\s*(\d+(?:\.\d+)?)\s*%", re.I)


def _sentences(text: str):
    """Yield (start, end, sentence) without splitting decimals or "et al."."""
    start = 0
    for match in re.finditer(r"(?<=[.!?])\s+(?=[A-Z“\"])", text):
        if re.search(r"\bet al\.$|\b[A-Z]\.$", text[start:match.start()]):
            continue
        yield start, match.start(), text[start:match.start()]
        start = match.end()
    yield start, len(text), text[start:]


def _sentence_is_cited(sentence: str) -> bool:
    if re.search(r"\([^()]*[A-Z][^()]*\b(?:19|20)\d{2}[a-z]?[^()]*\)", sentence):
        return True
    if re.search(r"\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]", sentence):
        return True
    return bool(_NARRATIVE.search(sentence))


def _section_items(document: Document, terms: tuple[str, ...]) -> list[tuple[int, str]]:
    matching = [h for h in document.headings if any(term in h.text.casefold() for term in terms)]
    if not matching:
        return []
    heading = matching[0]
    end = next(
        (h.paragraph_index for h in document.headings if h.paragraph_index > heading.paragraph_index and h.level <= heading.level),
        10**9,
    )
    items = []
    for p in document.paragraphs:
        if heading.paragraph_index < p.index < end and 8 <= len(p.text) <= 500:
            items.append((p.index, re.sub(r"^\s*(?:\d+[.)]|[a-z][.)]|[-•])\s*", "", p.text, flags=re.I)))
    return items


def _keywords(text: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "into", "among", "between", "study",
        "research", "determine", "assess", "examine", "investigate", "evaluate", "identify", "what", "how",
        "was", "were", "are", "is", "of", "to", "in", "on", "a", "an", "its", "their", "findings", "results",
    }
    return {word for word in re.findall(r"[a-z]{3,}", text.casefold()) if word not in stop}


def _similarity(left: str, right: str) -> float:
    a, b = _keywords(left), _keywords(right)
    return len(a & b) / max(1, len(a | b))


def check_alignment(document: Document) -> list[Finding]:
    objectives = _section_items(document, ("objective", "aim of the study", "study aim"))
    questions = _section_items(document, ("research question",))
    findings = _section_items(document, ("findings", "results", "conclusion"))
    output: list[Finding] = []
    if objectives and questions and len(objectives) != len(questions):
        output.append(
            Finding(
                "ALG001",
                "medium",
                "Objective and research-question counts differ",
                f"Detected {len(objectives)} objective item(s) and {len(questions)} research-question item(s).",
                suggestion="Map each objective to a research question, or explain why the structure differs.",
                confidence="medium",
            )
        )
    for paragraph, objective in objectives:
        if questions:
            best = max((_similarity(objective, question), question) for _, question in questions)
            if best[0] < 0.12:
                output.append(
                    Finding(
                        "ALG002",
                        "medium",
                        "Objective may not align with a research question",
                        "No research question has strong keyword overlap with this objective.",
                        Location(paragraph, "Objectives"),
                        [objective, f"Closest question: {best[1]}"],
                        "Review the conceptual mapping; lexical checks are only a screening signal.",
                        "low",
                    )
                )
        if findings:
            best = max((_similarity(objective, finding), finding) for _, finding in findings)
            if best[0] < 0.08:
                output.append(
                    Finding(
                        "ALG003",
                        "medium",
                        "Objective may not be addressed in findings",
                        "No finding or conclusion item has strong keyword overlap with this objective.",
                        Location(paragraph, "Objectives"),
                        [objective, f"Closest finding: {best[1]}"],
                        "Confirm that the findings explicitly answer this objective.",
                        "low",
                    )
                )
    return output


def check_required_statements(
    document: Document, profile: str, bibliography: BibliographyScope = None
) -> list[Finding]:
    text = "\n".join(paragraph.text for paragraph in _body_paragraphs(document, bibliography)).casefold()
    headings = "\n".join(heading.text for heading in document.headings).casefold()
    requirements = {
        # Anchored on the disclosure's subject rather than on one phrasing of it.
        # A missing-disclosure finding against a manuscript that carries the
        # disclosure is worse than a loose match, so the auxiliary verb is
        # optional throughout and intervening words are allowed.
        "ethics": (
            r"ethical (?:approval|clearance)\b|ethical considerations?|ethics (?:approval|clearance|committee|board)|"
            r"institutional review board|\birb\b|informed consent\b|consent (?:was|were) (?:obtained|sought|given)",
            "ethics or consent statement",
        ),
        "limitations": (
            r"\blimitations?\b\s*(?:\w+\s+){0,3}?(?:of (?:this|the) study|are|were|was|is|include|included|"
            r"noted|acknowledged|discussed|apply|exist|:)"
            r"|(?:this|the) study (?:was|is) limited by|\blimitations? of (?:this|the) (?:study|research|work)\b",
            "limitations statement",
        ),
        "ai_use": (
            r"(?:no|not|without) (?:generative |artificial )?ai (?:was )?used|"
            r"(?:used|use of|assistance from) (?:chatgpt|generative ai|artificial intelligence|a large language model)|"
            r"ai[- ]use (?:statement|disclosure)",
            "AI-use disclosure",
        ),
    }
    severity = {"ethics": "medium", "limitations": "medium", "ai_use": "low"}
    # Most universities (including LCU) do not ask for an AI-use statement in a
    # thesis; journals increasingly do.
    if profile != "journal":
        requirements.pop("ai_use")
    output = []
    for key, (pattern, label) in requirements.items():
        heading_patterns = {
            "ethics": r"(?:^|\n)(?:ethical considerations?|ethics|research ethics)(?:$|\n)",
            "limitations": r"(?:^|\n)(?:study )?limitations?(?:$|\n)",
            "ai_use": r"(?:^|\n)(?:ai[- ]use|artificial intelligence use|generative ai) (?:statement|disclosure)(?:$|\n)",
        }
        if not re.search(pattern, text, re.I) and not re.search(heading_patterns[key], headings, re.I):
            article = "an" if label[0].casefold() in "aeiou" else "a"
            output.append(
                Finding(
                    f"REQ_{key.upper()}",
                    severity[key],
                    f"Missing {label}",
                    f"No {label} was detected under the {profile} profile.",
                    suggestion=f"Add {article} {label}, or disable this rule in an institutional profile when it does not apply.",
                    confidence="medium",
                )
            )
    return output


def check_extraction_coverage(document: Document) -> list[Finding]:
    if document.raw_word_count is None or document.extraction_coverage >= 0.90:
        return []
    return [
        Finding(
            "DOC001", "high", "DOCX extraction may be incomplete",
            f"Only {document.extraction_coverage:.1%} of visible DOCX word tokens were recovered for analysis.",
            evidence=[f"Raw XML words: {document.raw_word_count}", f"Coverage: {document.extraction_coverage:.1%}"],
            suggestion="Inspect content controls, text boxes, embedded objects, or unsupported Word structures before trusting the audit.",
            confidence="high",
        )
    ]
