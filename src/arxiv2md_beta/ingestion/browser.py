"""Browser-rendered page fetch for sites behind JS challenges (e.g. Zhihu).

Zhihu serves a ``zse-ck`` v4 challenge page to plain HTTP clients: the
response is a 403 whose script computes a cookie and reloads. Only a real
browser can pass it, so fetching happens through Playwright driving the
system Chrome (``channel="chrome"``), falling back to Playwright's bundled
Chromium when no system Chrome exists. Playwright is an *optional*
dependency — :func:`render_page` raises :class:`NetworkError` with an
actionable install hint when missing.
"""

from __future__ import annotations

from arxiv2md_beta.exceptions import NetworkError

# The challenge page reloads itself after computing __zse_ck; waiting for the
# article shell (title or body container) doubles as "reload finished" — the
# challenge page contains neither.
_ZHIHU_CONTENT_SELECTOR = "h1.Post-Title, .Post-RichTextContainer, .RichText"

_STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
window.chrome = {runtime: {}};
Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
"""

_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def render_page(url: str, *, wait_selector: str = _ZHIHU_CONTENT_SELECTOR, timeout_ms: int = 45_000) -> str:
    """Load *url* in headless Chrome and return the fully-rendered HTML.

    Synchronous by design — callers run it via ``asyncio.to_thread`` so the
    async ingestion pipeline stays unblocked. Raises :class:`NetworkError`
    (with an actionable hint) when Playwright or a browser binary is missing,
    and when the page never resolves into content (challenge not passed).
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise NetworkError(
            f"{url} needs a JS-challenge-capable browser fetch. Install the "
            "optional dependency into the environment this CLI runs in: "
            "`uv tool install --force --editable --with playwright <repo>` "
            "(uv tool), `pip install 'arxiv2md-beta[browser]'` (pip), then "
            "`playwright install chromium` unless Google Chrome is on PATH"
        ) from exc

    try:
        with sync_playwright() as p:
            launch_args = ["--disable-blink-features=AutomationControlled"]
            try:
                browser = p.chromium.launch(channel="chrome", headless=True, args=launch_args)
            except Exception:
                browser = p.chromium.launch(headless=True, args=launch_args)
            try:
                context = browser.new_context(
                    user_agent=_CHROME_UA,
                    locale="zh-CN",
                    viewport={"width": 1280, "height": 2400},
                )
                context.add_init_script(_STEALTH_JS)
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    page.wait_for_selector(wait_selector, timeout=30_000)
                except Exception as exc:
                    raise NetworkError(
                        f"Browser fetched {url} but no content appeared within 30s — "
                        "the page may need login, is geo-blocked, or the challenge changed"
                    ) from exc
                page.wait_for_timeout(2_000)  # let lazy content settle
                return page.content()
            finally:
                browser.close()
    except NetworkError:
        raise
    except Exception as exc:
        raise NetworkError(f"Browser fetch failed for {url}: {exc}") from exc
