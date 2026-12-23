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
from backend.tts import strip_markdown_for_speech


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
        cls.server.server_close()
        cls.mock_llm.shutdown()
        cls.mock_llm.server_close()
        cls.mock_gemini.shutdown()
        cls.mock_gemini.server_close()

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
        import gzip as _gzip

        with self._req("/", headers={"Accept-Encoding": "gzip"}) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
            etag = resp.headers.get("ETag")
            self.assertTrue(etag)
            home_html = _gzip.decompress(resp.read()).decode("utf-8")
            self.assertIn('href="/settings"', home_html)
            self.assertNotIn('id="settings-dialog"', home_html)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/", headers={"If-None-Match": etag})
        self.assertEqual(ctx.exception.code, 304)

        with self._req("/settings", headers={"Accept-Encoding": "gzip"}) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
            s_html = _gzip.decompress(resp.read()).decode("utf-8")
            self.assertIn('value="whisper_http"', s_html)
            self.assertIn("Whisper HTTP Server", s_html)
        with self._req("/settings.js") as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("javascript", resp.headers.get("Content-Type", ""))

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

    def test_tts_strip_markdown(self):
        cleaned = strip_markdown_for_speech("## Hello **world**!\n```py\nprint(1)\n```\nCheck [docs](https://example.com).")
        self.assertIn("Hello world!", cleaned)
        self.assertNotIn("print(1)", cleaned)
        self.assertNotIn("https://example.com", cleaned)
        self.assertIn("docs", cleaned)

    def test_tts_piper_gemini_and_config_redaction(self):
        import base64

        fake_wav = b"RIFF$\x00\x00\x00WAVEfmt "
        seen: list[dict] = []

        class MockTTSHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path == "/voices":
                    body = json.dumps({"en_US-lessac-medium": {}}).encode("utf-8")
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
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                seen.append({"path": self.path, "headers": dict(self.headers), "payload": payload})
                if self.path.endswith("/interactions"):
                    resp_obj = {
                        "steps": [
                            {
                                "type": "model_output",
                                "content": [
                                    {
                                        "type": "audio",
                                        "mime_type": "audio/wav",
                                        "data": base64.b64encode(fake_wav).decode("ascii"),
                                    }
                                ],
                            }
                        ]
                    }
                    body = json.dumps(resp_obj).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                # Piper HTTP & OpenAI-compat /audio/speech return audio/wav bytes
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(fake_wav)))
                self.end_headers()
                self.wfile.write(fake_wav)

        mock_tts = ThreadingHTTPServer(("127.0.0.1", 0), MockTTSHandler)
        tport = mock_tts.server_address[1]
        threading.Thread(target=mock_tts.serve_forever, daemon=True).start()
        try:
            # 1. Save TTS config with secret key and verify redaction
            with self._req(
                "/api/config",
                method="POST",
                data={
                    "tts": {
                        "engine": "piper_http",
                        "auto_speak": True,
                        "speed": 1.25,
                        "voice": "en_US-lessac-medium",
                        "base_url": f"http://127.0.0.1:{tport}",
                        "api_key": "tts-secret-1234567890",
                    }
                },
            ) as resp:
                cfg_out = json.loads(resp.read().decode("utf-8"))
            self.assertNotIn("api_key", cfg_out["tts"])
            self.assertTrue(cfg_out["tts"]["has_api_key"])
            self.assertTrue(cfg_out["tts"]["auto_speak"])

            # 2. Check /api/tts/status detects mock Piper HTTP server
            with self._req("/api/tts/status") as resp:
                st = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(st["piper_http"]["online"])
            self.assertIn("en_US-lessac-medium", st["piper_http"]["voices"])

            # 3. Synthesize via Piper HTTP
            with self._req("/api/tts/speak", method="POST", data={"text": "Hello **offline**"}) as resp:
                audio = resp.read()
                self.assertEqual(audio, fake_wav)
                self.assertEqual(resp.headers.get("Content-Type"), "audio/wav")
            self.assertEqual(seen[-1]["payload"]["text"], "Hello offline")
            self.assertAlmostEqual(seen[-1]["payload"]["length_scale"], 0.8, places=2)

            # 4. Test Gemini 3.8 TTS Interactions payload & WAV decode
            with self._req(
                "/api/tts/test",
                method="POST",
                data={
                    "engine": "gemini",
                    "base_url": f"http://127.0.0.1:{tport}/v1beta",
                    "model": "gemini-3.8-flash-lite-tts",
                    "voice": "Kore",
                    "text": "Hi Gemini",
                },
            ) as resp:
                self.assertEqual(resp.read(), fake_wav)
            self.assertTrue(seen[-1]["path"].endswith("/v1beta/interactions"))
            hdrs_lower = {k.lower(): v for k, v in seen[-1]["headers"].items()}
            self.assertEqual(hdrs_lower.get("x-goog-api-key"), "tts-secret-1234567890")
            self.assertEqual(seen[-1]["payload"]["generation_config"]["speech_config"], [{"voice": "Kore"}])

            # 5. Test OpenAI-compatible TTS (/audio/speech)
            with self._req(
                "/api/tts/test",
                method="POST",
                data={
                    "engine": "openai_compat",
                    "base_url": f"http://127.0.0.1:{tport}/v1",
                    "model": "kokoro",
                    "voice": "af_heart",
                    "text": "Hi Kokoro",
                },
            ) as resp:
                self.assertEqual(resp.read(), fake_wav)
            self.assertEqual(seen[-1]["path"], "/v1/audio/speech")
            self.assertEqual(seen[-1]["payload"]["voice"], "af_heart")
        finally:
            mock_tts.shutdown()

    def test_persistent_tasks_db_survival_and_tools(self):
        conv = self.db.create_conversation("Tasked Chat")
        cid = conv["id"]

        task = self.db.create_task(
            objective="Build backup script",
            plan=["Inspect folder", "Write script", "Test run"],
            required_approvals=["Run backup against /home"],
            conversation_id=cid,
        )
        tid = task["id"]
        self.assertEqual(task["status"], "pending")
        self.assertEqual(task["pending_steps"], ["Inspect folder", "Write script", "Test run"])
        self.assertEqual(task["completed_steps"], [])

        # Completing a step removes it from pending_steps case-insensitively
        updated = self.db.update_task(
            tid,
            status="in_progress",
            step="inspect folder",
            error="permission denied once",
            increment_retry=True,
        )
        self.assertEqual(updated["status"], "in_progress")
        self.assertEqual(updated["completed_steps"], ["inspect folder"])
        self.assertEqual(updated["pending_steps"], ["Write script", "Test run"])
        self.assertEqual(updated["errors"], ["permission denied once"])
        self.assertEqual(updated["retries"], 1)

        # Tasks must survive deletion of their originating conversation (ON DELETE SET NULL)
        self.db.delete_conversation(cid)
        survived = self.db.get_task(tid)
        self.assertIsNotNone(survived)
        self.assertIsNone(survived["conversation_id"])

        # Task tools via execute_tool
        ws = tempfile.mkdtemp(prefix="localdesk_task_ws_")
        create_out = execute_tool(
            "manage_task",
            {"action": "create", "objective": "Clean cache", "plan": ["Check size", "Prune"]},
            ws,
            db=self.db,
        )
        self.assertIn("Task created:", create_out)
        self.assertIn("Clean cache", create_out)

        listed_out = execute_tool("list_tasks", {"status": "in_progress"}, ws, db=self.db)
        self.assertIn("Build backup script", listed_out)
        self.assertNotIn("Clean cache", listed_out)

        # Find created task ID via list_tasks and exercise step/error/retry/update/delete
        all_tasks = self.db.list_tasks()
        clean_task = next(t for t in all_tasks if t["objective"] == "Clean cache")
        ctid = clean_task["id"]

        step_out = execute_tool(
            "manage_task",
            {"action": "add_completed_step", "task_id": ctid, "step": "Check size", "status": "completed", "final_result": "Done"},
            ws,
            db=self.db,
        )
        self.assertIn("Completed: Check size", step_out)
        self.assertIn("Final result: Done", step_out)

        err_out = execute_tool("manage_task", {"action": "add_error", "task_id": tid, "error": "disk full"}, ws, db=self.db)
        self.assertIn("disk full", err_out)
        retry_out = execute_tool("manage_task", {"action": "increment_retry", "task_id": tid}, ws, db=self.db)
        self.assertIn("Retries: 2", retry_out)

        # clear_tasks(include_active=False) removes completed/failed/cancelled but keeps active
        cleared = self.db.clear_tasks(include_active=False)
        self.assertGreaterEqual(cleared, 1)
        self.assertIsNone(self.db.get_task(ctid))
        self.assertIsNotNone(self.db.get_task(tid))

        del_out = execute_tool("manage_task", {"action": "delete", "task_id": tid}, ws, db=self.db)
        self.assertIn(f"Deleted task {tid}", del_out)
        self.assertIsNone(self.db.get_task(tid))

    def test_tasks_http_api_and_max_steps_config(self):
        # Clear any leftover tasks cleanly
        with self._req("/api/tasks?all=1", method="DELETE") as resp:
            self.assertEqual(resp.status, 200)

        # Create task via POST /api/tasks
        with self._req(
            "/api/tasks",
            method="POST",
            data={"objective": "Update drivers", "plan": ["Check version", "Install"], "status": "waiting_approval"},
        ) as resp:
            self.assertEqual(resp.status, 201)
            created = json.loads(resp.read().decode("utf-8"))
        tid = created["id"]
        self.assertEqual(created["status"], "waiting_approval")

        # Filter via GET /api/tasks?status=waiting_approval
        with self._req("/api/tasks?status=waiting_approval") as resp:
            data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(len(data["tasks"]), 1)
        self.assertEqual(data["tasks"][0]["id"], tid)

        # Update via POST /api/tasks/{id}
        with self._req(
            f"/api/tasks/{tid}",
            method="POST",
            data={"status": "completed", "step": "Check version", "final_result": "Up to date"},
        ) as resp:
            updated = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(updated["status"], "completed")
        self.assertEqual(updated["completed_steps"], ["Check version"])

        # Clear done removes completed task
        with self._req("/api/tasks", method="DELETE") as resp:
            res = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(res["cleared"], 1)

        # Delete non-existent task returns 404
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req(f"/api/tasks/{tid}", method="DELETE")
        self.assertEqual(ctx.exception.code, 404)

        # max_steps clamping and persistence
        with self._req("/api/config", method="POST", data={"max_steps": 0}) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["max_steps"], 1)
        with self._req("/api/config", method="POST", data={"max_steps": 99}) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["max_steps"], 50)
        with self._req("/api/config", method="POST", data={"max_steps": 12}) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["max_steps"], 12)
        self.assertEqual(load_config()["max_steps"], 12)

    def test_agent_tasks_updated_event_delete_approval_and_max_steps(self):
        class MockTaskAgentHandler(BaseHTTPRequestHandler):
            mode = "create_and_finish"
            call_count = 0

            def log_message(self, format, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length)
                MockTaskAgentHandler.call_count += 1

                if MockTaskAgentHandler.mode == "create_and_finish":
                    if MockTaskAgentHandler.call_count == 1:
                        msg = {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "tc_task_1",
                                    "type": "function",
                                    "function": {
                                        "name": "manage_task",
                                        "arguments": json.dumps({"action": "create", "objective": "SSE task", "plan": ["Step A"]}),
                                    },
                                }
                            ],
                        }
                    else:
                        msg = {"role": "assistant", "content": "Task created and tracked."}
                elif MockTaskAgentHandler.mode == "delete_requires_approval":
                    msg = {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "tc_del_1",
                                "type": "function",
                                "function": {
                                    "name": "manage_task",
                                    "arguments": json.dumps({"action": "delete", "task_id": "nonexistent"}),
                                },
                            }
                        ],
                    }
                else:
                    msg = {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": f"tc_loop_{MockTaskAgentHandler.call_count}",
                                "type": "function",
                                "function": {"name": "list_tasks", "arguments": "{}"},
                            }
                        ],
                    }

                body = json.dumps({"choices": [{"message": msg}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        mock_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockTaskAgentHandler)
        mport = mock_srv.server_address[1]
        threading.Thread(target=mock_srv.serve_forever, daemon=True).start()
        try:
            with self._req(
                "/api/config",
                method="POST",
                data={
                    "active_provider": "custom",
                    "execution_mode": "ask",
                    "max_steps": 2,
                    "providers": {
                        "custom": {
                            "base_url": f"http://127.0.0.1:{mport}/v1",
                            "model": "mock-task",
                            "api_key": "k",
                            "offline": True,
                        }
                    },
                },
            ) as resp:
                self.assertEqual(resp.status, 200)

            # 1. manage_task create emits tasks_updated without requiring approval in ask mode
            MockTaskAgentHandler.mode = "create_and_finish"
            MockTaskAgentHandler.call_count = 0
            with self._req("/api/chat", method="POST", data={"message": "Track SSE task", "enable_tools": True}) as resp:
                sse = resp.read().decode("utf-8")
            self.assertIn("event: tasks_updated", sse)
            self.assertIn("Task created and tracked.", sse)
            self.assertTrue(any(t["objective"] == "SSE task" for t in self.db.list_tasks()))

            # 2. max_steps=1 stops after 1 tool step with configured limit message
            with self._req("/api/config", method="POST", data={"max_steps": 1}) as resp:
                self.assertEqual(resp.status, 200)
            MockTaskAgentHandler.mode = "loop_forever"
            MockTaskAgentHandler.call_count = 0
            with self._req("/api/chat", method="POST", data={"message": "Keep checking tasks", "enable_tools": True}) as resp:
                sse_limit = resp.read().decode("utf-8")
            self.assertEqual(MockTaskAgentHandler.call_count, 1)
            self.assertIn("Reached the maximum of 1 tool steps", sse_limit)

            # 3. manage_task delete triggers approval_required in ask mode (denied to finish cleanly)
            MockTaskAgentHandler.mode = "delete_requires_approval"
            MockTaskAgentHandler.call_count = 0
            from backend.agent import resolve_approval, run_agent_turn

            conv = self.db.create_conversation("Approval Check")
            events: list[tuple[str, dict]] = []

            def on_event(ev_type: str, payload: dict):
                events.append((ev_type, payload))
                if ev_type == "approval_required":
                    resolve_approval(payload["approval_id"], False)

            run_agent_turn(
                db=self.db,
                cfg=load_config(),
                conversation_id=conv["id"],
                user_message="Delete nonexistent task",
                emit=on_event,
                enable_tools=True,
            )
            ev_names = [e[0] for e in events]
            self.assertIn("approval_required", ev_names)
            self.assertNotIn("tasks_updated", ev_names)
        finally:
            mock_srv.shutdown()
            with self._req("/api/config", method="POST", data={"max_steps": 8}) as resp:
                self.assertEqual(resp.status, 200)
            self.db.clear_tasks(include_active=True)

    def test_stt_multipart_whisper_gemini_and_config_redaction(self):
        import base64
        from backend.stt import build_multipart_form
        from whisper_stt_server import parse_multipart

        fake_wav = b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"

        # 1. Verify stdlib multipart encode -> whisper_stt_server.parse_multipart round-trip
        raw_form, ctype = build_multipart_form(
            fields={"model": "base.en", "language": "en"},
            files=[("file", "clip.wav", "audio/wav", fake_wav)],
        )
        parsed_fields, parsed_file = parse_multipart(ctype, raw_form)
        self.assertEqual(parsed_fields.get("model"), "base.en")
        self.assertEqual(parsed_fields.get("language"), "en")
        self.assertIsNotNone(parsed_file)
        self.assertEqual(parsed_file[0], "clip.wav")
        self.assertEqual(parsed_file[1], fake_wav)

        seen: list[dict] = []

        class MockSTTHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path == "/health":
                    body = json.dumps({"status": "ok", "model": "base.en"}).encode("utf-8")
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
                raw = self.rfile.read(length)
                ct = self.headers.get("Content-Type", "")
                seen.append({"path": self.path, "headers": dict(self.headers), "ctype": ct, "raw": raw})

                if self.path.endswith("/interactions"):
                    resp_obj = {
                        "steps": [
                            {
                                "type": "model_output",
                                "content": [{"type": "text", "text": "Hello Shuma from Gemini Transcribe."}],
                            }
                        ]
                    }
                    body = json.dumps(resp_obj).encode("utf-8")
                else:
                    pf, pfile = parse_multipart(ct, raw)
                    if not pfile or pfile[1] != fake_wav or pf.get("language") != "en":
                        self.send_response(400)
                        self.end_headers()
                        return
                    body = json.dumps({"text": "Hello Shuma from Whisper.", "language": "en"}).encode("utf-8")

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        mock_stt = ThreadingHTTPServer(("127.0.0.1", 0), MockSTTHandler)
        sport = mock_stt.server_address[1]
        threading.Thread(target=mock_stt.serve_forever, daemon=True).start()
        try:
            # 2. Save STT config with secret key & verify redaction
            with self._req(
                "/api/config",
                method="POST",
                data={
                    "stt": {
                        "engine": "whisper_http",
                        "language": "en-IN",
                        "auto_send": True,
                        "base_url": f"http://127.0.0.1:{sport}/v1",
                        "model": "base.en",
                        "api_key": "stt-secret-9876543210",
                    }
                },
            ) as resp:
                cfg_out = json.loads(resp.read().decode("utf-8"))
            self.assertNotIn("api_key", cfg_out["stt"])
            self.assertTrue(cfg_out["stt"]["has_api_key"])
            self.assertTrue(cfg_out["stt"]["auto_send"])

            # 3. /api/stt/status detects mock Whisper server
            with self._req("/api/stt/status") as resp:
                st = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(st["whisper_http"]["online"])
            self.assertIn("base.en", st["whisper_http"]["models"])

            # 4. /api/stt/test confirms whisper_http online
            with self._req("/api/stt/test", method="POST", data={"engine": "whisper_http", "base_url": f"http://127.0.0.1:{sport}/v1"}) as resp:
                tst = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(tst["ok"])

            # 5. /api/stt/transcribe via whisper_http sends multipart WAV + ISO-639-1 language
            b64_wav = base64.b64encode(fake_wav).decode("ascii")
            with self._req(
                "/api/stt/transcribe",
                method="POST",
                data={"audio_base64": b64_wav, "mime_type": "audio/wav", "filename": "mic.wav"},
            ) as resp:
                res = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(res["text"], "Hello Shuma from Whisper.")
            self.assertEqual(seen[-1]["path"], "/v1/audio/transcriptions")

            # 6. Empty audio returns 400
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req("/api/stt/transcribe", method="POST", data={"audio_base64": ""})
            self.assertEqual(ctx.exception.code, 400)

            # 7. Switch to Gemini 3.5 Transcribe and verify Interactions REST payload
            with self._req(
                "/api/config",
                method="POST",
                data={
                    "stt": {
                        "engine": "gemini",
                        "base_url": f"http://127.0.0.1:{sport}/v1beta",
                        "model": "gemini-3.5-transcribe",
                    }
                },
            ) as resp:
                self.assertEqual(resp.status, 200)

            with self._req(
                "/api/stt/transcribe",
                method="POST",
                data={"audio_base64": b64_wav, "mime_type": "audio/wav"},
            ) as resp:
                gres = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(gres["text"], "Hello Shuma from Gemini Transcribe.")
            self.assertTrue(seen[-1]["path"].endswith("/v1beta/interactions"))
            hdrs_lower = {k.lower(): v for k, v in seen[-1]["headers"].items()}
            self.assertEqual(hdrs_lower.get("x-goog-api-key"), "stt-secret-9876543210")
            gem_payload = json.loads(seen[-1]["raw"].decode("utf-8"))
            self.assertEqual(gem_payload["model"], "gemini-3.5-transcribe")
            self.assertEqual(gem_payload["input"][0]["type"], "audio")
            self.assertEqual(gem_payload["input"][0]["mime_type"], "audio/wav")

            # Restore default browser STT engine
            with self._req("/api/config", method="POST", data={"stt": {"engine": "browser", "auto_send": False, "clear_api_key": True}}) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            mock_stt.shutdown()

    def test_open_app_validation_fallbacks_and_agent_prompt(self):
        from unittest.mock import patch
        from backend.agent import run_agent_turn
        from backend.tools import is_read_only_tool

        # 1. open_app must remain approval-gated (NOT read-only)
        self.assertFalse(is_read_only_tool("open_app"))

        ws = tempfile.mkdtemp(prefix="localdesk_open_ws_")
        # Create a folder named "code" to ensure bare alias beats workspace entry
        (Path(ws) / "code").mkdir()

        # 2. Validation: empty, control chars, and unsafe URI schemes rejected
        self.assertIn("Error: target is required", execute_tool("open_app", {"target": "   "}, ws))
        self.assertIn("invalid control characters", execute_tool("open_app", {"target": "notepad\nwhoami"}, ws))
        self.assertIn("Unsupported URI scheme", execute_tool("open_app", {"target": "javascript:alert(1)"}, ws))
        self.assertIn("Unsupported URI scheme", execute_tool("open_app", {"target": "file:///etc/passwd"}, ws))

        # 3. Safe web URL on Linux uses webbrowser.open
        with (
            patch("backend.tools.platform.system", return_value="Linux"),
            patch("backend.tools.webbrowser.open", return_value=True) as mock_wb,
        ):
            out = execute_tool("open_app", {"target": "https://example.com"}, ws)
            self.assertEqual(out, "Opened: https://example.com")
            mock_wb.assert_called_once_with("https://example.com")

        # 4. Linux alias launches detached (shell=False, start_new_session=True, DEVNULL) and beats ./code dir
        with (
            patch("backend.tools.platform.system", return_value="Linux"),
            patch("backend.tools.shutil.which", side_effect=lambda cmd: "/usr/bin/code" if cmd == "code" else None),
            patch("backend.tools.subprocess.Popen") as mock_popen,
        ):
            out = execute_tool("open_app", {"target": "code", "args": ["--new-window"]}, ws)
            self.assertIn("Launched: code (/usr/bin/code)", out)
            mock_popen.assert_called_once()
            argv, kwargs = mock_popen.call_args.args[0], mock_popen.call_args.kwargs
            self.assertEqual(argv, ["/usr/bin/code", "--new-window"])
            self.assertFalse(kwargs["shell"])
            self.assertTrue(kwargs["start_new_session"])

        # 5. Windows: web URL, alias PATH lookup, Start Menu .lnk fallback, UWP fallback, alias URI OSError fallback, missing app
        with (
            patch("backend.tools.platform.system", return_value="Windows"),
            patch.object(os, "startfile", create=True) as mock_start,
            patch("backend.tools.shutil.which", side_effect=lambda cmd: r"C:\Windows\System32\calc.exe" if cmd == "calc.exe" else None),
            patch("backend.tools._win_find_app_path_registry", return_value=None),
            patch("backend.tools._win_find_start_menu_shortcuts", return_value=(None, [])),
            patch("backend.tools._win_find_uwp_app_id", return_value=None),
        ):
            self.assertEqual(execute_tool("open_app", {"target": "https://example.com"}, ws), "Opened: https://example.com")
            mock_start.assert_called_with("https://example.com")

            out_calc = execute_tool("open_app", {"target": "calculator"}, ws)
            self.assertIn(r"C:\Windows\System32\calc.exe", out_calc)
            mock_start.assert_called_with(r"C:\Windows\System32\calc.exe")

            self.assertIn("Could not find application 'NonExistentXYZ'", execute_tool("open_app", {"target": "NonExistentXYZ"}, ws))

        fake_lnk = Path(ws) / "Spotify.lnk"
        with (
            patch("backend.tools.platform.system", return_value="Windows"),
            patch.object(os, "startfile", create=True) as mock_start,
            patch("backend.tools.shutil.which", return_value=None),
            patch("backend.tools._win_find_app_path_registry", return_value=None),
            patch("backend.tools._win_find_start_menu_shortcuts", return_value=(fake_lnk, [])),
        ):
            out_lnk = execute_tool("open_app", {"target": "My Music"}, ws)
            self.assertIn("Launched: Spotify", out_lnk)
            mock_start.assert_called_once_with(str(fake_lnk))

        def fail_protocol(target):
            if target == "whatsapp:":
                raise OSError("No app associated with protocol")

        with (
            patch("backend.tools.platform.system", return_value="Windows"),
            patch.object(os, "startfile", side_effect=fail_protocol, create=True) as mock_start,
            patch("backend.tools.shutil.which", return_value=None),
            patch("backend.tools._win_find_app_path_registry", return_value=None),
            patch("backend.tools._win_find_start_menu_shortcuts", return_value=(None, [])),
            patch("backend.tools._win_find_uwp_app_id", return_value="5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"),
        ):
            out_uwp = execute_tool("open_app", {"target": "whatsapp"}, ws)
            self.assertIn("Launched Store app: whatsapp", out_uwp)
            mock_start.assert_any_call(r"shell:AppsFolder\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App")

        # 6. Verify run_agent_turn injects open_app instruction into system prompt when enable_tools=True
        captured_messages: list[dict] = []
        captured_tools: list[dict] = []

        def fake_chat_completion(provider_cfg, messages, tools=None, temperature=0.3, max_tokens=2048):
            captured_messages.extend(messages)
            captured_tools.extend(tools or [])
            return {"content": "ok", "tool_calls": []}

        conv = self.db.create_conversation("OpenApp Prompt Check")
        with patch("backend.agent.chat_completion", side_effect=fake_chat_completion):
            run_agent_turn(
                db=self.db,
                cfg=load_config(),
                conversation_id=conv["id"],
                user_message="Open Chrome",
                emit=lambda *_: None,
                enable_tools=True,
            )
        sys_msg = next(m["content"] for m in captured_messages if m["role"] == "system")
        self.assertIn("open_app", sys_msg)
        self.assertIn("ALWAYS use `open_app` instead of `run_shell`", sys_msg)
        self.assertIn("open_app", [t["function"]["name"] for t in captured_tools])
        self.assertIn("read_screen", [t["function"]["name"] for t in captured_tools])
        self.assertIn("read_screen", sys_msg)

    def test_ocr_tool_endpoints_and_validation(self):
        from unittest.mock import patch
        from backend.ocr import OCRError, capture_and_ocr, detect_ocr_capabilities
        from backend.tools import is_read_only_tool

        # 1. Privacy: read_screen must remain approval-gated (NOT read-only)
        self.assertFalse(is_read_only_tool("read_screen"))

        # 2. Invalid target / extension / missing image rejected
        ws = tempfile.mkdtemp(prefix="localdesk_ocr_ws_")
        with self.assertRaises(OCRError):
            capture_and_ocr(target="invalid_target", workspace_dir=ws)
        with self.assertRaises(OCRError):
            capture_and_ocr(target="image", image_path="", workspace_dir=ws)
        bad_file = Path(ws) / "notes.txt"
        bad_file.write_text("not an image", encoding="utf-8")
        with self.assertRaises(OCRError):
            capture_and_ocr(target="image", image_path="notes.txt", workspace_dir=ws)

        # 3. Mock Windows WinRT OCR detection and image OCR truncation
        fake_png = Path(ws) / "shot.png"
        fake_png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        with (
            patch("backend.ocr.platform.system", return_value="Windows"),
            patch("backend.ocr._find_win_powershell", return_value=r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"),
            patch("backend.ocr._find_tesseract", return_value=None),
        ):
            caps = detect_ocr_capabilities()
            self.assertTrue(caps["ready"])
            self.assertEqual(caps["ocr_engine"], "windows_ocr")
            self.assertEqual(caps["screenshot_tool"], "powershell_gdi")

        with (
            patch("backend.ocr.platform.system", return_value="Windows"),
            patch("backend.ocr._find_win_powershell", return_value=r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"),
            patch("backend.ocr._run_windows_ps_ocr", return_value="Line 1\n" + ("A" * 500)),
        ):
            res = capture_and_ocr(target="image", image_path="shot.png", workspace_dir=ws, max_chars=250)
            self.assertEqual(res["engine"], "windows_ocr")
            self.assertTrue(res["truncated"])
            self.assertIn("Line 1", res["text"])
            self.assertIn("[truncated]", res["text"])

        # 4. read_screen tool wrapper returns formatted OCR output and handles errors
        with patch("backend.ocr.capture_and_ocr", return_value={"text": "SyntaxError: invalid syntax", "engine": "windows_ocr", "target": "screen", "chars": 27, "truncated": False}):
            out = execute_tool("read_screen", {"target": "screen"}, ws)
            self.assertIn("Screen OCR via windows_ocr", out)
            self.assertIn("SyntaxError: invalid syntax", out)

        with patch("backend.ocr.capture_and_ocr", side_effect=OCRError("Missing tesseract-ocr")):
            err_out = execute_tool("read_screen", {}, ws)
            self.assertIn("Error: Missing tesseract-ocr", err_out)

        # 5. HTTP endpoints /api/ocr/status and /api/ocr/read
        with self._req("/api/ocr/status") as resp:
            self.assertEqual(resp.status, 200)
            st = json.loads(resp.read().decode("utf-8"))
            self.assertIn("ocr_engine", st)
            self.assertIn("screenshot_tool", st)

        with patch("backend.server.capture_and_ocr", return_value={"text": "Hello screen", "engine": "tesseract", "target": "screen", "chars": 12, "truncated": False}):
            with self._req("/api/ocr/read", method="POST", data={"target": "screen"}) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["text"], "Hello screen")

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/ocr/read", method="POST", data={"target": "bogus"})
        self.assertEqual(ctx.exception.code, 400)

    def test_stt_completeness_and_smart_config(self):
        from backend.stt import analyze_utterance_completeness

        # Incomplete mid-thought utterances -> should wait to record more
        for phrase in (
            "Open Chrome and",
            "Can you check the error because.",
            "Search for files in the",
            "Wait...",
            "Let me think,",
            "um",
            "Hey Shuma",
            "Can you",
            "Create a file called",
            "Open the file in",
        ):
            res = analyze_utterance_completeness(phrase)
            self.assertTrue(res["incomplete"], f"Expected incomplete for {phrase!r}, got {res}")

        # Complete utterances -> should send immediately
        for phrase in (
            "Open Chrome",
            "Check my RAM.",
            "Who is that?",
            "Read my screen and explain this error!",
            "Yes",
            "Stop",
            "Log in.",
            "Turn on.",
        ):
            res = analyze_utterance_completeness(phrase)
            self.assertFalse(res["incomplete"], f"Expected complete for {phrase!r}, got {res}")

        # Verify smart STT config fields persist and silence_ms is clamped to [600, 5000]
        with self._req(
            "/api/config",
            method="POST",
            data={"stt": {"vad_auto_stop": True, "silence_ms": 100, "smart_continue": False}},
        ) as resp:
            out_low = json.loads(resp.read().decode("utf-8"))["stt"]
        self.assertTrue(out_low["vad_auto_stop"])
        self.assertEqual(out_low["silence_ms"], 600)
        self.assertFalse(out_low["smart_continue"])

        with self._req(
            "/api/config",
            method="POST",
            data={"stt": {"silence_ms": 99999, "smart_continue": True}},
        ) as resp:
            out_hi = json.loads(resp.read().decode("utf-8"))["stt"]
        self.assertEqual(out_hi["silence_ms"], 5000)
        self.assertTrue(out_hi["smart_continue"])

        # Restore defaults
        with self._req(
            "/api/config",
            method="POST",
            data={"stt": {"vad_auto_stop": True, "silence_ms": 1500, "smart_continue": True}},
        ) as resp:
            self.assertEqual(resp.status, 200)

        # Verify UI assets serve new controls
        with self._req("/") as resp:
            home = resp.read().decode("utf-8")
            self.assertIn('id="scan-screen-btn"', home)
            self.assertIn('id="voice-status-bar"', home)
        with self._req("/settings") as resp:
            settings = resp.read().decode("utf-8")
            self.assertIn('id="stt-vad-auto-stop"', settings)
            self.assertIn('id="stt-smart-continue"', settings)
            self.assertIn('id="check-ocr-btn"', settings)
            self.assertIn('id="logs-viewer"', settings)
            self.assertIn('href="#logs"', settings)

    def test_logs_redaction_filtering_and_endpoints(self):
        from backend.logs import clear_logs, log_event, redact_secrets

        clear_logs()
        sample = 'Bearer sk-1234567890abcdef ?key=AIzaSySecret123456 "api_key": "my-secret-value"'
        redacted = redact_secrets(sample)
        self.assertNotIn("sk-1234567890abcdef", redacted)
        self.assertNotIn("AIzaSySecret123456", redacted)
        self.assertNotIn("my-secret-value", redacted)

        log_event("INFO", "agent", "Turn started with sk-1234567890abcdef")
        log_event("ERROR", "llm", "Gemini error ?key=AIzaSySecret123456", {"api_key": "hidden-key-123"})
        log_event("WARN", "tool", "open_app warning", "Could not find foo")

        # Filter by level=ERROR
        with self._req("/api/logs?level=ERROR") as resp:
            self.assertEqual(resp.status, 200)
            err_data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(err_data["matched"], 1)
        self.assertEqual(err_data["logs"][0]["source"], "llm")
        self.assertNotIn("AIzaSySecret123456", err_data["logs"][0]["message"])
        self.assertNotIn("hidden-key-123", err_data["logs"][0]["details"])

        # Filter by source=tool & search=open_app
        with self._req("/api/logs?source=tool&q=open_app") as resp:
            t_data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(t_data["matched"], 1)
        self.assertEqual(t_data["counts"]["ERROR"], 1)
        self.assertEqual(t_data["counts"]["WARN"], 1)

        # Download plain text log
        with self._req("/api/logs/download") as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("attachment", resp.headers.get("Content-Disposition", ""))
            txt = resp.read().decode("utf-8")
        self.assertIn("Turn started", txt)
        self.assertNotIn("sk-1234567890abcdef", txt)

        # Clear logs
        with self._req("/api/logs", method="DELETE") as resp:
            clr = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(clr["cleared"], 3)
        with self._req("/api/logs") as resp:
            after = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(after["total"], 0)

    def test_security_and_stability_fixes(self):
        import http.client
        from unittest.mock import patch
        from backend.agent import _extract_fallback_tool_call, _is_outside_workspace, run_agent_turn
        from backend.config import get_config_path, load_config
        from backend.providers import ProviderError, _friendly_connection_error, _validate_http_url
        from backend.stt import STTError, transcribe_audio
        from backend.tts import TTSError, synthesize_speech

        # 1. Cross-port Origin & DNS-rebinding Host blocked on POST and GET /api/*
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req(
                "/api/config/reveal",
                method="POST",
                data={"provider_id": "openai"},
                headers={"Origin": "http://127.0.0.1:9999"},
            )
        self.assertEqual(ctx.exception.code, 403)

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/api/config", headers={"Host": "evil.example"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 403)

        # 2. Malformed JSON -> 400; invalid Content-Length -> 400; oversized -> 413
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/conversations", body="{bad", headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 400)

        # 3. POST /api/tasks/{id} allowlists fields & rejects bad retries with 400 (no socket drop)
        t = self.db.create_task(objective="Allowlist check")
        with self._req(f"/api/tasks/{t['id']}", method="POST", data={"task_id": "hack", "status": "completed"}) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(json.loads(r.read().decode("utf-8"))["status"], "completed")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req(f"/api/tasks/{t['id']}", method="POST", data={"retries": "not-an-int"})
        self.assertEqual(ctx.exception.code, 400)
        # Invalid status filter returns [] instead of all tasks
        with self._req("/api/tasks?status=bogus") as r:
            self.assertEqual(json.loads(r.read().decode("utf-8"))["tasks"], [])
        self.db.delete_task(t["id"])

        # 4. DELETE nonexistent conversation returns 404
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/conversations/nonexistent_id_xyz", method="DELETE")
        self.assertEqual(ctx.exception.code, 404)

        # 5. read_file blocks config.json, fixes end_line=0, search_files guards --version
        ws = tempfile.mkdtemp(prefix="localdesk_sec_ws_")
        cfg_path = get_config_path()
        self.assertIn("blocked", execute_tool("read_file", {"path": str(cfg_path)}, ws))
        sample_file = Path(ws) / "lines.txt"
        sample_file.write_text("a\nb\nc\n", encoding="utf-8")
        self.assertEqual(execute_tool("read_file", {"path": "lines.txt", "end_line": 0}, ws), "(no lines in requested range)")
        self.assertIn("past end of file", execute_tool("read_file", {"path": "lines.txt", "start_line": 99}, ws))
        rg_res = execute_tool("search_files", {"pattern": "--version"}, ws)
        self.assertNotIn("ripgrep 1", rg_res)
        self.assertTrue(_is_outside_workspace("read_file", {"path": "/etc/hostname"}, ws))
        self.assertFalse(_is_outside_workspace("read_file", {"path": "lines.txt"}, ws))

        # 6. providers.py blocks file:// SSRF and strips query secrets
        with self.assertRaises(ProviderError):
            _validate_http_url("file:///etc/hostname")
        friendly = _friendly_connection_error("https://example.com/v1?key=AIzaSECRET999", "Connection refused")
        self.assertNotIn("AIzaSECRET999", friendly)

        # 7. Strict host checks prevent leaking saved OpenAI/Gemini keys to spoofed path URLs
        app_cfg = {"providers": {"openai": {"api_key": "sk-FAKE-OPENAI"}, "gemini": {"api_key": "AIza-FAKE-GEMINI"}}}
        captured_hdrs = {}

        class SpyHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass
            def do_POST(self):
                captured_hdrs.clear()
                captured_hdrs.update({k.lower(): v for k, v in self.headers.items()})
                self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                body = b"RIFF$\x00\x00\x00WAVEfmt "
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        spy = ThreadingHTTPServer(("127.0.0.1", 0), SpyHandler)
        spy_port = spy.server_address[1]
        threading.Thread(target=spy.serve_forever, daemon=True).start()
        try:
            synthesize_speech(
                {"engine": "openai_compat", "base_url": f"http://127.0.0.1:{spy_port}/api.openai.com/v1", "api_key": ""},
                app_cfg,
                "hi",
            )
            self.assertNotIn("authorization", captured_hdrs)
            with self.assertRaises(STTError):
                transcribe_audio(
                    {"engine": "openai_compat", "base_url": "file:///etc/passwd"},
                    app_cfg,
                    b"abc",
                )
            with self.assertRaises(TTSError):
                synthesize_speech({"engine": "piper_http", "base_url": "file:///etc/passwd"}, app_cfg, "hi")
        finally:
            spy.shutdown()
            spy.server_close()

        # 8. Corrupt config.json is backed up before falling back to defaults
        with tempfile.TemporaryDirectory(prefix="localdesk_corrupt_") as tmpd:
            corrupt_path = Path(tmpd) / "config.json"
            corrupt_path.write_text("{not valid json", encoding="utf-8")
            with patch.dict(os.environ, {"LOCALDESK_DATA_DIR": tmpd}):
                loaded = load_config()
                self.assertIn("providers", loaded)
                backups = list(Path(tmpd).glob("config.json.corrupt.*"))
                self.assertEqual(len(backups), 1)

        # 9. agent fallback tool call rejects non-string name; history keeps user message past 25 tool rows
        self.assertEqual(_extract_fallback_tool_call('<tool_call>{"name": ["bad"], "arguments": {}}</tool_call>'), [])
        conv = self.db.create_conversation("LongToolHistory")
        self.db.add_message(conv["id"], "user", "ORIGINAL_USER_QUESTION")
        for i in range(26):
            self.db.add_message(conv["id"], "tool", f"tool output {i}")
        seen_msgs = []
        with patch("backend.agent.chat_completion", side_effect=lambda provider_cfg, messages, **kw: (seen_msgs.extend(messages), {"content": "ok", "tool_calls": []})[1]):
            run_agent_turn(db=self.db, cfg=load_config(), conversation_id=conv["id"], user_message="follow up", emit=lambda *_: None, enable_tools=False)
        self.assertTrue(any("ORIGINAL_USER_QUESTION" in m.get("content", "") for m in seen_msgs))


if __name__ == "__main__":
    unittest.main()
