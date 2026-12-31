"""Playwright Web fixtures。"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright


def _flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() not in ("0", "false", "no", "off")


def _artifact_root() -> Path | None:
    result_dir = os.getenv("RESULT_DIR", "").strip()
    if not result_dir:
        return None
    root = Path(result_dir) / "artifacts"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _slug(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z_.-]+", "-", value or "test").strip("-")[:120] or "test"


def _record_artifact(nodeid: str, scenario_name: str, kind: str, path: Path,
                     name: str, content_type: str) -> None:
    result_dir = os.getenv("RESULT_DIR", "").strip()
    if not result_dir or not path.is_file():
        return
    try:
        rel = path.relative_to(Path(result_dir)).as_posix()
    except ValueError:
        rel = path.as_posix()
    entry = {
        "nodeid": nodeid,
        "scenarioName": scenario_name,
        "type": kind,
        "name": name,
        "contentType": content_type,
        "path": rel,
        "size": path.stat().st_size,
    }
    with open(Path(result_dir) / "attachments.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """记录 call 阶段结果，供 page fixture 判断是否需要采集。"""
    outcome = yield
    report = outcome.get_result()
    setattr(item, "rep_" + report.when, report)


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_EXTRA_HTTP_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Sec-CH-UA": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "Sec-CH-UA-Mobile": "?0",
    "Sec-CH-UA-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}


@pytest.fixture(scope="session")
def browser() -> Browser:
    headless = os.getenv("HEADLESS", "1").lower() not in ("0", "false", "no")
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture()
def page(browser: Browser, request) -> Page:
    base_url = (os.getenv("BASE_URL") or os.getenv("baseUrl") or "").rstrip("/") or None
    capture_screenshot = _flag("CAPTURE_SCREENSHOT")
    capture_video = _flag("CAPTURE_VIDEO")
    capture_trace = _flag("CAPTURE_TRACE")
    failed_only = _flag("CAPTURE_FAILED_ONLY", True)
    nodeid = getattr(request.node, "nodeid", "test")
    scenario_name = getattr(request.node, "name", nodeid)
    artifact_root = _artifact_root()
    artifact_dir = (artifact_root / _slug(nodeid)) if artifact_root else None

    context_kwargs = {
        "base_url": base_url,
        "user_agent": os.getenv("PLAYWRIGHT_USER_AGENT") or DEFAULT_USER_AGENT,
        "locale": "zh-CN",
        "timezone_id": "Asia/Shanghai",
        "viewport": {"width": 1366, "height": 768},
        "extra_http_headers": DEFAULT_EXTRA_HTTP_HEADERS,
    }
    if capture_video and artifact_dir is not None:
        video_dir = artifact_dir / "video"
        video_dir.mkdir(parents=True, exist_ok=True)
        context_kwargs["record_video_dir"] = str(video_dir)

    context: BrowserContext = browser.new_context(**context_kwargs)
    tracing_path = (artifact_dir / "trace.zip") if (capture_trace and artifact_dir) else None
    if tracing_path is not None:
        context.tracing.start(screenshots=True, snapshots=True, sources=True)
    page = context.new_page()
    try:
        yield page
    finally:
        report = getattr(request.node, "rep_call", None)
        failed = bool(report is not None and report.failed)
        should_capture = (not failed_only) or failed
        if artifact_dir is not None and should_capture:
            if capture_screenshot:
                shot = artifact_dir / "screenshot.png"
                try:
                    page.screenshot(path=str(shot), full_page=True)
                    _record_artifact(nodeid, scenario_name, "screenshot", shot,
                                     "screenshot.png", "image/png")
                except Exception:
                    pass
            if tracing_path is not None:
                try:
                    context.tracing.stop(path=str(tracing_path))
                    _record_artifact(nodeid, scenario_name, "trace", tracing_path,
                                     "trace.zip", "application/zip")
                except Exception:
                    tracing_path = None
        elif tracing_path is not None:
            try:
                context.tracing.stop()
            except Exception:
                pass

        video = page.video
        video_path = None
        if video is not None and capture_video:
            try:
                video_path = Path(video.path())
            except Exception:
                video_path = None
        context.close()
        if video_path is not None and video_path.is_file():
            if should_capture and artifact_root is not None:
                try:
                    rel = video_path.relative_to(artifact_root)
                except ValueError:
                    rel = None
                if rel is not None:
                    _record_artifact(nodeid, scenario_name, "video", video_path,
                                     video_path.name, "video/webm")
            elif should_capture is False:
                try:
                    video_path.unlink()
                except Exception:
                    pass
