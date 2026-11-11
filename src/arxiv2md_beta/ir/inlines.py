"""Inline IR node types — text-level elements.

All inline nodes inherit from ``InlineIR`` and use a ``type`` literal discriminator
so Pydantic can (de)serialise heterogeneous lists of inlines.

Union type
    ``InlineUnion`` is the discriminated union of all inline node types and should
    be used in any field that accepts a heterogeneous list of inlines:

    .. code-block:: python

        from arxiv2md_beta.ir.inlines import InlineUnion

        class ParagraphIR(BlockIR):
            inlines: list[InlineUnion]
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field

from arxiv2md_beta.ir.core import InlineIR

# ═══════════════════════════════════════════════════════════════════════
# Leaf nodes
# ═══════════════════════════════════════════════════════════════════════


class TextIR(InlineIR):
    """Plain text."""

    type: Literal["text"] = "text"
    text: str


class MathIR(InlineIR):
    """Inline or display math (LaTeX source)."""

    type: Literal["math"] = "math"
    latex: str
    display: bool = False  # True → display math block; False → inline $...$


class ImageRefIR(InlineIR):
    """Reference to an image asset (used inline, e.g. inside a FigureIR)."""

    type: Literal["image_ref"] = "image_ref"
    src: str
    alt: str = ""


class BreakIR(InlineIR):
    """Hard line-break (``<br/>``)."""

    type: Literal["break"] = "break"


class RawInlineIR(InlineIR):
    """Fallback: raw inline content whose format we could not parse.

    Preserves the original source so no information is lost.
    """

    type: Literal["raw_inline"] = "raw_inline"
    format: Literal["html", "latex", "markdown"] = "html"
    content: str


# ═══════════════════════════════════════════════════════════════════════
# Container nodes (contain other InlineIRs)
# ═══════════════════════════════════════════════════════════════════════


class EmphasisIR(InlineIR):
    """Styled text span: italic, bold, code, underline, strikethrough, smallcaps.

    ``smallcaps`` has no native Markdown delimiter and is emitted as plain text
    by the MarkdownEmitter (delimiters default to empty).
    """

    type: Literal["emphasis"] = "emphasis"
    style: Literal["italic", "bold", "code", "underline", "strikethrough", "smallcaps"] = "italic"
    inlines: list[InlineUnion] = Field(default_factory=list)


class LinkIR(InlineIR):
    """Hyperlink — unified model for external URLs, internal anchors, etc.

    Also covers citation references and footnote references.

    The ``kind`` discriminator tells the emitter how to render the link.
    ``target_id`` is set by the *ResolveRefsPass* after cross-reference
    resolution.
    """

    type: Literal["link"] = "link"
    url: str | None = None
    inlines: list[InlineUnion] = Field(default_factory=list)
    kind: Literal["external", "internal", "citation", "footnote"] = "external"
    target_id: str | None = None


class SuperscriptIR(InlineIR):
    """Superscript text span."""

    type: Literal["superscript"] = "superscript"
    inlines: list[InlineUnion] = Field(default_factory=list)


class SubscriptIR(InlineIR):
    """Subscript text span."""

    type: Literal["subscript"] = "subscript"
    inlines: list[InlineUnion] = Field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════
# Discriminated union
# ═══════════════════════════════════════════════════════════════════════

InlineUnion = Annotated[
    TextIR | EmphasisIR | LinkIR | MathIR | ImageRefIR | SuperscriptIR | SubscriptIR | BreakIR | RawInlineIR,
    Field(discriminator="type"),
]


# ═══════════════════════════════════════════════════════════════════════
# Inline-list flattening (single shared implementation)
# ═══════════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class _PlainTextKnobs:
    """Rendering knobs for one :func:`inlines_to_plain_text` style."""

    math: Literal["dollar", "raw"]
    image: Literal["alt", "fallback"]
    raw: Literal["content", "skip"]
    include_link_url: bool
    joiner: str


_PLAIN_TEXT_STYLES: dict[str, _PlainTextKnobs] = {
    # LaTeX builder: preview-style $-wrapped math, alt with "[image]"
    # fallback, raw inlines skipped, link labels only, concatenation.
    "builder": _PlainTextKnobs(math="dollar", image="fallback", raw="skip", include_link_url=False, joiner=""),
    # Figure-citation matching: bare math latex, alt only, raw content and
    # link URLs visible, space-joined to keep word boundaries.
    "citation": _PlainTextKnobs(math="raw", image="alt", raw="content", include_link_url=True, joiner=" "),
}


def inlines_to_plain_text(inlines: list[InlineUnion], *, style: Literal["builder", "citation"] = "builder") -> str:
    """Flatten a list of inline nodes to plain text.

    Single source of truth for the "IR inlines → pattern-matchable string"
    walks that previously existed as near-copies in the LaTeX builder
    (``LaTeXBuilder._inlines_to_plain_text``) and the figure-reorder pass
    (``figure_reorder._inlines_to_text``). Only two renderings are needed,
    so the former five knobs collapsed into a ``style`` switch:

    - ``"builder"``: ``$...$`` / ``$$...$$``-wrapped math, image alt with a
      ``"[image]"`` fallback when empty, raw inlines skipped, link labels
      only (no URLs), parts concatenated.
    - ``"citation"``: bare ``latex`` math source, image alt only, raw inline
      content included, link URLs prepended, parts space-joined.

    ``visitor.TextCollector`` intentionally stays a separate mechanism: it
    walks whole trees and returns *unjoined* per-node strings for token
    counting, not a single flattened string.
    """
    return _flatten_inlines_to_plain_text(inlines, _PLAIN_TEXT_STYLES[style])


def _flatten_inlines_to_plain_text(inlines: list[InlineUnion], knobs: _PlainTextKnobs) -> str:
    """Core walk behind :func:`inlines_to_plain_text`."""
    parts: list[str] = []
    for il in inlines:
        if isinstance(il, TextIR):
            parts.append(il.text)
        elif isinstance(il, MathIR):
            if knobs.math == "dollar":
                parts.append(f"${il.latex}$" if not il.display else f"$${il.latex}$$")
            else:
                parts.append(il.latex)
        elif isinstance(il, ImageRefIR):
            if knobs.image == "fallback":
                parts.append(il.alt or "[image]")
            else:
                parts.append(il.alt)
        elif isinstance(il, RawInlineIR):
            if knobs.raw == "content":
                parts.append(il.content)
            # else: skip raw inline
        elif isinstance(il, LinkIR):
            if knobs.include_link_url and il.url:
                parts.append(il.url)
            parts.append(_flatten_inlines_to_plain_text(il.inlines, knobs))
        elif isinstance(il, EmphasisIR | SuperscriptIR | SubscriptIR):
            parts.append(_flatten_inlines_to_plain_text(il.inlines, knobs))
        # BreakIR has no text content; skip.
    return knobs.joiner.join(parts)
