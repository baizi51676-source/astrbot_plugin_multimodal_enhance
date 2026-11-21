"""Provider 能力抽象：统一「这个环境能做什么」的判断与降级提示。

动机：插件依赖三类外部能力——主模型的多模态输入、图转文（VL）、语音转文字（STT）。
这三者分散在 AstrBot 各处，取值方式不同，失败时往往只是「静默跳过」，
使用者看不出到底缺了什么。

这里把它们收敛成一个 `Capabilities` 快照：
- 一次性探测，带短 TTL 缓存（避免每条消息都问一遍 AstrBot）；
- 每项能力带 `available` 与 `reason`，缺什么、为什么缺、怎么补，一目了然；
- 降级策略集中在这里，调用方只判断 `available`。
"""

from __future__ import annotations

import time

from . import capabilities as cap

# 能力探测结果的缓存时长（秒）。Provider 配置在运行期很少变化，
# 但用户可能刚在控制台里配好模型就想立刻生效，所以不宜过长。
CACHE_TTL = 30.0


class Capability:
    """单项能力：是否可用、原因、补救建议。"""

    __slots__ = ("available", "hint", "name", "reason")

    def __init__(self, name: str, available: bool,
                 reason: str = "", hint: str = "") -> None:
        self.name = name
        self.available = available
        self.reason = reason
        self.hint = hint

    def as_dict(self) -> dict:
        return {"name": self.name, "available": self.available,
                "reason": self.reason, "hint": self.hint}

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Capability {self.name} available={self.available} {self.reason}>"


class Capabilities:
    """一次性的能力快照。"""

    def __init__(self, *, audio_attach: Capability, image_attach: Capability,
                 caption_model: Capability, stt_model: Capability,
                 deep_audio: Capability, ffmpeg: Capability) -> None:
        self.audio_attach = audio_attach
        self.image_attach = image_attach
        self.caption_model = caption_model
        self.stt_model = stt_model
        self.deep_audio = deep_audio
        self.ffmpeg = ffmpeg

    def all(self) -> list[Capability]:
        return [self.audio_attach, self.image_attach, self.caption_model,
                self.stt_model, self.deep_audio, self.ffmpeg]

    def missing(self) -> list[Capability]:
        return [c for c in self.all() if not c.available]

    def as_dict(self) -> dict:
        return {c.name: c.as_dict() for c in self.all()}


def _caption_model_capability(plugin) -> Capability:
    provider = ""
    try:
        provider = plugin.caption_provider_id()
    except Exception:
        provider = ""
    if provider:
        return Capability("caption_model", True)
    return Capability(
        "caption_model", False,
        reason="未配置图转文模型",
        hint="在 AstrBot 的「图片描述」设置中选择一个支持视觉的模型；未配置时图片与视频帧无法被理解。",
    )


async def _stt_model_capability(context) -> Capability:
    try:
        provider = await context.get_using_stt_provider_async()
        if provider is not None:
            return Capability("stt_model", True)
    except Exception:
        pass
    try:
        if len(context.get_all_stt_providers()) > 0:
            return Capability(
                "stt_model", True,
                reason="已配置但未设为默认",
                hint="存在 STT 供应商但当前会话未指定默认模型，语音可能无法转写。",
            )
    except Exception:
        pass
    return Capability(
        "stt_model", False,
        reason="未配置语音转文字模型",
        hint="在 AstrBot 的「语音转文字」设置中选择一个 STT 模型；未配置时语音只能作为附件直传。",
    )


def _deep_audio_capability() -> Capability:
    try:
        from .media import audio_analyzer
        has = audio_analyzer.has_librosa()
    except Exception:
        has = False
    if has:
        return Capability("deep_audio", True)
    return Capability(
        "deep_audio", False,
        reason="未安装 librosa",
        hint="深度分析（BPM/调性/音色）需要 librosa；可在插件页面「环境配置」中一键安装，缺失时自动降级为轻量频谱。",
    )


def _ffmpeg_capability(plugin) -> Capability:
    try:
        from .media.ffmpeg_tools import find_tool
        path = find_tool("ffmpeg", plugin.conf.str("env_ffmpeg_path"))
    except Exception:
        path = None
    if path:
        return Capability("ffmpeg", True)
    return Capability(
        "ffmpeg", False,
        reason="未找到 ffmpeg",
        hint="抽帧、转码与音频解码都依赖 ffmpeg；请安装后在「环境配置」中检测，或填写自定义路径。",
    )


async def probe(plugin, umo: str, modalities: list[str] | None,
                assume_when_unset: bool = False) -> Capabilities:
    """探测一次全部能力（调用方负责缓存）。"""
    flags = cap.attach_flags(modalities)
    context = getattr(plugin, "context", None)

    if modalities is None:
        # 未声明能力：按配置决定是否乐观处理
        audio_ok = bool(assume_when_unset)
        image_ok = bool(assume_when_unset)
        reason = "主模型未声明 modalities"
        hint = ("该模型没有声明可接收的模态，默认不直传附件；"
                "确认它支持时可开启「模型未声明时按支持处理」。")
    else:
        audio_ok = flags.get("audio", False)
        image_ok = flags.get("image", False)
        reason = "" if (audio_ok or image_ok) else "主模型不支持音频/图片输入"
        hint = "" if (audio_ok or image_ok) else "将改为转文本后注入，而不是直传附件。"

    stt = (await _stt_model_capability(context)) if context is not None else \
        Capability("stt_model", False, "无上下文")

    return Capabilities(
        audio_attach=Capability("audio_attach", audio_ok, reason, hint),
        image_attach=Capability("image_attach", image_ok, reason, hint),
        caption_model=_caption_model_capability(plugin),
        stt_model=stt,
        deep_audio=_deep_audio_capability(),
        ffmpeg=_ffmpeg_capability(plugin),
    )


class CapabilityCache:
    """按 (umo, 是否乐观) 缓存能力快照，带 TTL。"""

    def __init__(self, ttl: float = CACHE_TTL) -> None:
        self._ttl = ttl
        self._store: dict[tuple, tuple[float, Capabilities]] = {}

    def get(self, umo: str, assume: bool) -> Capabilities | None:
        item = self._store.get((umo, assume))
        if not item:
            return None
        stamped, caps = item
        if time.monotonic() - stamped > self._ttl:
            self._store.pop((umo, assume), None)
            return None
        return caps

    def put(self, umo: str, assume: bool, caps: Capabilities) -> None:
        # 简单上限：避免长期运行后字典无界增长
        if len(self._store) > 256:
            self._store.clear()
        self._store[(umo, assume)] = (time.monotonic(), caps)

    def clear(self) -> None:
        self._store.clear()

    async def resolve(self, plugin, umo: str, assume: bool = False) -> Capabilities:
        """取缓存；未命中则探测并写入。"""
        cached = self.get(umo, assume)
        if cached is not None:
            return cached
        modalities = await cap.chat_modalities(plugin.context, umo, assume)
        caps = await probe(plugin, umo, modalities, assume)
        self.put(umo, assume, caps)
        return caps


def describe_missing(caps: Capabilities) -> str:
    """把缺失能力拼成一句可直接展示给用户的提示（无缺失时返回空串）。"""
    missing = [c for c in caps.missing()
               if c.name in ("caption_model", "stt_model", "ffmpeg")]
    if not missing:
        return ""
    return "；".join(f"{c.reason}（{c.hint}）" for c in missing)
