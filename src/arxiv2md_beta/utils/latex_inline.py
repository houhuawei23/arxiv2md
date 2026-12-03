r"""Convert inline LaTeX macros in plain-text metadata to Markdown.

The arXiv Atom API often carries author-written ``summary`` text with raw
macros (``\\emph{...}``, ``{\\em ...}``, ``~``). When arXiv's HTML rendering has
no abstract, the ingestion fallback used that summary verbatim in ``paper.md``
(arXiv 2611.41696: ``\\emph{Platonic Reasoning}``), leaking LaTeX into the
Markdown body. This module handles only the common inline text commands; math
spans are left untouched.
"""

from __future__ import annotations

import re

# Math is authoritative LaTeX — never rewrite anything inside $...$ / $$...$$.
# The lookbehind keeps escaped dollars (``\$``) out of the math stash so the
# ``\$`` → ``$`` escape below still works.
_MATH_SPAN_RE = re.compile(r"(?<!\\)(?:\$\$.*?\$\$|\$[^$\n]*\$)", re.DOTALL)

_BRACED_COMMANDS: tuple[tuple[str, str, str], ...] = (
    ("emph", "*", "*"),
    ("textit", "*", "*"),
    ("textsl", "*", "*"),
    ("mathbf", "**", "**"),
    ("textbf", "**", "**"),
    ("texttt", "`", "`"),
    ("textsc", "", ""),
    ("textrm", "", ""),
    ("mathrm", "", ""),
    ("text", "", ""),
    ("mbox", "", ""),
    ("textnormal", "", ""),
    ("textup", "", ""),
    ("textsuperscript", "", ""),
    ("underline", "", ""),
)

_ESCAPES: tuple[tuple[str, str], ...] = (
    (r"\%", "%"),
    (r"\&", "&"),
    (r"\_", "_"),
    (r"\#", "#"),
    (r"\$", "$"),
    (r"\\", " "),
)


def _replace_braced(text: str, command: str, left: str, right: str) -> str:
    r"""Replace ``\command{body}`` with *left* + body + *right* (balanced braces)."""
    marker = "\\" + command
    out: list[str] = []
    pos = 0
    while (start := text.find(marker, pos)) != -1:
        if start > 0 and (text[start - 1].isalnum() or text[start - 1] in "\\}"):
            out.append(text[pos : start + len(marker)])
            pos = start + len(marker)
            continue
        brace = start + len(marker)
        if brace >= len(text) or text[brace] != "{":
            out.append(text[pos : start + len(marker)])
            pos = start + len(marker)
            continue
        depth = 0
        end: int | None = None
        for i in range(brace, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        if end is None:
            out.append(text[pos:])
            pos = len(text)
            break
        out.append(text[pos:start])
        out.append(left + text[brace + 1 : end] + right)
        pos = end + 1
    out.append(text[pos:])
    return "".join(out)


def _convert_segment(text: str) -> str:
    for command, left, right in _BRACED_COMMANDS:
        text = _replace_braced(text, command, left, right)
    # Old-style ``{\em text}`` / ``{\bf text}`` groups.
    text = re.sub(r"\{\\em\s+([^{}]+)\}", r"*\1*", text)
    text = re.sub(r"\{\\it\s+([^{}]+)\}", r"*\1*", text)
    text = re.sub(r"\{\\bf\s+([^{}]+)\}", r"**\1**", text)
    for macro, replacement in _ESCAPES:
        text = text.replace(macro, replacement)
    text = text.replace("~", " ")
    return re.sub(r"[ \t]{2,}", " ", text)


def latex_summary_to_markdown(text: str | None) -> str | None:
    r"""Return *text* with inline LaTeX macros rendered as Markdown, or None.

    Math spans are stashed with placeholders before macro conversion. Splitting
    on them instead would break the brace balance of a macro whose argument
    contains math (``\\emph{foo $x$ bar}``) and leak the raw command.
    """
    if not text:
        return text
    stashed: list[str] = []

    def stash(match: re.Match[str]) -> str:
        stashed.append(match.group(0))
        return f"\x00M{len(stashed) - 1}\x00"

    protected = _MATH_SPAN_RE.sub(stash, text)
    converted = _convert_segment(protected)
    for i, original in enumerate(stashed):
        converted = converted.replace(f"\x00M{i}\x00", original)
    return converted
