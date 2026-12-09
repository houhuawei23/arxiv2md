"""Tests for MarkdownEmitter inline rendering."""

from __future__ import annotations

import pytest

from arxiv2md_beta.ir import (
    BreakIR,
    EmphasisIR,
    ImageRefIR,
    LinkIR,
    MathIR,
    ParagraphIR,
    RawInlineIR,
    SubscriptIR,
    SuperscriptIR,
    TextIR,
)
from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter


@pytest.fixture
def emitter() -> MarkdownEmitter:
    return MarkdownEmitter()


class TestTextIR:
    def test_plain_text(self, emitter):
        assert emitter._emit_inline(TextIR(text="hello")) == "hello"

    def test_empty_text(self, emitter):
        assert emitter._emit_inline(TextIR(text="")) == ""


class TestEmphasisIR:
    def test_italic(self, emitter):
        # Italic emphasis emits as plain text: ar5iv's *...* runs (nested inside
        # **bold** as ***) break Markdown rendering, so only bold survives.
        n = EmphasisIR(style="italic", inlines=[TextIR(text="hi")])
        assert emitter._emit_inline(n) == "hi"

    def test_bold(self, emitter):
        n = EmphasisIR(style="bold", inlines=[TextIR(text="hi")])
        assert emitter._emit_inline(n) == "**hi**"

    def test_code(self, emitter):
        n = EmphasisIR(style="code", inlines=[TextIR(text="hi")])
        assert emitter._emit_inline(n) == "`hi`"

    def test_nested(self, emitter):
        # Italic inside bold flattens to plain text; no stray '*' delimiters.
        n = EmphasisIR(
            style="bold",
            inlines=[
                TextIR(text="a"),
                EmphasisIR(style="italic", inlines=[TextIR(text="b")]),
            ],
        )
        assert emitter._emit_inline(n) == "**ab**"

    def test_empty_emphasis_is_dropped(self, emitter):
        # ar5iv emits bare <span class="ltx_font_italic"></span> wrappers; an
        # empty emphasis must not serialize as a stray '**'/'****' marker.
        assert emitter._emit_inline(EmphasisIR(style="italic", inlines=[])) == ""
        assert emitter._emit_inline(EmphasisIR(style="bold", inlines=[])) == ""


class TestLinkIR:
    def test_external_link(self, emitter):
        n = LinkIR(kind="external", url="https://x.com", inlines=[TextIR(text="x")])
        assert emitter._emit_inline(n) == "[x](https://x.com)"

    def test_internal_link(self, emitter):
        n = LinkIR(kind="internal", target_id="figure-1", inlines=[TextIR(text="Fig 1")])
        assert emitter._emit_inline(n) == "[Fig 1](#figure-1)"

    def test_citation_link(self, emitter):
        n = LinkIR(kind="citation", target_id="ref-1", inlines=[TextIR(text="[1]")])
        # target_id "ref-N" carries the bibitem position; emit numeric [N].
        assert emitter._emit_inline(n) == "[1]"

    def test_citation_link_linked(self):
        emitter = MarkdownEmitter(linked_citations=True)
        n = LinkIR(kind="citation", target_id="ref-1", inlines=[TextIR(text="[1]")])
        assert emitter._emit_inline(n) == "[1](#ref-1)"

    def test_citation_link_removed(self):
        emitter = MarkdownEmitter(remove_inline_citations=True)
        n = LinkIR(kind="citation", target_id="ref-1", inlines=[TextIR(text="[1]")])
        assert emitter._emit_inline(n) == ""

    def test_citation_without_target_id_removed(self):
        # No target_id: still a citation, still removed when flag set.
        emitter = MarkdownEmitter(remove_inline_citations=True)
        n = LinkIR(kind="citation", inlines=[TextIR(text="[2]")])
        assert emitter._emit_inline(n) == ""

    def test_link_no_url_no_target(self, emitter):
        n = LinkIR(kind="external", inlines=[TextIR(text="text")])
        assert emitter._emit_inline(n) == "text"


class TestMathIR:
    def test_inline_math(self, emitter):
        n = MathIR(latex="E=mc^2", display=False)
        assert emitter._emit_inline(n) == "$E=mc^2$"

    def test_display_math(self, emitter):
        n = MathIR(latex="E=mc^2", display=True)
        assert emitter._emit_inline(n) == "$$\nE=mc^2\n$$"


class TestImageRefIR:
    def test_image(self, emitter):
        n = ImageRefIR(src="./a.png", alt="alt text")
        result = emitter._emit_inline(n)
        assert "![alt text](./a.png" in result


class TestSuperscriptIR:
    def test_superscript(self, emitter):
        n = SuperscriptIR(inlines=[TextIR(text="1")])
        assert emitter._emit_inline(n) == "<sup>1</sup>"


class TestSubscriptIR:
    def test_subscript(self, emitter):
        n = SubscriptIR(inlines=[TextIR(text="i")])
        assert emitter._emit_inline(n) == "<sub>i</sub>"


class TestBreakIR:
    def test_break(self, emitter):
        assert emitter._emit_inline(BreakIR()) == "\n"


class TestRawInlineIR:
    def test_raw_html(self, emitter):
        n = RawInlineIR(format="html", content="<b>x</b>")
        assert emitter._emit_inline(n) == "<b>x</b>"


class TestInlineComposition:
    def test_mixed_inlines(self, emitter):
        p = ParagraphIR(
            inlines=[
                TextIR(text="Hello "),
                EmphasisIR(style="bold", inlines=[TextIR(text="world")]),
                TextIR(text="!"),
            ]
        )
        assert emitter._emit_block(p) == "Hello **world**!"


class TestEscaping:
    """R2.4: link/image syntax must survive special characters."""

    def test_link_text_with_brackets(self, emitter) -> None:
        n = LinkIR(kind="external", url="https://a.b/c", inlines=[TextIR(text="a [b] c")])
        out = emitter._emit_inline(n)
        assert out.startswith("[a \\[b\\] c](")
        assert out.endswith("(https://a.b/c)".replace("(", "(")) or "(https://a.b/c)" in out

    def test_url_with_spaces_and_parens(self, emitter) -> None:
        n = LinkIR(kind="external", url="https://a.b/my file (1).pdf", inlines=[TextIR(text="doc")])
        out = emitter._emit_inline(n)
        assert "my%20file%20%281%29.pdf" in out
        assert " " not in out.rsplit("(", 1)[1]

    def test_image_alt_with_bracket(self, emitter) -> None:
        n = ImageRefIR(src="fig 1.png", alt="[Fig]")
        out = emitter._emit_inline(n)
        assert out == "![\\[Fig\\]](fig%201.png)"


class TestBibitemKeyCitation:
    """Bibitem-key fallback citations render single-bracketed, not [[key]]."""

    def test_key_target_not_double_bracketed(self, emitter) -> None:
        # Builder now emits bare key text; even if a literal "[key]" survives,
        # the emitter fallback must strip it before adding its own brackets.
        n = LinkIR(kind="citation", target_id="vicuna2023", inlines=[TextIR(text="vicuna2023")])
        out = emitter._emit_inline(n)
        assert out == "[vicuna2023]"

    def test_literal_bracket_text_stripped(self, emitter) -> None:
        n = LinkIR(kind="citation", target_id="vicuna2023", inlines=[TextIR(text="[vicuna2023]")])
        out = emitter._emit_inline(n)
        assert out == "[vicuna2023]"
        assert "[[" not in out

    def test_numeric_group_still_merges(self, emitter) -> None:
        from arxiv2md_beta.ir import ParagraphIR

        p = ParagraphIR(
            inlines=[
                LinkIR(kind="citation", target_id="30", inlines=[TextIR(text="30")]),
                TextIR(text=" , "),
                LinkIR(kind="citation", target_id="52", inlines=[TextIR(text="52")]),
            ]
        )
        out = emitter._emit_block(p)
        assert out == "(30, 52)"


class TestCitationRunSeparators:
    """Whitespace/comma text between citations merges the run.

    Prose text after the last citation must survive verbatim (regression: a
    trailing space used to be swallowed, gluing "(12)" to the next word).
    """

    def test_prose_after_citation_keeps_space(self, emitter):
        p = ParagraphIR(
            inlines=[
                TextIR(text="As shown in "),
                LinkIR(kind="citation", target_id="ref-12", inlines=[TextIR(text="[12]")]),
                TextIR(text=" the method fails."),
            ]
        )
        assert emitter._emit_inlines(p.inlines) == "As shown in (12) the method fails."

    def test_separator_between_two_citations_merges(self, emitter):
        p = ParagraphIR(
            inlines=[
                LinkIR(kind="citation", target_id="ref-1", inlines=[TextIR(text="[1]")]),
                TextIR(text=", "),
                LinkIR(kind="citation", target_id="ref-2", inlines=[TextIR(text="[2]")]),
                TextIR(text="."),
            ]
        )
        assert emitter._emit_inlines(p.inlines) == "(1, 2)."

    def test_comma_then_prose_ends_run(self, emitter):
        p = ParagraphIR(
            inlines=[
                LinkIR(kind="citation", target_id="ref-1", inlines=[TextIR(text="[1]")]),
                TextIR(text=", done."),
            ]
        )
        assert emitter._emit_inlines(p.inlines) == "(1), done."


class TestRemoveInlineCitationsOnRuns:
    """Numeric citation runs must honour --remove-inline-citations."""

    def test_two_citation_run_is_removed(self):
        emitter = MarkdownEmitter(remove_inline_citations=True)
        p = ParagraphIR(
            inlines=[
                TextIR(text="Prior work "),
                LinkIR(kind="citation", target_id="ref-9", inlines=[TextIR(text="[9]")]),
                LinkIR(kind="citation", target_id="ref-3", inlines=[TextIR(text="[3]")]),
                TextIR(text=" shows."),
            ]
        )
        out = emitter._emit_inlines(p.inlines)
        assert "9" not in out and "3" not in out
        assert out == "Prior work  shows."


class TestDisplayMathCodeSpan:
    def test_dollar_fence_inside_code_span_untouched(self):
        emitter = MarkdownEmitter()
        p = ParagraphIR(inlines=[EmphasisIR(style="code", inlines=[TextIR(text="echo $$HOME")])])
        out = emitter._emit_inlines(p.inlines)
        assert out == "`echo $$HOME`"
        assert "\n" not in out
