"""Anchor closure: every internal link target must exist as an emitted anchor.

One invariant covering a whole bug family: anchors dropped for non-float
blocks, figure/table anchors taken from the un-deduplicated caption id, and
links nested in list/blockquote containers never being re-pointed.
"""

from __future__ import annotations

import re

from arxiv2md_beta.ir import (
    BlockQuoteIR,
    DocumentIR,
    FigureIR,
    ImageRefIR,
    LinkIR,
    ListIR,
    PaperMetadata,
    ParagraphIR,
    SectionIR,
    TextIR,
)
from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter
from arxiv2md_beta.ir.transforms.numbering import NumberingPass

_ANCHOR_RE = re.compile(r'<a id="([^"]+)">')
_LINK_TARGET_RE = re.compile(r"\]\(#([^)]+)\)")


def _emit(doc: DocumentIR) -> str:
    NumberingPass().run(doc)
    return MarkdownEmitter(include_anchors=True).emit(doc)


def test_every_internal_link_target_has_an_anchor() -> None:
    fig = FigureIR(label="S1.F1", figure_id="figure-1", anchor="figure-1", images=[ImageRefIR(src="./a.png")])
    # Second figure repeats the same caption-derived id: NumberingPass must
    # dedupe its anchor, and the emitter must use the deduped one.
    fig_dup = FigureIR(label="S1.F2", figure_id="figure-1", anchor="figure-1", images=[ImageRefIR(src="./b.png")])
    theorem = ParagraphIR(anchor="thm:a", inlines=[TextIR(text="Theorem statement.")])
    nested_links = [
        ParagraphIR(inlines=[LinkIR(kind="internal", target_id="S1.F1", inlines=[TextIR(text="fig")])]),
        ParagraphIR(inlines=[LinkIR(kind="internal", target_id="thm:a", inlines=[TextIR(text="thm")])]),
    ]
    doc = DocumentIR(
        metadata=PaperMetadata(arxiv_id="t", parser="html"),
        sections=[
            SectionIR(
                title="S",
                level=1,
                blocks=[
                    fig,
                    fig_dup,
                    theorem,
                    BlockQuoteIR(blocks=[nested_links[0]]),
                    ListIR(items=[[nested_links[1]]]),
                ],
            )
        ],
    )

    markdown = _emit(doc)

    anchors = _ANCHOR_RE.findall(markdown)
    assert len(anchors) == len(set(anchors)), f"duplicate anchors: {anchors}"
    assert "figure-1-2" in anchors
    assert "thm:a" in anchors
    targets = set(_LINK_TARGET_RE.findall(markdown))
    assert targets, "test document produced no internal links"
    assert targets <= set(anchors), f"dangling link targets: {targets - set(anchors)}"
