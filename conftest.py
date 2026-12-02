"""统一 fixtures。可选能力对应的模块不存在时静默跳过。"""
import os
import pytest

try:
    from support.web import *  # noqa: F401,F403
except ImportError:
    pass

try:
    from support.mobile import *  # noqa: F401,F403
except ImportError:
    pass


@pytest.fixture(scope="session")
def base_url():
    value = os.getenv("BASE_URL", "").strip()
    if not value:
        pytest.skip("未设置 BASE_URL：请在执行环境或本地 .env 中配置")
    return value.rstrip("/")
