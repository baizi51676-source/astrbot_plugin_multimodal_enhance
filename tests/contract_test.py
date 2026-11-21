"""前后端接口契约测试。

前端 `frontend/src/lib/bridge.ts` 里声明了各个 API 的返回类型，但 TS 类型在运行时
不存在，后端改了字段前端不会报错。这里用真实的后端处理函数产出一份响应，
再按前端的类型定义逐字段校验，把「后端悄悄改结构」变成测试失败。

不依赖 AstrBot 运行时：用桩对象模拟 context，只校验数据形状。
"""

from __future__ import annotations

import asyncio
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# main.py 用相对导入，必须以包的形式加载：父目录入 path + 目录名作为包名
sys.path.insert(0, os.path.dirname(ROOT))
PKG = os.path.basename(ROOT)

# main.py 依赖 astrbot 包；契约测试只需要导入它，不需要真实运行时
import _astrbot_stub  # noqa: E402

_astrbot_stub.install()

PASS = 0
FAIL = 0


def check(name: str, cond: bool) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}")


BRIDGE_TS = os.path.join(ROOT, "frontend", "src", "lib", "bridge.ts")


def ts_interface_fields(name: str) -> list[str]:
    """从 bridge.ts 里粗糙地抽出某个 interface 的字段名。

    只用于对齐检查，不追求完整的 TS 解析；匹配 `字段: 类型;` 形式即可。
    """
    try:
        with open(BRIDGE_TS, encoding="utf-8") as fp:
            src = fp.read()
    except OSError:
        return []
    m = re.search(rf"interface {name} \{{(.*?)\n\}}", src, re.S)
    if not m:
        m = re.search(rf"interface {name} \{{(.*?)\}}", src, re.S)
    if not m:
        return []
    body = m.group(1)
    return re.findall(r"^\s{2}([a-zA-Z_][\w]*)\??:", body, re.M)


def test_state_contract() -> None:
    print("- 契约：/state")
    from importlib import import_module
    _m = import_module(f"{PKG}.main")
    _astrbot_stub.patch_main(_m)
    Main = _m.Main

    class Ctx:
        async def get_using_stt_provider_async(self, *a, **k):
            return object()

        def get_all_stt_providers(self):
            return []

    # 只借用组装逻辑，不初始化整个插件（避免依赖 AstrBot 运行时）
    stub = Main.__new__(Main)
    stub.context = Ctx()
    from core.config import PluginConfig
    stub.conf = PluginConfig({"enabled": True, "video_enabled": False})
    stub.pipeline = type("P", (), {"stats": lambda self: {
        "active_tasks": 0, "pending_results": 0}})()
    stub.workdir_base = "/tmp/mme_contract"
    stub.log = type("L", (), {
        "recent_errors": lambda self, n=5: [],
        "info": lambda *a, **k: None,
        "warn": lambda *a, **k: None,
        "debug": lambda *a, **k: None,
    })()

    data = asyncio.run(Main._api_state(stub))

    expected = ts_interface_fields("AppState")
    check("AppState 类型可从 bridge.ts 解析", len(expected) > 0)
    missing = [f for f in expected if f not in data]
    check(f"/state 覆盖前端声明的字段（缺 {missing}）", not missing)

    # 关键子结构
    check("features 含四个开关",
          set(data.get("features", {})) >= {"image", "audio", "video", "notice"})
    check("pipeline 含计数",
          set(data.get("pipeline", {})) >= {"active_tasks", "pending_results"})
    check("version 非空", bool(data.get("version")))


def test_config_contract() -> None:
    print("- 契约：/config")
    from importlib import import_module
    _m = import_module(f"{PKG}.main")
    _astrbot_stub.patch_main(_m)
    Main = _m.Main

    stub = Main.__new__(Main)
    from core.config import PluginConfig
    stub.conf = PluginConfig({})
    stub.config = {}

    data = asyncio.run(Main._api_config_get(stub))

    expected = ts_interface_fields("ConfigPayload")
    check("ConfigPayload 类型可从 bridge.ts 解析", len(expected) > 0)
    missing = [f for f in expected if f not in data]
    check(f"/config 覆盖前端声明的字段（缺 {missing}）", not missing)

    # 前端做校验与冲突检测必须依赖这三项
    check("下发 defaults（默认值提示）", isinstance(data.get("defaults"), dict)
          and len(data.get("defaults", {})) > 0)
    check("下发 limits（字段校验）", isinstance(data.get("limits"), dict)
          and "video_frames" in data.get("limits", {}))
    check("下发 revision（冲突检测）", isinstance(data.get("revision"), str))

    # 密钥默认值不应下发，避免前端误显示
    secrets = [i["key"] for i in data.get("meta", []) if i["type"] == "secret"]
    leaked = [k for k in secrets if k in data.get("defaults", {})]
    check(f"隐藏字段默认值不下发（泄漏 {leaked}）", not leaked)


def test_meta_types_are_known() -> None:
    print("- 契约：配置项类型集合")
    from importlib import import_module
    _m = import_module(f"{PKG}.main")
    _astrbot_stub.patch_main(_m)
    _CONFIG_META = _m._CONFIG_META

    # 前端 Control 组件认识的类型；后端新增类型而前端没跟上会导致渲染空白
    known = {"bool", "int", "str", "string", "secret", "select",
             "provider", "textarea", "json"}
    unknown = sorted({i["type"] for i in _CONFIG_META} - known)
    check(f"所有配置项类型前端都能渲染（未识别 {unknown}）", not unknown)

    # 每个配置项都要有分组与标签，否则前端分组表单会丢项
    bad = [i["key"] for i in _CONFIG_META if not i.get("group") or not i.get("label")]
    check(f"配置项分组与标签完整（缺 {bad}）", not bad)


def test_docs_match_code() -> None:
    print("- 文档与代码一致")
    from core.config import DEFAULTS

    doc_path = os.path.join(ROOT, "docs", "CONFIG.md")
    with open(doc_path, encoding="utf-8") as fp:
        doc = fp.read()

    # 1) 每个配置键都要在配置参考里出现，避免新增配置忘记写文档
    missing = sorted(k for k in DEFAULTS if k != "bots" and f"`{k}`" not in doc)
    check(f"配置参考覆盖全部配置项（缺 {missing}）", not missing)

    # 2) 表格里的默认值必须与代码一致，避免文档失真
    rows = re.findall(r"\|\s*`([a-z_]+)`\s*\|[^|]*\|\s*`([^`]*)`", doc)
    check("配置参考表格可解析", len(rows) > 20)
    bad = []
    for key, shown in rows:
        if key not in DEFAULTS:
            bad.append(f"{key}(文档有代码无)")
            continue
        actual = DEFAULTS[key]
        text = shown.strip()
        if isinstance(actual, bool):
            ok = text.lower() == str(actual).lower()
        elif isinstance(actual, int):
            ok = text == str(actual)
        elif isinstance(actual, str):
            ok = text == actual or (len(actual) > 30 and text.startswith("内置"))
        else:
            ok = True
        if not ok:
            bad.append(f"{key}(文档={text!r} 代码={actual!r})")
    check(f"默认值与代码一致（不一致 {bad[:3]}）", not bad)


def main() -> None:
    print("== 前后端接口契约测试 ==")
    test_state_contract()
    test_config_contract()
    test_meta_types_are_known()
    test_docs_match_code()
    print(f"\n结果：{PASS} 通过 / {FAIL} 失败")
    if FAIL:
        sys.exit(1)


if __name__ == "__main__":
    main()
