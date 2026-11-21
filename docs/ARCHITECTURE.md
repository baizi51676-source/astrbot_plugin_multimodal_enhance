# 架构与处理时序

本文面向需要阅读或修改源码的开发者。使用者请先看 [README](../README.md)。

## 1. 插件在 AstrBot 中的位置

插件不改动 AstrBot 源码，通过**事件钩子**与两处**运行时包装**参与消息处理。

```
                    AstrBot 事件循环
                          │
   ┌──────────────────────┴───────────────────────┐
   │                                              │
[钩子]                                        [运行时包装]
   │                                              │
 on_all_message ─────────────┐        caption_patch.install()
   │                         │        包装 _ensure_img_caption
   ▼                         │        改写图转文提示词
 MediaPipeline.on_message    │
   │ 检测 → 起后台任务        │        native_stt.install()
   │                         │        包装 PreProcessStage.process
   ▼                         │        按事件截断原生 STT
 on_waiting_llm_request      │
   │ 最多等 240s              │
   ▼                         │
 on_llm_request              │
   │ 注入文本块 / 挂附件       │
   ▼                         │
 主模型回答 ◀─────────────────┘
```

**为什么用包装而不是改源码**：插件需要复用 AstrBot 已有的图转文与 STT 能力，但升级 AstrBot
时不能要求用户改源码。包装在插件卸载时全部还原（见 `terminate()`）。

**包装的两处风险**：上游改名或改签名会静默失效。安装时会检查符号是否存在并写日志，
`on_astrbot_loaded` 也会打印自检结果（见「可观测性」）。

## 2. 一次消息的完整时序

以「发一条语音 + 问一句」为例：

```
用户发语音
   │
   ├─[T0] on_all_message
   │     ├─ 唤醒门控：群里未 @ 直接返回（避免刷屏与误触发）
   │     ├─ 全局开关 / 该 bot 的功能开关
   │     ├─ detect()：扫描组件、文本链接、引用消息 → Detected
   │     ├─ 引用语音探测（原生 STT 会把 Record 换成文字，需回查原消息）
   │     ├─ 起后台任务 _run()  ← 先起任务
   │     └─ 再发「分析中」提示  ← 提示依赖模型调用，不能挡在前面
   │
   ├─[T1] on_waiting_llm_request
   │     └─ finish_pending()：最多等 240s，超时先继续对话
   │
   ├─[T2] 后台 _run（受全局并发闸门约束）
   │     ├─ _analyze()：按媒体类型分发
   │     ├─ ffmpeg 转 16k 单声道 → 超限则分块 → 并发 STT（按段号拼接）
   │     ├─ 频谱（默认只解码前 300s）／深度分析（有 librosa 时）
   │     └─ 结果写入 _results[key]，并挂到 event._mme_analysis
   │
   ├─[T3] on_llm_request
   │     ├─ 文本 → TextPart(<multimodal_analysis>…) 追加到请求
   │     ├─ 附件 → req.audio_urls / req.image_urls
   │     └─ 无附件则立即清理工作目录；有附件则保留到定时清理
   │
   └─[T4] 主模型回答
```

### 2.1 为什么「先发提示」改成「先起任务」

早期实现先 `await generate_notice()` 再 `create_task(_run)`。提示要走模型调用，
模型慢 1 秒，媒体处理就晚 1 秒开始。现在先起任务、再发提示，实测把这段延迟完全消除。

### 2.2 为什么提醒走 `context.send_message` 而不是 `event.send()`

`event.send()` 会把 `event._has_send_oper` 置 True，AstrBot 的 process_stage 据此认为
「已经回复过」而**跳过 LLM 回复**。因此必须绕开事件发送标记，直接走
`MessageChain().message(text)` + `context.send_message(umo, chain)`。

### 2.3 为什么等待上限是 240s

`finish_pending` 只是「如果很快就好了就顺手等一下」，不是硬等待。超时后先继续对话，
解析结果若在之后完成则留在 `_results` 里等下一次清理（这是已知的体验缺口，
见 README 的「已知限制」）。

## 3. 模块职责与依赖方向

```
main.py                    插件入口：钩子、Web API、Bot 规则增删改、生命周期
  │
  ├─ core/pipeline.py      检测 → 解析 → 等待 → 注入（最大的模块）
  │    ├─ core/media/      下载、ffmpeg、音频、视频、B站、网易云
  │    ├─ core/config.py   配置读取、per-bot 覆写、数值钳制
  │    ├─ core/capabilities.py  读 Provider 的 modalities
  │    ├─ core/llm.py      统一的 text_chat / 描述单图 / 生成提示语
  │    └─ core/errors.py   错误码、脱敏、request ID
  │
  ├─ core/caption_patch.py 图转文提示词注入（可卸载还原）
  ├─ core/native_stt.py    原生 STT 接管（按事件隔离）
  ├─ core/env_manager.py   环境检测、依赖安装、临时文件清理
  ├─ core/logger.py        环形缓冲 + 文件轮转 + SSE + 转发官方 logger
  └─ core/pathsafe.py      外部输入 → 安全文件名
```

**依赖方向是单向的**：`media/*` 不 import `pipeline`，可以单独测试。
新增模块时请保持这一点，否则无法离线自测。

## 4. 配置合并规则

配置有三个层次，**后者覆盖前者**：

```
DEFAULTS（core/config.py 内置默认）
   ⊕  全局配置（AstrBot 配置文件里的插件项）
   ⊕  per-bot 覆写（bots 规则里显式写了的键）
   =  最终生效配置
```

关键规则：

| 规则 | 说明 |
|---|---|
| 只覆盖显式项 | 覆写里没写的键沿用全局，不会「整组重置」 |
| 旧字段兼容 | `enable_image` 等旧版字段自动映射到 `image_enabled` |
| 数值钳制 | 读取与覆写都经 `clamp_value`，超出 `LIMITS` 的区间会被夹回 |
| 密钥不回显 | Web API 不下发密钥值，只下发「是否已设置」 |

**匹配顺序**：平台实例 ID → QQ 号 → UMO，命中第一条 bot 规则即采用。

**排查继承问题**：插件页面「总览 → 对应 Bot 分页」会列出该 Bot 的覆写项清单；
页面「配置」页每个字段也标注了「跟随默认 / 已覆写」。

## 5. 数据目录与生命周期

```
<AstrBot>/data/plugin_data/astrbot_plugin_multimodal_enhance/
├─ logs/plugin.log          超过 2MB 轮转为 plugin.log.1
└─ tmp/task_<时间戳>_<随机>/  单次任务的中间文件
```

- **只写 `data/plugin_data/<插件名>`**，不使用 `data/workspaces/`（插件市场硬性要求）；
- 定时清理每 5 分钟扫描一次，过期 1 小时的目录会被删除；
- 清理会**跳过**正在解析的任务与正在被本轮请求使用的目录；
- 附件直传场景下工作目录会保留到模型调用结束，之后交给定时清理。

## 6. 并发与资源边界

| 机制 | 默认值 | 作用 |
|---|---|---|
| `max_parallel_parses` | 2 | 全局解析并发闸门，超出的消息排队 |
| `video_caption_concurrency` | 3 | 逐帧图片描述的并发度 |
| 抽帧并发 | 3（内部常量） | 单帧 ffmpeg 进程约 350ms，2–3 路收益最好 |
| 分块 STT 并发 | 3（内部常量） | STT 是网络往返，串行会让延迟随段数线性增长 |
| `audio_spectrum_max_seconds` | 300 | 频谱只解码前 N 秒，避免长音频整段进内存 |
| `video_max_minutes` | 10 | 超长视频只给元数据，不抽帧 |

**为什么抽帧并发不是越高越好**：在 2 核机器上实测，并发 6 比并发 3 更慢（进程启动开销与 CPU 争抢）。

## 7. 网络边界

所有对外下载都经过 `core/media/netguard.py`：

```
URL → 协议白名单（http/https）
    → 主机解析（异步在线程池，不阻塞事件循环）
    → 地址判定（内网/回环/链路本地/保留/组播/未指定）
    → 重定向逐跳重新校验（≤3 跳）
    → 用「校验得到的 IP」建连（_PinnedResolver）
    → 流式写入并执行大小上限
```

**为什么要固定 IP**：先校验、再交给 aiohttp 自行解析，中间存在 TOCTOU 窗口——
域名可在校验后被重新指向内网（DNS rebinding）。固定 IP 把校验结果直接用于建连。

## 8. 可观测性

- 每次处理生成 `req=xxxxxxxxxx`，同一链路的日志都带这个 ID 与阶段耗时；
- 失败带稳定错误码（`E_*`），四类：网络 / 第三方 API / 媒体格式 / 本地工具；
- 日志经过 `redact()`：密钥、Cookie、Bearer token 被掩码，URL 只保留主机名；
- 插件页面「插件日志」支持 SSE 实时流与导出，日志同时转发到 AstrBot 官方 logger。

## 9. 前端

`frontend/` 是独立的 Vite 工程，构建产物输出到 `pages/console/`（会提交进仓库）。

```
frontend/src/
├─ lib/bridge.ts        宿主 bridge 的类型定义与惰性代理
├─ components/common.tsx  四个页面共用的卡片、状态、失败视图
├─ components/ui/       Button/Badge/Field/Select/ToggleSwitch/Dialog/Toast 等原语
├─ pages/               overview / config / logs / env
└─ config/              品牌、页面注册表、预设皮肤
```

**bridge 必须是惰性代理**：宿主脚本与页面脚本的加载顺序由 AstrBot 决定，
若页面脚本先执行，模块级常量会永久固化成 `undefined`。

**接口契约由测试保障**：`tests/contract_test.py` 从 `bridge.ts` 解析前端类型，
与后端真实返回逐字段比对，后端改结构而前端没跟上时测试会失败。

## 10. 已知设计取舍

| 取舍 | 原因 |
|---|---|
| 不用 LLM 工具化 | v0.2.0 试过，用户认为体验变差，已回滚（分支存档在 `wip/tool-mode-v0.2.0`） |
| 失败降级而非报错 | 媒体解析是「锦上添花」，任何一环失败都不应阻断对话 |
| 包装上游私有函数 | 无法改 AstrBot 源码，只能接受上游变动带来的失效风险 |
| 构建产物入库 | 使用者无需安装 Node，代价是仓库体积与「改了源码要重新构建」 |
