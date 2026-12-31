"""DSH Token 用量审计测试：纯合成日志、临时目录隔离、隐私哨兵与世界口径集成。

所有测试只读取临时目录中的合成日志；公共工具把 DSH_HOME 指向不存在的临时路径，
绝不会读取真实 ~/.dsh 私密内容。
"""

from __future__ import annotations

import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from mw_test_utils import (
    TempWorldTestCase,
    append_jsonl,
    load_state,
    parse_json,
    run_cli,
    save_state,
    write_text,
)

from magic_world import state_view, tick, usage
from magic_world.errors import ValidationError
from magic_world.storage import read_jsonl_records
from magic_world.validate import validate_world

SECRET = "SECRET_BODY_DO_NOT_LEAK_7f3a"
DEFAULT_USAGE = {
    "inputTokens": 100,
    "outputTokens": 50,
    "cacheReadTokens": 20,
    "cacheWriteTokens": 10,
}
NESTED_USAGE = {
    "inputTokens": 999999,
    "outputTokens": 999999,
    "cacheReadTokens": 999999,
    "cacheWriteTokens": 999999,
    "totalTokens": 999999,
}
ZERO_TOKENS = {
    "input": 0,
    "output": 0,
    "cache_read": 0,
    "cache_write": 0,
    "total": 0,
}


def tokens_of(
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read: int = 0,
    cache_write: int = 0,
) -> dict[str, int]:
    return {
        "input": input_tokens,
        "output": output_tokens,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "total": input_tokens + output_tokens + cache_read + cache_write,
    }


def epoch_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def assistant_event(
    event_id: str | None = None,
    *,
    usage: object = DEFAULT_USAGE,
    seq: object = None,
    time_value: object = None,
    body: str = SECRET,
    include_usage: bool = True,
    nested: bool = True,
) -> dict:
    """合成顶层 assistant/message 事件；正文/工具参数/prompt 全部放入隐私哨兵。"""
    data: dict = {
        "message": {
            "role": "assistant",
            "content": [{"type": "text", "text": body}],
        },
        "tool": {"name": "synthetic_tool", "arguments": {"secret": body}},
        "prompt": body,
    }
    if include_usage:
        data["usage"] = usage
    if nested:
        data["stream"] = [
            {
                "type": "chunk",
                "chunk": {"usage": dict(NESTED_USAGE), "text": body},
            }
        ]
    event: dict = {"type": "assistant/message", "data": data}
    if event_id is not None:
        event["id"] = event_id
    if seq is not None:
        event["seq"] = seq
    if time_value is not None:
        event["time"] = time_value
    return event


def other_event(
    event_type: str,
    *,
    usage_values: object = None,
    body: str = SECRET,
    time_value: object = None,
) -> dict:
    data: dict = {"body": body, "prompt": body, "text": body}
    if usage_values is not None:
        data["usage"] = usage_values
    event: dict = {"type": event_type, "data": data}
    if time_value is not None:
        event["time"] = time_value
    return event


def write_events(path: Path, items: list) -> None:
    """把 dict 事件或原始字符串逐行写入（原始字符串用于合成坏行）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for item in items:
            if isinstance(item, str):
                handle.write(item + "\n")
            else:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")


def assert_no_secret(testcase: unittest.TestCase, payload: object) -> None:
    if isinstance(payload, str):
        text = payload
    else:
        text = json.dumps(payload, ensure_ascii=False, default=str)
    testcase.assertNotIn(SECRET, text)


class UsagePathAndTimeTests(unittest.TestCase):
    """路径推导、目录解析与时间解析的纯函数测试（不读取真实日志）。"""

    def test_slugify_workspace_path_examples(self) -> None:
        self.assertEqual(
            usage.slugify_workspace_path("D:\\Demo\\Agent World"),
            "--D-Demo-Agent-World--",
        )
        self.assertEqual(
            usage.slugify_workspace_path("D:/Demo/Agent World"),
            "--D-Demo-Agent-World--",
        )
        self.assertEqual(
            usage.slugify_workspace_path(
                "C:\\Users\\example\\Documents\\agent-workspace\\default workspace"
            ),
            "--C-Users-example-Documents-agent-workspace-default-workspace--",
        )
        self.assertEqual(usage.slugify_workspace_path("D:\\3D"), "--D-3D--")
        self.assertEqual(usage.slugify_workspace_path("///"), "")
        self.assertEqual(usage.slugify_workspace_path(""), "")

    def test_resolve_sessions_dir_uses_dsh_home_and_workspace_slug(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="mw-usage-path-") as tmp:
            base = Path(tmp)
            world_home = base / "My World"
            dsh_home = base / "custom-dsh"
            info = usage.resolve_sessions_dir(world_home, dsh_home=dsh_home)
            expected_name = usage.workspace_session_dirname(world_home)
            self.assertTrue(expected_name.startswith("--") and expected_name.endswith("--"))
            self.assertEqual(
                info["sessions_dir"],
                str((dsh_home / "sessions" / expected_name).resolve()),
            )
            self.assertEqual(info["workspace_home"], str(world_home.resolve()))
            self.assertEqual(info["workspace_session_name"], expected_name)
            self.assertEqual(info["error"], "")

    def test_resolve_sessions_dir_override_and_default_env(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="mw-usage-path2-") as tmp:
            base = Path(tmp)
            explicit = base / "explicit-logs"
            info = usage.resolve_sessions_dir(None, sessions_dir=explicit)
            self.assertEqual(info["sessions_dir"], str(explicit.resolve()))
            self.assertEqual(info["error"], "")
            with mock.patch.dict(os.environ, {"DSH_HOME": str(base / "env-dsh")}):
                self.assertEqual(usage.default_dsh_home(), base / "env-dsh")
                info2 = usage.resolve_sessions_dir(base / "some-world")
                self.assertIn(str((base / "env-dsh").resolve()), info2["sessions_dir"])
            env_without = {
                k: v for k, v in os.environ.items() if k != "DSH_HOME"
            }
            with mock.patch.dict(os.environ, env_without, clear=True):
                self.assertEqual(usage.default_dsh_home(), Path.home() / ".dsh")

    def test_missing_home_or_slug_is_explicitly_unresolvable(self) -> None:
        info = usage.resolve_sessions_dir(None)
        self.assertIsNone(info["sessions_dir"])
        self.assertIn("无法确定", info["error"])
        result = usage.collect_usage(None)
        self.assertFalse(result["available"])
        self.assertIn("无法确定", result["reason"])
        self.assertEqual(result["tokens"], ZERO_TOKENS)
        self.assertTrue(result["incomplete"])
        self.assertTrue(result["scope"]["incomplete"])

    def test_world_created_since(self) -> None:
        self.assertEqual(
            usage.world_created_since({"meta": {"created_at": "2026-12-01T00:00:00Z"}}),
            "2026-12-01T00:00:00Z",
        )
        self.assertIsNone(usage.world_created_since({"meta": {"created_at": "bad"}}))
        self.assertIsNone(usage.world_created_since({"meta": {}}))
        self.assertIsNone(usage.world_created_since(None))
        self.assertIsNone(usage.world_created_since([]))

    def test_parse_event_time_formats_and_robustness(self) -> None:
        target = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(usage.parse_event_time("2026-12-30T12:00:00Z"), target)
        self.assertEqual(usage.parse_event_time("2026-12-30T20:00:00+08:00"), target)
        self.assertEqual(usage.parse_event_time("2026-12-30T12:00:00"), target)
        self.assertEqual(usage.parse_event_time(epoch_ms(target)), target)
        self.assertEqual(usage.parse_event_time(int(target.timestamp())), target)
        self.assertEqual(usage.parse_event_time(str(epoch_ms(target))), target)
        self.assertEqual(
            usage.parse_event_time(int(target.timestamp() * 1_000_000)), target
        )
        for bad in (
            None,
            True,
            False,
            "not-a-date",
            "",
            [],
            {},
            float("nan"),
            float("inf"),
            1e30,
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(usage.parse_event_time(bad))

    def test_normalize_since_accepts_iso_numeric_and_datetime(self) -> None:
        dt = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
        parsed, iso = usage.normalize_since("2026-12-30T20:00:00+08:00")
        self.assertEqual(parsed, dt)
        self.assertEqual(iso, "2026-12-30T12:00:00Z")
        parsed2, iso2 = usage.normalize_since(epoch_ms(dt))
        self.assertEqual(parsed2, dt)
        self.assertEqual(iso2, "2026-12-30T12:00:00Z")
        self.assertEqual(usage.normalize_since(None), (None, None))
        self.assertEqual(usage.normalize_since(dt), (dt, "2026-12-30T12:00:00Z"))
        for bad in ("", "not-a-date", True, float("nan"), [], "2026-13-40T99:99:99Z"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    usage.normalize_since(bad)

    def test_since_origin_and_max_errors_validation(self) -> None:
        with self.assertRaises(ValidationError):
            usage.collect_usage(
                "D:\\Demo\\Agent World",
                sessions_dir="nonexistent",
                since="2026-12-30T00:00:00Z",
                since_origin="bogus",
            )
        for bad in (-1, True, "3", 1.5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    usage.collect_usage(
                        "D:\\Demo\\Agent World",
                        sessions_dir="nonexistent",
                        max_errors=bad,
                    )


class UsageReadingTests(TempWorldTestCase):
    """合成未压缩 JSONL 的读取、去重、容错、since、隐私与不可用行为。"""

    initialize = False

    def setUp(self) -> None:
        super().setUp()
        self.sessions = self.base / "sessions"
        self.world_home = self.base / "world-home"

    def test_counts_only_top_level_assistant_usage_and_ignores_stream_chunks(self) -> None:
        file_a = self.sessions / "s-a" / "one.jsonl"
        file_b = self.sessions / "s-b" / "two.jsonl"
        write_events(
            file_a,
            [
                other_event(
                    "user/message",
                    usage_values={**NESTED_USAGE},
                    time_value="2026-12-30T09:30:00Z",
                ),
                assistant_event(
                    "a1",
                    usage={
                        "inputTokens": 100,
                        "outputTokens": 50,
                        "cacheReadTokens": 20,
                        "cacheWriteTokens": 10,
                        "totalTokens": 999999,
                    },
                    time_value="2026-12-30T10:00:00Z",
                ),
                assistant_event(
                    "a2",
                    usage={"inputTokens": 10, "outputTokens": 5},
                    time_value=epoch_ms(datetime(2026, 12, 30, 11, 0, tzinfo=timezone.utc)),
                ),
                assistant_event("a3", include_usage=False, time_value="2026-12-30T10:30:00Z"),
                other_event(
                    "assistant/message/chunk",
                    usage_values={**NESTED_USAGE},
                    time_value="2026-12-30T10:40:00Z",
                ),
                assistant_event(
                    "a5",
                    usage={"inputTokens": 1, "outputTokens": 1},
                    time_value="2026-12-30T09:00:00Z",
                ),
            ],
        )
        write_events(
            file_b,
            [
                assistant_event(
                    "b1",
                    usage={
                        "inputTokens": 7,
                        "outputTokens": 3,
                        "cacheReadTokens": 2,
                        "cacheWriteTokens": 1,
                    },
                    time_value="2026-12-30T12:00:00Z",
                )
            ],
        )
        before_a = file_a.read_bytes()
        before_b = file_b.read_bytes()

        result = usage.collect_usage(self.world_home, sessions_dir=self.sessions)

        self.assertTrue(result["available"])
        self.assertFalse(result["incomplete"])
        self.assertEqual(result["reason"], "")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["session_files"], 2)
        self.assertEqual(result["events_counted"], 4)
        # 100+10+1+7 / 50+5+1+3 / 20+2 / 10+1；stream chunk 与 totalTokens 的 999999 绝不参与
        self.assertEqual(result["tokens"], tokens_of(118, 59, 22, 11))
        self.assertEqual(result["tokens"]["total"], 210)
        self.assertEqual(result["first_event_at"], "2026-12-30T09:00:00Z")
        self.assertEqual(result["last_event_at"], "2026-12-30T12:00:00Z")
        scope = result["scope"]
        self.assertEqual(scope["sessions_dir"], str(self.sessions.resolve()))
        self.assertEqual(scope["session_files"], 2)
        self.assertEqual(scope["plain_files"], 2)
        self.assertEqual(scope["zstd_files"], 0)
        self.assertEqual(scope["files_read"], 2)
        self.assertEqual(scope["files_failed"], 0)
        self.assertEqual(scope["events_counted"], 4)
        self.assertEqual(scope["duplicate_events_skipped"], 0)
        self.assertEqual(scope["invalid_usage_events"], 0)
        self.assertEqual(scope["filtered_out_events"], 0)
        self.assertEqual(scope["undated_events_counted"], 0)
        self.assertEqual(scope["error_count"], 0)
        self.assertFalse(scope["incomplete"])
        self.assertIn("全部可读日志", scope["coverage"])
        self.assertIsNone(result["since"])
        self.assertIsNone(result["since_origin"])
        # 只读：不改动会话文件
        self.assertEqual(file_a.read_bytes(), before_a)
        self.assertEqual(file_b.read_bytes(), before_b)
        assert_no_secret(self, result)

    def test_dedupes_by_id_then_seq_then_line_within_file_only(self) -> None:
        file_a = self.sessions / "s-a" / "dedupe.jsonl"
        file_b = self.sessions / "s-b" / "other.jsonl"
        write_events(
            file_a,
            [
                assistant_event("dup", usage={"inputTokens": 100, "outputTokens": 1}, time_value="2026-12-30T10:00:01Z", nested=False),
                assistant_event("dup", usage={"inputTokens": 500, "outputTokens": 5}, time_value="2026-12-30T10:00:02Z", nested=False),
                assistant_event(seq=7, usage={"inputTokens": 20, "outputTokens": 2}, time_value="2026-12-30T10:00:03Z", nested=False),
                assistant_event(seq=7, usage={"inputTokens": 70, "outputTokens": 7}, time_value="2026-12-30T10:00:04Z", nested=False),
                assistant_event(usage={"inputTokens": 3, "outputTokens": 3}, nested=False),
                assistant_event(usage={"inputTokens": 4, "outputTokens": 4}, nested=False),
            ],
        )
        write_events(
            file_b,
            [
                assistant_event("dup", usage={"inputTokens": 9, "outputTokens": 9}, time_value="2026-12-30T10:00:05Z", nested=False),
                assistant_event(seq=7, usage={"inputTokens": 8, "outputTokens": 8}, time_value="2026-12-30T10:00:06Z", nested=False),
            ],
        )
        result = usage.collect_usage(self.world_home, sessions_dir=self.sessions)
        self.assertTrue(result["available"])
        self.assertFalse(result["incomplete"])
        self.assertEqual(result["events_counted"], 6)
        self.assertEqual(result["tokens"], tokens_of(100 + 20 + 3 + 4 + 9 + 8, 1 + 2 + 3 + 4 + 9 + 8, 0, 0))
        self.assertEqual(result["tokens"]["total"], 171)
        self.assertEqual(result["scope"]["duplicate_events_skipped"], 2)
        self.assertEqual(result["scope"]["files_read"], 2)
        self.assertEqual(result["errors"], [])

    def test_bad_lines_invalid_usage_and_corrupt_zstd_are_incomplete_not_fatal(self) -> None:
        file_a = self.sessions / "s-a" / "bad.jsonl"
        write_events(
            file_a,
            [
                assistant_event(
                    "ok1",
                    usage={"inputTokens": 10, "outputTokens": 1},
                    time_value="2026-12-30T09:00:00Z",
                    nested=False,
                ),
                "this is not json " + SECRET,
                "[1, 2, 3]",
                assistant_event("bad1", usage=[], time_value="2026-12-30T09:10:00Z", nested=False),
                assistant_event(
                    "bad2",
                    usage={"inputTokens": SECRET, "outputTokens": 5},
                    time_value="2026-12-30T09:20:00Z",
                    nested=False,
                ),
                assistant_event(
                    "bad3",
                    usage={"outputTokens": -3},
                    time_value="2026-12-30T09:30:00Z",
                    nested=False,
                ),
                assistant_event(
                    "ok2",
                    usage={"outputTokens": 2},
                    time_value="2026-12-30T10:00:00Z",
                    nested=False,
                ),
            ],
        )
        result = usage.collect_usage(self.world_home, sessions_dir=self.sessions)
        self.assertTrue(result["available"])
        self.assertTrue(result["incomplete"])
        self.assertTrue(result["scope"]["incomplete"])
        self.assertEqual(result["events_counted"], 2)
        self.assertEqual(result["tokens"], tokens_of(10, 3, 0, 0))
        self.assertEqual(result["scope"]["invalid_usage_events"], 3)
        self.assertEqual(result["scope"]["error_count"], 5)
        self.assertEqual(result["scope"]["files_read"], 1)
        self.assertEqual(result["scope"]["files_failed"], 0)
        self.assertEqual(len(result["errors"]), 5)
        joined = "\n".join(result["errors"])
        self.assertIn("第 2 行不是有效 JSON", joined)
        self.assertIn("第 3 行不是 JSON 对象", joined)
        self.assertIn("data.usage 不是对象", joined)
        self.assertIn("usage.inputTokens 不是非负整数", joined)
        self.assertIn("usage.outputTokens 不是非负整数", joined)
        self.assertIn("部分日志或事件无法解析", result["reason"])
        self.assertIn("不完整", result["reason"])
        assert_no_secret(self, result)
        self.assertNotIn(SECRET, joined)

        capped = usage.collect_usage(
            self.world_home, sessions_dir=self.sessions, max_errors=2
        )
        self.assertEqual(len(capped["errors"]), 2)
        self.assertEqual(capped["scope"]["error_count"], 5)
        self.assertTrue(capped["scope"]["errors_truncated"])
        self.assertTrue(capped["incomplete"])

        if usage.zstd_available():
            broken = self.sessions / "s-a" / "broken.jsonl.zstd"
            broken.write_bytes(b"this is not a zstd stream")
            with_corrupt = usage.collect_usage(self.world_home, sessions_dir=self.sessions)
            self.assertTrue(with_corrupt["available"])
            self.assertTrue(with_corrupt["incomplete"])
            self.assertEqual(with_corrupt["session_files"], 2)
            self.assertEqual(with_corrupt["scope"]["zstd_files"], 1)
            self.assertEqual(with_corrupt["scope"]["files_read"], 1)
            self.assertEqual(with_corrupt["scope"]["files_failed"], 1)
            self.assertEqual(with_corrupt["events_counted"], 2)
            self.assertEqual(with_corrupt["tokens"], tokens_of(10, 3, 0, 0))
            self.assertEqual(with_corrupt["scope"]["error_count"], 6)
            self.assertIn("broken.jsonl.zstd", "\n".join(with_corrupt["errors"]))
            assert_no_secret(self, with_corrupt)

    def test_empty_missing_and_unrelated_directories(self) -> None:
        dsh_home = self.base / "dsh-home"
        world_home = self.base / "proj-world"
        world_home.mkdir()
        expected = dsh_home / "sessions" / usage.workspace_session_dirname(world_home)
        sibling = (
            dsh_home
            / "sessions"
            / "--Some-Other-Project--"
            / "sess"
            / "x.jsonl"
        )
        write_events(
            sibling,
            [assistant_event("other", usage={"inputTokens": 777777, "outputTokens": 1}, time_value="2026-12-30T10:00:00Z", nested=False)],
        )

        missing = usage.collect_usage(world_home, dsh_home=dsh_home)
        self.assertFalse(missing["available"])
        self.assertTrue(missing["incomplete"])
        self.assertEqual(missing["events_counted"], 0)
        self.assertEqual(missing["tokens"], ZERO_TOKENS)
        self.assertEqual(missing["session_files"], 0)
        self.assertEqual(missing["errors"], [])
        self.assertIn("不存在", missing["reason"])
        self.assertIn("不会扫描其他项目", missing["reason"])
        self.assertEqual(missing["sessions_dir"], str(expected.resolve()))
        self.assertNotIn("777777", json.dumps(missing))

        expected.mkdir(parents=True)
        empty = usage.collect_usage(world_home, dsh_home=dsh_home)
        self.assertTrue(empty["available"])
        self.assertFalse(empty["incomplete"])
        self.assertEqual(empty["reason"], "")
        self.assertEqual(empty["session_files"], 0)
        self.assertEqual(empty["events_counted"], 0)
        self.assertEqual(empty["tokens"], ZERO_TOKENS)
        self.assertEqual(empty["errors"], [])
        self.assertIsNone(empty["first_event_at"])
        self.assertIsNone(empty["last_event_at"])
        self.assertEqual(empty["scope"]["files_read"], 0)
        self.assertEqual(empty["sessions_dir"], str(expected.resolve()))

        not_a_dir = self.base / "a-file.txt"
        not_a_dir.write_text("x", encoding="utf-8")
        as_file = usage.collect_usage(world_home, sessions_dir=not_a_dir)
        self.assertFalse(as_file["available"])
        self.assertIn("不是目录", as_file["reason"])
        self.assertEqual(as_file["tokens"], ZERO_TOKENS)

    def test_missing_zstd_decoder_reports_unavailable_and_plain_jsonl_still_works(self) -> None:
        plain_dir = self.sessions / "plain-only"
        write_events(
            plain_dir / "s" / "log.jsonl",
            [assistant_event("p1", usage={"inputTokens": 5, "outputTokens": 6}, time_value="2026-12-30T10:00:00Z", nested=False)],
        )
        mixed_dir = self.sessions / "mixed"
        write_events(
            mixed_dir / "s" / "good.jsonl",
            [assistant_event("m1", usage={"inputTokens": 5, "outputTokens": 6}, time_value="2026-12-30T10:00:00Z", nested=False)],
        )
        (mixed_dir / "s" / "fake.jsonl.zstd").write_bytes(b"not a zstd stream")

        real_module = usage._ZSTD_MODULE
        with mock.patch.object(usage, "_ZSTD_MODULE", None):
            self.assertFalse(usage.zstd_available())
            plain = usage.collect_usage(self.world_home, sessions_dir=plain_dir)
            self.assertTrue(plain["available"])
            self.assertFalse(plain["incomplete"])
            self.assertFalse(plain["zstd_available"])
            self.assertEqual(plain["tokens"], tokens_of(5, 6, 0, 0))
            self.assertEqual(plain["events_counted"], 1)

            mixed = usage.collect_usage(self.world_home, sessions_dir=mixed_dir)
            self.assertFalse(mixed["available"])
            self.assertTrue(mixed["incomplete"])
            self.assertTrue(mixed["scope"]["incomplete"])
            self.assertFalse(mixed["zstd_available"])
            self.assertEqual(mixed["tokens"], ZERO_TOKENS)
            self.assertEqual(mixed["events_counted"], 0)
            self.assertEqual(mixed["session_files"], 2)
            self.assertEqual(mixed["scope"]["files_read"], 0)
            self.assertEqual(mixed["scope"]["files_failed"], 2)
            self.assertIn("compression.zstd", mixed["reason"])
            self.assertIn("Python 3.14", mixed["reason"])
            self.assertIn("不可用", mixed["reason"])
            self.assertTrue(mixed["errors"])
            self.assertIn("zstd", "\n".join(mixed["errors"]))

        self.assertIs(usage._ZSTD_MODULE, real_module)
        if usage.zstd_available():
            decoded = usage.collect_usage(self.world_home, sessions_dir=mixed_dir)
            self.assertTrue(decoded["available"])
            self.assertTrue(decoded["incomplete"])
            self.assertEqual(decoded["events_counted"], 1)
            self.assertEqual(decoded["tokens"], tokens_of(5, 6, 0, 0))
            self.assertEqual(decoded["scope"]["files_read"], 1)
            self.assertEqual(decoded["scope"]["files_failed"], 1)
            self.assertEqual(decoded["scope"]["error_count"], 1)
            self.assertIn("fake.jsonl.zstd", "\n".join(decoded["errors"]))

    @unittest.skipUnless(usage.zstd_available(), "当前 Python 无标准库 compression.zstd（需要 3.14+）")
    def test_zstd_session_files_are_read_and_not_modified(self) -> None:
        from compression import zstd

        zstd_file = self.sessions / "zstd-case" / "sess-1" / "log.jsonl.zstd"
        zstd_file.parent.mkdir(parents=True)
        payload = [
            assistant_event(
                "c1",
                usage={
                    "inputTokens": 11,
                    "outputTokens": 22,
                    "cacheReadTokens": 33,
                    "cacheWriteTokens": 44,
                },
                time_value="2026-12-30T08:00:00Z",
            ),
            assistant_event(
                "c2",
                usage={"inputTokens": 1, "outputTokens": 2},
                time_value="2026-12-30T09:00:00Z",
            ),
        ]
        with zstd.open(zstd_file, "wt", encoding="utf-8") as handle:
            for event in payload:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        plain_file = self.sessions / "zstd-case" / "sess-2" / "plain.jsonl"
        write_events(
            plain_file,
            [assistant_event("p1", usage={"inputTokens": 3, "outputTokens": 4}, time_value="2026-12-30T10:00:00Z", nested=False)],
        )
        before_zstd = zstd_file.read_bytes()
        before_plain = plain_file.read_bytes()
        result = usage.collect_usage(self.world_home, sessions_dir=self.sessions)
        self.assertTrue(result["available"])
        self.assertFalse(result["incomplete"])
        self.assertTrue(result["zstd_available"])
        self.assertEqual(result["scope"]["zstd_files"], 1)
        self.assertEqual(result["scope"]["plain_files"], 1)
        self.assertEqual(result["scope"]["files_read"], 2)
        self.assertEqual(result["events_counted"], 3)
        self.assertEqual(result["tokens"], tokens_of(15, 28, 33, 44))
        self.assertEqual(result["first_event_at"], "2026-12-30T08:00:00Z")
        self.assertEqual(result["last_event_at"], "2026-12-30T10:00:00Z")
        self.assertEqual(zstd_file.read_bytes(), before_zstd)
        self.assertEqual(plain_file.read_bytes(), before_plain)
        assert_no_secret(self, result)

    def test_since_filter_timezones_and_undated_events(self) -> None:
        log = self.sessions / "since-case" / "s" / "log.jsonl"
        write_events(
            log,
            [
                assistant_event("old", usage={"inputTokens": 1000, "outputTokens": 0}, time_value="2026-12-30T09:59:59Z", nested=False),
                assistant_event("boundary", usage={"inputTokens": 10, "outputTokens": 1}, time_value="2026-12-30T10:00:00Z", nested=False),
                assistant_event(
                    "later_ms",
                    usage={"inputTokens": 20, "outputTokens": 2},
                    time_value=epoch_ms(datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)),
                    nested=False,
                ),
                assistant_event("later_offset", usage={"inputTokens": 30, "outputTokens": 3}, time_value="2026-12-30T21:00:00+08:00", nested=False),
                assistant_event("undated", usage={"inputTokens": 40, "outputTokens": 4}, nested=False),
                assistant_event("badtime", usage={"inputTokens": 50, "outputTokens": 5}, time_value="not-a-date", nested=False),
            ],
        )
        everything = usage.collect_usage(self.world_home, sessions_dir=self.sessions)
        self.assertEqual(everything["events_counted"], 6)
        self.assertEqual(everything["tokens"], tokens_of(1150, 15, 0, 0))
        self.assertEqual(everything["first_event_at"], "2026-12-30T09:59:59Z")
        self.assertEqual(everything["last_event_at"], "2026-12-30T13:00:00Z")
        self.assertEqual(everything["scope"]["undated_events_counted"], 2)
        self.assertEqual(everything["scope"]["filtered_out_events"], 0)
        self.assertIsNone(everything["since"])
        self.assertIsNone(everything["since_origin"])
        self.assertIn("时间无法解析", everything["reason"])
        self.assertNotIn("自世界创建以来", everything["reason"])

        at_ten = usage.collect_usage(
            self.world_home, sessions_dir=self.sessions, since="2026-12-30T10:00:00Z"
        )
        self.assertEqual(at_ten["events_counted"], 5)
        self.assertEqual(at_ten["tokens"], tokens_of(150, 15, 0, 0))
        self.assertEqual(at_ten["scope"]["filtered_out_events"], 1)
        self.assertEqual(at_ten["scope"]["undated_events_counted"], 2)
        self.assertEqual(at_ten["first_event_at"], "2026-12-30T10:00:00Z")
        self.assertEqual(at_ten["last_event_at"], "2026-12-30T13:00:00Z")
        self.assertEqual(at_ten["since"], "2026-12-30T10:00:00Z")
        self.assertEqual(at_ten["since_origin"], "explicit")
        self.assertEqual(at_ten["scope"]["since"], "2026-12-30T10:00:00Z")
        self.assertEqual(at_ten["scope"]["since_origin"], "explicit")
        self.assertIn("已按 since=2026-12-30T10:00:00Z 过滤", at_ten["reason"])
        self.assertNotIn("自世界创建以来", at_ten["reason"])

        world_view = usage.collect_usage(
            self.world_home,
            sessions_dir=self.sessions,
            since=datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
            since_origin="world-created",
        )
        self.assertEqual(world_view["events_counted"], 4)
        self.assertEqual(world_view["tokens"], tokens_of(140, 14, 0, 0))
        self.assertEqual(world_view["scope"]["filtered_out_events"], 2)
        self.assertEqual(world_view["scope"]["undated_events_counted"], 2)
        self.assertEqual(world_view["since"], "2026-12-30T12:00:00Z")
        self.assertEqual(world_view["since_origin"], "world-created")
        self.assertEqual(world_view["first_event_at"], "2026-12-30T12:00:00Z")
        self.assertEqual(world_view["last_event_at"], "2026-12-30T13:00:00Z")
        self.assertIn("自世界创建以来（since 2026-12-30T12:00:00Z）", world_view["reason"])
        self.assertIn("自世界创建以来（since 2026-12-30T12:00:00Z）", world_view["scope"]["coverage"])

        future = usage.collect_usage(
            self.world_home, sessions_dir=self.sessions, since="2027-01-01T00:00:00Z"
        )
        self.assertEqual(future["events_counted"], 2)  # 仅两个时间无法解析的事件仍计入总量
        self.assertEqual(future["tokens"], tokens_of(90, 9, 0, 0))
        self.assertEqual(future["scope"]["filtered_out_events"], 4)
        self.assertIsNone(future["first_event_at"])
        self.assertIsNone(future["last_event_at"])

        numeric = usage.collect_usage(
            self.world_home,
            sessions_dir=self.sessions,
            since=epoch_ms(datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)),
        )
        self.assertEqual(numeric["since"], "2026-12-30T12:00:00Z")
        self.assertEqual(numeric["events_counted"], 4)
        self.assertEqual(numeric["tokens"], tokens_of(140, 14, 0, 0))
        self.assertEqual(numeric["since_origin"], "explicit")

        with self.assertRaises(ValidationError):
            usage.collect_usage(self.world_home, sessions_dir=self.sessions, since="nope")

    def test_privacy_sentinel_never_appears_in_result_or_errors(self) -> None:
        log = self.sessions / "privacy" / "s" / "log.jsonl"
        write_events(
            log,
            [
                assistant_event("priv-1", time_value="2026-12-30T10:00:00Z"),
                other_event("user/message", usage_values={**NESTED_USAGE}, time_value="2026-12-30T10:00:01Z"),
                assistant_event("priv-bad", usage={"inputTokens": SECRET, "outputTokens": 5}, time_value="2026-12-30T10:00:02Z", nested=False),
                '{"type": "assistant/message", "data": {"secret": "' + SECRET + '"} broken',
                assistant_event("priv-undated", usage={"inputTokens": 1, "outputTokens": 2}, time_value=SECRET, nested=False),
            ],
        )
        result = usage.collect_usage(self.world_home, sessions_dir=self.sessions)
        self.assertTrue(result["available"])
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["events_counted"], 2)
        self.assertEqual(result["tokens"], tokens_of(101, 52, 20, 10))
        self.assertTrue(result["errors"])
        raw_json = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(SECRET, raw_json)
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertNotIn(SECRET, repr(result))
        for message in result["errors"]:
            self.assertNotIn(SECRET, message)

        forbidden_keys = {"message", "content", "prompt", "tool", "arguments", "body", "text", "stream"}
        found_keys: set[str] = set()

        def walk(value: object) -> None:
            if isinstance(value, dict):
                found_keys.update(str(key) for key in value.keys())
                for nested in value.values():
                    walk(nested)
            elif isinstance(value, list):
                for nested in value:
                    walk(nested)

        walk(result)
        self.assertEqual(found_keys & forbidden_keys, set())
        lines_text = "\n".join(usage.render_usage_lines(result))
        self.assertNotIn(SECRET, lines_text)


class UsageWorldIntegrationTests(TempWorldTestCase):
    """tick / status / refresh-state / token_samples / validate 的世界创建时间口径集成。"""

    def setUp(self) -> None:
        super().setUp()
        self.dsh_home = self.base / "dsh-home"
        self.sessions_root = (
            self.dsh_home
            / "sessions"
            / usage.workspace_session_dirname(self.home)
        )
        self.env_extra = {"DSH_HOME": str(self.dsh_home)}

    def _setup_world_logs(self) -> Path:
        """把世界创建时间固定为 2026-12-01T00:00:00Z，并写入跨创建时间的合成日志。"""
        self.state["meta"]["created_at"] = "2026-12-01T00:00:00Z"
        save_state(self.world, self.state)
        log = self.sessions_root / "session-new" / "events.jsonl"
        write_events(
            log,
            [
                # 史前会话：绝不应计入世界视图
                assistant_event(
                    "old",
                    usage={
                        "inputTokens": 1000000,
                        "outputTokens": 1000000,
                        "cacheReadTokens": 0,
                        "cacheWriteTokens": 0,
                    },
                    time_value="2026-11-30T23:59:59Z",
                ),
                assistant_event(
                    "new",
                    usage={
                        "inputTokens": 100,
                        "outputTokens": 50,
                        "cacheReadTokens": 20,
                        "cacheWriteTokens": 10,
                    },
                    time_value="2026-12-01T00:00:00Z",
                ),
                assistant_event(
                    "later",
                    usage={
                        "inputTokens": 200,
                        "outputTokens": 60,
                        "cacheReadTokens": 30,
                        "cacheWriteTokens": 5,
                    },
                    time_value="2026-12-02T12:00:00Z",
                ),
                assistant_event(
                    "undated",
                    usage={
                        "inputTokens": 1,
                        "outputTokens": 2,
                        "cacheReadTokens": 3,
                        "cacheWriteTokens": 4,
                    },
                ),
            ],
        )
        return log

    def test_usage_cli_all_sessions_since_and_world_since_flags(self) -> None:
        self._setup_world_logs()
        default = run_cli("usage", "--json", home=self.home, env_extra=self.env_extra)
        self.assertEqual(default.returncode, 0, default.stderr)
        data = parse_json(default)
        self.assertTrue(data["available"])
        self.assertFalse(data["incomplete"])
        self.assertEqual(data["sessions_dir"], str(self.sessions_root.resolve()))
        self.assertEqual(data["workspace_home"], str(self.home.resolve()))
        self.assertEqual(data["workspace_session_name"], usage.workspace_session_dirname(self.home))
        self.assertEqual(data["session_files"], 1)
        self.assertEqual(data["events_counted"], 4)
        self.assertEqual(data["tokens"], tokens_of(1000301, 1000112, 53, 19))
        self.assertEqual(data["tokens"]["total"], 2000485)
        self.assertEqual(data["first_event_at"], "2026-11-30T23:59:59Z")
        self.assertEqual(data["last_event_at"], "2026-12-02T12:00:00Z")
        self.assertIsNone(data["since"])
        self.assertIsNone(data["since_origin"])
        self.assertIsNone(data["scope"]["since"])
        self.assertIn("全部可读日志", data["scope"]["coverage"])
        self.assertNotIn("自世界创建以来", data["reason"])
        self.assertEqual(data["scope"]["filtered_out_events"], 0)
        self.assertEqual(data["scope"]["undated_events_counted"], 1)
        self.assertEqual(data["errors"], [])
        assert_no_secret(self, data)
        assert_no_secret(self, default.stdout)

        world_since = run_cli(
            "usage", "--json", "--since-world-init",
            home=self.home, env_extra=self.env_extra,
        )
        self.assertEqual(world_since.returncode, 0, world_since.stderr)
        scoped = parse_json(world_since)
        self.assertEqual(scoped["events_counted"], 3)
        self.assertEqual(scoped["tokens"], tokens_of(301, 112, 53, 19))
        self.assertEqual(scoped["tokens"]["total"], 485)
        self.assertEqual(scoped["since"], "2026-12-01T00:00:00Z")
        self.assertEqual(scoped["since_origin"], "world-created")
        self.assertEqual(scoped["scope"]["since"], "2026-12-01T00:00:00Z")
        self.assertEqual(scoped["scope"]["since_origin"], "world-created")
        self.assertEqual(scoped["scope"]["filtered_out_events"], 1)
        self.assertEqual(scoped["scope"]["undated_events_counted"], 1)
        self.assertEqual(scoped["first_event_at"], "2026-12-01T00:00:00Z")
        self.assertEqual(scoped["last_event_at"], "2026-12-02T12:00:00Z")
        self.assertIn("自世界创建以来（since 2026-12-01T00:00:00Z）", scoped["reason"])
        self.assertIn("自世界创建以来（since 2026-12-01T00:00:00Z）", scoped["scope"]["coverage"])
        self.assertNotIn("1000000", json.dumps(scoped["tokens"]))
        assert_no_secret(self, scoped)

        explicit = run_cli(
            "usage", "--json", "--since", "2026-12-02T00:00:00Z",
            home=self.home, env_extra=self.env_extra,
        )
        self.assertEqual(explicit.returncode, 0, explicit.stderr)
        chosen = parse_json(explicit)
        self.assertEqual(chosen["events_counted"], 2)  # later + undated
        self.assertEqual(chosen["tokens"], tokens_of(201, 62, 33, 9))
        self.assertEqual(chosen["tokens"]["total"], 305)
        self.assertEqual(chosen["since"], "2026-12-02T00:00:00Z")
        self.assertEqual(chosen["since_origin"], "explicit")
        self.assertEqual(chosen["scope"]["filtered_out_events"], 2)
        self.assertIn("已按 since=2026-12-02T00:00:00Z 过滤", chosen["reason"])
        self.assertNotIn("自世界创建以来", chosen["reason"])

        both = run_cli(
            "usage", "--json", "--since", "2026-12-02T00:00:00Z", "--since-world-init",
            home=self.home, env_extra=self.env_extra,
        )
        self.assertEqual(both.returncode, 2)
        invalid = run_cli(
            "usage", "--json", "--since", "not-a-time", home=self.home, env_extra=self.env_extra
        )
        self.assertEqual(invalid.returncode, 1)
        self.assertIn("since 无法解析", invalid.stderr)

        human = run_cli("usage", home=self.home, env_extra=self.env_extra)
        self.assertEqual(human.returncode, 0, human.stderr)
        for needle in (
            "DSH 真实模型 Token 用量",
            "全部可读会话",
            "会话目录",
            "合计 2000485",
            "尚未接入计费单价，无法换算货币成本",
            "完整性：完整",
        ):
            self.assertIn(needle, human.stdout)
        self.assertNotIn(SECRET, human.stdout)
        human_scoped = run_cli(
            "usage", "--since-world-init", home=self.home, env_extra=self.env_extra
        )
        self.assertIn("自世界创建以来（since 2026-12-01T00:00:00Z）", human_scoped.stdout)
        self.assertIn("合计 485", human_scoped.stdout)
        self.assertNotIn("2000485", human_scoped.stdout)

        help_result = run_cli("usage", "--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        for needle in ("--sessions-dir", "--since", "--since-world-init", "--json"):
            self.assertIn(needle, help_result.stdout)
        self.assertIn("usage", run_cli("--help").stdout)

    def test_usage_cli_unavailable_is_exit_zero_and_not_measured_zero(self) -> None:
        result = run_cli(
            "usage", home=self.home, env_extra={"DSH_HOME": str(self.base / "absent-dsh-home")}
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for needle in (
            "不可用",
            "本次未测得",
            "尚未接入计费单价，无法换算货币成本",
            "绝不代表真实消耗为 0",
            "不会扫描其他项目",
        ):
            self.assertIn(needle, result.stdout)
        self.assertNotIn("合计 0", result.stdout)
        self.assertNotIn(SECRET, result.stdout)
        as_json = run_cli(
            "usage", "--json", home=self.home,
            env_extra={"DSH_HOME": str(self.base / "absent-dsh-home")},
        )
        data = parse_json(as_json)
        self.assertFalse(data["available"])
        self.assertEqual(data["tokens"], ZERO_TOKENS)
        self.assertTrue(data["incomplete"])
        self.assertTrue(data["scope"]["incomplete"])
        self.assertIn("不存在", data["reason"])
        self.assertEqual(data["events_counted"], 0)

    def test_usage_cli_uninitialized_world_and_since_world_init(self) -> None:
        uninit_world, uninit_path = self.new_world("usage-uninit-world")
        self._setup_world_logs()
        # 默认 usage 不需要世界初始化，只读即可
        default = run_cli(
            "usage", "--json", home=uninit_path, env_extra=self.env_extra
        )
        self.assertEqual(default.returncode, 0, default.stderr)
        default_data = parse_json(default)
        self.assertFalse(default_data["available"])  # 该临时世界没有对应的 DSH 目录
        self.assertIn("不会扫描其他项目", default_data["reason"])
        self.assertFalse((uninit_path / "var").exists())
        # --since-world-init 需要已初始化的世界
        failed = run_cli(
            "usage", "--json", "--since-world-init", home=uninit_path, env_extra=self.env_extra
        )
        self.assertEqual(failed.returncode, 1)
        self.assertIn("尚未初始化", failed.stderr)
        self.assertFalse((uninit_path / "var").exists())
        self.assertFalse((uninit_world.world_path).exists())

    def test_usage_cli_derives_only_workspace_directory_and_ignores_siblings(self) -> None:
        world_home = self.base / "cli-world-uninitialized"
        dsh_home = self.base / "cli-dsh-home"
        sibling = dsh_home / "sessions" / "--Some-Other-Project--" / "sess" / "x.jsonl"
        write_events(
            sibling,
            [assistant_event("other", usage={"inputTokens": 777777, "outputTokens": 1}, time_value="2026-12-30T10:00:00Z", nested=False)],
        )
        expected = dsh_home / "sessions" / usage.workspace_session_dirname(world_home)
        first = run_cli(
            "usage", "--json", home=world_home, env_extra={"DSH_HOME": str(dsh_home)}
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        data = parse_json(first)
        self.assertFalse(data["available"])
        self.assertEqual(data["events_counted"], 0)
        self.assertEqual(data["tokens"], ZERO_TOKENS)
        self.assertEqual(data["sessions_dir"], str(expected.resolve()))
        self.assertIn("不会扫描其他项目", data["reason"])
        self.assertNotIn("777777", first.stdout)

        write_events(
            expected / "s1" / "log.jsonl",
            [assistant_event("mine", usage={"inputTokens": 3, "outputTokens": 4}, time_value="2026-12-30T10:00:00Z", nested=False)],
        )
        second = run_cli(
            "usage", "--json", home=world_home, env_extra={"DSH_HOME": str(dsh_home)}
        )
        data2 = parse_json(second)
        self.assertTrue(data2["available"])
        self.assertEqual(data2["events_counted"], 1)
        self.assertEqual(data2["tokens"], tokens_of(3, 4, 0, 0))
        self.assertEqual(data2["sessions_dir"], str(expected.resolve()))
        self.assertEqual(data2["scope"]["session_files"], 1)
        self.assertNotIn("777777", second.stdout)

    def test_usage_result_contains_required_fields_and_scope(self) -> None:
        self._setup_world_logs()
        result = usage.collect_usage(
            self.home,
            dsh_home=self.dsh_home,
            since="2026-12-01T00:00:00Z",
            since_origin="world-created",
        )
        for key in (
            "available", "reason", "sessions_dir", "scope", "session_files",
            "events_counted", "tokens", "first_event_at", "last_event_at",
            "incomplete", "errors", "since", "since_origin", "collected_at",
        ):
            self.assertIn(key, result)
        for key in ("input", "output", "cache_read", "cache_write", "total"):
            self.assertIn(key, result["tokens"])
        for key in (
            "sessions_dir", "session_files", "plain_files", "zstd_files", "files_read",
            "files_failed", "events_counted", "duplicate_events_skipped",
            "invalid_usage_events", "filtered_out_events", "undated_events_counted",
            "error_count", "incomplete", "since", "since_origin", "coverage",
        ):
            self.assertIn(key, result["scope"])
        self.assertEqual(result["scope"]["sessions_dir"], result["sessions_dir"])
        self.assertEqual(result["scope"]["session_files"], result["session_files"])
        self.assertEqual(result["scope"]["events_counted"], result["events_counted"])
        self.assertEqual(result["scope"]["since"], result["since"])
        self.assertEqual(result["scope"]["since_origin"], result["since_origin"])
        self.assertEqual(result["since_origin"], "world-created")
        self.assertEqual(
            result["tokens"]["total"],
            result["tokens"]["input"]
            + result["tokens"]["output"]
            + result["tokens"]["cache_read"]
            + result["tokens"]["cache_write"],
        )
        self.assertRegex(result["collected_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_tick_uses_world_created_since_once_and_records_samples_report_state(self) -> None:
        self._setup_world_logs()
        original = usage.collect_usage
        with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}), mock.patch.object(
            usage, "collect_usage", wraps=original
        ) as spy:
            result = tick.run_tick(self.world)
            self.assertEqual(spy.call_count, 1)
        args, kwargs = spy.call_args
        self.assertEqual(Path(args[0]), self.home.resolve())
        self.assertEqual(kwargs.get("since"), "2026-12-01T00:00:00Z")
        self.assertEqual(kwargs.get("since_origin"), "world-created")
        self.assertNotIn("sessions_dir", kwargs)

        usage_result = result["usage"]
        self.assertIn("usage", result)
        self.assertEqual(result["token_samples_path"], "var/token_samples.jsonl")
        self.assertTrue(usage_result["available"])
        self.assertEqual(usage_result["events_counted"], 3)
        self.assertEqual(usage_result["tokens"], tokens_of(301, 112, 53, 19))
        self.assertEqual(usage_result["tokens"]["total"], 485)
        self.assertEqual(usage_result["since"], "2026-12-01T00:00:00Z")
        self.assertEqual(usage_result["since_origin"], "world-created")
        self.assertEqual(usage_result["scope"]["filtered_out_events"], 1)
        self.assertEqual(usage_result["scope"]["undated_events_counted"], 1)
        assert_no_secret(self, usage_result)

        samples, sample_errors = read_jsonl_records(self.world.token_samples_path)
        self.assertEqual(sample_errors, [])
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0], usage_result)
        self.assertNotIn(SECRET, self.world.token_samples_path.read_text(encoding="utf-8"))
        self.assertEqual(load_state(self.world)["meta"]["cycle"], 1)

        report_text = (self.home / result["report_path"]).read_text(encoding="utf-8")
        for needle in (
            "## 真实模型 Token 用量",
            "自世界创建以来（since 2026-12-01T00:00:00Z）",
            "合计 485",
            "尚未接入计费单价，无法换算货币成本",
            "事件计入 3 条",
            "早于 since 被过滤 1 条",
        ):
            self.assertIn(needle, report_text)
        self.assertNotIn("2000485", report_text)
        self.assertNotIn("1000000", report_text)
        self.assertNotIn(SECRET, report_text)

        self.assertFalse(self.world.state_path.exists())
        block = self.world.state_block_path.read_text(encoding="utf-8")
        for needle in (
            "### 真实模型 Token 用量",
            "自世界创建以来（since 2026-12-01T00:00:00Z）",
            "合计 485",
            "尚未接入计费单价，无法换算货币成本",
            "当前周期（cycle）：1",
        ):
            self.assertIn(needle, block)
        self.assertNotIn("2000485", block)
        self.assertNotIn(SECRET, block)

        journal, _journal_errors = read_jsonl_records(self.world.journal_path)
        event_names = [record["event"] for record in journal]
        self.assertIn("usage", event_names)
        self.assertLess(event_names.index("audit"), event_names.index("usage"))
        self.assertLess(event_names.index("usage"), event_names.index("tick"))
        usage_events = [record for record in journal if record["event"] == "usage"]
        self.assertEqual(len(usage_events), 1)
        self.assertEqual(usage_events[0]["total_tokens"], 485)
        self.assertIs(usage_events[0]["available"], True)
        self.assertEqual(usage_events[0]["since"], "2026-12-01T00:00:00Z")
        self.assertEqual(usage_events[0]["since_origin"], "world-created")
        self.assertNotIn(SECRET, json.dumps(usage_events[0], ensure_ascii=False))

        self.assertTrue(validate_world(self.world)["valid"])
        valid = run_cli("validate", "--json", home=self.home)
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertTrue(parse_json(valid)["valid"])

        # 第二轮：tick 人类可读输出包含世界口径，样本继续追加（每次追加一次采集）
        second = run_cli("tick", home=self.home, env_extra=self.env_extra)
        self.assertEqual(second.returncode, 0, second.stderr)
        for needle in (
            "真实模型 Token 用量",
            "自世界创建以来（since 2026-12-01T00:00:00Z）",
            "合计 485",
            "尚未接入计费单价，无法换算货币成本",
        ):
            self.assertIn(needle, second.stdout)
        self.assertNotIn(SECRET, second.stdout)
        samples2, errors2 = read_jsonl_records(self.world.token_samples_path)
        self.assertEqual(errors2, [])
        self.assertEqual(len(samples2), 2)
        for sample in samples2:
            self.assertTrue(sample["available"])
            self.assertEqual(sample["tokens"]["total"], 485)
            self.assertEqual(sample["since_origin"], "world-created")
        self.assertEqual(load_state(self.world)["meta"]["cycle"], 2)
        self.assertTrue(validate_world(self.world)["valid"])

    def test_tick_succeeds_when_usage_unavailable(self) -> None:
        result = tick.run_tick(self.world)  # setUp 已把 DSH_HOME 指向不存在的路径
        created_at = load_state(self.world)["meta"]["created_at"]
        usage_result = result["usage"]
        self.assertFalse(usage_result["available"])
        self.assertTrue(usage_result["incomplete"])
        self.assertEqual(usage_result["tokens"], ZERO_TOKENS)
        self.assertEqual(usage_result["events_counted"], 0)
        self.assertIn("不存在", usage_result["reason"])
        self.assertEqual(usage_result["since"], created_at)
        self.assertEqual(usage_result["since_origin"], "world-created")
        self.assertEqual(result["cycle"], 1)
        report_text = (self.home / result["report_path"]).read_text(encoding="utf-8")
        for needle in (
            "## 真实模型 Token 用量",
            "状态：不可用",
            f"自世界创建以来（since {created_at}）",
            "尚未接入计费单价，无法换算货币成本",
            "绝不代表真实消耗为 0",
        ):
            self.assertIn(needle, report_text)
        self.assertNotIn(SECRET, report_text)
        block = self.world.state_block_path.read_text(encoding="utf-8")
        for needle in ("### 真实模型 Token 用量", "不可用", f"自世界创建以来（since {created_at}）"):
            self.assertIn(needle, block)
        samples, errors = read_jsonl_records(self.world.token_samples_path)
        self.assertEqual(errors, [])
        self.assertEqual(samples, [usage_result])
        self.assertTrue(validate_world(self.world)["valid"])

    def test_status_uses_world_since_and_is_read_only(self) -> None:
        self._setup_world_logs()
        before_world = self.world.world_path.read_bytes()
        before_token_samples = self.world.token_samples_path.read_bytes()
        self.assertEqual(before_token_samples, b"")
        before_var = sorted(path.name for path in self.world.var_dir.iterdir())
        with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}):
            data = state_view.build_status(self.world, load_state(self.world))
        self.assertTrue(data["usage"]["available"])
        self.assertEqual(data["usage"]["tokens"]["total"], 485)
        self.assertEqual(data["usage"]["events_counted"], 3)
        self.assertEqual(data["usage"]["since"], "2026-12-01T00:00:00Z")
        self.assertEqual(data["usage"]["since_origin"], "world-created")
        joined_lines = "\n".join(data["usage_lines"])
        self.assertIn("自世界创建以来（since 2026-12-01T00:00:00Z）", joined_lines)
        self.assertIn("合计 485", joined_lines)
        self.assertIn("尚未接入计费单价，无法换算货币成本", joined_lines)
        self.assertNotIn("2000485", joined_lines)
        self.assertNotIn(SECRET, joined_lines)

        cli_json = run_cli("status", "--json", home=self.home, env_extra=self.env_extra)
        self.assertEqual(cli_json.returncode, 0, cli_json.stderr)
        cli_data = parse_json(cli_json)
        self.assertEqual(cli_data["usage"]["tokens"]["total"], 485)
        self.assertEqual(cli_data["usage"]["since_origin"], "world-created")
        cli_human = run_cli("status", home=self.home, env_extra=self.env_extra)
        self.assertEqual(cli_human.returncode, 0, cli_human.stderr)
        for needle in (
            "真实模型 Token 用量",
            "自世界创建以来（since 2026-12-01T00:00:00Z）",
            "合计 485",
            "尚未接入计费单价，无法换算货币成本",
        ):
            self.assertIn(needle, cli_human.stdout)
        self.assertNotIn("2000485", cli_human.stdout)
        self.assertNotIn(SECRET, cli_human.stdout)
        # status 只读：world.json、token_samples.jsonl 与 var 目录条目都不变
        self.assertEqual(self.world.world_path.read_bytes(), before_world)
        self.assertEqual(self.world.token_samples_path.read_bytes(), before_token_samples)
        self.assertEqual(sorted(path.name for path in self.world.var_dir.iterdir()), before_var)

    def test_refresh_state_reuses_provided_usage_and_live_uses_world_since(self) -> None:
        self._setup_world_logs()
        prefix = "# 手写标题\n\n受保护前缀。\n\n"
        suffix = "\n\n## 尾部\n受保护后缀。\n"
        write_text(
            self.world.state_path,
            prefix + state_view.STATE_START + "\nold\n" + state_view.STATE_END + suffix,
        )
        precomputed = usage.collect_usage(
            self.home,
            dsh_home=self.dsh_home,
            since="2026-12-01T00:00:00Z",
            since_origin="world-created",
        )
        self.assertEqual(precomputed["tokens"]["total"], 485)
        with mock.patch.object(
            usage, "collect_usage", side_effect=AssertionError("provided usage must be reused")
        ):
            provided = state_view.refresh_state(self.world, usage_result=precomputed)
        self.assertEqual(provided["usage_source"], "provided")
        self.assertEqual(provided["usage"], precomputed)
        self.assertEqual(provided["mode"], "updated")
        self.assertEqual(provided["cycle"], 0)
        text = self.world.state_path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(prefix))
        self.assertTrue(text.endswith(suffix))
        self.assertNotIn("\nold\n", text)
        for needle in (
            "### 真实模型 Token 用量",
            "自世界创建以来（since 2026-12-01T00:00:00Z）",
            "合计 485",
            "尚未接入计费单价，无法换算货币成本",
        ):
            self.assertIn(needle, text)
        self.assertNotIn("2000485", text)
        self.assertNotIn(SECRET, text)

        original = usage.collect_usage
        with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}), mock.patch.object(
            usage, "collect_usage", wraps=original
        ) as spy:
            live = state_view.refresh_state(self.world)
            self.assertEqual(spy.call_count, 1)
        _args, kwargs = spy.call_args
        self.assertEqual(kwargs.get("since"), "2026-12-01T00:00:00Z")
        self.assertEqual(kwargs.get("since_origin"), "world-created")
        self.assertEqual(live["usage_source"], "live")
        self.assertEqual(live["usage"]["tokens"]["total"], 485)
        self.assertEqual(live["usage"]["since_origin"], "world-created")
        text_live = self.world.state_path.read_text(encoding="utf-8")
        self.assertTrue(text_live.startswith(prefix))
        self.assertTrue(text_live.endswith(suffix))
        self.assertIn("自世界创建以来（since 2026-12-01T00:00:00Z）", text_live)
        self.assertIn("合计 485", text_live)
        self.assertNotIn(SECRET, text_live)

        cli_json = run_cli(
            "refresh-state", "--json", home=self.home, env_extra=self.env_extra
        )
        self.assertEqual(cli_json.returncode, 0, cli_json.stderr)
        cli_data = parse_json(cli_json)
        self.assertEqual(cli_data["usage_source"], "live")
        self.assertEqual(cli_data["usage"]["tokens"]["total"], 485)
        self.assertEqual(cli_data["usage"]["since_origin"], "world-created")
        self.assertIn("自世界创建以来（since 2026-12-01T00:00:00Z）", cli_data["usage"]["scope"]["coverage"])
        cli_human = run_cli("refresh-state", home=self.home, env_extra=self.env_extra)
        self.assertEqual(cli_human.returncode, 0, cli_human.stderr)
        self.assertIn("自世界创建以来（since 2026-12-01T00:00:00Z）", cli_human.stdout)
        self.assertIn("合计 485", cli_human.stdout)
        self.assertNotIn(SECRET, cli_human.stdout)

    def test_validate_checks_token_samples_jsonl_and_missing_file_passes(self) -> None:
        self.assertTrue(self.world.token_samples_path.exists())
        self.assertEqual(self.world.token_samples_path.read_bytes(), b"")
        self.assertTrue(validate_world(self.world)["valid"])

        # 文件不存在视为通过
        self.world.token_samples_path.unlink()
        self.assertTrue(validate_world(self.world)["valid"])

        valid_sample = usage.collect_usage(self.home, dsh_home=self.base / "absent-dsh")
        append_jsonl(self.world.token_samples_path, valid_sample)
        self.assertTrue(validate_world(self.world)["valid"])

        # 坏 JSON 行 / 非对象行：validate 失败并指出 token_samples.jsonl，不泄漏行内容
        with open(self.world.token_samples_path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write("not json " + SECRET + "\n")
        result = validate_world(self.world)
        self.assertFalse(result["valid"])
        joined = "\n".join(result["errors"])
        self.assertIn("token_samples.jsonl", joined)
        self.assertNotIn(SECRET, joined)
        cli = run_cli("validate", "--json", home=self.home)
        self.assertEqual(cli.returncode, 1)
        self.assertFalse(parse_json(cli)["valid"])
        self.assertNotIn(SECRET, cli.stdout)

        # 恢复为仅合法行，再追加 JSON 数组行
        write_events(self.world.token_samples_path, [valid_sample, "[1, 2, 3]"])
        result2 = validate_world(self.world)
        self.assertFalse(result2["valid"])
        self.assertIn("token_samples.jsonl", "\n".join(result2["errors"]))
        self.assertIn("不是 JSON 对象", "\n".join(result2["errors"]))

        write_events(self.world.token_samples_path, [valid_sample])
        self.assertTrue(validate_world(self.world)["valid"])


if __name__ == "__main__":
    unittest.main()
