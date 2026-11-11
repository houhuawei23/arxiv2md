"""Constants shared across ingestion modules."""

from __future__ import annotations

# Desktop Chrome UA used for fetches that must look like a real browser
# (WeChat edges reject non-browser UAs; Zhihu serves a JS challenge page).
# Single source of truth — the web.py and browser.py copies had already
# drifted to different Chrome versions (audit batch C1).
CHROME_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
