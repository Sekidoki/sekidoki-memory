import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sekidoki_memory import config, launcher, tunnel
from sekidoki_memory.core import VECTOR_NAME, MemoryToolError
from sekidoki_memory.init_collection import init


class ConfigTests(unittest.TestCase):
    def test_env_file_never_overrides_the_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text('# comment\nA=file\nB="quoted"\nC=\n', encoding="utf-8-sig")
            with mock.patch.dict(os.environ, {"A": "environment"}, clear=True):
                config.load_env(path)
                self.assertEqual(dict(os.environ), {"A": "environment", "B": "quoted"})

    def test_tunnel_follows_qdrant_url_port(self):
        env = {"QDRANT_URL": "http://127.0.0.1:16333", "SEKIDOKI_SSH_BIN": "ssh"}
        with mock.patch.dict(os.environ, env, clear=True):
            command = tunnel.tunnel_command("my-server")
        self.assertEqual(command[0], "ssh")
        self.assertIn("127.0.0.1:16333:127.0.0.1:6333", command)
        self.assertEqual(command[-1], "my-server")


class ConnectTests(unittest.TestCase):
    def connect(self, env):
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(launcher, "load_env"):
            launcher.connect()
            return dict(os.environ)

    def test_direct_mode_needs_a_key(self):
        with self.assertRaises(SystemExit):
            self.connect({})
        self.assertEqual(self.connect({"QDRANT_API_KEY": "fake"})["QDRANT_API_KEY"], "fake")

    def test_ssh_mode_replaces_inherited_key(self):
        with mock.patch.object(launcher, "ensure_tunnel"), \
                mock.patch.object(launcher, "issue_token", return_value="a.b.c"):
            env = self.connect({"SEKIDOKI_SSH_HOST": "my-server", "QDRANT_API_KEY": "stale"})
        self.assertEqual(env["QDRANT_API_KEY"], "a.b.c")


class InitTests(unittest.TestCase):
    class Store:
        def __init__(self, exists, compatible=True):
            self.calls, self.exists, self.compatible = [], exists, compatible
            self.http = self

        def call(self, method, path, body=None):
            self.calls.append((method, path, body))
            return {"exists": self.exists} if path == "/exists" else True

        def info(self):
            return {"compatible": self.compatible}

    def test_creates_only_when_missing(self):
        missing = self.Store(exists=False)
        self.assertEqual(init(missing), "created")
        self.assertIn(VECTOR_NAME, missing.calls[-1][2]["vectors"])
        present = self.Store(exists=True)
        self.assertEqual(init(present), "exists")
        self.assertEqual([method for method, _, _ in present.calls], ["GET"])
        with self.assertRaises(MemoryToolError):
            init(self.Store(exists=True, compatible=False))


if __name__ == "__main__":
    unittest.main()
