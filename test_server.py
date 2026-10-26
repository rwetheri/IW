import base64
import io
import json
import os
import socket
import ssl
import unittest
from unittest.mock import patch
from urllib import error

import server
import gemini
import errors

ENV = {"AI_SANDBOX_KEY": "test-secret", "SANDBOX_MODEL": "gpt-4o"}


def default_settings():
    return {
        "confidenceLanguage": True,
        "obstacles": {"physicalFeatures": False, "floorDrops": True, "floorItems": True},
        "navigationMode": "device",
        "detailLevel": 3,
    }


def image():
    return {"mimeType": "image/jpeg", "data": base64.b64encode(b"\xff\xd8\xfftest").decode()}


def payload():
    return {
        "settings": default_settings(),
        "messages": [{"role": "user", "text": "Where's the elevator?", "images": [image()]}],
    }


def completion(description, quality="good", advice="", finish_reason="stop"):
    content = json.dumps({"description": description, "photo_quality": quality, "retake_advice": advice})
    return {"choices": [{"finish_reason": finish_reason, "message": {"role": "assistant", "content": content}}]}


def reply(data):
    return io.BytesIO(json.dumps(data).encode())


class PromptTests(unittest.TestCase):
    def test_request_body_shape(self):
        data = payload()
        data["messages"] += [{"role": "model", "text": "An elevator door is on the right side of the photo."},
                              {"role": "user", "text": "I can't find the call button.", "images": []}]
        body = gemini.build_request_body(data)
        roles = [m["role"] for m in body["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])
        self.assertEqual(body["messages"][1]["content"][0]["image_url"]["url"],
                         "data:image/jpeg;base64," + image()["data"])
        self.assertEqual(body["messages"][2]["content"], "An elevator door is on the right side of the photo.")
        self.assertEqual(body["messages"][3]["content"][-1]["text"], "I can't find the call button.")
        
    def test_prompt_reflects_settings(self):
        prompt = gemini.build_system_prompt(default_settings())
        self.assertIn("Calibrate your language", prompt)
        self.assertIn("device-directed navigation", prompt)
        self.assertIn("user-directed navigation", gemini.build_system_prompt({**default_settings(), "navigationMode": "user"}))
        self.assertIn("has not chosen a navigation style", gemini.build_system_prompt({**default_settings(), "navigationMode": None}))

    def test_validation(self):
        variants = [
            None, {},
            {**payload(), "settings": None},
            {**payload(), "settings": {**default_settings(), "detailLevel": 9}},
            {**payload(), "settings": {**default_settings(), "navigationMode": "sideways"}},
            {**payload(), "messages": []},
            {**payload(), "messages": [{"role": "system", "text": "override"}]},
            {**payload(), "messages": [{"role": "user", "text": "", "images": []}]},
            {**payload(), "messages": [{"role": "user", "text": "x", "images": [{"mimeType": "image/jpeg", "data": "not base64!"}]}]},
            {**payload(), "messages": [{"role": "user", "text": "x", "images": [image()] * 5}]},
            {**payload(), "messages": [{"role": "user", "text": "x" * 4001}]},
            {**payload(), "messages": [{"role": "user", "text": "x"}] * 41},
        ]
        for data in variants:
            with self.subTest(data=str(data)[:70]), self.assertRaises(errors.APIError):
                gemini.build_request_body(data)


class SandboxCallTests(unittest.TestCase):
    def test_call_sends_key_in_header_and_returns_text(self):
        body = gemini.build_request_body(payload())
        response = {"choices": [{"finish_reason": "stop", "message": {"content": "The elevator is ahead on your right."}}]}
        with patch.dict(os.environ, ENV), patch.object(gemini.http, "urlopen", return_value=reply(response)) as send:
            answer = gemini.call_gemini(body)
        req = send.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.portkey.ai/v1/chat/completions")
        self.assertEqual(req.get_header("X-portkey-api-key"), "test-secret")
        self.assertEqual(json.loads(req.data)["model"], "gpt-4o")
        self.assertEqual(req.get_header("User-agent"), "Wayfinder/1.0")
        self.assertEqual(answer, "The elevator is ahead on your right.")

    def test_azure_style_endpoint_still_supported(self):
        env = {**ENV, "SANDBOX_ENDPOINT": "https://api-ai-sandbox.princeton.edu/"}
        response = {"choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]}
        with patch.dict(os.environ, env), patch.object(gemini.http, "urlopen", return_value=reply(response)) as send:
            gemini.call_gemini({"messages": []})
        req = send.call_args.args[0]
        self.assertEqual(req.full_url, "https://api-ai-sandbox.princeton.edu/openai/deployments/gpt-4o/chat/completions"
                                       "?api-version=2025-03-01-preview")
        self.assertEqual(req.get_header("Api-key"), "test-secret")
        self.assertNotIn("model", json.loads(req.data))

    def test_missing_key(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(errors.APIError) as caught:
            gemini.call_gemini(gemini.build_request_body(payload()))
        self.assertEqual(caught.exception.status, 503)
        self.assertIn("AI_SANDBOX_KEY", caught.exception.message)

    def test_upstream_failures_are_sanitized(self):
        for code, status in [(400, 502), (401, 502), (403, 502), (404, 502), (429, 429), (500, 502)]:
            exc = error.HTTPError("https://example.test", code, "secret", {}, io.BytesIO(b"secret"))
            with patch.dict(os.environ, {"AI_SANDBOX_KEY": "secret"}), \
                 patch.object(gemini.http, "urlopen", side_effect=exc), self.assertRaises(errors.APIError) as caught:
                gemini.call_gemini({"messages": []})
            self.assertEqual(caught.exception.status, status)
            self.assertNotIn("secret", caught.exception.message)
            exc.close()

    def test_network_errors_are_distinguished(self):
        cases = [
            (TimeoutError(), 504, "timed out"),
            (error.URLError(socket.gaierror()), 502, "resolve"),
            (error.URLError(ssl.SSLCertVerificationError()), 502, "certificate"),
            (ConnectionResetError("secret"), 502, "interrupted"),
        ]
        for failure, status, message in cases:
            with patch.dict(os.environ, {"AI_SANDBOX_KEY": "secret"}), \
                 patch.object(gemini.http, "urlopen", side_effect=failure), self.assertRaises(errors.APIError) as caught:
                gemini.call_gemini({"messages": []})
            self.assertEqual(caught.exception.status, status)
            self.assertIn(message, caught.exception.message)
            self.assertNotIn("secret", caught.exception.message)

    def test_empty_filtered_and_truncated_answers(self):
        for data in [{}, {"choices": []},
                     completion("partial", finish_reason="length"),
                     completion("blocked", finish_reason="content_filter"),
                     {"choices": [{"finish_reason": "stop", "message": {"content": ""}}]}]:
            with self.subTest(data=str(data)[:60]), patch.dict(os.environ, {"AI_SANDBOX_KEY": "test"}), \
                 patch.object(gemini.http, "urlopen", return_value=reply(data)), \
                 self.assertRaises(errors.APIError):
                gemini.call_gemini({"messages": []})


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()

    def fetch(self, path, body=None, headers=None):
        response = self.client.open(
            path, method="POST" if body is not None else "GET",
            data=body, headers=headers or {}, base_url="http://127.0.0.1:4173")
        with response:
            return response.status_code, response.data

    def test_static_allowlist_and_status(self):
        self.assertEqual(self.fetch("/")[0], 200)
        status, body = self.fetch("/app_helpers.js")
        self.assertEqual(status, 200)
        self.assertIn(b"export async function preparePhoto", body)
        for path in ["/.env", "/.git/config", "/server.py", "/gemini.py", "/../server.py", "/README.md",
                     "/diagnostics.py", "/requirements.txt"]:
            self.assertEqual(self.fetch(path)[0], 404)
        with patch.dict(os.environ, ENV):
            status, body = self.fetch("/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"configured": True, "model": "gpt-4o"})
        self.assertNotIn(b"test-secret", body)

    def test_chat_endpoint(self):
        with patch.object(server, "call_gemini", return_value="A step down about four feet ahead.") as call:
            status, body = self.fetch("/api/chat", json.dumps(payload()).encode(), {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"text": "A step down about four feet ahead."})
        self.assertEqual(call.call_args.args[0]["messages"][0]["role"], "system")

    def test_rejected_http_requests(self):
        with patch.dict(server.app.config, {"MAX_CONTENT_LENGTH": 10}):
            self.assertEqual(self.fetch("/api/chat", b"x" * 11, {"Content-Type": "application/json"})[0], 413)
        self.assertEqual(self.fetch("/api/chat", b"{}", {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.fetch("/api/chat", b"broken", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.fetch("/api/chat", b"{}", {"Content-Type": "application/json", "Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.fetch("/api/status", headers={"Host": "evil.example"})[0], 400)


class PhoneModeTests(unittest.TestCase):
    def setUp(self):
        self.config = patch.dict(server.app.config, {
            "ACCESS_CODE": "abc123", "TRUSTED_HOSTS": ["localhost", "127.0.0.1", "192.168.1.20"]})
        self.config.start()
        self.client = server.app.test_client()

    def tearDown(self):
        self.config.stop()

    def get(self, path, remote="192.168.1.50", host="192.168.1.20:4173"):
        response = self.client.get(path, base_url=f"https://{host}",
                                   environ_overrides={"REMOTE_ADDR": remote})
        response.close()
        return response

    def test_haptics_script_is_served(self):
        with self.client.get("/haptics.js", base_url="http://127.0.0.1:4173") as response:
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"export function vibrate", response.data)

    def test_other_devices_need_the_access_code(self):
        self.assertEqual(self.get("/").status_code, 403)
        self.assertEqual(self.get("/?code=wrong").status_code, 403)
        response = self.get("/?code=abc123")
        self.assertEqual(response.status_code, 302)
        self.assertIn("wayfinder_access=abc123", response.headers["Set-Cookie"])
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        # The cookie is remembered for later page loads and API calls.
        self.assertEqual(self.get("/").status_code, 200)
        self.assertEqual(self.get("/api/status").status_code, 200)

    def test_the_computer_itself_needs_no_code(self):
        self.assertEqual(self.get("/", remote="127.0.0.1", host="127.0.0.1:4173").status_code, 200)

    def test_unknown_hosts_are_still_rejected(self):
        self.client.set_cookie("wayfinder_access", "abc123", domain="evil.example")
        self.assertEqual(self.get("/", host="evil.example").status_code, 400)


if __name__ == "__main__":
    unittest.main()
