"""LaTeX builder: Pandoc JSON AST → DocumentIR."""

from __future__ import annotations

import json
import logging
import re
from collections import deque
from pathlib import Path
from typing import Any, Literal, cast

from arxiv2md_beta.exceptions import BuilderError
from arxiv2md_beta.ir.blocks import (
    BlockQuoteIR,
    BlockUnion,
    CodeIR,
    FigureIR,
    HeadingIR,
    ListIR,
    ParagraphIR,
    RawBlockIR,
    RuleIR,
    TableIR,
)
from arxiv2md_beta.ir.builders._display_split import split_paragraph_at_display_math
from arxiv2md_beta.ir.builders._math_norm import (
    MBOX_TO_TEXT_RE,
    MULTI_SPACE_RE,
    NOLINEBREAK_RE,
    PERP_IN_MATH_RE,
    PERP_REPLACEMENT,
    TEXT_WITH_MACRO_MATH_RE,
    split_macro_math_in_text,
)
from arxiv2md_beta.ir.builders._shared import BIB_REF_RE, REF_FRAGMENT_RE
from arxiv2md_beta.ir.builders._table_spans import (
    MAX_COLSPAN,
    MAX_ROWSPAN,
    RawRow,
    clamp_span,
    expand_table_spans,
)
from arxiv2md_beta.ir.builders.base import IRBuilder
from arxiv2md_beta.ir.document import AuthorIR, DocumentIR, FootnoteIR, PaperMetadata, SectionIR
from arxiv2md_beta.ir.emitters.escapes import escape_html_attr
from arxiv2md_beta.ir.inlines import (
    BreakIR,
    EmphasisIR,
    ImageRefIR,
    InlineUnion,
    LinkIR,
    MathIR,
    RawInlineIR,
    SubscriptIR,
    SuperscriptIR,
    TextIR,
    inlines_to_plain_text,
)
from arxiv2md_beta.ir.resolvers import ImageResolver
from arxiv2md_beta.utils.latex_mask import build_latex_ignored_mask
from arxiv2md_beta.utils.text import macro_brace_group


def _pandoc_attrs_id(attrs: list[Any]) -> str:
    """Extract the element id from Pandoc Attr."""
    if isinstance(attrs, list) and len(attrs) > 0 and isinstance(attrs[0], str):
        return attrs[0]
    return ""


def _pandoc_node_c(node: Any) -> list[Any]:
    """Return the content list of a Pandoc node, format-agnostic.

    Pandoc JSON comes in two flavors: ``{"t": "...", "c": [...]}`` (typed dict)
    and a bare list ``[...]`` (compact form emitted by some pandoc versions for
    Table internals). Return ``c`` for dicts and the list itself for lists, so
    callers can index positionally without branching on format.
    """
    if isinstance(node, dict):
        c: Any = node.get("c")
        return c if isinstance(c, list) else []
    if isinstance(node, list):
        return node
    return []


def _pandoc_attrs_classes(attrs: list[Any]) -> list[str]:
    """Extract CSS classes from Pandoc Attr."""
    if isinstance(attrs, list) and len(attrs) > 1 and isinstance(attrs[1], list):
        return [str(c) for c in attrs[1]]
    return []


# Macro-definition keywords whose name token must follow on the same logical
# line. LaTeX tolerates a newline between the keyword and the name (the newline
# is absorbed as inter-token space), but Pandoc's LaTeX reader rejects a bare
# name token after a newline — e.g. ``\DeclareRobustCommand\n  \foo{...}`` raises
# "unexpected ..." and aborts the whole document parse (observed on arXiv
# 2603.04780 whose header.tex uses this form). Match the keyword plus optional
# ``*``, trailing spaces, a newline, leading spaces, lookahead to the name token
# (``\name`` or ``{...}``); join onto one line with a single space.
_DEF_KEYWORDS = (
    r"newcommand|renewcommand|providecommand|DeclareRobustCommand|"
    r"DeclareMathOperator|DeclarePairedDelimiter|DeclareMathSymbol|"
    r"DeclareMathDelimiter|DeclareDocumentCommand|NewDocumentCommand|"
    r"newcites|newenvironment"
)
_SPLIT_DEF_NAME_RE = re.compile(r"(\\(?:" + _DEF_KEYWORDS + r")\*?)[ \t]*\n[ \t]*(?=[\\{])")

# How many trailing ``}`` we'll append before ``\end{document}`` to close stray
# groups Pandoc can't recover from (see the retry loop in ``LaTeXBuilder.build``).
_MAX_UNCLOSED_GROUP_RETRIES = 25

# ``\label{eq:foo}`` leaked into a display-math string by Pandoc (align/equation
# environments). KaTeX treats it as an undefined control sequence.
_LABEL_IN_MATH_RE = re.compile(r"\\label\{[^}]*\}")

# ``\text{... math ...}`` after \mbox→\text translation may still contain math
# macros (\alpha etc.) when the source was ``\mbox{... at level $\alpha$}`` and
# Pandoc dropped the inner ``$``. KaTeX rejects math macros inside \text{}.
# Split the former ``$...$`` sub-expression back into math mode — the
# macro-flavored sibling of the HTML builder's dollar-based splitter (see
# ``_math_norm`` for why the two are distinct implementations).


# TeX glue primitives Pandoc's LaTeX reader aborts on (e.g. the end-part of a
# ``\newenvironment{proof}`` definition ``...\hfill$\square$\vskip\baselineskip``
# expands to ``\vskip`` inside the body, killing the whole parse with
# "unexpected \vskip expecting \end{document}"). ``\vskip``/``\hskip``/``\mskip``
# are spacing-only — dropping the token plus an optional ``{...}`` group is
# lossless. A bare trailing length/control-sequence (``\baselineskip``) is fine:
# Pandoc ignores unknown control sequences.
_GLUE_STRIP_RE = re.compile(r"\\(?:v|h|m)skip(?:\s*\{[^{}]*\})?")

# Style/template macros whose definition bodies contain TeX parameter
# placeholders (``#1``). Pandoc's LaTeX reader rejects ``#1`` outside a macro
# body it recognises, aborting the entire document ("unexpected #1",
# observed on 24/181 cached TeX sources). The definitions are presentation
# sugar only; dropping them lets Pandoc parse the article body.
_HOSTILE_MACRO_DEF_RE = re.compile(
    r"\\(?:newtcolorbox|renewtcolorbox|NewTColorBox|RenewTColorBox|newtcbox|renewtcbox|"
    r"newtcblisting|renewtcblisting|newtcbtheorem|DeclareTColorBox|newcolumntype|"
    r"algrenewcommand|algnewcommand)\b"
)
_DEF_WITH_PARAMS_RE = re.compile(r"\\def\s*(\\[A-Za-z@]+)")


def _clamp_heading_level(raw_level: int) -> int:
    r"""Clamp a Pandoc header level into ``HeadingIR``'s 1–6 range, +1-shifted.

    Pandoc emits level 0 for ``\\part``/``\\chapter`` and levels ≥ 6 for deep
    ``\\subsubsection`` nesting; ``HeadingIR.level`` is ``Field(ge=1, le=6)``,
    so an unclamped nested Header crashed validation (pydantic ValidationError)
    and drifted the ``#`` depth for the same ``\\section`` depending on whether
    it landed top-level or inside a Div/BlockQuote (audit6 B3).
    """
    return max(1, min(6, raw_level + 1))


def _ref_entry_placeholder() -> ParagraphIR:
    """Placeholder for a bibliography slot whose content could not be parsed.

    The slot still occupies a reference number; dropping it would shift every
    later inline ``[N]`` citation onto the wrong entry (audit4 P2, audit5 G1-6).
    """
    return ParagraphIR(inlines=[TextIR(text="[reference entry could not be parsed]")])


# TeX conditionals with a statically-false literal condition. Pandoc does NOT
# evaluate ``\if0...\fi`` / ``\iffalse...\fi`` (it keeps BOTH branches), so a
# disabled block that carries unbalanced ``\begin{enumerate}``/``\end{...}``
# makes Pandoc report a bogus ``\end{document}`` error at the end of the file.
# arXiv sources use ``\if0`` as the "comment out this chunk" idiom (verified on
# 1501.01332). We strip the whole false block (keeping the ``\else``/``\or``
# branch, which is what real TeX would typeset).
_IF_TOKEN_RE = re.compile(r"\\unless\s*\\if[a-zA-Z@0-9]*|\\if[a-zA-Z@0-9]*")
_SCAN_TOKEN_RE = re.compile(r"\\unless\s*\\if[a-zA-Z@0-9]*|\\if[a-zA-Z@0-9]*|\\else|\\or|\\fi")

# Regions whose content is literal, not TeX control flow (verbatim-like
# environments, \verb arguments, comments) are handled by the shared mask in
# arxiv2md_beta.utils.latex_mask (audit5 C4; single-sourced with the include
# resolver so the two layers cannot drift).

logger = logging.getLogger(__name__)


def _build_ignored_mask(tex: str) -> bytearray:
    r"""Byte mask marking positions the conditional scanner must not inspect.

    Delegates to :func:`arxiv2md_beta.utils.latex_mask.build_latex_ignored_mask`
    (verbatim spans first, then TeX comments).
    """
    return build_latex_ignored_mask(tex)


def _is_false_conditional(token: str) -> bool:
    r"""True when *token* is a conditional Pandoc can't evaluate and TeX reads as false.

    ``\if0<X>`` for X != 0 is false (compares "0" with X); ``\if00`` compares
    0==0 (true) and is left alone.
    """
    if token == r"\iffalse":
        return True
    return token.startswith(r"\if0") and not token.startswith(r"\if00")


def _next_unignored_match(pattern: re.Pattern[str], tex: str, start: int, ignored: bytearray) -> re.Match[str] | None:
    """Next regex match whose start position the mask does not ignore."""
    m = pattern.search(tex, start)
    while m is not None and ignored[m.start()]:
        m = pattern.search(tex, m.end())
    return m


def _strip_false_conditionals(tex: str) -> str:
    r"""Remove ``\\if0 ... [\\else ...] \fi`` / ``\\iffalse ... \fi`` blocks.

    Nesting-aware (any ``\\if`` variant increments the depth, matching ``\fi``
    decrements it) and keeps the ``\\else``/``\\or`` branch when present, since
    real TeX would typeset exactly that. Blocks whose condition is not a
    statically-false literal are left untouched (Pandoc evaluates ``\newif``
    conditionals itself). Scanning advances match-to-match with slice
    appends instead of one Python loop iteration per character.
    """
    out: list[str] = []
    ignored = _build_ignored_mask(tex)
    pos = 0  # start of the not-yet-emitted slice
    m = _next_unignored_match(_IF_TOKEN_RE, tex, 0, ignored)
    while m is not None:
        if not _is_false_conditional(m.group(0)):
            m = _next_unignored_match(_IF_TOKEN_RE, tex, m.end(), ignored)
            continue
        i, j = m.start(), m.end()
        depth = 1
        else_start: int | None = None
        block_end: int | None = None  # position just past the closing ``\fi``
        while depth > 0:
            # Tokens inside comments/verbatim are literal text, not flow.
            mm = _next_unignored_match(_SCAN_TOKEN_RE, tex, j, ignored)
            if mm is None:
                break
            tok = mm.group(0)
            if tok in (r"\else", r"\or"):
                if depth == 1:
                    else_start = mm.end()
            elif tok == r"\fi":
                depth -= 1
                if depth == 0:
                    block_end = mm.end()
                    break
            else:
                depth += 1
            j = mm.end()
        if block_end is not None:
            # Everything before the block, then only the ``\else``/``\or``
            # branch (minus the ``\fi``) when one exists.
            out.append(tex[pos:i])
            if else_start is not None:
                out.append(tex[else_start : block_end - len(r"\fi")])
            pos = block_end
            m = _next_unignored_match(_IF_TOKEN_RE, tex, pos, ignored)
        else:
            # Unterminated (the matching \fi may sit in a comment or
            # verbatim text). Dropping "the rest of the document" was
            # audit5 C4's silent data loss; keep the text instead.
            logger.warning(
                "Unterminated %s block left as-is (no matching \\fi outside comments/verbatim)",
                m.group(0),
            )
            m = _next_unignored_match(_IF_TOKEN_RE, tex, m.end(), ignored)
    out.append(tex[pos:])
    return "".join(out)


def _strip_glue_primitives(tex: str) -> str:
    r"""Remove ``\vskip``/``\hskip``/``\mskip`` outside verbatim material.

    Same ``_build_ignored_mask`` protection as ``_strip_false_conditionals``:
    an unmasked ``re.sub`` rewrote the literals inside verbatim/lstlisting
    code samples, silently corrupting them (audit6 B11).
    """
    ignored = _build_ignored_mask(tex)
    out: list[str] = []
    pos = 0
    for m in _GLUE_STRIP_RE.finditer(tex):
        if ignored[m.start()]:
            continue
        out.append(tex[pos : m.start()])
        pos = m.end()
    out.append(tex[pos:])
    return "".join(out)


def _balanced_bracket_end(tex: str, start: int) -> int | None:
    """Index just past the ``]`` matching ``tex[start] == '['``, honouring ``{}``.

    ``tex.find("]")`` stopped at a ``]`` inside an optional argument's brace
    group (``[2][title={x [y]}]``), leaving a dangling ``}]{...}`` body that
    made Pandoc abort.
    """
    depth = 0
    i = start + 1
    while i < len(tex):
        c = tex[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        elif c == "]" and depth == 0:
            return i + 1
        i += 1
    return None


def _drop_hostile_macro_definitions(tex: str) -> str:
    """Remove style-macro definitions Pandoc cannot parse (``#1`` bodies)."""
    ignored = _build_ignored_mask(tex)
    out: list[str] = []
    pos = 0
    for m in _HOSTILE_MACRO_DEF_RE.finditer(tex):
        if ignored[m.start()]:
            continue
        j = m.end()
        end = j
        while True:
            k = j
            while k < len(tex) and tex[k] in " \t\r\n":
                k += 1
            if k < len(tex) and tex[k] == "{":
                group = macro_brace_group(tex, k)
                if group is None:
                    break
                end = j = group[1] + 1
            elif k < len(tex) and tex[k] == "[":
                close = _balanced_bracket_end(tex, k)
                if close is None:
                    break
                end = j = close
            else:
                break
        if end > m.end():
            out.append(tex[pos : m.start()])
            pos = end
    out.append(tex[pos:])
    return "".join(out)


def _rewrite_delimited_defs(tex: str) -> str:
    r"""Rewrite ``\def\name#1#2\relax{body}`` as ``\newcommand{\name}[2]{body}``.

    Pandoc supports ``\newcommand`` but aborts on delimited ``\def``
    parameters. The body (with its ``#N`` placeholders) is preserved.
    """
    ignored = _build_ignored_mask(tex)
    out: list[str] = []
    pos = 0
    for m in _DEF_WITH_PARAMS_RE.finditer(tex):
        if ignored[m.start()]:
            continue
        brace = tex.find("{", m.end())
        if brace < 0:
            continue
        params = tex[m.end() : brace]
        count = len(re.findall(r"#[1-9]", params))
        if count == 0:
            continue
        group = macro_brace_group(tex, brace)
        if group is None:
            continue
        _open, close = group
        body = tex[brace : close + 1]
        out.append(tex[pos : m.start()])
        out.append(f"\\newcommand{{{m.group(1)}}}[{count}]{body}")
        pos = close + 1
    out.append(tex[pos:])
    return "".join(out)


def _sanitize_tex_for_pandoc(tex_content: str) -> str:
    r"""Normalize LaTeX that Pandoc's reader rejects but LaTeX accepts.

    Applied after ``\input`` resolution, immediately before the Pandoc call in
    :meth:`LaTeXBuilder.build`. Current fix-ups:

    * Macro-definition families whose name token sits on the line *after* the
      keyword (``\DeclareRobustCommand\n  \foo{...}``) — otherwise Pandoc aborts
      with a misleading "expecting end of input" at line 1.
    * TeX glue primitives ``\vskip``/``\hskip``/``\mskip`` (see
      ``_strip_glue_primitives``).
    * Statically-false conditionals ``\if0``/``\iffalse`` (see
      ``_strip_false_conditionals``).
    * Style-macro definitions with ``#N`` bodies (``\newtcolorbox`` &
      friends) and delimited ``\def`` parameters — both abort the parse.

    Parameters
    ----------
    tex_content : str
        Expanded LaTeX content.

    Returns:
    -------
    str
        Sanitized content (same text unless a fix-up applied).
    """
    tex = _SPLIT_DEF_NAME_RE.sub(r"\1 ", tex_content)
    tex = _drop_hostile_macro_definitions(tex)
    tex = _rewrite_delimited_defs(tex)
    tex = _strip_glue_primitives(tex)
    tex = _strip_false_conditionals(tex)
    return tex


def _collect_inline_images(inlines: list, out: list[ImageRefIR]) -> None:
    """Collect every ImageRefIR reachable from *inlines* (through Link/Span/...)."""
    for inline in inlines:
        if isinstance(inline, ImageRefIR):
            out.append(inline)
        nested = getattr(inline, "inlines", None)
        if nested:
            _collect_inline_images(list(nested), out)


class LaTeXBuilder(IRBuilder):
    r"""Build a :class:`DocumentIR` from LaTeX source via Pandoc JSON AST.

    Parameters
    ----------
    image_resolver : ImageResolver | None
        Resolves ``\\includegraphics`` paths/names to local processed image
        paths; pass ``ImageResolver(path_map={...})`` for map-based lookup
        (keys: original path, filename, or stem).
    """

    def __init__(
        self,
        image_resolver: ImageResolver | None = None,
        include_anchors: bool | None = None,
    ) -> None:
        self._image_resolver = image_resolver or ImageResolver()
        # Footnote state — flushed at block boundaries. Definitions collect on
        # ``_footnote_defs`` and ride out on ``DocumentIR.footnotes`` so the
        # MarkdownEmitter can emit real ``[^N]:`` definitions (audit6 B2);
        # previously the content blocks were appended right after the marker,
        # leaving every ``[^N]`` dangling.
        self._pending_footnotes: deque[tuple[int, list[dict]]] = deque()
        self._footnote_counter: int = 0
        self._footnote_defs: list[FootnoteIR] = []
        # Span ``<a id>`` anchors are emitted only when the output wants them,
        # same flag the MarkdownEmitter honors (audit6 B17).
        if include_anchors is None:
            from arxiv2md_beta.config import get_settings

            include_anchors = get_settings().output.include_anchors
        self._include_anchors = include_anchors
        # base_dir for extension probing when an image src is extensionless
        # (LaTeX ``\includegraphics`` allows omitting the extension).
        self._base_dir: Path | None = None
        self._images_subdir = "images"
        # citation key → 1-based reference number, built from ``\bibitem{}``
        # order in the source. Populated in ``build()``.
        self._cite_key_to_num: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def build(self, source: Any, **kwargs: Any) -> DocumentIR:
        r"""Parse LaTeX *source* and return a :class:`DocumentIR`.

        Parameters
        ----------
        source : str
            Expanded LaTeX content (after ``\\input``/``\\include`` resolution).
        **kwargs : Any
            * ``arxiv_id``: str – arXiv identifier.
            * ``title``: str | None – pre-extracted title.
            * ``authors``: list[str] | None – pre-extracted author names.
         * ``abstract``: str | None – pre-extracted abstract text.
         * ``base_dir``: Path | None – directory for relative-path resolution
           (forwarded to pandoc).
         * ``images_subdir``: str – output subdirectory for images (default
           ``"images"``); used for extension-probe fallback paths.

        Returns:
        -------
        DocumentIR
        """
        arxiv_id = kwargs.get("arxiv_id", "")
        title: str | None = kwargs.get("title")
        authors: list[str] = kwargs.get("authors") or []
        abstract_text: str | None = kwargs.get("abstract")

        # Per-build footnote state (a builder instance may serve several
        # build() calls in tests).
        self._pending_footnotes.clear()
        self._footnote_counter = 0
        self._footnote_defs = []

        tex_content = cast("str", source)
        base_dir = kwargs.get("base_dir")
        self._base_dir = Path(base_dir) if base_dir else None
        self._images_subdir = str(kwargs.get("images_subdir") or "images")

        # Normalize LaTeX constructs Pandoc rejects but LaTeX accepts (e.g. a
        # macro name on the line after ``\DeclareRobustCommand``). Without this
        # Pandoc aborts the whole parse. Must run BEFORE bibitem numbering:
        # ``\if0``-commented ``\bibitem`` lines are stripped here and must not
        # occupy reference numbers.
        tex_content = _sanitize_tex_for_pandoc(tex_content)

        # Build citation key → reference-number map from ``\bibitem{key}`` order.
        # The bibliography environment lists entries in reference order, so the
        # Nth ``\bibitem`` is reference [N]. Used by the Cite handler to render
        # ``\cite{key}`` as ``[N]`` instead of leaking the raw key.
        self._cite_key_to_num = self._extract_bibitem_numbers(tex_content)

        # Convert LaTeX → Pandoc JSON AST
        try:
            import pypandoc
        except ImportError as e:
            from arxiv2md_beta.exceptions import ParserNotAvailableError

            raise ParserNotAvailableError(
                "pypandoc is required for LaTeX parsing. Install it with: pip install pypandoc"
            ) from e

        # Convert LaTeX → Pandoc JSON AST. arXiv sources sometimes carry an
        # unclosed ``{`` group (LaTeX only warns "\end occurred inside a group";
        # Pandoc aborts with "unexpected \end" at ``\end{document}``). The group
        # is transparent to Pandoc's block output, so closing it with a ``}``
        # before ``\end{document}`` recovers the whole document. Retry a few
        # times; 25 balances any real paper.
        json_str: str | None = None
        last_error: Exception | None = None
        for _ in range(_MAX_UNCLOSED_GROUP_RETRIES):
            try:
                json_str = pypandoc.convert_text(tex_content, "json", format="latex", extra_args=["--wrap=none"])
                break
            except RuntimeError as e:
                last_error = e
                if "unexpected \\end" not in str(e):
                    break  # not the unclosed-group failure mode; surface as-is
                if r"\end{document}" not in tex_content:
                    break  # nothing to anchor the closing brace to
                tex_content = tex_content.replace(r"\end{document}", "}" + r"\end{document}", 1)
            except OSError as e:
                raise BuilderError(f"Failed to convert LaTeX (pandoc not found?): {e}") from e

        if json_str is None:
            raise BuilderError(f"Failed to convert LaTeX to Pandoc AST: {last_error}") from last_error

        ast = json.loads(json_str)
        blocks: list[dict] = ast.get("blocks", [])

        # Try to read metadata from Pandoc meta if not provided
        meta = ast.get("meta", {})
        if not title:
            title = self._meta_to_text(meta.get("title"))
        if not authors:
            extracted_authors = self._meta_to_authors(meta.get("author"))
            if extracted_authors:
                authors = extracted_authors
        if not abstract_text:
            abstract_text = self._meta_to_text(meta.get("abstract"))

        # Build sections from all blocks. The bibliography (a Pandoc Div with
        # class ``thebibliography``) is turned into a "References" section by
        # ``_build_sections`` so ``split_ir_sections`` can route it to the
        # References.md sidecar — matching the HTML builder contract (where
        # references stay in ``doc.sections`` (there is no separate bibliography field).
        sections, leading_blocks = self._build_sections(blocks)

        # Pandoc places \begin{abstract} content in meta.abstract (a string),
        # not in the block stream. Synthesize blocks so the MarkdownEmitter
        # (which walks doc.abstract) emits it — otherwise the abstract is
        # silently dropped from IR output. Prefer rebuilding from the meta
        # inlines: the flat string lost math delimiters and \cite nodes when
        # re-emitted as plain text.
        abstract_blocks = self._abstract_blocks(meta.get("abstract"))
        if not abstract_blocks and abstract_text:
            abstract_blocks = [ParagraphIR(inlines=[TextIR(text=abstract_text)])]

        author_irs = [AuthorIR(name=a) for a in authors]
        return DocumentIR(
            metadata=PaperMetadata(
                arxiv_id=arxiv_id,
                title=title,
                authors=author_irs,
                abstract_text=abstract_text,
                parser="latex",
            ),
            abstract=abstract_blocks,
            # Pre-header content (non-standard abstracts, dedications,
            # equal-contribution notes) used to be discarded (audit6 B13);
            # it lands in front matter instead, emitted before the abstract.
            front_matter=self._blocks_from_pandoc(leading_blocks),
            sections=sections,
            footnotes=self._footnote_defs,
        )

    # ------------------------------------------------------------------
    # Pandoc meta → plain text
    # ------------------------------------------------------------------

    def _abstract_blocks(self, meta_value: Any) -> list[BlockUnion]:
        """Rich IR for ``meta.abstract``: MetaInlines as one Para, MetaBlocks as-is."""
        if not isinstance(meta_value, dict):
            return []
        kind = meta_value.get("t")
        payload = meta_value.get("c", [])
        if kind == "MetaInlines":
            return self._blocks_from_pandoc([{"t": "Para", "c": payload if isinstance(payload, list) else []}])
        if kind == "MetaBlocks":
            return self._blocks_from_pandoc(payload if isinstance(payload, list) else [])
        return []

    @staticmethod
    def _meta_to_text(meta_value: Any) -> str | None:
        """Convert a Pandoc MetaValue (JSON form) to plain text."""
        if not meta_value:
            return None
        # MetaInlines: {"t": "MetaInlines", "c": [inlines...]}
        if isinstance(meta_value, dict) and meta_value.get("t") == "MetaInlines":
            return LaTeXBuilder._raw_inlines_to_text(meta_value.get("c", []))
        # MetaBlocks: {"t": "MetaBlocks", "c": [blocks...]}
        if isinstance(meta_value, dict) and meta_value.get("t") == "MetaBlocks":
            parts: list[str] = []
            for blk in meta_value.get("c", []):
                txt = LaTeXBuilder._blocks_to_plain_text([blk])
                if txt:
                    parts.append(txt)
            return " ".join(parts) if parts else None
        # MetaString: {"t": "MetaString", "c": "string"}
        if isinstance(meta_value, dict) and meta_value.get("t") == "MetaString":
            return str(meta_value.get("c", ""))
        if isinstance(meta_value, str):
            return meta_value
        return str(meta_value)

    @staticmethod
    def _meta_to_authors(meta_value: Any) -> list[str]:
        """Convert a Pandoc MetaValue for authors to a list of name strings."""
        if not meta_value:
            return []
        # MetaList: {"t": "MetaList", "c": [...]}
        if isinstance(meta_value, dict) and meta_value.get("t") == "MetaList":
            return [name for item in meta_value.get("c", []) if (name := LaTeXBuilder._meta_to_text(item))]
        text = LaTeXBuilder._meta_to_text(meta_value)
        if not text:
            return []
        # Split by \and
        return [a.strip() for a in re.split(r"\\and|\\AND", text) if a.strip()]

    # ------------------------------------------------------------------
    # Block-level conversion
    # ------------------------------------------------------------------

    def _build_sections(self, blocks: list[dict]) -> tuple[list[SectionIR], list[dict]]:
        """Split a flat list of Pandoc blocks into (flat sections, pre-header blocks).

        Parent-child hierarchy is built separately by _build_section_hierarchy.
        Sections are appended in document order; the bibliography Div
        (thebibliography) is materialized as a top-level References section so
        split_ir_sections can route it to the sidecar. Blocks appearing before
        the first header are returned separately so the caller can rescue them
        into front matter instead of silently dropping them (audit6 B13).
        """
        sections: list[SectionIR] = []
        leading_blocks: list[dict] = []
        saw_header = False

        current_blocks: list[dict] = []
        current_header: tuple[int, str, str, bool] | None = None  # level, title, anchor, unnumbered

        def _flush_section() -> SectionIR | None:
            nonlocal current_blocks, current_header
            if current_header is None:
                # Only blocks BEFORE the first header are rescued (audit6
                # B13: real content — non-standard abstract, dedication,
                # equal-contribution notes — used to be dropped here); the
                # caller turns them into front matter. Post-bibliography
                # leftovers keep the tail fallback at the bottom of this
                # method, and a document with no headers at all keeps its
                # single unnamed level-1 section.
                if not saw_header and current_blocks:
                    leading_blocks.extend(current_blocks)
                    current_blocks = []
                return None
            level, title, anchor, unnumbered = current_header
            sec = SectionIR(
                title=title or "",
                level=level,
                anchor=anchor if anchor else None,
                unnumbered=unnumbered,
                blocks=self._blocks_from_pandoc(current_blocks),
            )
            current_blocks = []
            current_header = None
            return sec

        for blk in blocks:
            t = blk.get("t")
            if t == "Header":
                c: Any = blk.get("c", [1, ["", [], []], []])
                raw_level = c[0] if isinstance(c, list) and len(c) > 0 else 1
                level = _clamp_heading_level(raw_level)
                attrs = c[1] if isinstance(c, list) and len(c) > 1 else ["", [], []]
                anchor = _pandoc_attrs_id(attrs)
                classes = _pandoc_attrs_classes(attrs)
                inlines = self._inlines_from_pandoc(c[2]) if len(c) > 2 else []
                title = self._inlines_to_plain_text(inlines)
                unnumbered = "unnumbered" in classes

                sec = _flush_section()
                if sec:
                    sections.append(sec)

                saw_header = True
                current_header = (level, title, anchor, unnumbered)
            elif self._is_thebibliography_div(blk):
                c_list = blk.get("c", [["", [], []], []])
                inner = c_list[1] if isinstance(c_list, list) and len(c_list) > 1 else []
                inner_blocks = inner if isinstance(inner, list) else []

                # Build a bullet list from bibliography entries so the
                # MarkdownEmitter renders ``- Author. Title. …`` instead of
                # plain paragraphs — matching ar5iv HTML output.
                # Pandoc sometimes emits a leading bibitem-label Para (e.g.
                # ``10`` for ``\\bibitem[10]{key}``); skip those so the list
                # doesn't start with a stray ``- 10``.
                ref_items: list[list[BlockUnion]] = []
                for ref_blk in inner_blocks:
                    ref_ir = self._block_from_pandoc(ref_blk)
                    if ref_ir is None or (
                        isinstance(ref_ir, ParagraphIR) and not self._inlines_to_plain_text(ref_ir.inlines).strip()
                    ):
                        # The entry still occupies a reference number: dropping
                        # it would shift every later inline [N] citation onto
                        # the wrong entry (audit4 P2; audit5 G1-6 extends the
                        # placeholder to all unparseable slots, not just
                        # ref_ir=None). Numeric-only label paragraphs keep
                        # their printed number as the slot content.
                        ref_items.append([_ref_entry_placeholder()])
                        continue
                    if isinstance(ref_ir, list):
                        non_empty = [
                            b
                            for b in ref_ir
                            if not (
                                isinstance(b, ParagraphIR)
                                and (
                                    not b.inlines
                                    or re.match(r"^\d+\s*$", self._inlines_to_plain_text(b.inlines).strip())
                                )
                            )
                        ]
                        # A Div-wrapped entry whose children all filter away
                        # still holds a reference number (audit5 G1-6).
                        ref_items.append(non_empty if non_empty else [_ref_entry_placeholder()])
                    else:
                        ref_items.append([ref_ir])
                ref_list = ListIR(
                    ordered=False,
                    items=ref_items,
                )

                # Flush any pending section before creating References.
                # This handles the common case where a section (e.g.
                # Acknowledgements) appears between the last body heading
                # and the bibliography.
                sec = _flush_section()
                if sec:
                    sections.append(sec)

                # Always create a "References" section with the bibliography
                # list, regardless of whether a header preceded the Div.
                sections.append(
                    SectionIR(
                        title="References",
                        level=2,
                        unnumbered=True,
                        blocks=[ref_list],
                    )
                )
                current_header = None
                current_blocks = []
            else:
                current_blocks.append(blk)

        sec = _flush_section()
        if sec:
            sections.append(sec)
        elif current_blocks and sections:
            # Trailing content after the bibliography (e.g. acknowledgements
            # text following thebibliography with no later header):
            # _flush_section returns None there, which used to silently drop
            # the blocks (audit4 P2). Only when a References section already
            # exists — the no-headings-at-all orphan case is handled below.
            sections.append(
                SectionIR(
                    title="",
                    level=2,
                    unnumbered=True,
                    blocks=self._blocks_from_pandoc(current_blocks),
                )
            )
            current_blocks = []
        if not sections and (current_blocks or leading_blocks):
            # No headers at all: keep the historical single unnamed level-1
            # section — the front-matter rescue only applies when real
            # sections exist, otherwise the sections tree and
            # split_ir_sections would see an empty document.
            sections.append(
                SectionIR(
                    title="",
                    level=1,
                    blocks=self._blocks_from_pandoc([*leading_blocks, *current_blocks]),
                )
            )
            leading_blocks = []
            current_blocks = []

        sections = self._build_section_hierarchy(sections)
        return sections, leading_blocks

    @staticmethod
    def _build_section_hierarchy(flat_sections: list[SectionIR]) -> list[SectionIR]:
        """Build parent-child relationships from section levels."""
        result: list[SectionIR] = []
        stack: list[SectionIR] = []

        for sec in flat_sections:
            while stack and stack[-1].level >= sec.level:
                stack.pop()
            if stack:
                stack[-1].children.append(sec)
            else:
                result.append(sec)
            stack.append(sec)

        return result

    # ------------------------------------------------------------------
    # Bibliography / citation helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_bibitem_numbers(tex_content: str) -> dict[str, int]:
        r"""Parse ``\\bibitem{key}`` commands and return a key to 1-based-number map.

        The bibliography lists entries in citation-number order, so the
        *N*-th ``\\bibitem`` in the source is reference [*N*].
        """
        pattern = re.compile(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}")
        # Commented-out \bibitem entries used to take a number, shifting every
        # later citation (a commented "dead" entry made \cite{b} render [3]
        # with only two references). Reuse the verbatim/comment mask.
        ignored = _build_ignored_mask(tex_content)
        mapping: dict[str, int] = {}
        n = 0
        for m in pattern.finditer(tex_content):
            if ignored[m.start()]:
                continue
            n += 1
            key = m.group(1)
            if key not in mapping:
                mapping[key] = n
        return mapping

    @staticmethod
    def _is_thebibliography_div(blk: dict) -> bool:
        """Return True if *blk* is a Pandoc Div with class ``thebibliography``."""
        if blk.get("t") != "Div":
            return False
        c: Any = blk.get("c", [])
        if not isinstance(c, list) or len(c) == 0:
            return False
        attrs = c[0]
        if isinstance(attrs, list) and len(attrs) > 1:
            classes = attrs[1]
            if isinstance(classes, list) and "thebibliography" in classes:
                return True
        return False

    @staticmethod
    def _is_raw_cite_command(content: str) -> bool:
        """Return True if *content* is a raw LaTeX cite-like command."""
        return bool(re.match(r"\\(?:nocite|cite[a-zA-Z]*)\*?\{", content.strip()))

    def _blocks_from_pandoc(self, blocks: list[dict]) -> list[BlockUnion]:
        """Convert a list of Pandoc block dicts to IR blocks."""
        result: list[BlockUnion] = []
        for blk in blocks:
            ir_block = self._block_from_pandoc(blk)
            if ir_block is not None:
                if isinstance(ir_block, list):
                    result.extend(ir_block)
                else:
                    result.append(ir_block)
            # Flush any pending footnotes generated by inline elements
            # in this block.
            while self._pending_footnotes:
                fn_num, fn_raw_blocks = self._pending_footnotes.popleft()
                # Convert footnote blocks without recursion to avoid
                # re-entrant flush issues.
                fn_ir_blocks: list[BlockUnion] = []
                for fb in fn_raw_blocks:
                    fb_ir = self._block_from_pandoc(fb)
                    if fb_ir is not None:
                        if isinstance(fb_ir, list):
                            fn_ir_blocks.extend(fb_ir)
                        else:
                            fn_ir_blocks.append(fb_ir)
                # audit6 B2: the definition blocks ride on the document
                # (DocumentIR.footnotes); the MarkdownEmitter renders them as
                # ``[^N]:`` lines at document end. Appending them to the block
                # stream here used to blend the content into body text while
                # the ``[^N]`` reference stayed undefined.
                self._footnote_defs.append(FootnoteIR(number=fn_num, blocks=fn_ir_blocks))
        return result

    def _split_display_math_paragraph(self, inlines: list[InlineUnion]) -> BlockUnion | list[BlockUnion]:
        r"""Split a paragraph's inlines at display-math inlines (shared impl).

        Pandoc places ``\begin{align}``/``$$`` display math INSIDE a Para as a
        DisplayMath inline (possibly nested inside an emphasis container); the
        HTML builder routes display equations to ``EquationIR`` blocks instead.
        Splitting here keeps both parser paths' IR shape consistent so the
        shared MarkdownEmitter renders display math on its own ``$$...$$`` block
        rather than mid-paragraph — mid-paragraph ``$$`` is absorbed into the
        surrounding text and breaks KaTeX/MathJax.
        """
        blocks = split_paragraph_at_display_math(inlines)
        return blocks[0] if len(blocks) == 1 else blocks

    def _block_from_pandoc(self, blk: dict) -> BlockUnion | list[BlockUnion] | None:
        """Convert a single Pandoc block dict to an IR block."""
        t = blk.get("t", "")
        c: Any = blk.get("c", [])

        if t == "Para" or t == "Plain":
            inlines = self._inlines_from_pandoc(c) if isinstance(c, list) else []
            return self._split_display_math_paragraph(inlines)
        elif t == "Header":
            c_list: list[Any] = c if isinstance(c, list) else [1, ["", [], []], []]
            raw_level = c_list[0] if len(c_list) > 0 else 1
            anchor = _pandoc_attrs_id(c_list[1])
            inlines = self._inlines_from_pandoc(c_list[2] if len(c_list) > 2 else [])
            return HeadingIR(
                # Same clamp as the top-level branch: a nested Header with a
                # raw level (pandoc emits 0 for \part/\chapter) used to raise
                # HeadingIR's ValidationError and kill the whole build
                # (audit6 B3).
                level=_clamp_heading_level(raw_level),
                inlines=inlines,
                anchor=anchor if anchor else None,
            )
        elif t == "CodeBlock":
            # Pandoc's shape is [attr, text]; the language lives in the attr
            # classes, never as a separate element. The old reading assumed
            # [attr, lang, text], so every verbatim body landed in
            # ``language`` with empty text — the emitter then glued the
            # content onto the opening fence as an info-string and the code
            # vanished from the output (audit5 adversarial corpus).
            c_list = c if isinstance(c, list) else []
            if len(c_list) >= 2 and isinstance(c_list[0], list):
                attrs, code = c_list[0], str(c_list[1])
            else:
                attrs, code = ["", [], []], str(c_list[0]) if c_list else ""
            anchor = _pandoc_attrs_id(attrs)
            classes = _pandoc_attrs_classes(attrs)
            language = classes[0] if classes else None
            return CodeIR(
                language=language,
                text=code,
                anchor=anchor if anchor else None,
            )
        elif t == "BlockQuote":
            inner = self._blocks_from_pandoc(c if isinstance(c, list) else [])
            return BlockQuoteIR(
                blocks=inner,
            )
        elif t == "OrderedList":
            items_list = c[1] if isinstance(c, list) and len(c) > 1 else c if isinstance(c, list) else []
            items_structure: list[list[BlockUnion]] = []
            for item in items_list:
                item_blocks = self._blocks_from_pandoc(item if isinstance(item, list) else [])
                items_structure.append(item_blocks)
            # c[0] is pandoc's ListAttributes [start, style, delimiter]; the
            # start number was dropped and continued lists restarted at 1
            # (audit5 G1-3).
            start: int | None = None
            if isinstance(c, list) and c and isinstance(c[0], list) and c[0]:
                try:
                    parsed_start = int(c[0][0])
                except (TypeError, ValueError):
                    parsed_start = 1
                if parsed_start != 1:
                    start = parsed_start
            return ListIR(
                ordered=True,
                start=start,
                items=items_structure,
            )
        elif t == "BulletList":
            items_list = c if isinstance(c, list) else []
            items_structure = []
            for item in items_list:
                item_blocks = self._blocks_from_pandoc(item if isinstance(item, list) else [])
                items_structure.append(item_blocks)
            return ListIR(
                ordered=False,
                items=items_structure,
            )
        elif t == "DefinitionList":
            # Pandoc \begin{description}: list of [term_inlines, [def_blocks]].
            # Unhandled, it fell through to the RawBlock marker and the whole
            # description list content vanished from the output (arXiv
            # 2602.14778 and 7/181 cached TeX sources).
            entries = c if isinstance(c, list) else []
            def_items: list[list[BlockUnion]] = []
            for entry in entries:
                if not isinstance(entry, list) or len(entry) < 2:
                    continue
                term = self._inlines_from_pandoc(entry[0] if isinstance(entry[0], list) else [])
                defs = entry[1] if isinstance(entry[1], list) else []
                def_item_blocks: list[BlockUnion] = []
                if term:
                    def_item_blocks.append(ParagraphIR(inlines=[EmphasisIR(style="bold", inlines=term)]))
                for definition in defs:
                    def_item_blocks.extend(self._blocks_from_pandoc(definition if isinstance(definition, list) else []))
                if def_item_blocks:
                    def_items.append(def_item_blocks)
            return ListIR(items=def_items) if def_items else None
        elif t == "Table":
            return self._build_table_from_pandoc(c)
        elif t == "Figure":
            return self._build_figure_from_pandoc(c)
        elif t in ("HorizontalRule",):
            return RuleIR()
        elif t == "Div":
            attrs = c[0] if isinstance(c, list) and len(c) > 0 else ["", [], []]
            inner_blocks = c[1] if isinstance(c, list) and len(c) > 1 else []
            anchor = _pandoc_attrs_id(attrs)
            div_blocks = self._blocks_from_pandoc(inner_blocks if isinstance(inner_blocks, list) else [])
            if anchor:
                # Mark only the FIRST child: the id denotes where the Div
                # starts. Spreading it onto every anchorless child emitted a
                # duplicate ``<a id>`` per block (audit5 G1-7).
                for b in div_blocks:
                    if not b.anchor:
                        b.anchor = anchor
                        break
            return div_blocks if len(div_blocks) > 0 else None
        elif t == "RawBlock":
            fmt = str(c[0]) if isinstance(c, list) and len(c) > 0 else "latex"
            content = str(c[1]) if isinstance(c, list) and len(c) > 1 else ""
            return RawBlockIR(
                format=cast("Literal['html', 'latex', 'markdown']", fmt if fmt in ("html", "latex") else "latex"),
                content=content,
            )
        elif t == "LineBlock":
            inlines_list = c if isinstance(c, list) else []
            all_inlines: list[InlineUnion] = []
            for line in inlines_list:
                line_inlines = self._inlines_from_pandoc(line if isinstance(line, list) else [])
                if all_inlines:
                    all_inlines.append(BreakIR())
                all_inlines.extend(line_inlines)
            return ParagraphIR(
                inlines=all_inlines,
            )
        elif t == "Null":
            return None
        else:
            # Unknown block type: emit a Markdown comment marker instead of
            # json.dumps(blk), which previously leaked raw JSON into the
            # rendered Markdown. The comment keeps the block visible for
            # debugging without corrupting the document.
            return RawBlockIR(
                format="markdown",
                content=f"<!-- unhandled pandoc block: {t} -->",
            )

    # ------------------------------------------------------------------
    # Inline-level conversion
    # ------------------------------------------------------------------

    def _inlines_from_pandoc(self, inlines: list) -> list[InlineUnion]:
        """Convert a list of Pandoc inline dicts to IR inlines."""
        result: list[InlineUnion] = []
        for il in inlines:
            if not isinstance(il, dict):
                continue  # skip strings or other non-dict items
            converted = self._inline_from_pandoc(il)
            if converted is not None:
                if isinstance(converted, list):
                    result.extend(converted)
                else:
                    result.append(converted)
        return result

    def _inline_from_pandoc(self, il: dict) -> InlineUnion | list[InlineUnion] | None:
        """Convert a single Pandoc inline dict to an IR inline."""
        t = il.get("t", "")
        c: Any = il.get("c", [])

        if t == "Str":
            return TextIR(text=str(c))
        elif t == "Space" or t == "SoftBreak":
            return TextIR(text=" ")
        elif t == "LineBreak":
            return BreakIR()
        elif t == "Emph":
            inner = self._inlines_from_pandoc(c if isinstance(c, list) else [])
            return EmphasisIR(style="italic", inlines=inner)
        elif t == "Strong":
            inner = self._inlines_from_pandoc(c if isinstance(c, list) else [])
            return EmphasisIR(style="bold", inlines=inner)
        elif t == "Underline":
            inner = self._inlines_from_pandoc(c if isinstance(c, list) else [])
            return EmphasisIR(style="underline", inlines=inner)
        elif t == "Strikeout":
            inner = self._inlines_from_pandoc(c if isinstance(c, list) else [])
            return EmphasisIR(style="strikethrough", inlines=inner)
        elif t == "Superscript":
            inner = self._inlines_from_pandoc(c if isinstance(c, list) else [])
            return SuperscriptIR(inlines=inner)
        elif t == "Subscript":
            inner = self._inlines_from_pandoc(c if isinstance(c, list) else [])
            return SubscriptIR(inlines=inner)
        elif t == "SmallCaps":
            inner = self._inlines_from_pandoc(c if isinstance(c, list) else [])
            # SmallCaps has no Markdown equivalent; carry it as a neutral
            # emphasis style (emitter renders it as plain text). Previously
            # mislabelled as italic, corrupting the semantics.
            return EmphasisIR(style="smallcaps", inlines=inner)
        elif t == "Code":
            c_list: list[Any] = c if isinstance(c, list) else [["", [], []], ""]
            text = str(c_list[1]) if len(c_list) > 1 else ""
            return EmphasisIR(style="code", inlines=[TextIR(text=text)])
        elif t == "Math":
            c_list = c if isinstance(c, list) else [{"t": "InlineMath"}, ""]
            mathtype = c_list[0] if len(c_list) > 0 else {}
            latex = str(c_list[1]) if len(c_list) > 1 else ""
            display = mathtype.get("t") == "DisplayMath" if isinstance(mathtype, dict) else False
            # Pandoc keeps \label{...} inside display-math strings (align/
            # equation environments). KaTeX rejects it as an undefined control
            # sequence; the label is a cross-reference artifact, not content.
            latex = _LABEL_IN_MATH_RE.sub("", latex)
            # \mbox{${}\perp...\perp{}$} (from a \newcommand{\independent})
            # nests literal $ inside the math string, unbalancing the emitted
            # $...$ delimiters — normalize to the same \perp \!\!\! \perp form
            # the HTML path produces. Trailing space is load-bearing: without
            # it the replacement glues to the next token (\perpX).
            latex = PERP_IN_MATH_RE.sub(PERP_REPLACEMENT, latex)
            # \mbox{argmin} (from \DeclareMathOperator{\argmin}{argmin}):
            # text-mode \mbox breaks KaTeX; \text renders.
            latex = MBOX_TO_TEXT_RE.sub(r"\\text\1{\2}", latex)
            # KaTeX rejects math macros directly inside \text{...} (e.g.
            # \mbox{... at level $\alpha$} expanded by Pandoc loses the inner
            # $...$). Split the math back out (same as the HTML builder).
            latex = TEXT_WITH_MACRO_MATH_RE.sub(split_macro_math_in_text, latex)
            # TeX line-break hints unsupported by some renderers (same as the
            # HTML builder's normalization).
            latex = NOLINEBREAK_RE.sub("", latex)
            latex = MULTI_SPACE_RE.sub(" ", latex).strip()
            return MathIR(latex=latex, display=display)
        elif t == "RawInline":
            fmt = str(c[0]) if isinstance(c, list) and len(c) > 0 else "latex"
            raw_content = str(c[1]) if isinstance(c, list) and len(c) > 1 else ""
            # Drop stray \cite{...} / \citep{...} commands that pandoc
            # didn't parse as Cite nodes (e.g. inside captions). Otherwise they
            # leak raw LaTeX into the rendered output.
            if fmt in ("latex", "tex") and self._is_raw_cite_command(raw_content):
                return None
            return RawInlineIR(
                format=cast("Literal['html', 'latex', 'markdown']", fmt if fmt in ("html", "latex") else "latex"),
                content=raw_content,
            )
        elif t == "Link":
            c_list = c if isinstance(c, list) else [["", [], []], [], ["", ""]]
            attrs = c_list[0] if len(c_list) > 0 else ["", [], []]
            inner = self._inlines_from_pandoc(c_list[1] if len(c_list) > 1 else [])
            target = c_list[2] if len(c_list) > 2 else ["", ""]
            url = str(target[0]) if isinstance(target, list) and len(target) > 0 else ""
            anchor = _pandoc_attrs_id(attrs)
            # Determine link kind
            kind: str = "external"
            fragment: str | None = None
            if url.startswith("#"):
                kind = "internal"
                # A citation anchor follows the precise #bib.bibN / #ref-N
                # conventions shared with the HTML builder. A substring test
                # ('ref' in url) classified #preface / #careful-look as
                # citations and the emitter then dropped the target
                # (audit5 G1-4).
                if BIB_REF_RE.search(url) or REF_FRAGMENT_RE.match(url):
                    kind = "citation"
                # IR convention (shared with the HTML builder): an internal
                # link carries the TARGET fragment in target_id and no url.
                # The old code stored the link element's OWN anchor here, so
                # any downstream consumer resolving by target_id got the
                # wrong node (audit4 B4).
                fragment = url[1:] or None
            elif not url:
                kind = "internal"
            return LinkIR(
                url=None if fragment else (url or None),
                inlines=inner,
                kind=kind,  # type: ignore[arg-type]
                target_id=fragment if fragment else (anchor if anchor else None),
            )
        elif t == "Image":
            c_list = c if isinstance(c, list) else [["", [], []], [], ["", ""]]
            attrs = c_list[0] if len(c_list) > 0 else ["", [], []]
            alt_inlines = self._inlines_from_pandoc(c_list[1] if len(c_list) > 1 else [])
            target = c_list[2] if len(c_list) > 2 else ["", ""]
            src = str(target[0]) if isinstance(target, list) and len(target) > 0 else ""
            alt = self._inlines_to_plain_text(alt_inlines)
            anchor = _pandoc_attrs_id(attrs)

            # Resolve via image_map
            local_src = self._resolve_image_src(src)
            return ImageRefIR(
                src=local_src,
                alt=alt,
            )
        elif t == "Quoted":
            c_list = c if isinstance(c, list) else [{"t": "DoubleQuote"}, []]
            inner = self._inlines_from_pandoc(c_list[1] if len(c_list) > 1 else [])
            # Add quote marks around the inlines
            qt = c_list[0] if len(c_list) > 0 else {}
            if isinstance(qt, dict) and qt.get("t") == "DoubleQuote":
                left, right = "\u201c", "\u201d"
            else:
                left, right = "\u2018", "\u2019"
            return [TextIR(text=left)] + inner + [TextIR(text=right)]
        elif t == "Cite":
            c_list = c if isinstance(c, list) else [[], []]
            inner = self._inlines_from_pandoc(c_list[1] if len(c_list) > 1 else [])
            citations = c_list[0] if len(c_list) > 0 else []
            # Resolve citationId keys to reference numbers via the bibitem map.
            ref_nums: list[str] = []
            if isinstance(citations, list):
                for cit in citations:
                    if isinstance(cit, dict):
                        cid = str(cit.get("citationId", ""))
                        if cid and cid in self._cite_key_to_num:
                            ref_nums.append(str(self._cite_key_to_num[cid]))
                        elif cid:
                            ref_nums.append(cid)  # fallback: keep key
            if ref_nums:
                # Build inlines with one bare marker per ref (no brackets:
                # the emitter adds its own around numeric groups and around
                # the bibitem-key fallback — literal "[N]" text here used to
                # render as "[[N]]").
                marker_inlines: list[InlineUnion] = []
                for idx, num in enumerate(ref_nums):
                    if idx > 0:
                        marker_inlines.append(TextIR(text=", "))
                    marker_inlines.append(TextIR(text=num))
                cite_link = LinkIR(
                    kind="citation",
                    target_id=",".join(ref_nums),
                    inlines=marker_inlines,
                )
                if inner:
                    return inner + [cite_link]
                return cite_link
            return inner if inner else None
        elif t == "Note":
            # Footnote: Pandoc Note contains [Blocks]. The reference marker is
            # a semantic LinkIR(kind="footnote") rendered inline as ``[^N]``
            # (audit6 B2 — previously a SuperscriptIR here PLUS a separate
            # marker paragraph after the block, while the content blocks were
            # appended as ordinary body text with no ``[^N]:`` definition).
            note_blocks = c if isinstance(c, list) else []
            self._footnote_counter += 1
            fn_num = self._footnote_counter
            self._pending_footnotes.append((fn_num, note_blocks))
            return LinkIR(
                kind="footnote",
                target_id=f"fn-{fn_num}",
                inlines=[TextIR(text=str(fn_num))],
            )
        elif t == "Span":
            c_list = c if isinstance(c, list) else [["", [], []], []]
            attrs = c_list[0] if len(c_list) > 0 else ["", [], []]
            inner = self._inlines_from_pandoc(c_list[1] if len(c_list) > 1 else [])
            anchor = _pandoc_attrs_id(attrs)
            if anchor and self._include_anchors:
                # audit6 B17: honor include_anchors (same flag the Markdown
                # emitter uses) and HTML-escape the attribute value — a raw
                # anchor containing a quote used to break the attribute and
                # swallow the text after it. Duplicate-id avoidance vs
                # NumberingPass slugs lives in NumberingPass._prescan_anchors,
                # which now registers these ids before minting new slugs.
                inner.insert(0, RawInlineIR(format="html", content=f'<a id="{escape_html_attr(anchor)}"></a>'))
            return inner
        else:
            return None

    # ------------------------------------------------------------------
    # Figure / Table builders
    # ------------------------------------------------------------------

    def _build_figure_from_pandoc(self, c: Any) -> BlockUnion | None:
        """Build a FigureIR from Pandoc Figure AST.

        Pandoc Figure (≥ 1.23): ``Figure Attr Caption [Body]``
        where *Caption* is ``[ShortCaption | null, [Blocks]]`` and
        *Body* is a list of blocks.
        """
        c_list: list[Any] = c if isinstance(c, list) else [["", [], []], [None, []], []]
        attrs = c_list[0] if len(c_list) > 0 else ["", [], []]
        caption_data = c_list[1] if len(c_list) > 1 else [None, []]
        body_blocks = c_list[2] if len(c_list) > 2 else []
        anchor = _pandoc_attrs_id(attrs)

        # Extract caption inlines from Caption structure
        caption_inlines: list[InlineUnion] = []
        if isinstance(caption_data, list) and len(caption_data) >= 2:
            # caption_data[1] is a list of blocks (usually [Plain])
            cap_blocks = caption_data[1] if caption_data[1] else []
            if isinstance(cap_blocks, list):
                for cb in cap_blocks:
                    if isinstance(cb, dict) and cb.get("t") in ("Plain", "Para"):
                        caption_inlines.extend(
                            self._inlines_from_pandoc(cb.get("c", []) if isinstance(cb.get("c"), list) else [])
                        )

        images: list[ImageRefIR] = []
        for blk in body_blocks if isinstance(body_blocks, list) else []:
            if not isinstance(blk, dict):
                continue
            if blk.get("t") in ("Plain", "Para"):
                inlines = self._inlines_from_pandoc(blk.get("c", []) if isinstance(blk.get("c"), list) else [])
                # Nested inline containers (Link/Span/Emphasis around the
                # image) used to be skipped: only top-level ImageRefIR counted.
                _collect_inline_images(inlines, images)
            elif blk.get("t") == "Figure":
                # Subfigures: merge their images and captions into the parent.
                nested = self._build_figure_from_pandoc(blk.get("c"))
                if isinstance(nested, FigureIR):
                    images.extend(nested.images)
                    caption_inlines.extend(nested.caption)

        return FigureIR(
            images=images,
            caption=caption_inlines,
            figure_id=anchor if anchor else None,
            anchor=anchor if anchor else None,
            # label enables NumberingPass's label→anchor cross-reference
            # repointing (no-op identity today, correct when anchors are
            # rewritten by dedup) — parity with the HTML builder, audit4 B4.
            label=anchor if anchor else None,
        )

    def _build_table_from_pandoc(self, c: Any) -> BlockUnion | None:
        """Build a TableIR from Pandoc Table AST.

        Pandoc Table (≥ 1.23): ``Table Attr Caption [ColSpec] TableHead [TableBody] TableFoot``
        """
        c_list: list[Any] = (
            c
            if isinstance(c, list)
            else [
                ["", [], []],
                [None, []],
                [],
                ["", [], [], []],
                [],
                ["", [], []],
            ]
        )
        attrs = c_list[0] if len(c_list) > 0 else ["", [], []]
        caption_data = c_list[1] if len(c_list) > 1 else [None, []]
        # c_list[2] = ColSpec (ignored)
        head = c_list[3] if len(c_list) > 3 else ["", [], []]
        body = c_list[4] if len(c_list) > 4 else []
        foot = c_list[5] if len(c_list) > 5 else ["", [], []]
        anchor = _pandoc_attrs_id(attrs)

        # Extract caption inlines from Caption structure: [ShortCaption, [Blocks]]
        caption_inlines: list[InlineUnion] = []
        if isinstance(caption_data, list) and len(caption_data) >= 2:
            cap_blocks = caption_data[1] if caption_data[1] else []
            if isinstance(cap_blocks, list):
                for cb in cap_blocks:
                    if isinstance(cb, dict) and cb.get("t") in ("Plain", "Para"):
                        caption_inlines.extend(
                            self._inlines_from_pandoc(cb.get("c", []) if isinstance(cb.get("c"), list) else [])
                        )

        # Collect raw span-aware rows across head/body/foot, then materialize
        # colspan/rowspan grid-wide (audit4 P2, audit5 G1-5): a rowspan in the
        # head must reserve columns in body rows, so expansion cannot run
        # per-part.
        raw_rows: list[RawRow] = []

        # Head: [head_attr, [head_rows]] (dict or bare-list form).
        # TableIR.headers is a SINGLE row of cells; the first head row becomes
        # headers, any extra head rows fold into the data grid.
        head_c = _pandoc_node_c(head)
        head_rows = head_c[1] if len(head_c) >= 2 and isinstance(head_c[1], list) else []
        for row_data in head_rows:
            row_cells = self._extract_table_row_cells(row_data)
            if row_cells:
                raw_rows.append(row_cells)

        if isinstance(body, list):
            for body_part in body:
                body_c = _pandoc_node_c(body_part)
                body_rows = body_c[3] if len(body_c) >= 4 else []
                if isinstance(body_rows, list):
                    for row_data in body_rows:
                        row_cells = self._extract_table_row_cells(row_data)
                        if row_cells:
                            raw_rows.append(row_cells)

        # Foot: [foot_attr, [foot_rows]] (dict or bare-list form)
        foot_c = _pandoc_node_c(foot)
        if len(foot_c) >= 2 and isinstance(foot_c[1], list):
            for row_data in foot_c[1]:
                row_cells = self._extract_table_row_cells(row_data)
                if row_cells:
                    raw_rows.append(row_cells)

        # Grid: first row is headers (explicit head row, or — when pandoc
        # assigns no head rows, as for plain tabulars — the first data row).
        grid = expand_table_spans(raw_rows)
        headers: list[list[InlineUnion]] = grid[0] if grid else []
        rows: list[list[list[InlineUnion]]] = grid[1:]

        return TableIR(
            headers=headers,
            rows=rows,
            caption=caption_inlines,
            anchor=anchor if anchor else None,
            table_id=anchor if anchor else None,
            label=anchor if anchor else None,
        )

    def _extract_table_row_cells(self, row_data: Any) -> RawRow | None:
        """Extract raw span-aware cells from a Pandoc Row.

        Returns one ``(inlines, colspan, rowspan)`` tuple per cell;
        ``expand_table_spans`` materializes them grid-wide so a rowspan cell
        can reserve its column in the following rows (audit5 G1-5, colspan
        audit4 P2). Handles both row formats: ``{"t":"Row","c":[attr,
        [cells]]}`` (older) and a bare list ``[attr, [cells]]`` (compact).
        """
        row_c = _pandoc_node_c(row_data)
        # Row: [attr, [cells...]]
        cells_data = row_c[1] if len(row_c) >= 2 else []
        cells: RawRow = []
        if isinstance(cells_data, list):
            for cell in cells_data:
                cell_c = _pandoc_node_c(cell)
                # Cell: [attr, alignment, rowspan, colspan, [blocks]]
                blocks = cell_c[4] if len(cell_c) >= 5 else []
                cell_inlines: list[InlineUnion] = []
                if isinstance(blocks, list):
                    for b in blocks:
                        if not isinstance(b, dict):
                            continue
                        if b.get("t") in ("Plain", "Para"):
                            cell_inlines.extend(
                                self._inlines_from_pandoc(b.get("c", []) if isinstance(b.get("c"), list) else [])
                            )
                        else:
                            # Lists / nested tables / block quotes inside a
                            # cell used to vanish: only Plain/Para were read.
                            text = self._blocks_to_plain_text([b])
                            if text:
                                cell_inlines.append(TextIR(text=text))
                cells.append(
                    (
                        cell_inlines,
                        clamp_span(cell_c[3] if len(cell_c) >= 4 else 1, MAX_COLSPAN),
                        clamp_span(cell_c[2] if len(cell_c) >= 3 else 1, MAX_ROWSPAN),
                    )
                )
        return cells if cells else None

    # ------------------------------------------------------------------
    # Image path resolution
    # ------------------------------------------------------------------

    def _resolve_image_src(self, src: str) -> str:
        r"""Resolve a LaTeX image path to a local processed image path.

        When the resolver returns *src* unchanged (no match in the image map)
        and *src* has no extension, probe the *base_dir* for a file matching
        the stem.  LaTeX ``\\includegraphics`` omits the extension by
        convention. Probed hits are reported as ``<images_subdir>/<name>``
        relative paths — never absolute paths, which would make the emitted
        Markdown non-portable (base_dir is a temporary extraction directory).
        """
        resolved = self._image_resolver.resolve(src)
        if resolved != src:
            return resolved
        # No match: try extension probing when src has no suffix.
        if "." not in src.rsplit("/", 1)[-1] and self._base_dir:
            for ext in (".png", ".jpg", ".jpeg", ".pdf", ".svg", ".eps"):
                candidate = self._base_dir / f"{src}{ext}"
                if candidate.is_file():
                    return f"{self._images_subdir}/{candidate.name}"
        return src

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    @staticmethod
    def _inlines_to_plain_text(inlines: list[InlineUnion]) -> str:
        """Extract plain text from a list of InlineIR nodes."""
        return inlines_to_plain_text(inlines, style="builder")

    @staticmethod
    def _blocks_to_plain_text(blocks: list[dict]) -> str:
        """Extract plain text from a list of Pandoc block dicts (best-effort)."""
        parts: list[str] = []
        for blk in blocks:
            t = blk.get("t", "")
            c: Any = blk.get("c", [])
            if t in ("Para", "Plain"):
                inlines = c if isinstance(c, list) else []
                text = LaTeXBuilder._raw_inlines_to_text(inlines)
                parts.append(text)
            elif t == "Header":
                c_list: list[Any] = c if isinstance(c, list) else [1, ["", [], []], []]
                inlines = c_list[2] if len(c_list) > 2 else []
                text = LaTeXBuilder._raw_inlines_to_text(inlines)
                parts.append(text)
            elif t in ("BulletList", "OrderedList"):
                items = c if t == "BulletList" else (c[1] if isinstance(c, list) and len(c) > 1 else [])
                if isinstance(items, list):
                    for item in items:
                        parts.append(LaTeXBuilder._blocks_to_plain_text(item if isinstance(item, list) else []))
            elif t == "CodeBlock":
                parts.append(str(c[1]) if isinstance(c, list) and len(c) > 1 else "")
            elif t in ("BlockQuote", "Div"):
                inner = c if t == "BlockQuote" else (c[1] if isinstance(c, list) and len(c) > 1 else [])
                if isinstance(inner, list):
                    parts.append(LaTeXBuilder._blocks_to_plain_text(inner))
            else:
                # Nested tables and other block types: walk the JSON for
                # textual atoms so no cell content is dropped.
                parts.append(LaTeXBuilder._raw_any_to_text(c))
        return " ".join(p for p in parts if p)

    @staticmethod
    def _raw_any_to_text(node: Any) -> str:
        """Collect textual atoms from arbitrary Pandoc JSON (structure-blind)."""
        parts: list[str] = []

        def walk(n: Any) -> None:
            if isinstance(n, dict):
                t = n.get("t")
                c = n.get("c")
                if t == "Str":
                    parts.append(str(c))
                elif t in ("Space", "SoftBreak", "LineBreak"):
                    parts.append(" ")
                elif t == "Math":
                    parts.append(f"${c[1]}$" if isinstance(c, list) and len(c) > 1 else "")
                elif t == "Code":
                    parts.append(str(c[1]) if isinstance(c, list) and len(c) > 1 else "")
                else:
                    walk(c)
            elif isinstance(n, list):
                for x in n:
                    walk(x)

        walk(node)
        return " ".join("".join(parts).split())

    @staticmethod
    def _raw_inlines_to_text(inlines: list[dict]) -> str:
        """Quick plain-text extraction from raw Pandoc inline JSON."""
        parts: list[str] = []
        for il in inlines:
            t = il.get("t", "")
            c: Any = il.get("c", "")
            if t == "Str":
                parts.append(str(c))
            elif t == "Space":
                parts.append(" ")
            elif t in (
                "Emph",
                "Strong",
                "Underline",
                "Strikeout",
                "Superscript",
                "Subscript",
                "SmallCaps",
                "Link",
                "Span",
            ):
                inner = c[1] if isinstance(c, list) and len(c) > 1 else c if isinstance(c, list) else []
                parts.append(LaTeXBuilder._raw_inlines_to_text(inner if isinstance(inner, list) else []))
            elif t == "Math":
                # Keep the delimiters: the flat text is re-emitted as Markdown,
                # so dropping them turned $x$ into plain prose.
                parts.append(f"${c[1]}$" if isinstance(c, list) and len(c) > 1 else "")
            elif t == "Cite":
                # Citation inlines used to be dropped entirely (abstract text
                # lost its \cite markers). Keep the rendered citation text.
                inner = c[1] if isinstance(c, list) and len(c) > 1 else []
                parts.append(LaTeXBuilder._raw_inlines_to_text(inner if isinstance(inner, list) else []))
            elif t == "Code":
                parts.append(str(c[1]) if isinstance(c, list) and len(c) > 1 else "")
            elif t == "Quoted":
                inner = c[1] if isinstance(c, list) and len(c) > 1 else []
                parts.append(LaTeXBuilder._raw_inlines_to_text(inner if isinstance(inner, list) else []))
        return "".join(parts)
