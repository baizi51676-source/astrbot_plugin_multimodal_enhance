# 贡献与开发指南

## 1. 最小可复现环境

### 仅跑测试（改 Python 逻辑）

不需要 AstrBot、不需要 ffmpeg，只需要 Python 3.10+：

```sh
git clone https://github.com/baizi51676-source/astrbot_plugin_multimodal_enhance.git
cd astrbot_plugin_multimodal_enhance
python tests/stub_test.py       # 期望：190 通过 / 0 失败
python tests/contract_test.py   # 期望：13 通过 / 0 失败
```

`tests/_astrbot_stub.py` 提供了 AstrBot 的最小桩，让 `main.py` 能在没有运行时的机器上导入。

### 跑真实媒体处理

需要 ffmpeg / ffprobe：

```sh
# Debian / Ubuntu
sudo apt install ffmpeg

# Windows：下载后把 bin 目录加入 PATH，或在「环境配置」里填写路径
```

### 改前端

```sh
cd frontend
pnpm install
pnpm dev        # 本地开发，需要自行 mock window.AstrBotPluginPage
pnpm typecheck
pnpm build      # 产物输出到 ../pages/console
```

Node 22+（pnpm 11 依赖 Node 22 的 `node:sqlite`；用 Node 20 会在 `pnpm install` 阶段报 `No such built-in module: node:sqlite`）。**改了前端必须重新 build 并提交产物**，CI 会检查产物与源码是否一致。

### 在真实 AstrBot 中调试

把仓库目录放到 AstrBot 的插件目录下（目录名必须是 `astrbot_plugin_multimodal_enhance`）：

```
<AstrBot>/data/plugins/astrbot_plugin_multimodal_enhance/
```

然后在 AstrBot 控制台重载插件。日志有两个去处：

- AstrBot 自己的控制台输出（插件日志会转发到官方 logger）；
- 插件页面「插件日志」标签，支持实时流与导出。

## 2. 常用命令

```sh
# 全量校验（提交前请跑一遍）
python tests/stub_test.py
python tests/contract_test.py
python -m compileall -q main.py core tests
ruff check .

# 前端
cd frontend && pnpm typecheck && pnpm build
```

`ruff.toml` 已固定规则集与忽略项，**直接 `ruff check .` 即可**，不需要手写参数。
当前基线是 33 条风格提示，改动后不应增加。

## 3. 开发约定

### 3.1 必须遵守

| 约定 | 原因 |
|---|---|
| 必须 `from astrbot.api import logger` | 插件市场审核硬性要求 |
| 自定义日志必须转发官方 logger | 同上 |
| 数据只写 `data/plugin_data/<插件名>` | 不得使用 `data/workspaces/`，审核会拦 |
| 模块依赖单向：`media/*` 不得 import `pipeline` | 否则无法离线测试 |
| 外部输入拼路径前先过 `pathsafe.safe_basename` | 防止路径遍历 |
| 日志里的 URL / 密钥先过 `errors.redact` | 防止凭据与完整链接进日志 |
| UI 不使用 emoji | 用矢量图标或纯文字 |
| 文档面向使用者，不含开发者个人信息 | 发布规范 |

### 3.2 新增一个配置项

配置项有**三处真源**，缺一不可：

1. `core/config.py` 的 `DEFAULTS`（默认值）
2. `_conf_schema.json`（AstrBot 配置界面，含 `description` / `hint`）
3. `main.py` 的 `_CONFIG_META`（插件页面表单，含 `group` / `label`）

如果是数值项，还要加进 `core/config.py` 的 `LIMITS`（合法区间）。
`tests/contract_test.py` 会校验配置项类型前端都能渲染、分组标签不缺失。

### 3.3 新增一个网络请求

必须走 `core/media/downloader.py` 的 `download_url` / `http_get_json`，
它们已经包含：协议白名单、内网拦截、逐跳重定向校验、IP 固定、大小上限。
**不要直接 `aiohttp.get()`**，否则绕过全部边界检查。

### 3.4 新增一个错误分支

用 `core/errors.py` 里的错误码，不要新造字符串：

```python
from ..errors import E_MEDIA_INVALID

return False, f"[{E_MEDIA_INVALID}] 不是有效的音频文件"
```

如果是值得重试的失败（网络抖动、上游临时不可用），把错误码加进 `RETRYABLE`。

## 4. 测试结构

| 文件 | 内容 | 数量 |
|---|---|---|
| `tests/stub_test.py` | 离线单元/集成测试：检测、解析、配置、并发、安全事件 | 190 |
| `tests/contract_test.py` | 前后端接口契约：从 `bridge.ts` 解析类型，比对后端实际返回 | 13 |
| `tests/_astrbot_stub.py` | AstrBot 最小桩（非测试本身） | — |

写测试的约定：

- 用 `check(name, condition)` 断言，失败不抛异常但会计数并退出码非 0；
- 涉及网络的地方**打桩**（参考 `test_netguard` 替换 `_resolve_host`），不要依赖真实外网；
- 新增能力时同步补用例，`stub_test.py` 的计数会随新增增长。

## 5. 提交与发布

```
1. 改代码 → 跑全量校验（见第 2 节）
2. 同步版本号：metadata.yaml 的 version、main.py 的 PLUGIN_VERSION
3. 打 beta 包交维护者实测
4. 实测通过后 push main → 打语义化 tag → 发 GitHub Release（zip 附件）
5. 插件市场会自动抓取 Release，无需手动上架
```

**未经实测不得直接 push 到 main。** beta 包的构建脚本见仓库外的 `pack_beta.ps1`
（排除 `.git` / `__pycache__` / `node_modules` / `frontend` 源码，只带构建产物）。

提交信息使用 `type(scope): 摘要` 形式，例如：

```
fix(network): 下载增加逐跳重定向校验
feat(console): 控制台改用 React 重构
docs: 补充架构与配置参考
```

## 6. 故障排查

### 插件页面打不开 / 白屏

1. 确认是**从 AstrBot 控制台**打开的，直接访问 `pages/console/index.html` 会因为缺少
   `window.AstrBotPluginPage` 而只显示提示页；
2. 升级后请**强制刷新**（Ctrl+F5）：资源文件名带 hash，旧 `index.html` 缓存会指向已删除的文件；
3. 打开浏览器控制台看报错，常见的是 CSP 或资源 404。

### 语音没有转文本

- 检查 AstrBot 是否配置了「语音转文本」模型（插件复用该能力）；
- 若 AstrBot 已开启原生转写，插件默认会接管（`cut_native_stt=true`），
  两者不会重复；可在「基础」里关掉接管；
- 长音频会按 `audio_stt_chunk_mb` 拆分并发转写，看日志里是否有拆分记录。

### 视频/图片没有理解

- 检查对应的功能开关（`video_enabled` **默认是关闭的**）；
- 图转文需要 AstrBot 配置「图片描述」模型，否则只能拿到元数据；
- 群聊里**必须 @ 机器人**才会触发解析（唤醒门控）。

### B 站链接解析失败

数据中心 IP 常见风控（HTTP 412）。插件会依次回退到 `search` / `pagelist` / `desc` 接口；
三者都被封时只剩「未能获取视频信息」。这是上游风控，本地无法完全绕过。

### 日志里出现「已拒绝不安全的媒体地址」

这是网络边界校验在起作用：目标解析到了内网/回环/链路本地地址，或协议不是 http/https。
如果是正常公网地址被拒，请检查该域名的解析结果。

### 依赖安装卡住

- 「环境配置」里有「取消安装」按钮；
- 安装失败时页面会显示 pip 的原始输出，常见原因是镜像源不可达；
- `numpy`/`scipy` 的二进制不兼容已通过 `constraints.txt` 约束，若仍失败请贴出完整输出。

### 磁盘占用持续增长

- 「环境配置 → 清理临时文件」可立即回收；
- 若开启了 `env_keep_temp`（保留中间文件），需要手动清理；
- 定时清理每 5 分钟运行一次，只清超过 1 小时的目录。
