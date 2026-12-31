"""底层存储：UTC 时间、原子写入、JSONL 追加/读取与跨平台文件锁（仅标准库）。"""

from __future__ import annotations

import errno
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .errors import LockBusyError, LockError

if os.name == "nt":  # pragma: no cover - 平台相关分支
    import msvcrt
else:  # pragma: no cover - 平台相关分支
    import fcntl


def utc_now() -> datetime:
    """返回带 UTC 时区的当前时间。"""
    return datetime.now(timezone.utc)


def to_iso(dt: datetime) -> str:
    """把 datetime 规范化为 UTC ISO8601 字符串（秒精度、Z 结尾）。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (
        dt.astimezone(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def utc_now_iso() -> str:
    """返回当前 UTC 时间的 ISO8601 字符串。"""
    return to_iso(utc_now())


def parse_iso(value: Any) -> datetime:
    """解析带时区的 ISO8601 时间字符串；失败抛出 ValueError。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("时间戳必须是非空字符串")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("时间戳必须带时区（UTC）")
    return parsed.astimezone(timezone.utc)


def is_iso_utc(value: Any) -> bool:
    """判断值是否为带时区的合法 ISO8601 时间字符串。"""
    try:
        parse_iso(value)
        return True
    except (TypeError, ValueError):
        return False


def _replace_with_retry(src: Path, dst: Path, attempts: int = 6, delay: float = 0.03) -> None:
    """os.replace；在 Windows 上对短暂的文件占用做有限重试。"""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)


def atomic_write_text(path: os.PathLike[str] | str, text: str) -> None:
    """以“同目录临时文件 + fsync + os.replace”原子写入 UTF-8 文本。

    写入失败时清理临时文件，不破坏原有目标文件。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(path: os.PathLike[str] | str, data: Any) -> None:
    """序列化（在任何文件操作之前）后原子写入 JSON。"""
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    atomic_write_text(path, text)


def read_json(path: os.PathLike[str] | str) -> Any:
    """读取 UTF-8 JSON 文件（兼容 Windows PowerShell 写入的 UTF-8 BOM）；IO/解析错误由调用方处理。"""
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def append_jsonl(path: os.PathLike[str] | str, record: dict[str, Any]) -> None:
    """向 JSONL 文件追加一条 UTF-8 JSON 对象并 fsync。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    with open(target, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_jsonl_records(path: os.PathLike[str] | str) -> tuple[list[dict[str, Any]], list[str]]:
    """耐错读取 JSONL：返回 (合法 JSON 对象列表, 错误描述列表)。

    文件不存在时返回空结果；空行被忽略；非对象或非法 JSON 行记入错误列表。
    """
    target = Path(path)
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    if not target.exists():
        return records, errors
    try:
        with open(target, "r", encoding="utf-8-sig") as handle:
            for lineno, line in enumerate(handle, 1):
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    obj = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    errors.append(f"{target.name} 第 {lineno} 行不是有效 JSON：{exc.msg}")
                    continue
                if not isinstance(obj, dict):
                    errors.append(f"{target.name} 第 {lineno} 行不是 JSON 对象")
                    continue
                records.append(obj)
    except (OSError, UnicodeDecodeError) as exc:
        errors.append(f"无法读取 {target.name}：{exc}")
    return records, errors


class FileLock:
    """基于操作系统文件锁的互斥锁。

    Windows 使用 ``msvcrt.locking`` 锁定 1 个字节；其他平台使用 ``fcntl.flock``。
    锁由操作系统在进程退出/文件句柄关闭时自动释放。
    """

    def __init__(self, path: os.PathLike[str] | str) -> None:
        self.path = Path(path)
        self._handle: Any = None

    @property
    def held(self) -> bool:
        """当前实例是否持有锁。"""
        return self._handle is not None

    def acquire(self, *, blocking: bool = True, timeout: float | None = 15.0) -> "FileLock":
        """获取锁。

        blocking=False 时若锁被占用立即抛出 LockBusyError；
        blocking=True 时轮询等待，timeout 秒（None 表示无限等待）后抛出 LockError。
        """
        if self._handle is not None:
            raise LockError("当前 FileLock 实例已持有锁，不能重复获取")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
            while True:
                if self._try_acquire(handle):
                    break
                if not blocking:
                    raise LockBusyError("世界锁被占用：另一个 Magic World 进程正在写数据。")
                if deadline is not None and time.monotonic() >= deadline:
                    raise LockError(f"等待世界锁超时（{timeout} 秒）：{self.path}")
                time.sleep(0.05)
        except BaseException:
            handle.close()
            raise
        self._handle = handle
        return self

    def release(self) -> None:
        """释放锁并关闭句柄；未持有时为空操作。"""
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            self._unlock(handle)
        except OSError:
            pass
        finally:
            handle.close()

    def __enter__(self) -> "FileLock":
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()

    @staticmethod
    def _try_acquire(handle: Any) -> bool:
        if os.name == "nt":
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or getattr(
                    exc, "winerror", None
                ) in (33, 36):
                    return False
                raise
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                return False
            raise

    @staticmethod
    def _unlock(handle: Any) -> None:
        if os.name == "nt":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
