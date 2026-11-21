"""为契约测试提供最小的 astrbot 桩。

这不是在模拟 AstrBot 的全部行为，只是让 `main.py` 能在没有 AstrBot 运行时的
开发机 / CI 上被导入，从而对其数据处理函数做形状校验。
"""

from __future__ import annotations

import sys
import types


def install() -> None:
    """把桩模块塞进 sys.modules（重复调用幂等）。"""
    if getattr(sys.modules.get("astrbot"), "_mme_stub", False):
        return

    astrbot = types.ModuleType("astrbot")
    astrbot._mme_stub = True  # type: ignore[attr-defined]
    api = types.ModuleType("astrbot.api")

    class _Logger:
        def info(self, *a, **k):
            pass

        def warning(self, *a, **k):
            pass

        warn = warning

        def error(self, *a, **k):
            pass

        def debug(self, *a, **k):
            pass

    api.logger = _Logger()

    class AstrBotConfig(dict):
        pass

    api.AstrBotConfig = AstrBotConfig

    event_mod = types.ModuleType("astrbot.api.event")

    class Filter:
        def on_astrbot_loaded(self):
            return lambda fn: fn

        def event_message_type(self, *_a, **_k):
            return lambda fn: fn

        def on_waiting_llm_request(self):
            return lambda fn: fn

        def on_llm_request(self):
            return lambda fn: fn

        class EventMessageType:
            ALL = "all"

    event_mod.filter = Filter()
    event_mod.AstrMessageEvent = object
    event_mod.MessageChain = object

    star_mod = types.ModuleType("astrbot.api.star")

    class Context:
        pass

    class Star:
        def __init__(self, context=None):
            self.context = context

    class StarTools:
        @staticmethod
        def get_data_dir(name):
            return f"/tmp/{name}"

    star_mod.Context = Context
    star_mod.Star = Star
    star_mod.StarTools = StarTools

    api.event = event_mod
    api.star = star_mod
    astrbot.api = api

    sys.modules["astrbot"] = astrbot
    sys.modules["astrbot.api"] = api
    sys.modules["astrbot.api.event"] = event_mod
    sys.modules["astrbot.api.star"] = star_mod

    # main.py 里的 json_response / error_response 依赖 AstrBot 的 web 模块，
    # 在没有该模块的环境下是条件导入。这里补一个最小实现，让处理函数能返回
    # 可校验的普通 dict（真实环境仍用 AstrBot 的实现）。
    import json as _json

    def json_response(payload):
        return payload

    def error_response(message, status_code=400):
        return {"error": message, "status": status_code}

    # 注入到 main 模块的命名空间需要模块已加载，这里先登记为可被 main 使用的名字：
    # main.py 在 WEB 不可用时会把这两个名字设为 None，因此直接替掉其模块属性。
    _patch_targets.append((json_response, error_response, _json))


# (json_response, error_response, json_module) 供调用方在导入 main 后打补丁
_patch_targets: list = []


def patch_main(main_module) -> None:
    """把响应辅助函数补进已导入的 main 模块。"""
    if not _patch_targets:
        return
    json_response, error_response, _json = _patch_targets[0]
    if getattr(main_module, "json_response", None) is None:
        main_module.json_response = json_response
    if getattr(main_module, "error_response", None) is None:
        main_module.error_response = error_response
