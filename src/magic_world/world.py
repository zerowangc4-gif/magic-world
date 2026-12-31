"""世界根目录、状态模型与 journal 的基础操作。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable

from .errors import MagicWorldError, NotInitializedError
from .storage import (
    FileLock,
    append_jsonl,
    atomic_write_json,
    read_json,
    read_jsonl_records,
    utc_now_iso,
)

SCHEMA_VERSION = 1
HOME_ENV_VAR = "MAGIC_WORLD_HOME"
COLLECTIONS = ("opportunities", "tasks", "agents", "ledger")
_TOP_LEVEL_TYPES: dict[str, type] = {
    "opportunities": list,
    "tasks": list,
    "agents": list,
    "ledger": list,
    "meta": dict,
}


class World:
    """描述一个 Magic World 世界根目录。

    优先级：显式 ``home`` 参数 > ``MAGIC_WORLD_HOME`` 环境变量 > 当前工作目录。
    """

    def __init__(self, home: str | os.PathLike[str] | None = None) -> None:
        if home is None:
            env_home = os.environ.get(HOME_ENV_VAR, "").strip()
            raw = env_home if env_home else os.getcwd()
        else:
            raw = os.fspath(home)
        self.home = Path(raw).expanduser().resolve()
        self.var_dir = self.home / "var"
        self.world_path = self.var_dir / "world.json"
        self.journal_path = self.var_dir / "journal.jsonl"
        self.resource_samples_path = self.var_dir / "resource_samples.jsonl"
        self.token_samples_path = self.var_dir / "token_samples.jsonl"
        self.reports_dir = self.var_dir / "reports"
        self.state_block_path = self.var_dir / "state_block.md"
        self.lock_path = self.var_dir / ".world.lock"
        self.state_path = self.home / "STATE.md"
        self.next_action_path = self.home / "NEXT_ACTION.md"
        self.skills_dir = self.home / "skills"

    def lock(self) -> FileLock:
        """返回世界级互斥锁（``with world.lock():`` 默认阻塞等待最多 15 秒）。"""
        if self.home.exists() and not self.home.is_dir():
            raise MagicWorldError(f"世界根目录不是目录：{self.home}")
        return FileLock(self.lock_path)

    def ensure_home_dir(self) -> None:
        """确保世界根目录是一个目录。"""
        if self.home.exists() and not self.home.is_dir():
            raise MagicWorldError(f"世界根目录不是目录：{self.home}")
        self.home.mkdir(parents=True, exist_ok=True)


def new_state(now: str | None = None) -> dict[str, Any]:
    """创建 schema_version=1 的空世界状态。"""
    timestamp = now or utc_now_iso()
    return {
        "schema_version": SCHEMA_VERSION,
        "opportunities": [],
        "tasks": [],
        "agents": [],
        "ledger": [],
        "meta": {
            "cycle": 0,
            "last_tick": None,
            "last_audit": None,
            "created_at": timestamp,
            "updated_at": timestamp,
        },
    }


def state_shape_errors(state: Any) -> list[str]:
    """检查载入状态所需的顶层结构；返回中文错误列表。"""
    errors: list[str] = []
    if not isinstance(state, dict):
        return ["world.json 顶层必须是 JSON 对象"]
    version = state.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        errors.append(f"schema_version 必须为 {SCHEMA_VERSION}（实际：{version!r}）")
    for key, expected in _TOP_LEVEL_TYPES.items():
        if key not in state:
            errors.append(f"缺少顶层字段 {key}")
        elif not isinstance(state[key], expected):
            errors.append(f"顶层字段 {key} 类型应为 {expected.__name__}")
    meta = state.get("meta")
    if isinstance(meta, dict):
        cycle = meta.get("cycle")
        if isinstance(cycle, bool) or not isinstance(cycle, int) or cycle < 0:
            errors.append("meta.cycle 必须是非负整数")
        if "last_tick" not in meta:
            errors.append("meta 缺少 last_tick")
        elif meta.get("last_tick") is not None and not isinstance(meta.get("last_tick"), str):
            errors.append("meta.last_tick 必须为 null 或字符串")
    return errors


def load_state(world: World) -> dict[str, Any]:
    """读取 world.json 并做基本结构检查。"""
    require_initialized(world)
    try:
        state = read_json(world.world_path)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise MagicWorldError(f"无法读取 {world.world_path}：{exc}") from exc
    errors = state_shape_errors(state)
    if errors:
        raise MagicWorldError(
            "world.json 结构无效：" + "；".join(errors) + "。请运行 `magic-world validate` 查看详情。"
        )
    return state


def require_initialized(world: World) -> None:
    """在获取世界锁/修改之前做初始化预检，避免未初始化时留下 var/ 痕迹。"""
    if not world.world_path.exists():
        raise NotInitializedError(
            f"世界尚未初始化：未找到 {world.world_path}。"
            "请先运行 `magic-world init`（`tick` 会自动初始化）。"
        )


def save_state(world: World, state: dict[str, Any]) -> None:
    """原子保存 world.json，并刷新 meta.updated_at。"""
    meta = state.setdefault("meta", {})
    meta["updated_at"] = utc_now_iso()
    atomic_write_json(world.world_path, state)


def init_world(world: World, *, lock: bool = True) -> tuple[dict[str, Any], bool]:
    """初始化世界（幂等）。返回 (state, created)；created 表示是否新建 world.json。"""
    if lock:
        world.ensure_home_dir()
        with world.lock():
            return _init_world_unlocked(world)
    return _init_world_unlocked(world)


def _init_world_unlocked(world: World) -> tuple[dict[str, Any], bool]:
    world.ensure_home_dir()
    world.var_dir.mkdir(parents=True, exist_ok=True)
    world.reports_dir.mkdir(parents=True, exist_ok=True)
    created = False
    if world.world_path.exists():
        state = load_state(world)
    else:
        state = new_state()
        atomic_write_json(world.world_path, state)
        created = True
    for path in (world.journal_path, world.resource_samples_path, world.token_samples_path):
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8", newline="\n"):
                pass
    if created:
        journal_event(
            world,
            "init",
            summary=f"初始化世界（schema_version={SCHEMA_VERSION}）",
            schema_version=SCHEMA_VERSION,
        )
    return state, created


def journal_event(world: World, event: str, *, summary: str | None = None, **fields: Any) -> dict[str, Any]:
    """向 var/journal.jsonl 追加一个带 UTC 时间戳、事件名与中文摘要的事件。"""
    record: dict[str, Any] = {
        "timestamp": utc_now_iso(),
        "event": event,
        "summary": summary if summary is not None else event,
    }
    record.update(fields)
    append_jsonl(world.journal_path, record)
    return record


def recent_journal(world: World, limit: int = 5) -> list[dict[str, Any]]:
    """读取最近的 journal 事件（忽略损坏行，供状态展示使用）。"""
    records, _errors = read_jsonl_records(world.journal_path)
    if limit <= 0:
        return []
    return records[-limit:]


def clean_list(values: Iterable[Any] | None, *, dedupe: bool = True) -> list[str]:
    """把可迭代值规范化为去空白、去空项（可选去重）的字符串列表。"""
    result: list[str] = []
    for value in values or []:
        if value is None:
            continue
        text = str(value).strip()
        if not text:
            continue
        if dedupe and text in result:
            continue
        result.append(text)
    return result


def next_id(items: Iterable[Any], prefix: str, width: int = 4) -> str:
    """基于现有前缀-数字 ID 生成下一个不冲突 ID（如 opp-0001）。"""
    highest = 0
    existing: set[str] = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        ident = item.get("id")
        if not isinstance(ident, str):
            continue
        existing.add(ident)
        if ident.startswith(prefix + "-"):
            suffix = ident[len(prefix) + 1 :]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
    candidate_number = highest + 1
    while True:
        candidate = f"{prefix}-{candidate_number:0{width}d}"
        if candidate not in existing:
            return candidate
        candidate_number += 1
