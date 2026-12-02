"""环境变量读取（约定：所有地址/账号都由「环境管理」提供，不在代码里写默认值）。

UI_BASE_URL   前端页面地址，例如 http://localhost:5173（兼容旧名 BASE_URL）
API_BASE_URL  后端接口根地址，例如 http://localhost:8080；
              未配置时回落到 `UI_BASE_URL + /api`（前端通过同源代理 /api 访问后端）

缺失时抛 EnvironmentNotConfigured，由 fixture 转成 skip 并提示去环境管理配置。
"""
import os


class EnvironmentNotConfigured(RuntimeError):
    """环境变量缺失或为空。"""


def _env(*names):
    for name in names:
        value = os.getenv(name)
        if value and value.strip():
            return value.strip()
    return None


def ui_base_url() -> str:
    value = _env("UI_BASE_URL", "BASE_URL")
    if not value:
        raise EnvironmentNotConfigured(
            "缺少环境变量 UI_BASE_URL（或 BASE_URL）：请在「环境管理」中选择/新建环境并配置前端页面地址"
        )
    return value.rstrip("/")


def api_base_url() -> str:
    value = _env("API_BASE_URL")
    if value:
        value = value.rstrip("/")
        return value if value.endswith("/api") else value + "/api"
    ui = _env("UI_BASE_URL", "BASE_URL")
    if ui:
        return ui.rstrip("/") + "/api"
    raise EnvironmentNotConfigured(
        "缺少环境变量 API_BASE_URL：请在「环境管理」中选择/新建环境并配置后端接口根地址（如 http://host:8080）"
    )
