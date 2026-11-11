"""Author / affiliation extraction from arXiv HTML.

Five extraction strategies for the author list, tried in order:

1. Structured ``ltx_creator ltx_role_author`` blocks (tabular or classic).
2. Sequential flat spans (bold = name, following non-bold = affiliation).
3. ``<br>``-delimited personname blocks (multi-author personname).
4. Degraded LaTeXML mode: the bold paragraph following the degraded title.

Shared heuristics (``_looks_like_name`` / ``_looks_like_affiliation``) and
the affiliation-keyword tables live here alongside the strategies that use
them; degraded-mode paragraph detection lives in ``html.degraded``.
"""

from __future__ import annotations

import copy
import re

from arxiv2md_beta.contracts import ParsedAuthor
from arxiv2md_beta.settings import get_settings
from arxiv2md_beta.sources.html.degraded import (
    _find_degraded_title_para,
    _find_document_root,
    _is_bold_only_para,
)
from arxiv2md_beta.utils.html_attrs import classes as css_classes
from arxiv2md_beta.utils.text import dedupe_strings

try:
    from bs4 import BeautifulSoup
    from bs4.element import NavigableString, Tag
except ImportError as exc:  # pragma: no cover - runtime dependency check
    from arxiv2md_beta.exceptions import UserInputError

    raise UserInputError("BeautifulSoup4 is required for HTML parsing (pip install beautifulsoup4).") from exc
_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w.-]+\.\w+$")
# Keywords that indicate footnotes or contribution statements (case-insensitive check)
_SKIP_KEYWORDS = {"footnotemark:", "equal contribution", "work performed", "listing order"}
# Keywords that strongly suggest an affiliation line
_AFFILIATION_KEYWORDS = {
    "university",
    "college",
    "institute",
    "institution",
    "laboratory",
    "lab",
    "school",
    "center",
    "centre",
    "department",
    "faculty",
    "division",
    "academy",
    "consortium",
    "corporation",
    "corp",
    "inc",
    "ltd",
    "gmbh",
    "research",
    "google",
    "microsoft",
    "meta",
    "amazon",
    "apple",
    "deepmind",
    "openai",
    "anthropic",
    "nvidia",
    "intel",
    "ibm",
    "facebook",
    "twitter",
    "tesla",
    "uber",
    "lyft",
    "airbnb",
    "netflix",
    "stripe",
    "square",
    "berkeley",
    "stanford",
    "mit",
    "harvard",
    "caltech",
    "cmu",
    "princeton",
    "yale",
    "columbia",
    "cornell",
    "oxford",
    "cambridge",
    "eth",
    "epfl",
    "mpi",
    "inria",
    "cern",
    "nasa",
    "flatiron",
    "allen",
    "astera",
    "foundation",
}
# Keywords long enough to be unambiguous affiliation markers. Short ones
# ("eth", "mit", "cmu", "lab") collide with surnames ("Daniel Eth") and are
# excluded from the alternation-based name promotion below.
_UNAMBIGUOUS_AFFILIATION_KEYWORDS = {kw for kw in _AFFILIATION_KEYWORDS if len(kw) >= 5}
# Regex for footnote markers like *, **, 1, 12, †, ‡
_FOOTNOTE_MARKER_RE = re.compile(r"^[\*†‡§¶‖#♯\d]+$")


def _extract_degraded_authors(root: Tag) -> list[ParsedAuthor]:
    """Extract author names from degraded LaTeXML output.

    The author list is the paragraph right after the degraded title: bold
    names separated by commas, with affiliation superscripts as ``<math>``
    (removed before splitting).
    """
    title_para = _find_degraded_title_para(root)
    if title_para is None:
        return []
    sibling = title_para.find_next_sibling()
    if not isinstance(sibling, Tag) or "ltx_para" not in css_classes(sibling):
        return []
    if not _is_bold_only_para(sibling, allow_math=True):
        return []
    working = copy.copy(sibling)
    for math in working.find_all("math"):
        math.decompose()
    text = working.get_text(" ", strip=True)
    authors: list[ParsedAuthor] = []
    for token in text.split(","):
        name = token.strip().strip(" .;*†‡§")
        # Drop a trailing conjunction before the last name ("and Gao Huang").
        name = re.sub(r"^(?:and|&)\s+", "", name, flags=re.I)
        # Keep plausible personal names; drop affiliations, notes, numbers.
        if not re.fullmatch(r"[A-Za-zÀ-ɏ\-'’\. ]{2,60}", name):
            continue
        if not (1 <= len(name.split()) <= 4):
            continue
        if _AFFILIATION_KEYWORDS & {w.strip(".,") for w in name.lower().split()}:
            continue
        authors.append(ParsedAuthor(name=name))
    return authors


def _extract_authors_with_affiliations(soup: BeautifulSoup) -> list[ParsedAuthor]:
    """Extract structured author records (name + affiliations) from arXiv HTML.

    Handles multiple ar5iv HTML patterns:

    1. Structured ``ltx_creator ltx_role_author`` blocks containing
       ``ltx_personname`` + ``ltx_author_notes``.
    2. ``ltx_author`` / ``ltx_personname`` wrappers without explicit
       affiliation containers.
    3. Sequential flat spans where bold spans are names and following
       non-bold spans are affiliations (e.g. arXiv 2604.21691v1).
    """
    authors_container = soup.find("div", class_="ltx_authors")
    if not authors_container:
        document_root = _find_document_root(soup)
        authors_container = document_root.find("div", class_="ltx_authors")
    if not authors_container:
        # Degraded LaTeXML output has no ltx_authors container; fall back to
        # the bold author-list paragraph following the degraded title.
        return _extract_degraded_authors(_find_document_root(soup))

    # --- Strategy 1: structured author blocks ---
    structured = _parse_structured_author_blocks(authors_container)  # type: ignore
    if structured:
        return structured

    # --- Strategy 2: sequential flat spans ---
    sequential = _parse_sequential_author_spans(authors_container)  # type: ignore
    if sequential:
        return sequential

    return []


def _parse_structured_author_blocks(container: Tag) -> list[ParsedAuthor]:
    """Parse ``ltx_creator`` / ``ltx_role_author`` / ``ltx_author`` blocks."""
    creators = container.find_all(class_=re.compile(r"ltx_creator|ltx_role_author|ltx_author"))
    if not creators:
        return []

    results: list[ParsedAuthor] = []
    for creator in creators:
        # --- Strategy A: tabular layout with multiple authors per creator ---
        tabular = _parse_tabular_authors_in_creator(creator)
        if tabular:
            results.extend(tabular)
            continue

        # --- Strategy B: single author per creator (classic pattern) ---
        personname = creator.find(class_=re.compile(r"ltx_personname"))
        if not personname:
            continue
        # A personname can hold several authors separated by <br>s: either an
        # explicit multi-author list (1706.03762) or a two-author slot broken
        # with <br class="ltx_break"> (2610.10310) — the whitespace-collapsed
        # single-name path glued those into "Qiguang Chen Ziqi Zhao". Try the
        # split whenever a <br> is present; the single-name path stays the
        # fallback so plain names are unaffected.
        if personname.find("br") is not None:
            br_authors = _parse_br_delimited_authors(personname)
            if br_authors:
                results.extend(br_authors)
                continue
        name = _clean_single_author_text(personname)
        if name:
            # Look for affiliation in sibling/following elements within the creator
            affils: list[str] = []
            # Direct affiliation containers
            for aff_class in ("ltx_author_notes", "ltx_role_address", "ltx_address"):
                aff_node = creator.find(class_=re.compile(aff_class))
                if aff_node:
                    aff_text = _clean_single_author_text(aff_node)
                    if aff_text and aff_text != name:
                        affils.append(aff_text)

            # Also check for italic text spans inside the creator (common pattern)
            if not affils:
                for span in creator.find_all("span", class_=re.compile(r"ltx_text")):
                    classes = css_classes(span)
                    if "ltx_font_italic" in classes or "ltx_font_bold" not in classes:
                        aff_text = _clean_single_author_text(span)
                        if aff_text and aff_text != name and _looks_like_affiliation(aff_text):
                            affils.append(aff_text)

            affils = dedupe_strings(affils)
            results.append(ParsedAuthor(name=name, affiliations=affils))
            continue

        # --- Strategy C: multi-author <br>-delimited personname ---
        # Some ar5iv papers put all authors in one personname with <br> separators
        br_authors = _parse_br_delimited_authors(personname)
        if br_authors:
            results.extend(br_authors)

    return results


def _parse_br_delimited_authors(personname: Tag) -> list[ParsedAuthor]:
    """Parse authors from a ``ltx_personname`` where authors are separated by ``<br>``.

    - Each author block is separated by ``<br>``
    - Within each block: name, then affiliation, then email
    - The next author's name may be prefixed with ``&``.

    Example (1706.03762):
        Ashish Vaswani <br> Google Brain <br> avaswani@google.com <br>
        &amp;Noam Shazeer <br> Google Brain <br> noam@google.com ...
    """
    # <br> separators can sit at ANY depth: LaTeXML often wraps every author
    # after the first in an unclosed inner <span> (e.g. 2609.36054), so the
    # ``<br class="ltx_break">`` nodes end up as siblings of those inner spans
    # rather than direct children of the personname. Direct-child iteration
    # used to see only the first author plus one giant nested blob (dropped by
    # the length filter). Clone the node, turn every <br> into a newline, and
    # split the flattened text instead.
    clone = BeautifulSoup(str(personname), "html.parser")
    for br in clone.find_all("br"):
        br.replace_with("\n")
    for sup in clone.find_all("sup"):
        sup.decompose()
    for note in clone.find_all(class_=re.compile(r"ltx_note|ltx_role_footnote")):
        note.decompose()
    for annotation in clone.find_all("annotation"):
        annotation.decompose()
    parts: list[str] = []
    for chunk in clone.get_text().split("\n"):
        chunk = re.sub(r"\s+", " ", chunk).strip()
        if chunk:
            parts.append(chunk)

    if not parts:
        return []

    # Group parts into (name, [affiliations]) pairs
    results: list[ParsedAuthor] = []
    current_name: str | None = None
    current_affils: list[str] = []

    for part in parts:
        # Strip leading & (used to separate authors)
        part = part.lstrip("&").strip()
        if not part:
            continue

        # Skip emails
        if _EMAIL_RE.match(part):
            continue

        # Skip footnote markers
        if _FOOTNOTE_MARKER_RE.match(part):
            continue

        # Skip footnote keywords
        if any(marker in part.lower() for marker in _SKIP_KEYWORDS):
            continue

        # Skip very long text (likely contribution statements)
        if len(part) > get_settings().parsing.max_author_part_length:
            continue

        # Determine if this is a name or affiliation
        is_name = _looks_like_name(part)
        # In br-delimited blocks a single-word token following a name is almost
        # always an organisation (GovAI, Guidelight, Forethought) — personal
        # names have at least two words. Attach it to the preceding author.
        if is_name and len(part.split()) == 1 and current_name:
            is_name = False
        elif not is_name and current_name and current_affils:
            # Strict name→affiliation alternation: the token right after an
            # affiliation line is the next author. Keyword false positives
            # (surname "Eth" vs ETH Zurich) only survive when the token has a
            # proper-name shape with no long affiliation keyword in it.
            words = part.split()
            alpha_words = [w for w in words if w.isalpha()]
            if (
                2 <= len(words) <= 4
                and "," not in part
                and "@" not in part
                and alpha_words
                and all(w[0].isupper() for w in alpha_words)
                and sum(w.isupper() for w in alpha_words) <= 1
                and not any(
                    re.search(rf"\b{re.escape(kw)}\b", part.lower()) for kw in _UNAMBIGUOUS_AFFILIATION_KEYWORDS
                )
            ):
                is_name = True
        if is_name:
            # Flush previous author if any
            if current_name:
                results.append(
                    ParsedAuthor(
                        name=current_name,
                        affiliations=dedupe_strings(current_affils),
                    )
                )
            # Strip trailing footnote markers ("Alan Chan*" → "Alan Chan")
            current_name = re.sub(r"[\*†‡§¶‖#♯\d]+$", "", part).strip()
            current_affils = []
        elif _looks_like_affiliation(part):
            if current_name:
                current_affils.append(part)
        # If ambiguous and we have a current name, it might be an affiliation
        elif current_name and not current_affils:
            # Short text after name could be affiliation
            if len(part.split()) <= 4:
                current_affils.append(part)

    # Flush last author
    if current_name:
        results.append(
            ParsedAuthor(
                name=current_name,
                affiliations=dedupe_strings(current_affils),
            )
        )

    return results


def _parse_tabular_authors_in_creator(creator: Tag) -> list[ParsedAuthor]:
    """Extract multiple author/affiliation pairs from a tabular creator layout.

    Some ar5iv papers (e.g. 2604.21691v1) render all authors in a single
    ``ltx_creator`` using a table where each cell contains a bold name span
    and an italic affiliation span.
    """
    # Look for table cells — ar5iv sometimes uses <span class="ltx_td"> rather
    # than real <td> elements, so we check both.
    cells: list[Tag] = creator.find_all("span", class_=re.compile(r"ltx_td"))
    if not cells:
        cells = creator.find_all("td", class_=re.compile(r"ltx_td"))
    if cells:
        return _extract_authors_from_cells(cells)

    # Fallback: bold + italic spans directly inside the personname without cells
    personname = creator.find(class_=re.compile(r"ltx_personname"))
    if personname:
        bolds = personname.find_all("span", class_=re.compile(r"ltx_font_bold"))  # type: ignore
        italics = personname.find_all("span", class_=re.compile(r"ltx_font_italic"))  # type: ignore
        if len(bolds) > 1 and len(italics) >= len(bolds):
            return _pair_bold_italic_spans(bolds, italics)

    return []


def _extract_authors_from_cells(cells: list[Tag]) -> list[ParsedAuthor]:
    """Extract author + affiliation from table cells."""
    results: list[ParsedAuthor] = []
    for cell in cells:
        bolds = cell.find_all("span", class_=re.compile(r"ltx_font_bold"))
        if not bolds:
            continue
        name = _clean_single_author_text(bolds[0])
        if not name:
            continue
        affils: list[str] = []
        for italic in cell.find_all("span", class_=re.compile(r"ltx_font_italic")):
            aff_text = _clean_single_author_text(italic)
            if aff_text and aff_text != name and _looks_like_affiliation(aff_text):
                affils.append(aff_text)
        results.append(ParsedAuthor(name=name, affiliations=dedupe_strings(affils)))
    return results


def _pair_bold_italic_spans(bolds: list[Tag], italics: list[Tag]) -> list[ParsedAuthor]:
    """Pair bold spans (names) with the nearest following italic spans (affiliations)."""
    # Merge into true document order. Sorting the two find_all lists by
    # sourceline cannot interleave tags sharing a line, and fragments
    # re-parsed via BeautifulSoup(str(tag)) carry sourceline=None entirely —
    # both degenerate to "all bolds first", letting the first bold swallow
    # every italic as its affiliation. A single traversal of the shared root
    # yields the exact interleaved sequence.
    bold_ids = {id(b) for b in bolds}
    italic_ids = {id(i) for i in italics}
    root: Tag | None = next((t for t in (*bolds, *italics)), None)
    while root is not None and root.parent is not None:
        root = root.parent
    if root is None:
        return []
    all_nodes: list[tuple[Tag, str]] = [
        (node, "bold" if id(node) in bold_ids else "italic")
        for node in root.descendants
        if isinstance(node, Tag) and (id(node) in bold_ids or id(node) in italic_ids)
    ]

    results: list[ParsedAuthor] = []
    i = 0  # type: ignore[assignment]
    while i < len(all_nodes):  # type: ignore[operator]
        node, kind = all_nodes[i]  # type: ignore
        if kind == "bold":
            name = _clean_single_author_text(node)
            if name:
                # Collect following italic spans until next bold
                affils: list[str] = []
                j = i + 1  # type: ignore[operator]
                while j < len(all_nodes) and all_nodes[j][1] == "italic":
                    aff_text = _clean_single_author_text(all_nodes[j][0])
                    if aff_text and aff_text != name and _looks_like_affiliation(aff_text):
                        affils.append(aff_text)
                    j += 1
                results.append(ParsedAuthor(name=name, affiliations=dedupe_strings(affils)))
        i += 1  # type: ignore[assignment, operator]

    return results


def _parse_sequential_author_spans(container: Tag) -> list[ParsedAuthor]:
    """Parse flat sequential spans: bold = name, following non-bold = affiliation."""
    # Gather all meaningful text nodes from the container's children
    candidates: list[tuple[Tag | NavigableString, bool]] = []
    for child in container.children:
        if isinstance(child, NavigableString):
            text = str(child).strip()
            if text:
                candidates.append((child, False))
        elif isinstance(child, Tag):
            if child.name in ("script", "style"):
                continue
            # Skip nested structures that are already handled
            classes = " ".join(css_classes(child))
            if "ltx_creator" in classes or "ltx_role_author" in classes or "ltx_author" in classes:
                # Let structured parser handle these
                continue
            text = _get_clean_text(child)
            if text:
                is_bold = "ltx_font_bold" in classes or child.name in ("b", "strong")
                candidates.append((child, is_bold))

    if not candidates:
        return []

    # Try to pair names with affiliations
    results: list[ParsedAuthor] = []
    i = 0
    while i < len(candidates):
        node, is_bold = candidates[i]
        text = _get_clean_text(node) if isinstance(node, Tag) else str(node).strip()
        text = re.sub(r"\s+", " ", text).strip()

        # Skip empty / invalid
        if not text or _EMAIL_RE.match(text) or _FOOTNOTE_MARKER_RE.match(text):
            i += 1
            continue

        # Skip footnote keywords
        if any(marker in text.lower() for marker in _SKIP_KEYWORDS):
            i += 1
            continue

        # Skip very long text (likely contribution statements)
        if len(text) > get_settings().parsing.max_author_part_length:
            i += 1
            continue

        # Skip sentences
        if text.count(".") > 1 or (text.endswith(".") and len(text) > 40):
            i += 1
            continue

        # Determine if this is a name or affiliation
        if is_bold or _looks_like_name(text):
            # It's a name
            name = text.lstrip("&").strip()
            if not name:
                i += 1
                continue

            # Look ahead for affiliation(s)
            affils: list[str] = []
            j = i + 1
            while j < len(candidates):
                next_node, next_bold = candidates[j]
                next_text = _get_clean_text(next_node) if isinstance(next_node, Tag) else str(next_node).strip()
                next_text = re.sub(r"\s+", " ", next_text).strip()

                if not next_text or _EMAIL_RE.match(next_text) or _FOOTNOTE_MARKER_RE.match(next_text):
                    j += 1
                    continue
                if any(marker in next_text.lower() for marker in _SKIP_KEYWORDS):
                    j += 1
                    continue

                # If we hit another name, stop
                if next_bold or _looks_like_name(next_text):
                    break

                # If it looks like an affiliation, collect it
                if _looks_like_affiliation(next_text):
                    affils.append(next_text)
                    j += 1
                else:
                    # Ambiguous: if short, might be part of name; otherwise skip
                    break

            affils = dedupe_strings(affils)
            results.append(ParsedAuthor(name=name, affiliations=affils))
            i = j
        else:
            # Not a name, skip
            i += 1

    return results


def _looks_like_name(text: str) -> bool:
    """Heuristic: does ``text`` look like a person name (not affiliation)?"""
    # Strip footnote markers
    cleaned = re.sub(r"[\*†‡§¶‖#♯\d]+$", "", text).strip()
    if not cleaned:
        return False

    words = cleaned.split()
    # Names are typically 2-5 words
    if len(words) > 6:
        return False

    # Affiliation keywords in the text → probably not a name. Word-boundary
    # match: a substring test would flag "Smith" (mit), "Princeton" (inc),
    # "Alibaba" (lab) as affiliations and drop real authors.
    lower = cleaned.lower()
    for kw in _AFFILIATION_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", lower):
            return False

    # Contains comma → likely affiliation or multi-part address
    if "," in cleaned:
        return False

    # All caps → likely acronym/institution
    if cleaned.isupper() and len(cleaned) > 3:
        return False

    # Looks like an email
    return "@" not in cleaned


def _looks_like_affiliation(text: str) -> bool:
    """Heuristic: does ``text`` look like an affiliation line?"""
    cleaned = text.strip()
    if not cleaned or len(cleaned) < 2:
        return False

    # Contains affiliation keyword
    lower = cleaned.lower()
    for kw in _AFFILIATION_KEYWORDS:
        if kw in lower:
            return True

    # Contains address-like elements (city, country)
    if re.search(r"\b[A-Z][a-z]+,\s*[A-Z][a-zA-Z\s]+\b", cleaned):
        return True

    # Looks like "Org1 and Org2"
    if " and " in lower and len(cleaned.split()) <= 6:
        for part in lower.split(" and "):
            if any(kw in part for kw in _AFFILIATION_KEYWORDS):
                return True

    # Short text (1-4 words) that doesn't look like a name → could be affiliation
    words = cleaned.split()
    if 1 <= len(words) <= 4:
        # If it contains digits or special chars, likely not a name
        if re.search(r"[\d()\[\]]", cleaned):
            return True
        # Single-word capitalized text could be an org (e.g. "DeepMind")
        if len(words) == 1 and cleaned[0].isupper():
            return True

    return False


def _get_clean_text(tag: Tag) -> str:
    r"""Get normalized text from a tag, removing footnote markers.

    ``<annotation encoding="application/x-tex">`` nodes duplicate the MathML
    unicode rendering with the raw LaTeX source (e.g. ``𝒙`` + ``\bm{x}``);
    drop them so headings/titles render only the clean math glyph.
    """
    clone = BeautifulSoup(str(tag), "html.parser")
    for sup in clone.find_all("sup"):
        sup.decompose()
    for note in clone.find_all(class_=re.compile(r"ltx_note|ltx_role_footnote")):
        note.decompose()
    for annotation in clone.find_all("annotation"):
        annotation.decompose()
    text = clone.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def _clean_single_author_text(node: Tag | NavigableString) -> str:
    """Extract a single clean text string from a node, filtering out noise."""
    text = str(node).strip() if isinstance(node, NavigableString) else _get_clean_text(node)

    if not text:
        return ""

    # Strip leading &
    text = text.lstrip("&").strip()

    # Skip emails
    if _EMAIL_RE.match(text):
        return ""

    # Skip pure numbers
    if text.isdigit():
        return ""

    # Skip footnote markers
    if _FOOTNOTE_MARKER_RE.match(text):
        return ""

    # Skip footnote keywords
    if any(marker in text.lower() for marker in _SKIP_KEYWORDS):
        return ""

    # Skip very long text
    if len(text) > get_settings().parsing.max_author_part_length:
        return ""

    # Skip sentences
    if text.count(".") > 1 or (text.endswith(".") and len(text) > 40):
        return ""

    return text
