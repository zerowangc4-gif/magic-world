"""Magic World unittest 公共工具（仅标准库）。

所有测试都在临时目录中隔离运行，不会写入仓库真实的 var/。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPT = ROOT / "scripts" / "mw.py"
for _path in (str(SRC), str(ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from magic_world.storage import append_jsonl, atomic_write_json  # noqa: E402
from magic_world.world import World, init_world, load_state, save_state  # noqa: E402


def clean_env(
    extra: dict[str, str | None] | None = None,
    *,
    use_src_pythonpath: bool = False,
) -> dict[str, str]:
    """构造确定性的子进程环境：UTF-8 输出、移除外部 MAGIC_WORLD_HOME 干扰。"""
    env = os.environ.copy()
    env.pop("MAGIC_WORLD_HOME", None)
    # 默认指向一个不存在的临时 DSH_HOME，保证 CLI 测试绝不会读取真实 ~/.dsh 私密日志；
    # 需要验证 DSH_HOME 推导的测试通过 env_extra 显式覆盖。
    env["DSH_HOME"] = str(Path(tempfile.gettempdir()) / "mw-test-dsh-home-absent")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if use_src_pythonpath:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(SRC) + (os.pathsep + existing if existing else "")
    for key, value in (extra or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def run_cli(
    *args: Any,
    home: str | os.PathLike[str] | None = None,
    env_extra: dict[str, str | None] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    use_module: bool = False,
    use_src_pythonpath: bool = False,
) -> subprocess.CompletedProcess[str]:
    """以子进程运行 CLI（默认经 scripts/mw.py）。"""
    if use_module:
        command = [sys.executable, "-m", "magic_world"]
    else:
        command = [sys.executable, str(SCRIPT)]
    if home is not None:
        command += ["--home", str(home)]
    command += [str(arg) for arg in args]
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd is not None else str(ROOT),
        env=clean_env(env_extra, use_src_pythonpath=use_src_pythonpath or use_module),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


def parse_json(result: subprocess.CompletedProcess[str]) -> Any:
    """解析子进程 stdout 的 JSON，并在失败时给出可诊断信息。"""
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - 失败时提供诊断
        raise AssertionError(
            f"stdout 不是合法 JSON：{exc}\nstdout={result.stdout!r}\nstderr={result.stderr!r}"
        ) from exc


def write_text(path: Path, text: str) -> None:
    """以精确换行写入 UTF-8 文本（测试辅助）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def write_json(path: Path, data: Any) -> None:
    """写入 JSON（测试辅助）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


class TempWorldTestCase(unittest.TestCase):
    """每个测试使用独立临时目录；默认已初始化世界。"""

    initialize = True

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mw-test-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        dsh_patcher = mock.patch.dict(
            os.environ, {"DSH_HOME": str(self.base / "dsh-home-absent")}
        )
        dsh_patcher.start()
        self.addCleanup(dsh_patcher.stop)
        self.home = self.base / "world"
        self.world = World(self.home)
        if self.initialize:
            self.state, _created = init_world(self.world)

    def reload(self) -> dict[str, Any]:
        self.state = load_state(self.world)
        return self.state

    def commit(self) -> None:
        save_state(self.world, self.state)

    def new_world(self, name: str = "other-world") -> tuple[World, Path]:
        path = self.base / name
        return World(path), path


__all__ = [
    "ROOT",
    "SRC",
    "SCRIPT",
    "TempWorldTestCase",
    "append_jsonl",
    "atomic_write_json",
    "clean_env",
    "init_world",
    "load_state",
    "parse_json",
    "run_cli",
    "save_state",
    "write_json",
    "write_text",
]
