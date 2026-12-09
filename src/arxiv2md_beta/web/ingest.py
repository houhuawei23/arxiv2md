"""Web article ingestion: WeChat official account articles + generic blog pages.

Zhihu column articles (``zhuanlan.zhihu.com``) share this module via a
dedicated extractor (see :func:`_extract_zhihu`) and a browser-rendered
fetch path (:mod:`arxiv2md_beta.web.browser`).

Blog-style output contract (unlike the paper-oriented ingestion paths, this
family intentionally does **not** run the paper persist tail — no paper.yml,
no sidecars, no PDF):

    <base_output_dir>/<slug-of-title>/
    ├── index.md           # YAML front matter + article body
    └── images/            # localized article images, md rewritten to them

Shared infrastructure that IS reused: the HTTP client pool / rate limiter,
the ``.arxiv2md-paper`` claim marker (idempotency), and settings.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import yaml
from bs4 import BeautifulSoup, Tag

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.exceptions import IngestionError, NetworkError, NonRetryableNetworkError, StorageError
from arxiv2md_beta.network.http import acquire_rate_slot, get_http_client, http_request_slot
from arxiv2md_beta.output.layout import _claim_paper_output_dir, write_completion_sentinel
from arxiv2md_beta.params import ConvertParams
from arxiv2md_beta.utils.atomic_io import atomic_write_bytes_sync, atomic_write_text_sync
from arxiv2md_beta.utils.logging_config import get_logger
from arxiv2md_beta.utils.urls import redact_sensitive_query
from arxiv2md_beta.web.constants import CHROME_USER_AGENT
from arxiv2md_beta.web.urls import (
    WEB_WECHAT,
    WEB_ZHIHU,
    WebQuery,
    identity_for_web_url,
    slugify_web_title,
)

logger = get_logger()

# WeChat rejects non-browser UAs on some edges; mp.weixin.qq.com article pages
# are public (no login), a desktop Chrome UA + empty Referer is enough.
_CHROME_UA = CHROME_USER_AGENT
_DOWNLOAD_CONCURRENCY = 8
# Per-image cap: image URLs come from untrusted article content, so a
# multi-GB "image" must not be buffered into memory.
_MAX_IMAGE_BYTES = 64 * 1024 * 1024

_EXT_BY_WX_FMT = {"jpeg": "jpg", "jpg": "jpg", "png": "png", "gif": "gif", "webp": "webp", "svg": "svg"}
_MAGIC_EXTS = ((b"\x89PNG", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"), (b"RIFF", "webp"), (b"<svg", "svg"))


@dataclass
class WebArticle:
    """Extracted article before image localization."""

    title: str
    markdown: str  # body with original (remote/absolute) image URLs
    account: str = ""
    author: str = ""
    date: str = ""  # YYYY-MM-DD when known
    source_url: str = ""
    warnings: list[str] = field(default_factory=list)


# ── Entry point ──────────────────────────────────────────────────────


async def ingest_web_article(params: ConvertParams, query: WebQuery, base_output_dir: Path) -> Path:
    """Fetch, extract, localize images and write blog-style output for *query*.

    Idempotency / --force / --dry-run are handled by the caller (mirrors
    ``cli.runner.convert._process_with``); this function always converts.
    """
    html = await _fetch_page(query)
    article = await asyncio.to_thread(_extract_article, html, query)

    if not article.markdown.strip():
        raise IngestionError(f"No extractable content found on {query.url}")

    # Claim via the same marker machinery as paper outputs → idempotency,
    # collision suffixes and find_completed_output_dir all work unchanged.
    article_dir = _claim_paper_output_dir(
        base_output_dir, slugify_web_title(article.title), identity_for_web_url(query.url)
    )
    if params.no_images:
        # Same switch as the paper path: keep remote image URLs, download nothing.
        logger.debug("[web] --no-images: keeping remote image URLs")
    else:
        images_dir = article_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        article.markdown = await _localize_images(article.markdown, images_dir, max_concurrency=params.concurrency)
    front_matter = params.md_front_matter
    if front_matter is None:
        front_matter = get_settings().output.md_front_matter
    await asyncio.to_thread(_write_output, article_dir, article, include_front_matter=front_matter)
    # Same completion contract as the paper path: the idempotency scan
    # only adopts directories whose artifacts all landed.
    write_completion_sentinel(article_dir)

    logger.info(f"[web] {article.title!r} → {article_dir}")
    return article_dir


# ── Fetch ────────────────────────────────────────────────────────────


async def _fetch_page(query: WebQuery) -> str:
    if query.kind == WEB_ZHIHU:
        return await _fetch_zhihu_page(query)
    await acquire_rate_slot()
    try:
        async with http_request_slot():
            headers = (
                {"User-Agent": _CHROME_UA, "Accept-Language": "zh-CN,zh;q=0.9"} if query.kind == WEB_WECHAT else None
            )
            resp = await get_http_client().get(query.url, headers=headers)
    except Exception as exc:  # httpx errors share no useful common base here
        raise NetworkError(f"Failed to fetch {query.url}: {exc}") from exc
    if resp.status_code == 404:
        raise NonRetryableNetworkError(f"Page not found: {query.url}", status_code=404)
    if resp.status_code >= 400:
        raise NetworkError(f"HTTP {resp.status_code} fetching {query.url}", status_code=resp.status_code)
    return resp.text


async def _fetch_zhihu_page(query: WebQuery) -> str:
    """Fetch a Zhihu column article.

    Zhihu answers plain HTTP clients with a 403 ``zse-ck`` v4 JS challenge,
    so the primary path renders the page in headless Chrome (Playwright).
    A plain fetch is still attempted first: it is one cheap request and
    future-proofing in case Zhihu ever relaxes the challenge.
    """
    await acquire_rate_slot()
    try:
        async with http_request_slot():
            resp = await get_http_client().get(
                query.url, headers={"User-Agent": _CHROME_UA, "Accept-Language": "zh-CN,zh;q=0.9"}
            )
    except Exception as exc:
        raise NetworkError(f"Failed to fetch {query.url}: {exc}") from exc
    if resp.status_code == 404:
        raise NonRetryableNetworkError(f"Page not found: {query.url}", status_code=404)
    if resp.status_code < 400 and "Post-RichText" in resp.text:
        return resp.text

    logger.info("[web] Zhihu challenge hit (HTTP {}); rendering in headless browser", resp.status_code)
    from arxiv2md_beta.web.browser import render_page

    return await asyncio.to_thread(render_page, query.url)


# ── Extraction ───────────────────────────────────────────────────────


def _extract_article(html: str, query: WebQuery) -> WebArticle:
    if query.kind == WEB_WECHAT:
        return _extract_wechat(html, query.url)
    if query.kind == WEB_ZHIHU:
        return _extract_zhihu(html, query.url)
    return _extract_generic_page(html, query.url)


def _extract_wechat(html: str, url: str) -> WebArticle:
    soup = BeautifulSoup(html, "lxml")

    title = _text_of(soup, "#activity-name") or _meta_of(soup, "og:title") or _title_tag(soup) or url
    account = _text_of(soup, "#js_name").strip() if _text_of(soup, "#js_name") else ""
    author = _text_of(soup, "#js_author_name") or ""
    date = _wechat_date(html)

    root = soup.select_one("#js_content")
    if root is None:
        raise IngestionError(
            f"WeChat article body (#js_content) not found on {url} — "
            "the link may point at a non-article page or an anti-crawler verification page"
        )
    for tag in root.find_all(["script", "style", "link", "svg"]):
        tag.decompose()
    for img in root.find_all("img"):
        src = img.get("data-src") or img.get("src") or ""
        alt = img.get("alt") or ""
        img.attrs = {"src": _absolutize(src, url)}
        if alt:
            img["alt"] = alt
    for pre in root.find_all("pre"):  # WeChat code-snippet blocks → fenced code
        lang = pre.get("data-lang") or ""
        # get_text() already decodes entities; re-parsing it as HTML ate
        # anything that looked like a tag (#include <vector>, a<b).
        code = (pre.find("code") or pre).get_text()
        fresh = soup.new_tag("pre")
        if lang:
            fresh["data-lang"] = lang
        inner = soup.new_tag("code")
        inner.string = code
        fresh.append(inner)
        pre.replace_with(fresh)

    markdown = _soup_to_markdown(root)
    return WebArticle(title=title, markdown=markdown, account=account, author=author, date=date, source_url=url)


def _extract_zhihu(html: str, url: str) -> WebArticle:
    """Extract a Zhihu column article (zhuanlan.zhihu.com) into Markdown.

    Zhihu-specific markup handled here:
    - equations: browser-rendered DOM holds ``span.ztext-math[data-eeimg]``
      with the LaTeX in ``data-tex``; SSR/initial-data holds
      ``img[eeimg] src=".../equation?tex=..."``. Both are restored to
      ``$tex$`` (inline) / ``$$tex$$`` (display, ``eeimg/data-eeimg="2"``);
    - ``link.zhihu.com/?target=<pct-encoded>`` redirect links → decoded
      target; ``zhida.zhihu.com/search`` entity-popups → unwrapped to text;
    - body images: ``data-original``/``data-actualsrc`` hold full-resolution
      sources, ``srcset`` variants are dropped;
    - zero-width characters (U+200B etc., sprinkled through Zhihu markup)
      are stripped from metadata and body.
    """
    soup = BeautifulSoup(html, "lxml")

    title = _text_of(soup, "h1.Post-Title") or _meta_of(soup, "og:title") or _title_tag(soup) or url
    author = _text_of(soup, ".AuthorInfo-name") or _meta_of(soup, "og:article:author")
    date = _normalize_date(_text_of(soup, ".ContentItem-time"))

    # The content div proper (Post-RichText) excludes the auto-generated TOC
    # card that lives in the surrounding Post-RichTextContainer.
    root = (
        soup.select_one(".RichText.Post-RichText")
        or soup.select_one(".Post-RichTextContainer .RichText")
        or soup.select_one(".Post-RichTextContainer")
        or soup.select_one(".RichText")
    )
    if root is None:
        raise IngestionError(
            f"Zhihu article body (.RichText.Post-RichText) not found on {url} — "
            "the link may be a Q&A page, a deleted article, or an anti-crawler verification page"
        )
    for tag in root.find_all(["script", "style", "svg", "button"]):
        tag.decompose()

    _zhihu_clean_links(root)
    math_segments = _zhihu_equations_to_math(root)

    for img in root.find_all("img"):
        src = img.get("data-original") or img.get("data-actualsrc") or img.get("src") or ""
        alt = img.get("alt") or ""
        img.attrs = {"src": _absolutize(src, url)}
        if alt:
            img["alt"] = alt

    markdown = _soup_to_markdown(root)
    # Math went through conversion as placeholders so markdownify's escaping
    # (`_` → `\_`, `*` → `\*`) cannot corrupt LaTeX inside $…$/$$…$$.
    # Restore high indices first: "-1" is a prefix of "-10" and would corrupt
    # the tail into stray digits if replaced first.
    for i in sorted(range(len(math_segments)), reverse=True):
        markdown = markdown.replace(f"ZHIHU-MATH-PLACEHOLDER-{i}", math_segments[i])
    markdown = _strip_zero_width(markdown)
    return WebArticle(
        title=_strip_zero_width(title),
        markdown=markdown,
        author=_strip_zero_width(author),
        date=date,
        source_url=url,
    )


def _zhihu_clean_links(root) -> None:
    """Normalize Zhihu link wrappers: decode redirects, unwrap entity popups."""
    for a in root.find_all("a"):
        href = a.get("href") or ""
        if "zhida.zhihu.com" in href:
            a.unwrap()  # entity-search popup link — keep the term as plain text
            continue
        if "link.zhihu.com" in href:
            target = parse_qs(urlparse(href).query).get("target", [""])[0]
            if target:
                a["href"] = target


def _zhihu_equations_to_math(root) -> list[str]:
    """Replace Zhihu equation nodes with placeholders; return the math strings.

    Two markup generations exist: browser-rendered ``span.ztext-math``
    (MathJax shell, LaTeX in ``data-tex``) and SSR ``img[eeimg]`` (``data-tex``
    or ``alt``). Display equations (``eeimg/data-eeimg="2"``) become ``$$…$$``.
    Placeholders (restored post-markdownify by the caller) keep LaTeX away
    from markdownify's escaping, which would mangle ``_`` and ``*``.
    """
    math_segments: list[str] = []
    for el in root.find_all(["span", "img"]):
        is_span_math = el.name == "span" and "ztext-math" in (el.get("class") or [])
        is_img_math = el.name == "img" and el.get("eeimg") is not None
        if not (is_span_math or is_img_math):
            continue
        if el.find_parent(class_="ztext-math") is not None:
            continue  # shell inside an outer math span — replaced wholesale below
        tex = (el.get("data-tex") or el.get("alt") or "").strip()
        if not tex:
            continue
        display = el.get("data-eeimg") == "2" or el.get("eeimg") == "2"
        math_segments.append(f"$$ {tex} $$" if display else f"${tex}$")
        el.replace_with(f"ZHIHU-MATH-PLACEHOLDER-{len(math_segments) - 1}")
    return math_segments


_ZERO_WIDTH_RE = re.compile("[\u200b\u2060\ufeff]")


def _strip_zero_width(text: str) -> str:
    """Drop zero-width characters Zhihu sprinkles into metadata and body."""
    return _ZERO_WIDTH_RE.sub("", text)


def _extract_generic_page(html: str, url: str) -> WebArticle:
    warnings: list[str] = []
    soup = BeautifulSoup(html, "lxml")
    page_meta = _page_meta(soup)  # title/date candidates from <head>, read before pruning

    pruned = _prune_chrome(soup)
    root = pruned.body or pruned
    _sanitize_dom(root)
    _absolutize_page_refs(root, url)

    # Tier 1: trafilatura main-content extraction on the pruned DOM (drops
    # nav/ads/infoboxes/edit-section chrome before identification).
    markdown, meta = _trafilatura_extract(str(pruned), url)
    if not markdown or not markdown.strip() or _has_mega_paragraph(markdown) or _dropped_content_images(markdown, root):
        # Tier 2: whole-page markdownify on the same pruned DOM. A
        # mega-paragraph (e.g. a references <table> flattened into one 10k-char
        # line) counts as extraction failure — structure was destroyed. A page
        # with content images that trafilatura dropped also degrades: layout
        # fidelity beats boilerplate stripping at that point.
        if markdown.strip():
            reason = "mega-paragraph" if _has_mega_paragraph(markdown) else "content images dropped"
            warnings.append(f"trafilatura output degenerated ({reason}); fell back to whole-page markdownify")
        else:
            warnings.append("trafilatura extraction empty; fell back to whole-page markdownify")
        markdown = _soup_to_markdown(root)
        meta = {}

    title = page_meta["title"] or (meta.get("title") or "").strip() or _title_tag(BeautifulSoup(html, "lxml")) or url
    author = (meta.get("author") or "").strip()
    date = page_meta["date"]
    return WebArticle(title=title, markdown=markdown, author=author, date=date, source_url=url, warnings=warnings)


# Selectors removed before extraction/whole-page conversion: site chrome that
# pollutes article Markdown (MediaWiki edit links, navboxes, banners, CMS
# boilerplate). Deliberately NOT pruned: references/reflists are content.
_PRUNE_SELECTORS = [
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "form",
    "nav",
    "aside",
    "header",
    "footer",
    '[role="navigation"]',
    ".navbox",
    ".vertical-navbox",
    ".sidebar",
    ".infobox",
    ".mw-editsection",
    ".mw-jump-link",
    ".noprint",
    ".ambox",
    ".catlinks",
    ".printfooter",
    "#siteSub",
    "#toc",
    ".toc",
]


_DANGEROUS_HREF_PREFIXES = ("javascript:", "data:", "vbscript:")


def _sanitize_dom(root) -> None:
    """Strip script-y link schemes and inline event handlers before conversion.

    Article HTML is untrusted input: ``[click](javascript:alert(1))`` and
    ``<table onclick=...>`` used to survive into the Markdown/raw-HTML output.
    """
    for a in root.find_all("a"):
        href = (a.get("href") or "").strip().lower()
        if href.startswith(_DANGEROUS_HREF_PREFIXES):
            del a["href"]
    for tag in root.find_all(True):
        for attr in [k for k in tag.attrs if k.lower().startswith("on")]:
            del tag[attr]


def _prune_chrome(soup: BeautifulSoup) -> BeautifulSoup:
    """Decompose site-chrome nodes listed in ``_PRUNE_SELECTORS`` (in place)."""
    # Lazy-load pattern: <noscript><img …></noscript> holds the real figure —
    # unwrap its imgs before dropping the noscript itself.
    for noscript in soup.find_all("noscript"):
        for img in noscript.find_all("img"):
            noscript.insert_before(img.extract())
    for selector in _PRUNE_SELECTORS:
        for node in soup.select(selector):
            node.decompose()
    return soup


def _page_meta(soup: BeautifulSoup) -> dict:
    """Head metadata: title/date candidates.

    Dates are meta-only — trafilatura text-scanned dates are citation noise
    (e.g. reference years).
    """
    site_name = _meta_content(soup.select_one("meta[property='og:site_name']"))
    title = _meta_content(soup.select_one("meta[property='og:title']"))
    h1 = soup.select_one("h1")
    h1_text = h1.get_text(strip=True) if isinstance(h1, Tag) else ""
    # og:title is the page's own declaration, but it often carries a site
    # suffix ("X - Wikipedia") while the h1 is the clean title. Prefer h1 only
    # when it is a shorter prefix/suffix of og:title; an unrelated short h1
    # ("Intro" on a blog post) must not win.
    if title and h1_text and len(h1_text) < len(title) and (title.endswith(h1_text) or title.startswith(h1_text)):
        title = h1_text
    title = title or h1_text
    if site_name and title:
        for sep in (" - ", " – ", " — ", " | "):
            suffix = f"{sep}{site_name}"
            if title.endswith(suffix):
                title = title[: -len(suffix)].strip()
                break
    date = ""
    for attr, prefer_modified in (
        ("article:modified_time", True),
        ("dcterms.modified", True),
        ("og:updated_time", True),
        ("article:published_time", False),
        ("dcterms.created", False),
    ):
        node = soup.select_one(f"meta[property='{attr}']") or soup.select_one(f"meta[name='{attr}']")
        if node:
            norm = _normalize_date(_meta_content(node))
            if norm:
                date = norm
                if prefer_modified:
                    break
    return {"title": title, "date": date, "site_name": site_name}


def _absolutize_page_refs(root, base_url: str) -> None:
    """Make img/link targets absolute so extraction keeps them.

    ``width``/``height`` must survive on images: ``_dropped_content_images``
    uses them to recognise a real figure on sites without Wikimedia/thumb URL
    markers. Replacing ``img.attrs`` with just ``src`` used to erase the only
    size signal, so a dropped 800x600 figure was never detected (no fallback,
    no warning — the article silently lost its images).

    Relative ``<a href>`` values are resolved too: the whole-page markdownify
    fallback otherwise emitted dead links (``/about``, ``page2``) exactly when
    extraction had already degraded.
    """
    for img in root.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        attrs = {"src": _absolutize(src, base_url)}
        for key in ("alt", "width", "height"):
            value = img.get(key)
            if value:
                attrs[key] = value
        img.attrs = attrs
    for a in root.find_all("a"):
        href = (a.get("href") or "").strip()
        if href and not href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            a["href"] = _absolutize(href, base_url)


def _is_content_image(src: str, *, width: str = "", height: str = "") -> bool:
    """Heuristic: figures worth keeping (skip icons/spacers)."""
    if "/thumb/" in src or "upload.wikimedia.org" in src:
        return True
    for raw in (width, height):
        digits = re.sub(r"[^0-9]", "", str(raw))
        if digits and int(digits) >= 150:
            return True
    return False


def _dropped_content_images(markdown: str, root) -> bool:
    """True when the DOM has content figures but the extraction kept none."""
    has_content_img = any(
        _is_content_image(img.get("src") or "", width=str(img.get("width") or ""), height=str(img.get("height") or ""))
        for img in root.find_all("img")
    )
    if not has_content_img:
        return False
    return not re.search(r"!\[[^\]]*\]\([^)]+\)", markdown)


def _trafilatura_extract(html: str, url: str) -> tuple[str, dict]:
    """Trafilatura → markdown, with metadata; returns ("", {}) when unavailable."""
    try:
        import trafilatura
    except ImportError:  # pragma: no cover - hard dependency, defensive only
        return "", {}

    meta = trafilatura.bare_extraction(
        html, url=url, include_tables=True, include_images=True, include_links=True, with_metadata=True
    )
    if not meta:
        return "", {}
    meta_dict = meta.as_dict() if hasattr(meta, "as_dict") else dict(meta)
    markdown = (
        trafilatura.extract(
            html,
            url=url,
            output_format="markdown",
            include_tables=True,
            include_images=True,
            include_links=True,
        )
        or ""
    )

    # Resolve relative image srcs against the page URL.
    def _abs_img(m: re.Match[str]) -> str:
        src = m.group(2).strip()
        return m.group(1) + (src if src.startswith("http") else _absolutize(src, url)) + m.group(3)

    markdown = re.sub(r"(!\[[^\]]*\]\()([^)]+)(\))", _abs_img, markdown)
    return markdown, meta_dict


def _has_mega_paragraph(markdown: str, *, max_line_chars: int = 5000) -> bool:
    """True when any single line is absurdly long — structure was flattened."""
    return any(len(line) > max_line_chars for line in markdown.splitlines())


# ── Image localization ───────────────────────────────────────────────


async def _localize_images(markdown: str, images_dir: Path, *, max_concurrency: int | None = None) -> str:
    """Download http(s) images referenced in *markdown* into *images_dir*.

    Rewrites every successfully downloaded reference to a relative
    ``images/<name>`` path; failed downloads keep their remote URL (with a
    warning) so the document never loses the source.
    """
    pattern = re.compile(r"(!\[[^\]]*\]\()(https?://[^)\s]+)(\))")
    urls: list[str] = []
    for m in pattern.finditer(markdown):
        u = m.group(2)
        if u not in urls:
            urls.append(u)
    # Raw-HTML tables keep <img src="..."> tags — localize those too.
    img_tag_re = re.compile(r'(<img[^>]+?src=")(https?://[^"]+)(")')
    for m in img_tag_re.finditer(markdown):
        u = m.group(2)
        if u not in urls:
            urls.append(u)

    client = get_http_client()
    # --concurrency overrides the module default, same as the paper path's
    # image pipeline (params.concurrency maps to the download semaphore).
    sem = asyncio.Semaphore(max_concurrency or _DOWNLOAD_CONCURRENCY)

    async def grab(u: str) -> tuple[str, bytes | None, str]:
        async with sem:
            await acquire_rate_slot()
            try:
                async with http_request_slot():
                    resp = await client.get(u, headers={"User-Agent": _CHROME_UA})
                resp.raise_for_status()
                ext = _guess_ext(u, resp)
                if ext is None:
                    logger.warning(
                        f"[web] image URL did not return an image, keeping remote URL: "
                        f"{u} (content-type: {resp.headers.get('content-type')})"
                    )
                    return u, None, ""
                if len(resp.content) > _MAX_IMAGE_BYTES:
                    logger.warning(
                        f"[web] image too large ({len(resp.content)} > {_MAX_IMAGE_BYTES} bytes), "
                        f"keeping remote URL: {u}"
                    )
                    return u, None, ""
                return u, resp.content, ext
            except Exception as exc:
                logger.warning(f"[web] image download failed, keeping remote URL: {u} ({exc})")
                return u, None, ""

    results = await asyncio.gather(*(grab(u) for u in urls))
    for u, data, ext in results:
        if not data:
            continue
        name = f"img_{hashlib.md5(u.encode()).hexdigest()[:8]}.{ext}"
        try:
            await asyncio.to_thread(atomic_write_bytes_sync, images_dir / name, data)
        except OSError as exc:
            raise StorageError(f"Cannot write image {images_dir / name}: {exc}") from exc
        markdown = markdown.replace(f"]({u})", f"](images/{name})")
        markdown = markdown.replace(f'src="{u}"', f'src="images/{name}"')
    return markdown


_EXT_BY_CONTENT_TYPE = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
}


def _guess_ext(url: str, resp) -> str | None:
    """Extension for a real image payload, or None when the response is not an image.

    Content-type *and* magic bytes both count as evidence; an HTML error page
    served with 200 used to land as ``img_xxxx.jpg``.
    """
    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    magic_ext = next((ext for magic, ext in _MAGIC_EXTS if resp.content.startswith(magic)), None)
    if not ctype.startswith("image/") and magic_ext is None:
        return None
    fmt_list = parse_qs(urlparse(url).query).get("wx_fmt")
    fmt = fmt_list[0].lower() if fmt_list else None
    if fmt in _EXT_BY_WX_FMT:
        return _EXT_BY_WX_FMT[fmt]
    return _EXT_BY_CONTENT_TYPE.get(ctype) or magic_ext or "jpg"


# ── Output ───────────────────────────────────────────────────────────


def _write_output(article_dir: Path, article: WebArticle, *, include_front_matter: bool = True) -> None:
    # audit6 B7: the hand-rolled front matter broke on real inputs — an
    # unquoted `source: <url>#frag` turned the fragment into a YAML comment,
    # and _yaml_escape never escaped backslashes inside its double-quoted
    # scalars. pyyaml's dumper quotes every shape correctly; insertion order
    # preserves the old key order and allow_unicode keeps CJK titles literal.
    if include_front_matter:
        meta: dict[str, str] = {"title": article.title}
        if article.account:
            meta["account"] = article.account
        if article.author:
            meta["author"] = article.author
        if article.date:
            meta["date"] = article.date
        meta["source"] = redact_sensitive_query(article.source_url)
        fm_lines = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=10**9).splitlines()
        text = "\n".join(["---", *fm_lines, "---", ""]) + article.markdown
    else:
        text = article.markdown
    # Atomic write: the idempotency check treats any non-empty *.md as a
    # finished article, so a crash mid-write must not leave a torn index.md.
    atomic_write_text_sync(article_dir / "index.md", text)
    for w in article.warnings:
        logger.warning(f"[web] {w}")


# ── Small helpers ────────────────────────────────────────────────────


def _soup_to_markdown(root) -> str:
    from markdownify import MarkdownConverter

    _sanitize_dom(root)

    # markdownify flattens <table> into inline text (mega-paragraphs); keep
    # tables as raw HTML instead — every renderer displays them correctly.
    tables: list[str] = []
    for i, table in enumerate(root.find_all("table")):
        placeholder = BeautifulSoup(f"<p>RAW-TABLE-PLACEHOLDER-{i}</p>", "lxml").p
        assert placeholder is not None
        tables.append(table.prettify())
        table.replace_with(placeholder)

    def code_language_callback(el) -> str:
        """Per-<pre> fence language: code's ``language-*`` class or pre's ``data-lang``."""
        lang = el.get("data-lang") or ""
        code = el.find("code")
        if isinstance(code, Tag):
            classes = code.get("class") or []
            if isinstance(classes, str):
                classes = classes.split()
            for cls in classes:
                if cls.startswith("language-"):
                    return cls[len("language-") :]
        return lang if isinstance(lang, str) else ""

    md = MarkdownConverter(
        heading_style="ATX", strip=["span"], code_language_callback=code_language_callback
    ).convert_soup(root)
    # Restore high indices first: "-1" is a prefix of "-10", so ascending
    # replacement lets table 2 overwrite table 11 (same class of bug as the
    # Zhihu math placeholders; ten tables is the threshold that hides it).
    for i in range(len(tables) - 1, -1, -1):
        md = md.replace(f"RAW-TABLE-PLACEHOLDER-{i}", tables[i])
    return re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"


def _absolutize(src: str, base_url: str) -> str:
    return urljoin(base_url, src.strip()) if src.strip() else src


def _text_of(soup: BeautifulSoup, selector: str) -> str:
    node = soup.select_one(selector)
    return node.get_text(strip=True) if isinstance(node, Tag) else ""


def _meta_of(soup: BeautifulSoup, prop: str) -> str:
    node = soup.find("meta", property=prop)
    if not isinstance(node, Tag):
        return ""
    return _meta_content(node)


def _meta_content(node) -> str:
    """Strip a meta tag's content attr (Tag.get may return str | list[str])."""
    if not isinstance(node, Tag):
        return ""
    content = node.get("content")
    return (content or "").strip() if isinstance(content, str) else ""


def _title_tag(soup: BeautifulSoup) -> str:
    return soup.title.get_text(strip=True) if soup.title else ""


def _wechat_date(html: str) -> str:
    m = re.search(r"var ?create_time ?= ?[\"'](\d+)[\"']?", html) or re.search(
        r"createTime[^>]*time\s*=\s*[\"']?(\d+)", html
    )
    if not m:
        return ""
    return datetime.fromtimestamp(int(m.group(1))).strftime("%Y-%m-%d")


def _normalize_date(raw: str) -> str:
    raw = raw.strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", raw)
    return m.group(0) if m else ""
