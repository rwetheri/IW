"""Second-opinion check: a different AI model reviews each answer before the user hears it.

Set VERIFIER_MODEL in .env to a model your AI Sandbox key can use that is different
from SANDBOX_MODEL. The reviewer sees the same photos, conversation, and settings,
plus Wayfinder's draft answer. It either approves the draft or returns a corrected
answer. If the reviewer is not configured, fails, times out, or replies in an
unexpected format, the original answer is used, so the check can never block or
garble a reply.
"""
import os
import re

from errors import APIError, MAX_ANSWER_CHARACTERS
from gemini import DEFAULT_MODEL, build_request_body, build_system_prompt, call_gemini
from live import LIVE_RULES, build_live_body, parse_live_reply

DEFAULT_VERIFIER_TIMEOUT_SECONDS = 30
# Live mode sends a new frame every few seconds, so its check gets a much shorter limit.
LIVE_VERIFIER_TIMEOUT_SECONDS = 8
LIVE_REVIEW_MAX_TOKENS = 1000

REVIEW_PROMPT = """You are a safety reviewer for Wayfinder, an assistant that guides a blind or \
low-vision user through an indoor space using photos from their phone. Another AI model wrote \
the draft answer below, from the same photos and conversation you see.

Your default is APPROVED. Most drafts should be approved as they are. Revise only when you are \
confident the draft contains one of these three mistakes, clearly visible in the photos:

hazard: it leaves out an obstacle or drop that is directly in the user's path within the next few \
steps (something they would walk into, trip on, or fall from).
direction: it gets a direction wrong, such as left and right, or ahead and behind, swapped.
invented: it states a specific fact the photos plainly don't show, such as a room number, sign, \
door, or stairway that isn't there.

Everything else is not a reason to revise: wording, length, style, tone, how certain it sounds, \
level of detail, objects outside the user's path, small differences in estimated distance, or \
details you simply can't make out. If you're unsure, approve; the other model may have seen \
something you missed.

When you do revise, change only the part that is wrong and keep everything else, including the \
length, as close to the draft as you can. Write it the way Wayfinder must: plain, speakable \
sentences with no formatting. The draft ends with a DIRECTION line that becomes a vibration; keep \
it, or correct it if you corrected the direction, and use "stop" if you added a hazard.

Reply in exactly one of these forms and nothing else:
APPROVED
REVISED (hazard): <the complete corrected answer, ending with its DIRECTION line>
REVISED (direction): <the complete corrected answer, ending with its DIRECTION line>
REVISED (invented): <the complete corrected answer, ending with its DIRECTION line>

The Wayfinder rules the draft had to follow:

"""

# Only these reasons count. A revision without one is ignored and the draft is used,
# so the reviewer can't rewrite answers for style or vague doubts.
REVISION_REASONS = ("hazard", "direction", "invented")


def verifier_model():
    """The reviewing model, or None when the second check is turned off."""
    model = os.environ.get("VERIFIER_MODEL", "").strip()
    primary = os.environ.get("SANDBOX_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    if not model or model.lower() in {"off", "none"} or model == primary:
        return None
    return model


def verifier_timeout():
    try:
        return max(5, int(os.environ.get("VERIFIER_TIMEOUT", DEFAULT_VERIFIER_TIMEOUT_SECONDS)))
    except ValueError:
        return DEFAULT_VERIFIER_TIMEOUT_SECONDS


def build_review_body(payload, draft):
    """Same photos and conversation, a reviewer's instructions, and the draft to check."""
    body = build_request_body(payload)
    rules = build_system_prompt(payload["settings"])
    body["messages"][0] = {"role": "system", "content": REVIEW_PROMPT + rules}
    body["messages"].append({"role": "user", "content": [
        {"type": "text", "text": "Draft answer to review:\n\n" + draft},
    ]})
    return body


_REVISION = re.compile(r"^REVISED\s*\(\s*([a-z]+)\s*\)\s*:\s*(.*)$", re.IGNORECASE | re.DOTALL)


def parse_review(text):
    """Return ("approved", None, None), ("revised", answer, reason), or (None, None, None).

    A revision without one of REVISION_REASONS counts as approved, so the draft is kept.
    """
    # Some models wrap the verdict in Markdown ("**APPROVED**"); the markers are dropped first.
    reply = re.sub(r"\*+|`+", "", text or "").strip().lstrip("#> ").strip()
    if reply.upper().startswith("APPROVED"):
        return "approved", None, None
    match = _REVISION.match(reply)
    if match:
        reason, answer = match.group(1).lower(), match.group(2).strip()
        if reason not in REVISION_REASONS:
            return "approved", None, None
        if answer and len(answer) <= MAX_ANSWER_CHARACTERS:
            return "revised", answer, reason
        return None, None, None
    if reply.upper().startswith("REVISED"):
        return "approved", None, None  # no reason given: not confident enough to change it
    return None, None, None


# Why the most recent check came back "unavailable", for evaluate.py and the server log.
last_failure = None


def _unavailable(reason):
    global last_failure
    last_failure = reason
    print(f"Second check unavailable: {reason}", flush=True)


def verify_answer(payload, draft, call=None):
    """Return (final answer, verification status) for the browser.

    Status is "approved", "revised", "unavailable" (the check failed, so the
    draft is used as is), or "off" (no VERIFIER_MODEL configured).
    """
    model = verifier_model()
    if not model:
        return draft, "off"
    call = call or call_gemini
    try:
        review = call(build_review_body(payload, draft), model=model, timeout=verifier_timeout())
    except APIError as error:
        _unavailable(f"{model}: {error.message}")
        return draft, "unavailable"
    status, revision, reason = parse_review(review)
    if status == "approved":
        return draft, "approved"
    if status == "revised":
        # Printed in the server's terminal, so you can see what the check changes and why.
        print(f"Second check revised an answer ({reason}).\n  Before: {' '.join(draft.split())}\n"
              f"  After:  {' '.join(revision.split())}", flush=True)
        return revision, "revised"
    _unavailable(f"{model} replied in an unexpected format: {' '.join((review or '').split())[:200]!r}")
    return draft, "unavailable"


LIVE_REVIEW_PROMPT = """You are a safety reviewer for Wayfinder's Live mode. A blind or low-vision \
user is walking with the phone's camera pointing ahead, and another AI model has just decided what \
to say about the newest camera frame, which you also see. Its draft is QUIET (say nothing) or a \
short SAY update. Hazard warnings never reach you: they are spoken immediately.

Your default is APPROVED. Most drafts should be approved as they are. Revise only when you are \
confident the draft makes one of these three mistakes, clearly visible in the frame:

hazard: it misses an obstacle or drop directly in the user's path within the next few steps \
(something they would walk into, trip on, or fall from). Revise to a HAZARD warning.
direction: it gets a direction wrong, such as left and right, or ahead and behind, swapped.
invented: it states a specific fact the frame plainly doesn't show, such as a room number, sign, \
door, or stairway that isn't there. Revise to a corrected SAY update, or to QUIET if nothing true \
is worth saying.

Everything else is not a reason to revise: wording, length, style, whether a QUIET frame could \
have said something, small differences in estimated distance, or details you can't make out. If \
you're unsure, approve.

Reply in exactly one of these forms and nothing else. A revision uses the Live mode reply format \
below (QUIET, HAZARD: ..., or SAY: ... followed by its DIRECTION line):
APPROVED
REVISED (hazard): HAZARD: <one short sentence warning>
REVISED (direction): <the corrected Live mode reply>
REVISED (invented): <the corrected Live mode reply>

The Live mode rules the draft had to follow:

"""


def format_live_reply(result):
    """Turn a parsed Live reply back into the text form the reviewer reads."""
    if result["kind"] == "say":
        return f"SAY: {result['text']}\nDIRECTION: {result['direction']}"
    if result["kind"] == "hazard":
        return f"HAZARD: {result['text']}"
    return "QUIET"


def build_live_review_body(payload, result):
    """The same frame, goal, and recent updates, a reviewer's instructions, and the draft."""
    body = build_live_body(payload)
    rules = build_system_prompt(payload["settings"]) + "\n\n" + LIVE_RULES
    body["messages"][0] = {"role": "system", "content": LIVE_REVIEW_PROMPT + rules}
    body["messages"].append({"role": "user", "content": [
        {"type": "text", "text": "Draft Live mode reply to review:\n\n" + format_live_reply(result)},
    ]})
    # Live mode's own 200-token limit is too tight for some reviewers (newer models can
    # spend part of it reasoning before they answer), so the review gets more room.
    body["max_tokens"] = LIVE_REVIEW_MAX_TOKENS
    return body


def verify_live_reply(payload, result, call=None):
    """Return (final Live reply, verification status) for one camera frame.

    Hazards skip the check and are passed on at once ("skipped"), because a late
    warning is worse than an unchecked one. QUIET and SAY drafts are reviewed,
    so the reviewer can correct a wrong direction or invented fact, or turn a
    missed obstacle into a HAZARD. If the check is off, fails, times out, or
    replies with something unreadable, the draft is kept.
    """
    if result["kind"] == "hazard":
        return result, "skipped"
    model = verifier_model()
    if not model:
        return result, "off"
    call = call or call_gemini
    try:
        review = call(build_live_review_body(payload, result), model=model,
                      timeout=LIVE_VERIFIER_TIMEOUT_SECONDS)
    except APIError as error:
        _unavailable(f"{model}: {error.message}")
        return result, "unavailable"
    status, revision, reason = parse_review(review)
    if status == "approved":
        return result, "approved"
    if status != "revised":
        _unavailable(f"{model} replied in an unexpected format: {' '.join((review or '').split())[:200]!r}")
        return result, "unavailable"
    revised = parse_live_reply(revision)
    if revised["kind"] == "quiet" and not revision.strip().upper().startswith("QUIET"):
        return result, "unavailable"  # an unreadable revision never replaces the draft
    if revised == result:
        return result, "approved"
    print(f"Live second check revised a reply ({reason}).\n  Before: {format_live_reply(result)!r}\n"
          f"  After:  {format_live_reply(revised)!r}", flush=True)
    return revised, "revised"
