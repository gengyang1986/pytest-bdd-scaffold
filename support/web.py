"""Playwright Web fixtures。"""
from __future__ import annotations

import os

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright


@pytest.fixture(scope="session")
def browser() -> Browser:
    headless = os.getenv("HEADLESS", "1").lower() not in ("0", "false", "no")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture()
def page(browser: Browser) -> Page:
    base_url = os.getenv("BASE_URL", "").rstrip("/") or None
    context: BrowserContext = browser.new_context(base_url=base_url)
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()
