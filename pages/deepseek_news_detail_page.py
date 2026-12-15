"""DeepSeek 官网新闻详情页（如 /en/news/deepseek-v4-1-flash/）。

实地核对（2026-12-15）：目录锚点为页内 a[href="#..."]，站点平滑滚动且不保留 URL hash，
因此 click_toc_anchor() 返回锚点 id，由 step 断言该标题进入视口。
"""
from __future__ import annotations

from playwright.sync_api import Page


class DeepSeekNewsDetailPage:
    def __init__(self, page: Page):
        self.page = page
        self.title = page.locator("h1").first

    def body_text(self) -> str:
        return self.page.locator("body").inner_text()

    def link_href(self, text: str) -> str:
        return self.page.get_by_role("link", name=text).first.get_attribute("href") or ""

    def click_toc_anchor(self, text: str) -> str:
        anchor = self.page.get_by_role("link", name=text).first
        href = anchor.get_attribute("href") or ""
        anchor.click()
        return href.lstrip("#")
