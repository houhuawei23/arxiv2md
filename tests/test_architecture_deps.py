"""Architecture guard: package-level import graph must stay acyclic and layered.

The dependency direction is documented in ``docs/architecture.md`` (cli →
ingestion/web → network → sources → ir → output); a cycle or an upward import
turns a refactor into a runtime import deadlock and makes the layer boundary a
comment instead of a constraint. This test parses the real imports, so the
documented graph and the code cannot drift apart silently.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "arxiv2md_beta"

# Lower layers must never import these.
_UPWARD = {
    "utils": {"cli", "ingestion", "web", "ir", "output", "sources", "network", "images", "citations"},
    "config": {"cli", "ingestion", "web", "ir", "output", "sources", "network", "images", "citations", "params"},
    "network": {"cli", "ingestion", "web", "ir", "output", "sources", "images", "citations"},
    "sources": {"cli", "ingestion", "web", "ir", "output"},
    "output": {"cli", "ingestion", "web", "ir", "images", "sources", "network", "citations"},
    "contracts": {"cli", "ingestion", "web", "ir", "output", "sources", "network", "images", "citations"},
}


def _import_graph() -> dict[str, set[str]]:
    graph: dict[str, set[str]] = defaultdict(set)
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT)
        source = rel.parts[0] if len(rel.parts) > 1 else path.stem
        if source.startswith("__") or source == "__pycache__":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            for name in names:
                if name.startswith("arxiv2md_beta."):
                    target = name.split(".")[1]
                    if target != source and not target.startswith("_"):
                        graph[source].add(target)
    return graph


def _find_cycle(graph: dict[str, set[str]]) -> list[str] | None:
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in graph.get(node, ()):
            if state.get(nxt) == 1:
                return stack[stack.index(nxt) :] + [nxt]
            if state.get(nxt, 0) == 0:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for node in sorted(graph):
        if state.get(node, 0) == 0:
            found = visit(node)
            if found:
                return found
    return None


def test_package_imports_are_acyclic() -> None:
    cycle = _find_cycle(_import_graph())
    assert cycle is None, "package import cycle: " + " → ".join(cycle or [])


def test_lower_layers_do_not_import_upward() -> None:
    graph = _import_graph()
    violations: list[str] = []
    for source, forbidden in _UPWARD.items():
        for target in sorted(graph.get(source, set()) & forbidden):
            violations.append(f"{source} → {target}")
    assert not violations, "upward package imports: " + ", ".join(violations)
