"""DSH 会话日志的真实模型 Token 用量审计（只读、纯标准库）。

隐私边界
--------
逐行读取会话日志时只在内存中解析当前行，随后仅保留 usage 数值与事件
id/seq/time 等最小元数据；不返回、不记录、不输出任何消息正文、tool 参数、
prompt 或用户文本。错误信息只包含相对文件名、行号、字段名与错误类别，
绝不包含日志内容。

统计口径
--------
- 只统计每个会话文件中顶层事件 ``type == "assistant/message"`` 且
  ``data.usage`` 为对象的记录；``data.stream[].chunk.usage`` 是重复信息，
  绝不计数。
- 读取 ``usage.inputTokens/outputTokens/cacheReadTokens/cacheWriteTokens``，
  缺失按 0；``tokens.total`` 始终为四项之和。``totalTokens`` 不参与计算，
  避免与四项之和重复。
- 同一会话文件内按事件 ``id``（缺失用 ``seq``；都缺失用行号）去重；
  不同会话文件分别计数。
- 事件 ``time`` 可为 ISO8601 字符串或数值时间戳（秒/毫秒/微秒/纳秒启发式）；
  无法解析时事件仍计入总量，只是不参与最早/最晚时间；指定 ``since`` 时，
  时间无法解析的事件仍计入总量但不参与 ``since`` 比较（口径写入 scope/reason）。
- 坏行、坏文件、非法 usage 记录到 ``errors``（最多 ``MAX_ERRORS`` 条）并把
  ``incomplete`` 置为 True；不影响其他日志。
- Python <3.14 或没有标准库 ``compression.zstd`` 时不会崩溃：若存在
  ``.jsonl.zstd`` 日志则 ``available=false``、tokens 全 0（仅表示未测得，
  不代表真实消耗为 0）；纯 ``.jsonl`` 仍可读取。不使用第三方 zstandard。
- 不修改任何会话文件；不把 token 换算成金额。
"""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from .errors import ValidationError
from .storage import is_iso_utc, to_iso, utc_now_iso

try:  # pragma: no cover - 取决于 Python 版本
    from compression import zstd as _zstd_stdlib  # type: ignore[import-not-found]

    _ZSTD_MODULE: Any = _zstd_stdlib if hasattr(_zstd_stdlib, "open") else None
except Exception:  # pragma: no cover - Python <3.14 或其他运行时
    _ZSTD_MODULE = None

MAX_ERRORS = 20
USAGE_FIELDS = (
    ("inputTokens", "input"),
    ("outputTokens", "output"),
    ("cacheReadTokens", "cache_read"),
    ("cacheWriteTokens", "cache_write"),
)
SINCE_ORIGINS = ("explicit", "world-created")
_WORKSPACE_SLUG_RE = re.compile(r"[^A-Za-z0-9]+")


def zstd_available() -> bool:
    """当前运行时是否可用标准库 compression.zstd 解码 .jsonl.zstd。"""
    module = _ZSTD_MODULE
    return module is not None and callable(getattr(module, "open", None))


def slugify_workspace_path(path_text: str) -> str:
    """把路径文本转为 DSH 工作区会话目录名。

    非字母数字连续段压成单个 ``-`` 并去掉首尾 ``-``，再包裹 ``--``。
    例如 ``E:\\Magic`` -> ``--E-Magic--``。
    """
    slug = _WORKSPACE_SLUG_RE.sub("-", str(path_text)).strip("-")
    return f"--{slug}--" if slug else ""


def workspace_session_dirname(home: str | os.PathLike[str]) -> str:
    """从世界根目录（解析为绝对路径）推导 DSH 工作区会话目录名。"""
    text = os.fspath(home)
    try:
        resolved = str(Path(text).expanduser().resolve())
    except (OSError, ValueError):
        resolved = text
    return slugify_workspace_path(resolved)


def default_dsh_home() -> Path:
    """DSH_HOME 环境变量（非空）或 ``~/.dsh``。"""
    env = os.environ.get("DSH_HOME", "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".dsh"


def _home_value(home: Any) -> str | None:
    if home is None:
        return None
    if not isinstance(home, (str, os.PathLike)) and hasattr(home, "home"):
        home = getattr(home, "home")
    try:
        return str(Path(os.fspath(home)).expanduser().resolve())
    except (TypeError, ValueError, OSError):
        return None


def resolve_sessions_dir(
    home: Any = None,
    *,
    sessions_dir: str | os.PathLike[str] | None = None,
    dsh_home: str | os.PathLike[str] | None = None,
) -> dict[str, str | None]:
    """解析要审计的会话目录，不进行任何扫描。

    返回 ``sessions_dir``、``workspace_home``、``workspace_session_name`` 与
    ``error``（非空表示无法确定目录）。提供 ``sessions_dir`` 时直接覆盖；
    否则仅根据 DSH_HOME 与世界根目录推导单个目录，绝不回退扫描其他项目。
    """
    workspace_home = _home_value(home) or ""
    workspace_name = (
        workspace_session_dirname(workspace_home) if workspace_home else ""
    )
    info: dict[str, str | None] = {
        "sessions_dir": None,
        "workspace_home": workspace_home,
        "workspace_session_name": workspace_name,
        "error": "",
    }
    if sessions_dir is not None:
        try:
            resolved = Path(os.fspath(sessions_dir)).expanduser().resolve()
        except (TypeError, ValueError, OSError):
            info["error"] = "无法解析 --sessions-dir 路径"
            return info
        info["sessions_dir"] = str(resolved)
        return info
    if not workspace_home:
        info["error"] = "无法确定工作区会话目录：未提供世界根目录"
        return info
    if not workspace_name:
        info["error"] = (
            "无法从世界根目录推导 DSH 工作区会话目录名（路径中没有可用的字母数字字符）"
        )
        return info
    base = (
        Path(os.fspath(dsh_home)).expanduser()
        if dsh_home is not None
        else default_dsh_home()
    )
    try:
        base = base.resolve()
    except OSError:
        pass
    info["sessions_dir"] = str(base / "sessions" / workspace_name)
    return info


def world_created_since(state: Any) -> str | None:
    """返回世界的创建时间（可作为 since），缺失或非法时返回 None。"""
    if not isinstance(state, dict):
        return None
    meta = state.get("meta")
    if not isinstance(meta, dict):
        return None
    created = meta.get("created_at")
    return created if is_iso_utc(created) else None


def _datetime_from_number(number: float) -> datetime | None:
    if not math.isfinite(number):
        return None
    magnitude = abs(number)
    if magnitude >= 1e17:  # 纳秒级
        seconds = number / 1_000_000_000.0
    elif magnitude >= 1e14:  # 微秒级
        seconds = number / 1_000_000.0
    elif magnitude >= 1e11:  # 毫秒级
        seconds = number / 1000.0
    else:  # 秒级
        seconds = number
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def parse_event_time(value: Any) -> datetime | None:
    """解析事件 time：ISO8601 字符串或数值时间戳；失败返回 None（不崩溃）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _datetime_from_number(float(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            try:
                return _datetime_from_number(float(text))
            except (TypeError, ValueError):
                return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


def normalize_since(since: Any) -> tuple[datetime | None, str | None]:
    """解析 since（ISO8601 字符串、Unix 时间数值或 datetime）。

    返回 (UTC datetime|None, 规范化 ISO|None)；无法解析时抛出 ValidationError。
    """
    if since is None:
        return None, None
    if isinstance(since, datetime):
        parsed = since if since.tzinfo is not None else since.replace(tzinfo=timezone.utc)
        parsed = parsed.astimezone(timezone.utc)
        return parsed, to_iso(parsed)
    if isinstance(since, bool):
        raise ValidationError("since 无法解析：布尔值不是时间")
    if isinstance(since, (int, float)):
        parsed = _datetime_from_number(float(since))
        if parsed is None:
            raise ValidationError(f"since 无法解析为时间：{since!r}")
        return parsed, to_iso(parsed)
    if isinstance(since, str):
        text = since.strip()
        if not text:
            raise ValidationError("since 不能为空字符串")
        parsed = parse_event_time(text)
        if parsed is None:
            raise ValidationError(f"since 无法解析为时间：{text[:80]}")
        return parsed, to_iso(parsed)
    raise ValidationError("since 必须是 ISO8601 字符串、Unix 时间数值或 datetime")


def _token_value(raw: Any) -> int | None:
    """非负整数 Token 值；缺失由调用方按 0 处理，非法值返回 None。"""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, float):
        if math.isfinite(raw) and raw >= 0 and raw.is_integer():
            return int(raw)
        return None
    return None


def _parse_usage(usage: dict[str, Any]) -> tuple[dict[str, int] | None, list[str]]:
    """解析 usage 对象；返回 (计数|None, 字段级问题列表)。不保留任何额外字段。"""
    counts: dict[str, int] = {}
    problems: list[str] = []
    for json_key, key in USAGE_FIELDS:
        if json_key not in usage:
            counts[key] = 0
            continue
        value = _token_value(usage.get(json_key))
        if value is None:
            problems.append(f"usage.{json_key} 不是非负整数")
        else:
            counts[key] = value
    if problems:
        return None, problems
    return counts, []


def _meta_scalar(value: Any) -> str | None:
    """把 id/seq 归一为可比较的短键；复杂对象不纳入（避免保留内容）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        return f"s:{text}" if text else None
    if isinstance(value, int):
        return f"i:{value}"
    if isinstance(value, float) and math.isfinite(value):
        return f"f:{value!r}"
    return None


def _dedupe_key(event: dict[str, Any], line_no: int) -> tuple[str, str]:
    ident = _meta_scalar(event.get("id"))
    if ident is not None:
        return ("id", ident)
    seq = _meta_scalar(event.get("seq"))
    if seq is not None:
        return ("seq", seq)
    return ("line", str(line_no))


def _relative_display(path: Path, sessions_dir: Path) -> str:
    try:
        return path.relative_to(sessions_dir).as_posix()
    except ValueError:
        return path.name


def _open_log_stream(path: Path, kind: str) -> TextIO:
    if kind == "zstd":
        module = _ZSTD_MODULE
        if module is None or not callable(getattr(module, "open", None)):
            raise RuntimeError("stdlib compression.zstd is not available")
        return module.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def _discover_log_files(sessions_dir: Path) -> tuple[list[tuple[Path, str]], list[str]]:
    """只发现 *.jsonl.zstd 与 *.jsonl；返回 ([(path, kind)], 遍历错误列表)。"""
    files: list[tuple[Path, str]] = []
    errors: list[str] = []

    def _on_error(error: OSError) -> None:
        errors.append(f"无法枚举会话目录条目：{type(error).__name__}")

    for root, dirs, names in os.walk(sessions_dir, onerror=_on_error, followlinks=False):
        dirs.sort(key=str.lower)
        for name in sorted(names, key=str.lower):
            lower = name.lower()
            if lower.endswith(".jsonl.zstd"):
                kind = "zstd"
            elif lower.endswith(".jsonl"):
                kind = "jsonl"
            else:
                continue
            files.append((Path(root) / name, kind))
    files.sort(key=lambda item: item[0].as_posix().lower())
    return files, errors


def _new_result(
    info: dict[str, str | None],
    since_iso: str | None,
    since_origin: str | None,
    collected_at: str,
) -> dict[str, Any]:
    sessions_dir = info.get("sessions_dir")
    workspace_home = info.get("workspace_home") or ""
    workspace_name = info.get("workspace_session_name") or ""
    if since_iso:
        if since_origin == "world-created":
            coverage = (
                f"自世界创建以来（since {since_iso}）的工作区会话日志（非仅某一轮）"
            )
        else:
            coverage = f"按 since={since_iso} 过滤的工作区会话日志（非仅某一轮）"
    else:
        coverage = "工作区会话目录下全部可读日志（非仅某一轮）"
    scope: dict[str, Any] = {
        "sessions_dir": sessions_dir,
        "workspace_home": workspace_home,
        "workspace_session_name": workspace_name,
        "session_files": 0,
        "plain_files": 0,
        "zstd_files": 0,
        "files_read": 0,
        "files_failed": 0,
        "events_counted": 0,
        "duplicate_events_skipped": 0,
        "invalid_usage_events": 0,
        "filtered_out_events": 0,
        "undated_events_counted": 0,
        "error_count": 0,
        "errors_truncated": False,
        "incomplete": False,
        "since": since_iso,
        "since_origin": since_origin if since_iso else None,
        "coverage": coverage,
    }
    return {
        "available": False,
        "reason": "",
        "sessions_dir": sessions_dir,
        "workspace_home": workspace_home,
        "workspace_session_name": workspace_name,
        "scope": scope,
        "session_files": 0,
        "events_counted": 0,
        "tokens": {
            "input": 0,
            "output": 0,
            "cache_read": 0,
            "cache_write": 0,
            "total": 0,
        },
        "first_event_at": None,
        "last_event_at": None,
        "incomplete": False,
        "errors": [],
        "collected_at": collected_at,
        "since": since_iso,
        "since_origin": since_origin if since_iso else None,
        "zstd_available": zstd_available(),
    }


def _add_error(result: dict[str, Any], message: str, max_errors: int) -> None:
    scope = result["scope"]
    scope["error_count"] += 1
    scope["incomplete"] = True
    if len(result["errors"]) < max_errors:
        result["errors"].append(message)
    else:
        scope["errors_truncated"] = True
    result["incomplete"] = True


def _unavailable(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result["available"] = False
    result["reason"] = reason
    result["incomplete"] = True
    if isinstance(result.get("scope"), dict):
        result["scope"]["incomplete"] = True
    return result


def _compose_reason(result: dict[str, Any]) -> str:
    scope = result["scope"]
    since = result.get("since")
    since_origin = result.get("since_origin")
    reasons: list[str] = []
    if since:
        if since_origin == "world-created":
            reasons.append(
                f"统计范围为自世界创建以来（since {since}）：仅计入可解析时间不早于该时刻的事件；"
                "时间无法解析的事件仍计入总量，不参与 since 比较。"
            )
        else:
            reasons.append(
                f"已按 since={since} 过滤：仅计入可解析时间不早于该时刻的事件；"
                "时间无法解析的事件仍计入总量，不参与 since 比较。"
            )
    elif scope.get("undated_events_counted"):
        reasons.append(
            f"{scope['undated_events_counted']} 个已计入事件的时间无法解析，"
            "最早/最晚事件时间因此可能不完整。"
        )
    if result.get("incomplete"):
        reasons.append("部分日志或事件无法解析，统计不完整；详见 errors。")
    return " ".join(reasons)


def collect_usage(
    home: Any = None,
    *,
    sessions_dir: str | os.PathLike[str] | None = None,
    dsh_home: str | os.PathLike[str] | None = None,
    since: Any = None,
    since_origin: str | None = None,
    max_errors: int = MAX_ERRORS,
) -> dict[str, Any]:
    """只读审计 DSH 会话日志，返回真实模型 Token 用量摘要。

    - ``home``：世界根目录（也接受 World 对象），用于推导工作区会话目录名；
    - ``sessions_dir``：显式覆盖会话目录；
    - ``dsh_home``：覆盖 DSH_HOME（默认取环境变量或 ``~/.dsh``）；
    - ``since``：只统计时间 >= since 的事件；时间无法解析的事件仍计入总量；
      ``since_origin="world-created"`` 时在 scope/reason 中标注“自世界创建以来”；
    - 不修改任何日志文件，不创建任何文件；返回值绝不包含消息正文。
    """
    if isinstance(max_errors, bool) or not isinstance(max_errors, int) or max_errors < 0:
        raise ValidationError("max_errors 必须是非负整数")
    since_dt, since_iso = normalize_since(since)
    if since_iso is None:
        origin: str | None = None
    else:
        origin = since_origin or "explicit"
        if origin not in SINCE_ORIGINS:
            raise ValidationError(
                "since_origin 只能是 'explicit'、'world-created' 或空"
            )
    info = resolve_sessions_dir(home, sessions_dir=sessions_dir, dsh_home=dsh_home)
    result = _new_result(info, since_iso, origin, utc_now_iso())
    if info.get("error"):
        return _unavailable(result, str(info["error"]))
    sessions_path = Path(str(info["sessions_dir"]))
    try:
        if not sessions_path.exists():
            return _unavailable(
                result,
                f"DSH 工作区会话目录不存在：{sessions_path}（不会扫描其他项目）",
            )
        if not sessions_path.is_dir():
            return _unavailable(result, f"DSH 工作区会话路径不是目录：{sessions_path}")
    except OSError as exc:
        return _unavailable(result, f"无法访问 DSH 工作区会话目录：{type(exc).__name__}")

    files, walk_errors = _discover_log_files(sessions_path)
    zstd_count = sum(1 for _path, kind in files if kind == "zstd")
    plain_count = len(files) - zstd_count
    scope = result["scope"]
    scope["session_files"] = len(files)
    scope["plain_files"] = plain_count
    scope["zstd_files"] = zstd_count
    result["session_files"] = len(files)
    for message in walk_errors:
        _add_error(result, message, max_errors)

    if zstd_count and not zstd_available():
        scope["files_failed"] = len(files)
        _add_error(
            result,
            f"zstd 解码器不可用：{zstd_count} 个 .jsonl.zstd 文件未读取"
            "（需要 Python 3.14+ 标准库 compression.zstd）",
            max_errors,
        )
        result["available"] = False
        result["incomplete"] = True
        scope["incomplete"] = True
        result["reason"] = (
            "当前 Python 运行时没有可用的标准库 compression.zstd（需要 Python 3.14+）；"
            f"无法读取 {zstd_count} 个 .jsonl.zstd 会话日志，本次 Token 用量不可用"
            "（不是已测得的 0）。"
        )
        return result

    tokens = result["tokens"]
    first_dt: datetime | None = None
    last_dt: datetime | None = None

    for path, kind in files:
        rel = _relative_display(path, sessions_path)
        try:
            if path.is_symlink():
                _add_error(result, f"{rel}: 跳过符号链接日志", max_errors)
                scope["files_failed"] += 1
                continue
        except OSError as exc:
            _add_error(result, f"{rel}: 无法检查日志文件（{type(exc).__name__}）", max_errors)
            scope["files_failed"] += 1
            continue
        try:
            stream = _open_log_stream(path, kind)
        except Exception as exc:  # noqa: BLE001 - 坏文件不能中断整次审计
            _add_error(result, f"{rel}: 无法打开日志（{type(exc).__name__}）", max_errors)
            scope["files_failed"] += 1
            continue
        seen: set[tuple[str, str]] = set()
        file_ok = True
        try:
            for lineno, raw_line in enumerate(stream, 1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as exc:
                    _add_error(
                        result,
                        f"{rel}: 第 {lineno} 行不是有效 JSON（{exc.msg}）",
                        max_errors,
                    )
                    continue
                except Exception as exc:  # noqa: BLE001
                    _add_error(
                        result,
                        f"{rel}: 第 {lineno} 行无法解析（{type(exc).__name__}）",
                        max_errors,
                    )
                    continue
                if not isinstance(event, dict):
                    _add_error(result, f"{rel}: 第 {lineno} 行不是 JSON 对象", max_errors)
                    continue
                if event.get("type") != "assistant/message":
                    continue
                key = _dedupe_key(event, lineno)
                if key in seen:
                    scope["duplicate_events_skipped"] += 1
                    continue
                seen.add(key)
                data = event.get("data")
                if not isinstance(data, dict) or "usage" not in data:
                    continue
                usage = data.get("usage")
                if not isinstance(usage, dict):
                    scope["invalid_usage_events"] += 1
                    _add_error(
                        result,
                        f"{rel}: 第 {lineno} 行 data.usage 不是对象",
                        max_errors,
                    )
                    continue
                counts, problems = _parse_usage(usage)
                if counts is None:
                    scope["invalid_usage_events"] += 1
                    _add_error(
                        result,
                        f"{rel}: 第 {lineno} 行 usage 无效（" + "、".join(problems) + "）",
                        max_errors,
                    )
                    continue
                event_dt = parse_event_time(event.get("time"))
                if (
                    event_dt is not None
                    and since_dt is not None
                    and event_dt < since_dt
                ):
                    scope["filtered_out_events"] += 1
                    continue
                result["events_counted"] += 1
                tokens["input"] += counts["input"]
                tokens["output"] += counts["output"]
                tokens["cache_read"] += counts["cache_read"]
                tokens["cache_write"] += counts["cache_write"]
                if event_dt is None:
                    scope["undated_events_counted"] += 1
                else:
                    if first_dt is None or event_dt < first_dt:
                        first_dt = event_dt
                    if last_dt is None or event_dt > last_dt:
                        last_dt = event_dt
        except Exception as exc:  # noqa: BLE001 - 读取中途失败也不让整次审计崩溃
            file_ok = False
            _add_error(
                result, f"{rel}: 读取日志时出错（{type(exc).__name__}）", max_errors
            )
            scope["files_failed"] += 1
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
        if file_ok:
            scope["files_read"] += 1

    scope["events_counted"] = result["events_counted"]
    tokens["total"] = (
        tokens["input"] + tokens["output"] + tokens["cache_read"] + tokens["cache_write"]
    )
    result["first_event_at"] = to_iso(first_dt) if first_dt is not None else None
    result["last_event_at"] = to_iso(last_dt) if last_dt is not None else None
    result["available"] = True
    scope["incomplete"] = result["incomplete"]
    result["reason"] = _compose_reason(result)
    return result


def _scope_label(result: dict[str, Any]) -> str:
    scope = result.get("scope") if isinstance(result.get("scope"), dict) else {}
    since = result.get("since") or scope.get("since")
    since_origin = result.get("since_origin") or scope.get("since_origin")
    if since and since_origin == "world-created":
        return f"自世界创建以来（since {since}）"
    if since:
        return f"按 since={since} 过滤"
    return "全部可读会话（非仅某一轮）"


def render_usage_lines(
    result: dict[str, Any], *, include_errors: bool = True
) -> list[str]:
    """把 usage 结果渲染为中文条目（用于 CLI、报告、STATE 与 status）。"""
    result = result if isinstance(result, dict) else {}
    scope = result.get("scope") if isinstance(result.get("scope"), dict) else {}
    tokens = result.get("tokens") if isinstance(result.get("tokens"), dict) else {}
    available = bool(result.get("available"))
    incomplete = bool(result.get("incomplete"))
    sessions_dir = result.get("sessions_dir") or "未确定"
    lines: list[str] = [
        f"- 范围：{_scope_label(result)}；会话目录 {sessions_dir}；"
        f"会话文件 {result.get('session_files', 0)} 个"
        f"（已读 {scope.get('files_read', 0)}，失败 {scope.get('files_failed', 0)}；"
        f"plain {scope.get('plain_files', 0)}，zstd {scope.get('zstd_files', 0)}）；"
        f"事件计入 {result.get('events_counted', 0)} 条"
    ]
    if available:
        lines.append(
            "- 状态：可用（只读 DSH 会话日志；仅提取 usage 数值与最小元数据，不读取/输出消息正文）"
        )
        lines.append(
            "- Token：输入 {input}；输出 {output}；缓存读取 {cache_read}；"
            "缓存写入 {cache_write}；合计 {total}（四项之和；不采用 totalTokens 重复累加）".format(
                input=tokens.get("input", 0),
                output=tokens.get("output", 0),
                cache_read=tokens.get("cache_read", 0),
                cache_write=tokens.get("cache_write", 0),
                total=tokens.get("total", 0),
            )
        )
    else:
        lines.append(f"- 状态：不可用（{result.get('reason') or '原因未知'}）")
        lines.append(
            "- Token：本次未测得（JSON 中 tokens 为 0 仅表示未采集，绝不代表真实消耗为 0）"
        )
    lines.append(
        f"- 去重与过滤：同文件按 id→seq→行号去重，跳过重复 "
        f"{scope.get('duplicate_events_skipped', 0)} 条；非法 usage "
        f"{scope.get('invalid_usage_events', 0)} 条；早于 since 被过滤 "
        f"{scope.get('filtered_out_events', 0)} 条；时间未知但计入 "
        f"{scope.get('undated_events_counted', 0)} 条；错误 "
        f"{scope.get('error_count', 0)} 条"
    )
    first = result.get("first_event_at") or "未知"
    last = result.get("last_event_at") or "未知"
    lines.append(f"- 事件时间范围（UTC，仅可解析时间的事件）：最早 {first}；最晚 {last}")
    if not available:
        lines.append("- 完整性：不可用（未完成审计）")
    elif incomplete:
        lines.append("- 完整性：不完整（部分日志或事件无法读取/解析，详见 errors）")
    else:
        lines.append("- 完整性：完整（发现的可读日志已全部读取，未发现解析错误）")
    lines.append("- 说明：尚未接入计费单价，无法换算货币成本；Token 用量不等于货币成本。")
    if include_errors and result.get("errors"):
        errors = [str(item) for item in result.get("errors", [])]
        for message in errors[:5]:
            lines.append(f"  - 错误：{message}")
        if len(errors) > 5:
            lines.append(f"  - ……另有 {len(errors) - 5} 条错误未展开")
        if scope.get("errors_truncated"):
            lines.append(
                f"  - 错误总数 {scope.get('error_count', 0)}（errors 列表已截断）"
            )
    return lines


def usage_journal_summary(result: dict[str, Any]) -> str:
    """为 journal 生成简短中文摘要（不含正文，不含金额）。"""
    scope_label = _scope_label(result)
    if result.get("available"):
        tokens = result.get("tokens") or {}
        return (
            f"Token 用量审计（{scope_label}）：合计 {tokens.get('total', 0)}"
            f"（输入 {tokens.get('input', 0)}、输出 {tokens.get('output', 0)}、"
            f"缓存读取 {tokens.get('cache_read', 0)}、缓存写入 {tokens.get('cache_write', 0)}），"
            f"事件 {result.get('events_counted', 0)}，会话文件 {result.get('session_files', 0)} 个"
            + ("，不完整" if result.get("incomplete") else "")
        )
    return f"Token 用量审计（{scope_label}）：不可用（{result.get('reason') or '原因未知'}）"
