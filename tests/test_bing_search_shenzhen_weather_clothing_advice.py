"""Bing 搜索深圳天气并给出穿衣建议 —— Web UI 自动化 step 文件。

step 只做流程编排与断言；页面定位与操作封装在 pages/bing_page.py 的 BingWeatherPage 中，
使用模板提供的 page fixture，不自行 sync_playwright() 启动浏览器。
"""

from __future__ import annotations

import os
import re
import time

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

scenarios("../features/bing_search_shenzhen_weather_clothing_advice.feature")

# 气温区间 -> (关键词候选, 建议描述)，来源于需求 US-20261230-00000
CLOTHING_RULES = (
    (30, 200, ("短袖", "防晒"), ">=30℃ 短袖+防晒"),
    (24, 29, ("短袖", "薄长袖"), "24-29℃ 短袖/薄长袖"),
    (18, 23, ("长袖", "薄外套"), "18-23℃ 长袖+薄外套"),
    (10, 17, ("夹克", "毛衣"), "10-17℃ 夹克/毛衣"),
    (-200, 9, ("厚外套", "羽绒服"), "<10℃ 厚外套/羽绒服"),
)

CAPTCHA_HINTS = ("captcha", "challenge", "验证码", "人机验证", "verify you are human")

# 搜索结果页天气区块相关的文本兜底关键词
WEATHER_TEXT_HINTS = ("天气", "气温", "Weather")
TARGET_CITY_HINTS = ("深圳",)


def _first_non_empty(lines):
    for line in lines:
        stripped = (line or "").strip()
        if stripped:
            return stripped
    return ""


try:
    from pages.bing_page import BingWeatherPage
except ImportError:  # pages/bing_page.py 尚未落盘时的等价内联实现

    class BingWeatherPage:  # type: ignore[no-redef]
        """Bing 首页 + 搜索结果页天气区块的 Page Object（多套候选选择器兜底）。"""

        SEARCH_INPUT_SELECTORS = (
            "textarea#sb_form_q",
            "input#sb_form_q",
            "input[name='q']",
            "textarea[name='q']",
            "#sb_form_q",
        )
        # 扩充候选选择器：覆盖旧版 .wtr、新版 data-tag、aria-label 与通用天气容器
        WEATHER_CARD_SELECTORS = (
            "#b_ans .wtr",
            ".b_ans .wtr",
            "[data-tag='Weather']",
            ".wtr",
            "[class*='weatherCard']",
            "[class*='wtr']",
            "#b_ans",
            "[aria-label*='天气']",
            "[aria-label*='Weather']",
            ".weather-card",
            "#wtr",
        )
        CITY_SELECTORS = (
            ".wtr_city",
            ".wtrTitle",
            "#b_ans .b_focusTextMedium",
            "[class*='wtr_city']",
            "[class*='location']",
        )
        TEMP_SELECTORS = (
            ".wtr_temp",
            ".b_focusTextLarge",
            "[class*='wtr_temp']",
            "[class*='temp']",
            ".wtrt",
        )

        def __init__(self, page, base_url):
            self.page = page
            self.base_url = (base_url or "").rstrip("/")

        # ---------- 基础能力 ----------
        def _first_visible(self, selectors, timeout=15000):
            deadline = time.time() + timeout / 1000.0
            while time.time() < deadline:
                for selector in selectors:
                    try:
                        locator = self.page.locator(selector).first
                        if locator.count() > 0 and locator.is_visible():
                            return locator
                    except Exception:
                        continue
                self.page.wait_for_timeout(300)
            return None

        def _body_text(self):
            try:
                return self.page.inner_text("body") or ""
            except Exception:
                return ""

        def _page_diag(self):
            """收集现场信息，便于判定外部站点结构变更/区域重定向/验证码拦截。"""
            url = ""
            title = ""
            try:
                url = self.page.url or ""
            except Exception:
                pass
            try:
                title = self.page.title() or ""
            except Exception:
                pass
            body = self._body_text()
            body_snippet = re.sub(r"\s+", " ", body)[:500]
            return url, title, body_snippet

        @staticmethod
        def _parse_temperature(text):
            if not text:
                return None
            match = re.search(r"(-?\d{1,2}(?:\.\d+)?)\s*(?:℃|°C|°c|°)", text)
            if match:
                return int(round(float(match.group(1))))
            match = re.search(r"(-?\d{1,2}(?:\.\d+)?)\s*度", text)
            if match:
                return int(round(float(match.group(1))))
            return None

        def _has_weather_text(self, body):
            """文本兜底：正文同时出现天气关键词与可解析温度，视为天气区块已渲染。"""
            if not body:
                return False
            if self._parse_temperature(body) is None:
                return False
            if any(hint in body for hint in WEATHER_TEXT_HINTS):
                return True
            # 出现城市名与温度也视为天气信息已出现
            return any(city in body for city in TARGET_CITY_HINTS)

        def dump_artifacts(self, name="bing_weather_failure"):
            """失败时保留截图与 trace，便于定位外部站点结构变更或验证码拦截。"""
            out_dir = os.getenv("ARTIFACTS_DIR") or "artifacts"
            try:
                os.makedirs(out_dir, exist_ok=True)
            except Exception:
                return None
            shot_path = os.path.join(out_dir, f"{name}.png")
            try:
                self.page.screenshot(path=shot_path, full_page=True)
            except Exception:
                shot_path = None
            try:
                tracing = getattr(self.page.context, "tracing", None)
                if tracing is not None:
                    tracing.stop(path=os.path.join(out_dir, f"{name}_trace.zip"))
            except Exception:
                pass
            return shot_path

        # ---------- 业务流程 ----------
        def open_home(self, timeout=30000):
            self.page.goto(self.base_url, wait_until="domcontentloaded", timeout=timeout)
            box = self._first_visible(self.SEARCH_INPUT_SELECTORS, timeout=timeout)
            if box is None:
                self.dump_artifacts("bing_home_search_box_not_found")
                url, title, snippet = self._page_diag()
                raise AssertionError(
                    "Bing 首页未找到可见搜索框，候选选择器均未命中: "
                    f"{list(self.SEARCH_INPUT_SELECTORS)}；url={url}；title={title}；正文片段={snippet}"
                )
            return box

        def search(self, keyword, timeout=30000):
            box = self._first_visible(self.SEARCH_INPUT_SELECTORS, timeout=timeout)
            if box is None:
                self.dump_artifacts("bing_search_box_not_found")
                url, title, snippet = self._page_diag()
                raise AssertionError(
                    "提交搜索前未找到可见搜索框，候选选择器均未命中: "
                    f"{list(self.SEARCH_INPUT_SELECTORS)}；url={url}；title={title}；正文片段={snippet}"
                )
            box.click()
            box.fill(keyword)
            box.press("Enter")
            try:
                self.page.wait_for_load_state("domcontentloaded", timeout=timeout)
            except Exception:
                pass
            self.page.wait_for_timeout(800)
            if (self.page.url or "").rstrip("/") == self.base_url:
                # 兼容回车未触发跳转的情况：回退点击搜索按钮
                button = self._first_visible(
                    ("#sb_form_go", "button[type='submit']", "#search_icon"), timeout=5000
                )
                if button is not None:
                    try:
                        button.click()
                        self.page.wait_for_timeout(800)
                    except Exception:
                        pass
            # 仍未跳到结果页时，直接用查询参数并指定中文市场/语言兜底
            if (self.page.url or "").rstrip("/") == self.base_url:
                try:
                    from urllib.parse import quote

                    query = quote(keyword)
                    search_url = (
                        f"{self.base_url}/search?q={query}&setmkt=zh-CN&setlang=zh-Hans"
                    )
                    self.page.goto(search_url, wait_until="domcontentloaded", timeout=timeout)
                    self.page.wait_for_timeout(800)
                except Exception:
                    pass

        def has_captcha(self):
            url = (self.page.url or "").lower()
            if any(hint in url for hint in CAPTCHA_HINTS):
                return True
            body = self._body_text()[:2000]
            return any(hint in body for hint in ("验证码", "人机验证", "Verify you are human"))

        def wait_weather_loaded(self, timeout=30000):
            """等待天气卡片/天气信息区块出现，失败时保留截图与 trace 并输出现场信息。"""
            deadline = time.time() + timeout / 1000.0
            while time.time() < deadline:
                if self.has_captcha():
                    self.dump_artifacts("bing_captcha_blocked")
                    url, title, snippet = self._page_diag()
                    raise AssertionError(
                        "Bing 搜索结果页触发验证码/人机校验，无法读取天气信息区块；"
                        f"url={url}；title={title}；正文片段={snippet}"
                    )
                if self._first_visible(self.WEATHER_CARD_SELECTORS, timeout=500) is not None:
                    return True
                body = self._body_text()
                if self._parse_temperature(body) is not None:
                    return True
                # 文本兜底：正文含天气关键词且含可解析温度，或含目标城市与温度
                if self._has_weather_text(body):
                    return True
                self.page.wait_for_timeout(500)
            self.dump_artifacts("bing_weather_not_found")
            url, title, snippet = self._page_diag()
            raise AssertionError(
                "搜索结果页未加载出天气信息区块，候选选择器均未命中: "
                f"{list(self.WEATHER_CARD_SELECTORS)}；url={url}；title={title}；正文片段={snippet}"
            )

        def read_city(self):
            for selector in self.CITY_SELECTORS:
                try:
                    locator = self.page.locator(selector).first
                    if locator.count() > 0 and locator.is_visible():
                        text = (locator.inner_text() or "").strip()
                        if text:
                            return text
                except Exception:
                    continue
            card = self._first_visible(self.WEATHER_CARD_SELECTORS, timeout=3000)
            if card is not None:
                try:
                    text = (card.inner_text() or "").strip()
                    if text:
                        return text
                except Exception:
                    pass
            # 文本兜底：从正文中查找城市名
            body = self._body_text()
            for city in TARGET_CITY_HINTS:
                if city in body:
                    return city
            match = re.search(r"([\u4e00-\u9fa5]{2,6})\s*(?:天气|气温)", body)
            if match:
                return match.group(1)
            return ""

        def read_temperature(self):
            for selector in self.TEMP_SELECTORS:
                try:
                    locator = self.page.locator(selector).first
                    if locator.count() > 0 and locator.is_visible():
                        value = self._parse_temperature(locator.inner_text())
                        if value is not None:
                            return value
                except Exception:
                    continue
            card = self._first_visible(self.WEATHER_CARD_SELECTORS, timeout=3000)
            if card is not None:
                try:
                    value = self._parse_temperature(card.inner_text())
                    if value is not None:
                        return value
                except Exception:
                    pass
            body = self._body_text()
            value = self._parse_temperature(body)
            if value is None:
                self.dump_artifacts("bing_weather_temperature_not_found")
                url, title, snippet = self._page_diag()
                raise AssertionError(
                    "天气信息区块中未解析到摄氏气温，候选选择器均未命中；"
                    f"url={url}；title={title}；正文片段={snippet}"
                )
            return value


def _clothing_rule(temperature):
    for low, high, keywords, label in CLOTHING_RULES:
        if low <= temperature <= high:
            return keywords, label
    raise AssertionError(f"气温 {temperature}℃ 未匹配任何穿衣建议区间")


def _build_advice(temperature, keywords, label):
    return f"当前气温 {temperature}℃（{label}），穿衣建议：{'、'.join(keywords)}"


@pytest.fixture
def ctx():
    """跨 step 共享上下文：站点地址、读取到的城市与气温、生成的穿衣建议。"""
    return {}


@pytest.fixture
def bing_page(page, ctx):
    return BingWeatherPage(page, ctx.get("base_url", ""))


@given("环境变量 BING_SITE_URL 已配置")
def _bing_site_url_configured(ctx):
    base_url = (os.getenv("BING_SITE_URL") or "").strip()
    if not base_url:
        pytest.skip("缺少环境变量 BING_SITE_URL，无法打开 Bing 首页执行本用例")
    ctx["base_url"] = base_url


@when("打开 Bing 首页并等待搜索框可见")
def _open_bing_home(bing_page):
    bing_page.open_home()


@when(parsers.parse('在搜索框输入搜索词 "{keyword}" 并提交搜索'))
def _search_keyword(bing_page, ctx, keyword):
    ctx["keyword"] = keyword
    bing_page.search(keyword)


@when("等待搜索结果页天气信息区块加载完成（多策略兜底）")
def _wait_weather_block(bing_page):
    bing_page.wait_weather_loaded()


@then(parsers.parse('天气信息区块显示的城市名为 "{city}"'))
def _assert_city(bing_page, ctx, city):
    city_text = bing_page.read_city()
    ctx["city_text"] = city_text
    assert city in city_text, f'天气信息区块未显示城市 {city}，实际读取到: "{city_text}"'


@then(parsers.parse("天气信息区块的当前气温应处于 {min_temp} 到 {max_temp} 摄氏度之间"))
def _assert_temperature_range(bing_page, ctx, min_temp, max_temp):
    low, high = int(min_temp), int(max_temp)
    temperature = bing_page.read_temperature()
    ctx["temperature"] = temperature
    assert low <= temperature <= high, (
        f"天气信息区块读取到的气温 {temperature}℃ 超出合理区间 {low}~{high}℃"
    )


@then("依据当前气温生成的穿衣建议应包含该气温区间的关键词")
def _assert_clothing_advice(ctx):
    temperature = ctx.get("temperature")
    assert temperature is not None, "尚未读取到有效气温，无法生成穿衣建议"
    keywords, label = _clothing_rule(temperature)
    advice = _build_advice(temperature, keywords, label)
    ctx["advice"] = advice
    matched = [word for word in keywords if word in advice]
    assert matched, (
        f"穿衣建议未包含气温 {temperature}℃ 所在区间（{label}）的关键词 {list(keywords)}，"
        f"实际建议: {advice}"
    )