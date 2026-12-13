"""Pure-function algorithm pseudocode helpers for HTMLBuilder.

HTMLBuilder 使用的算法伪代码纯函数：不含 builder 状态、不做任何 IO，
仅做数据变换。通用 HTML 抽取辅助见
:mod:`arxiv2md_beta.ir.builders._html_extract`。
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from bs4 import Tag

from arxiv2md_beta.ir.blocks import BlockUnion, ListIR
from arxiv2md_beta.ir.inlines import TextIR

_ALGORITHM_CAPTION_RE = re.compile(r"Algorithm\s+(\d+)", re.I)


# algorithmic-package keywords that prefix a pseudocode line but carry no
# readable content themselves ("\\State" is a pure line break).
_ALGO_MARKER_KEYWORDS = {"state": ""}


def _algorithm_keyword(raw: str) -> str:
    r"""Map an unknown-command marker (``\EndWhile``) to readable pseudocode text."""
    word = raw.strip().lstrip("\\").strip()
    if not word:
        return ""
    spaced = re.sub(r"(?<!^)(?=[A-Z])", " ", word).lower()
    return _ALGO_MARKER_KEYWORDS.get(spaced, spaced)


def _get_marker_text(tag: Tag) -> str:
    r"""Stripped text of a pseudocode marker tag (``\State`` leaves it empty)."""
    return tag.get_text(strip=True)


def _split_at_breaks(inlines: list) -> list[list]:
    """Split an inline sequence at BreakIR boundaries into per-line groups."""
    groups: list[list] = []
    current: list = []
    for inline in inlines:
        if getattr(inline, "type", "") == "break":
            if current:
                groups.append(current)
                current = []
        else:
            current.append(inline)
    if current:
        groups.append(current)
    return groups or [[]]


def _trim_inline_edges(inlines: list) -> list:
    r"""Drop edge whitespace and trim the outermost text inlines of a line.

    Pseudocode lines are emitted verbatim, so a listing row's incidental
    indentation ("<div>\n  Input: ...") must not leak into the output.
    """
    while inlines and isinstance(inlines[0], TextIR) and not inlines[0].text.strip():
        inlines = inlines[1:]
    while inlines and isinstance(inlines[-1], TextIR) and not inlines[-1].text.strip():
        inlines = inlines[:-1]
    if not inlines:
        return inlines
    if isinstance(inlines[0], TextIR):
        inlines[0] = inlines[0].model_copy(update={"text": inlines[0].text.lstrip()})
    if isinstance(inlines[-1], TextIR):
        inlines[-1] = inlines[-1].model_copy(update={"text": inlines[-1].text.rstrip()})
    return [il for il in inlines if not (il.type == "text" and il.text == "")]


# Pseudocode keywords that open a nesting level ("for all ..." counts: the
# first word decides). Closers must be checked before openers ("end for").
# "foreach" is a distinct algorithmic keyword (arXiv 2505.22954 algorithms 1–3).
_ALGO_LIST_OPENERS = frozenset({"while", "for", "foreach", "if", "loop", "function"})
_ALGO_LIST_CLOSERS = (
    "end while",
    "end for",
    "end foreach",
    "end if",
    "end loop",
    "end function",
)


def _iter_step_text(inlines: list) -> Iterator[str]:
    """Yield the text of every inline, looking inside emphasis wrappers.

    LaTeXML renders algorithmic keywords as ``<span class="ltx_font_bold">``,
    which the builder turns into ``EmphasisIR``; a top-level-only scan misses
    ``for``/``foreach``/``if`` entirely and flattens the whole algorithm.
    """
    for il in inlines:
        il_type = getattr(il, "type", "")
        if il_type == "text":
            yield il.text
        elif il_type == "emphasis":
            yield from _iter_step_text(getattr(il, "inlines", []))


def _step_list_kind(step: BlockUnion) -> str:
    """Classify a pseudocode line as ``opener``/``closer``/``plain`` for nesting."""
    if getattr(step, "type", "") != "paragraph":
        return "plain"
    for text in _iter_step_text(getattr(step, "inlines", [])):
        text = text.strip().lower()
        if not text:
            continue
        if text.startswith(_ALGO_LIST_CLOSERS):
            return "closer"
        if text.split(maxsplit=1)[0] in _ALGO_LIST_OPENERS:
            return "opener"
        return "plain"
    return "plain"


def _nest_algorithm_steps(steps: list[BlockUnion]) -> list[BlockUnion]:
    """Group flat pseudocode lines into a bullet list nested under while/for/if.

    Each line becomes one list item; lines following an opener are indented one
    level deeper until the matching ``end ...`` line, which sits at the opener's
    own level — mirroring the visual indentation of the rendered algorithm.
    """
    depth = 0
    depths: list[int] = []
    for step in steps:
        kind = _step_list_kind(step)
        if kind == "closer":
            depth = max(0, depth - 1)
            depths.append(depth)
        elif kind == "opener":
            depths.append(depth)
            depth += 1
        else:
            depths.append(depth)

    # nodes are [block, child_nodes] pairs; the stack holds the open levels.
    root: list = []
    stack = [root]
    for step, level in zip(steps, depths, strict=True):
        while len(stack) > level + 1:
            stack.pop()
        while len(stack) < level + 1:
            current = stack[-1]
            if not current:  # depth jump without an opener line — clamp
                break
            stack.append(current[-1][1])
        stack[-1].append([step, []])

    def to_items(nodes: list) -> list[list[BlockUnion]]:
        items: list[list[BlockUnion]] = []
        for blk, children in nodes:
            item: list[BlockUnion] = [blk]
            if children:
                item.append(ListIR(items=to_items(children), ordered=False))
            items.append(item)
        return items

    return [ListIR(items=to_items(root), ordered=False)]


def _extract_algorithm_number(caption: str) -> str | None:
    m = _ALGORITHM_CAPTION_RE.search(caption)
    if m:
        return m.group(1)
    return None
