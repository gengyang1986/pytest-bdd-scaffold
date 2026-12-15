"""DeepSeek 官网首页（/en/）：顶部版本更新公告横幅。

实地核对（2026-12-15）：公告横幅是整行链接，href 指向 API 文档更新日志，target=_blank，
点击后在新标签页打开，因此 open_announcement() 返回新标签页。
"""
from __future__ import annotations

from playwright.sync_api import Page


class DeepSeekHomePage:
    """首页公告横幅：指向最新版本的更新日志。"""

    def __init__(self, page: Page):
        self.page = page
        self.announcement = page.locator('a[href*="/updates/"]').first

    def open(self, site_url: str) -> None:
        self.page.goto(f"{site_url}/en/", wait_until="domcontentloaded")
        self.announcement.wait_for(state="visible")

    def announcement_href(self) -> str:
        return self.announcement.get_attribute("href") or ""

    def open_announcement(self) -> Page:
        """点击公告横幅，返回新打开的更新日志标签页。"""
        with self.page.context.expect_page() as popup_info:
            self.announcement.click()
        popup = popup_info.value
        popup.wait_for_load_state("domcontentloaded")
        return popup
