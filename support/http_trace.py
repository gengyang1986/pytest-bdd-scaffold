"""HTTP 请求/响应记录：写入 RESULT_DIR/artifacts/http 并登记 attachments.jsonl（type=http）。

平台执行时 runner 插件会设置 BDD_HTTP_TRACE_PLUGIN=1 并由插件统一采集（兼容未更新的旧脚手架，
避免重复记录）；本地直接 pytest 时由本模块记录。敏感请求头/字段会被掩码，正文有长度上限。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_NODEID: str | None = None
_SEQ = 0
_MAX_TEXT = 20_000
_SENSITIVE_HEADERS = {
    "authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key",
    "x-auth-token", "x-csrf-token", "x-xsrf-token", "token"
}
_SENSITIVE_KEYS = {
    "password", "passwd", "pwd", "token", "access_token", "accessToken", "refresh_token",
    "refreshToken", "secret", "apiKey", "api_key", "apikey", "authorization", "cookie",
    "csrf", "csrfToken", "csrf_token"
}


def set_current(nodeid: str | None) -> None:
    global _NODEID
    _NODEID = nodeid or None


def _slug(value: Any) -> str:
    return re.sub(r"[^0-9A-Za-z_.-]+", "-", str(value or "test")).strip("-")[:120] or "test"


def _truncate(text: str) -> str:
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT] + "\n…（已截断）"


def _redact_headers(headers: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if headers is None:
        return out
    try:
        items = headers.items()
    except Exception:
        return out
    for k, v in items:
        key = str(k)
        if key.lower() in _SENSITIVE_HEADERS:
            out[key] = "***"
        else:
            out[key] = _truncate(str(v))
    return out


def _redact_obj(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "…"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key = str(k)
            if key.lower() in _SENSITIVE_KEYS or "password" in key.lower() or "token" in key.lower():
                out[key] = "***"
            else:
                out[key] = _redact_obj(v, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_redact_obj(v, depth + 1) for v in value[:100]]
    if isinstance(value, bytes):
        return _truncate(value[:4096].decode("utf-8", errors="replace"))
    if isinstance(value, str):
        return _truncate(value)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return _truncate(str(value))


def _request_body(kwargs: dict[str, Any]) -> Any:
    if kwargs.get("files"):
        files = kwargs.get("files")
        try:
            if isinstance(files, dict):
                return {"files": [str(k) for k in files.keys()]}
            return {"files": [str(getattr(f, "name", f[0] if isinstance(f, (tuple, list)) else f)) for f in files]}
        except Exception:
            return {"files": "***"}
    if "json" in kwargs:
        return _redact_obj(kwargs.get("json"))
    if "data" in kwargs:
        data = kwargs.get("data")
        if isinstance(data, (dict, list)):
            return _redact_obj(data)
        if isinstance(data, bytes):
            return _truncate(data[:4096].decode("utf-8", errors="replace"))
        return _truncate(str(data))
    return None


def _already_captured_by_plugin() -> bool:
    return os.getenv("BDD_HTTP_TRACE_PLUGIN", "").strip().lower() in ("1", "true", "yes", "on")


def record_exchange(method: str, url: str, request_headers: Any, kwargs: dict[str, Any],
                    response: Any, error: BaseException | None, duration_ms: float) -> None:
    """记录一次请求/响应；异常、无 RESULT_DIR 或插件已接管时安全跳过。"""
    if _already_captured_by_plugin():
        return
    result_dir = os.getenv("RESULT_DIR", "").strip()
    nodeid = _NODEID
    if not result_dir or not nodeid:
        return
    try:
        exchange: dict[str, Any] = {
            "request": {
                "method": str(method or "GET").upper(),
                "url": str(url),
                "headers": _redact_headers(request_headers),
                "params": _redact_obj(kwargs.get("params")),
                "body": _request_body(kwargs),
            },
            "response": None,
            "error": None,
            "durationMs": round(max(0.0, duration_ms), 2),
        }
        if error is not None:
            exchange["error"] = f"{type(error).__name__}: {error}"
            status = "ERROR"
        else:
            status = str(getattr(response, "status_code", ""))
            body: Any = None
            try:
                if not kwargs.get("stream"):
                    content_type = str((getattr(response, "headers", {}) or {}).get("Content-Type", "")).lower()
                    if "json" in content_type or getattr(response, "text", "").lstrip().startswith(("{", "[")):
                        try:
                            body = _redact_obj(response.json())
                        except Exception:
                            body = _truncate(getattr(response, "text", "") or "")
                    else:
                        body = _truncate(getattr(response, "text", "") or "")
            except Exception:
                body = None
            exchange["response"] = {
                "status": getattr(response, "status_code", None),
                "headers": _redact_headers(getattr(response, "headers", None)),
                "body": body,
            }
        with _LOCK:
            global _SEQ
            _SEQ += 1
            seq = _SEQ
        result_path = Path(result_dir)
        artifact_dir = result_path / "artifacts" / "http" / _slug(nodeid)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        path_bits = str(url).split("://", 1)[-1]
        safe_path = _slug(path_bits)[:60]
        file_path = artifact_dir / f"{seq:02d}-{exchange['request']['method']}-{safe_path}.json"
        file_path.write_text(json.dumps(exchange, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            rel = file_path.relative_to(result_path).as_posix()
        except ValueError:
            rel = file_path.as_posix()
        entry = {
            "nodeid": nodeid,
            "type": "http",
            "name": f"HTTP {seq:02d} {exchange['request']['method']} {path_bits[:80]} [{status}]",
            "contentType": "application/json",
            "path": rel,
            "size": file_path.stat().st_size,
        }
        with open(result_path / "attachments.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        # 记录失败不能影响测试请求本身
        return
