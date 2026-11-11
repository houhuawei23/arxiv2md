"""Constants shared across the IR layer (builders and emitters).

Citation-anchor conventions (same shapes both builders must match): a
bibliography anchor is ``#bib.bibN`` (ar5iv) and the sidecar/reference
anchors emitted downstream are ``ref-N`` / ``#ref-N``. Anything else
starting with ``#`` is an ordinary internal link (audit5 G1-4).
"""

from __future__ import annotations

import re

BIB_REF_RE = re.compile(r"#bib\.bib(\d+)")
REF_FRAGMENT_RE = re.compile(r"#ref-\d+")

# An explicit \tag{...} inside the math body. When the emitter adds the
# authoritative number itself, a source-carried tag would render twice
# (audit5 G1-2): the builders strip it at build time and the Markdown
# emitter strips defensively before adding its own.
TAG_RE = re.compile(r"\\tag\{[^{}]*\}\s*")
