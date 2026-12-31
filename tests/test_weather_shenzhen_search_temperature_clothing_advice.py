import os
import re

import pytest
from playwright.sync_api import expect
from pytest_bdd import scenarios, given, when, then, parsers

scenarios("../features/weather_shenzhen_search_temperature_clothing_advice.feature")

TEMPERATURE_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:℃|°C|°c|摄氏度)")
LABEL_TEMPERATURE_RE = re.compile(
    r"(?:当前|实时|今日)?\s*(?:气温|温度)[^0-9\-]{0,12}(-?\d+(?:\.\d+)?)"
)

SEARCH_INPUT_SELECTORS = (
    "input[placeholder*='城市']",
    "input[placeholder*='搜索']",
    "input[placeholder*='输入']",
    "input[name*='city']",
    "input[id*='city']",
    "input[id*='search']",
    "input[id*='txt']",
    "input[class*='search']",
    "input[type='search']",
)

SEARCH_SUBMIT_SELECTORS = (
    "button:has-text('搜索')",
    "button[type='submit']",
    "input[type='submit']",
    "a:has-text('搜索')",
)


@pytest.fixture
def ctx():
    return {}


def _site_url():
    url = os.getenv("WEATHER_SITE_URL")
    assert url, "缺少环境变量 WEATHER_SITE_URL（天气网站点地址），请在环境变量中配置后重试"
    return url.rstrip("/")


def _wait_visible(locator, timeout_ms):
    try:
        expect(locator).to_be_visible(timeout=timeout_ms)
        return True
    except AssertionError:
        return False


def _find_search_input(page):
    for selector in SEARCH_INPUT_SELECTORS:
        locator = page.locator(selector).first
        if _wait_visible(locator, 2000):
            return locator
    fallback = page.locator("input[type='text'], input:not([type])").first
    if _wait_visible(fallback, 10000):
        return fallback
    inputs = page.locator("input").evaluate_all(
        "els => els.map(e => ({id: e.id, name: e.name, type: e.type, "
        "placeholder: e.placeholder, cls: e.className}))"
    )
    raise AssertionError(
        f"天气网首页未找到城市搜索输入框，无法执行城市搜索；当前页面输入框: {inputs}"
    )


def _extract_temperature(text):
    labeled = LABEL_TEMPERATURE_RE.search(text)
    if labeled:
        return float(labeled.group(1))
    plain = TEMPERATURE_RE.search(text)
    if plain:
        return float(plain.group(1))
    return None


def _expected_keywords(temperature):
    if temperature >= 30:
        return ("短袖", "防晒")
    if temperature >= 24:
        return ("短袖", "薄长袖")
    if temperature >= 18:
        return ("长袖", "薄外套")
    if temperature >= 10:
        return ("夹克", "毛衣")
    return ("厚外套", "羽绒服")


@given("已配置天气网站点地址并打开天气网首页")
def _(page, ctx):
    url = _site_url()
    ctx["site_url"] = url
    page.goto(url, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    assert page.inner_text("body").strip(), (
        f"天气网首页未加载出任何内容，请检查环境变量 WEATHER_SITE_URL 配置的地址是否正确: {url}"
    )


@when(parsers.parse('在首页城市搜索框中输入城市 "{city}" 并提交搜索'))
def _(page, ctx, city):
    search_input = _find_search_input(page)
    search_input.fill(city)
    ctx["city"] = city

    before_url = page.url
    ctx["before_url"] = before_url
    search_input.press("Enter")

    navigated = False
    try:
        page.wait_for_url(lambda url: url != before_url, timeout=15000)
        navigated = True
    except Exception:
        navigated = False

    if not navigated:
        for selector in SEARCH_SUBMIT_SELECTORS:
            submit = page.locator(selector).first
            if _wait_visible(submit, 2000):
                submit.click()
                try:
                    page.wait_for_url(lambda url: url != before_url, timeout=15000)
                except Exception:
                    pass
                break

    page.wait_for_load_state("domcontentloaded")


@then(parsers.parse('页面应进入 "{city}" 的城市天气页并展示城市名称'))
def _(page, ctx, city):
    page.wait_for_load_state("domcontentloaded")
    body_locator = page.locator("body")
    _wait_visible(body_locator, 15000)
    expect(body_locator).to_contain_text(city, timeout=15000)


@then(parsers.parse("页面展示的当前气温应为 {min_temp} 至 {max_temp} 摄氏度之间的有效数值"))
def _(page, ctx, min_temp, max_temp):
    lower = float(min_temp)
    upper = float(max_temp)
    expect(page.locator("body")).to_be_visible(timeout=15000)
    body = page.inner_text("body")
    temperature = _extract_temperature(body)
    assert temperature is not None, "天气页面未展示可解析的当前气温（摄氏度），无法校验气温"
    assert lower <= temperature <= upper, (
        f"当前气温 {temperature}℃ 超出合理区间 {lower}℃ ~ {upper}℃"
    )
    ctx["temperature"] = temperature


@then("页面应输出与当前气温区间匹配的穿衣建议")
def _(page, ctx):
    temperature = ctx.get("temperature")
    assert temperature is not None, "缺少当前气温，无法校验穿衣建议"
    keywords = _expected_keywords(temperature)
    body = page.inner_text("body")
    assert any(keyword in body for keyword in keywords), (
        f"当前气温 {temperature}℃ 时页面未输出匹配的穿衣建议，期望文案包含关键词之一: {keywords}"
    )
