"""Final Markdown post-processing: optional anchors, math cleaning, inline spacing."""

from __future__ import annotations

import re

from arxiv2md_beta.output.markdown.utils import (
    format_markdown_output,
    protect_fenced_code,
    restore_protected_code,
)

_ANCHOR_TAG_RE = re.compile(r'<a id="[^"]*"></a>')
# Display-math blocks whose opening ``$$`` is directly followed by a newline.
# The simplification pass below rewrites only the inner content; the fence
# groups are kept verbatim. Formerly ``format_markdown_output``'s step 3 —
# merged into the single math pass here so ``$$`` blocks are rewritten by one
# pipeline (audit C2b item 3). Runs on the same fence-protected text and in
# the same position relative to the ``$`` scanner as before, so the composed
# finalize output is unchanged.
_DISPLAY_MATH_SIMPLIFY_RE = re.compile(r"(\$\$\n)(.*?)(\n\s*\$\$)", re.DOTALL)
_RAISEBOX_RE = re.compile(
    r"\\raisebox\{[^}]+\}\{\\hbox to 0\.0\s*pt\{\\hss\\vbox to 0\.0\s*pt\{\\hbox\{\$([^$]*)\$\}\\vss\}\}\}",
    re.DOTALL,
)
_TRAIL_EQN_RE = re.compile(r"\$\s*\((\d+)\)\s*$")
_UNESCAPED_DOLLAR_RE = re.compile(r"(?<!\\)\$")
_TRAILING_MATH_SPACE_RE = re.compile(r"\\(?: |\,|\;|\:|\!|quad|qquad|hspace\{[^}]*\})\s*$")
# Multi-line display math blocks, capturing leading indentation on both
# fences. The opening ``$$`` must not be required to sit at a line start:
# a paragraph can legitimately end with inline text before ``$$`` ("...as:
# $$"), and a lone closing ``$$`` at a line start would then be re-used as
# the *next* opener, shifting every later fence pair and swallowing the
# dollars of everything in between.
_DISPLAY_MATH_BLOCK_RE = re.compile(
    r"([ \t]*)\$\$\n(.*?)\n\1\$\$",
    re.DOTALL,
)
# Step-1 protection placeholder (\x00 sentinel + index).
_DISPLAY_MATH_PLACEHOLDER_RE = re.compile(r"\x00DISPLAY_MATH_(\d+)\x00")
# Single-line inline code spans (`` `$x$` ``): the math scanner must not pair
# the dollars inside them. Multi-line code spans don't occur in emitted docs.
_INLINE_CODE_RE = re.compile(r"`{1,3}[^`\n]+`{1,3}")
_INLINE_CODE_PLACEHOLDER_RE = re.compile(r"\x00INLINE_CODE_(\d+)\x00")
# Inline links/images: a URL containing '$' (pairing would rewrite it into a
# broken link). Alt text may carry ``\[``-escaped brackets; matching stops at
# the first unescaped-shaped ']' — links with literal ']' in alt + '$' in URL
# stay unprotected, an accepted edge.
_INLINE_LINK_RE = re.compile(r"!?\[[^\]\n]*\]\([^)\n]*\)")
_INLINE_LINK_PLACEHOLDER_RE = re.compile(r"\x00MD_LINK_(\d+)\x00")
# Pipe-table rows (any line whose first non-blank char is '|'): rewriting '$'
# content inside a row can inject spacing or a multi-line display block that
# tears the table apart. Display-math blocks are already placeholders by the
# time this runs, so their content cannot trigger a false row match.
_TABLE_ROW_RE = re.compile(r"^[ \t]*\|.*$", re.MULTILINE)
_TABLE_ROW_PLACEHOLDER_RE = re.compile(r"\x00MD_ROW_(\d+)\x00")
# A blank line is a block boundary (CommonMark: inline content cannot span
# paragraphs). A ``$`` candidate whose content contains one is a literal
# dollar — e.g. currency ("a $500 budget ... cost $X") — never math. Without
# this guard the scanner pairs such a dollar with one pages later and the
# newline-collapse below flattens whole sections onto a single line.
_BLANK_LINE_RE = re.compile(r"\n[ \t]*\n")


def _clean_math_latex(latex: str) -> str:
    """Trim whitespace and remove trailing LaTeX spacing commands from math."""
    while True:
        new = _TRAILING_MATH_SPACE_RE.sub("", latex)
        new = new.rstrip()
        if new == latex:
            break
        latex = new
    return latex.strip()


def _simplify_display_math(content: str) -> str:
    r"""Simplify display math for Markdown compatibility.

    ar5iv annotations can contain ``$`` (e.g. ``\\hbox{$...$}``) and
    ``\\raisebox``/``\\hbox``/``\\vbox`` that cause Markdown parsers to treat
    inner ``$`` as inline math delimiters and KaTeX/MathJax to fail on complex
    layout. We simplify by removing ``$`` and replacing complex layout with its
    semantic content.
    """
    # 1. Simplify \raisebox{\hbox to 0.0pt{\hss\vbox to 0.0pt{\hbox{$X$}\vss}}} -> X
    content = _RAISEBOX_RE.sub(r"\1", content)
    # 2. Remove trailing $ before equation number: "$ (1)" -> "(1)"
    content = _TRAIL_EQN_RE.sub(r"(\1)", content)
    # 3. Replace $} with } (fix \hbox{...$} without breaking brace structure)
    content = content.replace("$}", "}")
    # 4. Remove all remaining unescaped $ (they break markdown $$ block parsing)
    content = _UNESCAPED_DOLLAR_RE.sub("", content)
    return content


def _simplify_display_math_blocks(text: str) -> str:
    r"""Apply :func:`_simplify_display_math` inside every ``$$\\n...\\n$$`` block."""

    def _replace(m: re.Match) -> str:
        return f"{m.group(1)}{_simplify_display_math(m.group(2))}{m.group(3)}"

    return _DISPLAY_MATH_SIMPLIFY_RE.sub(_replace, text)


def _clean_math_and_spacing(text: str) -> str:
    """Clean math latex and ensure inline math has spaces around ``$`` delimiters.

    Display ``$$`` blocks are first simplified (raisebox unwrapping, inner
    ``$`` removal — the former ``format_markdown_output`` step) and their
    latex cleaned; multi-line display math blocks preserve their original
    indentation so that equations remain valid when nested inside list items.

    The scanner tokenizes on single ``$`` characters (``re.split``) instead of
    walking the string character by character — same semantics, ~50x faster on
    megabyte documents. Two consecutive ``$`` tokens are a display-math
    delimiter pair opener; a lone ``$`` opens inline math. Inline candidates
    follow pandoc's flanking rule: a ``$`` pair whose content starts or ends
    with whitespace is literal text (so prose like ``price $5 and $10`` is
    left alone). A lone ``$$`` anywhere makes the rest of its segment literal
    — accepted degradation for pathological input.

    Fenced code blocks and inline code spans are lifted out first: neither the
    display-block pass nor the ``$`` scanner may rewrite their contents. Inline
    links/images and pipe-table rows are likewise protected — a URL containing
    ``$`` would be rewritten into a broken link, and touching ``$`` content
    inside a row can tear the table apart.

    Fenced code blocks must already be lifted by the caller (one lift per
    finalize; audit5 X6).
    """
    # Step 0: simplify display math ($-stripping, raisebox unwrapping) before
    # the scanner runs. Formerly format_markdown_output's step 3 — it used to
    # run with fences lifted too, right before this pass, so applying it here
    # keeps the composed finalize output byte-identical.
    text = _simplify_display_math_blocks(text)

    # Step 1: protect multi-line display math blocks and preserve indentation.
    protected: list[str] = []

    def _protect_display(m: re.Match) -> str:
        indent = m.group(1)
        cleaned = _clean_math_latex(m.group(2))
        replacement = f"{indent}$$\n{indent}{cleaned}\n{indent}$$"
        protected.append(replacement)
        return f"\x00DISPLAY_MATH_{len(protected) - 1}\x00"

    text = _DISPLAY_MATH_BLOCK_RE.sub(_protect_display, text)

    # Step 1b: protect inline code spans (`` `$x$` ``) from the dollar scanner.
    inline_protected: list[str] = []

    def _protect_inline(m: re.Match) -> str:
        inline_protected.append(m.group(0))
        return f"\x00INLINE_CODE_{len(inline_protected) - 1}\x00"

    text = _INLINE_CODE_RE.sub(_protect_inline, text)

    # Step 1c: protect inline links/images and pipe-table rows — the scanner
    # must never rewrite their '$' content (URLs would corrupt, tables tear).
    link_protected: list[str] = []

    def _protect_link(m: re.Match) -> str:
        link_protected.append(m.group(0))
        return f"\x00MD_LINK_{len(link_protected) - 1}\x00"

    text = _INLINE_LINK_RE.sub(_protect_link, text)

    row_protected: list[str] = []

    def _protect_row(m: re.Match) -> str:
        row_protected.append(m.group(0))
        return f"\x00MD_ROW_{len(row_protected) - 1}\x00"

    text = _TABLE_ROW_RE.sub(_protect_row, text)

    # Step 2: tokenize the remaining text on "$" and parse math regions.
    # tokens alternates literal text and "$" markers: re.split(r"(\$)", s).
    raw_tokens = re.split(r"(\$)", text)
    tokens: list[tuple[bool, str]] = [(i % 2 == 1, tok) for i, tok in enumerate(raw_tokens) if tok]
    n = len(tokens)

    def _escaped_dollar(idx: int) -> bool:
        r"""True when the "$" token at *idx* is backslash-escaped (``\\$``).

        The emitter escapes literal/currency dollars (escape_literal_dollars);
        an escaped dollar is prose, never a math delimiter.
        """
        if idx == 0 or tokens[idx - 1][0]:
            return False
        run = 0
        for ch in reversed(tokens[idx - 1][1]):
            if ch == "\\":
                run += 1
            else:
                break
        return run % 2 == 1

    def _next_dollar(start: int) -> int | None:
        """Index of the next unescaped "$" token at or after *start*."""
        for k in range(start, n):
            if tokens[k][0] and not _escaped_dollar(k):
                return k
        return None

    # Region parse — produces the same ("text"|"display"|"inline", value)
    # sequence the original character scanner produced.
    regions: list[tuple[str, str]] = []
    text_buf: list[str] = []

    def _flush_text() -> None:
        if text_buf:
            regions.append(("text", "".join(text_buf)))
            text_buf.clear()

    i = 0
    while i < n:
        is_dollar, val = tokens[i]
        if not is_dollar or _escaped_dollar(i):
            text_buf.append(val)
            i += 1
            continue

        # Display math: two consecutive "$" tokens.
        if i + 1 < n and tokens[i + 1][0] and not _escaped_dollar(i + 1):
            close = None
            k = i + 2
            while k < n:
                if (
                    tokens[k][0]
                    and not _escaped_dollar(k)
                    and k + 1 < n
                    and tokens[k + 1][0]
                    and not _escaped_dollar(k + 1)
                ):
                    if _BLANK_LINE_RE.search("".join(v for _, v in tokens[i + 2 : k + 2])):
                        # Blank line between the "$$" pair: block boundary —
                        # these are two literal dollars (or two separate
                        # constructs), not one display block. Keep scanning.
                        k += 1
                        continue
                    close = k
                    break
                k += 1
            if close is None:
                # Unmatched "$$": the rest of the text is literal.
                text_buf.extend(v for _, v in tokens[i:])
                i = n
                break
            _flush_text()
            regions.append(("display", "".join(v for _, v in tokens[i + 2 : close])))
            i = close + 2
            continue

        # Inline math: the first "$" whose content has no flanking whitespace
        # closes it (pandoc's rule — ``$5 and $10`` never becomes math).
        # A candidate's outermost characters are the first/last token's
        # outermost characters, so each candidate is O(1) to accept or
        # reject — no full-window re-join per rejection (audit5 X7).
        content: str | None = None
        close = None
        k = i + 1
        while True:
            close = _next_dollar(k)
            if close is None:
                break
            if close > i + 1:
                c_first = tokens[i + 1][1][0]
                c_last = tokens[close - 1][1][-1]
                if not c_first.isspace() and not c_last.isspace():
                    content = "".join(v for _, v in tokens[i + 1 : close])
                    if _BLANK_LINE_RE.search(content):
                        # The pair spans a block boundary (heading, paragraph
                        # break, table...) — a literal dollar like "$500",
                        # not math. Reject and keep scanning; otherwise the
                        # newline-collapse below flattens the whole span.
                        content = None
                        k = close + 1
                        continue
                    break
            k = close + 1
        if content is None:
            # Unmatched "$": literal, merges into the following text.
            text_buf.append("$")
            i += 1
            continue
        assert close is not None  # set whenever content was found
        _flush_text()
        if "\n" in content:
            # Inline math spanning a newline (pandoc SoftBreak inside
            # ``$...$``). A literal newline inside ``$...$`` breaks most
            # Markdown math renderers and unbalances every later ``$``
            # pair in the file — collapse it to a space and keep the math.
            content = re.sub(r"\s*\n\s*", " ", content).strip()
        regions.append(("inline", content))
        i = close + 1
    _flush_text()

    out_parts: list[str] = []
    for idx, (kind, val) in enumerate(regions):
        if kind == "text":
            out_parts.append(val)
            continue
        if kind == "display":
            cleaned = _clean_math_latex(val)
            out_parts.append(f"$$\n{cleaned}\n$$")
            continue

        # Inline math: clean and add surrounding spaces when adjacent to non-space text.
        cleaned = _clean_math_latex(val)
        prev = out_parts[-1][-1] if out_parts else ""
        # ``[:1]`` — a region value can be empty ("$$$$" inline form).
        nxt = regions[idx + 1][1][:1] if idx + 1 < len(regions) else ""
        s = f"${cleaned}$"
        if prev and prev.isalnum():
            s = " " + s
        if nxt and nxt.isalnum():
            s = s + " "
        out_parts.append(s)

    result = "".join(out_parts)

    # Step 3: restore protected spans in reverse protection order (row content
    # embeds link placeholders, link content may embed code placeholders).
    result = _TABLE_ROW_PLACEHOLDER_RE.sub(lambda m: row_protected[int(m.group(1))], result)
    result = _INLINE_LINK_PLACEHOLDER_RE.sub(lambda m: link_protected[int(m.group(1))], result)
    result = _INLINE_CODE_PLACEHOLDER_RE.sub(lambda m: inline_protected[int(m.group(1))], result)

    def _restore(m: re.Match) -> str:
        return protected[int(m.group(1))]

    result = _DISPLAY_MATH_PLACEHOLDER_RE.sub(_restore, result)
    return result


def clean_markdown_output(text: str) -> str:
    r"""Apply final Markdown cleanup.

    Anchor handling used to live here too (``_strip_anchor_tags`` removed the
    anchors the emitter had just written); the emitter now emits them only
    when ``settings.output.include_anchors`` asks for it, so the text layer
    has nothing to undo.

    Returns the cleaned Markdown with a single trailing newline (POSIX text
    convention; keeps written .md files and goldens stable under
    end-of-file-fixer).
    """
    if not text:
        return text
    # ONE fence lift for the whole cleanup (audit5 X6): the sub-passes used
    # to re-lift the already fence-free text themselves, two extra full-text
    # line scans per finalize. The final blank-line collapse below must not
    # touch fence contents either.
    text, saved_fences = protect_fenced_code(text)
    text = _clean_math_and_spacing(text)
    # Ensure no excessive blank lines remain.
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = restore_protected_code(text, saved_fences)
    return text.strip() + "\n"


def finalize_markdown(text: str) -> str:
    """Single-pass Markdown finalization: format then clean.

    Composes :func:`format_markdown_output` (anchor newlines, table captions,
    bullet dedup) with :func:`clean_markdown_output` (display-math
    simplification, math-latex cleanup, inline ``$`` spacing, blank-line
    collapse). Replaces the former two-layer postprocess (one pass at
    emission, a second at CLI finalize) with a single application right
    after emission.
    """
    return clean_markdown_output(format_markdown_output(text))
