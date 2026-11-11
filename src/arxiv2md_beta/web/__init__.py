"""Web article ingestion (WeChat / Zhihu / generic blogs) — independent of the paper IR pipeline."""

from arxiv2md_beta.web.ingest import WebArticle, ingest_web_article

__all__ = ["WebArticle", "ingest_web_article"]
