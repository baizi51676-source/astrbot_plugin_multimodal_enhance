"""媒体描述结果的缓存。

动机：同一条视频/图片被重复引用（转发、引用回复、重复 @）时会重复调用
图转文模型，既慢又费额度。缓存要能命中，但不能**错误命中**——
换了模型、改了提示词、或插件升级导致解析逻辑变化后，旧结果必须失效。

因此缓存键包含四要素：

    (媒体内容指纹, 模型标识, 提示词指纹, 配置版本)

- **媒体内容指纹**：对文件内容做哈希（不是路径——路径会被复用）；
- **模型标识**：provider id 或名称，换模型必然重算；
- **提示词指纹**：指令文本的短哈希，改一个字也不复用；
- **配置版本**：插件版本 + 影响解析的配置项短哈希，升级或改配置后全量失效。
"""

from __future__ import annotations

import hashlib
import os
import time

# 单条缓存项的默认存活时间（秒）
DEFAULT_TTL = 6 * 3600
# 缓存条目上限，超出后按插入顺序淘汰最旧的
MAX_ENTRIES = 200


def content_fingerprint(path: str, max_bytes: int = 4 * 1024 * 1024) -> str:
    """按文件内容生成指纹；过大文件只读头尾，避免整文件哈希拖慢主流程。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return ""
    hasher = hashlib.sha256()
    try:
        with open(path, "rb") as fp:
            if size <= max_bytes:
                hasher.update(fp.read())
            else:
                chunk = max_bytes // 2
                hasher.update(fp.read(chunk))
                fp.seek(-chunk, os.SEEK_END)
                hasher.update(fp.read(chunk))
        hasher.update(str(size).encode("ascii"))
    except OSError:
        return ""
    return hasher.hexdigest()[:24]


def prompt_fingerprint(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:12]


def config_version(plugin_version: str, settings: dict) -> str:
    """配置版本 = 插件版本 + 影响解析结果的配置项。

    只纳入「会改变解析产物」的键，避免无关改动（如日志行数）导致缓存全失效。
    """
    keys = (
        "image_prompt", "video_frames", "video_frame_width", "video_max_minutes",
        "audio_spectrum_enabled", "audio_spectrum_seg", "audio_spectrum_max_seconds",
        "audio_deep_mode", "audio_deep_max_seconds", "video_caption_provider",
    )
    parts = [str(plugin_version or "")]
    parts.extend(f"{key}={settings.get(key)!r}" for key in keys)
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]


def make_key(*, fingerprint: str, model: str, prompt: str,
             config_ver: str, kind: str = "") -> tuple:
    return (kind, fingerprint, model or "", prompt_fingerprint(prompt), config_ver)


class DescribeCache:
    """描述结果缓存（进程内，LRU-ish 简单淘汰）。"""

    def __init__(self, ttl: float = DEFAULT_TTL, max_entries: int = MAX_ENTRIES) -> None:
        self._ttl = ttl
        self._max = max_entries
        self._store: dict[tuple, tuple[float, str]] = {}

    def get(self, key: tuple) -> str | None:
        item = self._store.get(key)
        if not item:
            return None
        stamped, value = item
        # ttl<=0 视为「立即过期」（测试与调试用）
        if self._ttl <= 0 or time.monotonic() - stamped > self._ttl:
            self._store.pop(key, None)
            return None
        return value

    def put(self, key: tuple, value: str) -> None:
        if not value:
            return
        if len(self._store) >= self._max:
            # 淘汰最早写入的 1/4，避免每次插入都做全局排序
            victims = sorted(self._store.items(), key=lambda kv: kv[1][0])
            for victim_key, _ in victims[: max(1, self._max // 4)]:
                self._store.pop(victim_key, None)
        self._store[key] = (time.monotonic(), value)

    def clear(self) -> None:
        self._store.clear()

    def stats(self) -> dict:
        return {"entries": len(self._store), "ttl": self._ttl}
