"""HTTP cache policy for the hust spider: keep the cache, but never trust it for pages that change.

The hust spider caches every page (HTTPCACHE_ENABLED, no expiry) so pages can be re-extracted
without downloading them again. But a cached home or category page is the page as it was on the
first crawl: a later crawl that reads it from the cache never sees the articles published since.
In the 2026-12-20 server crawl most subdomains were answered from the cache (download time 0.0 s)
and gave 0 new pages.

Requests marked meta["ir_refresh"] (the start pages and pages one link from them, which the spider
fetches for their links) are downloaded again; the cache is updated with the new copy, and a failed
download still falls back to the cached one. Other pages (articles) are still read from the cache.
"""
from __future__ import annotations

from scrapy.extensions.httpcache import DummyPolicy


class RefreshListingsPolicy(DummyPolicy):
    def is_cached_response_fresh(self, cachedresponse, request) -> bool:
        return not request.meta.get("ir_refresh")

    def is_cached_response_valid(self, cachedresponse, response, request) -> bool:
        # called with the new download: use it unless it failed (5xx)
        return response.status >= 500
