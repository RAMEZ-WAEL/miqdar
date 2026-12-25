"""The delivery tool, without starting any container."""
import contextlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

from tests.support import ROOT
from tools import miqdarctl as ctl


class Delivery(unittest.TestCase):
    def package(self, folder):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ctl.main(["package", "--output", folder]), 0)
        return next(Path(folder).glob("*.zip")).read_bytes()

    def test_archive_is_reproducible_and_clean(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            content = self.package(first)
            self.assertEqual(content, self.package(second))
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                names = [name.split("/", 1)[1] for name in archive.namelist()]
        self.assertIn("MANIFEST.sha256", names)
        self.assertIn("compose.yaml", names)
        for name in names:
            self.assertNotRegex(name, r"(^|/)(\.git/|\.local|private|\.handoff|__pycache__|node_modules)")

    def test_forbidden_content_stops_the_package(self):
        samples = (b"/home/" + b"someone/x", b"person" + b"@company.com", b"-----BEGIN " + b"PRIVATE KEY-----")
        for sample in samples:
            self.assertTrue(any(pattern.search(sample) for pattern, _label in ctl.FORBIDDEN))
        self.assertFalse(any(pattern.search(b"a@example.com") for pattern, _label in ctl.FORBIDDEN))

    def test_cpu_budget(self):
        with mock.patch.dict(os.environ, {"MIQDAR_CPUS": "2"}):
            self.assertEqual(ctl.cpu_shares(16), (1.5, 0.5))
            self.assertEqual(ctl.cpu_shares(1), (0.75, 0.25))
        with mock.patch.dict(os.environ, {"MIQDAR_CPUS": "8"}), self.assertRaises(ctl.Problem):
            ctl.cpu_shares(16)

    def test_busy_host_is_an_obstacle(self):
        calm = {"memory_free_gb": 9, "disk_free_gb": 100, "load": 1, "cpus": 4}
        self.assertEqual(ctl.obstacles(calm), [])
        self.assertEqual(len(ctl.obstacles({**calm, "memory_free_gb": 1, "disk_free_gb": 2, "load": 9})), 3)

    def test_disk_space_is_measured_where_docker_writes(self):
        small_folder = {"memory_free_gb": 9, "disk_free_gb": 8, "docker_disk_free_gb": 170, "load": 1, "cpus": 4}
        self.assertEqual(ctl.obstacles(small_folder), [])
        self.assertEqual(len(ctl.obstacles({**small_folder, "docker_disk_free_gb": 5})), 1)
        self.assertEqual(len(ctl.obstacles({**small_folder, "disk_free_gb": 0.5})), 1)

    def test_the_host_owns_the_folders_that_containers_fill(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ctl, "LOCAL", Path(folder) / "local"), \
                mock.patch.object(ctl.Stack, "running", return_value=True):
            stack = ctl.Stack("rehearsal")
            stack.prepare(4)
            stack.prepare(4)
            for place in (stack.evidence, stack.evidence / "browser"):
                self.assertEqual((place.stat().st_uid, place.stat().st_mode & 0o777), (os.getuid(), 0o777))
            self.assertEqual(stack.folder.stat().st_mode & 0o777, 0o700)

    def test_the_demonstration_cannot_be_removed(self):
        with self.assertRaises(ctl.Problem):
            ctl.Stack("demo").remove()

    def test_deadline_is_a_failure(self):
        with self.assertRaisesRegex(ctl.Problem, "deadline"):
            ctl.run([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2)

    def test_containers_are_pinned_and_local(self):
        compose = (ROOT / "compose.yaml").read_text("utf-8")
        self.assertNotIn("docker.sock", compose)
        self.assertNotIn("privileged", compose.replace("no-new-privileges", ""))
        self.assertEqual(re.findall(r'- "([\d.]+):\$', compose), ["127.0.0.1"])
        for line in re.findall(r"(?m)^\s*(?:image:|FROM)\s+(\S+)", compose + "".join(
                path.read_text("utf-8") for path in (ROOT / "docker").glob("*Dockerfile"))):
            self.assertTrue("@sha256:" in line or line.startswith("miqdar-"), line)

    def test_workflow_actions_are_pinned(self):
        for path in (ROOT / ".github" / "workflows").glob("*.yml"):
            for reference in re.findall(r"uses:\s*(\S+)", path.read_text("utf-8")):
                self.assertRegex(reference, r"@[0-9a-f]{40}$")

    def test_runtime_scripts_compile(self):
        for path in (ROOT / "tools" / "runtime").glob("*.py"):
            compile(path.read_text("utf-8"), path.name, "exec")

    def test_help_runs(self):
        done = subprocess.run([sys.executable, "-B", "tools/miqdarctl.py", "--help"], cwd=ROOT, capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 0)
