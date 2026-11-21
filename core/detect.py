"""媒体检测：扫描消息组件、文本链接与引用消息，产出 `Detected`。

从 `pipeline.py` 拆出。拆出的原则是**原样搬移**，不改逻辑：
检测层是行为最密集的地方（引用链、原生 STT 兜底、卡片解析），
任何重写都可能悄悄改变识别结果。

与 `MediaPipeline` 的关系：`Detector` 持有一个 `plugin` 引用，只用于写日志；
`MediaPipeline` 保留同名方法转发，调用方与测试无需改动。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

from .config import _to_bool, _to_int, _to_str
from .media import ncm

AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg", ".amr", ".silk", ".opus"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv"}
BILI_PATTERN = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?bilibili\.com/video/[A-Za-z0-9]+[^\s\"'<>）)]*"
    r"|(?:https?://)?b23\.tv/[A-Za-z0-9]+"
    r"|(?:https?://)?bili2233\.cn/[A-Za-z0-9]+"
)
DIRECT_MEDIA_PATTERN = re.compile(
    r"https?://[^\s\"'<>）)]+?\.(?:mp3|m4a|wav|flac|aac|ogg|opus|mp4|mov|mkv|webm|flv)"
    r"(?:\?[^\s\"'<>）)]*)?",
    re.IGNORECASE,
)

_KNOWN_COMP_NAMES = {"plain", "at", "reply", "face", "poke", "image", "node", "nodes"}


def _sget_bool(settings: dict, key: str, default: bool) -> bool:
    return _to_bool(settings.get(key), default)


def _sget_int(settings: dict, key: str, default: int) -> int:
    return _to_int(settings.get(key), default)


def _sget_str(settings: dict, key: str, default: str = "") -> str:
    return _to_str(settings.get(key), default)


@dataclass
class Detected:
    voices: list = field(default_factory=list)          # (comp, quoted)
    audio_files: list = field(default_factory=list)     # (comp, quoted)
    videos: list = field(default_factory=list)          # (comp, quoted)
    reply_ids: list = field(default_factory=list)       # 无 chain 的引用消息 ID
    reply_probe_ids: list = field(default_factory=list) # chain 无媒体的引用消息 ID
    raw_voices: list = field(default_factory=list)      # {"seg": dict, "quoted": bool, "source": str}
    music_refs: list = field(default_factory=list)      # (ref, quoted)
    bili_urls: list = field(default_factory=list)       # (url, quoted)
    direct_audio_urls: list = field(default_factory=list)
    direct_video_urls: list = field(default_factory=list)
    seen_gated: list = field(default_factory=list)      # 功能未启用而跳过的媒体
    attachments: list = field(default_factory=list)     # [{"kind": "audio"/"image", "path": ...}]

    @property
    def empty(self) -> bool:
        return not any([
            self.voices, self.audio_files, self.videos, self.reply_ids,
            self.raw_voices, self.music_refs, self.bili_urls,
            self.direct_audio_urls, self.direct_video_urls,
        ])

    @property
    def takes_time(self) -> bool:
        return bool(self.videos or self.voices or self.audio_files
                    or self.raw_voices or self.music_refs or self.bili_urls
                    or self.direct_audio_urls or self.direct_video_urls)


class Detector:
    """检测器：只读消息结构，不做下载或解析。"""

    def __init__(self, plugin) -> None:
        self.plugin = plugin

    def detect(self, event, flags: dict, settings: dict) -> Detected:
        det = Detected()
        audio_on = bool(flags.get("audio_enabled")) and _sget_bool(settings, "audio_file_enabled", True)
        links_on = bool(flags.get("audio_enabled")) and _sget_bool(settings, "audio_links_enabled", True)
        video_on = bool(flags.get("video_enabled"))
        bili_on = video_on and _sget_bool(settings, "video_bili_enabled", True)

        def classify(comp, quoted: bool) -> None:
            name = type(comp).__name__.lower()
            kind = ""
            if "record" in name or "voice" in name:
                kind = "voice"
            elif "video" in name:
                kind = "video"
            else:
                ext = comp_ext(comp)
                if ext in AUDIO_EXTS:
                    kind = "audio"
                elif ext in VIDEO_EXTS:
                    kind = "video"
            suffix = "（引用）" if quoted else ""
            if kind == "voice":
                if audio_on:
                    det.voices.append((comp, quoted))
                else:
                    det.seen_gated.append("语音" + suffix)
            elif kind == "audio":
                if audio_on:
                    det.audio_files.append((comp, quoted))
                else:
                    det.seen_gated.append("音频" + suffix)
            elif kind == "video":
                if video_on:
                    det.videos.append((comp, quoted))
                else:
                    det.seen_gated.append("视频" + suffix)

        def scan_text(text: str, quoted: bool) -> None:
            if not text:
                return
            if links_on:
                add_music_ref(det, ncm.extract_song_ref(text), quoted)
            if bili_on:
                for match in BILI_PATTERN.findall(text):
                    url = match if match.startswith("http") else f"https://{match}"
                    if all(existing[0] != url for existing in det.bili_urls):
                        det.bili_urls.append((url, quoted))
            for url in DIRECT_MEDIA_PATTERN.findall(text):
                if ncm.SONG_URL_PATTERN.search(url):
                    continue
                ext = os.path.splitext(url.split("?")[0])[1].lower()
                if ext in AUDIO_EXTS and audio_on and url not in det.direct_audio_urls:
                    det.direct_audio_urls.append(url)
                elif ext in VIDEO_EXTS and video_on and url not in det.direct_video_urls:
                    det.direct_video_urls.append(url)

        try:
            comps = list(getattr(event.message_obj, "message", []) or [])
        except Exception:
            comps = []

        unknown: list[str] = []

        def handle_comp(comp, quoted: bool) -> None:
            """处理普通/未知组件：尝试提取链接与媒体（Json 卡片 / Music / Unknown 等）。"""
            name = type(comp).__name__.lower()
            if name in ("plain", "at", "face", "poke", "image", "node", "nodes", "reply"):
                return
            before = det_counts(det)
            if name == "music":
                m_type = str(getattr(comp, "_type", "") or "")
                m_id = str(getattr(comp, "id", "") or "")
                if links_on and m_type == "163" and m_id.isdigit():
                    add_music_ref(det, ("id", m_id), quoted)  # noqa: SIM102
            blob = comp_blob(comp)
            if blob:
                scan_text(blob, quoted)
                if links_on:
                    add_music_ref(det, music_ref_from_blob(blob), quoted)
            classify(comp, quoted)
            if det_counts(det) == before:
                suffix = "（引用）" if quoted else ""
                unknown.append(type(comp).__name__ + suffix)

        for comp in comps:
            name = type(comp).__name__.lower()
            if name == "reply":
                rid = str(getattr(comp, "id", "") or "")
                chain = getattr(comp, "chain", None) or []
                chain_voice = False
                if chain:
                    before_voices = len(det.voices)
                    for sub in chain:
                        handle_comp(sub, True)
                    chain_voice = len(det.voices) > before_voices
                elif rid:
                    det.reply_ids.append(rid)
                # 原生 STT 可能已把被引用语音替换成文本：记下 ID 待异步探测
                if rid and chain and not chain_voice and audio_on:
                    det.reply_probe_ids.append(rid)
                quoted_text = str(getattr(comp, "message_str", "") or "")
                quoted_text += "".join(
                    str(getattr(sub, "text", "") or "")
                    for sub in chain
                    if type(sub).__name__ == "Plain"
                )
                scan_text(quoted_text, True)
            elif name in _KNOWN_COMP_NAMES:
                continue
            else:
                handle_comp(comp, False)

        scan_text(str(getattr(event, "message_str", "") or ""), False)

        # 原生 STT 也可能把本条消息的语音替换成文本：从原始消息兜底找语音
        if audio_on and not det.voices:
            for seg in raw_segments(event):
                if not isinstance(seg, dict):
                    continue
                if str(seg.get("type", "")).lower() not in ("record", "voice"):
                    continue
                data = seg.get("data") or {}
                if isinstance(data, dict) and (data.get("url") or data.get("file")):
                    det.raw_voices.append(
                        {"seg": data, "quoted": False, "source": "raw"})

        # 诊断日志：有媒体但被关 / 有没提取出任何东西的组件
        if det.empty and det.seen_gated:
            self.plugin.log.info(
                f"检测到媒体但对应功能未启用：{'、'.join(sorted(set(det.seen_gated)))}")
        elif det.empty and unknown:
            self.plugin.log.info(f"消息含未处理组件：{sorted(set(unknown))}")
        return det


def comp_ext(comp) -> str:
    for attr in ("name", "file", "url", "path"):
        value = getattr(comp, attr, None)
        if value:
            text = str(value).lower()
            for ext in list(AUDIO_EXTS) + list(VIDEO_EXTS):
                if text.endswith(ext):
                    return ext
    return ""


def det_counts(det: Detected) -> tuple:
    return (
        len(det.voices), len(det.audio_files), len(det.videos),
        len(det.reply_ids), len(det.reply_probe_ids), len(det.raw_voices),
        len(det.music_refs), len(det.bili_urls),
        len(det.direct_audio_urls), len(det.direct_video_urls),
    )


def event_bot(event):
    """获取平台 Bot 客户端（用于 get_msg / get_record 调用）。"""
    candidates = [getattr(event, "bot", None)]
    try:
        raw = getattr(getattr(event, "message_obj", None), "raw_message", None)
        candidates.append(getattr(raw, "bot", None))
    except Exception:
        pass
    for bot in candidates:
        if bot is not None and hasattr(bot, "call_action"):
            return bot
    return None


def raw_segments(event) -> list:
    """从原始消息对象中提取消息段列表（兼容 dict / Event / CQ 字符串）。"""
    try:
        raw = getattr(getattr(event, "message_obj", None), "raw_message", None)
    except Exception:
        return []
    if raw is None:
        return []
    segs = None
    if isinstance(raw, dict):
        segs = raw.get("message")
    if segs is None:
        segs = getattr(raw, "message", None)
    if isinstance(segs, list):
        return segs
    cq = None
    if isinstance(raw, dict):
        cq = raw.get("raw_message")
    if cq is None:
        cq = getattr(raw, "raw_message", None)
    if isinstance(cq, str) and "[cq:record" in cq.lower():
        m = re.search(r"\[CQ:record,([^\]]+)\]", cq, re.IGNORECASE)
        if m:
            params = dict(re.findall(r"([A-Za-z_]+)=([^,\]]+)", m.group(1)))
            return [{"type": "record", "data": params}]
    return []


def add_music_ref(det: Detected, ref, quoted: bool) -> None:
    if not ref:
        return
    if any(existing[0] == ref and existing[1] == quoted for existing in det.music_refs):
        return
    det.music_refs.append((ref, quoted))


def comp_blob(comp) -> str:
    """把组件里可读的文本/JSON 抽取为一段文本（供链接扫描）。"""
    parts: list[str] = []
    data = getattr(comp, "data", None)
    if isinstance(data, dict):
        try:
            parts.append(json.dumps(data, ensure_ascii=False))
        except Exception:
            parts.append(str(data))
    elif isinstance(data, str) and data:
        parts.append(data)
    for attr in ("_type", "title", "content", "url", "audio", "text", "value", "raw"):
        value = getattr(comp, attr, None)
        if isinstance(value, str) and value:
            parts.append(f"{attr}={value}")
        elif isinstance(value, dict):
            try:
                parts.append(json.dumps(value, ensure_ascii=False))
            except Exception:
                pass
    comp_id = getattr(comp, "id", None)
    if comp_id is not None and str(comp_id).isdigit():
        parts.append(f"id={comp_id}")
    return "\n".join(parts)[:6000]


def music_ref_from_blob(blob: str):
    ref = ncm.extract_song_ref(blob)
    if ref:
        return ref
    m = re.search(r'"type"\s*:\s*"163"[^}]*?"id"\s*:\s*"?(\d+)', blob)
    if not m:
        m = re.search(r'"id"\s*:\s*"?(\d+)"?[^}]*?"type"\s*:\s*"163"', blob)
    if m:
        return ("id", m.group(1))
    return None


__all__ = [
    "AUDIO_EXTS",
    "BILI_PATTERN",
    "DIRECT_MEDIA_PATTERN",
    "VIDEO_EXTS",
    "Detected",
    "Detector",
    "add_music_ref",
    "comp_blob",
    "comp_ext",
    "det_counts",
    "event_bot",
    "music_ref_from_blob",
    "raw_segments",
]
