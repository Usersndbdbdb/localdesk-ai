"""End-to-end tests for LocalDesk AI."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Point data dir to a temp directory before importing backend
_TMP_DIR = tempfile.mkdtemp(prefix="localdesk_test_")
os.environ["LOCALDESK_DATA_DIR"] = _TMP_DIR

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import HistoryDB, load_config, redact_config, save_config
from backend.server import create_server
from backend.tools import execute_tool


class MockOpenAIHandler(BaseHTTPRequestHandler):
    call_count = 0

    def log_message(self, format, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        MockOpenAIHandler.call_count += 1

        if MockOpenAIHandler.call_count == 1:
            # First turn: request read-only system_info tool
            resp = {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "system_info", "arguments": "{}"},
                                }
                            ],
                        }
                    }
                ]
            }
        else:
            # Second turn: return final answer
            resp = {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Your Linux system info was checked successfully.",
                        }
                    }
                ]
            }

        body = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LocalDeskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock_llm = ThreadingHTTPServer(("127.0.0.1", 0), MockOpenAIHandler)
        cls.mock_port = cls.mock_llm.server_address[1]
        threading.Thread(target=cls.mock_llm.serve_forever, daemon=True).start()

        cls.db = HistoryDB(Path(_TMP_DIR) / "test.db")
        cls.server = create_server("127.0.0.1", 0, db=cls.db)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.mock_llm.shutdown()

    def test_config_redaction(self):
        cfg = load_config()
        cfg["providers"]["openai"]["api_key"] = "sk-test-1234567890abcd"
        save_config(cfg)
        redacted = redact_config(load_config())
        self.assertNotIn("api_key", redacted["providers"]["openai"])
        self.assertTrue(redacted["providers"]["openai"]["has_api_key"])
        self.assertIn("...", redacted["providers"]["openai"]["api_key_masked"])

    def test_tools_read_write_list(self):
        ws = tempfile.mkdtemp(prefix="localdesk_ws_")
        w_res = execute_tool("write_file", {"path": "hello.txt", "content": "hi linux"}, ws)
        self.assertIn("Wrote 8 characters", w_res)
        r_res = execute_tool("read_file", {"path": "hello.txt"}, ws)
        self.assertIn("1: hi linux", r_res)
        l_res = execute_tool("list_dir", {}, ws)
        self.assertIn("hello.txt", l_res)

    def test_http_ui_and_chat_tool_loop(self):
        # 1. Static HTML served
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/") as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("LocalDesk AI", html)

        # 2. Configure custom provider pointing to mock OpenAI server
        cfg_payload = json.dumps(
            {
                "active_provider": "custom",
                "providers": {
                    "custom": {
                        "base_url": f"http://127.0.0.1:{self.mock_port}/v1",
                        "model": "mock-3b",
                        "api_key": "test-key",
                        "offline": True,
                    }
                },
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/config",
            data=cfg_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)

        # 3. Send chat message and verify SSE stream runs system_info tool and returns final answer
        MockOpenAIHandler.call_count = 0
        chat_payload = json.dumps({"message": "Check my system", "enable_tools": True}).encode("utf-8")
        chat_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/chat",
            data=chat_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(chat_req, timeout=10) as resp:
            sse_text = resp.read().decode("utf-8")

        self.assertIn("event: tool_result", sse_text)
        self.assertIn("event: assistant_message", sse_text)
        self.assertIn("Your Linux system info was checked successfully.", sse_text)


if __name__ == "__main__":
    unittest.main()
