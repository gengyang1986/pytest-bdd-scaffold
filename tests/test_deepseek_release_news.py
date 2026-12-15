"""DeepSeek 官网版本发布信息 BDD 步骤（pytest-bdd + Playwright sync API）。

被测对象是外部公开站点，站点地址只从环境变量读取（缺失时 skip，提示里写出变量名）：
  DEEPSEEK_SITE_URL       官网根地址（用例访问 /zh-cn/、/zh-cn/news/）
  DEEPSEEK_API_DOCS_URL   API 文档根地址（发布说明页用例需要；首页公告横幅自带绝对链接）

页面定位依据（2026-12-15 实地核对）：
  首页公告横幅    首个 a[href*="/updates/"]，target=_blank，点击后在新标签页打开
  API 更新日志    article 内条目以 "Date: yyyy-mm-dd" 行起始，下一行是版本标题
  发布说明页      h1 标题 + 正文 + Hugging Face / ModelScope 权重链接
  研究与动态列表  h1 "Research & News"，首条卡片含日期与标题，点击同标签页跳转
  新闻详情页      h1 标题、Read Paper（技术报告 PDF）、目录锚点 a[href="#..."]
                  （站点平滑滚动且不保留 URL hash，故锚点以标题进入视口断言）

参数化 step 统一使用 parsers.re 并对参数做去引号清洗，
避免 feature 中带引号/不带引号（或全角/半角引号）差异导致 StepDefinitionNotFoundError。

执行：DEEPSEEK_SITE_URL=... DEEPSEEK_API_DOCS_URL=... pytest -m ui
"""
from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect
from pytest_bdd import given, parsers, scenarios, then, when

from pages.deepseek_home_page import DeepSeekHomePage
from pages.deepseek_news_detail_page import DeepSeekNewsDetailPage
from pages.deepseek_news_list_page import DeepSeekNewsListPage
from pages.deepseek_release_notes_page import DeepSeekReleaseNotesPage
from pages.deepseek_updates_page import DeepSeekUpdatesPage
from support import env as env_support

scenarios("../features/deepseek_release_news.feature")

SITE_URL_ENV = "DEEPSEEK_SITE_URL"
API_DOCS_URL_ENV = "DEEPSEEK_API_DOCS_URL"

# 快照数据：官方发布新版本后需与 feature 一起更新
RELEASE_NOTES_PATH = "/news/news261214/"
TECH_REPORT_SUFFIX = "DeepSeek_V41_Tech_Report.pdf"
HF_WEIGHTS_PATH = "huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214"
MS_WEIGHTS_PATH = "modelscope.cn/models/deepseek-ai/DeepSeek-V4.1-Flash-1214"

UPDATES_URL_PATTERN = re.compile(r"/updates/?$")
NEWS_DETAIL_URL_PATTERN = re.compile(r"/news/deepseek-v4-1-flash/?$")

_QUOTE_CHARS = "\"'\u201c\u201d\u2018\u2019"


def _clean(value: str) -> str:
    """去掉参数两侧空白与成对/单个引号，兼容 feature 带引号或不带引号的写法。"""
    value = (value or "").strip()
    while len(value) >= 2 and value[0] in _QUOTE_CHARS and value[-1] in _QUOTE_CHARS:
        value = value[1:-1].strip()
    return value.strip(_QUOTE_CHARS).strip()


@pytest.fixture(scope="session")
def site_url() -> str:
    value = env_support.get(SITE_URL_ENV)
    if not value:
        pytest.skip(f"缺少环境变量 {SITE_URL_ENV}：请在「环境管理」中配置被测官网站点根地址")
    return value.rstrip("/")


@pytest.fixture(scope="session")
def api_docs_url() -> str:
    value = env_support.get(API_DOCS_URL_ENV)
    if not value:
        pytest.skip(f"缺少环境变量 {API_DOCS_URL_ENV}：请在「环境管理」中配置被测 API 文档站点根地址")
    return value.rstrip("/")


@pytest.fixture
def ctx():
    """场景内共享数据：跳转后的活动 page、锚点 id。"""
    return {}


def _page_of(ctx, page: Page) -> Page:
    """公告横幅在新标签页打开，跳转后以新标签页作为断言对象。"""
    return ctx.get("page") or page


# ==================== Given ====================


@given("我打开 DeepSeek 官网首页")
def _open_home(page, site_url):
    DeepSeekHomePage(page).open(site_url)


@given("我打开 DeepSeek 官网「研究与动态」列表页")
def _open_news_list(page, site_url):
    DeepSeekNewsListPage(page).open(site_url)


@given("我打开 DeepSeek 官网「研究与动态」列表页并进入首条新闻")
def _open_first_news(page, site_url, ctx):
    news_list = DeepSeekNewsListPage(page)
    news_list.open(site_url)
    ctx["page"] = news_list.open_first_news()


@given("我打开 API 文档的 V4.1-Flash-1214 发布说明页")
def _open_release_notes(page, api_docs_url):
    DeepSeekReleaseNotesPage(page).open(api_docs_url, RELEASE_NOTES_PATH)


# ==================== When ====================


@when("我点击首页公告横幅")
def _click_announcement(page, ctx):
    ctx["page"] = DeepSeekHomePage(_page_of(ctx, page)).open_announcement()


@when("我点击列表首条新闻")
def _click_first_news(page, ctx):
    ctx["page"] = DeepSeekNewsListPage(_page_of(ctx, page)).open_first_news()


@when(parsers.re(r"我点击详情页目录锚点\s+(?P<text>.+)"))
def _click_toc_anchor(page, ctx, text):
    ctx["anchor_id"] = DeepSeekNewsDetailPage(_page_of(ctx, page)).click_toc_anchor(_clean(text))


# ==================== Then ====================


@then(parsers.re(r"首页公告横幅应提示最新版本\s+(?P<version>.+)"))
def _then_announcement_version(page, ctx, version):
    expect(DeepSeekHomePage(_page_of(ctx, page)).announcement).to_contain_text(_clean(version))


@then("首页公告横幅应链接到 API 文档更新日志")
def _then_announcement_href(page, ctx):
    href = DeepSeekHomePage(_page_of(ctx, page)).announcement_href()
    assert UPDATES_URL_PATTERN.search(href), f"首页公告横幅未指向 API 文档更新日志：{href!r}"


@then("页面应进入 API 文档更新日志")
def _then_on_updates_page(page, ctx):
    current = _page_of(ctx, page)
    expect(current).to_have_url(UPDATES_URL_PATTERN)
    expect(DeepSeekUpdatesPage(current).heading).to_contain_text("Change Log")


@then(parsers.re(r"更新日志首条日期应为\s+(?P<date>.+)"))
def _then_latest_entry_date(page, ctx, date):
    expected = _clean(date)
    actual = DeepSeekUpdatesPage(_page_of(ctx, page)).latest_entry_date()
    assert actual == expected, f"更新日志首条日期不符：期望 {expected!r}，实际 {actual!r}"


@then(parsers.re(r"更新日志首条标题应为\s+(?P<title>.+)"))
def _then_latest_entry_title(page, ctx, title):
    expected = _clean(title)
    actual = DeepSeekUpdatesPage(_page_of(ctx, page)).latest_entry_title()
    assert actual == expected, f"更新日志首条标题不符：期望 {expected!r}，实际 {actual!r}"


@then(parsers.re(r"更新日志首条内容应包含\s+(?P<text>.+)"))
def _then_latest_entry_contains(page, ctx, text):
    needle = _clean(text)
    entry = DeepSeekUpdatesPage(_page_of(ctx, page)).latest_entry_text()
    assert needle in entry, f"更新日志首条内容未包含 {needle!r}"


@then(parsers.re(r"发布说明页主标题应为\s+(?P<title>.+)"))
def _then_release_notes_title(page, ctx, title):
    expect(DeepSeekReleaseNotesPage(_page_of(ctx, page)).title).to_contain_text(_clean(title))


@then(parsers.re(r"发布说明正文应包含\s+(?P<text>.+)"))
def _then_release_notes_contains(page, ctx, text):
    needle = _clean(text)
    body = DeepSeekReleaseNotesPage(_page_of(ctx, page)).body_text()
    assert needle in body, f"发布说明正文未包含 {needle!r}"


@then("发布说明页应提供 Hugging Face 权重地址")
def _then_hf_weights(page, ctx):
    hrefs = DeepSeekReleaseNotesPage(_page_of(ctx, page)).link_hrefs()
    assert any(HF_WEIGHTS_PATH in href for href in hrefs), (
        f"未找到 Hugging Face 权重地址（期望包含 {HF_WEIGHTS_PATH}）：{hrefs}"
    )


@then("发布说明页应提供 ModelScope 权重地址")
def _then_modelscope_weights(page, ctx):
    hrefs = DeepSeekReleaseNotesPage(_page_of(ctx, page)).link_hrefs()
    assert any(MS_WEIGHTS_PATH in href for href in hrefs), (
        f"未找到 ModelScope 权重地址（期望包含 {MS_WEIGHTS_PATH}）：{hrefs}"
    )


@then(parsers.re(r"列表页主标题应为\s+(?P<text>.+)"))
def _then_news_list_heading(page, ctx, text):
    expect(DeepSeekNewsListPage(_page_of(ctx, page)).heading).to_contain_text(_clean(text))


@then(parsers.re(r"列表首条新闻应显示日期\s+(?P<date>.+)"))
def _then_first_news_date(page, ctx, date):
    expected = _clean(date)
    text = DeepSeekNewsListPage(_page_of(ctx, page)).first_news_text()
    assert expected in text, f"列表首条新闻未显示日期 {expected!r}"


@then(parsers.re(r"列表首条新闻应显示标题\s+(?P<title>.+)"))
def _then_first_news_title(page, ctx, title):
    expected = _clean(title)
    text = DeepSeekNewsListPage(_page_of(ctx, page)).first_news_text()
    assert expected in text, f"列表首条新闻未显示标题 {expected!r}"


@then("页面应进入该发布新闻详情页")
def _then_on_news_detail(page, ctx):
    current = _page_of(ctx, page)
    expect(current).to_have_url(NEWS_DETAIL_URL_PATTERN)
    expect(DeepSeekNewsDetailPage(current).title).to_be_visible()


@then(parsers.re(r"详情页主标题应包含\s+(?P<text>.+)"))
def _then_detail_title_contains(page, ctx, text):
    expect(DeepSeekNewsDetailPage(_page_of(ctx, page)).title).to_contain_text(_clean(text))


@then(parsers.re(r"详情页应提供技术报告链接\s+(?P<text>.+)"))
def _then_tech_report_link(page, ctx, text):
    label = _clean(text)
    href = DeepSeekNewsDetailPage(_page_of(ctx, page)).link_href(label)
    assert href.endswith(TECH_REPORT_SUFFIX), (
        f"技术报告链接「{label}」不符合预期（期望以 {TECH_REPORT_SUFFIX} 结尾）：{href!r}"
    )


@then(parsers.re(r"详情页正文应包含\s+(?P<text>.+)"))
def _then_detail_contains(page, ctx, text):
    needle = _clean(text)
    body = DeepSeekNewsDetailPage(_page_of(ctx, page)).body_text()
    assert needle in body, f"详情页正文未包含 {needle!r}"


@then("页面应定位到该锚点")
def _then_anchor_in_viewport(page, ctx):
    current = _page_of(ctx, page)
    anchor_id = ctx.get("anchor_id")
    assert anchor_id, "未记录点击的目录锚点 id"
    expect(current.locator(f"#{anchor_id}")).to_be_in_viewport()