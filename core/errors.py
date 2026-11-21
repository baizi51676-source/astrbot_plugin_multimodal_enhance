"""稳定错误码与脱敏工具。

目的有两个：

1. 把「第三方 API / 网络 / 媒体格式 / 本地工具」四类失败区分为稳定错误码，
   便于日志聚合与前端提示，不必再去匹配字符串；
2. 凡是可能进入日志或页面的文本，先过一遍 `redact`，避免密钥、完整媒体
   URL、查询参数里的 token 泄漏。

错误码一经发布即视为对外契约：只新增，不修改含义。
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

# ---------------- 错误码 ----------------

# 网络类
E_NET_BLOCKED = "E_NET_BLOCKED"          # 目标被网络边界校验拒绝（内网/协议）
E_NET_TIMEOUT = "E_NET_TIMEOUT"          # 连接或读取超时
E_NET_DNS = "E_NET_DNS"                  # 域名解析失败
E_NET_HTTP = "E_NET_HTTP"                # 非 2xx 响应
E_NET_TOO_LARGE = "E_NET_TOO_LARGE"      # 超过大小上限
E_NET_REDIRECT = "E_NET_REDIRECT"        # 重定向过多或被拒

# 第三方 API
E_API_UNAVAILABLE = "E_API_UNAVAILABLE"  # 接口不可用 / 返回结构异常
E_API_REJECTED = "E_API_REJECTED"        # 风控或权限不足（如 B 站 -412）
E_API_EMPTY = "E_API_EMPTY"              # 查询成功但无数据

# 媒体格式
E_MEDIA_INVALID = "E_MEDIA_INVALID"      # 不是有效媒体文件
E_MEDIA_UNSUPPORTED = "E_MEDIA_UNSUPPORTED"
E_MEDIA_TOO_LONG = "E_MEDIA_TOO_LONG"    # 超出时长上限

# 本地工具
E_TOOL_MISSING = "E_TOOL_MISSING"        # ffmpeg / yt-dlp 未安装
E_TOOL_FAILED = "E_TOOL_FAILED"          # 工具执行失败
E_TOOL_TIMEOUT = "E_TOOL_TIMEOUT"

# 配置与内部
E_CONFIG_INVALID = "E_CONFIG_INVALID"
E_INTERNAL = "E_INTERNAL"

# 可重试的错误码：网络抖动、上游临时不可用值得重试；
# 被边界拒绝、格式不支持、工具缺失重试无意义。
RETRYABLE = frozenset({
    E_NET_TIMEOUT,
    E_NET_DNS,
    E_NET_HTTP,
    E_API_UNAVAILABLE,
    E_TOOL_TIMEOUT,
})


def is_retryable(code: str) -> bool:
    return code in RETRYABLE


# ---------------- 脱敏 ----------------

# 形如 key=value / "key": "value" 的敏感字段
_SECRET_KEY = re.compile(
    r"(?i)\b(cookie|authorization|token|api[_-]?key|secret|password|passwd|sessdata|bili_jct)\b"
    r"(\s*[:=]\s*)(\"?)([^\s\"',;]{4,})"
)

# Authorization: Bearer xxx / Basic xxx —— 上面的规则会把值掩码掉，
# 但 "Bearer deadbeef" 这种「值里还有 scheme 前缀」的写法需要单独处理。
_AUTH_SCHEME = re.compile(r"(?i)\b(bearer|basic|token)\s+([A-Za-z0-9._\-]{6,})")

# URL 里的查询串整体丢弃，只保留 scheme://host/path
_URL_WITH_QUERY = re.compile(r"(https?://[^\s?#]+)\?[^\s]*", re.IGNORECASE)


def redact(text: object, max_len: int = 300) -> str:
    """清理文本中的敏感信息，返回可安全写日志的短串。"""
    s = str(text or "")
    if not s:
        return ""
    # 顺序很重要：先处理 "Bearer xxx"（值里带 scheme 前缀），
    # 否则 _SECRET_KEY 会先把 "Authorization:" 掩掉，把 Bearer 前的词边界破坏掉。
    s = _AUTH_SCHEME.sub(r"\1 ***", s)
    s = _SECRET_KEY.sub(lambda m: f"{m.group(1)}{m.group(2)}***", s)
    s = _URL_WITH_QUERY.sub(r"\1?<已省略查询参数>", s)
    if len(s) > max_len:
        s = s[:max_len] + "…"
    return s


def redact_url(url: object) -> str:
    """URL 脱敏：只保留 scheme 与主机名，路径与查询串一律省略。"""
    try:
        p = urlparse(str(url or ""))
    except Exception:
        return "?"
    if not p.scheme or not p.hostname:
        return "?"
    return f"{p.scheme}://{p.hostname}/<已省略>"


def mask_host(url: object) -> str:
    """仅保留主机名，用于「已拒绝某地址」这类提示。"""
    try:
        return urlparse(str(url or "")).hostname or "?"
    except Exception:
        return "?"


# ---------------- 请求 ID ----------------

def new_request_id() -> str:
    """生成一次处理链路的短 ID（不用于安全用途，仅作日志关联）。"""
    import uuid
    return uuid.uuid4().hex[:10]
