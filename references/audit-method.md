# Audit method and evidence boundaries

Read this reference when interpreting findings, explaining coverage, or deciding whether an online reference warning supports a stronger conclusion.

## Current coverage

The bundled v0.3 engine checks:

- APA/Harvard-style author–date citations against bibliography author–year keys, including table citations;
- multiple bibliography sections and common reference-heading variants;
- bracketed numeric-style detection with explicit abstention from unsupported matching;
- duplicate and unparseable bibliography entries;
- conflicting sample-size and named-percentage candidates;
- lexical alignment among objectives, research questions, and findings;
- table and figure cross-references and possible missing captions;
- repeated abbreviations without a detected definition;
- skipped or duplicate headings;
- missing ethics, limitations, and AI-use statements;
- DOI registration through Crossref with DataCite fallback;
- title/author/year candidate matching for references without DOIs;
- DOI/title/year consistency for registered identifiers;
- DOI-linked OpenAlex retraction status when `--online-references` is used, with per-reference coverage labels.
- visible DOCX extraction through common content controls, with a raw-text coverage warning.

## Finding families

- `CIT`: citation and bibliography matching. `CIT002` and `CIT003` are high-value screens but can be affected by name variants and formatting.
- `CIT007`: bracketed numeric citations were detected; author–date matching was not run.
- `CIT008`: endnote numbers in the text skip a number or first appear out of order.
- `CIT009`: an endnote number used in the text has no entry in the Endnotes list (or there is no list).
- `CIT010`: a note in the Endnotes list is never cited in the text.
- `CIT011`: the same note number appears more than once in the Endnotes list.
- `DOC001`: extracted DOCX text fell below the coverage threshold; inspect unsupported Word structures.
- `REF001`: Crossref and DataCite returned 404 and the doi.org handle API does not know the DOI. Verify the title independently before alleging fabrication.
- `REF002`: a DOI resolves, but the registered title materially differs.
- `REF003`: the supplied year differs from the registry year. Online-first and issue dates can legitimately differ.
- `REF004`: a registry could not be checked. Retry; this is not evidence against the source.
- `REF005`: OpenAlex marks the DOI as retracted. Review the retraction notice and context.
- `REF006`: a strong title candidate exists but author or year metadata differs.
- `REF007`: a plausible but inconclusive metadata candidate needs manual review.
- `REF008`: no sufficiently strong Crossref match was found. This means unverified, not fabricated.
- `REF009`: the DOI exists at doi.org but belongs to another agency (mEDRA, JaLC, KISTI, CNKI); metadata was not compared.
- `NUM`: potentially inconsistent sample sizes or named percentages. Different analysis populations or time points can be legitimate. Percentages in sentences that cite another source are skipped unless the sentence says "this study". `NUM003` recomputes a response rate from the numbers distributed and returned.
- `ALG`: lexical alignment screen. Low confidence by design; conceptual alignment requires human judgment.
- `VIS`: table and figure caption/cross-reference checks. Decorative drawings and layout tables can create false positives.
- `ABR`: repeated uppercase tokens without a detected definition in parentheses, square brackets or a List of Abbreviations. Hypothesis labels (H01) and Roman numerals are ignored.
- `STR`: semantic heading hierarchy.
- `REQ`: required-statement screening under the selected document profile. Not run when `--profile auto` cannot tell the document type; the AI-use statement is required only under `journal`.

## Verdict discipline

Use “not found” or “could not verify” unless independent evidence supports more. Open indexes have incomplete coverage of books, theses, standards, older works, regional journals, and grey literature.

A strong fabrication finding requires corroborating searches beyond a DOI miss: title variants, author and year, appropriate disciplinary indexes, and author-output checks. The bundled engine does not yet perform that complete cascade.

Claim-support findings require access to the source content. Distinguish full-text comparison from abstract-only comparison. The bundled engine performs neither in v0.3.

Retraction results use four states: `RETRACTED`, `NOT_RETRACTED`, `UNAVAILABLE`, and `NOT_CHECKED_NO_DOI`. Only the first two mean OpenAlex actually returned a DOI-linked work record. Anonymous OpenAlex access has a smaller daily budget; use `--openalex-api-key` with a user-supplied free key for larger batches. Never store the key in a report or cache.

## Known format limits

- Bracketed numeric styles such as Vancouver are detected but not matched to numbered bibliography entries. Endnote numbering is checked; endnote sources are not yet matched to the bibliography.
- Comments, tracked changes, and embedded citation-manager fields are not inspected.
- Author-name variants beyond the bundled corporate aliases, translated titles, and complex multi-work parentheticals need further hardening.
- Structural requirements are generic until institutional or journal policy profiles are added.
