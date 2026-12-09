"""Tests for MarkdownEmitter block rendering."""

from __future__ import annotations

import pytest

from arxiv2md_beta.ir import (
    AlgorithmIR,
    BlockQuoteIR,
    BreakIR,
    CodeIR,
    EquationIR,
    FigureIR,
    HeadingIR,
    ImageRefIR,
    ListIR,
    MathIR,
    ParagraphIR,
    RawBlockIR,
    RuleIR,
    TableIR,
    TextIR,
)
from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter


@pytest.fixture
def emitter() -> MarkdownEmitter:
    return MarkdownEmitter()


# ── ParagraphIR ────────────────────────────────────────────────────────


class TestParagraph:
    def test_simple(self, emitter):
        b = ParagraphIR(inlines=[TextIR(text="hello world")])
        assert emitter._emit_block(b) == "hello world"

    def test_empty(self, emitter):
        b = ParagraphIR(inlines=[])
        assert emitter._emit_block(b) == ""


# ── HeadingIR ──────────────────────────────────────────────────────────


class TestHeading:
    def test_h1(self, emitter):
        b = HeadingIR(level=1, inlines=[TextIR(text="Title")])
        assert emitter._emit_block(b) == "# Title"

    def test_h3(self, emitter):
        b = HeadingIR(level=3, inlines=[TextIR(text="Section")])
        assert emitter._emit_block(b) == "### Section"

    def test_with_anchor(self, emitter):
        b = HeadingIR(level=2, anchor="sec-intro", inlines=[TextIR(text="Intro")])
        result = emitter._emit_block(b)
        assert '<a id="sec-intro"></a>' in result
        assert "## Intro" in result


# ── FigureIR ───────────────────────────────────────────────────────────


class TestFigure:
    def test_single_image(self, emitter):
        b = FigureIR(
            figure_id="figure-1",
            images=[ImageRefIR(src="./fig.png", alt="Figure 1")],
            caption=[TextIR(text="Figure 1: Overview")],
        )
        result = emitter._emit_block(b)
        assert '<a id="figure-1"></a>' in result
        assert "![Figure 1](./fig.png)" in result
        assert "> Figure 1: Overview" in result

    def test_multi_panel(self, emitter):
        b = FigureIR(
            images=[
                ImageRefIR(src="./a.png", alt="A"),
                ImageRefIR(src="./b.png", alt="B"),
            ],
            caption=[],
        )
        result = emitter._emit_block(b)
        assert '<div align="center">' in result
        assert '<img src="./a.png"' in result
        assert '<img src="./b.png"' in result
        assert "</div>" in result

    def test_no_images(self, emitter):
        b = FigureIR(images=[], caption=[TextIR(text="no img")])
        result = emitter._emit_block(b)
        assert "no img" in result

    def test_table_grid(self, emitter):
        # A table-layout figure (ar5iv multi-row panels) keeps its grid: row
        # labels and column headers in cells, images in data cells.
        b = FigureIR(
            figure_id="figure-2",
            images=[ImageRefIR(src="./a.png"), ImageRefIR(src="./b.png")],
            grid=[
                [[], [TextIR(text="gt")], [TextIR(text="x-pred")]],
                [[MathIR(latex="D{=}2")], [ImageRefIR(src="./a.png")], [ImageRefIR(src="./b.png")]],
            ],
            caption=[TextIR(text="Figure 2: Panels")],
        )
        result = emitter._emit_block(b)
        assert "<table>" in result
        assert "</table>" in result
        assert "<td>gt</td>" in result
        assert "<td>$D{=}2$</td>" in result
        assert '<img src="./a.png" width="100%"' in result
        assert '<img src="./b.png" width="100%"' in result
        # no flat image strip for grid figures
        assert '<div align="center">' not in result
        assert "> Figure 2: Panels" in result


# ── TableIR ────────────────────────────────────────────────────────────


class TestTable:
    def test_simple(self, emitter):
        b = TableIR(
            headers=[[TextIR(text="A")], [TextIR(text="B")]],
            rows=[[[TextIR(text="1")], [TextIR(text="2")]]],
        )
        result = emitter._emit_block(b)
        assert "| A | B |" in result
        assert "| --- | --- |" in result
        assert "| 1 | 2 |" in result

    def test_with_caption(self, emitter):
        b = TableIR(
            table_id="table-1",
            headers=[[TextIR(text="X")]],
            rows=[],
            caption=[TextIR(text="Table 1: Data")],
        )
        result = emitter._emit_block(b)
        assert '<a id="table-1"></a>' in result
        assert "> Table 1: Data" in result

    def test_no_headers(self, emitter):
        b = TableIR(headers=[], rows=[[[TextIR(text="1")]]])
        result = emitter._emit_block(b)
        assert "| 1 |" in result

    def test_pipe_in_cell_is_escaped(self, emitter):
        b = TableIR(
            headers=[[TextIR(text="A | B")]],
            rows=[[[TextIR(text="1 | 2")]]],
        )
        result = emitter._emit_block(b)
        assert r"| A \| B |" in result
        assert r"| 1 \| 2 |" in result


# ── EquationIR ─────────────────────────────────────────────────────────


class TestEquation:
    def test_numbered(self, emitter):
        b = EquationIR(latex="x=1", equation_number="(1)")
        result = emitter._emit_block(b)
        assert "$$" in result
        assert "x=1" in result
        # ar5iv numbers arrive parenthesized; \tag renders its own parens, so
        # surrounding () must be stripped to avoid "\tag{(1)}".
        assert "\\tag{1}" in result
        assert "\\tag{(1)}" not in result

    def test_unnumbered(self, emitter):
        b = EquationIR(latex="x=1")
        result = emitter._emit_block(b)
        assert "$$\n" in result
        assert "x=1" in result

    def test_with_anchor(self, emitter):
        b = EquationIR(latex="x=1", anchor="eq:test")
        result = emitter._emit_block(b)
        assert '<a id="eq:test"></a>' in result


# ── ListIR ─────────────────────────────────────────────────────────────


class TestList:
    def test_unordered(self, emitter):
        b = ListIR(
            items=[
                [ParagraphIR(inlines=[TextIR(text="a")])],
                [ParagraphIR(inlines=[TextIR(text="b")])],
            ]
        )
        result = emitter._emit_block(b)
        lines = result.split("\n")
        assert lines[0].startswith("- a")
        assert lines[1].startswith("- b")

    def test_nested(self, emitter):
        b = ListIR(
            items=[
                [
                    ParagraphIR(inlines=[TextIR(text="Parent")]),
                    ListIR(
                        items=[
                            [ParagraphIR(inlines=[TextIR(text="Child")])],
                        ]
                    ),
                ],
            ]
        )
        result = emitter._emit_block(b)
        assert "- Parent" in result
        assert "  - Child" in result

    def test_empty(self, emitter):
        b = ListIR(items=[])
        assert emitter._emit_block(b) == ""


# ── CodeIR ─────────────────────────────────────────────────────────────


class TestCode:
    def test_with_language(self, emitter):
        b = CodeIR(language="python", text="print(1)")
        result = emitter._emit_block(b)
        assert result == "```python\nprint(1)\n```"

    def test_no_language(self, emitter):
        b = CodeIR(text="code")
        result = emitter._emit_block(b)
        assert result == "```\ncode\n```"


# ── BlockQuoteIR ───────────────────────────────────────────────────────


class TestCodeFenceLength:
    """audit5 G2-1: a fence must outgrow every backtick run in the content."""

    def test_triple_backtick_content_gets_longer_fence(self, emitter):
        b = CodeIR(language="python", text="x = 1\n```\ny = 2")
        out = emitter._emit_block(b)
        assert out == "````python\nx = 1\n```\ny = 2\n````"

    def test_plain_code_keeps_three_backticks(self, emitter):
        b = CodeIR(text="print(1)")
        assert emitter._emit_block(b) == "```\nprint(1)\n```"

    def test_quad_run_gets_five(self, emitter):
        b = CodeIR(text="a\n````\nb")
        out = emitter._emit_block(b)
        assert out == "`````\na\n````\nb\n`````"


class TestBlockQuote:
    def test_blockquote(self, emitter):
        b = BlockQuoteIR(blocks=[ParagraphIR(inlines=[TextIR(text="quoted")])])
        result = emitter._emit_block(b)
        assert result == "> quoted"

    def test_multiline(self, emitter):
        b = BlockQuoteIR(
            blocks=[
                ParagraphIR(inlines=[TextIR(text="line 1")]),
                ParagraphIR(inlines=[TextIR(text="line 2")]),
            ]
        )
        result = emitter._emit_block(b)
        lines = result.split("\n")
        assert lines[0] == "> line 1"
        assert "> line 2" in result


# ── RuleIR ─────────────────────────────────────────────────────────────


class TestRule:
    def test_rule(self, emitter):
        assert emitter._emit_block(RuleIR()) == "---"


# ── AlgorithmIR ────────────────────────────────────────────────────────


class TestAlgorithm:
    def test_algorithm(self, emitter):
        b = AlgorithmIR(caption=[TextIR(text="Algorithm 1: Sort")])
        result = emitter._emit_block(b)
        assert "**Algorithm 1: Sort**" in result

    def test_with_steps(self, emitter):
        b = AlgorithmIR(
            caption=[TextIR(text="Algo")],
            steps=[ParagraphIR(inlines=[TextIR(text="step 1")])],
        )
        result = emitter._emit_block(b)
        assert "step 1" in result


# ── RawBlockIR ─────────────────────────────────────────────────────────


class TestRawBlock:
    def test_raw_block(self, emitter):
        b = RawBlockIR(format="html", content="<div>x</div>")
        assert emitter._emit_block(b) == "<div>x</div>"


# ── Document-level emission ────────────────────────────────────────────


class TestDocumentEmission:
    def test_abstract_section(self, emitter):
        from arxiv2md_beta.ir import DocumentIR, PaperMetadata

        doc = DocumentIR(
            metadata=PaperMetadata(arxiv_id="test"),
            abstract=[ParagraphIR(inlines=[TextIR(text="abstract text")])],
            sections=[],
        )
        result = emitter.emit(doc)
        assert "## Abstract" in result
        assert "abstract text" in result

    def test_empty_document(self, emitter):
        from arxiv2md_beta.ir import DocumentIR, PaperMetadata

        doc = DocumentIR(metadata=PaperMetadata(arxiv_id="test"))
        result = emitter.emit(doc)
        assert result == "" or result is not None


def test_markdown_emitter_raises_on_unknown_block_type():
    """Regression: an unhandled IR block type must raise, not silently drop.

    Previously _emit_block returned "" for unknown types, causing silent data
    loss if a new BlockUnion member was added without an emitter branch.
    """
    from types import SimpleNamespace

    import pytest

    from arxiv2md_beta.exceptions import EmitterError
    from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

    bogus = SimpleNamespace(type="totally_unknown_block")
    with pytest.raises(EmitterError):
        MarkdownEmitter()._emit_block(bogus)


def test_markdown_emitter_raises_on_unknown_inline_type():
    """Regression: an unhandled IR inline type must raise, not silently drop."""
    from types import SimpleNamespace

    import pytest

    from arxiv2md_beta.exceptions import EmitterError
    from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

    bogus = SimpleNamespace(type="totally_unknown_inline")
    with pytest.raises(EmitterError):
        MarkdownEmitter()._emit_inline(bogus)


class TestTableAndCaptionRendering:
    """R2.4: cells stay on one line; multi-line captions keep '>' per line."""

    def test_cell_with_break_stays_one_line(self) -> None:
        cell = [TextIR(text="a"), BreakIR(), TextIR(text="b")]
        tbl = TableIR(headers=[[TextIR(text="H")]], rows=[[cell]])
        out = MarkdownEmitter()._emit_block(tbl)
        row_lines = [ln for ln in out.split("\n") if ln.startswith("|") and "---" not in ln]
        assert len(row_lines) == 2  # header + single row
        assert "<br>" in row_lines[1]

    def test_multiline_caption_gets_prefix_per_line(self) -> None:
        cap = [TextIR(text="Line one."), BreakIR(), TextIR(text="Line two.")]
        tbl = TableIR(headers=[[TextIR(text="H")]], rows=[], caption=cap)
        out = MarkdownEmitter()._emit_block(tbl)
        assert "> Line one." in out
        assert "> Line two." in out


class TestHeaderlessTable:
    """Headerless tables keep every data row.

    R-bug: first row was promoted to the header line and lost from the data.
    """

    def test_all_rows_preserved(self, emitter) -> None:
        b = TableIR(
            headers=[],
            rows=[
                [[TextIR(text="r1c1")], [TextIR(text="r1c2")]],
                [[TextIR(text="r2c1")], [TextIR(text="r2c2")]],
                [[TextIR(text="r3c1")], [TextIR(text="r3c2")]],
            ],
        )
        out = emitter._emit_block(b)
        data_lines = [ln for ln in out.split("\n") if ln.startswith("|") and "---" not in ln and ln.strip("| ")]
        assert len(data_lines) == 3
        assert "r1c1" in out and "r3c2" in out

    def test_blank_header_line_emitted(self, emitter) -> None:
        b = TableIR(headers=[], rows=[[[TextIR(text="x")]]])
        out = emitter._emit_block(b)
        lines = out.split("\n")
        sep_idx = next(i for i, ln in enumerate(lines) if "---" in ln)
        assert sep_idx == 1
        assert lines[0].strip("| ") == ""

    def test_ragged_rows_padded_to_max_cols(self, emitter) -> None:
        b = TableIR(
            headers=[],
            rows=[
                [[TextIR(text="a")], [TextIR(text="b")]],
                [[TextIR(text="c")]],
            ],
        )
        out = emitter._emit_block(b)
        row_lines = [ln for ln in out.split("\n") if ln.startswith("|") and "---" not in ln]
        assert all(ln.count("|") == 3 for ln in row_lines)  # 2 cols each


class TestFrontMatterEmission:
    """MarkdownEmitter must not silently drop doc.front_matter."""

    def test_front_matter_blocks_are_emitted(self) -> None:
        from arxiv2md_beta.ir import DocumentIR, PaperMetadata

        doc = DocumentIR(
            metadata=PaperMetadata(arxiv_id="t"),
            front_matter=[ParagraphIR(inlines=[TextIR(text="title-block figure")])],
            abstract=[ParagraphIR(inlines=[TextIR(text="summary")])],
        )
        out = MarkdownEmitter().emit(doc)
        assert "title-block figure" in out
        assert "## Abstract" in out
        assert out.index("title-block figure") < out.index("## Abstract")

    def test_empty_front_matter_adds_nothing(self) -> None:
        from arxiv2md_beta.ir import DocumentIR, PaperMetadata

        doc = DocumentIR(
            metadata=PaperMetadata(arxiv_id="t"),
            abstract=[ParagraphIR(inlines=[TextIR(text="summary")])],
        )
        out = MarkdownEmitter().emit(doc)
        assert out.strip().startswith("## Abstract")


class TestEquationTagDedup:
    r"""audit5 G1-2: an equation already carrying \tag must not get a second."""

    def test_existing_tag_not_duplicated(self, emitter):
        b = EquationIR(latex=r"x = 1 \tag{2.1}", equation_number="(7)")
        result = emitter._emit_block(b)
        assert result.count("\\tag{") == 1
        assert "\\tag{7}" in result
        assert "2.1" not in result

    def test_source_tag_preserved_without_extracted_number(self, emitter):
        b = EquationIR(latex=r"x = 1 \tag{2.1}")
        result = emitter._emit_block(b)
        assert "\\tag{2.1}" in result
        # Only one tag overall.
        assert result.count("\\tag{") == 1


class TestOrderedListStart:
    """audit5 G1-3: an ordered list's start number must survive to the marker."""

    def test_start_offset_numbering(self, emitter):
        lst = ListIR(
            ordered=True,
            start=3,
            items=[[ParagraphIR(inlines=[TextIR(text="a")])], [ParagraphIR(inlines=[TextIR(text="b")])]],
        )
        out = emitter._emit_list(lst)
        assert "3. a" in out
        assert "4. b" in out

    def test_default_start_unchanged(self, emitter):
        lst = ListIR(ordered=True, items=[[ParagraphIR(inlines=[TextIR(text="a")])]])
        out = emitter._emit_list(lst)
        assert "1. a" in out

    def test_wide_start_widens_marker(self, emitter):
        lst = ListIR(
            ordered=True,
            start=9,
            items=[[ParagraphIR(inlines=[TextIR(text="a")])], [ParagraphIR(inlines=[TextIR(text="b")])]],
        )
        out = emitter._emit_list(lst)
        assert "9. a" in out
        assert "10. b" in out


class TestHtmlAttrEscaping:
    """audit5 I-1, I-11, I-12: raw-HTML emission positions must be escaped."""

    def test_anchor_id_escaped(self):
        from arxiv2md_beta.ir import DocumentIR, PaperMetadata, SectionIR

        doc = DocumentIR(
            metadata=PaperMetadata(arxiv_id="t"),
            sections=[SectionIR(title="S", level=1, blocks=[], anchor='x"y<z')],
        )
        out = MarkdownEmitter().emit(doc)
        assert '<a id="x&quot;y&lt;z">' in out

    def test_multipanel_alt_not_double_escaped(self):
        fig = FigureIR(
            images=[
                ImageRefIR(src="./a.png", alt="path\\to\\thing"),
                ImageRefIR(src="./b.png", alt="b"),
            ],
            caption=[],
        )
        out = MarkdownEmitter()._emit_block(fig)
        assert 'alt="path\\to\\thing"' in out, "backslashes must display once, not \\\\"

    def test_grid_cell_markup_escaped(self):
        fig = FigureIR(
            images=[ImageRefIR(src="./a.png")],
            grid=[[[TextIR(text="a<b>c")]]],
            caption=[],
        )
        out = MarkdownEmitter()._emit_block(fig)
        assert "a&lt;b&gt;c" in out


class TestHeadingInsideListItem:
    """audit5 I-13: list-item headings stay block-level.

    A heading nested in a list item must not flatten into literal "# Foo"
    text on the item line.
    """

    def test_heading_keeps_marker(self, emitter):
        lst = ListIR(
            items=[
                [
                    ParagraphIR(inlines=[TextIR(text="intro")]),
                    HeadingIR(level=3, inlines=[TextIR(text="Details")]),
                ]
            ]
        )
        out = emitter._emit_block(lst)
        lines = out.split("\n")
        assert any(ln.strip().startswith("### Details") for ln in lines), out
        # flattened form: the heading text glued onto the item line
        assert "- intro ### Details" not in out


class TestLongLinkNotTornByWrap:
    """audit6 B12: a long link inside a list item must stay intact.

    _wrap_line hard-breaks over-wide tokens at the character level; a break
    landing inside ``(url)`` tore the Markdown link apart. Link-bearing items
    are emitted as one long line (same exemption math-bearing items have).
    """

    def test_long_link_in_list_item_not_broken(self, emitter):
        url = "https://example.com/" + "a" * 120
        label = "a very long label for the reference link"
        item = ParagraphIR(
            inlines=[
                TextIR(text="See "),
                # kind external so the emitter renders [label](url)
                __import__("arxiv2md_beta.ir.inlines", fromlist=["LinkIR"]).LinkIR(
                    kind="external", url=url, inlines=[TextIR(text=label)]
                ),
            ]
        )
        out = emitter._emit_list(ListIR(ordered=False, items=[[item]]))
        # One physical line; the link's parens must never be torn by a newline.
        lines = out.split("\n")
        assert len(lines) == 1
        assert f"]({url})" in lines[0]


def test_empty_table_with_caption_keeps_caption() -> None:
    """A caption-only table must not disappear (pandoc emits 0-row tables)."""
    from arxiv2md_beta.ir import TableIR, TextIR
    from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

    out = MarkdownEmitter()._emit_block(TableIR(caption=[TextIR(text="Table 1: Results")]))
    assert "Table 1: Results" in out


def test_algorithm_and_raw_block_are_block_level_in_list() -> None:
    from arxiv2md_beta.ir import AlgorithmIR, RawBlockIR
    from arxiv2md_beta.ir.emitters.markdown import _is_block_level_in_list

    assert _is_block_level_in_list(AlgorithmIR())
    assert _is_block_level_in_list(RawBlockIR(content="<div>x</div>"))
