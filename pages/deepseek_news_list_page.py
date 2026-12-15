"""DeepSeek 官网「研究与动态」列表页（/en/news/）：新闻卡片按日期倒序排列。

首条卡片即最新发布新闻；卡片链接同标签页跳转。
"""
from __future__ import annotations

from playwright.sync_api import Page


class DeepSeekNewsListPage:
    CARD_SELECTOR = 'a[href*="/news/"]'

    def __init__(self, page: Page):
        self.page = page
        self.heading = page.locator("h1").first
        self.cards = page.locator(self.CARD_SELECTOR)

    def open(self, site_url: str) -> None:
        self.page.goto(f"{site_url}/en/news/", wait_until="domcontentloaded")
        self.cards.first.wait_for(state="visible")

    def first_news_text(self) -> str:
        return self.cards.first.inner_text()

    def open_first_news(self) -> Page:
        """点击首条新闻卡片（同标签页跳转），返回详情页 page。"""
        self.cards.first.click()
        self.page.wait_for_load_state("domcontentloaded")
        return self.page
