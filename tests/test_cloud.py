"""External translator config tests: local LLM without API key."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from term_log_cn import cloud  # noqa: E402


class FakeResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class CloudConfigTests(unittest.TestCase):
    def test_local_url_enables_without_key(self):
        env = {
            "TERMLOGCN_BASE_URL": "http://127.0.0.1:8000/v1",
            "TERMLOGCN_MODEL": "Qwen3-30B-A3B",
        }
        with patch.dict(os.environ, env, clear=True), patch.object(
            cloud, "CONFIG_FILE", "/nonexistent/termlogcn.json"
        ):
            cfg = cloud.load_cloud_config(False)
        self.assertTrue(cfg.enabled)
        self.assertTrue(cfg.local)
        self.assertEqual(cfg.model, "Qwen3-30B-A3B")
        self.assertEqual(cfg.timeout, 30)

    def test_remote_still_needs_key(self):
        env = {"TERMLOGCN_BASE_URL": "https://ark.example.com/v3"}
        with patch.dict(os.environ, env, clear=True), patch.object(
            cloud, "CONFIG_FILE", "/nonexistent/termlogcn.json"
        ):
            cfg = cloud.load_cloud_config(False)
        self.assertFalse(cfg.enabled)

    def test_config_file_is_used(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        ) as fh:
            json.dump(
                {
                    "base_url": "http://localhost:11434/v1",
                    "model": "qwen-local",
                    "timeout": 5,
                    "max_tokens": 64,
                },
                fh,
            )
            path = fh.name
        try:
            with patch.dict(os.environ, {}, clear=True), patch.object(
                cloud, "CONFIG_FILE", path
            ):
                cfg = cloud.load_cloud_config(False)
        finally:
            os.unlink(path)
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.model, "qwen-local")
        self.assertEqual(cfg.timeout, 5)
        self.assertEqual(cfg.max_tokens, 64)

    def test_no_authorization_header_for_local_endpoint(self):
        cfg = cloud.CloudConfig(
            enabled=True,
            api_key="",
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            timeout=5,
            local=True,
        )
        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["headers"] = dict(request.headers)
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResponse(
                {"choices": [{"message": {"content": "发现新的 USB 设备"}}]}
            )

        with patch.object(cloud.urllib.request, "urlopen", fake_urlopen):
            result = cloud.ChatCompletionsTranslator(cfg).translate_line(
                "New USB device found"
            )

        self.assertEqual(result, "发现新的 USB 设备")
        self.assertNotIn("Authorization", captured["headers"])
        self.assertEqual(captured["body"]["model"], "qwen-local")
        self.assertEqual(captured["timeout"], 5)


if __name__ == "__main__":
    unittest.main()
