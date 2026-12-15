"""DeepSeek API 文档发布说明页（如 /news/news261214/）：版本能力要点与开源权重链接。"""
from __future__ import annotations

from playwright.sync_api import Page


class DeepSeekReleaseNotesPage:
    def __init__(self, page: Page):
        self.page = page
        self.title = page.locator("h1").first
        self.article = page.locator("article").first

    def open(self, api_docs_url: str, path: str) -> None:
        self.page.goto(f"{api_docs_url}{path}", wait_until="domcontentloaded")
        self.title.wait_for(state="visible")

    def body_text(self) -> str:
        return self.article.inner_text()

    def link_hrefs(self) -> list[str]:
        hrefs = self.article.locator("a").evaluate_all(
            "(elements) => elements.map((element) => element.getAttribute('href') || '')"
        )
        return [href for href in hrefs if href]
