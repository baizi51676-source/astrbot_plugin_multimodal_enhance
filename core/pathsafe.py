"""路径安全工具：防止外部输入把文件写到预期目录之外。

文件名 / 路径片段的来源可能是：
- 用户消息里的链接与组件字段；
- 第三方 API 的响应（例如视频 id、歌曲 id）；
- 服务器响应头（Content-Disposition）。

这些值一律不可信。拼接落盘路径前先过 `safe_basename`，最后用
`ensure_within` 复核真实路径仍在目标目录内。
"""

from __future__ import annotations

import os
import re

# 允许出现在文件名里的字符：中英文、数字、常见分隔符
_SAFE_CHARS = re.compile(r"[^A-Za-z0-9._\-\u4e00-\u9fff]")
_MAX_STEM = 80

# 盘符、UNC 前缀、多余的路径分隔符
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def safe_basename(value: object, fallback: str = "file", max_len: int = _MAX_STEM) -> str:
    """把任意外部值收敛成安全的文件名主干（不含扩展名）。

    - 去掉目录部分（同时处理 / 与 \\，避免 Windows 下 ../ 逃逸）；
    - 过滤掉除字母数字与 ._- 之外的字符；
    - 拒绝 ``..`` / ``.`` / 空串，回退到 fallback；
    - 限制长度，避免超长文件名。
    """
    text = str(value or "").strip()
    if not text:
        return fallback

    # 统一分隔符后只取最后一段，彻底消除 ../ 与绝对路径
    text = text.replace("\\", "/").split("/")[-1]
    if _WINDOWS_DRIVE.match(text):
        text = text[2:]
    text = text.strip(". ")
    if not text or text in (".", ".."):
        return fallback

    cleaned = _SAFE_CHARS.sub("_", text).strip("._ ")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned[:max_len]


def safe_ext(value: object, allowed: set[str], fallback: str = ".bin") -> str:
    """从外部值里取一个安全扩展名；不在白名单内则用 fallback。"""
    text = str(value or "").strip().lower()
    if not text.startswith("."):
        text = os.path.splitext(text)[1] if text else ""
    text = _SAFE_CHARS.sub("", text)
    if not text.startswith(".") or len(text) > 10:
        return fallback
    return text if text in allowed else fallback


def ensure_within(base: str, candidate: str) -> str | None:
    """确认 candidate 的真实路径位于 base 目录内。

    返回规范化后的真实路径；越界或无法解析时返回 None。
    用于最后的兜底复核（符号链接等情况也会被 realpath 展开）。
    """
    if not base or not candidate:
        return None
    try:
        real_base = os.path.realpath(str(base))
        real_path = os.path.realpath(str(candidate))
    except (OSError, ValueError):
        return None
    if real_path == real_base:
        return None
    if not real_path.startswith(real_base + os.sep):
        return None
    return real_path


def join_within(base: str, name: str) -> str | None:
    """把安全的文件名拼到 base 下，并复核没有越界。"""
    safe = safe_basename(name)
    target = os.path.join(base, safe)
    return target if ensure_within(base, target) else None
