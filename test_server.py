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
import sandbox
import errors

ENV = {"AI_SANDBOX_KEY": "test-secret", "SANDBOX_MODEL": "gpt-4o"}


def default_settings():
    return {
        "confidenceLanguage": True,
        "obstacles": {"physicalFeatures": False, "floorDrops": True, "floorItems": True},
        "retakeAdvice": True,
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
        body = sandbox.build_request_body(data)
        roles = [m["role"] for m in body["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "user"])
        self.assertEqual(body["messages"][1]["content"][0]["image_url"]["url"],
                         "data:image/jpeg;base64," + image()["data"])
        self.assertEqual(body["messages"][2]["content"], "An elevator door is on the right side of the photo.")
        self.assertEqual(body["messages"][3]["content"][-1]["text"], "I can't find the call button.")
        self.assertEqual(body["response_format"], {"type": "json_object"})

    def test_photo_without_text_gets_a_default_question(self):
        data = payload()
        data["messages"][0]["text"] = ""
        body = sandbox.build_request_body(data)
        self.assertEqual(body["messages"][1]["content"][-1]["text"], "Please describe this photo.")

    def test_prompt_is_describe_only_and_reflects_settings(self):
        prompt = sandbox.build_system_prompt(default_settings())
        self.assertIn("You are not a navigator", prompt)
        self.assertIn("Never give movement instructions", prompt)
        self.assertIn("retake", prompt)
        self.assertIn("Calibrate your language", prompt)
        self.assertNotIn("device-directed", prompt)

        self.assertIn("Do not suggest a retake for minor flaws", prompt)
        no_tips = sandbox.build_system_prompt({**default_settings(), "retakeAdvice": False})
        self.assertIn("turned off retake advice", no_tips)

        no_obstacles = {**default_settings(), "obstacles": {"physicalFeatures": False, "floorDrops": False, "floorItems": False}}
        self.assertIn("turned off routine obstacle descriptions", sandbox.build_system_prompt(no_obstacles))

    def test_validation(self):
        variants = [
            None, {},
            {**payload(), "settings": None},
            {**payload(), "settings": {**default_settings(), "detailLevel": 9}},
            {**payload(), "settings": {**default_settings(), "retakeAdvice": "yes"}},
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
                sandbox.build_request_body(data)


class DirectiveTests(unittest.TestCase):
    def test_movement_instructions_are_detected(self):
        for text in [
            "Turn left at the end of the hall.",
            "There is a door ahead. Walk forward about ten feet.",
            "The corridor is clear, then go through the double doors.",
            "You should head toward the elevator.",
            "I recommend taking the stairs on the right.",
            "Your best route is the hallway on the left.",
        ]:
            with self.subTest(text=text):
                self.assertIsNotNone(sandbox.find_directive(text))

    def test_descriptions_and_camera_tips_are_allowed(self):
        for text in [
            "A door is on the right side of the photo, roughly ten feet from the camera.",
            'The sign reads "Exit, turn left" with an arrow pointing left.',
            "Turn the phone slightly to the right to capture the rest of the sign.",
            "Take another photo while holding the phone still.",
            "The hallway continues straight ahead out of the frame.",
            "Steps lead down near the bottom edge of the photo.",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(sandbox.find_directive(text))

    def test_drop_directive_sentences(self):
        text = "A door is on the left. Walk through it. A plant is on the right."
        self.assertEqual(sandbox.drop_directive_sentences(text), "A door is on the left. A plant is on the right.")


class SandboxCallTests(unittest.TestCase):
    def test_describe_sends_key_in_header_and_parses_json(self):
        body = sandbox.build_request_body(payload())
        response = completion("An elevator door is in the center of the photo.", "retake",
                              "Hold the phone a little higher to include the button panel.")
        with patch.dict(os.environ, ENV), patch.object(sandbox.http, "urlopen", return_value=reply(response)) as send:
            answer = sandbox.describe(body)
        req = send.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.portkey.ai/v1/chat/completions")
        self.assertEqual(req.get_header("X-portkey-api-key"), "test-secret")
        self.assertEqual(json.loads(req.data)["model"], "gpt-4o")
        self.assertEqual(req.get_header("User-agent"), "Wayfinder/1.0")
        self.assertEqual(answer, {
            "description": "An elevator door is in the center of the photo.",
            "photoQuality": "retake",
            "retakeAdvice": "Hold the phone a little higher to include the button panel.",
        })

    def test_tips_dropped_unless_photo_needs_retake(self):
        response = completion("A hallway with a door on the left.", "usable", "Tilt the phone up a little.")
        with patch.dict(os.environ, ENV), patch.object(sandbox.http, "urlopen", return_value=reply(response)):
            answer = sandbox.describe(sandbox.build_request_body(payload()))
        self.assertEqual(answer["photoQuality"], "usable")
        self.assertEqual(answer["retakeAdvice"], "")

    def test_directive_triggers_one_rewrite(self):
        body = sandbox.build_request_body(payload())
        first = completion("Walk forward to the elevator.")
        second = completion("An elevator door is about ten feet from the camera, in the center of the photo.")
        with patch.dict(os.environ, ENV), \
             patch.object(sandbox.http, "urlopen", side_effect=[reply(first), reply(second)]) as send:
            answer = sandbox.describe(body)
        self.assertEqual(send.call_count, 2)
        repair = json.loads(send.call_args_list[1].args[0].data)
        self.assertIn("movement instruction", repair["messages"][-1]["content"])
        self.assertEqual(answer["description"], "An elevator door is about ten feet from the camera, in the center of the photo.")

    def test_stubborn_directive_sentences_are_removed(self):
        body = sandbox.build_request_body(payload())
        bad = completion("An elevator is ahead. Walk forward to it.")
        with patch.dict(os.environ, ENV), \
             patch.object(sandbox.http, "urlopen", side_effect=[reply(bad), reply(bad)]):
            answer = sandbox.describe(body)
        self.assertEqual(answer["description"], "An elevator is ahead.")

    def test_plain_text_reply_still_works(self):
        data = {"choices": [{"finish_reason": "stop", "message": {"content": "A hallway with a door on the left."}}]}
        with patch.dict(os.environ, ENV), patch.object(sandbox.http, "urlopen", return_value=reply(data)):
            answer = sandbox.describe(sandbox.build_request_body(payload()))
        self.assertEqual(answer["description"], "A hallway with a door on the left.")
        self.assertEqual(answer["photoQuality"], "none")

    def test_azure_style_endpoint_still_supported(self):
        env = {**ENV, "SANDBOX_ENDPOINT": "https://api-ai-sandbox.princeton.edu/"}
        response = {"choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]}
        with patch.dict(os.environ, env), patch.object(sandbox.http, "urlopen", return_value=reply(response)) as send:
            sandbox.call_sandbox({"messages": []})
        req = send.call_args.args[0]
        self.assertEqual(req.full_url, "https://api-ai-sandbox.princeton.edu/openai/deployments/gpt-4o/chat/completions"
                                       "?api-version=2025-03-01-preview")
        self.assertEqual(req.get_header("Api-key"), "test-secret")
        self.assertNotIn("model", json.loads(req.data))

    def test_missing_key(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(errors.APIError) as caught:
            sandbox.call_sandbox(sandbox.build_request_body(payload()))
        self.assertEqual(caught.exception.status, 503)
        self.assertIn("AI_SANDBOX_KEY", caught.exception.message)

    def test_upstream_failures_are_sanitized(self):
        for code, status in [(400, 502), (401, 502), (403, 502), (404, 502), (429, 429), (500, 502)]:
            exc = error.HTTPError("https://example.test", code, "secret", {}, io.BytesIO(b"secret"))
            with patch.dict(os.environ, {"AI_SANDBOX_KEY": "secret"}), \
                 patch.object(sandbox.http, "urlopen", side_effect=exc), self.assertRaises(errors.APIError) as caught:
                sandbox.call_sandbox({"messages": []})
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
                 patch.object(sandbox.http, "urlopen", side_effect=failure), self.assertRaises(errors.APIError) as caught:
                sandbox.call_sandbox({"messages": []})
            self.assertEqual(caught.exception.status, status)
            self.assertIn(message, caught.exception.message)
            self.assertNotIn("secret", caught.exception.message)

    def test_empty_filtered_and_truncated_answers(self):
        for data in [{}, {"choices": []},
                     completion("partial", finish_reason="length"),
                     completion("blocked", finish_reason="content_filter"),
                     {"choices": [{"finish_reason": "stop", "message": {"content": ""}}]}]:
            with self.subTest(data=str(data)[:60]), patch.dict(os.environ, {"AI_SANDBOX_KEY": "test"}), \
                 patch.object(sandbox.http, "urlopen", return_value=reply(data)), \
                 self.assertRaises(errors.APIError):
                sandbox.call_sandbox({"messages": []})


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
        for path in ["/.env", "/.git/config", "/server.py", "/sandbox.py", "/../server.py", "/README.md",
                     "/diagnostics.py", "/requirements.txt"]:
            self.assertEqual(self.fetch(path)[0], 404)
        with patch.dict(os.environ, ENV):
            status, body = self.fetch("/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"configured": True, "model": "gpt-4o"})
        self.assertNotIn(b"test-secret", body)

    def test_chat_endpoint(self):
        answer = {"description": "A step down at the bottom edge of the photo.", "photoQuality": "retake",
                  "retakeAdvice": "Tilt the phone up slightly."}
        with patch.object(server, "describe", return_value=answer) as call:
            status, body = self.fetch("/api/chat", json.dumps(payload()).encode(), {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"text": answer["description"], "photoQuality": "retake",
                                            "retakeAdvice": "Tilt the phone up slightly."})
        self.assertEqual(call.call_args.args[0]["messages"][0]["role"], "system")

    def test_rejected_http_requests(self):
        with patch.dict(server.app.config, {"MAX_CONTENT_LENGTH": 10}):
            self.assertEqual(self.fetch("/api/chat", b"x" * 11, {"Content-Type": "application/json"})[0], 413)
        self.assertEqual(self.fetch("/api/chat", b"{}", {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.fetch("/api/chat", b"broken", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.fetch("/api/chat", b"{}", {"Content-Type": "application/json", "Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.fetch("/api/status", headers={"Host": "evil.example"})[0], 400)


if __name__ == "__main__":
    unittest.main()
