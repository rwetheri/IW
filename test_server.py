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
import verify
import live
import directions
import preferences
import closers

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
        for level in range(1, 6):
            self.assertIn("at most one movement step at a time",
                          gemini.build_system_prompt({**default_settings(), "detailLevel": level}))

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
        self.assertEqual(json.loads(body), {"configured": True, "model": "gpt-4o", "verifierModel": None})
        with patch.dict(os.environ, {**ENV, "VERIFIER_MODEL": "claude-sonnet"}):
            self.assertEqual(json.loads(self.fetch("/api/status")[1])["verifierModel"], "claude-sonnet")
        self.assertNotIn(b"test-secret", body)

    def test_chat_endpoint(self):
        with patch.object(server, "call_gemini", return_value="A step down about four feet ahead.") as call:
            status, body = self.fetch("/api/chat", json.dumps(payload()).encode(), {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"text": "A step down about four feet ahead.", "verification": "off", "direction": "none"})
        self.assertEqual(call.call_args.args[0]["messages"][0]["role"], "system")

    def test_rejected_http_requests(self):
        with patch.dict(server.app.config, {"MAX_CONTENT_LENGTH": 10}):
            self.assertEqual(self.fetch("/api/chat", b"x" * 11, {"Content-Type": "application/json"})[0], 413)
        self.assertEqual(self.fetch("/api/chat", b"{}", {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.fetch("/api/chat", b"broken", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.fetch("/api/chat", b"{}", {"Content-Type": "application/json", "Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.fetch("/api/status", headers={"Host": "evil.example"})[0], 400)


class VerificationTests(unittest.TestCase):
    env = {**ENV, "VERIFIER_MODEL": "claude-sonnet"}

    def reviewer(self, reply=None, failure=None):
        calls = []
        def call(body, model=None, timeout=None):
            calls.append({"body": body, "model": model, "timeout": timeout})
            if failure:
                raise failure
            return reply
        return call, calls

    def test_off_without_a_different_model(self):
        call, calls = self.reviewer("REVISED (hazard): nope")
        for env in [ENV, {**ENV, "VERIFIER_MODEL": "gpt-4o"}, {**ENV, "VERIFIER_MODEL": "off"}]:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                self.assertEqual(verify.verify_answer(payload(), "Door ahead.", call), ("Door ahead.", "off"))
        self.assertEqual(calls, [])

    def test_reviewer_sees_photos_rules_and_draft(self):
        call, calls = self.reviewer("APPROVED")
        with patch.dict(os.environ, self.env):
            self.assertEqual(verify.verify_answer(payload(), "Door ahead.", call), ("Door ahead.", "approved"))
        messages = calls[0]["body"]["messages"]
        self.assertEqual(calls[0]["model"], "claude-sonnet")
        self.assertEqual(calls[0]["timeout"], 30)
        self.assertIn("safety reviewer", messages[0]["content"])
        self.assertIn("device-directed navigation", messages[0]["content"])  # the user's settings
        self.assertEqual(messages[1]["content"][0]["type"], "image_url")
        self.assertTrue(messages[-1]["content"][0]["text"].endswith("Door ahead."))

    def test_revision_replaces_the_draft(self):
        call, _ = self.reviewer("REVISED (hazard): Stop. There is a step down right in front of you.")
        with patch.dict(os.environ, self.env):
            self.assertEqual(verify.verify_answer(payload(), "Walk forward.", call),
                             ("Stop. There is a step down right in front of you.", "revised"))

    def test_revisions_need_a_safety_reason(self):
        for reply in ["REVISED: Walk forward carefully, the floor may be uneven.",
                      "REVISED (style): Walk straight ahead.",
                      "REVISED (certainty): It might be a door."]:
            call, _ = self.reviewer(reply)
            with self.subTest(reply=reply), patch.dict(os.environ, self.env):
                self.assertEqual(verify.verify_answer(payload(), "Walk forward.", call), ("Walk forward.", "approved"))
        call, _ = self.reviewer("REVISED (direction): Turn right at the doorway.\nDIRECTION: right")
        with patch.dict(os.environ, self.env), patch("builtins.print"):
            self.assertEqual(verify.verify_answer(payload(), "Turn left at the doorway.\nDIRECTION: left", call),
                             ("Turn right at the doorway.\nDIRECTION: right", "revised"))

    def test_review_prompt_defaults_to_approval(self):
        self.assertIn("Your default is APPROVED", verify.REVIEW_PROMPT)
        self.assertIn("If you're unsure, approve", verify.REVIEW_PROMPT)

    def test_failures_and_odd_replies_keep_the_draft(self):
        for reply, failure in [(None, errors.APIError(504, "timed out")), ("Looks fine to me!", None),
                               ("REVISED (hazard):", None), ("", None)]:
            call, _ = self.reviewer(reply, failure)
            with self.subTest(reply=reply), patch.dict(os.environ, self.env):
                self.assertEqual(verify.verify_answer(payload(), "Walk forward.", call), ("Walk forward.", "unavailable"))

    def test_chat_endpoint_uses_the_second_model(self):
        answers = iter(["Walk forward.\nDIRECTION: ahead", "REVISED (hazard): Stop. Chair directly ahead.\nDIRECTION: stop"])
        models = []
        def fake_call(body, diagnostic=False, model=None, timeout=60):
            models.append(model)
            return next(answers)
        client = server.app.test_client()
        with patch.dict(os.environ, self.env), patch.object(server, "call_gemini", fake_call), \
             patch.object(verify, "call_gemini", fake_call):
            with client.post("/api/chat", json=payload(), base_url="http://127.0.0.1:4173") as response:
                data = response.get_json()
        self.assertEqual(data, {"text": "Stop. Chair directly ahead.", "verification": "revised", "direction": "stop"})
        self.assertEqual(models, [None, "claude-sonnet"])

    def test_model_override_is_sent(self):
        response = {"choices": [{"finish_reason": "stop", "message": {"content": "APPROVED"}}]}
        with patch.dict(os.environ, ENV), patch.object(gemini.http, "urlopen", return_value=reply(response)) as send:
            gemini.call_gemini({"messages": []}, model="claude-sonnet", timeout=30)
        self.assertEqual(json.loads(send.call_args.args[0].data)["model"], "claude-sonnet")
        self.assertEqual(send.call_args.kwargs["timeout"], 30)


class LiveModeTests(unittest.TestCase):
    def live_payload(self, **changes):
        return {"settings": default_settings(), "frame": image(), "goal": "Room 302",
                "recent": ["Doorway ahead on your left."], **changes}

    def test_prompt_has_rules_goal_recent_and_frame(self):
        body = live.build_live_body(self.live_payload())
        self.assertIn("LIVE MODE", body["messages"][0]["content"])
        self.assertIn("device-directed navigation", body["messages"][0]["content"])
        text, frame = body["messages"][1]["content"]
        self.assertIn("Room 302", text["text"])
        self.assertIn("Doorway ahead on your left.", text["text"])
        self.assertEqual(frame["image_url"]["url"], "data:image/jpeg;base64," + image()["data"])
        self.assertLessEqual(body["max_tokens"], 200)

    def test_invalid_payloads(self):
        for bad in [None, self.live_payload(frame=None), self.live_payload(frame={"mimeType": "image/gif", "data": ""}),
                    self.live_payload(settings=None), self.live_payload(goal="x" * 4001),
                    self.live_payload(recent=["a"] * 9), self.live_payload(recent=[5]),
                    self.live_payload(recent=[{"text": "Go ahead.", "direction": "sideways"}]),
                    self.live_payload(recent=[{"text": "Go ahead.", "secondsAgo": -1}])]:
            with self.subTest(bad=str(bad)[:60]), self.assertRaises(errors.APIError):
                live.build_live_body(bad)

    def test_reply_parsing(self):
        self.assertEqual(live.parse_live_reply("QUIET"), {"kind": "quiet", "text": "", "direction": "none"})
        self.assertEqual(live.parse_live_reply("HAZARD: Stop. Step down ahead."),
                         {"kind": "hazard", "text": "Stop. Step down ahead.", "direction": "stop"})
        self.assertEqual(live.parse_live_reply("say: Door on your right.\nDIRECTION: right"),
                         {"kind": "say", "text": "Door on your right.", "direction": "right"})
        self.assertEqual(live.parse_live_reply("SAY: Door on your right."),
                         {"kind": "say", "text": "Door on your right.", "direction": "none"})
        for odd in ["Nothing new here!", "SAY:", "", None, "HAZARD: " + "x" * 700]:
            self.assertEqual(live.parse_live_reply(odd)["kind"], "quiet")

    def test_repeated_updates_are_dropped(self):
        recent = ["There's a doorway on your left.", "The hallway turns right ahead."]
        self.assertTrue(live.is_repeat("Doorway on your left, about ten feet.", recent))
        self.assertTrue(live.is_repeat("The hallway turns to the right.", recent))
        self.assertFalse(live.is_repeat("Elevator doors on your right.", recent))
        self.assertFalse(live.is_repeat("Room 302 sign straight ahead.", recent))
        self.assertFalse(live.is_repeat("Anything.", []))

        client = server.app.test_client()
        replies = iter(["SAY: Doorway on your left, about ten feet.\nDIRECTION: left",
                        "HAZARD: Stop. Chair directly ahead.",
                        "SAY: Elevator doors on your right.\nDIRECTION: right"])
        def fake_call(body, diagnostic=False, model=None, timeout=60):
            return next(replies)
        results = []
        with patch.object(server, "call_gemini", fake_call):
            for _ in range(3):
                with client.post("/api/live", json=self.live_payload(recent=recent + ["Stop. Chair directly ahead."]),
                                 base_url="http://127.0.0.1:4173") as response:
                    results.append(response.get_json()["kind"])
        self.assertEqual(results, ["quiet", "hazard", "say"], "repeats are dropped, hazards never are")

    def ahead(self, text="Go straight down the hallway.", seconds=12):
        return {"text": text, "direction": "ahead", "secondsAgo": seconds}

    def test_prompt_names_the_standing_direction_and_ages(self):
        body = live.build_live_body(self.live_payload(recent=[self.ahead()]))
        text = body["messages"][1]["content"][0]["text"]
        self.assertIn("12 seconds ago: Go straight down the hallway. (direction: ahead)", text)
        self.assertIn('Standing direction: ahead, from your update "Go straight down the hallway."', text)
        self.assertIn("STANDING DIRECTION", body["messages"][0]["content"])
        self.assertIn("Standing direction: none.", live.build_live_body(self.live_payload())["messages"][1]["content"][0]["text"])

    def test_standing_direction_ends_with_any_new_direction(self):
        updates = lambda *items: live.recent_updates({"recent": list(items)})
        self.assertEqual(live.standing_direction(updates(self.ahead()))["direction"], "ahead")
        self.assertEqual(live.standing_direction(updates(self.ahead(), {"text": "Sign for room 302 on the right."}))["direction"], "ahead")
        for later in ["left", "right", "back", "stop", "arrived"]:
            with self.subTest(later=later):
                self.assertIsNone(live.standing_direction(updates(self.ahead(), {"text": "x", "direction": later})))
        self.assertIsNone(live.standing_direction(updates("Doorway ahead on your left.")), "plain strings still work")

    def test_restating_a_standing_ahead_is_dropped(self):
        updates = live.recent_updates({"recent": [self.ahead()]})
        say = lambda text, direction="ahead": {"kind": "say", "text": text, "direction": direction}
        for text in ["Keep going straight.", "Continue forward down the hallway.", "Keep walking ahead, you're on track.",
                     "The corridor continues straight ahead."]:
            with self.subTest(text=text):
                self.assertTrue(live.is_continuation(say(text), updates))
        self.assertFalse(live.is_continuation(say("Keep going; the sign for room 302 is coming up on your right."), updates))
        self.assertFalse(live.is_continuation(say("Turn left at the doorway.", "left"), updates))
        self.assertFalse(live.is_continuation(say("Keep going straight."), []), "the first ahead is always spoken")

        client = server.app.test_client()
        with patch.dict(os.environ, ENV), patch.object(server, "call_gemini", return_value="SAY: Keep walking forward.\nDIRECTION: ahead"):
            os.environ.pop("VERIFIER_MODEL", None)
            with client.post("/api/live", json=self.live_payload(recent=[self.ahead()]), base_url="http://127.0.0.1:4173") as response:
                self.assertEqual(response.get_json()["kind"], "quiet")

    def test_prompts_ask_for_only_new_information(self):
        self.assertIn("Say only what is new", gemini.build_system_prompt(default_settings()))
        self.assertIn("getting closer to something already mentioned is not new", live.LIVE_RULES)

    def test_live_hazards_skip_second_check_and_use_short_timeout(self):
        seen = []
        def fake_call(body, diagnostic=False, model=None, timeout=60):
            seen.append((model, timeout))
            return "HAZARD: Stop. Chair directly ahead."
        client = server.app.test_client()
        with patch.dict(os.environ, {**ENV, "VERIFIER_MODEL": "claude-sonnet"}), patch.object(server, "call_gemini", fake_call):
            with client.post("/api/live", json=self.live_payload(), base_url="http://127.0.0.1:4173") as response:
                self.assertEqual(response.get_json(), {"kind": "hazard", "text": "Stop. Chair directly ahead.",
                                                       "direction": "stop", "verification": "skipped"})
        self.assertEqual(seen, [(None, live.LIVE_TIMEOUT_SECONDS)], "a hazard is never held for the check")

    def live_with_reviewer(self, draft, review, recent=None):
        """Run one Live frame where the first model says draft and the reviewer says review."""
        seen = []
        def fake_call(body, diagnostic=False, model=None, timeout=60):
            seen.append((model, timeout, body["messages"][0]["content"]))
            if model is None:
                return draft
            if isinstance(review, Exception):
                raise review
            return review
        client = server.app.test_client()
        changes = {} if recent is None else {"recent": recent}
        with patch.dict(os.environ, {**ENV, "VERIFIER_MODEL": "claude-sonnet"}), patch.object(server, "call_gemini", fake_call):
            with client.post("/api/live", json=self.live_payload(**changes), base_url="http://127.0.0.1:4173") as response:
                return response.get_json(), seen

    def test_live_say_and_quiet_are_reviewed_with_a_short_timeout(self):
        for draft in ["SAY: Elevator doors on your right.\nDIRECTION: right", "QUIET"]:
            with self.subTest(draft=draft):
                result, seen = self.live_with_reviewer(draft, "APPROVED")
                self.assertEqual(result["verification"], "approved")
                self.assertEqual(len(seen), 2)
                model, timeout, system = seen[1]
                self.assertEqual((model, timeout), ("claude-sonnet", verify.LIVE_VERIFIER_TIMEOUT_SECONDS))
                self.assertIn("Live mode", system)
                body = verify.build_live_review_body(self.live_payload(), {"kind": "quiet", "text": "", "direction": "none"})
                self.assertEqual(body["max_tokens"], verify.LIVE_REVIEW_MAX_TOKENS)
                self.assertIn("LIVE MODE", system)

    def test_live_reviewer_can_raise_a_missed_hazard(self):
        result, _ = self.live_with_reviewer("QUIET", "REVISED (hazard): HAZARD: Stop. Open stairwell directly ahead.")
        self.assertEqual(result, {"kind": "hazard", "text": "Stop. Open stairwell directly ahead.",
                                  "direction": "stop", "verification": "revised"})

    def test_live_reviewer_can_fix_directions_and_invented_facts(self):
        result, _ = self.live_with_reviewer("SAY: Elevator doors on your right.\nDIRECTION: right",
                                            "REVISED (direction): SAY: Elevator doors on your left.\nDIRECTION: left")
        self.assertEqual((result["kind"], result["text"], result["direction"], result["verification"]),
                         ("say", "Elevator doors on your left.", "left", "revised"))
        result, _ = self.live_with_reviewer("SAY: Room 302 sign straight ahead.\nDIRECTION: ahead",
                                            "REVISED (invented): QUIET")
        self.assertEqual((result["kind"], result["verification"]), ("quiet", "revised"))

    def test_live_reviewer_failures_keep_the_draft(self):
        draft = "SAY: Elevator doors on your right.\nDIRECTION: right"
        for review in ["Looks fine to me!", "REVISED (style): SAY: Elevator on your right.", "REVISED (direction): nonsense",
                       errors.APIError(504, "timed out")]:
            with self.subTest(review=str(review)):
                result, _ = self.live_with_reviewer(draft, review)
                self.assertEqual((result["kind"], result["text"]), ("say", "Elevator doors on your right."))
                self.assertIn(result["verification"], {"approved", "unavailable"})

    def test_live_revision_that_repeats_a_recent_update_is_dropped(self):
        result, _ = self.live_with_reviewer("SAY: Elevator doors on your right.\nDIRECTION: right",
                                            "REVISED (invented): SAY: There's a doorway ahead on your left.\nDIRECTION: left")
        self.assertEqual(result["kind"], "quiet")

    def test_live_without_a_reviewer_is_unchanged(self):
        client = server.app.test_client()
        with patch.dict(os.environ, ENV), patch.object(server, "call_gemini",
                                                       return_value="SAY: Elevator doors on your right.\nDIRECTION: right"):
            os.environ.pop("VERIFIER_MODEL", None)
            with client.post("/api/live", json=self.live_payload(), base_url="http://127.0.0.1:4173") as response:
                self.assertEqual(response.get_json()["verification"], "off")



class TemperatureRetryTests(unittest.TestCase):
    def test_models_that_reject_temperature_are_retried_without_it(self):
        import io as _io
        from urllib import error as _error
        sent = []
        class Response:
            def __init__(self, data): self.data = data
            def __enter__(self): return _io.BytesIO(json.dumps(self.data).encode())
            def __exit__(self, *a): return False
        def fake_urlopen(request, timeout=None):
            body = json.loads(request.data)
            sent.append(body)
            if "temperature" in body:
                raise _error.HTTPError(request.full_url, 400, "Bad Request", {},
                                       _io.BytesIO(b'{"error": "`temperature` is deprecated for this model."}'))
            return Response({"choices": [{"message": {"content": "APPROVED"}}]})
        gemini._NO_TEMPERATURE.clear()
        with patch.dict(os.environ, ENV), patch.object(gemini.http, "urlopen", fake_urlopen):
            body = {"messages": [{"role": "user", "content": "Hi"}], "max_tokens": 5, "temperature": 0.0}
            self.assertEqual(gemini.call_gemini(body, model="claude-sonnet-5-5"), "APPROVED")
            self.assertEqual(["temperature" in b for b in sent], [True, False])
            gemini.call_gemini(body, model="claude-sonnet-5-5")
            self.assertNotIn("temperature", sent[-1], "remembered for later calls")
            self.assertIn("temperature", body, "the caller's request isn't changed")

    def test_other_400s_still_report_the_error(self):
        import io as _io
        from urllib import error as _error
        def fake_urlopen(request, timeout=None):
            raise _error.HTTPError(request.full_url, 400, "Bad Request", {}, _io.BytesIO(b'{"error": "bad image"}'))
        with patch.dict(os.environ, ENV), patch.object(gemini.http, "urlopen", fake_urlopen):
            with self.assertRaises(errors.APIError) as caught:
                gemini.call_gemini({"messages": [], "temperature": 0.0}, model="gpt-4o", diagnostic=True)
            self.assertIn("bad image", caught.exception.message)


class ReviewFormatTests(unittest.TestCase):
    def test_markdown_wrapped_verdicts_are_read(self):
        self.assertEqual(verify.parse_review("**APPROVED**")[0], "approved")
        self.assertEqual(verify.parse_review("## Approved.")[0], "approved")
        status, answer, reason = verify.parse_review("**REVISED (invented):** There's no sign for room #302.")
        self.assertEqual((status, reason), ("revised", "invented"))
        self.assertIn("#302", answer)

    def test_unavailable_checks_say_why(self):
        def failing(body, diagnostic=False, model=None, timeout=60):
            raise errors.APIError(400, "Model not found.")
        with patch.dict(os.environ, {**ENV, "VERIFIER_MODEL": "claude-sonnet-5-5"}):
            self.assertEqual(verify.verify_answer(payload(), "Hi.", failing)[1], "unavailable")
            self.assertIn("Model not found", verify.last_failure)
            self.assertEqual(verify.verify_answer(payload(), "Hi.", lambda *a, **k: "Looks good!")[1], "unavailable")
            self.assertIn("unexpected format", verify.last_failure)


class CloserTests(unittest.TestCase):
    def test_general_offers_are_trimmed_from_the_end(self):
        for ending in ["Let me know if you need anything else.", "Would you like more help?",
                       "Feel free to ask if you have questions.", "I'm here to help!", "Is there anything else?",
                       "If you need more details, just ask.", "Hope this helps. Stay safe!",
                       "Would you like me to guide you further?", "Do you need any more help?"]:
            with self.subTest(ending=ending):
                self.assertEqual(closers.trim_closers("The elevator is on your right. " + ending),
                                 "The elevator is on your right.")

    def test_real_questions_and_content_are_kept(self):
        for reply in ["The door ahead is closed. Is it the one you want?",
                      "There's a hallway ahead. Can you take a photo to your left?",
                      "Let me know is printed on the poster.", "Let me know if you need anything else."]:
            with self.subTest(reply=reply):
                self.assertEqual(closers.trim_closers(reply), reply.strip(), "a reply is never emptied")

    def test_chat_replies_are_trimmed(self):
        client = server.app.test_client()
        with patch.dict(os.environ, ENV), patch.object(server, "call_gemini",
                return_value="Room 302 is on your right. Let me know if you need anything else.\nDIRECTION: right"):
            os.environ.pop("VERIFIER_MODEL", None)
            with client.post("/api/chat", json=payload(), base_url="http://127.0.0.1:4173") as response:
                self.assertEqual(response.get_json()["text"], "Room 302 is on your right.")

    def test_prompt_forbids_closing_offers(self):
        self.assertIn("Never close with an offer", gemini.build_system_prompt(default_settings()))
        self.assertNotIn("if they'd like", preferences.SUGGESTION_RULE)


class PreferenceTests(unittest.TestCase):
    def test_older_settings_without_new_keys_still_work(self):
        prompt = gemini.build_system_prompt(default_settings())
        self.assertNotIn("clock positions", prompt)
        self.assertIn("signs and room numbers", prompt, "the default landmarks apply")
        gemini.build_request_body(payload())

    def test_new_settings_are_validated(self):
        for change in [{"directionStyle": "compass"}, {"distanceUnit": "yards"}, {"mobilityAid": "wheelchair"},
                       {"usableVision": "yes"}, {"landmarks": {"elevators": "on"}}, {"landmarks": {"pools": True}},
                       {"landmarks": []}]:
            with self.subTest(change=change), self.assertRaises(errors.APIError):
                gemini.build_request_body({**payload(), "settings": {**default_settings(), **change}})

    def test_new_settings_reach_the_prompt(self):
        settings = {**default_settings(), "directionStyle": "clock", "distanceUnit": "steps", "mobilityAid": "guideDog",
                    "usableVision": True, "landmarks": {"restrooms": True, "signs": False}}
        prompt = gemini.build_system_prompt(settings)
        self.assertIn("clock positions", prompt)
        self.assertIn("walking steps", prompt)
        self.assertIn("guide dog", prompt)
        self.assertIn("colors", prompt)
        self.assertIn("restrooms", prompt)
        self.assertNotIn("signs and room numbers", prompt)
        cane = gemini.build_system_prompt({**default_settings(), "mobilityAid": "cane"})
        self.assertIn("long white cane", cane)

    def test_only_chat_prompts_can_suggest_settings(self):
        chat = gemini.build_request_body(payload())["messages"][0]["content"]
        self.assertIn("SETTING:", chat)
        self.assertNotIn("SETTING:", gemini.build_system_prompt(default_settings()))
        live_body = live.build_live_body({"settings": default_settings(), "frame": image(), "goal": "", "recent": []})
        self.assertNotIn("SETTING:", live_body["messages"][0]["content"])

    def test_setting_lines_are_parsed_checked_and_removed(self):
        settings = default_settings()
        text, suggestion = preferences.split_setting(
            "Okay, I'll keep that in mind.\nSETTING: obstacles.floorItems=off\nDIRECTION: none", settings)
        self.assertEqual(text, "Okay, I'll keep that in mind.\nDIRECTION: none")
        self.assertEqual(suggestion, {"key": "obstacles.floorItems", "value": False,
                                      "question": "Stop describing items on the floor, like bags and furniture?"})
        _, suggestion = preferences.split_setting("Sure.\nsetting: detailLevel = less", settings)
        self.assertEqual((suggestion["value"], suggestion["question"]), (2, "Use less detail (level 2 of 5)?"))
        _, suggestion = preferences.split_setting("Sure.\nSETTING: directionStyle=clock", settings)
        self.assertEqual(suggestion["value"], "clock")
        _, suggestion = preferences.split_setting("Sure.\nSETTING: landmarks.restrooms=on", settings)
        self.assertEqual(suggestion["question"], "Always point out restrooms?")
        for line in ["SETTING: obstacles.floorDrops=on", "SETTING: navigationMode=device", "SETTING: apiKey=abc",
                     "SETTING: detailLevel=7", "SETTING: obstacles.floorItems=maybe"]:
            with self.subTest(line=line):
                text, suggestion = preferences.split_setting("Okay.\n" + line, settings)
                self.assertEqual((text, suggestion), ("Okay.", None), "no-ops and unknown settings are dropped")
        top = {**settings, "detailLevel": 5}
        self.assertIsNone(preferences.split_setting("Okay.\nSETTING: detailLevel=more", top)[1])

    def test_every_suggestable_setting_has_a_question(self):
        for key, values in preferences.SUGGESTABLE.items():
            for value in values.values():
                if key == "detailLevel":
                    value = 2
                with self.subTest(key=key, value=value):
                    self.assertTrue(preferences.suggestion_question(key, value).endswith("?"))

    def test_chat_reply_carries_the_suggestion_and_the_check_never_sees_it(self):
        reviewed = []
        def fake_call(body, diagnostic=False, model=None, timeout=60):
            if model:
                reviewed.append(body["messages"][-1]["content"][0]["text"])
                return "APPROVED"
            return "Okay. The hallway is clear.\nSETTING: obstacles.floorItems=off\nDIRECTION: ahead"
        client = server.app.test_client()
        with patch.dict(os.environ, {**ENV, "VERIFIER_MODEL": "claude-sonnet"}), patch.object(server, "call_gemini", fake_call), \
                patch.object(verify, "call_gemini", fake_call):
            with client.post("/api/chat", json=payload(), base_url="http://127.0.0.1:4173") as response:
                data = response.get_json()
        self.assertEqual(data["text"], "Okay. The hallway is clear.")
        self.assertEqual(data["direction"], "ahead")
        self.assertEqual(data["suggestion"]["key"], "obstacles.floorItems")
        self.assertNotIn("SETTING", reviewed[0])
        with patch.dict(os.environ, ENV), patch.object(server, "call_gemini", return_value="Hi.\nDIRECTION: none"):
            os.environ.pop("VERIFIER_MODEL", None)
            with client.post("/api/chat", json=payload(), base_url="http://127.0.0.1:4173") as response:
                self.assertNotIn("suggestion", response.get_json())

    def test_quiz_file_is_served(self):
        client = server.app.test_client()
        with client.get("/quiz.js", base_url="http://127.0.0.1:4173") as response:
            self.assertEqual(response.status_code, 200)
        for weight in ("400", "700"):
            with client.get(f"/fonts/atkinson-hyperlegible-{weight}.woff2", base_url="http://127.0.0.1:4173") as response:
                self.assertEqual(response.status_code, 200)
        with client.get("/fonts/OFL.txt", base_url="http://127.0.0.1:4173") as response:
            self.assertEqual(response.status_code, 404, "only the font files themselves are served")


class DirectionTests(unittest.TestCase):
    def test_tag_is_removed_and_read(self):
        split = directions.split_direction
        self.assertEqual(split("Turn left at the doorway.\nDIRECTION: left"), ("Turn left at the doorway.", "left"))
        self.assertEqual(split("You've reached room 302.\n\ndirection:  Arrived."), ("You've reached room 302.", "arrived"))
        self.assertEqual(split("Keep going.\nDIRECTION: ahead\nDIRECTION: right"), ("Keep going.", "right"))

    def test_missing_or_unknown_tags_mean_none(self):
        for text in ["Walk forward.", "Walk forward.\nDIRECTION: northwest", "Walk forward.\nDIRECTION:", "", None]:
            self.assertEqual(directions.split_direction(text)[1], "none")

    def test_prompts_ask_for_the_tag(self):
        self.assertIn("DIRECTION:", gemini.build_system_prompt(default_settings()))
        self.assertIn("DIRECTION line", verify.REVIEW_PROMPT)
        self.assertIn("DIRECTION", live.LIVE_RULES)

    def test_chat_reply_carries_direction_without_the_tag(self):
        client = server.app.test_client()
        with patch.object(server, "call_gemini", return_value="Turn right at the next doorway.\nDIRECTION: right"):
            with client.post("/api/chat", json=payload(), base_url="http://127.0.0.1:4173") as response:
                data = response.get_json()
        self.assertEqual(data["text"], "Turn right at the next doorway.")
        self.assertEqual(data["direction"], "right")

    def test_tag_only_reply_is_an_error(self):
        client = server.app.test_client()
        with patch.object(server, "call_gemini", return_value="DIRECTION: left"):
            with client.post("/api/chat", json=payload(), base_url="http://127.0.0.1:4173") as response:
                self.assertEqual(response.status_code, 502)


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
        with self.client.get("/live.js", base_url="http://127.0.0.1:4173") as response:
            self.assertEqual(response.status_code, 200)
        with self.client.get("/live.py", base_url="http://127.0.0.1:4173") as response:
            self.assertEqual(response.status_code, 404)

    def test_other_devices_need_the_access_code(self):
        self.assertEqual(self.get("/").status_code, 403)
        self.assertEqual(self.get("/?code=wrong").status_code, 403)
        response = self.get("/?code=abc123")
        self.assertEqual(response.status_code, 302)
        self.assertIn("wayfinder_access=abc123", response.headers["Set-Cookie"])
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", response.headers["Set-Cookie"])
        # The cookie is remembered for later page loads and API calls.
        self.assertEqual(self.get("/").status_code, 200)
        self.assertEqual(self.get("/api/status").status_code, 200)

    def test_access_code_is_reused_across_restarts(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(server, "ACCESS_CODE_FILE", os.path.join(folder, "code")):
                first = server.saved_access_code()
                self.assertTrue(first)
                self.assertEqual(server.saved_access_code(), first)

    def test_app_sends_code_in_a_header(self):
        def app_get(path, code=None):
            headers = {"Origin": "capacitor://localhost"}
            if code:
                headers["X-Wayfinder-Code"] = code
            response = self.client.get(path, base_url="http://192.168.1.20:4173", headers=headers,
                                       environ_overrides={"REMOTE_ADDR": "192.168.1.50"})
            response.close()
            return response
        self.assertEqual(app_get("/api/status").status_code, 403)
        self.assertEqual(app_get("/api/status", "wrong").status_code, 403)
        ok = app_get("/api/status", "abc123")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.headers["Access-Control-Allow-Origin"], "capacitor://localhost")
        self.assertIn("X-Wayfinder-Code", ok.headers["Access-Control-Allow-Headers"])
        # A preflight from the app is answered without the code; other sites get no CORS headers.
        preflight = self.client.options("/api/chat", base_url="http://192.168.1.20:4173",
                                        headers={"Origin": "capacitor://localhost"},
                                        environ_overrides={"REMOTE_ADDR": "192.168.1.50"})
        preflight.close()
        self.assertEqual(preflight.status_code, 200)
        evil = self.client.get("/api/status", base_url="http://192.168.1.20:4173",
                               headers={"Origin": "https://evil.example", "X-Wayfinder-Code": "abc123"},
                               environ_overrides={"REMOTE_ADDR": "192.168.1.50"})
        evil.close()
        self.assertEqual(evil.status_code, 403)
        self.assertNotIn("Access-Control-Allow-Origin", evil.headers)

    def test_the_computer_itself_needs_no_code(self):
        self.assertEqual(self.get("/", remote="127.0.0.1", host="127.0.0.1:4173").status_code, 200)

    def test_unknown_hosts_are_still_rejected(self):
        self.client.set_cookie("wayfinder_access", "abc123", domain="evil.example")
        self.assertEqual(self.get("/", host="evil.example").status_code, 400)


if __name__ == "__main__":
    unittest.main()
