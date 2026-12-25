"""Regression tests for the December 2026 review of real thesis layouts."""

from pathlib import Path
import io
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from research_auditor.citations import CitationKey, ReferenceEntry, citation_data
from research_auditor.cli import main as cli_main
from research_auditor.engine import audit_document
from research_auditor.extractors import load_document
from research_auditor.reference_engines.doi_registry import DoiRegistryEngine

NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _run(text: str, superscript: bool = False) -> str:
    props = '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>' if superscript else ""
    return f'<w:r>{props}<w:t xml:space="preserve">{text}</w:t></w:r>'


def para(*runs: str, style: str = "") -> str:
    props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    body = "".join(item if item.startswith("<w:r") else _run(item) for item in runs)
    return f"<w:p>{props}{body}</w:p>"


def sup(text: str) -> str:
    return _run(text, superscript=True)


def heading(text: str, level: int = 1) -> str:
    return para(text, style=f"Heading{level}")


def table(*rows: tuple[str, ...]) -> str:
    cells = "".join(
        "<w:tr>" + "".join(f"<w:tc>{para(value)}</w:tc>" for value in row) + "</w:tr>" for row in rows
    )
    return f"<w:tbl>{cells}</w:tbl>"


def write_docx(directory: str, blocks: list[str], endnotes: list[str] | None = None) -> Path:
    path = Path(directory) / "probe.docx"
    document = f'<w:document {NS}><w:body>{"".join(blocks)}</w:body></w:document>'
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)
        if endnotes is not None:
            notes = "".join(
                f'<w:endnote w:id="{number}">{para(text)}</w:endnote>'
                for number, text in enumerate(endnotes, 1)
            )
            separators = '<w:endnote w:type="separator" w:id="-1"><w:p/></w:endnote>'
            archive.writestr("word/endnotes.xml", f"<w:endnotes {NS}>{separators}{notes}</w:endnotes>")
    return path


def audit_markdown(text: str, **kwargs):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "probe.md"
        path.write_text(text, encoding="utf-8")
        return audit_document(path, **kwargs)


def codes(report) -> set[str]:
    return {finding.code for finding in report.findings}


def lcu_endnote_blocks(endnote_numbers=(1, 2, 3), listed=(1, 2, 3)) -> list[str]:
    texts = {
        1: "National Population Commission (NPC) and ICF, Nigeria Demographic and Health Survey 2018 (Abuja: NPC and ICF, 2019), 45.",
        2: "Adewuyi, E.O., Auta, A., Khanal, V. Determinants of antenatal care. BMC Pregnancy and Childbirth 19.1 (2019): 1-10.",
        3: "Federal Ministry of Health, National Strategic Health Development Plan II (Abuja: FMoH, 2018), 12.",
        4: "Ogunsola, B.A. Primary health care in Oyo State. Afr J Reprod Health 22.3 (2018): 33-41.",
    }
    body = [heading("Chapter One"), heading("1.1 Background to the Study", 2)]
    sentences = [
        "Maternal mortality remains high in Nigeria.",
        "Antenatal care utilisation in Oyo State was 73.5% in 2018.",
        "Primary health care facilities provide care at low cost.",
        "Utilisation is low in rural areas.",
    ]
    for position, number in enumerate(endnote_numbers):
        body.append(para(sentences[position % len(sentences)], sup(str(number))))
    body.append(heading("Endnotes"))
    body.extend(para(f"{number}. {texts[number]}") for number in listed)
    body.append(heading("Bibliography"))
    body.append(heading("Journal Articles", 2))
    body.append(para("Adewuyi, E.O., Auta, A. and Khanal, V. 2019. Determinants of antenatal care. BMC Pregnancy and Childbirth 19.1: 1-10."))
    body.append(heading("Reports", 2))
    body.append(para("Federal Ministry of Health. 2018. National Strategic Health Development Plan II. Abuja: FMoH."))
    body.append(para("National Population Commission (NPC) and ICF. 2019. Nigeria Demographic and Health Survey 2018. Abuja: NPC and ICF."))
    return body


class EndnoteThesisTests(unittest.TestCase):
    def test_superscript_endnote_thesis_is_numeric_and_not_reported_as_uncited(self):
        with tempfile.TemporaryDirectory() as directory:
            report = audit_document(write_docx(directory, lcu_endnote_blocks()))
        self.assertEqual(report.stats["citation_style"], "numeric")
        self.assertFalse(codes(report) & {"CIT002", "CIT003", "CIT004"})
        self.assertEqual(report.stats["endnote_references"], 3)

    def test_superscript_digits_are_not_glued_to_the_sentence(self):
        with tempfile.TemporaryDirectory() as directory:
            document = load_document(write_docx(directory, lcu_endnote_blocks()))
        texts = [paragraph.text for paragraph in document.paragraphs]
        self.assertIn("Antenatal care utilisation in Oyo State was 73.5% in 2018.", texts)
        self.assertNotIn("Antenatal care utilisation in Oyo State was 73.5% in 2018.2", texts)

    def test_endnote_numbering_gap_and_unlisted_note_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            report = audit_document(write_docx(directory, lcu_endnote_blocks((1, 2, 4), (1, 2, 3))))
        found = codes(report)
        self.assertIn("CIT008", found)  # number 3 skipped in the text
        self.assertIn("CIT009", found)  # note 4 cited but not in the Endnotes list
        self.assertIn("CIT010", found)  # note 3 listed but never cited

    def test_word_endnote_references_are_read_from_endnotes_part(self):
        reference = '<w:r><w:rPr><w:rStyle w:val="EndnoteReference"/></w:rPr><w:endnoteReference w:id="{}"/></w:r>'
        blocks = [
            heading("Chapter One"),
            para("Maternal mortality remains high.", reference.format(1)),
            para("Antenatal care is underused.", reference.format(2)),
            heading("Bibliography"),
            para("Federal Ministry of Health. 2018. National Strategic Health Development Plan II. Abuja: FMoH."),
            para("Ogunsola, B.A. 2018. Primary health care in Oyo State. Afr J Reprod Health 22.3: 33-41."),
        ]
        notes = [
            "Federal Ministry of Health, National Strategic Health Development Plan II (Abuja: FMoH, 2018), 12.",
            "Ogunsola, B.A. Primary health care in Oyo State (2018).",
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = write_docx(directory, blocks, notes)
            document = load_document(path)
            report = audit_document(path)
        self.assertEqual([number for number, _ in document.notes], [1, 2])
        self.assertEqual(report.stats["citation_style"], "numeric")
        self.assertFalse(codes(report) & {"CIT002", "CIT003", "CIT008", "CIT009", "CIT010"})

    def test_markdown_footnote_markers_count_as_numeric_citations(self):
        report = audit_markdown(
            "# Chapter One\nCare is low.[^1] Use is falling.[^2]\n# Endnotes\n"
            "[^1]: Okafor, C. Net use in Ibadan (2020).\n[^2]: Musa, A. Anaemia in Kano (2019).\n"
            "# Bibliography\nMusa, A. 2019. Anaemia in Kano. Journal X.\nOkafor, C. 2020. Net use. Journal Y.\n"
        )
        self.assertEqual(report.stats["citation_style"], "numeric")
        self.assertFalse(codes(report) & {"CIT002", "CIT003", "CIT008", "CIT009", "CIT010"})

    def test_unit_superscripts_are_not_endnotes(self):
        blocks = [
            heading("Chapter One"),
            para("The plot measured 40 m", sup("2"), " and held 10", sup("6"), " cells (Okafor, 2020)."),
            heading("References"),
            para("Okafor, C. (2020). Net use in Ibadan. Malaria Journal, 19, 4."),
        ]
        with tempfile.TemporaryDirectory() as directory:
            report = audit_document(write_docx(directory, blocks))
        self.assertEqual(report.stats["citation_style"], "author-date")
        self.assertEqual(report.stats["endnote_references"], 0)
        self.assertFalse(codes(report) & {"CIT002", "CIT003"})


class CitationParsingTests(unittest.TestCase):
    REFERENCES = (
        "# References\n"
        "Adewuyi, E. O., Auta, A., & Khanal, V. (2019). Determinants of antenatal care. BMC, 19(1), 1–10.\n"
        "Federal Ministry of Health. (2016). National malaria strategic plan 2014–2020. FMoH.\n"
        "National Malaria Elimination Programme (NMEP), National Population Commission (NPC), & ICF. (2016). Malaria indicator survey 2015.\n"
        "National Population Commission (NPC) [Nigeria] & ICF. (2019). Nigeria demographic and health survey 2018.\n"
        "Nigeria Centre for Disease Control. (2021). Annual report 2020. NCDC.\n"
        "Ògúnṣọlá, B. A. (2018). Primary health care in Oyo State. African Journal of Reproductive Health, 22(3), 33–41.\n"
        "Ọlátúnjí, T., Bello, K., & Ade, S. (2021). Malaria in Ibadan. Malaria Journal, 20, 44.\n"
    )

    def test_nigerian_corporate_authors_match_their_abbreviations(self):
        report = audit_markdown(
            "# Chapter One\nNigeria bears the burden (NMEP, NPC & ICF, 2016; Federal Ministry of Health [FMoH], 2016). "
            "Coverage was low (National Population Commission [NPC] & ICF, 2019; NCDC, 2021). "
            "Ogunsola (2018), Ọlátúnjí et al. (2021) and Adewuyi et al. (2019) agree.\n" + self.REFERENCES
        )
        self.assertFalse(codes(report) & {"CIT002", "CIT003"}, [f.message for f in report.findings])

    def test_three_author_narrative_citation_keys_on_first_author(self):
        citations, _, _ = citation_data(load_markdown(
            "# Body\nAccording to Adewuyi, Auta and Khanal (2019), utilisation is low.\n" + self.REFERENCES
        ))
        self.assertIn(CitationKey("adewuyi", "2019"), {item.key for item in citations})
        self.assertNotIn(CitationKey("auta", "2019"), {item.key for item in citations})

    def test_yoruba_tone_marked_names_are_parsed_and_folded(self):
        citations, references, _ = citation_data(load_markdown(
            "# Body\nÒgúnṣọlá (2018) reported similar findings, as did Ọlátúnjí et al. (2021).\n" + self.REFERENCES
        ))
        keys = {item.key for item in citations}
        self.assertIn(CitationKey("ogunsola", "2018"), keys)
        self.assertIn(CitationKey("olatunji", "2021"), keys)
        reference_keys = {item.key for item in references}
        self.assertIn(CitationKey("ogunsola", "2018"), reference_keys)
        self.assertIn(CitationKey("olatunji", "2021"), reference_keys)

    def test_bibliography_category_headings_are_not_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            report = audit_document(write_docx(directory, [
                heading("Chapter One"), para("Evidence exists (Ogunsola, 2018)."),
                heading("Bibliography"), heading("Journal Articles", 2),
                para("Ogunsola, B.A. 2018. Primary health care in Oyo State. Afr J Reprod Health 22.3: 33-41."),
                heading("Internet Sources", 2),
            ]))
        self.assertNotIn("CIT004", codes(report))
        self.assertEqual(report.stats["bibliography_entries"], 1)

    def test_personal_names_with_particles_still_key_on_surname(self):
        report = audit_markdown(
            "# Body\nIt held (Van der Berg, 2020) and Berg (2020) agreed.\n"
            "# References\nVan der Berg, J. (2020). Study. Journal.\n"
        )
        self.assertFalse(codes(report) & {"CIT002", "CIT003"})


def load_markdown(text: str):
    directory = tempfile.mkdtemp()
    path = Path(directory) / "probe.md"
    path.write_text(text, encoding="utf-8")
    return load_document(path)


class ExtractionTests(unittest.TestCase):
    def test_soft_line_breaks_and_tabs_become_spaces(self):
        blocks = [
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr>'
            '<w:r><w:t>CHAPTER ONE</w:t><w:br/><w:t>INTRODUCTION</w:t></w:r></w:p>',
            '<w:p><w:r><w:t>Age</w:t><w:tab/><w:t>Sex</w:t><w:noBreakHyphen/><w:t>ratio</w:t></w:r></w:p>',
        ]
        with tempfile.TemporaryDirectory() as directory:
            document = load_document(write_docx(directory, blocks))
        self.assertEqual(document.paragraphs[0].text, "CHAPTER ONE INTRODUCTION")
        self.assertEqual(document.paragraphs[1].text, "Age Sex-ratio")

    def test_word_chapter_numbers_are_headings_in_plain_text(self):
        document = load_markdown("Chapter One\nIntroduction text here.\nCHAPTER TWO\nMore text.\n")
        self.assertEqual([heading.text for heading in document.headings], ["Chapter One", "CHAPTER TWO"])

    def test_doi_with_angle_brackets_is_extracted_whole(self):
        _, references, _ = citation_data(load_markdown(
            "# References\nSmith, J. (1997). Biomaterials. "
            "https://doi.org/10.1002/(SICI)1097-4636(199707)36:1<1::AID-JBM1>3.0.CO;2-T.\n"
            "Doe, J. (2020). Wrapped (https://doi.org/10.1016/S0140-6736(20)30183-5).\n"
        ))
        self.assertEqual(references[0].doi, "10.1002/(SICI)1097-4636(199707)36:1<1::AID-JBM1>3.0.CO;2-T")
        self.assertEqual(references[1].doi, "10.1016/S0140-6736(20)30183-5")


class RegistryTests(unittest.TestCase):
    @patch("research_auditor.reference_engines.doi_registry._get_json")
    def test_doi_found_only_by_doi_org_is_not_reported_unregistered(self, get_json):
        get_json.side_effect = [
            (404, None, None),  # Crossref
            (404, None, None),  # DataCite
            (200, {"responseCode": 1, "handle": "10.11501/example"}, None),  # doi.org handle API
        ]
        entry = ReferenceEntry(CitationKey("tanaka", "2019"), 4, "Tanaka, K. (2019). Title. https://doi.org/10.11501/example", "10.11501/example")
        findings, results = DoiRegistryEngine(delay=0).audit_with_results([entry])
        self.assertNotIn("REF001", {item.code for item in findings})
        self.assertEqual(results[0].status, "REGISTERED_ELSEWHERE")
        self.assertIn("doi.org/api/handles/", get_json.call_args_list[2].args[0])

    @patch("research_auditor.reference_engines.doi_registry._get_json")
    def test_doi_missing_from_doi_org_is_still_reported(self, get_json):
        get_json.side_effect = [(404, None, None), (404, None, None), (404, None, None)]
        entry = ReferenceEntry(CitationKey("smith", "2020"), 4, "Smith, J. (2020). Title. 10.9999/missing", "10.9999/missing")
        findings, _ = DoiRegistryEngine(delay=0).audit_with_results([entry])
        self.assertIn("REF001", {item.code for item in findings})

    @patch("research_auditor.reference_engines.doi_registry._get_json")
    def test_online_first_year_is_not_a_mismatch(self, get_json):
        get_json.side_effect = [
            (200, {"message": {
                "title": ["Study title"], "author": [{"family": "Smith", "given": "J"}],
                "issued": {"date-parts": [[2019, 11]]},
                "published-print": {"date-parts": [[2020, 2]]},
            }}, None),
            (200, {"is_retracted": False}, None),
        ]
        entry = ReferenceEntry(CitationKey("smith", "2020"), 4, "Smith, J. (2020). Study title. https://doi.org/10.9999/x", "10.9999/x")
        findings, _ = DoiRegistryEngine(delay=0).audit_with_results([entry])
        self.assertNotIn("REF003", {item.code for item in findings})


class ScreeningCheckTests(unittest.TestCase):
    def test_prevalence_quoted_from_literature_is_not_a_contradiction(self):
        report = audit_markdown(
            "# Chapter Two\nThe prevalence of anaemia among pregnant women was 54.5% in Lagos (Okafor, 2020) "
            "and 38.2% in Kano (Musa, 2019).\n# Chapter Four\nThe prevalence of anaemia in this study was 41.0%.\n"
            "# References\nMusa, A. (2019). Anaemia in Kano. Journal X, 1, 1.\nOkafor, C. (2020). Anaemia in Lagos. Journal Y, 2, 2.\n"
        )
        self.assertNotIn("NUM002", codes(report))

    def test_real_internal_prevalence_contradiction_is_still_reported(self):
        blocks = [
            heading("Chapter Four"), para("The prevalence of ANC utilisation was 71.2% in this study."),
            heading("Chapter Five"),
            para("The prevalence of ANC utilisation of 72.1% in this study is higher than earlier reports.", sup("4")),
            heading("Endnotes"), para("4. Okafor, C. Net use in Ibadan (2020)."),
        ]
        with tempfile.TemporaryDirectory() as directory:
            report = audit_document(write_docx(directory, blocks))
        self.assertIn("NUM002", codes(report))

    def test_appendix_questionnaire_tables_are_not_uncaptioned_tables(self):
        blocks = [
            heading("Chapter Four"), para("Findings from Table 4.1 showed the age pattern."),
            para("Table 4.1: Socio-demographic characteristics"), table(("Variable", "Frequency", "Percent")),
            heading("References"), para("Okafor, C. (2020). Net use. Journal."),
            heading("Appendix I"), para("Questionnaire"), table(("S/N", "Item", "Yes", "No")),
        ]
        with tempfile.TemporaryDirectory() as directory:
            report = audit_document(write_docx(directory, blocks))
        self.assertNotIn("VIS002", codes(report))

    def test_hypothesis_labels_roman_numerals_and_listed_abbreviations_are_not_undefined(self):
        report = audit_markdown(
            "# List of Abbreviations\nANC Antenatal Care\nLGA - Local Government Area\n"
            "# Chapter One\nH01 was tested. H01 was rejected. H01 holds. Objective II and objective II again. "
            "Section IV and IV again. ANC in the LGA, ANC in the LGA.\n"
            "# References\nOkafor, C. (2020). Net use. Journal.\n"
        )
        abbreviations = [f.message for f in report.findings if f.code == "ABR001"]
        self.assertEqual(abbreviations, [])

    def test_response_rate_is_recomputed_from_distributed_and_returned(self):
        report = audit_markdown(
            "# Methods\nA total of 422 questionnaires were distributed and 410 were returned, giving a response rate of 92.5%.\n"
            "# References\nOkafor, C. (2020). Net use. Journal.\n"
        )
        self.assertIn("NUM003", codes(report))
        correct = audit_markdown(
            "# Methods\nA total of 422 questionnaires were distributed and 410 were returned, giving a response rate of 97.2%.\n"
            "# References\nOkafor, C. (2020). Net use. Journal.\n"
        )
        self.assertNotIn("NUM003", codes(correct))

    def test_auto_profile_short_extract_gets_no_disclosure_findings(self):
        report = audit_markdown("# Background\nMalaria is common (Okafor, 2020).\n# References\nOkafor, C. (2020). Net use. Journal.\n")
        self.assertEqual(report.profile, "report")
        self.assertFalse(codes(report) & {"REQ_ETHICS", "REQ_LIMITATIONS", "REQ_AI_USE"})

    def test_ai_use_statement_is_only_required_for_journal_profile(self):
        text = "# Chapter One\nResearch question one. Ethical approval was obtained. Limitations of this study include sampling.\n# References\nOkafor, C. (2020). Net use. Journal.\n"
        self.assertNotIn("REQ_AI_USE", codes(audit_markdown(text, profile="thesis")))
        self.assertIn("REQ_AI_USE", codes(audit_markdown(text, profile="journal")))


class CliTests(unittest.TestCase):
    def test_ignore_option_drops_a_rule(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "probe.md"
            path.write_text("# Body\nText.\n", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli_main([str(path), "--format", "json", "--ignore", "CIT001", "--fail-on", "high"])
        self.assertNotIn('"CIT001"', out.getvalue())
        self.assertEqual(code, 0)

    def test_output_cannot_overwrite_the_input_document(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "thesis.md"
            path.write_text("# Body\nText (Okafor, 2020).\n# References\nOkafor, C. (2020). Net. J.\n", encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err), redirect_stdout(io.StringIO()):
                code = cli_main([str(path), "-o", str(path)])
            self.assertEqual(code, 2)
            self.assertIn("# Body", path.read_text(encoding="utf-8"))


class OrganisationAndSafetyTests(unittest.TestCase):
    def test_unmatched_organisation_acronym_is_low_severity_not_high(self):
        report = audit_markdown(
            "# Body\nHIV remains common (UNAIDS, 2020).\n"
            "# References\nJoint United Nations Programme on HIV/AIDS. (2020). Global AIDS update.\n"
        )
        unmatched = [f for f in report.findings if f.code == "CIT002"]
        self.assertTrue(unmatched)
        self.assertTrue(all(f.severity == "low" for f in unmatched))

    def test_square_bracket_abbreviation_definition_counts(self):
        report = audit_markdown(
            "# Body\nThe National Population Commission [NPC] reported. NPC data and NPC tables were used.\n"
            "# References\nOkafor, C. (2020). Net use. Journal.\n"
        )
        self.assertNotIn("NPC", [e for f in report.findings if f.code == "ABR001" for e in f.evidence])

    def test_docx_with_doctype_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evil.docx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(
                    "word/document.xml",
                    '<!DOCTYPE lolz [<!ENTITY lol "lol">]>' + f'<w:document {NS}><w:body>{para("&lol;")}</w:body></w:document>',
                )
            with self.assertRaisesRegex(ValueError, "DOCTYPE"):
                load_document(path)

    def test_oversized_docx_part_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_docx(directory, [para("Text.")])
            with patch("research_auditor.extractors.MAX_PART_BYTES", 10):
                with self.assertRaisesRegex(ValueError, "larger than"):
                    load_document(path)

    def test_cache_save_does_not_follow_a_planted_tmp_symlink(self):
        from research_auditor.reference_engines.doi_registry import JsonRequestCache
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "cache.json"
            victim = Path(directory) / "victim.txt"
            victim.write_text("keep", encoding="utf-8")
            (Path(directory) / "cache.json.tmp").symlink_to(victim)
            store = JsonRequestCache(cache)
            store.put("https://api.crossref.org/works/x", 404, None, None)
            store.save()
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep")
            self.assertTrue(cache.is_file())


if __name__ == "__main__":
    unittest.main()
