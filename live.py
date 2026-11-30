"""Live mode: decide, frame by frame, whether to say anything at all.

The browser sends one camera frame every few seconds, plus the user's goal and the
last few things Live mode said. The model answers QUIET (most of the time), SAY with
a short update, or HAZARD with a warning that is spoken immediately. Hazards skip the
second-AI check, since a warning that arrives late is worse than an unchecked one;
QUIET and SAY replies are reviewed by verify.verify_live_reply when VERIFIER_MODEL is set.
"""
from errors import APIError, MAX_USER_CHARACTERS, _validate_image, _validate_wayfinder_settings
import re

from directions import DIRECTIONS, split_direction
from gemini import build_system_prompt

LIVE_TIMEOUT_SECONDS = 20  # an older frame's answer is stale; better to skip it
MAX_RECENT_UPDATES = 8
# "Ahead" is the one direction a user keeps following until told otherwise. Left, right,
# and back are single moves: once made, the user is walking on again.
STANDING_DIRECTIONS = {"ahead"}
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

STANDING DIRECTION. Once you have told the user to go ahead, they keep going ahead until you say \
otherwise, and silence means "keep going." So never repeat or confirm it, in any words: do not say \
"keep going straight," "continue forward," or "the hallway continues." Speak about direction only \
when it changes (a turn, turning around, stopping, or arriving), or when the frame shows the user \
has drifted off course, for example veering toward a wall. A SAY about something new, like a sign \
or a doorway, should not restate that they are going ahead either.

All earlier rules about safety, honesty, plain speakable language, and the user's settings still \
apply. Ignore the level-of-detail instruction; in Live mode always be as brief as possible."""


def _valid_recent_item(item):
    if isinstance(item, str):
        return len(item) <= MAX_UPDATE_CHARACTERS
    if not isinstance(item, dict):
        return False
    text, direction, age = item.get("text"), item.get("direction", "none"), item.get("secondsAgo")
    return (isinstance(text, str) and len(text) <= MAX_UPDATE_CHARACTERS
            and direction in DIRECTIONS
            and (age is None or (isinstance(age, (int, float)) and not isinstance(age, bool) and 0 <= age <= 3600)))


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
            or not all(_valid_recent_item(item) for item in recent)):
        raise APIError(400, "Invalid recent updates.")


def recent_updates(payload):
    """The recent updates as dicts: {"text", "direction", "secondsAgo"}, oldest first.

    Older browsers send plain strings, which become updates with no direction or age.
    """
    updates = []
    for item in payload.get("recent", []):
        if isinstance(item, str):
            item = {"text": item}
        text = item.get("text", "").strip()
        if text:
            updates.append({"text": text, "direction": item.get("direction", "none"),
                            "secondsAgo": item.get("secondsAgo")})
    return updates


def recent_texts(payload):
    return [update["text"] for update in recent_updates(payload)]


def standing_direction(updates):
    """The newest "ahead" update the user is still following, or None.

    Any later turn, stop, arrival, or hazard ends it, since the user is no longer
    walking on that earlier instruction.
    """
    for update in reversed(updates):
        direction = update["direction"]
        if direction in STANDING_DIRECTIONS:
            return update
        if direction != "none":
            return None
    return None


def _describe_update(update):
    age = update["secondsAgo"]
    when = f"{round(age)} seconds ago: " if isinstance(age, (int, float)) else ""
    tag = f" (direction: {update['direction']})" if update["direction"] != "none" else ""
    return f"- {when}{update['text']}{tag}"


def build_live_body(payload):
    validate_live_payload(payload)
    goal = payload.get("goal", "").strip()
    updates = recent_updates(payload)
    context = ["The user's goal: " + (goal or "not stated; help them move safely.")]
    if updates:
        context.append("Your recent updates, oldest first:\n" + "\n".join(_describe_update(u) for u in updates))
    else:
        context.append("You have not said anything yet in Live mode.")
    standing = standing_direction(updates)
    if standing:
        context.append(f"Standing direction: {standing['direction']}, from your update \"{standing['text']}\". "
                       "The user is following it now. Do not repeat or confirm it.")
    else:
        context.append("Standing direction: none.")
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


# Words that only say "keep doing what you're doing." An update made only of these
# (plus stopwords) adds nothing while the user is already following that direction.
_CONTINUE_WORDS = {
    "go", "goes", "walk", "walking", "head", "heading", "move", "moving", "proceed", "carry", "on",
    "forward", "forwards", "straight", "onward", "along", "down", "up", "same", "direction", "way",
    "path", "route", "hallway", "corridor", "hall", "continues", "continuing", "keeps", "stay",
    "staying", "track", "you're", "doing", "ahead",
    "fine", "good", "great", "well", "clear", "open", "ok", "okay", "yes", "still", "few", "more",
    "bit", "little", "for", "another", "about", "until", "toward", "towards", "follow", "following",
}


def is_continuation(result, updates):
    """True if a SAY update only repeats the direction the user is already following.

    Backs up the STANDING DIRECTION rule: "Keep walking forward down the hallway"
    while the standing direction is ahead says nothing new, so it isn't spoken. An
    update that also mentions something new (a sign, a door) is kept.
    """
    standing = standing_direction(updates)
    if result["kind"] != "say" or not standing or result["direction"] != standing["direction"]:
        return False
    words = set(re.findall(r"[a-z']+", result["text"].lower()))
    return not (words - _STOPWORDS - _CONTINUE_WORDS)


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
