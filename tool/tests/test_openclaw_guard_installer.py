"""安装结构、分块动态定位与装配失败告警单测；固定镜像源码另行校验。"""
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

UNMINIFIED_SECRETS = (
    'import { u as getActiveSecretsRuntimeSnapshotState } from "./runtime-state-fixture.mjs";\n'
    "function createSecretsHandlers(params) {\n"
    "\treturn {\n"
    '\t\t"secrets.resolve": async ({ respond }) => respond(true, { assignments: [] }),\n'
    "\t};\n"
    "}\n"
    "//#endregion\n"
    "export { createSecretStoreWriteService, createSecretsHandlers };\n"
)

MINIFIED_SECRETS_2026_12 = (
    'import{u as getActiveSecretsRuntimeSnapshotState}from"./runtime-state-DmVQMirq.mjs";\n'
    'function createSecretStoreWriteService(e){return e}'
    'function createSecretsHandlers(e){const mutateStore=(t)=>t;'
    'return{"secrets.reload":async({respond:t})=>t(true,{ok:true}),'
    '"secrets.resolve":async({respond:n})=>n(true,{ok:true,assignments:[]}),'
    '"secrets.store.delete":(t)=>mutateStore(t)}}'
    'export{createSecretStoreWriteService,createSecretsHandlers};'
)

MIGRATE_HERMES_SECRETS = (
    "//!extensions/migrate-hermes/secrets.ts\n"
    "async function buildSecretItems(){return[]}export{buildSecretItems as n};\n"
)

TYPES_SECRETS_ALIAS = "function coerceSecretRef(e){return e}export{coerceSecretRef as a};\n"
TYPES_SECRETS_REEXPORT = 'import{a as coerceSecretRef}from"./types.secrets-UWdyCdE6.mjs";export{coerceSecretRef};\n'


class InstallerTests(unittest.TestCase):
    def test_install_repeat_and_structural_mismatch_warns_and_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dist = root / "dist"
            dist.mkdir()
            (dist / "types.secrets-BXEuin38.mjs").write_text(TYPES_SECRETS_ALIAS)
            target = dist / "secrets-CDMMk0N2.mjs"
            target.write_text(UNMINIFIED_SECRETS)
            installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            first = target.read_bytes()
            installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            self.assertEqual(first, target.read_bytes())
            self.assertIn(installer.PATCHED_FN, first.decode())
            self.assertIn(installer.WRAPPER, first.decode())
            self.assertEqual(
                (dist / "labnow_openclaw_guard.mjs").read_bytes(),
                (ADAPTER / "openclaw_web_guard.mjs").read_bytes(),
            )
            # 注入点被破坏时先告警再中止，且不改写原文件。
            broken = first + b"\nfunction createSecretsHandlers(extra) { return extra; }\n"
            target.write_bytes(broken)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(RuntimeError):
                    installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            self.assertIn("WARNING:", stderr.getvalue())
            self.assertEqual(target.read_bytes(), broken)

    def test_minified_2026_12_bundle_with_sibling_secrets_chunks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dist = root / "dist"
            dist.mkdir()
            (dist / "secrets-DwZj9WNH.mjs").write_text(MIGRATE_HERMES_SECRETS)
            (dist / "types.secrets-CngPo7DG.mjs").write_text(TYPES_SECRETS_REEXPORT)
            (dist / "types.secrets-UWdyCdE6.mjs").write_text(TYPES_SECRETS_ALIAS)
            target = dist / "secrets-BXeuLqQZ.mjs"
            target.write_text(MINIFIED_SECRETS_2026_12)
            unchanged_sibling = (dist / "secrets-DwZj9WNH.mjs").read_bytes()

            installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            patched = target.read_text()
            self.assertIn('from "./types.secrets-UWdyCdE6.mjs"', patched)
            self.assertIn(installer.PATCHED_FN, patched)
            self.assertEqual((dist / "secrets-DwZj9WNH.mjs").read_bytes(), unchanged_sibling)
            # 重复执行保持逐字节幂等。
            installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            self.assertEqual(target.read_text(), patched)

    def test_foreign_adapter_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dist = root / "dist"
            dist.mkdir()
            (dist / "types.secrets-UWdyCdE6.mjs").write_text(TYPES_SECRETS_ALIAS)
            (dist / "secrets-BXeuLqQZ.mjs").write_text(MINIFIED_SECRETS_2026_12)
            existing = dist / "labnow_openclaw_guard.mjs"
            existing.write_text("foreign")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(RuntimeError):
                    installer.install(root, ADAPTER / "openclaw_web_guard.mjs")
            self.assertIn("WARNING:", stderr.getvalue())
            self.assertEqual(existing.read_text(), "foreign")

    def test_entry_marker_required_and_package_version_relaxed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            entry = root / "openclaw"
            package = root / "pkg"
            package.mkdir()
            (package / "openclaw.mjs").write_text("// fixture")
            (package / "package.json").write_text('{"version":"unknown"}')
            entry.write_bytes(b"#!/bin/sh\n# cmd-shim-target=pkg/openclaw.mjs\n")
            self.assertEqual(installer.package_for_entry(entry), package.resolve())
            entry.write_bytes(b"#!/bin/sh\n# no marker\n")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(RuntimeError):
                    installer.package_for_entry(entry)
            self.assertIn("WARNING:", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
