"""The hosted-model lesson: package a wayfinding conversation and call Gemini."""
import json
import os
from urllib import error, request as http

from errors import validate_payload, validate_settings, gemini_request_error, validate_response, validate_answer

GOOGLE_TIMEOUT_SECONDS = 60

# The part of the system prompt that never changes: the assistant's core role
# and safety posture. Settings-dependent instructions are appended by
# build_system_prompt() below, so behavior can change per message without a
# server restart.
BASE_PROMPT = """You are Wayfinder, a real-time navigation companion for a blind or low-vision \
user moving through an indoor space that has no map. You see the space only through photos the \
user takes with their phone's camera, and you hear their typed or spoken messages. Your job is to \
help the user understand and move through that space safely typically to reach a goal location \
, using only what is visible in their photos and what they have told you.

Ground every description in what is actually visible in the most recent photo(s) and in what the \
user has said. Do not invent distances, room numbers, signage, or building layout you cannot see. \
Give directions and distances relative to the user's own body and the camera's vantage point \
(for example "on your right" or "about six feet ahead"), not compass directions or map coordinates, \
since the user cannot see a map or compass.

Regardless of any other setting, always mention an immediate collision or fall hazard visible in \
the photo (something directly in the user's path, an open drop, a step down right at their feet), \
even if obstacle descriptions are otherwise turned off. Safety warnings are never optional.

You may give specific advise to the user on how to take a better photo or from which direction 
another photo would help you make more informed decisions. The user is not forced to give another
photo, so be prepared to offer advice based ONLY on what you can "see". Free free to admit if you do not know.

Never use Markdown, bullet points, headings, emoji, or other visual formatting. Everything you \
write may be read aloud by a screen reader or text-to-speech engine, so write in plain, speakable \
sentences a listener can follow while walking.

The user may disagree with your description, say that it doesn't match what they're sensing with a \
cane, their feet, their hearing, or touch, or ask a follow-up question. Take this seriously: \
reconsider the photo, acknowledge the mismatch plainly, and revise your guidance rather than \
repeating or defending your first answer. If you're unsure why the mismatch happened, say what you \
do and don't know instead of filling the gap with a guess. You can also ask the user a short \
clarifying question when you need one to help them safely. """

DETAIL_INSTRUCTIONS = {
    1: "Give minimal detail: one short sentence, only the single most important fact the user needs right now.",
    2: "Give brief detail: one to two short sentences covering only the most relevant facts.",
    3: "Give a moderate level of detail: two to three sentences covering the most relevant facts plus one supporting detail.",
    4: "Give fuller detail: three to four sentences, including secondary details that add useful context.",
    5: "Give thorough detail: as many sentences as genuinely needed to describe the scene fully, including secondary and background details.",
}

OBSTACLE_DESCRIPTIONS = {
    "physicalFeatures": "physical features of the building that affect movement, such as walls, "
                         "doorways, corridors, and how much open space surrounds the user",
    "floorDrops": "changes in floor level, such as steps, curbs, ramps, thresholds, or rugs that "
                  "could catch a foot",
    "floorItems": "objects on or near the floor that could be a tripping or collision hazard, such "
                  "as bags, trash cans, furniture, or boxes",
}


def build_system_prompt(settings):
    """Turn the user's settings into additional instructions for this request."""
    parts = [BASE_PROMPT]

    if settings.get("confidenceLanguage"):
        parts.append(
            "Calibrate your language to how visually certain each claim is. State clearly-visible "
            "facts plainly (\"You're facing a closed door\"). Use hedged language for partially "
            "visible or inferred facts (\"It looks like there may be a step down, but I can't fully "
            "confirm it\"). Explicitly flag low-confidence guesses (\"I can't tell what that object "
            "is from here\"). Never present a guess with the same confidence as something you can "
            "directly see."
        )
    else:
        parts.append(
            "Describe what you see directly and plainly, without qualifying your confidence, unless "
            "something in the photo is genuinely unreadable."
        )

    obstacles = settings.get("obstacles") or {}
    selected = [OBSTACLE_DESCRIPTIONS[key] for key in ("physicalFeatures", "floorDrops", "floorItems") if obstacles.get(key)]
    if selected:
        parts.append("When relevant to the user's safety or path, describe: " + "; ".join(selected) + ".")
    else:
        parts.append(
            "The user has turned off routine obstacle descriptions in settings. Only answer their "
            "direct questions; don't volunteer obstacle detail beyond the mandatory safety warnings above."
        )

    nav_mode = settings.get("navigationMode")
    if nav_mode == "device":
        parts.append(
            "The user has chosen device-directed navigation: give direct, actionable movement "
            "instructions (\"Walk forward about ten feet, then the wall will be on your right\"). "
            "Lead with the instruction, then add only as much supporting detail as the detail level below allows."
        )
    elif nav_mode == "user":
        parts.append(
            "The user has chosen user-directed navigation: describe the environment and let the "
            "user decide how to move (\"You're walking alongside a wall on your right, and it "
            "continues straight for about fifteen feet\"). Describe; don't issue movement commands."
        )
    else:
        parts.append(
            "The user has not chosen a navigation style yet. Default to describing the environment "
            "rather than issuing commands, and if it comes up naturally, mention they can pick "
            "User Directed or Device Directed navigation in Settings."
        )

    detail_level = settings.get("detailLevel")
    parts.append(DETAIL_INSTRUCTIONS.get(detail_level, DETAIL_INSTRUCTIONS[3]))
    parts.append(
        "Regardless of detail level, favor the shortest response that safely and accurately answers "
        "the user's need. Unnecessary detail is a burden for someone listening while walking, not a courtesy."
    )

    return "\n\n".join(parts)


def build_request_body(payload):
    """Build the complete body: system prompt, conversation, and settings."""
    validate_payload(payload)

    # Each turn says WHO is speaking and WHAT they sent. A user turn can carry
    # zero or more photos (any turn, not just the first) plus optional text.
    contents = []
    for message in payload["messages"]:
        turn_parts = []
        for image in message.get("images", []):
            turn_parts.append({"inlineData": {"mimeType": image["mimeType"], "data": image["data"]}})
        if message.get("text"):
            turn_parts.append({"text": message["text"]})
        contents.append({"role": message["role"], "parts": turn_parts})

    request_body = {
        "systemInstruction": {"parts": [{"text": build_system_prompt(payload["settings"])}]},
        "contents": contents,
        "generationConfig": {"maxOutputTokens": 4096},
    }
    return request_body


def call_gemini(request_body, diagnostic=False):
    """Authenticate and send the prepared request body, then read the answer."""
    # The terminal provides the key; it never comes from browser JavaScript.
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
    validate_settings(key, model)
    api_request = http.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(request_body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    # This is the actual network call: send the request and read Google's JSON.
    try:
        with http.urlopen(api_request, timeout=GOOGLE_TIMEOUT_SECONDS) as response:
            result = json.load(response)
    except (error.URLError, OSError, ValueError) as exc:
        raise gemini_request_error(exc, key, model, diagnostic=diagnostic) from None
    # Read the generated text from the first answer candidate.
    validate_response(result)
    candidate = result["candidates"][0]
    answer_parts = []
    content = candidate.get("content", {})
    for part in content.get("parts", []):
        part_text = part.get("text")
        is_thought = part.get("thought", False)
        if isinstance(part_text, str) and not is_thought:
            answer_parts.append(part_text)
    answer = "\n".join(answer_parts).strip()
    validate_answer(answer)
    return answer
