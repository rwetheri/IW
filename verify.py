"""Second-opinion check: a different AI model reviews each answer before the user hears it.

Set VERIFIER_MODEL in .env to a model your AI Sandbox key can use that is different
from SANDBOX_MODEL. The reviewer sees the same photos, conversation, and settings,
plus Wayfinder's draft answer. It either approves the draft or returns a corrected
answer. If the reviewer is not configured, fails, times out, or replies in an
unexpected format, the original answer is used, so the check can never block or
garble a reply.
"""
import os

from errors import APIError, MAX_ANSWER_CHARACTERS
from gemini import DEFAULT_MODEL, build_request_body, build_system_prompt, call_gemini

DEFAULT_VERIFIER_TIMEOUT_SECONDS = 30

REVIEW_PROMPT = """You are a safety reviewer for Wayfinder, an assistant that guides a blind or \
low-vision user through an indoor space using photos from their phone. Another AI model wrote \
the draft answer below. You see the same photos and conversation it saw. Check the draft against \
the photos, carefully and independently, for problems that matter to the user's safety or ability \
to reach their goal:

1. A collision or fall hazard visible in the photo that the draft leaves out (something in the \
user's path, a step, drop, stairs, curb, threshold, or an object at foot or head height).
2. Left and right, or ahead and behind, mixed up.
3. Details the photos don't support: invented distances, room numbers, signs, doors, or layout.
4. Something stated with certainty that is actually unclear or hidden in the photo.
5. Instructions that break the Wayfinder rules quoted at the end of this message.

Do not change the draft for style, wording, or minor detail. Do not make it longer except to add \
a missing hazard. Write any correction the way Wayfinder must: plain, speakable sentences with no \
formatting, following the same rules.

The draft ends with a DIRECTION line that becomes a vibration on the user's phone. Check it too: \
it must match the direction the answer gives, and be "stop" if the answer warns about an \
immediate hazard. A wrong DIRECTION line alone is a reason to revise.

Reply in exactly one of these two forms and nothing else:
APPROVED
REVISED: <the complete corrected answer to give the user instead, ending with its DIRECTION line>

The Wayfinder rules the draft had to follow:

"""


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


def parse_review(text):
    """Return ("approved", None), ("revised", answer), or (None, None) if unreadable."""
    reply = (text or "").strip()
    head = reply.upper()
    if head.startswith("APPROVED"):
        return "approved", None
    if head.startswith("REVISED"):
        answer = reply[len("REVISED"):].lstrip(" :\n\t").strip()
        if answer and len(answer) <= MAX_ANSWER_CHARACTERS:
            return "revised", answer
    return None, None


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
    except APIError:
        return draft, "unavailable"
    status, revision = parse_review(review)
    if status == "approved":
        return draft, "approved"
    if status == "revised":
        return revision, "revised"
    return draft, "unavailable"
