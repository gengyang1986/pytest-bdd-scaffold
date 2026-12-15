from __future__ import annotations

"""环境变量读取：只引用名称，不在代码里写默认 URL、账号或密钥。"""
import os


def get(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name, default)
    return value.strip() if isinstance(value, str) else value


def require(name: str) -> str:
    value = get(name)
    if not value:
        raise RuntimeError(f"缺少环境变量 {name}：请在环境管理或执行环境中配置")
    return value
