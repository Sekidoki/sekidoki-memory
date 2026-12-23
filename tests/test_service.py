import contextlib
import io
import os
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest import mock

from sekidoki_memory import launcher, service
from sekidoki_memory.core import MemoryToolError


class RenderTests(unittest.TestCase):
    def test_plist_keeps_paths_with_spaces_and_markup(self):
        plist = plistlib.loads(service.launchd_plist("/a b/&<py>", "/a b").encode("utf-8"))
        self.assertEqual(plist["ProgramArguments"], ["/a b/&<py>", "-m", "sekidoki_memory.launcher", "tunnel"])
        self.assertEqual(plist["WorkingDirectory"], "/a b")
        self.assertTrue(plist["RunAtLoad"])

    def test_unit_quotes_spaces_and_escapes_specifiers(self):
        unit = service.systemd_unit("/a b/50%/python", "/a b/50%")
        self.assertIn('ExecStart="/a b/50%%/python" "-m" "sekidoki_memory.launcher" "tunnel"', unit)
        self.assertIn("WorkingDirectory=/a b/50%%\n", unit)

    def test_unit_rejects_paths_it_cannot_quote(self):
        with self.assertRaises(MemoryToolError):
            service.systemd_unit('/a"b/python', "/repo")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.calls = []
        self.returncode = 0
        for patcher in (
            # XDG_CONFIG_HOME would point the test at the real home directory.
            mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": ""}),
            mock.patch.object(service, "_run", self.run_command),
            mock.patch.object(service, "read_env", return_value={"SEKIDOKI_SSH_HOST": "my-server"}),
            # The suite also runs on Windows, whose paths a Linux unit rejects.
            mock.patch.object(service, "ROOT", PurePosixPath("/repo")),
            mock.patch.object(service.sys, "executable", "/repo/.venv/bin/python"),
            mock.patch.object(service.os, "getuid", create=True, return_value=501),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_command(self, *command, check=True):
        self.calls.append(command)
        return subprocess.CompletedProcess(command, self.returncode, stdout="", stderr="")

    def quietly(self, function, *args, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            function(*args, **kwargs)
        return output.getvalue()

    def test_install_refuses_to_overwrite_without_force(self):
        for platform, manager in (("darwin", "launchctl"), ("linux", "systemctl")):
            with self.subTest(platform=platform):
                self.calls.clear()
                path = service.service_path(platform, self.home)
                self.quietly(service.install, platform, self.home)
                self.assertTrue(path.is_file())
                self.assertIn(manager, [call[0] for call in self.calls])
                with self.assertRaises(MemoryToolError):
                    service.install(platform, self.home)
                self.quietly(service.install, platform, self.home, force=True)
                self.quietly(service.uninstall, platform, self.home)
                self.assertFalse(path.exists())

    def test_install_needs_the_host_in_the_env_file(self):
        with mock.patch.object(service, "read_env", return_value={}), self.assertRaises(MemoryToolError):
            service.install("linux", self.home)
        self.assertFalse(service.service_path("linux", self.home).exists())
        self.assertEqual(self.calls, [])

    def test_dry_run_prints_the_file_and_changes_nothing(self):
        output = self.quietly(service.install, "linux", self.home, dry_run=True)
        self.assertTrue(output.startswith("[Unit]\n"))
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(self.calls, [])

    def test_status_fails_when_the_service_is_stopped(self):
        with self.assertRaises(MemoryToolError):
            service.status("linux", self.home)
        self.quietly(service.install, "linux", self.home)
        self.returncode = 3
        with mock.patch.object(service, "is_open", return_value=False), self.assertRaises(SystemExit):
            self.quietly(service.status, "linux", self.home)

    def test_windows_is_sent_to_the_task_script(self):
        with self.assertRaisesRegex(MemoryToolError, "Install-TunnelTask.ps1"):
            service.install("win32", self.home)


class CommandLineTests(unittest.TestCase):
    def test_service_does_not_connect_to_qdrant(self):
        with mock.patch.object(service, "run_action") as run_action, \
                mock.patch.object(launcher, "connect") as connect:
            launcher.main(["service", "install", "--dry-run"])
        run_action.assert_called_once_with("install", force=False, dry_run=True)
        connect.assert_not_called()

    def test_no_argument_still_serves(self):
        with mock.patch.object(launcher, "connect") as connect, \
                mock.patch("sekidoki_memory.server.main") as serve:
            launcher.main([])
        connect.assert_called_once_with()
        serve.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
