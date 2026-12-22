"""End-to-end tests for LocalDesk AI."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_TMP_DIR = tempfile.mkdtemp(prefix="localdesk_test_")
os.environ["LOCALDESK_DATA_DIR"] = _TMP_DIR

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import HistoryDB, load_config, redact_config, save_config
from backend.server import create_server
from backend.tools import execute_tool


class MockOpenAIHandler(BaseHTTPRequestHandler):
    call_count = 0

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path.endswith("/models"):
            body = json.dumps({"data": [{"id": "mock-3b"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        MockOpenAIHandler.call_count += 1

        if MockOpenAIHandler.call_count == 1:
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
            resp = {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Your system info was checked successfully.",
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


class MockGeminiHandler(BaseHTTPRequestHandler):
    call_count = 0
    seen_payloads: list[dict] = []

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        body = json.dumps({"name": "models/gemini-2.5-flash"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        MockGeminiHandler.seen_payloads.append(payload)
        MockGeminiHandler.call_count += 1

        if MockGeminiHandler.call_count == 1:
            # Emit thought summary + parallel function calls where ONLY the first has thoughtSignature
            resp = {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [
                                {"text": "internal thought", "thought": True},
                                {
                                    "functionCall": {"name": "system_info", "args": {}, "id": "gem_fc_1"},
                                    "thoughtSignature": "SIG_ABC_123",
                                },
                                {
                                    "functionCall": {"name": "list_dir", "args": {}, "id": "gem_fc_2"},
                                },
                            ],
                        }
                    }
                ]
            }
        else:
            # Strict Gemini 3+ style verification:
            # 1. model turn must echo thoughtSignature verbatim on first functionCall part
            # 2. parallel functionResponses must be grouped in a SINGLE user content turn
            contents = payload.get("contents", [])
            model_turns = [c for c in contents if c.get("role") == "model"]
            last_model_parts = model_turns[-1]["parts"] if model_turns else []
            fc_parts = [p for p in last_model_parts if "functionCall" in p]
            has_sig = bool(fc_parts) and fc_parts[0].get("thoughtSignature") == "SIG_ABC_123"
            last_user = contents[-1]
            fr_parts = [p for p in last_user.get("parts", []) if "functionResponse" in p]
            grouped_ok = last_user.get("role") == "user" and len(fr_parts) == 2 and fr_parts[0]["functionResponse"].get("id") == "gem_fc_1"

            if not has_sig or not grouped_ok:
                err = json.dumps(
                    {
                        "error": {
                            "code": 400,
                            "message": f"Validation failed: has_sig={has_sig}, grouped_ok={grouped_ok}",
                        }
                    }
                ).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

            resp = {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [
                                {"text": "Gemini checked both tools with thoughtSignature preserved!"}
                            ],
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

        cls.mock_gemini = ThreadingHTTPServer(("127.0.0.1", 0), MockGeminiHandler)
        cls.gemini_port = cls.mock_gemini.server_address[1]
        threading.Thread(target=cls.mock_gemini.serve_forever, daemon=True).start()

        cls.db = HistoryDB(Path(_TMP_DIR) / "test.db")
        cls.server = create_server("127.0.0.1", 0, db=cls.db)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.mock_llm.shutdown()
        cls.mock_gemini.shutdown()

    def _req(self, path: str, method: str = "GET", data: dict | None = None, headers: dict | None = None):
        req_headers = dict(headers or {})
        raw = None
        if data is not None:
            raw = json.dumps(data).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=raw,
            headers=req_headers,
            method=method,
        )
        return urllib.request.urlopen(req, timeout=10)

    def test_config_redaction_persistence_and_reveal(self):
        with self._req(
            "/api/config",
            method="POST",
            data={"providers": {"openai": {"api_key": "sk-test-1234567890abcd", "model": "gpt-4o-mini"}}},
        ) as resp:
            redacted = json.loads(resp.read().decode("utf-8"))
        self.assertNotIn("api_key", redacted["providers"]["openai"])
        self.assertTrue(redacted["providers"]["openai"]["has_api_key"])
        self.assertIn("...", redacted["providers"]["openai"]["api_key_masked"])
        self.assertTrue(redacted.get("config_path"))

        # Saving without api_key must preserve saved key
        with self._req(
            "/api/config",
            method="POST",
            data={"providers": {"openai": {"model": "gpt-4.1-mini"}}},
        ) as resp:
            updated = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(updated["providers"]["openai"]["has_api_key"])
        self.assertEqual(updated["providers"]["openai"]["model"], "gpt-4.1-mini")

        # Reveal returns full saved key on explicit local request
        with self._req("/api/config/reveal", method="POST", data={"provider_id": "openai"}) as resp:
            revealed = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(revealed["api_key"], "sk-test-1234567890abcd")

    def test_cross_origin_post_blocked(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req(
                "/api/config/reveal",
                method="POST",
                data={"provider_id": "openai"},
                headers={"Origin": "https://evil.example"},
            )
        self.assertEqual(ctx.exception.code, 403)

    def test_tools_read_write_list(self):
        ws = tempfile.mkdtemp(prefix="localdesk_ws_")
        w_res = execute_tool("write_file", {"path": "hello.txt", "content": "hi desktop"}, ws)
        self.assertIn("Wrote 10 characters", w_res)
        r_res = execute_tool("read_file", {"path": "hello.txt"}, ws)
        self.assertIn("1: hi desktop", r_res)
        l_res = execute_tool("list_dir", {}, ws)
        self.assertIn("hello.txt", l_res)

    def test_static_gzip_and_etag_304(self):
        with self._req("/", headers={"Accept-Encoding": "gzip"}) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
            etag = resp.headers.get("ETag")
            self.assertTrue(etag)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/", headers={"If-None-Match": etag})
        self.assertEqual(ctx.exception.code, 304)

    def test_http_ui_and_openai_tool_loop(self):
        with self._req(
            "/api/config",
            method="POST",
            data={
                "active_provider": "custom",
                "providers": {
                    "custom": {
                        "base_url": f"http://127.0.0.1:{self.mock_port}/v1",
                        "model": "mock-3b",
                        "api_key": "test-key",
                        "offline": True,
                    }
                },
            },
        ) as resp:
            self.assertEqual(resp.status, 200)

        with self._req("/api/config/test", method="POST", data={"provider_id": "custom"}) as resp:
            test_res = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(test_res["ok"])

        MockOpenAIHandler.call_count = 0
        with self._req("/api/chat", method="POST", data={"message": "Check my system", "enable_tools": True}) as resp:
            sse_text = resp.read().decode("utf-8")

        self.assertIn("event: tool_result", sse_text)
        self.assertIn("event: assistant_message", sse_text)
        self.assertIn("Your system info was checked successfully.", sse_text)

    def test_gemini_thought_signature_and_parallel_grouping(self):
        MockGeminiHandler.call_count = 0
        MockGeminiHandler.seen_payloads = []
        with self._req(
            "/api/config",
            method="POST",
            data={
                "active_provider": "gemini",
                "providers": {
                    "gemini": {
                        "base_url": f"http://127.0.0.1:{self.gemini_port}/v1beta",
                        "model": "gemini-2.5-flash",
                        "api_key": "AIza-fake-key",
                        "offline": False,
                    }
                },
            },
        ) as resp:
            self.assertEqual(resp.status, 200)

        with self._req("/api/chat", method="POST", data={"message": "Inspect pc and dir", "enable_tools": True}) as resp:
            sse_text = resp.read().decode("utf-8")

        self.assertNotIn("event: error", sse_text)
        self.assertIn("Gemini checked both tools with thoughtSignature preserved!", sse_text)
        self.assertNotIn("internal thought", sse_text)

    def test_clear_chat_and_clear_all(self):
        with self._req("/api/conversations", method="POST", data={"title": "Temp"}) as resp:
            conv = json.loads(resp.read().decode("utf-8"))
        cid = conv["id"]
        self.db.add_message(cid, "user", "hello")
        self.assertEqual(len(self.db.get_messages(cid)), 1)

        with self._req(f"/api/conversations/{cid}/messages", method="DELETE") as resp:
            self.assertEqual(resp.status, 200)
        self.assertEqual(len(self.db.get_messages(cid)), 0)
        self.assertEqual(self.db.get_conversation(cid)["title"], "New Chat")

        with self._req("/api/conversations", method="DELETE") as resp:
            self.assertEqual(resp.status, 200)
        self.assertEqual(len(self.db.list_conversations()), 0)


if __name__ == "__main__":
    unittest.main()
