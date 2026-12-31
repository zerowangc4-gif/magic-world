"""resources.py 的测试：真实资源值、工作区字节数与审计落盘。"""

from __future__ import annotations

import os
import platform
import sys
import unittest

from mw_test_utils import TempWorldTestCase, parse_json, run_cli

from magic_world import resources
from magic_world.errors import NotInitializedError
from magic_world.resources import audit_world, collect_resources, workspace_usage
from magic_world.storage import is_iso_utc, read_jsonl_records
from magic_world.validate import validate_world
from magic_world.world import init_world, load_state


class CollectResourcesTests(TempWorldTestCase):
    initialize = False

    def test_real_resource_values_are_plausible(self) -> None:
        (self.home / "sub").mkdir(parents=True)
        (self.home / "a.txt").write_bytes(b"hello")
        (self.home / "sub" / "b.bin").write_bytes(b"0123456789")
        sample = collect_resources(self.home)
        self.assertTrue(is_iso_utc(sample["sampled_at"]))
        self.assertIsInstance(sample["cpu_logical"], int)
        self.assertGreaterEqual(sample["cpu_logical"], 1)
        self.assertEqual(sample["cpu_logical"], os.cpu_count())
        if sys.platform.startswith(("win", "linux")):
            self.assertIsInstance(sample["memory_total_bytes"], int)
            self.assertGreater(sample["memory_total_bytes"], 0)
            self.assertIsInstance(sample["memory_available_bytes"], int)
            self.assertGreaterEqual(sample["memory_available_bytes"], 0)
            self.assertLessEqual(
                sample["memory_available_bytes"], sample["memory_total_bytes"]
            )
        self.assertIsInstance(sample["disk_total_bytes"], int)
        self.assertGreater(sample["disk_total_bytes"], 0)
        self.assertGreaterEqual(sample["disk_free_bytes"], 0)
        self.assertLessEqual(sample["disk_free_bytes"], sample["disk_total_bytes"])
        self.assertGreaterEqual(sample["disk_used_bytes"], 0)
        self.assertEqual(sample["workspace_bytes"], 15)
        self.assertEqual(sample["workspace_files"], 2)
        self.assertEqual(sample["workspace_unreadable"], 0)
        self.assertEqual(sample["python_version"], platform.python_version())
        self.assertTrue(sample["platform"])
        self.assertIn(sample["system"], ("Windows", "Linux", "Darwin", ""))

    def test_workspace_usage_reflects_added_files(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.assertEqual(workspace_usage(self.home), (0, 0, 0))
        (self.home / "x.txt").write_bytes(b"12345")
        self.assertEqual(workspace_usage(self.home), (5, 1, 0))
        (self.home / "x.txt").write_bytes(b"1234567890")
        self.assertEqual(workspace_usage(self.home), (10, 1, 0))
        self.assertEqual(workspace_usage(self.home / "missing"), (0, 0, 0))

    def test_workspace_usage_does_not_follow_symlinks(self) -> None:
        home = self.base / "sym-home"
        home.mkdir()
        (home / "real.txt").write_bytes(b"abc")
        outside = self.base / "outside.txt"
        outside.write_bytes(b"0123456789")
        try:
            os.symlink(outside, home / "link.txt")
            os.symlink(self.base, home / "link-dir")
        except (OSError, NotImplementedError):
            self.skipTest("当前环境无法创建符号链接")
        total, files, _unreadable = workspace_usage(home)
        self.assertEqual(total, 3)
        self.assertEqual(files, 1)

    def test_linux_memory_parser_handles_missing_file(self) -> None:
        self.assertEqual(
            resources._linux_memory(str(self.base / "no-such-meminfo")), (None, None)
        )

    def test_linux_memory_parser_reads_kib_values(self) -> None:
        # 直接测试 /proc/meminfo 解析函数（与当前运行平台无关）
        fake = self.base / "meminfo"
        fake.write_text(
            "MemTotal:       1000000 kB\nMemFree:  100 kB\nMemAvailable:     250000 kB\n",
            encoding="utf-8",
        )
        self.assertEqual(
            resources._linux_memory(str(fake)), (1000000 * 1024, 250000 * 1024)
        )
        fake.write_text("MemTotal: 1000 kB\n", encoding="utf-8")
        self.assertEqual(resources._linux_memory(str(fake)), (1000 * 1024, None))

    def test_windows_memory_matches_direct_ctypes_when_on_windows(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows 专用")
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
        self.assertTrue(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)))
        total, available = resources.memory_info()
        self.assertEqual(total, int(status.ullTotalPhys))
        # 两次系统调用之间可用内存会随系统活动波动（实测可相差数 KB 到数 MB）；
        # 因此对总量做精确比较，对可用量做合理容差与边界校验，避免把正常波动误判为失败。
        self.assertIsInstance(available, int)
        self.assertGreaterEqual(available, 0)
        self.assertLessEqual(available, total)
        self.assertLessEqual(
            abs(available - int(status.ullAvailPhys)),
            512 * 1024 * 1024,
            "可用内存读数与紧随其后的直接系统调用相差超过 512 MiB",
        )


class AuditTests(TempWorldTestCase):
    initialize = False

    def test_audit_requires_initialization(self) -> None:
        with self.assertRaises(NotInitializedError):
            audit_world(self.world)
        result = run_cli("audit", home=self.home)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("尚未初始化", result.stderr)
        self.assertFalse(self.world.resource_samples_path.exists())

    def test_audit_appends_samples_and_updates_meta_and_journal(self) -> None:
        init_world(self.world)
        sample = audit_world(self.world)
        records, errors = read_jsonl_records(self.world.resource_samples_path)
        self.assertEqual(errors, [])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0], sample)
        state = load_state(self.world)
        self.assertEqual(state["meta"]["last_audit"], sample["sampled_at"])
        events, _ = read_jsonl_records(self.world.journal_path)
        self.assertEqual(events[-1]["event"], "audit")
        self.assertEqual(events[-1]["workspace_bytes"], sample["workspace_bytes"])
        self.assertTrue(validate_world(self.world)["valid"])

    def test_audit_cli_json_and_human(self) -> None:
        init_world(self.world)
        result = run_cli("audit", "--json", home=self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = parse_json(result)
        self.assertIn("cpu_logical", data)
        self.assertIn("memory_total_bytes", data)
        self.assertIn("workspace_bytes", data)
        self.assertIn("python_version", data)
        self.assertEqual(len(read_jsonl_records(self.world.resource_samples_path)[0]), 1)
        human = run_cli("audit", home=self.home)
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("资源审计完成", human.stdout)
        self.assertIn("CPU 逻辑核", human.stdout)
        self.assertIn("工作区", human.stdout)
        self.assertIn("Python", human.stdout)
        self.assertEqual(len(read_jsonl_records(self.world.resource_samples_path)[0]), 2)


if __name__ == "__main__":
    unittest.main()
