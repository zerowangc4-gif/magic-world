"""storage.py 的测试：UTC 时间、原子写入、JSONL 与文件锁。"""

from __future__ import annotations

import json
import re
import time
import unittest
from pathlib import Path

from mw_test_utils import ROOT, SRC  # noqa: F401  (确保 sys.path)

from magic_world.errors import LockBusyError, LockError
from magic_world.storage import (
    FileLock,
    append_jsonl,
    atomic_write_json,
    atomic_write_text,
    is_iso_utc,
    parse_iso,
    read_json,
    read_jsonl_records,
    to_iso,
    utc_now,
    utc_now_iso,
)


class TimeTests(unittest.TestCase):
    def test_utc_now_iso_format_is_utc_iso8601(self) -> None:
        text = utc_now_iso()
        self.assertRegex(text, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        parsed = parse_iso(text)
        self.assertEqual(parsed.utcoffset().total_seconds(), 0)
        self.assertTrue(is_iso_utc(text))

    def test_parse_iso_accepts_offsets_and_converts_to_utc(self) -> None:
        parsed = parse_iso("2026-01-01T08:00:00+08:00")
        self.assertEqual(to_iso(parsed), "2026-01-01T00:00:00Z")
        self.assertTrue(is_iso_utc("2026-01-01T00:00:00+00:00"))

    def test_is_iso_utc_rejects_naive_and_bad_values(self) -> None:
        for bad in ("2026-01-01T00:00:00", "not-a-time", "", None, 123, "2026-13-40T99:99:99Z"):
            with self.subTest(bad=bad):
                self.assertFalse(is_iso_utc(bad))
        with self.assertRaises(ValueError):
            parse_iso("2026-01-01T00:00:00")

    def test_utc_now_is_timezone_aware(self) -> None:
        from datetime import timezone

        now = utc_now()
        self.assertEqual(now.tzinfo, timezone.utc)


class AtomicWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="mw-storage-")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_atomic_write_text_preserves_exact_newlines_and_cleans_temp(self) -> None:
        target = self.dir / "nested" / "text.txt"
        content = "line1\r\nline2\n末尾无换行"
        atomic_write_text(target, content)
        self.assertEqual(target.read_bytes(), content.encode("utf-8"))
        leftovers = list(target.parent.glob("*.tmp")) + list(target.parent.glob(".*.tmp"))
        self.assertEqual(leftovers, [])

    def test_atomic_write_text_replaces_existing_file(self) -> None:
        target = self.dir / "file.txt"
        atomic_write_text(target, "old")
        atomic_write_text(target, "new")
        self.assertEqual(target.read_text(encoding="utf-8"), "new")

    def test_atomic_write_json_failure_keeps_original_file(self) -> None:
        target = self.dir / "data.json"
        atomic_write_json(target, {"a": 1, "中文": "值"})
        before = target.read_bytes()
        with self.assertRaises(TypeError):
            atomic_write_json(target, {"bad": object()})
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(read_json(target), {"a": 1, "中文": "值"})
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_atomic_write_json_rejects_nan_without_touching_target(self) -> None:
        target = self.dir / "data.json"
        atomic_write_json(target, {"ok": True})
        before = target.read_bytes()
        with self.assertRaises(ValueError):
            atomic_write_json(target, {"x": float("nan")})
        self.assertEqual(target.read_bytes(), before)

    def test_read_json_and_jsonl_tolerate_utf8_bom(self) -> None:
        json_path = self.dir / "bom.json"
        json_path.write_bytes('{"中文": "值"}'.encode("utf-8-sig"))
        self.assertEqual(read_json(json_path), {"中文": "值"})
        jsonl_path = self.dir / "bom.jsonl"
        jsonl_path.write_bytes('{"event": "a"}\n{"event": "b"}\n'.encode("utf-8-sig"))
        records, errors = read_jsonl_records(jsonl_path)
        self.assertEqual(errors, [])
        self.assertEqual(records, [{"event": "a"}, {"event": "b"}])


class JsonlTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="mw-jsonl-")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_append_and_read_jsonl_records(self) -> None:
        path = self.dir / "journal.jsonl"
        append_jsonl(path, {"event": "a", "n": 1})
        append_jsonl(path, {"event": "b", "中文": "值"})
        records, errors = read_jsonl_records(path)
        self.assertEqual(errors, [])
        self.assertEqual(records, [{"event": "a", "n": 1}, {"event": "b", "中文": "值"}])
        self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 2)

    def test_lenient_read_reports_bad_lines_and_skips_blank_lines(self) -> None:
        path = self.dir / "mixed.jsonl"
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write('{"ok": 1}\n')
            handle.write("\n")
            handle.write("not json\n")
            handle.write("[1, 2, 3]\n")
            handle.write('{"ok": 2}\n')
        records, errors = read_jsonl_records(path)
        self.assertEqual(records, [{"ok": 1}, {"ok": 2}])
        self.assertEqual(len(errors), 2)
        self.assertIn("第 3 行", errors[0])
        self.assertIn("不是 JSON 对象", errors[1])

    def test_missing_jsonl_returns_empty_without_error(self) -> None:
        records, errors = read_jsonl_records(self.dir / "missing.jsonl")
        self.assertEqual(records, [])
        self.assertEqual(errors, [])

    def test_jsonl_is_utf8_readable(self) -> None:
        path = self.dir / "u.jsonl"
        append_jsonl(path, {"中文": "内容"})
        data = json.loads(path.read_text(encoding="utf-8").strip())
        self.assertEqual(data["中文"], "内容")


class FileLockTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="mw-lock-")
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "var" / ".world.lock"

    def test_lock_is_exclusive_and_released(self) -> None:
        first = FileLock(self.path)
        first.acquire(blocking=False)
        self.assertTrue(first.held)
        second = FileLock(self.path)
        with self.assertRaises(LockBusyError):
            second.acquire(blocking=False, timeout=None)
        self.assertFalse(second.held)
        first.release()
        self.assertFalse(first.held)
        second.acquire(blocking=False, timeout=None)
        self.assertTrue(second.held)
        second.release()

    def test_context_manager_acquires_and_releases(self) -> None:
        with FileLock(self.path) as lock:
            self.assertTrue(lock.held)
            with self.assertRaises(LockBusyError):
                FileLock(self.path).acquire(blocking=False, timeout=None)
        with FileLock(self.path) as lock:
            self.assertTrue(lock.held)

    def test_blocking_acquire_times_out_when_held(self) -> None:
        holder = FileLock(self.path)
        holder.acquire(blocking=False)
        try:
            waiter = FileLock(self.path)
            started = time.monotonic()
            with self.assertRaises(LockError) as ctx:
                waiter.acquire(blocking=True, timeout=0.2)
            self.assertIn("超时", str(ctx.exception))
            self.assertGreaterEqual(time.monotonic() - started, 0.15)
            self.assertFalse(waiter.held)
        finally:
            holder.release()

    def test_release_is_idempotent_and_double_acquire_is_refused(self) -> None:
        lock = FileLock(self.path)
        lock.acquire(blocking=False)
        with self.assertRaises(LockError):
            lock.acquire(blocking=False)
        lock.release()
        lock.release()  # no-op
        self.assertFalse(lock.held)

    def test_lock_file_gets_immediately_unlocked_on_release(self) -> None:
        lock = FileLock(self.path)
        lock.acquire(blocking=False)
        lock.release()
        self.assertTrue(self.path.exists())
        with FileLock(self.path):
            pass


if __name__ == "__main__":
    unittest.main()
