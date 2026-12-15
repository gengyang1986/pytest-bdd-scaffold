"""DeepSeek API 文档「Change Log」页（/updates/）：条目按日期倒序排列。

实地核对（2026-12-15）：所有条目都在同一个 article 内，每条以 "Date: yyyy-mm-dd" 行开头，
下一行是版本标题；页面标题里带零宽字符，读取时统一清洗。
本页面对象只解析「首条（最新）」条目的文本，供 step 断言。
"""
from __future__ import annotations

import re

from playwright.sync_api import Page

_ZERO_WIDTH = "\u200b\u200c\u200d\u2060\ufeff"
_DATE_LINE = re.compile(r"^Date:\s*(\d{4}-\d{2}-\d{2})")


def _clean(text: str) -> str:
    return text.translate({ord(char): None for char in _ZERO_WIDTH}).strip()


class DeepSeekUpdatesPage:
    """API 文档更新日志页。"""

    def __init__(self, page: Page):
        self.page = page
        self.heading = page.locator("h1").first
        self.article = page.locator("article").first

    def latest_entry_text(self) -> str:
        lines = [line.strip() for line in self.article.inner_text().splitlines()]
        start = next((index for index, line in enumerate(lines) if _DATE_LINE.match(_clean(line))), None)
        if start is None:
            raise AssertionError("更新日志页未找到形如 'Date: yyyy-mm-dd' 的条目")
        end = next(
            (index for index in range(start + 1, len(lines)) if _DATE_LINE.match(_clean(lines[index]))),
            len(lines),
        )
        return "\n".join(lines[start:end])

    def latest_entry_date(self) -> str:
        first_line = _clean(self.latest_entry_text().splitlines()[0])
        match = _DATE_LINE.match(first_line)
        if not match:
            raise AssertionError(f"更新日志首条日期行无法解析：{first_line!r}")
        return match.group(1)

    def latest_entry_title(self) -> str:
        for line in self.latest_entry_text().splitlines()[1:]:
            cleaned = _clean(line)
            if cleaned:
                return cleaned
        raise AssertionError("更新日志首条未找到版本标题行")
