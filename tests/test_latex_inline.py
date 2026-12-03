"""Inline LaTeX → Markdown conversion for API-summary fallback text."""

from __future__ import annotations

from arxiv2md_beta.utils.latex_inline import latex_summary_to_markdown


def test_common_inline_macros() -> None:
    text = r"We introduce \emph{Platonic Reasoning}, the {\em anchor}, and \textbf{results}. Gemma~4 works."
    assert latex_summary_to_markdown(text) == (
        "We introduce *Platonic Reasoning*, the *anchor*, and **results**. Gemma 4 works."
    )


def test_math_spans_are_untouched() -> None:
    text = r"Let $x\sim\mathcal{N}(0,1)$ and $\ emph{no}$ be math; \emph{real} text."
    out = latex_summary_to_markdown(text)
    assert r"$x\sim\mathcal{N}(0,1)$" in out
    assert r"$\ emph{no}$" in out
    assert "*real*" in out


def test_nested_braces_and_escapes() -> None:
    text = r"\emph{the \textsc{model} works} and 50\% \& \_x\_"
    out = latex_summary_to_markdown(text)
    assert out == "*the model works* and 50% & _x_"


def test_macro_argument_containing_math_keeps_braces_balanced() -> None:
    assert latex_summary_to_markdown(r"\emph{foo $x$ bar}") == r"*foo $x$ bar*"


def test_escaped_dollar_is_not_treated_as_math() -> None:
    assert latex_summary_to_markdown(r"costs \$5 and $x$") == "costs $5 and $x$"
