"""Live mode: decide, frame by frame, whether to say anything at all.

The browser sends one camera frame every few seconds, plus the user's goal and the
last few things Live mode said. The model answers QUIET (most of the time), SAY with
a short update, or HAZARD with a warning that is spoken immediately. Hazards skip the
second-AI check, since a warning that arrives late is worse than an unchecked one;
QUIET and SAY replies are reviewed by verify.verify_live_reply when VERIFIER_MODEL is set.
"""
from errors import APIError, MAX_USER_CHARACTERS, _validate_image, _validate_wayfinder_settings
import re

from directions import split_direction
from gemini import build_system_prompt

LIVE_TIMEOUT_SECONDS = 20  # an older frame's answer is stale; better to skip it
MAX_RECENT_UPDATES = 5
MAX_UPDATE_CHARACTERS = 600

LIVE_RULES = """LIVE MODE. The user is moving with the phone's camera pointing ahead of them, and \
you receive a new camera frame every few seconds. This is not a conversation turn: for each \
frame, decide whether to speak at all. Reply in exactly one of these three forms and nothing else:

QUIET
HAZARD: <one short sentence warning>
SAY: <one or two short sentences>
DIRECTION: <one word>

The DIRECTION line follows SAY only, using the DIRECTION rule above. QUIET and HAZARD need no \
DIRECTION line.

Use HAZARD for anything the user could walk into, trip on, or fall from within the next few \
steps: something in their path, a step, stairs, a drop, a door edge, or an object at head height. \
It interrupts anything else being spoken, so make it short and lead with what and where, for \
example "Stop. Chair directly ahead."

Use SAY only when something new and useful for the user's goal comes into view, or their path \
changes: a doorway, a turn, a corridor ending, a sign for their destination, or arriving.

Use QUIET when nothing important has changed since your recent updates. Most frames should be \
QUIET. Never repeat or rephrase a recent update. Mentioning the same doorway, wall, sign, object, \
or direction as a recent update counts as repeating it, even with a new distance: getting closer to \
something already mentioned is not new. Repeat a HAZARD only if it is now directly in the user's \
path within a step or two. If the frame is too \
dark or blurry, or the camera points at the floor or ceiling, use SAY once to tell the user how to \
hold the phone, then stay QUIET until it improves.

All earlier rules about safety, honesty, plain speakable language, and the user's settings still \
apply. Ignore the level-of-detail instruction; in Live mode always be as brief as possible."""


def validate_live_payload(payload):
    if not isinstance(payload, dict):
        raise APIError(400, "Expected a camera frame and settings.")
    _validate_wayfinder_settings(payload.get("settings"))
    _validate_image(payload.get("frame"))
    goal = payload.get("goal", "")
    if not isinstance(goal, str) or len(goal) > MAX_USER_CHARACTERS:
        raise APIError(400, "The goal is invalid or too long.")
    recent = payload.get("recent", [])
    if (not isinstance(recent, list) or len(recent) > MAX_RECENT_UPDATES
            or not all(isinstance(item, str) and len(item) <= MAX_UPDATE_CHARACTERS for item in recent)):
        raise APIError(400, "Invalid recent updates.")


def build_live_body(payload):
    validate_live_payload(payload)
    goal = payload.get("goal", "").strip()
    recent = [item.strip() for item in payload.get("recent", []) if item.strip()]
    context = ["The user's goal: " + (goal or "not stated; help them move safely.")]
    if recent:
        context.append("Your recent updates, oldest first:\n" + "\n".join(f"- {item}" for item in recent))
    else:
        context.append("You have not said anything yet in Live mode.")
    context.append("Here is the newest camera frame.")
    frame = payload["frame"]
    return {
        "messages": [
            {"role": "system", "content": build_system_prompt(payload["settings"]) + "\n\n" + LIVE_RULES},
            {"role": "user", "content": [
                {"type": "text", "text": "\n\n".join(context)},
                {"type": "image_url", "image_url": {"url": f"data:{frame['mimeType']};base64,{frame['data']}"}},
            ]},
        ],
        "max_tokens": 200,
        "temperature": 0.0,
    }


_STOPWORDS = {
    "a", "an", "the", "is", "are", "be", "to", "of", "on", "in", "at", "your", "you", "you're",
    "there", "there's", "it", "it's", "and", "or", "with", "about", "ahead", "feet", "foot", "steps",
    "step", "now", "still", "just", "into", "from", "this", "that", "keep", "going", "continue",
}


def _content_words(text):
    words = re.findall(r"[a-z']+", (text or "").lower())
    return {word for word in words if word not in _STOPWORDS and len(word) > 1}


def is_repeat(text, recent):
    """True if an update says essentially the same thing as one of the recent ones.

    Backs up the prompt, since models still rephrase: "Doorway on your left, about ten
    feet" after "There's a doorway on your left" is not worth saying again.
    """
    new = _content_words(text)
    if not new:
        return False
    for earlier in recent:
        old = _content_words(earlier)
        if not old:
            continue
        shared = len(new & old)
        if shared / len(new | old) >= 0.5 or shared / len(new) >= 0.75:
            return True
    return False


def parse_live_reply(text):
    """Return {"kind": "quiet" | "say" | "hazard", "text": str, "direction": str}.

    Anything unreadable counts as quiet, so stray model chatter is never spoken.
    A hazard's direction is always "stop".
    """
    reply, direction = split_direction(text)
    head = reply.upper()
    for kind in ("HAZARD", "SAY"):
        if head.startswith(kind):
            message = reply[len(kind):].lstrip(" :\n\t").strip()
            if message and len(message) <= MAX_UPDATE_CHARACTERS:
                return {"kind": kind.lower(), "text": message,
                        "direction": "stop" if kind == "HAZARD" else direction}
    return {"kind": "quiet", "text": "", "direction": "none"}
