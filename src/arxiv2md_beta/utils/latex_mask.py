r"""Shared LaTeX "ignored material" mask: verbatim spans and comments.

Both the include resolver (``sources/latex/includes.py``) and the Pandoc
builder's scanners (``ir/builders/latex.py``: false conditionals, bibitem
numbering) must not interpret ``%``, ``\\begin``/``\\end`` or ``\\input``
tokens that sit inside verbatim material or a comment. Keeping one mask
implementation here stops the two layers from drifting apart (a bug fixed
in one copy but not the other).
"""

from __future__ import annotations

import re

# Verbatim material: the entire environment body is literal, so neither ``%``
# nor ``\begin``/``\end`` inside it mean anything to LaTeX.
_VERBATIM_ENV_RE = re.compile(r"\\begin\{(verbatim\*?|lstlisting|minted)\}.*?\\end\{\1\}", re.DOTALL)
# ``\verb|...|`` / ``\verb*+...+``: inline literal argument.
_VERB_RE = re.compile(r"\\verb\*?([^a-zA-Z\s])(.*?)\1", re.DOTALL)


def _backslash_run_length(line: str, i: int) -> int:
    """Number of consecutive backslashes immediately before index *i*."""
    j = i - 1
    run = 0
    while j >= 0 and line[j] == "\\":
        run += 1
        j -= 1
    return run


def build_latex_ignored_mask(tex: str) -> bytearray:
    r"""Byte mask marking positions that LaTeX would not interpret as markup.

    Two sources, in order (comment detection must skip verbatim material):

    - verbatim spans: ``verbatim``/``verbatim*``/``lstlisting``/``minted``
      environments and ``\\verb`` arguments — ``%`` and ``\\if`` are literal;
    - TeX comments: from the first unescaped ``%`` on a line to EOL. A ``%``
      preceded by an *even* backslash run starts a comment (``\\%`` is the
      literal percent, ``\\\\%`` is a control symbol plus a live comment).
    """
    mask = bytearray(len(tex))
    for pattern in (_VERBATIM_ENV_RE, _VERB_RE):
        for m in pattern.finditer(tex):
            for k in range(m.start(), min(m.end(), len(tex))):
                mask[k] = 1
    line_start = 0
    for line in tex.splitlines(keepends=True):
        for i, ch in enumerate(line):
            if ch != "%" or mask[line_start + i]:
                continue
            if _backslash_run_length(line, i) % 2 == 0:
                for k in range(line_start + i, line_start + len(line)):
                    mask[k] = 1
                break
        line_start += len(line)
    return mask
