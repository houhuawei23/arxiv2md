"""Tests for IRVisitor and IRWalker."""

from __future__ import annotations

from arxiv2md_beta.ir import (
    DocumentIR,
    IRVisitor,
    PaperMetadata,
    ParagraphIR,
    SectionIR,
    TextCollector,
    TextIR,
    walk,
)
from arxiv2md_beta.ir.core import IRNode

# ── Custom visitors for testing ───────────────────────────────────────


class RecordingVisitor(IRVisitor):
    """Records visit order for testing traversal."""

    def __init__(self):
        self.visited: list[str] = []
        self.enter_order: list[str] = []
        self.leave_order: list[str] = []

    def visit_default(self, node: IRNode) -> None:
        self.visited.append(node.type)

    def enter_node(self, node: IRNode) -> None:
        self.enter_order.append(node.type)

    def leave_node(self, node: IRNode) -> None:
        self.leave_order.append(node.type)


class TextContentVisitor(IRVisitor):
    """Accumulates text content from TextIR nodes in order."""

    def __init__(self):
        self.texts: list[str] = []

    def visit_text(self, node: IRNode) -> None:
        if isinstance(node, TextIR):
            self.texts.append(node.text)

    def visit_default(self, node: IRNode) -> None:
        pass


class ConditionalVisitor(IRVisitor):
    """Only visits text nodes, skips everything else."""

    def __init__(self):
        self.count = 0

    def visit_text(self, node: IRNode) -> None:
        self.count += 1

    def visit_default(self, node: IRNode) -> None:
        pass


# ── Tests ──────────────────────────────────────────────────────────────


class TestIRWalkerOrder:
    def test_walk_hits_every_node(self, complex_doc):
        visitor = RecordingVisitor()
        walk(complex_doc, visitor)
        # document → section → section → paragraph → text → emphasis → ...
        assert "document" in visitor.visited
        assert "paragraph" in visitor.visited
        assert "text" in visitor.visited

    def test_enter_before_visit(self, complex_doc):
        visitor = RecordingVisitor()
        walk(complex_doc, visitor)
        # Every enter for a type should be followed by a visit of that type
        for node_type in visitor.enter_order:
            assert node_type in visitor.visited

    def test_leave_after_children(self, minimal_doc):
        """Leave should fire after all children have been visited."""
        visitor = RecordingVisitor()
        walk(minimal_doc, visitor)

        # Find the document leave
        doc_leave_idx = None
        for i, t in enumerate(visitor.leave_order):
            if t == "document":
                doc_leave_idx = i
                break
        assert doc_leave_idx is not None
        # All other nodes should be visited before document leaves
        assert doc_leave_idx == len(visitor.leave_order) - 1


class TestBuiltInVisitors:
    def test_text_collector_minimal(self, minimal_doc):
        collector = TextCollector()
        walk(minimal_doc, collector)
        assert "This is the abstract." in collector.texts
        assert "Hello world." in collector.texts

    def test_text_collector_complex(self, complex_doc):
        collector = TextCollector()
        walk(complex_doc, collector)
        all_text = "".join(collector.texts)
        assert "IR system" in all_text
        assert "a link" in all_text
        assert "First key finding" in all_text
        assert "E=mc^2" not in all_text  # MathIR is not TextIR

    def test_conditional_visitor(self, complex_doc):
        visitor = ConditionalVisitor()
        walk(complex_doc, visitor)
        assert visitor.count > 10  # many text nodes


class TestDefaultVisitor:
    def test_default_visitor_noop(self, minimal_doc):
        """Default visitor should not raise."""

        class DefaultOnly(IRVisitor):
            pass  # uses visit_default which is a no-op

        visitor = DefaultOnly()
        # Should not raise
        walk(minimal_doc, visitor)


class TestEmptyDocument:
    def test_walk_empty_document(self):
        doc = DocumentIR(metadata=PaperMetadata(arxiv_id="empty"))
        visitor = RecordingVisitor()
        walk(doc, visitor)
        # walk descends into metadata (no authors) then stops.
        assert visitor.visited == ["document", "metadata"]


class TestDeepNesting:
    def test_deeply_nested_emphasis(self):
        """Walk through deeply nested emphasis: bold(italic(bold(text)))."""
        from arxiv2md_beta.ir import EmphasisIR

        deep = ParagraphIR(
            inlines=[
                EmphasisIR(
                    style="bold",
                    inlines=[
                        EmphasisIR(
                            style="italic",
                            inlines=[
                                EmphasisIR(
                                    style="bold",
                                    inlines=[TextIR(text="deep")],
                                ),
                            ],
                        ),
                    ],
                ),
            ]
        )

        doc = DocumentIR(
            metadata=PaperMetadata(arxiv_id="nest"),
            sections=[SectionIR(title="Nested", level=1, blocks=[deep])],
        )

        class DepthCounter(IRVisitor):
            def __init__(self):
                self.text_count = 0
                self.emphasis_count = 0

            def visit_text(self, node):
                self.text_count += 1

            def visit_emphasis(self, node):
                self.emphasis_count += 1

            def visit_default(self, node):
                pass

        counter = DepthCounter()
        walk(doc, counter)
        assert counter.text_count == 1
        assert counter.emphasis_count == 3

    def test_nested_blockquote(self):
        """Blockquote containing a list containing a paragraph."""
        from arxiv2md_beta.ir import BlockQuoteIR, ListIR

        nested = BlockQuoteIR(
            blocks=[
                ListIR(
                    ordered=False,
                    items=[
                        [ParagraphIR(inlines=[TextIR(text="nested item")])],
                    ],
                ),
            ],
        )

        doc = DocumentIR(
            metadata=PaperMetadata(arxiv_id="nest"),
            sections=[SectionIR(title="Nested", level=1, blocks=[nested])],
        )

        class CountVisitor(IRVisitor):
            def __init__(self):
                self.count = 0

            def visit_text(self, node):
                if node.type == "text":
                    self.count += 1

            def visit_default(self, node):
                pass

        v = CountVisitor()
        walk(doc, v)
        assert v.count == 1  # "nested item"

    def test_list_with_sublist(self):
        """List item with a sub-list."""
        from arxiv2md_beta.ir import ListIR

        lst = ListIR(
            items=[
                [
                    ParagraphIR(inlines=[TextIR(text="Parent")]),
                    ListIR(
                        ordered=False,
                        items=[
                            [ParagraphIR(inlines=[TextIR(text="Child 1")])],
                            [ParagraphIR(inlines=[TextIR(text="Child 2")])],
                        ],
                    ),
                ],
            ],
        )

        doc = DocumentIR(
            metadata=PaperMetadata(arxiv_id="sublist"),
            sections=[SectionIR(title="L", level=1, blocks=[lst])],
        )

        class Counter(IRVisitor):
            def __init__(self):
                self.texts = []

            def visit_text(self, node):
                if isinstance(node, TextIR):
                    self.texts.append(node.text)

            def visit_default(self, node):
                pass

        c = Counter()
        walk(doc, c)
        assert c.texts == ["Parent", "Child 1", "Child 2"]


class TestVisitorDispatch:
    def test_specific_visitor_called(self):
        """Verify that visit_paragraph is preferred over visit_default."""

        class ParaOnly(IRVisitor):
            def __init__(self):
                self.hit = False

            def visit_paragraph(self, node):
                self.hit = True

            def visit_default(self, node):
                pass

        p = ParagraphIR(inlines=[TextIR(text="hi")])
        v = ParaOnly()
        v.visit(p)
        assert v.hit is True

    def test_fallback_to_default(self):
        """Verify that visit_default is called when no specific handler."""

        class DefaultOnly(IRVisitor):
            def __init__(self):
                self.hit = False

            def visit_default(self, node):
                self.hit = True

        p = ParagraphIR(inlines=[TextIR(text="hi")])
        v = DefaultOnly()
        v.visit(p)
        assert v.hit is True


def _ir_child_fields(cls: type) -> set[str]:
    """Names of fields on *cls* whose annotation can hold IR nodes."""
    from typing import get_args

    from arxiv2md_beta.ir.core import IRNode

    def mentions(node: object) -> bool:
        if isinstance(node, type) and issubclass(node, IRNode):
            return True
        if isinstance(node, str):
            return node in _IR_CLASS_NAMES
        return any(mentions(arg) for arg in get_args(node))

    return {name for name, field in cls.model_fields.items() if name != "type" and mentions(field.annotation)}


def _all_ir_classes() -> list[type]:
    from arxiv2md_beta.ir import assets, blocks, document, inlines
    from arxiv2md_beta.ir.core import IRNode

    classes: dict[str, type] = {}
    for module in (assets, blocks, document, inlines):
        for value in vars(module).values():
            if isinstance(value, type) and issubclass(value, IRNode) and value is not IRNode:
                classes[value.__name__] = value
    return list(classes.values())


_IR_CLASS_NAMES = {c.__name__ for c in _all_ir_classes()}


def test_child_specs_cover_every_child_field():
    """Field-level (not type-level) guard for ``_CHILD_SPECS``.

    The previous guard only checked that each container *type* had an entry, so
    adding a new field to an already-registered node (exactly how
    ``figure.images``, ``algorithm.steps`` and ``document.footnotes`` were
    missed) still passed. This walks every pydantic field whose annotation can
    hold IR nodes and requires the attribute in the child spec.
    """
    from arxiv2md_beta.ir.visitor import _CHILD_SPECS

    allowed_kinds = {
        "inline",
        "inline_list",
        "inline_list_list",
        "block",
        "block_list",
        "section",
        "asset",
        "author",
        "object",
    }
    checked = 0
    for cls in _all_ir_classes():
        type_literal = cls.model_fields["type"].default
        if not isinstance(type_literal, str) or not type_literal:
            continue
        expected = _ir_child_fields(cls)
        if not expected:
            continue
        checked += 1
        specs = _CHILD_SPECS.get(type_literal, [])
        registered = {attr for attr, _kind in specs}
        missing = expected - registered
        assert not missing, (
            f"{cls.__name__} ({type_literal}): field(s) {sorted(missing)} missing from "
            f"_CHILD_SPECS — walk() silently skips them."
        )
        stale = registered - set(cls.model_fields)
        assert not stale, f"{cls.__name__}: _CHILD_SPECS lists nonexistent field(s) {sorted(stale)}"
        bad_kinds = {kind for _attr, kind in specs} - allowed_kinds
        assert not bad_kinds, f"{cls.__name__}: unknown child kind(s) {sorted(bad_kinds)}"
    assert checked >= 12, f"reflection found only {checked} child-bearing IR models"


def test_walk_reaches_assets_and_authors():
    """Regression: walk() must descend into doc.assets and doc.metadata.authors.

    Previously the 'document' child-spec omitted both, so NodeCounter and any
    custom visitor silently never saw assets or authors.
    """
    from arxiv2md_beta.ir.assets import ImageAsset
    from arxiv2md_beta.ir.document import AuthorIR, DocumentIR, PaperMetadata
    from arxiv2md_beta.ir.visitor import NodeCounter, walk

    doc = DocumentIR(
        metadata=PaperMetadata(arxiv_id="x", authors=[AuthorIR(name="Jane")]),
        assets=[ImageAsset(path="images/a.png", figure_index=1)],
    )
    counter = NodeCounter()
    walk(doc, counter)
    assert counter.counts.get("author") == 1
    assert counter.counts.get("image_asset") == 1


def test_walk_visits_figure_grid_inlines():
    """Regression: _CHILD_SPECS omitted figure.grid.

    Grid-cell inlines were invisible to walk()/TextCollector, so token counts
    under-counted.
    """
    from arxiv2md_beta.ir import DocumentIR, FigureIR, MathIR, PaperMetadata, SectionIR, TextIR
    from arxiv2md_beta.ir.visitor import NodeCounter, TextCollector, walk

    doc = DocumentIR(
        metadata=PaperMetadata(arxiv_id="t"),
        sections=[
            SectionIR(
                title="S",
                level=1,
                blocks=[
                    FigureIR(
                        grid=[
                            [[], [TextIR(text="gt")]],
                            [[MathIR(latex="x=1")], [TextIR(text="cell text")]],
                        ],
                    )
                ],
            )
        ],
    )
    tc = TextCollector()
    walk(doc, tc)
    assert "gt" in tc.texts
    assert "cell text" in tc.texts

    nc = NodeCounter()
    walk(doc, nc)
    assert nc.counts.get("text") == 2
    assert nc.counts.get("math") == 1
