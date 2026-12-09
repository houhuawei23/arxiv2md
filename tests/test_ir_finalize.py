"""Tests for the shared IR finalization tail (emit_split_markdown)."""

from __future__ import annotations

from arxiv2md_beta.ingestion.finalize.finalize import emit_split_markdown
from arxiv2md_beta.ir import ParagraphIR, SectionIR, TextIR
from arxiv2md_beta.ir.document import DocumentIR, PaperMetadata


def _doc() -> DocumentIR:
    return DocumentIR(
        metadata=PaperMetadata(arxiv_id="2501.00000", title="T", parser="html"),
        front_matter=[ParagraphIR(inlines=[TextIR(text="TITLE-BLOCK-FIGURE")])],
        abstract=[ParagraphIR(inlines=[TextIR(text="ABSTRACT-TEXT")])],
        sections=[
            SectionIR(
                level=2,
                title="Introduction",
                blocks=[ParagraphIR(inlines=[TextIR(text="intro body")])],
                children=[],
            ),
            SectionIR(
                level=2,
                title="References",
                blocks=[ParagraphIR(inlines=[TextIR(text="- ref one")])],
                children=[],
            ),
            SectionIR(
                level=2,
                title="Appendix A",
                blocks=[ParagraphIR(inlines=[TextIR(text="appendix body")])],
                children=[],
            ),
        ],
    )


def test_sidecars_do_not_repeat_front_matter_or_abstract() -> None:
    """Regression (audit4 B3): front matter leaked into the sidecars."""
    doc = _doc()
    main, refs, appendix = emit_split_markdown(
        doc,
        reference_section_titles=["References"],
        include_anchors=False,
    )
    assert "ABSTRACT-TEXT" in main
    assert "TITLE-BLOCK-FIGURE" in main  # front matter belongs to the main doc
    assert refs is not None and "ref one" in refs
    assert "ABSTRACT-TEXT" not in refs and "TITLE-BLOCK-FIGURE" not in refs
    assert appendix is not None and "appendix body" in appendix
    assert "ABSTRACT-TEXT" not in appendix and "TITLE-BLOCK-FIGURE" not in appendix


def test_input_doc_is_not_mutated() -> None:
    """Regression (audit4 P3): emit_split_markdown mutated the doc in place."""
    doc = _doc()
    before_sections = doc.sections
    before_abstract_len = len(doc.abstract)
    before_front_len = len(doc.front_matter)

    emit_split_markdown(doc, reference_section_titles=["References"], include_anchors=False)

    assert doc.sections is before_sections
    assert len(doc.sections) == 3
    assert len(doc.abstract) == before_abstract_len == 1
    assert len(doc.front_matter) == before_front_len == 1
    # Section content survives intact (split works on the original list).
    assert [s.title for s in doc.sections] == ["Introduction", "References", "Appendix A"]


class TestRefAnchorSpacing:
    """audit5 I-2: ref anchors sit on blank-line-separated lines.

    Same contract as every other anchor emission path.
    """

    def test_anchor_has_blank_line_after(self):
        from arxiv2md_beta.ingestion.finalize.finalize import _number_reference_entries

        md = "## References\n\n- First entry\n- Second entry\n"
        out = _number_reference_entries(md, include_anchors=True)
        lines = out.split("\n")
        anchor_idx = next(i for i, ln in enumerate(lines) if ln.startswith('<a id="ref-1"'))
        assert lines[anchor_idx + 1] == "", "anchor glued to the list entry"

    def test_anchor_blank_line_before_when_glued(self):
        from arxiv2md_beta.ingestion.finalize.finalize import _number_reference_entries

        md = "## References\n- First entry\n"
        out = _number_reference_entries(md, include_anchors=True)
        lines = out.split("\n")
        anchor_idx = next(i for i, ln in enumerate(lines) if ln.startswith('<a id="ref-1"'))
        assert lines[anchor_idx - 1] == "", "anchor glued to the heading line"

    def test_existing_bibitem_number_is_not_duplicated(self):
        """ArXiv HTML bibitems carry their [N] as text; the authoritative one replaces it."""
        from arxiv2md_beta.ingestion.finalize.finalize import _number_reference_entries

        md = "- [1] Smith et al. (2024)\n- [2] Doe et al. (2023)\n"
        out = _number_reference_entries(md, include_anchors=False)
        assert out.split("\n")[0] == "- [1] Smith et al. (2024)"
        assert "[1] [1]" not in out

    def test_no_anchor_mode_untouched(self):
        from arxiv2md_beta.ingestion.finalize.finalize import _number_reference_entries

        md = "- First entry\n- Second entry\n"
        out = _number_reference_entries(md, include_anchors=False)
        assert "<a id=" not in out
        assert out.split("\n")[0] == "- [1] First entry"


class TestNormalizeAbstractShared:
    """audit6 B8: abstract normalization must run on every ingestion path.

    It used to be private to the remote-HTML orchestrator, so the local
    archive / local HTML / LaTeX paths still emitted the full abstract under
    ``--sections Introduction --section-filter-mode include``, and a local
    HTML abstract with its own ``Abstract`` heading was emitted twice.
    """

    def _doc(self):
        from arxiv2md_beta.ir import ParagraphIR, SectionIR
        from arxiv2md_beta.ir.document import DocumentIR, PaperMetadata
        from arxiv2md_beta.ir.inlines import TextIR

        return DocumentIR(
            metadata=PaperMetadata(arxiv_id="x", title="T"),
            abstract=[ParagraphIR(inlines=[TextIR(text="The abstract body.")])],
            sections=[
                SectionIR(title="Abstract", level=2, blocks=[ParagraphIR(inlines=[TextIR(text="dup")])]),
                SectionIR(title="Introduction", level=2, blocks=[ParagraphIR(inlines=[TextIR(text="intro")])]),
            ],
        )

    def test_excluded_abstract_is_dropped(self):
        from arxiv2md_beta.ingestion.finalize.finalize import normalize_abstract

        doc = self._doc()
        normalize_abstract(doc, section_filter_mode="include", selected_sections=["Introduction"])
        assert doc.abstract == []

    def test_duplicate_abstract_section_dropped_when_abstract_present(self):
        from arxiv2md_beta.ingestion.finalize.finalize import normalize_abstract

        doc = self._doc()
        # No section filter at all: the abstract is included via doc.abstract,
        # so an in-document Abstract section would double-emit it.
        normalize_abstract(doc, section_filter_mode="exclude", selected_sections=[])
        titles = [s.title for s in doc.sections]
        assert titles == ["Introduction"], "duplicate Abstract section must not double-emit"

    def test_abstract_only_section_kept_when_no_abstract_content(self):
        from arxiv2md_beta.ingestion.finalize.finalize import normalize_abstract
        from arxiv2md_beta.ir import SectionIR
        from arxiv2md_beta.ir.document import DocumentIR, PaperMetadata
        from arxiv2md_beta.ir.inlines import TextIR

        doc = DocumentIR(
            metadata=PaperMetadata(arxiv_id="x", title="T"),
            abstract=[],
            sections=[SectionIR(title="Abstract", level=2, blocks=[ParagraphIR(inlines=[TextIR(text="only copy")])])],
        )
        normalize_abstract(doc, section_filter_mode="exclude", selected_sections=["Conclusion"])
        assert [s.title for s in doc.sections] == ["Abstract"], "section holding the only abstract must stay"

    def test_heading_strip_runs(self):
        from arxiv2md_beta.ingestion.finalize.finalize import normalize_abstract
        from arxiv2md_beta.ir.blocks import HeadingIR
        from arxiv2md_beta.ir.document import DocumentIR, PaperMetadata
        from arxiv2md_beta.ir.inlines import TextIR

        doc = DocumentIR(metadata=PaperMetadata(arxiv_id="x", title="T"))
        doc.abstract = [HeadingIR(level=3, inlines=[TextIR(text="Abstract")])]
        normalize_abstract(doc, section_filter_mode="exclude", selected_sections=[])
        assert doc.abstract == []
