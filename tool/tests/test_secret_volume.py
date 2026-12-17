"""两处 Python 读取入口共用 Secret 卷形态和挂载判定用例。"""
import importlib.util
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest

ADAPTERS = Path(__file__).resolve().parents[2] / "src/labnow-open-etc/adapters"
STAMP = "..2026_12_15_02_34_58.3362937922"
DATA = b'{"fixture":1}'


def load_adapter(name):
    spec = importlib.util.spec_from_file_location("volume_" + name, ADAPTERS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


transport = load_adapter("workspace_transport")
guard = load_adapter("hermes_web_guard")


class SecretVolumeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="secret-volume-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.generation = self.root / STAMP
        self.generation.mkdir(mode=0o755)
        self.link = self.root / "openclaw-runtime-identity.json"
        self.file = self.generation / self.link.name
        self.file.write_bytes(DATA)
        self.file.chmod(0o400)
        self.data = self.root / "..data"
        self.data.symlink_to(STAMP)
        self.link.symlink_to("..data/" + self.link.name)
        self.root.chmod(0o1777)
        self.mounts = []
        self.accept = {self.root, self.file}

    def verify_mount(self, fd, directory):
        current = os.fstat(fd)
        target = self.root if stat.S_ISDIR(current.st_mode) else self.file
        self.mounts.append(target)
        return directory == self.root and os.path.samestat(current, target.stat()) and target in self.accept

    def readers(self):
        source = transport.WorkspaceSource(self.root, verify_mount=self.verify_mount)
        yield transport.WorkspaceTransportError, lambda: source._read(self.link.name, secret=True)[0]
        yield guard.GuardFailure, lambda: guard._trusted_read(self.link, 16384, verify_mount=self.verify_mount)

    def assert_rejected(self):
        for error, read in self.readers():
            with self.subTest(reader=error.__name__):
                with self.assertRaises(error) as caught:
                    read()
                self.assertEqual(str(caught.exception), str(error()))

    def test_both_mounts_checked_for_each_read(self):
        for mode in (0o1777, 0o3777):
            self.root.chmod(mode)
            for error, read in self.readers():
                with self.subTest(mode=mode, reader=error.__name__):
                    self.mounts.clear()
                    self.assertEqual(read(), DATA)
                    self.assertEqual(self.mounts, [self.root, self.file])

    def test_directory_or_file_mount_rejected(self):
        for accepted in (self.root, self.file):
            self.accept = {accepted}
            self.assert_rejected()

    def test_default_mount_check_rejects_temporary_directory(self):
        with self.assertRaises(transport.WorkspaceTransportError):
            transport.WorkspaceSource(self.root)._read(self.link.name, secret=True)
        with self.assertRaises(guard.GuardFailure):
            guard._trusted_read(self.link, 16384)

    def test_data_target_must_be_exact_timestamp(self):
        for target in ("./" + STAMP, STAMP + "/", STAMP + "x", STAMP + "\n", "..2026_12_15.1"):
            self.data.unlink()
            if "/" not in target:
                self.generation.rename(self.root / target)
            self.data.symlink_to(target)
            self.assert_rejected()
            if "/" not in target:
                (self.root / target).rename(self.generation)

    def test_direct_link_to_generation_rejected(self):
        self.link.unlink()
        self.link.symlink_to(STAMP + "/" + self.link.name)
        self.assert_rejected()

    def test_writable_parent_requires_link_even_on_readonly_mount(self):
        self.link.unlink()
        os.link(self.file, self.link)
        self.assert_rejected()

    def test_generation_symlink_rejected(self):
        self.generation.rename(self.root / "other")
        self.generation.symlink_to("other")
        self.assert_rejected()

    def test_writable_or_foreign_generation_rejected(self):
        self.generation.chmod(0o775)
        self.assert_rejected()
        self.generation.chmod(0o755)
        os.chown(self.generation, 12345, 0)
        self.assert_rejected()

    def test_final_symlink_rejected(self):
        self.file.rename(self.generation / "other")
        self.file.symlink_to("other")
        self.assert_rejected()

    def test_final_mode_and_size_checks_retained(self):
        self.file.chmod(0o444)
        with self.assertRaises(transport.WorkspaceTransportError):
            transport.WorkspaceSource(self.root, verify_mount=self.verify_mount)._read(self.link.name, secret=True)
        self.assertEqual(guard._trusted_read(self.link, 16384, verify_mount=self.verify_mount), DATA)
        self.file.chmod(0o666)
        self.assert_rejected()
        self.file.write_bytes(DATA + b" " * 16384)
        self.file.chmod(0o400)
        self.assert_rejected()

    def test_docker_directory_never_follows_links_or_checks_hermes_mount(self):
        self.root.chmod(0o755)
        self.assert_rejected()
        self.link.unlink()
        self.file.rename(self.link)
        self.file = self.link
        self.accept = {self.file}
        self.mounts.clear()
        for _, read in self.readers():
            self.assertEqual(read(), DATA)
        self.assertEqual(self.mounts, [self.file])
