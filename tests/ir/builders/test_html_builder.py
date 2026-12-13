"""Tests for HTMLBuilder: HTML → DocumentIR conversion."""

from __future__ import annotations

from pathlib import Path

import pytest

from arxiv2md_beta.ir.builders.html import HTMLBuilder, _normalize_math_latex
from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter
from arxiv2md_beta.ir.resolvers import ImageResolver
from arxiv2md_beta.ir.transforms.numbering import NumberingPass


@pytest.fixture
def builder() -> HTMLBuilder:
    return HTMLBuilder()


class TestNormalizeMathLatex:
    """Math macro normalization: ar5iv TeX-only macros -> renderer-safe LaTeX."""

    def test_mbox_becomes_text(self):
        assert _normalize_math_latex(r"\mbox{such that for all } e") == r"\text{such that for all } e"

    def test_mbox_argmin_keeps_subscript(self):
        assert (
            _normalize_math_latex(r"\beta(S):=\mbox{argmin}_{\beta\in\mathbb{R}^{p}} E")
            == r"\beta(S):=\text{argmin}_{\beta\in\mathbb{R}^{p}} E"
        )

    def test_perpendicular_independence_symbol(self):
        # Real ar5iv annotation carries '$' inside the box on both sides.
        assert _normalize_math_latex(r"X \mbox{${}\perp\mkern-11.0mu\perp{}$} Y") == r"X \perp \!\!\! \perp Y"

    def test_perpendicular_independence_symbol_without_dollar(self):
        # Same symbol after simplify_display_math already stripped the '$'.
        assert (
            _normalize_math_latex(r"\varepsilon^{e}\mbox{{}\perp\mkern-11.0mu\perp{}}X^{e}_{S}")
            == r"\varepsilon^{e}\perp \!\!\! \perp X^{e}_{S}"
        )

    def test_array_empty_position_brackets_stripped(self):
        # ar5iv serializes \begin{array} as '\begin{array}[] {cl}' (empty
        # optional position arg); KaTeX rejects the empty '[]'.
        assert (
            _normalize_math_latex(r"\left\{\begin{array}[] {cl}a&b\\c&d\end{array}\right.")
            == r"\left\{\begin{array}{cl}a&b\\c&d\end{array}\right."
        )

    def test_math_macro_split_out_of_text(self):
        # \alpha (and any $...$ math) must live in math mode, not inside
        # \text{...}; KaTeX rejects '\text{ level \alpha}'. The space before the
        # macro stays inside the text group ('...level }'), so words don't glue.
        assert (
            _normalize_math_latex(r"\emptyset&H_{0,S}\mbox{ can be rejected at level $\alpha$}")
            == r"\emptyset&H_{0,S}\text{ can be rejected at level }\alpha"
        )

    def test_nolinebreak_stripped(self):
        assert (
            _normalize_math_latex(r"P[H_{0,S}\text{ rejected}]\leq\nolinebreak\alpha")
            == r"P[H_{0,S}\text{ rejected}]\leq\alpha"
        )

    def test_real_s2e4_annotation(self):
        # The actual <annotation> from source.html line 771 (S2.E4).
        latex = (
            r"H_{0,\gamma,S}({\mathcal{E}}):\quad\gamma_{k}=0\text{ if }k\notin S"
            r"\;\;\text{ and }\;\;\left\{\begin{array}{l}\exists F_{\varepsilon}"
            r"\mbox{ such that for all }{e}\in{\mathcal{E}}\\"
            r"Y^{e}=X^{e}\gamma+\varepsilon^{e},\mbox{ where }\varepsilon^{e}"
            r"\mbox{${}\perp\mkern-11.0mu\perp{}$}X^{e}_{S}\mbox{ and }\varepsilon^{e}\sim F_{\varepsilon}."
            r"\end{array}\right."
        )
        out = _normalize_math_latex(latex)
        assert r"\mbox" not in out
        assert r"\mkern" not in out
        assert r"\perp \!\!\! \perp" in out
        assert r"\text{ such that for all }" in out
        assert r"\text{ and }" in out


class TestBasicConversion:
    def test_empty_html(self, builder):
        doc = builder.build("", arxiv_id="test")
        assert doc.metadata.arxiv_id == "test"
        assert doc.metadata.parser == "html"

    def test_title_extraction(self, builder):
        html = """
        <html><body>
        <article class="ltx_document">
        <h1 class="ltx_title_document">Paper Title</h1>
        </article>
        </body></html>"""
        doc = builder.build(html, arxiv_id="test")
        assert doc.metadata.title == "Paper Title"

    def test_abstract_extraction(self, builder):
        html = """
        <html><body>
        <article class="ltx_document">
        <div class="ltx_abstract"><p>Abstract text here.</p></div>
        </article>
        </body></html>"""
        doc = builder.build(html, arxiv_id="test")
        assert len(doc.abstract) > 0

    def test_section_extraction(self, builder):
        html = """
        <html><body>
        <article class="ltx_document">
        <section class="ltx_section">
        <h2 class="ltx_title_section">Introduction</h2>
        <p>Section content.</p>
        </section>
        <section class="ltx_section">
        <h2 class="ltx_title_section">Methods</h2>
        <p>Methods content.</p>
        </section>
        </article>
        </body></html>"""
        doc = builder.build(html, arxiv_id="test")
        assert len(doc.sections) == 2
        assert doc.sections[0].title == "Introduction"
        assert doc.sections[1].title == "Methods"


class TestInlineConversion:
    def test_emphasis(self, builder):
        html = """<p>Text with <em>italic</em> and <strong>bold</strong>.</p>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        # Should have inlines in the paragraph
        assert len(doc.sections) == 1
        assert len(doc.sections[0].blocks) == 1
        para = doc.sections[0].blocks[0]
        assert para.type == "paragraph"

    def test_italic_tags_become_italic(self, builder):
        """HTML em/i/ltx_font_italic must be represented as italic, not bold."""
        html = """
        <p><em>em text</em> and <i>i text</i> and
        <span class="ltx_text ltx_font_italic">class text</span>.</p>
        """
        doc = builder.build(
            f"""<article class='ltx_document'>
            <section class='ltx_section'><h2>T</h2>{html}</section>
            </article>""",
            arxiv_id="test",
        )
        para = doc.sections[0].blocks[0]
        emphases = [il for il in para.inlines if il.type == "emphasis"]
        assert len(emphases) == 3
        for il in emphases:
            assert il.style == "italic"

    def test_link(self, builder):
        html = """<p>Visit <a href="https://example.com">example</a>.</p>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        para = doc.sections[0].blocks[0]
        links = [il for il in para.inlines if hasattr(il, "type") and il.type == "link"]
        assert len(links) == 1
        assert links[0].url == "https://example.com"

    def test_superscript_subscript(self, builder):
        html = """<p>Text<sup>1</sup> and H<sub>2</sub>O.</p>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        para = doc.sections[0].blocks[0]
        types = [il.type for il in para.inlines if hasattr(il, "type")]
        assert "superscript" in types
        assert "subscript" in types


class TestBlockConversion:
    def test_figure(self, builder):
        html = """
        <figure class="ltx_figure">
        <img src="./fig1.png" alt="Figure 1" />
        <figcaption>Figure 1: Overview</figcaption>
        </figure>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        figures = [b for b in doc.sections[0].blocks if b.type == "figure"]
        assert len(figures) == 1
        assert figures[0].figure_id == "figure-1"
        assert len(figures[0].images) == 1

    def test_table_grid_figure(self, builder):
        # ar5iv multi-row panel figures carry their grid as an inner <table>;
        # the builder must keep the rows/columns instead of flattening panels.
        cell = '<td><img src="{s}" alt="Refer to caption" /></td>'
        html = f"""
        <figure class="ltx_figure">
        <table>
        <tr><td></td><td>gt</td><td>x-pred</td></tr>
        <tr><td>D=2</td>{cell.format(s="./a.png")}{cell.format(s="./b.png")}</tr>
        <tr><td>D=8</td>{cell.format(s="./c.png")}{cell.format(s="./d.png")}</tr>
        </table>
        <figcaption>Figure 2: Panels</figcaption>
        </figure>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        figures = [b for b in doc.sections[0].blocks if b.type == "figure"]
        assert len(figures) == 1
        fig = figures[0]
        assert fig.grid is not None
        assert len(fig.grid) == 3
        assert [len(r) for r in fig.grid] == [3, 3, 3]
        # row labels / headers preserved as text cells, panels as image cells
        assert fig.grid[0][1][0].text == "gt"
        assert fig.grid[1][0][0].text == "D=2"
        assert fig.grid[1][1][0].type == "image_ref"
        # flat list still populated for downstream consumers
        assert len(fig.images) == 4

    def test_flat_multi_figure_no_grid(self, builder):
        # Plain multi-panel figure without an inner table stays a flat strip.
        html = """
        <figure class="ltx_figure">
        <img src="./a.png" alt="Refer to caption" />
        <img src="./b.png" alt="Refer to caption" />
        <figcaption>Figure 5: Panels</figcaption>
        </figure>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        figures = [b for b in doc.sections[0].blocks if b.type == "figure"]
        assert len(figures) == 1
        assert figures[0].grid is None
        assert len(figures[0].images) == 2

    def test_table(self, builder):
        html = """
        <table>
        <tr><th>A</th><th>B</th></tr>
        <tr><td>1</td><td>2</td></tr>
        </table>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        tables = [b for b in doc.sections[0].blocks if b.type == "table"]
        assert len(tables) == 1

    def test_ltx_table_figure_keeps_figcaption(self, builder):
        # ar5iv wraps data tables in <figure class="ltx_table"> and puts the
        # caption in a figure-level <figcaption> — it must reach TableIR
        # (caption + table_id + element-id label), not be dropped.
        html = """
        <figure class="ltx_table" id="S3.T1">
        <table>
        <tr><th>A</th><th>B</th></tr>
        <tr><td>1</td><td>2</td></tr>
        </table>
        <figcaption>Table 1: Comparison of methods</figcaption>
        </figure>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        tables = [b for b in doc.sections[0].blocks if b.type == "table"]
        assert len(tables) == 1
        table = tables[0]
        assert table.table_id == "table-1"
        assert table.label == "S3.T1"
        caption_text = " ".join(getattr(inline, "text", "") for inline in table.caption)
        assert "Comparison of methods" in caption_text

    def test_inner_table_caption_still_wins(self, builder):
        # When both <table><caption> and figure figcaption exist, the
        # table-level caption takes precedence.
        html = """
        <figure class="ltx_table" id="S9.T9">
        <table>
        <caption>Table 2: Inner caption</caption>
        <tr><th>A</th></tr>
        <tr><td>1</td></tr>
        </table>
        <figcaption>Table 1: Outer caption</figcaption>
        </figure>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        table = next(b for b in doc.sections[0].blocks if b.type == "table")
        assert table.table_id == "table-2"
        caption_text = " ".join(getattr(inline, "text", "") for inline in table.caption)
        assert "Inner caption" in caption_text

    def test_list(self, builder):
        html = """
        <ul>
        <li>Item 1</li>
        <li>Item 2</li>
        </ul>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        lists = [b for b in doc.sections[0].blocks if b.type == "list"]
        assert len(lists) == 1
        assert len(lists[0].items) == 2

    def test_blockquote(self, builder):
        html = """<blockquote><p>Some quote</p></blockquote>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        quotes = [b for b in doc.sections[0].blocks if b.type == "blockquote"]
        assert len(quotes) == 1

    def test_code(self, builder):
        html = """<pre><code class="language-python">print(1)</code></pre>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        codes = [b for b in doc.sections[0].blocks if b.type == "code"]
        assert len(codes) == 1
        assert codes[0].text == "print(1)"
        assert codes[0].language == "python"

    def test_ltx_listing_base64(self, builder):
        """ar5iv ``div.ltx_listing`` with embedded data URL becomes a fenced code block."""
        import base64

        payload = "pip install causal-learn"
        b64 = base64.b64encode(payload.encode()).decode()
        listing_line = '\n        <div class="ltx_listingline"><span class="ltx_tag ltx_tag_listingline">1</span><span>pip</span><span> </span><span>install</span><span> </span><span>causal</span><span>-</span><span>learn</span></div>'  # noqa: E501
        html = f"""
        <div class="ltx_listing ltx_lst_language_Python ltx_lst_numbers_left ltx_lstlisting ltx_listing">
        <div class="ltx_listing_data"><a href="data:text/plain;base64,{b64}" download="">⬇</a></div>{listing_line}
        </div>
        """
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        codes = [b for b in doc.sections[0].blocks if b.type == "code"]
        assert len(codes) == 1
        assert codes[0].text == payload
        # Shell commands mis-labelled as Python are reclassified.
        assert codes[0].language == "bash"

    def test_ltx_listing_lines_fallback(self, builder):
        """When no data URL is present, listing lines are joined into a code block."""
        line1 = '\n        <div class="ltx_listingline"><span class="ltx_tag ltx_tag_listingline">1</span><span>cg</span><span> </span><span>=</span><span> </span><span>pc</span><span>(</span><span>data</span><span>)</span></div>'  # noqa: E501
        line2 = '\n        <div class="ltx_listingline"><span class="ltx_tag ltx_tag_listingline">2</span><span>cg</span><span>.</span><span>draw</span><span>()</span></div>'  # noqa: E501
        html = f"""
        <div class="ltx_listing ltx_lst_language_Python">{line1}{line2}
        </div>
        """
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        codes = [b for b in doc.sections[0].blocks if b.type == "code"]
        assert len(codes) == 1
        assert codes[0].text == "cg = pc(data)\ncg.draw()"
        # Valid Python syntax keeps the declared Python label.
        assert codes[0].language == "python"


class TestAuthorAffiliationParsing:
    """Author and affiliation extraction from arXiv HTML."""

    def test_structured_author_blocks(self, builder):
        """ltx_creator / ltx_role_author with ltx_personname + affiliation."""
        html = """
        <article class="ltx_document">
        <h1 class="ltx_title_document">Test</h1>
        <div class="ltx_authors">
            <span class="ltx_creator ltx_role_author">
                <span class="ltx_personname">Jamie Simon</span>
                <span class="ltx_author_notes">
                    <span class="ltx_text ltx_font_italic">UC Berkeley and Imbue</span>
                </span>
            </span>
            <span class="ltx_creator ltx_role_author">
                <span class="ltx_personname">Daniel Kunin</span>
                <span class="ltx_author_notes">
                    <span class="ltx_text ltx_font_italic">UC Berkeley</span>
                </span>
            </span>
            <span class="ltx_creator ltx_role_author">
                <span class="ltx_personname">Alexander Atanasov</span>
                <span class="ltx_author_notes">
                    <span class="ltx_text ltx_font_italic">Harvard University</span>
                </span>
            </span>
        </div>
        <section class="ltx_section"><h2>Intro</h2><p>Hello.</p></section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        authors = doc.metadata.authors
        assert len(authors) == 3
        assert authors[0].name == "Jamie Simon"
        assert authors[0].affiliations == ["UC Berkeley and Imbue"]
        assert authors[1].name == "Daniel Kunin"
        assert authors[1].affiliations == ["UC Berkeley"]
        assert authors[2].name == "Alexander Atanasov"
        assert authors[2].affiliations == ["Harvard University"]

    def test_sequential_bold_author_spans(self, builder):
        """Flat sequential spans: bold = name, following = affiliation."""
        html = """
        <article class="ltx_document">
        <h1 class="ltx_title_document">Test</h1>
        <div class="ltx_authors">
            <span class="ltx_text ltx_font_bold">Jamie Simon</span>
            <sup>*</sup>
            <span class="ltx_text">UC Berkeley and Imbue</span>
            <span class="ltx_text ltx_font_bold">Daniel Kunin</span>
            <span class="ltx_text">UC Berkeley</span>
            <span class="ltx_text ltx_font_bold">Alexander Atanasov</span>
            <span class="ltx_text">Harvard University</span>
        </div>
        <section class="ltx_section"><h2>Intro</h2><p>Hello.</p></section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        authors = doc.metadata.authors
        assert len(authors) == 3
        assert authors[0].name == "Jamie Simon"
        assert authors[0].affiliations == ["UC Berkeley and Imbue"]
        assert authors[1].name == "Daniel Kunin"
        assert authors[1].affiliations == ["UC Berkeley"]
        assert authors[2].name == "Alexander Atanasov"
        assert authors[2].affiliations == ["Harvard University"]

    def test_ltx_author_personname_only(self, builder):
        """Simple ltx_author / ltx_personname without explicit affiliations."""
        html = """
        <article class="ltx_document">
        <h1 class="ltx_title_document">Test</h1>
        <div class="ltx_authors">
            <span class="ltx_author">
                <span class="ltx_personname">John Doe</span>
            </span>
            <span class="ltx_author">
                <span class="ltx_personname">Jane Smith</span>
            </span>
        </div>
        <section class="ltx_section"><h2>Intro</h2><p>Hello.</p></section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        authors = doc.metadata.authors
        assert len(authors) == 2
        assert authors[0].name == "John Doe"
        assert authors[0].affiliations == []
        assert authors[1].name == "Jane Smith"
        assert authors[1].affiliations == []

    def test_author_names_property(self, builder):
        """PaperMetadata.author_names returns plain name strings."""
        html = """
        <article class="ltx_document">
        <div class="ltx_authors">
            <span class="ltx_creator ltx_role_author">
                <span class="ltx_personname">Alice Foo</span>
                <span class="ltx_author_notes">
                    <span class="ltx_text">MIT</span>
                </span>
            </span>
            <span class="ltx_creator ltx_role_author">
                <span class="ltx_personname">Bob Bar</span>
            </span>
        </div>
        <section class="ltx_section"><h2>Intro</h2><p>Hello.</p></section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        assert doc.metadata.author_names == ["Alice Foo", "Bob Bar"]


class TestEmptySectionRemoval:
    """Leaf sections with no blocks should be dropped."""

    def test_blank_titled_sections_are_removed(self, builder):
        """Headings like Lemma/Proof that carry no content must not appear alone."""
        html = """
        <article class="ltx_document">
        <section class="ltx_section">
            <h2 class="ltx_title_section">Results</h2>
            <p>Some introductory text.</p>
            <div class="ltx_theorem">
                <h6 class="ltx_title ltx_runin ltx_title_theorem">Lemma 3.1 .</h6>
            </div>
            <div class="ltx_proof">
                <h6 class="ltx_title ltx_runin ltx_title_proof">Proof.</h6>
            </div>
            <div class="ltx_theorem">
                <h6 class="ltx_title ltx_runin ltx_title_theorem">Theorem 3.2 .</h6>
                <p>Statement of the theorem.</p>
            </div>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        # Only the parent "Results" section should survive; empty theorem/proof
        # sections are removed, while a theorem that has content is kept.
        assert len(doc.sections) == 1
        assert doc.sections[0].title == "Results"


class TestRoundTrip:
    """HTML → DocumentIR → Markdown produces valid output."""

    def test_roundtrip(self, builder):
        from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

        html = """
        <article class="ltx_document">
        <h1 class="ltx_title_document">Test</h1>
        <div class="ltx_abstract"><p>Abstract.</p></div>
        <section class="ltx_section">
        <h2 class="ltx_title_section">Section 1</h2>
        <p>Content with <em>emphasis</em>.</p>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        emitter = MarkdownEmitter()
        md = emitter.emit(doc)

        assert "Abstract" in md
        assert "Section 1" in md
        # Italic emphasis flattens to plain text; no '*' or '**' delimiters.
        assert "emphasis" in md
        assert "*emphasis*" not in md
        assert "**emphasis**" not in md


class TestBreakHandling:
    """Line breaks must not leak as raw HTML."""

    def test_block_level_br_is_dropped(self, builder):
        """A ``<br>`` at block level should be ignored, not emitted as raw HTML."""
        html = """
        <article class="ltx_document">
        <section class="ltx_section"><h2>T</h2>
        <p>First.</p>
        <br class="ltx_break"/>
        <p>Second.</p>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        md = MarkdownEmitter().emit(doc)
        assert "<br" not in md
        assert "First." in md
        assert "Second." in md

    def test_inline_br_becomes_line_break(self, builder):
        """A ``<br>`` inside a paragraph becomes a newline."""
        html = """
        <article class="ltx_document">
        <section class="ltx_section"><h2>T</h2>
        <p>First.<br/>Second.</p>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        para = doc.sections[0].blocks[0]
        assert any(il.type == "break" for il in para.inlines)


class TestListingLanguage:
    """Code listing language should be validated against content."""

    def test_shell_command_not_marked_python(self, builder):
        """A ``pip install`` listing labelled Python should become bash/text."""
        import base64

        payload = "pip install causal-learn"
        b64 = base64.b64encode(payload.encode()).decode()
        html = f"""
        <div class="ltx_listing ltx_lst_language_Python">
        <div class="ltx_listing_data"><a href="data:text/plain;base64,{b64}" download="">⬇</a></div>
        </div>
        """
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        code = [b for b in doc.sections[0].blocks if b.type == "code"][0]
        assert code.language != "python"

    def test_valid_python_keeps_python_label(self, builder):
        """Valid Python syntax keeps the Python language label."""
        import base64

        payload = "x = 1\nprint(x)"
        b64 = base64.b64encode(payload.encode()).decode()
        html = f"""
        <div class="ltx_listing ltx_lst_language_Python">
        <div class="ltx_listing_data"><a href="data:text/plain;base64,{b64}" download="">⬇</a></div>
        </div>
        """
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        code = [b for b in doc.sections[0].blocks if b.type == "code"][0]
        assert code.language == "python"


class TestMathDisplay:
    """Display vs inline math detection."""

    def test_inline_math_is_inline(self, builder):
        html = """
        <article class="ltx_document">
        <section class="ltx_section"><h2>T</h2>
        <p>Let <math alttext="x" display="inline"><annotation encoding="application/x-tex">x</annotation></math> be.</p>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        para = doc.sections[0].blocks[0]
        math = [il for il in para.inlines if il.type == "math"][0]
        assert not math.display

    def test_block_math_is_display(self, builder):
        math_line = '\n        <p><math alttext="E=mc^2" display="block"><annotation encoding="application/x-tex">E=mc^2</annotation></math></p>'  # noqa: E501
        html = f"""
        <article class="ltx_document">
        <section class="ltx_section"><h2>T</h2>{math_line}
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        blocks = doc.sections[0].blocks
        assert len(blocks) == 1
        assert blocks[0].type == "equation"
        assert blocks[0].latex == "E=mc^2"


class TestAr5ivMarkup:
    """ar5iv-specific HTML structures must not leak as raw HTML."""

    def test_ltx_p_paragraph_with_inline_math(self, builder):
        """<span class="ltx_p"> containing <math> becomes a single paragraph."""
        html = """
        <article class="ltx_document">
        <section class="ltx_section"><h2>T</h2>
        <span class="ltx_p">
          For each set
          <math alttext="S\\subseteq\\{1\\ldots,p\\}" display="inline">
            <annotation encoding="application/x-tex">S\\subseteq\\{1,\\ldots,p\\}</annotation>
          </math>
          , test whether
          <math alttext="H_{0,S}({\\mathcal{E}})" display="inline">
            <annotation encoding="application/x-tex">H_{0,S}({\\mathcal{E}})</annotation>
          </math>
          .
        </span>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        blocks = doc.sections[0].blocks
        assert len(blocks) == 1
        assert blocks[0].type == "paragraph"
        math = [il for il in blocks[0].inlines if il.type == "math"]
        assert len(math) == 2
        assert math[0].latex == "S\\subseteq\\{1,\\ldots,p\\}"

    def test_ltx_enumerate_becomes_ordered_list(self, builder):
        """<span class="ltx_enumerate"> becomes a Markdown ordered list."""
        html = """
        <article class="ltx_document">
        <section class="ltx_section"><h2>T</h2>
        <span class="ltx_enumerate">
          <span class="ltx_item">
            <span class="ltx_tag ltx_tag_item">1)</span>
            <span class="ltx_para">
              <span class="ltx_p">First item.</span>
            </span>
          </span>
          <span class="ltx_item">
            <span class="ltx_tag ltx_tag_item">2)</span>
            <span class="ltx_para">
              <span class="ltx_p">Second item with <math display="inline">
                <annotation encoding="application/x-tex">x</annotation>
              </math>.</span>
            </span>
          </span>
        </span>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        lists = [b for b in doc.sections[0].blocks if b.type == "list"]
        assert len(lists) == 1
        lst = lists[0]
        assert lst.ordered
        assert len(lst.items) == 2

    def test_inline_equation_table_becomes_math(self, builder):
        """<table class="ltx_equation"> inside a paragraph becomes math, not raw HTML."""
        html = """
        <article class="ltx_document">
        <section class="ltx_section"><h2>T</h2>
        <span class="ltx_p">
          Some text
          <table class="ltx_equation ltx_eqn_table" id="E1">
            <tbody><tr>
              <td>
                <math display="block" alttext="E=mc^2">
                  <annotation encoding="application/x-tex">E=mc^2</annotation>
                </math>
              </td>
            </tr></tbody>
          </table>
          more text.
        </span>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        blocks = doc.sections[0].blocks
        assert len(blocks) == 3
        assert blocks[0].type == "paragraph"
        assert blocks[1].type == "equation"
        assert blocks[1].latex == "E=mc^2"
        assert blocks[2].type == "paragraph"
        assert not any(il.type == "raw_inline" and "<table" in getattr(il, "content", "") for il in blocks[0].inlines)

    def test_math_latex_newlines_are_normalized(self, builder):
        """Literal newlines inside math LaTeX are collapsed to spaces."""
        latex = "\n            \\mbox{for all } e \\in E: \\quad X^e \\mbox{ has an arbitrary\n          distribution and } Y^e = \\varepsilon^e"  # noqa: E501
        html = f"""
        <article class="ltx_document">
        <section class="ltx_section"><h2>T</h2>
        <p><math display="block">
          <annotation encoding="application/x-tex">{latex}
          </annotation>
        </math></p>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        eq = doc.sections[0].blocks[0]
        assert eq.type == "equation"
        assert "\n" not in eq.latex


class TestSvgFigures:
    """Inline <svg> figures: builder collects assets, no file I/O (R1.2)."""

    SVG_BODY = """
    <figure class="ltx_figure">
      <svg width="100" height="50"><path d="M0 0"/></svg>
      <figcaption>Figure 1: An inline SVG plot.</figcaption>
    </figure>"""
    SVG_HTML = f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{SVG_BODY}</section></article>"

    def test_svg_figure_collected_as_asset_without_io(self) -> None:
        from arxiv2md_beta.ir.assets import SvgAsset

        doc = HTMLBuilder(images_subdir="imgs").build(self.SVG_HTML, arxiv_id="1234.5678")
        svgs = [a for a in doc.assets if isinstance(a, SvgAsset)]
        assert len(svgs) == 1
        assert svgs[0].path == "imgs/svg-figure-1.svg"
        assert "<svg" in (svgs[0].content or "")
        # The figure block itself survives (previously dropped without svg_output_dir).
        fig = doc.sections[0].blocks[0]
        assert fig.type == "figure"
        assert fig.images[0].src == "imgs/svg-figure-1.svg"

    def test_persist_inline_svgs_rasterizes_to_png(self, tmp_path) -> None:
        pytest.importorskip("cairosvg")
        from arxiv2md_beta.ingestion.finalize.finalize import persist_inline_svgs

        doc = HTMLBuilder(images_subdir="images").build(self.SVG_HTML, arxiv_id="1234.5678")
        written = persist_inline_svgs(doc, tmp_path)
        assert written == 1
        # cairosvg converts to PNG and the figure's src is repointed
        out = tmp_path / "images" / "svg-figure-1.png"
        assert out.is_file() and out.stat().st_size > 0
        assert not (tmp_path / "images" / "svg-figure-1.svg").exists()
        fig = doc.sections[0].blocks[0]
        assert fig.images[0].src == "images/svg-figure-1.png"

    def test_persist_inline_svgs_falls_back_to_svg(self, tmp_path, monkeypatch) -> None:
        import arxiv2md_beta.ingestion.finalize.finalize as ir_finalize

        monkeypatch.setattr(ir_finalize, "_rasterize_svg", lambda *a, **k: False)
        doc = HTMLBuilder(images_subdir="images").build(self.SVG_HTML, arxiv_id="1234.5678")
        written = ir_finalize.persist_inline_svgs(doc, tmp_path)
        assert written == 1
        out = tmp_path / "images" / "svg-figure-1.svg"
        assert out.is_file()
        assert "<svg" in out.read_text(encoding="utf-8")
        fig = doc.sections[0].blocks[0]
        assert fig.images[0].src == "images/svg-figure-1.svg"

    def test_persist_inline_svgs_repoints_front_matter_figure(self, tmp_path, monkeypatch) -> None:
        """A teaser SVG before the abstract must be repointed too (2611.22299v1).

        The old sweep visited only ``doc.sections``/``FigureIR``; the raster PNG
        was written while the Markdown kept pointing at the missing ``.svg``.
        """
        import arxiv2md_beta.ingestion.finalize.finalize as ir_finalize
        from arxiv2md_beta.ir.blocks import FigureIR

        monkeypatch.setattr(ir_finalize, "_rasterize_svg", lambda *a, **k: True)
        html = (
            "<article class='ltx_document'>"
            "<div class='ltx_abstract'><p>Abstract text.</p></div>"
            "<figure class='ltx_figure'><svg width='100' height='50'><path d='M0 0'/></svg>"
            "<figcaption>Figure 1: Teaser.</figcaption></figure>"
            "<section class='ltx_section'><h2>Body</h2><p>Text.</p></section>"
            "</article>"
        )
        doc = HTMLBuilder(images_subdir="images").build(html, arxiv_id="1234.5678")
        figs = [b for b in doc.front_matter if isinstance(b, FigureIR)]
        assert len(figs) == 1
        assert figs[0].images[0].src == "images/svg-figure-1.svg"

        assert ir_finalize.persist_inline_svgs(doc, tmp_path) == 1
        assert figs[0].images[0].src == "images/svg-figure-1.png"


class TestObjectFigure:
    r"""Vector figures arrive as ``<object data=...>``, not ``<img>``.

    LaTeXML renders ``\includegraphics`` of a vector graphic as
    ``<object type="image/svg+xml" data="...">``. Collecting only img/svg
    dropped the whole figure — caption included (e.g. arXiv 2601.18734
    Figure 1 ``opsd.svg``).
    """

    OBJ_BODY = """
    <figure class="ltx_figure" id="S1.F1">
      <object type="image/svg+xml" data="2601.18734v3/opsd.svg" width="476" height="131"></object>
      <figcaption>Figure 1: Overview of OPSD.</figcaption>
    </figure>"""
    OBJ_HTML = f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{OBJ_BODY}</section></article>"

    def test_object_figure_kept_and_resolved_by_stem(self) -> None:
        resolver = ImageResolver(stem_map={"opsd": Path("images/opsd.png")})
        doc = HTMLBuilder(image_resolver=resolver, images_subdir="images").build(self.OBJ_HTML, arxiv_id="2601.18734")
        fig = doc.sections[0].blocks[0]
        assert fig.type == "figure"
        assert [img.src for img in fig.images] == ["images/opsd.png"]

    def test_object_nested_img_fallback_not_duplicated(self) -> None:
        # LaTeXML sometimes nests an <img> fallback inside the <object>;
        # both point at the same graphic and must not be collected twice.
        html = self.OBJ_HTML.replace("</object>", '<img src="fallback.png" /></object>')
        doc = HTMLBuilder(images_subdir="images").build(html, arxiv_id="2601.18734")
        fig = doc.sections[0].blocks[0]
        assert [img.src for img in fig.images] == ["2601.18734v3/opsd.svg"]

    def test_inline_object_becomes_image_ref(self) -> None:
        html = (
            "<article class='ltx_document'><section class='ltx_section'><h2>T</h2>"
            "<p>See <object data='x/fig.svg'></object> below.</p></section></article>"
        )
        doc = HTMLBuilder(images_subdir="images").build(html, arxiv_id="test")
        para = doc.sections[0].blocks[0]
        types = [getattr(il, "type", "") for il in para.inlines]
        assert "image_ref" in types


class TestInternalFragmentLinks:
    """audit5 C1: internal links keep the raw arXiv fragment; NumberingPass repoints.

    LaTeXML element ids are section-local ("S2.F1" = 1st figure of §2) while
    caption numbers are global ("Figure 2"). The builder must not guess a
    global counter: a `#S2.F1` reference used to become `figure-1` and pointed
    at the *wrong* figure whenever §1 had figures of its own.
    """

    TWO_FIGURES_HTML = """
    <article class='ltx_document'>
    <section class='ltx_section' id='S1'><h2>One</h2>
    <figure class="ltx_figure" id="S1.F1">
      <img src="./a.png" alt="Refer to caption" />
      <figcaption>Figure 1: First</figcaption>
    </figure>
    </section>
    <section class='ltx_section' id='S2'><h2>Two</h2>
    <figure class="ltx_figure" id="S2.F1">
      <img src="./b.png" alt="Refer to caption" />
      <figcaption>Figure 2: Second</figcaption>
    </figure>
    <p>See <a class="ltx_ref" href="#S2.F1">Figure 2</a> and <a class="ltx_ref" href="#S1.F1">Figure 1</a>.</p>
    </section>
    </article>"""

    def _links_after_pipeline(self, builder):
        doc = builder.build(self.TWO_FIGURES_HTML, arxiv_id="test")
        doc = NumberingPass().run(doc)
        para = doc.sections[1].blocks[1]
        return [il for il in para.inlines if getattr(il, "type", "") == "link"]

    def test_builder_keeps_raw_fragment(self, builder):
        doc = builder.build(self.TWO_FIGURES_HTML, arxiv_id="test")
        para = doc.sections[1].blocks[1]
        links = [il for il in para.inlines if getattr(il, "type", "") == "link"]
        assert [link.target_id for link in links] == ["S2.F1", "S1.F1"]

    def test_numbering_repoints_to_correct_global_figure(self, builder):
        # S2.F1 is the *second* global figure; the old build-time guess
        # mapped it to figure-1 (§1's figure) and the label repoint could
        # never fire because the raw fragment was already overwritten.
        links = self._links_after_pipeline(builder)
        assert [link.target_id for link in links] == ["figure-2", "figure-1"]

    def test_algorithm_link_repoints_via_label(self, builder):
        html = """
        <article class='ltx_document'>
        <section class='ltx_section' id='S1'><h2>One</h2>
        <figure class="ltx_float_algorithm" id="alg1">
          <span class="ltx_caption">Algorithm 1: Do things</span>
        </figure>
        <p>Alg <a class="ltx_ref" href="#alg1">1</a>.</p>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        doc = NumberingPass().run(doc)
        para = doc.sections[0].blocks[1]
        link = next(il for il in para.inlines if getattr(il, "type", "") == "link")
        assert link.target_id == "algorithm-1"


class TestAlgorithmSteps:
    """audit5 C2: algorithm floats must keep their pseudocode body.

    The ltx_float_algorithm branch used to return AlgorithmIR(caption=...) and
    never populated `steps` (no assignment point anywhere in the codebase), so
    every algorithm's pseudocode silently vanished — only the caption line was
    emitted.
    """

    ALGO_HTML = """
    <article class='ltx_document'>
    <section class='ltx_section'><h2>T</h2>
    <figure class="ltx_float_algorithm" id="alg1">
    <div class="ltx_body">
    <div class="ltx_listing">
    <div class="ltx_listingline">
    <span class="ltx_tag ltx_tag_listingline">1</span>Input: graph G</div>
    <div class="ltx_listingline">
    <span class="ltx_tag ltx_tag_listingline">2</span>for v in V do</div>
    </div>
    </div>
    <figcaption>Algorithm 1: Reachability</figcaption>
    </figure>
    </section>
    </article>"""

    def test_steps_populated_from_listing(self, builder):
        doc = builder.build(self.ALGO_HTML, arxiv_id="test")
        alg = doc.sections[0].blocks[0]
        assert alg.type == "algorithm"
        # Listing lines become a single bullet list: one item per line, and
        # lines after an opener ("for v in V do") nested one level deeper.
        assert [s.type for s in alg.steps] == ["list"]
        items = alg.steps[0].items
        assert len(items) == 2
        assert items[0][0].inlines[0].text == "Input: graph G"
        assert items[1][0].inlines[0].text == "for v in V do"
        assert items[1][0].type == "paragraph"

    def test_pseudocode_reaches_markdown_output(self, builder):
        doc = builder.build(self.ALGO_HTML, arxiv_id="test")
        out = MarkdownEmitter().emit(doc)
        assert "for v in V do" in out

    def test_degenerate_single_row_with_error_markers(self):
        # LaTeXML sometimes collapses the whole body into ONE ltx_listingline
        # with algorithmic keywords left as ltx_ERROR undefined markers
        # (e.g. arXiv 2601.18734): "\StateLet ... \Whilenot converged".
        # Each marker must start a new step; \State itself is a pure break.
        figcaption = (
            '<figcaption class="ltx_caption"><span class="ltx_tag ltx_tag_float">'
            '<span class="ltx_text ltx_font_bold">Algorithm 1</span> </span> Demo</figcaption>'
        )
        line = (
            '<span class="ltx_tag ltx_tag_listingline">0:</span>\n'
            '<span class="ltx_ERROR undefined">\\State</span>Let '
            '<math alttext="p_{\\theta}" display="inline">'
            '<annotation encoding="application/x-tex">p_{\\theta}</annotation></math> be the model\n'
            '<span class="ltx_ERROR undefined">\\While</span>not converged\n'
            '<span class="ltx_ERROR undefined">\\EndWhile</span>'
        )
        html = f"""
        <article class='ltx_document'>
        <section class='ltx_section'><h2>T</h2>
        <figure class="ltx_float_algorithm" id="alg1">
        {figcaption}
        <div class="ltx_listing">
        <div class="ltx_listingline">
        {line}
        </div>
        </div>
        </figure>
        </section>
        </article>"""
        doc = HTMLBuilder(images_subdir="images").build(html, arxiv_id="test")
        alg = doc.sections[0].blocks[0]
        assert alg.type == "algorithm"
        out = MarkdownEmitter().emit(doc)
        assert "Let" in out and "be the model" in out
        assert "- while not converged" in out
        assert "- end while" in out
        # the "Let ..." line stays at top level; "while" opens the nested level
        assert "- Let " in out
        # no raw "\State"/"\While" leakage
        assert "\\State" not in out and "\\While" not in out

    def test_display_math_fence_starts_own_line(self):
        # A display equation at the end of a pseudocode line must not emit
        # "text: $$" — the opening fence has to start a fresh line or the
        # rest of the paragraph fails to render as Markdown.
        math = (
            '<math alttext="\\mathcal{L}=0" display="block">'
            '<annotation encoding="application/x-tex">\\mathcal{L}=0</annotation></math>'
        )
        html = f"""
        <article class='ltx_document'>
        <section class='ltx_section'><h2>T</h2>
        <figure class="ltx_float_algorithm" id="alg1">
        <figcaption>Demo</figcaption>
        <div class="ltx_listing">
        <div class="ltx_listingline">
        <span class="ltx_ERROR undefined">\\State</span>Compute the loss
        {math}
        <span class="ltx_ERROR undefined">\\EndWhile</span>
        </div>
        </div>
        </figure>
        </section>
        </article>"""
        doc = HTMLBuilder(images_subdir="images").build(html, arxiv_id="test")
        out = MarkdownEmitter().emit(doc)
        # the fence opens on a fresh, item-indented line, not glued to the text
        assert ": $$" not in out
        assert "Compute the loss\n  $$\n" in out

    def test_caption_tag_span_not_double_bold(self, builder):
        # The "Algorithm 1" tag is a structural label; its bold styling must
        # not nest with the emitter's caption bold (****Algorithm 1** ...**).
        doc = builder.build(self.ALGO_HTML, arxiv_id="test")
        alg = doc.sections[0].blocks[0]
        assert all(il.type == "text" for il in alg.caption)
        out = MarkdownEmitter().emit(doc)
        assert "****" not in out

    def test_paragraph_body_fallback(self, builder):
        # ar5iv sometimes renders algorithm bodies as plain ltx_p paragraphs.
        html = """
        <article class='ltx_document'>
        <section class='ltx_section'><h2>T</h2>
        <figure class="ltx_float_algorithm">
        <p>Require: sorted array A</p>
        <figcaption>Algorithm 2: Binary search</figcaption>
        </figure>
        </section>
        </article>"""
        doc = builder.build(html, arxiv_id="test")
        alg = doc.sections[0].blocks[0]
        assert alg.type == "algorithm"
        assert any(getattr(s, "type", "") == "paragraph" for s in alg.steps)


class TestOrderedListStart:
    """audit5 G1-3: <ol start="N"> keeps its start number and ordered flag."""

    def test_ol_start_attribute_kept(self, builder):
        html = """<article class='ltx_document'><section class='ltx_section'><h2>T</h2>
        <ol start="3"><li>third</li><li>fourth</li></ol>
        </section></article>"""
        doc = builder.build(html, arxiv_id="test")
        lst = doc.sections[0].blocks[0]
        assert lst.type == "list"
        assert lst.ordered is True
        assert lst.start == 3

    def test_nested_ol_keeps_ordered_flag(self, builder):
        html = """<article class='ltx_document'><section class='ltx_section'><h2>T</h2>
        <ol><li>outer<ol><li>inner-a</li><li>inner-b</li></ol></li></ol>
        </section></article>"""
        doc = builder.build(html, arxiv_id="test")
        outer = doc.sections[0].blocks[0]
        inner = outer.items[0][1]
        assert inner.type == "list"
        assert inner.ordered is True, "a nested <ol> used to degrade to bullets"


class TestTableRowspanAlignment:
    """audit5 G1-5: a rowspan cell must reserve its column in later rows.

    A ``<td rowspan="2">`` occupies its column in the next row too; ignoring
    the attribute shifted every later column one position left.
    """

    def test_rowspan_keeps_columns_aligned(self, builder):
        html = """
        <table>
        <tr><th>A</th><th>B</th></tr>
        <tr><td rowspan="2">span</td><td>b1</td></tr>
        <tr><td>b2</td></tr>
        </table>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        tables = [b for b in doc.sections[0].blocks if b.type == "table"]
        assert len(tables) == 1
        rows = tables[0].rows
        assert [len(r) for r in rows] == [2, 2], f"ragged rows: {[len(r) for r in rows]}"
        # the rowspan cell leaves an empty placeholder under itself
        assert rows[1][0] == []
        assert rows[1][1][0].text == "b2"

    def test_rowspan_mid_row_placeholder_position(self, builder):
        # rowspan on the SECOND column: the placeholder lands mid-row at the
        # held column, not appended at the end of a shifted row.
        html = """
        <table>
        <tr><th>a</th><th>b</th><th>c</th></tr>
        <tr><td>a1</td><td rowspan="2">span</td><td>c1</td></tr>
        <tr><td>a2</td><td>c2</td></tr>
        </table>"""
        doc = builder.build(
            f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
            arxiv_id="test",
        )
        tables = [b for b in doc.sections[0].blocks if b.type == "table"]
        rows = tables[0].rows
        assert [len(r) for r in rows] == [3, 3]
        assert rows[1][0][0].text == "a2"
        assert rows[1][1] == []
        assert rows[1][2][0].text == "c2"


class TestMixedSvgImgFigure:
    """audit5 G2-4: svg→image conversion must have a single entry point.

    A figure mixing <img> and <svg> used to skip svg registration entirely
    (the fallback only ran with no <img> at all), so the svg vanished from
    the strip and any svg src computed from the shared counter pointed at a
    previous figure's file.
    """

    MIXED_HTML = """
    <article class='ltx_document'><section class='ltx_section'><h2>T</h2>
    <figure class="ltx_figure">
      <img src="./panel_a.png" alt="panel a" />
      <svg width="100" height="50"><path d="M0 0"/></svg>
      <figcaption>Figure 1: mixed panels</figcaption>
    </figure>
    </section></article>"""

    def test_mixed_figure_registers_svg_and_keeps_img(self) -> None:
        from arxiv2md_beta.ir.assets import SvgAsset

        doc = HTMLBuilder(images_subdir="imgs").build(self.MIXED_HTML, arxiv_id="t")
        fig = doc.sections[0].blocks[0]
        assert fig.type == "figure"
        srcs = [img.src for img in fig.images]
        assert len(srcs) == 2, f"svg dropped from mixed figure: {srcs}"
        assert any(s.endswith("panel_a.png") for s in srcs)
        assert any(s == "imgs/svg-figure-1.svg" for s in srcs)
        svgs = [a for a in doc.assets if isinstance(a, SvgAsset)]
        assert len(svgs) == 1 and svgs[0].path == "imgs/svg-figure-1.svg"

    def test_two_svg_figures_get_distinct_files(self) -> None:
        from arxiv2md_beta.ir.assets import SvgAsset

        figure = """
      <figure class="ltx_figure">
        <svg width="100" height="50"><path d="M0 0"/></svg>
        <figcaption>{cap}</figcaption>
      </figure>"""
        html = (
            "<article class='ltx_document'><section class='ltx_section'><h2>T</h2>"
            + figure.format(cap="Figure 1: a")
            + figure.format(cap="Figure 2: b")
            + "</section></article>"
        )
        doc = HTMLBuilder(images_subdir="imgs").build(html, arxiv_id="t")
        svgs = [a for a in doc.assets if isinstance(a, SvgAsset)]
        assert [a.path for a in svgs] == ["imgs/svg-figure-1.svg", "imgs/svg-figure-2.svg"]


class TestDescriptionList:
    """LaTeXML ``<dl>`` must not leak as raw HTML (arXiv 2602.14778)."""

    HTML = """<article class='ltx_document'><section class='ltx_section'>
      <h2>Contributions</h2>
      <dl class='ltx_description'><dt class='ltx_item'>(i)</dt>
        <dd class='ltx_item'><div class='ltx_para'><p>We formulate the <em>hypothesis</em>.</p></div></dd>
        <dt class='ltx_item'>(ii)</dt>
        <dd class='ltx_item'><div class='ltx_para'><p>We achieve <math><semantics><mrow><mn>90</mn></mrow>
          <annotation encoding='application/x-tex'>90</annotation></semantics></math>.</p></div></dd>
      </dl></section></article>"""

    def test_description_list_is_structured_not_raw_html(self) -> None:
        from arxiv2md_beta.ir.blocks import ListIR, RawBlockIR

        doc = HTMLBuilder().build(self.HTML, arxiv_id="t")
        blocks = doc.sections[0].blocks
        assert not any(isinstance(b, RawBlockIR) for b in blocks)
        lists = [b for b in blocks if isinstance(b, ListIR)]
        assert len(lists) == 1
        assert len(lists[0].items) == 2
        markdown = MarkdownEmitter().emit(doc)
        assert "<dl" not in markdown
        assert "<div" not in markdown
        assert "<p" not in markdown
        # Italic emphasis is intentionally plain text in this emitter (see
        # _EMPHASIS_DELIMITERS); the important part is no raw HTML leaks.
        assert "We formulate the hypothesis." in markdown
        assert "$90$" in markdown


class TestCaptionOnlyFigure:
    """A caption-only figure keeps its caption until its SVG is emitted separately."""

    HTML = """<article class='ltx_document'><section class='ltx_section'>
      <h2>Intro</h2>
      <figure class='ltx_figure' id='S0.F1'>
        <figcaption><span>Figure 1: An overview.</span></figcaption>
      </figure></section></article>"""

    def test_no_orphan_caption_without_sibling_graphic(self) -> None:
        from arxiv2md_beta.ir.blocks import BlockQuoteIR, FigureIR

        doc = HTMLBuilder().build(self.HTML, arxiv_id="t")
        assert not any(isinstance(b, (BlockQuoteIR, FigureIR)) for s in doc.sections for b in s.blocks)

    def test_pairs_with_preceding_picture_svg(self) -> None:
        """A caption's graphic can be a preceding ltx_para SVG (arXiv 2609.06396)."""
        from arxiv2md_beta.ir.assets import SvgAsset
        from arxiv2md_beta.ir.blocks import BlockQuoteIR, FigureIR

        html = """<article class='ltx_document'><section class='ltx_section'>
          <h2>Intro</h2>
          <div class='ltx_para'><svg id='p1.pic1' class='ltx_picture' width='10' height='10'>
            <path d='M0 0'/></svg></div>
          <figure class='ltx_figure' id='S0.F1'>
            <figcaption><span>Figure 1: An overview.</span></figcaption></figure>
          </section></article>"""
        doc = HTMLBuilder(images_subdir="imgs").build(html, arxiv_id="t")
        blocks = doc.sections[0].blocks
        figs = [b for b in blocks if isinstance(b, FigureIR)]
        assert len(figs) == 1
        assert figs[0].images[0].src == "imgs/svg-figure-1.svg"
        assert "An overview." in MarkdownEmitter()._emit_inlines(figs[0].caption)
        assert not any(isinstance(b, BlockQuoteIR) for b in blocks)
        # Registered once — the sibling SVG is not emitted a second time.
        svgs = [a for a in doc.assets if isinstance(a, SvgAsset)]
        assert len(svgs) == 1


class TestTopLevelPictureSvg:
    """Picture SVGs outside ``<figure>`` become figures instead of vanishing."""

    HTML = """<article class='ltx_document'><section class='ltx_section'>
      <h2>Intro</h2><div class='ltx_para'>
        <div class='ltx_inline-block'><svg id='p1.pic1' class='ltx_picture' width='10' height='10'>
          <path d='M0 0'/></svg></div></div></section></article>"""

    def test_inline_picture_svg_is_registered(self) -> None:
        from arxiv2md_beta.ir.assets import SvgAsset
        from arxiv2md_beta.ir.blocks import FigureIR

        doc = HTMLBuilder(images_subdir="imgs").build(self.HTML, arxiv_id="t")
        figs = [b for b in doc.sections[0].blocks if isinstance(b, FigureIR)]
        assert len(figs) == 1
        assert figs[0].images[0].src == "imgs/svg-figure-1.svg"
        svgs = [a for a in doc.assets if isinstance(a, SvgAsset)]
        assert len(svgs) == 1 and svgs[0].path == "imgs/svg-figure-1.svg"


class TestSingularContentBranches:
    """Regression: shapes that used to fall into RawBlockIR or lose text."""

    def test_block_level_img_is_a_figure_not_raw_html(self, builder):
        html = """
        <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
        <div class='ltx_para'><img src='fig.png' alt='diagram'></div>
        </section></article>"""
        doc = builder.build(html, arxiv_id="test")
        from arxiv2md_beta.ir import RawBlockIR

        blocks = doc.sections[0].blocks
        assert not any(isinstance(b, RawBlockIR) for b in blocks)
        assert any(getattr(il, "type", "") == "image_ref" for b in blocks for il in getattr(b, "inlines", []))

    def test_outer_figure_caption_wins_over_nested_panel(self, builder):
        html = """
        <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
        <figure class='ltx_figure' id='S1.F11'>
          <img src='a.png' alt='outer' />
          <figcaption>Figure 11: Human review interfaces</figcaption>
          <figure class='ltx_figure' id='S1.F11.sf1'>
            <img src='p1.png' alt='panel' />
            <figcaption>(a) Audio-role annotation.</figcaption>
          </figure>
        </figure>
        </section></article>"""
        doc = builder.build(html, arxiv_id="test")
        figures = [b for b in doc.sections[0].blocks if getattr(b, "type", "") == "figure"]
        assert figures
        outer = figures[0]
        from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

        caption = MarkdownEmitter()._emit_inlines(outer.caption)
        assert "Human review interfaces" in caption
        assert "Audio-role" not in caption

    def test_flat_footnote_keeps_body(self, builder):
        html = """
        <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
        <p>Claim<span class='ltx_note ltx_role_footnote'><sup class='ltx_note_mark'>1</sup>
        <span class='ltx_note_outer'>flat note body</span></span>.</p>
        </section></article>"""
        doc = builder.build(html, arxiv_id="test")
        from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

        out = MarkdownEmitter().emit(doc)
        assert "flat note body" in out
        assert "Footnote" in out

    def test_description_list_inside_list_item_has_no_raw_html(self, builder):
        html = """
        <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
        <ul><li><dl><dt>Term</dt><dd>Definition body</dd></dl></li></ul>
        </section></article>"""
        from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

        doc = builder.build(html, arxiv_id="test")
        out = MarkdownEmitter().emit(doc)
        assert "<dt" not in out and "<dd" not in out
        assert "Definition body" in out


def test_common_block_tags_do_not_leak_raw_html(builder):
    """Unknown block containers must degrade to text, never to raw tags."""
    from arxiv2md_beta.ir import RawBlockIR
    from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

    html = """
    <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
      <details><summary>More</summary>Hidden detail text.</details>
      <aside>Aside text.</aside>
      <li>Orphan item text.</li>
    </section></article>"""
    doc = builder.build(html, arxiv_id="test")
    assert not any(isinstance(b, RawBlockIR) for sec in doc.sections for b in sec.blocks)
    out = MarkdownEmitter().emit(doc)
    assert "<details" not in out and "<li" not in out and "<aside" not in out
    for text in ("Hidden detail text.", "Aside text.", "Orphan item text."):
        assert text in out


def test_equation_group_emits_one_equation_per_row(builder):
    html = """
    <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
    <div class='ltx_equation ltx_eqn_align ltx_equationgroup'>
      <table>
        <tr><td><math><annotation encoding='application/x-tex'>a = 1</annotation></math>
            <span class='ltx_tag ltx_tag_equation'>(9)</span></td></tr>
        <tr><td><math><annotation encoding='application/x-tex'>b = 2</annotation></math>
            <span class='ltx_tag ltx_tag_equation'>(10)</span></td></tr>
      </table>
    </div>
    </section></article>"""
    doc = builder.build(html, arxiv_id="test")
    equations = [b for b in doc.sections[0].blocks if getattr(b, "type", "") == "equation"]
    assert [e.equation_number for e in equations] == ["(9)", "(10)"]
    assert equations[0].latex == "a = 1"
    assert equations[1].latex == "b = 2"


def test_math_glue_primitives_stripped(builder):
    html = """
    <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
    <div class='ltx_equation ltx_eqn_table'>
      <math><annotation encoding='application/x-tex'>x \\vskip-1.9pt y</annotation></math>
      <span class='ltx_tag ltx_tag_equation'>(1)</span>
    </div>
    </section></article>"""
    doc = builder.build(html, arxiv_id="test")
    equation = next(b for b in doc.sections[0].blocks if getattr(b, "type", "") == "equation")
    assert "vskip" not in equation.latex


def test_equation_table_path_emits_one_equation_per_row(builder):
    """Modern ar5iv puts equation groups in <table class="ltx_equation">."""
    html = """
    <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
    <table class='ltx_equation ltx_eqn_table'>
      <tr><td><math><annotation encoding='application/x-tex'>a = 1</annotation></math>
          <span class='ltx_tag ltx_tag_equation'>(9)</span></td></tr>
      <tr><td><math><annotation encoding='application/x-tex'>b = 2</annotation></math>
          <span class='ltx_tag ltx_tag_equation'>(10)</span></td></tr>
    </table>
    </section></article>"""
    doc = builder.build(html, arxiv_id="test")
    equations = [b for b in doc.sections[0].blocks if getattr(b, "type", "") == "equation"]
    assert [e.equation_number for e in equations] == ["(9)", "(10)"]


def test_equation_group_keeps_unnumbered_middle_row(builder):
    html = """
    <article class='ltx_document'><section class='ltx_section' id='S1'><h2>One</h2>
    <div class='ltx_equation ltx_eqn_align ltx_equationgroup'>
      <table>
        <tr><td><math><annotation encoding='application/x-tex'>a = 1</annotation></math>
            <span class='ltx_tag ltx_tag_equation'>(1)</span></td></tr>
        <tr><td><math><annotation encoding='application/x-tex'>b = 2</annotation></math></td></tr>
        <tr><td><math><annotation encoding='application/x-tex'>c = 3</annotation></math>
            <span class='ltx_tag ltx_tag_equation'>(3)</span></td></tr>
      </table>
    </div>
    </section></article>"""
    doc = builder.build(html, arxiv_id="test")
    equations = [b for b in doc.sections[0].blocks if getattr(b, "type", "") == "equation"]
    assert [e.equation_number for e in equations] == ["(1)", None, "(3)"]
    assert equations[1].latex == "b = 2"


def test_nested_table_caption_does_not_shadow_outer(builder):
    html = """
    <figure class="ltx_table" id="S9.T1">
      <table>
        <tr><td>
          <table><caption>Table 9: inner</caption><tr><td>x</td></tr></table>
        </td></tr>
      </table>
      <figcaption>Table 1: outer</figcaption>
    </figure>"""
    doc = builder.build(
        f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
        arxiv_id="test",
    )
    table = next(b for b in doc.sections[0].blocks if b.type == "table")
    assert table.table_id == "table-1"
    caption_text = " ".join(getattr(inline, "text", "") for inline in table.caption)
    assert "outer" in caption_text


def test_figure_without_graphic_keeps_text_and_caption(builder):
    """A content-bearing <figure> with no img/svg/object must not vanish."""
    html = """
    <figure class="ltx_figure" id="S1.F7">
      <figcaption>Figure 7: Panel description</figcaption>
      <p>panel text that used to be dropped</p>
    </figure>"""
    doc = builder.build(
        f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
        arxiv_id="test",
    )
    markdown = MarkdownEmitter().emit(doc)
    assert "panel text" in markdown
    assert "Panel description" in markdown


def test_vector_table_figure_caption_only_stays_dropped(builder):
    """A table rendered as SVG with nothing but a caption keeps no orphan blockquote."""
    html = """
    <figure class="ltx_table" id="S1.T3">
      <figcaption>Table 3: caption only</figcaption>
    </figure>"""
    doc = builder.build(
        f"<article class='ltx_document'><section class='ltx_section'><h2>T</h2>{html}</section></article>",
        arxiv_id="test",
    )
    assert doc.sections == []


class TestSpanBasedTable:
    """LaTeXML may lay a table out with span.ltx_tabular instead of <table>."""

    SPAN_TABLE_HTML = (
        '<figure class="ltx_table" id="A1.T1">'
        '<figcaption class="ltx_caption ltx_centering">'
        '<span class="ltx_tag ltx_tag_table">Table 1: </span>Comparison of methods.'
        "</figcaption>"
        '<p class="ltx_p ltx_align_center">'
        '<span class="ltx_tabular ltx_guessed_headers ltx_align_middle">'
        '<span class="ltx_thead"><span class="ltx_tr">'
        '<span class="ltx_td ltx_th ltx_th_column"><span class="ltx_text ltx_font_bold">Method</span></span>'
        '<span class="ltx_td ltx_th ltx_th_column"><span class="ltx_text ltx_font_bold">Score</span></span>'
        "</span></span>"
        '<span class="ltx_tbody">'
        '<span class="ltx_tr"><span class="ltx_td">Baseline</span><span class="ltx_td">10%</span></span>'
        '<span class="ltx_tr"><span class="ltx_td">Ours</span><span class="ltx_td">20%</span></span>'
        "</span></span></p></figure>"
    )

    def test_span_table_becomes_pipe_table(self, builder):
        doc = builder.build(
            "<article class='ltx_document'><section class='ltx_section'><h2>A</h2>"
            + self.SPAN_TABLE_HTML
            + "</section></article>",
            arxiv_id="test",
        )
        table = next(b for b in doc.sections[0].blocks if b.type == "table")
        assert table.table_id == "table-1"
        assert len(table.headers) == 2
        assert len(table.rows) == 2
        out = MarkdownEmitter().emit(doc)
        assert "| **Method** | **Score** |" in out
        assert "| Ours | 20% |" in out
        assert "> Table 1: Comparison of methods." in out


class TestSvgVerbatimText:
    """Long verbatim blocks rendered as SVG must become code, not images."""

    @staticmethod
    def _svg_html(lines: list[str]) -> str:
        rendered = []
        for line in lines:
            inner = f'<span class="ltx_para"><span class="ltx_p">{line}</span></span>' if line else ""
            rendered.append(
                f'<span class="ltx_p"><span class="ltx_verbatim"><span class="ltx_parbox">{inner}</span></span></span>'
            )
        return (
            '<div class="ltx_para"><svg class="ltx_picture" id="pic1">'
            '<foreignobject><span class="ltx_foreignobject_content">'
            '<span class="ltx_minipage">' + "".join(rendered) + "</span>"
            "</span></foreignobject></svg></div>"
        )

    def test_long_verbatim_svg_becomes_code_block(self, builder):
        from arxiv2md_beta.ir.assets import SvgAsset

        lines = ["# Coding Agent Summary"] + [
            f"  - item {i}: a sufficiently long prompt line to survive the text threshold" for i in range(6)
        ]
        doc = builder.build(
            "<article class='ltx_document'><section class='ltx_section'><h2>C</h2>"
            + self._svg_html(lines)
            + "</section></article>",
            arxiv_id="test",
        )
        code = [b for b in doc.sections[0].blocks if b.type == "code"]
        assert len(code) == 1
        assert "# Coding Agent Summary" in code[0].text
        assert "  - item 2:" in code[0].text  # leading spaces preserved
        assert not [a for a in doc.assets if isinstance(a, SvgAsset)]
        out = MarkdownEmitter().emit(doc)
        assert "```\n# Coding Agent Summary" in out

    def test_small_svg_still_becomes_image(self, builder):
        from arxiv2md_beta.ir.assets import SvgAsset

        doc = builder.build(
            "<article class='ltx_document'><section class='ltx_section'><h2>C</h2>"
            + self._svg_html(["tiny text"])
            + "</section></article>",
            arxiv_id="test",
        )
        assert any(b.type == "figure" for b in doc.sections[0].blocks)
        assert len([a for a in doc.assets if isinstance(a, SvgAsset)]) == 1


class TestAlgorithmCaptionAndNesting:
    """Algorithm captions keep their separator; bold keywords still nest."""

    ALGO_HTML = (
        '<figure class="ltx_float_algorithm" id="alg1">'
        '<figcaption class="ltx_caption">'
        '<span class="ltx_tag ltx_tag_float">'
        '<span class="ltx_text ltx_font_bold">Algorithm 1</span> '
        "</span>Darwin Gödel Machine</figcaption>"
        '<div class="ltx_listing">'
        '<div class="ltx_listingline"><span class="ltx_text ltx_font_bold">Input:</span> data</div>'
        '<div class="ltx_listingline"><span class="ltx_text ltx_font_bold">for</span> i in range do</div>'
        '<div class="ltx_listingline"><span class="ltx_text ltx_font_bold">foreach</span> x in xs do</div>'
        '<div class="ltx_listingline"><span class="ltx_text ltx_font_bold">if</span> ok then</div>'
        "<div class='ltx_listingline'>end if</div>"
        "<div class='ltx_listingline'>end foreach</div>"
        "<div class='ltx_listingline'>end for</div>"
        "</div></figure>"
    )

    def test_caption_spacing_and_nested_steps(self, builder):
        doc = builder.build(
            "<article class='ltx_document'><section class='ltx_section'><h2>C</h2>"
            + self.ALGO_HTML
            + "</section></article>",
            arxiv_id="test",
        )
        out = MarkdownEmitter().emit(doc)
        assert "**Algorithm 1 Darwin Gödel Machine**" in out
        assert "**Algorithm 1Darwin" not in out
        nested_lines = [line for line in out.splitlines() if line.startswith("  - ")]
        assert any("foreach" in line for line in nested_lines)
        deep_lines = [line for line in out.splitlines() if line.startswith("      - ")]
        assert any("if" in line for line in deep_lines)
