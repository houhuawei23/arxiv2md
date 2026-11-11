"""Base class for IR emitters."""

from __future__ import annotations

from arxiv2md_beta.ir.document import DocumentIR


class IREmitter:
    """Serialize a :class:`DocumentIR` to a target format.

    String emitters (Markdown) implement :meth:`emit`; bundle emitters
    (JSON) only implement their file-writing API and inherit the
    :class:`NotImplementedError` default here.
    """

    format_name: str = ""

    def emit(self, doc: DocumentIR) -> str:
        """Convert *doc* to the target format string (string emitters only)."""
        raise NotImplementedError(f"{type(self).__name__} does not serialize to a single string")
