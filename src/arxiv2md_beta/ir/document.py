"""Document-level IR types: SectionIR, PaperMetadata, DocumentIR."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from arxiv2md_beta.ir.assets import AssetUnion
from arxiv2md_beta.ir.blocks import BlockUnion
from arxiv2md_beta.ir.core import IRNode


class AuthorIR(IRNode):
    """Structured author record with name and optional affiliations."""

    type: Literal["author"] = "author"
    name: str
    affiliations: list[str] = Field(default_factory=list)


class SectionIR(IRNode):
    """A hierarchical section node in the document tree.

    Each section contains an ordered list of ``blocks`` and zero or more
    child ``sections`` (sub-sections).
    """

    type: Literal["section"] = "section"
    title: str
    level: int = Field(ge=1, le=6)
    anchor: str | None = None
    struct_id: str | None = None  # e.g. "sec_0", "sec_0_1"
    # True for starred LaTeX sections (``\section*{}``) and other unnumbered
    # headings; the SectionNumberingPass skips them. HTML sections never set it
    # (ar5iv bakes the number into the title text instead).
    unnumbered: bool = False
    # The hierarchical number prefix ("2.3") this pass itself prepended to
    # ``title`` — recorded so a re-run strips exactly its own prefix instead
    # of regex-guessing one (a ``^\d+(\.\d+)*\s+`` guess used to eat real
    # digit-led titles like "2000 Swarms", audit5 G1-1).
    number_prefix: str | None = None
    blocks: list[BlockUnion] = Field(default_factory=list)
    children: list[SectionIR] = Field(default_factory=list)


class PaperMetadata(IRNode):
    """Machine-readable paper metadata."""

    type: Literal["metadata"] = "metadata"
    arxiv_id: str
    title: str | None = None
    authors: list[AuthorIR] = Field(default_factory=list)
    submission_date: str | None = None
    abstract_text: str | None = None
    parser: Literal["html", "latex", "local"] = "html"

    @property
    def author_names(self) -> list[str]:
        """Convenience accessor: ordered author name strings."""
        return [a.name for a in self.authors]


class FootnoteIR(IRNode):
    """A footnote definition: 1-based marker number + its content blocks.

    audit6 B2: footnote content used to be flushed into the block stream right
    after the reference marker, so every Markdown ``[^N]`` reference dangled
    (no ``[^N]:`` definition anywhere) and the content blended into body text.
    Definitions now ride on the document; the MarkdownEmitter renders them as
    standard ``[^N]:`` lines at document end. The marker/definition shape is
    Markdown-footnote vocabulary (pandoc/GFM), which nearly every renderer
    supports — a dedicated node beats baking rendered ``[^N]:`` strings into
    RawBlockIR or losing the semantics entirely.
    """

    type: Literal["footnote"] = "footnote"
    number: int = Field(ge=1)
    blocks: list[BlockUnion] = Field(default_factory=list)


class DocumentIR(IRNode):
    """Complete intermediate representation of an academic paper.

    This is the top-level container produced by builders and consumed by
    transforms and emitters.
    """

    type: Literal["document"] = "document"
    metadata: PaperMetadata = Field(default_factory=lambda: PaperMetadata(arxiv_id="unknown"))
    abstract: list[BlockUnion] = Field(default_factory=list)
    front_matter: list[BlockUnion] = Field(default_factory=list)
    sections: list[SectionIR] = Field(default_factory=list)
    assets: list[AssetUnion] = Field(default_factory=list)
    footnotes: list[FootnoteIR] = Field(default_factory=list)
