"""真实本机资源审计：CPU、内存、磁盘、工作区字节数、Python 与平台。

原则：只读取真实值；无法读取的平台相关数值返回 None（JSON null），绝不编造。
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from .storage import append_jsonl, utc_now_iso
from .world import World, journal_event, load_state, require_initialized, save_state


def _windows_memory() -> tuple[int | None, int | None]:
    """Windows：ctypes 调用 GlobalMemoryStatusEx 读取物理内存总量/可用量。"""
    if os.name != "nt":
        return (None, None)
    try:  # pragma: no cover - 仅在 Windows 执行
        import ctypes
        from ctypes import wintypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD),
                ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        function = kernel32.GlobalMemoryStatusEx
        function.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]
        function.restype = wintypes.BOOL
        if not function(ctypes.byref(status)):
            return (None, None)
        return (int(status.ullTotalPhys), int(status.ullAvailPhys))
    except Exception:
        return (None, None)


def _linux_memory(meminfo_path: str = "/proc/meminfo") -> tuple[int | None, int | None]:
    """Linux：解析 /proc/meminfo 的 MemTotal 与 MemAvailable（kB -> 字节）。"""
    try:
        text = Path(meminfo_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return (None, None)
    values: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        parts = rest.split()
        if not parts:
            continue
        try:
            values[key.strip()] = int(parts[0])
        except ValueError:
            continue
    total_kib = values.get("MemTotal")
    available_kib = values.get("MemAvailable")
    total = total_kib * 1024 if total_kib is not None else None
    available = available_kib * 1024 if available_kib is not None else None
    return (total, available)


def memory_info() -> tuple[int | None, int | None]:
    """返回 (内存总量字节, 内存可用字节)；未知平台或读取失败返回 (None, None)。"""
    if os.name == "nt":
        return _windows_memory()
    if sys.platform.startswith("linux"):
        return _linux_memory()
    return (None, None)


def workspace_usage(home: Path) -> tuple[int, int, int]:
    """递归统计工作区内普通文件的总字节数、文件数与无法读取的条目数。

    不跟随符号链接，避免循环或统计到工作区之外。
    """
    if not home.exists():
        return (0, 0, 0)
    total_bytes = 0
    file_count = 0
    unreadable = 0
    stack = [Path(home)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as iterator:
                entries = list(iterator)
        except OSError:
            unreadable += 1
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    total_bytes += entry.stat(follow_symlinks=False).st_size
                    file_count += 1
            except OSError:
                unreadable += 1
    return (total_bytes, file_count, unreadable)


def disk_info(home: Path) -> dict[str, Any]:
    """读取 home 所在磁盘的总量/已用/可用字节；失败时字段为 None。"""
    probe = Path(home)
    try:
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        usage = shutil.disk_usage(str(probe))
        return {
            "disk_path": str(probe),
            "disk_total_bytes": int(usage.total),
            "disk_used_bytes": int(usage.used),
            "disk_free_bytes": int(usage.free),
        }
    except OSError:
        return {
            "disk_path": str(probe),
            "disk_total_bytes": None,
            "disk_used_bytes": None,
            "disk_free_bytes": None,
        }


def collect_resources(home: os.PathLike[str] | str) -> dict[str, Any]:
    """采集一次真实资源样本（不写文件）。"""
    home_path = Path(home)
    sampled_at = utc_now_iso()
    memory_total, memory_available = memory_info()
    workspace_bytes, workspace_files, workspace_unreadable = workspace_usage(home_path)
    sample: dict[str, Any] = {
        "sampled_at": sampled_at,
        "cpu_logical": os.cpu_count(),
        "memory_total_bytes": memory_total,
        "memory_available_bytes": memory_available,
    }
    sample.update(disk_info(home_path))
    sample.update(
        {
            "workspace_bytes": workspace_bytes,
            "workspace_files": workspace_files,
            "workspace_unreadable": workspace_unreadable,
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "system": platform.system(),
        }
    )
    return sample


def audit_world(world: World, *, lock: bool = True) -> dict[str, Any]:
    """资源审计：真实采样、追加 resource_samples.jsonl、更新 meta.last_audit 与 journal。"""
    if lock:
        require_initialized(world)
        with world.lock():
            return _audit_world_unlocked(world)
    return _audit_world_unlocked(world)


def _audit_world_unlocked(world: World) -> dict[str, Any]:
    state = load_state(world)
    sample = collect_resources(world.home)
    world.var_dir.mkdir(parents=True, exist_ok=True)
    append_jsonl(world.resource_samples_path, sample)
    meta = state.setdefault("meta", {})
    meta["last_audit"] = sample["sampled_at"]
    journal_event(
        world,
        "audit",
        summary=(
            f"资源审计：CPU {sample.get('cpu_logical')} 逻辑核，"
            f"工作区 {sample.get('workspace_bytes')} 字节"
        ),
        cpu_logical=sample.get("cpu_logical"),
        memory_total_bytes=sample.get("memory_total_bytes"),
        memory_available_bytes=sample.get("memory_available_bytes"),
        disk_free_bytes=sample.get("disk_free_bytes"),
        workspace_bytes=sample.get("workspace_bytes"),
    )
    save_state(world, state)
    return sample
