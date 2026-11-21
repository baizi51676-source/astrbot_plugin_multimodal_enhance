"""环境检测与依赖管理（供插件页面「环境配置」使用）。"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import shutil
import sys
import time

from .media.ffmpeg_tools import find_tool, run_proc

OPTIONAL_PACKAGES = ["librosa", "scipy", "soundfile"]
BASE_PACKAGES = ["numpy"]
ALL_PACKAGES = ["numpy", "librosa", "scipy", "soundfile"]

# 兼容版本区间：numpy / scipy / soundfile / librosa 之间有 C 扩展 ABI 约束，
# 直接 -U 到最新版在部分环境会出现「能 import 但调用即崩」。区间与
# constraints.txt 保持一致，改动时请同步。
PACKAGE_CONSTRAINTS = {
    "numpy": "numpy>=1.24,<3",
    "scipy": "scipy>=1.13,<2",
    "soundfile": "soundfile>=0.12,<1",
    "librosa": "librosa>=0.10,<1",
}


def constrained(names: list[str]) -> list[str]:
    """把包名替换成带版本区间的写法；未登记的包原样返回。"""
    out = []
    for name in names:
        base = name.split("[")[0].split("=")[0].split(">")[0].split("<")[0].strip()
        out.append(PACKAGE_CONSTRAINTS.get(base, name))
    return out

ONE_CLICK_LABELS = [
    "系统工具：ffmpeg / ffprobe（apt）",
    "Python 依赖：numpy / librosa / scipy / soundfile（pip）",
    "yt-dlp（pip 版本，作为系统版的补充）",
]

_install_state: dict = {
    "running": False,
    "started_at": None,
    "packages": [],
    "output": "",
    "ok": None,
}

# 安装任务的强引用（不保存会被 GC 回收）；同时用于取消
_install_task: asyncio.Task | None = None


def format_bytes(num) -> str:
    try:
        num = float(num)
    except Exception:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.1f}{unit}"
        num /= 1024
    return f"{num:.1f}TB"


def resolve_work_dir(conf, data_dir: str) -> str:
    wd = (conf.str("env_work_dir") or "").strip()
    return wd or os.path.join(data_dir, "tmp")


def module_status(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


async def _which_version(cmd: list[str], name: str, timeout: float = 15) -> dict:
    path = shutil.which(cmd[0])
    if not path:
        return {"name": name, "ok": False, "path": "", "version": ""}
    rc, out, err = await run_proc(cmd, timeout=timeout)
    text = (out or err).decode("utf-8", "ignore").strip().splitlines()
    return {"name": name, "ok": rc == 0, "path": path,
            "version": (text[0][:90] if text else "")}


async def check_environment(conf, data_dir: str) -> dict:
    ffmpeg = find_tool("ffmpeg", conf.str("env_ffmpeg_path")) or "ffmpeg"
    ffprobe = find_tool("ffprobe", "") or "ffprobe"
    ytdlp = find_tool("yt-dlp", conf.str("env_ytdlp_path")) or "yt-dlp"

    ffmpeg_info = await _which_version([ffmpeg, "-version"], "ffmpeg")
    ffprobe_info = await _which_version([ffprobe, "-version"], "ffprobe")
    ytdlp_info = await _which_version([ytdlp, "--version"], "yt-dlp")

    modules = {name: module_status(name) for name in (BASE_PACKAGES + OPTIONAL_PACKAGES)}
    workdir = resolve_work_dir(conf, data_dir)
    try:
        os.makedirs(workdir, exist_ok=True)
        usage = shutil.disk_usage(workdir)
        disk = {"total": usage.total, "free": usage.free}
    except Exception:
        disk = {"total": 0, "free": 0}
    return {
        "ffmpeg": ffmpeg_info,
        "ffprobe": ffprobe_info,
        "ytdlp": ytdlp_info,
        "modules": modules,
        "optional_packages": OPTIONAL_PACKAGES,
        "base_packages": BASE_PACKAGES,
        "python": sys.version.split()[0],
        "workdir": workdir,
        "disk": disk,
        "install": get_install_state(),
    }


def get_install_state() -> dict:
    return dict(_install_state)


async def _run_install(packages: list[str], index_url: str) -> None:
    _install_state.update({
        "running": True,
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "packages": list(packages),
        "output": "安装中……",
        "ok": None,
    })
    cmd = [sys.executable, "-m", "pip", "install", "-U", *constrained(packages),
           "--disable-pip-version-check"]
    if index_url:
        cmd += ["-i", index_url]
    try:
        rc, out, err = await run_proc(cmd, timeout=1200)
    except asyncio.CancelledError:
        _install_state.update({"running": False, "ok": False, "output": "安装任务已取消\n"})
        raise
    tail = (out + b"\n" + err).decode("utf-8", "ignore")[-8000:]
    _install_state.update({"running": False, "output": tail, "ok": rc == 0})


async def _run_one_click(index_url: str) -> None:
    _install_state.update({
        "running": True,
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "packages": list(ONE_CLICK_LABELS),
        "output": "开始一键配置所有功能依赖……\n",
        "ok": None,
    })

    async def run_step(title: str, cmd: list[str], timeout: float) -> int:
        _install_state["output"] += f"\n=== {title} ===\n"
        rc, out, err = await run_proc(cmd, timeout=timeout)
        tail = (out + b"\n" + err).decode("utf-8", "ignore")[-4000:]
        _install_state["output"] += tail + f"\n[{'完成' if rc == 0 else '失败 rc=' + str(rc)}]\n"
        return rc

    if shutil.which("apt-get"):
        rc = await run_step("系统工具：ffmpeg / ffprobe（apt）",
                            ["env", "DEBIAN_FRONTEND=noninteractive",
                             "apt-get", "-y", "install", "ffmpeg"], 600)
        if rc != 0:
            _install_state["output"] += "（apt 安装未成功；若系统已有 ffmpeg 可忽略此项）\n"
    else:
        _install_state["output"] += "\n（未找到 apt-get，跳过系统工具安装）\n"

    pip_cmd = [sys.executable, "-m", "pip", "install", "-U",
               *constrained(["numpy", "librosa", "scipy", "soundfile"]),
               "--disable-pip-version-check"]
    if index_url:
        pip_cmd += ["-i", index_url]
    rc_pip = await run_step("Python 依赖：numpy / librosa / scipy / soundfile（pip）",
                            pip_cmd, 1200)

    yt_cmd = [sys.executable, "-m", "pip", "install", "-U", "yt-dlp",
              "--disable-pip-version-check"]
    if index_url:
        yt_cmd += ["-i", index_url]
    rc_yt = await run_step("yt-dlp（pip 版本）", yt_cmd, 600)
    if rc_yt != 0:
        _install_state["output"] += "（yt-dlp pip 安装失败；系统版仍可用）\n"

    _install_state.update({"running": False, "ok": rc_pip == 0})


def start_one_click(index_url: str = "") -> tuple[bool, str]:
    """一键配置所有功能依赖（ffmpeg/ffprobe + Python 依赖 + yt-dlp）。"""
    return _start_task(_run_one_click(index_url), "一键配置已启动")


def start_install(packages: list[str], index_url: str = "") -> tuple[bool, str]:
    pkgs = [p.strip() for p in packages if p and p.strip()]
    if not pkgs:
        return False, "未提供要安装的包"
    return _start_task(_run_install(pkgs, index_url), "安装已启动")


def _start_task(coro, ok_message: str) -> tuple[bool, str]:
    """启动安装任务并保存强引用，结束/失败/取消后复位状态。"""
    global _install_task
    if _install_state.get("running"):
        return False, "已有安装任务进行中"
    if _install_task is not None and not _install_task.done():
        return False, "已有安装任务进行中"
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False, "无事件循环，无法启动安装"
    task = loop.create_task(coro)
    _install_task = task

    def _finalize(done) -> None:
        global _install_task
        _install_task = None
        _install_state["running"] = False
        if done.cancelled():
            # 取消已在 cancel_install 里写过输出，这里只兜底
            _install_state["ok"] = False
            return
        exc = done.exception()
        if exc is not None:
            _install_state.update({"ok": False,
                                   "output": f"安装任务异常：{exc}"})

    task.add_done_callback(_finalize)
    return True, ok_message


def cancel_install() -> bool:
    """取消正在运行的安装任务。返回是否确实取消了任务。"""
    task = _install_task
    if task is None or task.done():
        _install_state["running"] = False
        return False
    task.cancel()
    _install_state.update({"running": False,
                           "output": str(_install_state.get("output") or "") + "\n[已取消]\n",
                           "ok": False})
    return True


def cancel_install_on_unload() -> None:
    """插件卸载/重载时调用：取消任务并复位状态，避免页面一直显示「安装中」。"""
    cancel_install()
    _install_state["running"] = False


def clean_temp(workdir: str, keep_root: bool = True) -> dict:
    removed_files = 0
    removed_bytes = 0
    if not workdir or not os.path.isdir(workdir):
        return {"removed_files": 0, "removed_bytes": 0}
    for entry in os.listdir(workdir):
        path = os.path.join(workdir, entry)
        try:
            if os.path.isdir(path):
                for root, _dirs, files in os.walk(path):
                    for f in files:
                        try:
                            removed_bytes += os.path.getsize(os.path.join(root, f))
                            removed_files += 1
                        except OSError:
                            pass
                shutil.rmtree(path, ignore_errors=True)
            else:
                removed_bytes += os.path.getsize(path)
                removed_files += 1
                os.remove(path)
        except OSError:
            pass
    return {"removed_files": removed_files, "removed_bytes": removed_bytes}
