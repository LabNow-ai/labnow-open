"""安装结构与装配失败告警单测；固定镜像源码另行校验。"""
import contextlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest

ADAPTER = Path(__file__).resolve().parents[2] / "src/labnow-open-etc/adapters"
spec = importlib.util.spec_from_file_location("openclaw_guard_installer", ADAPTER / "install_openclaw_guard.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def test_install_repeat_and_structural_mismatch_warns_and_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); dist = root / "dist"; dist.mkdir()
            target = dist / "secrets-CDMMk0N2.mjs"
            target.write_text(installer.START + "\n" + installer.END)
            installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            first = target.read_bytes(); installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            self.assertEqual(first, target.read_bytes())
            self.assertIn(installer.PATCHED_START, first.decode())
            self.assertEqual((dist / "labnow_openclaw_guard.mjs").read_bytes(), (ADAPTER / "openclaw_web_guard.mjs").read_bytes())
            # 注入点被破坏时先告警再中止，且不改写原文件。
            broken = first + installer.START.encode() + b"\n"
            target.write_bytes(broken)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(RuntimeError): installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            self.assertIn("WARNING:", stderr.getvalue())
            self.assertEqual(target.read_bytes(), broken)

    def test_foreign_adapter_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); dist = root / "dist"; dist.mkdir()
            (dist / "secrets-CDMMk0N2.mjs").write_text(installer.START + "\n" + installer.END)
            existing = dist / "labnow_openclaw_guard.mjs"; existing.write_text("foreign")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(RuntimeError): installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            self.assertIn("WARNING:", stderr.getvalue())
            self.assertEqual(existing.read_text(), "foreign")

    def test_entry_marker_required_and_package_version_relaxed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); entry = root / "openclaw"; package = root / "pkg"; package.mkdir()
            (package / "openclaw.mjs").write_text("// fixture")
            # 软件包版本限制已放宽：未知版本仍可定位。
            (package / "package.json").write_text('{"version":"unknown"}')
            entry.write_bytes(b"#!/bin/sh\n# cmd-shim-target=pkg/openclaw.mjs\n")
            self.assertEqual(installer.package_for_entry(entry), package)
            # 缺少 shim 标记时必须先告警再中止。
            entry.write_bytes(b"#!/bin/sh\n# no marker\n")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(RuntimeError): installer.package_for_entry(entry)
            self.assertIn("WARNING:", stderr.getvalue())


if __name__ == "__main__": unittest.main()
