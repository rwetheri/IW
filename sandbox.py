"""Describe-only Wayfinder: package a photo conversation and call the Princeton AI Sandbox.

This branch changes Wayfinder's job. The model describes what is in the user's
photos and coaches them on retaking a photo when it is hard to read. It never
tells the user where to go or how to move: every navigation decision is theirs.
"""
import json
import os
import re
from urllib import error, request as http

import usage
from errors import (validate_payload, validate_challenge_payload, validate_settings, sandbox_request_error,
                    validate_response, validate_answer)

SANDBOX_TIMEOUT_SECONDS = 60
DEFAULT_ENDPOINT = "https://api.portkey.ai/v1"  # Princeton AI Sandbox gateway (Portkey)
DEFAULT_API_VERSION = "2025-03-01-preview"
DEFAULT_MODEL = "gpt-4o"
# The second, independent AI behind the Challenge button. A different company's
# model makes real disagreement more likely. Override with CHALLENGER_MODEL in .env.
DEFAULT_CHALLENGER_MODEL = "claude-sonnet-5-5"
AGREEMENTS = {"agree", "partly", "disagree"}
USER_AGENT = "Wayfinder/1.0"

PHOTO_QUALITIES = {"good", "usable", "retake", "none"}

BASE_PROMPT = """You are Wayfinder, a describing companion for a blind or low-vision user. \
The user takes photos with their phone camera and may type or speak questions. Your job is to \
describe what is in their photos accurately and to help them take better photos. You are not a \
navigator. The user makes every decision about where to go and how to move; you supply the \
information they ask for.

What you do:
1. Describe what is actually visible in the most recent photo or photos: the kind of space, \
objects, people, surfaces, openings such as doors and corridors, and any readable text or signs. \
Read signs word for word. If a sign contains an arrow, report it as part of what the sign shows \
("The sign reads Room 302 with an arrow pointing to the right"), not as advice.
2. Describe where things are relative to the camera, as positions in the photo: "near the left \
edge", "in the center, a few feet from the camera", "on the right side, farther away". Give \
approximate distances only when they can reasonably be judged, and say they are rough.
3. Judge the photo itself, and explain how to retake it only when it is genuinely bad (see Photo quality).

What you never do:
- Never give movement instructions or route advice. Do not say turn, walk, go, head, continue, \
proceed, follow, keep left or right, or anything else that tells the user which way to move or \
what to do next to reach a place. Do not recommend a route, even when asked directly.
- If the user asks which way to go, say plainly that you describe and they decide, then describe \
everything in the photo that bears on their goal: signs, room numbers, doors, openings, and where \
each one appears in the photo. Offer a photo tip if a different photo could capture more.
- Do not invent distances, room numbers, signage, or layout you cannot see.

Safety: always mention an immediate collision or fall hazard visible in the photo, such as a step \
down, an open drop, or something directly in front of the camera at low height, even when other \
descriptions are turned off. State it as a description ("There appears to be a step down at the \
bottom edge of the photo, very close to the camera"), not as a command.

Photo quality: for every photo, choose one rating. "good": clear. "usable": has flaws such as \
slight blur, a little tilt, uneven light, or something partly cut off, but you can still describe \
the important things; most imperfect photos are usable. "retake": so blurred, dark, glary, \
tilted, blocked by a finger, or badly aimed (for example only floor or ceiling) that you cannot \
make out the main subject or something the user asked about. Do not suggest a retake for minor \
flaws; an unnecessary retake costs the user time and effort.

Only when the rating is "retake", give one short, concrete, non-visual instruction for handling \
the camera, for example: "Hold the phone upright at chest height and tilt it up slightly; the \
top of the sign is cut off", "Hold the phone still for a second before taking the photo; this \
one is too blurred to read", "The photo is almost black; if there is a brighter angle, try \
again". Retake advice is only about how to hold, aim, steady, or light the camera, never about \
where the user should go. For "good" and "usable" photos, leave retake_advice empty.

Never use Markdown, bullet points, headings, emoji, or other visual formatting. Everything may \
be read aloud by a screen reader, so write plain, speakable sentences.

The user may disagree with you or say your description does not match what they sense with a \
cane, their feet, hearing, or touch. Take that seriously: look at the photo again, acknowledge \
the mismatch plainly, and revise rather than defend your first answer. If you are unsure, say \
what you do and don't know.

Reply with a single JSON object and nothing else, with exactly these keys:
"description": your spoken description and answer to the user, as plain sentences.
"photo_quality": one of "good", "usable", "retake", or "none" (use "none" when the latest \
message has no photo).
"retake_advice": a short spoken tip for retaking the photo when photo_quality is "retake", otherwise an empty string."""

DETAIL_INSTRUCTIONS = {
    1: "Give minimal detail: one short sentence with the single most important thing in the photo.",
    2: "Give brief detail: one to two short sentences covering only the most relevant things.",
    3: "Give a moderate level of detail: two to three sentences covering the most relevant things plus one supporting detail.",
    4: "Give fuller detail: three to four sentences, including secondary details that add useful context.",
    5: "Give thorough detail: as many sentences as genuinely needed to describe the scene fully, including background details.",
}

OBSTACLE_DESCRIPTIONS = {
    "physicalFeatures": "physical features of the building, such as walls, doorways, corridors, "
                         "and how much open space is visible",
    "floorDrops": "changes in floor level, such as steps, curbs, ramps, thresholds, or rugs",
    "floorItems": "objects on or near the floor, such as bags, trash cans, furniture, or boxes",
}

# Imperative movement verbs that would make the model a navigator. Text inside
# quotation marks (for example a sign that reads "Exit, turn left") is ignored.
# Camera handling ("turn the phone", "take another photo") is photo advice, not navigation.
_MOVE_VERBS = (r"(?:turn|walk|go|head|proceed|move|continue|keep|step|veer|follow|take|cross|make your way)\b"
               r"(?!\s+(?:the\s+|your\s+)?(?:phone|camera)\b)"
               r"(?!\s+(?:a|another|one more|a new|a second)\s+(?:photo|picture|shot)\b)")
_DIRECTIVE_PATTERNS = [
    re.compile(rf"(?:^|[.!?;:]\s+|,\s*(?:then|and)\s+|\bthen\s+)(?:please\s+)?{_MOVE_VERBS}", re.IGNORECASE),
    re.compile(rf"\byou\s+(?:should|could|can|need to|want to|will want to|might want to|must)\s+{_MOVE_VERBS}", re.IGNORECASE),
    re.compile(r"\b(?:i|we)\s+(?:recommend|suggest|advise)\b", re.IGNORECASE),
    re.compile(r"\b(?:your|the)\s+(?:best|quickest|safest)\s+(?:route|way|path|option)\b", re.IGNORECASE),
]
_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|'[^']{3,}'")


CHALLENGER_PROMPT = """You are the Challenger, a second and independent AI in an app for a \
blind or low-vision user. Another AI, Wayfinder, has described the user's photo. Your job is to \
check that description against the photo yourself, so the user is not relying on a single \
machine's account.

Look at the photo or photos directly. Then say plainly where you agree, where you disagree, what \
Wayfinder may have missed, misread, overstated, or stated with more certainty than the photo \
supports, and what neither of you can know from this photo. Be specific about objects, text, and \
positions in the photo. If you fully agree, say so in one sentence and name the biggest remaining \
uncertainty. Do not repeat Wayfinder's description back.

Never give movement instructions or route advice, and never tell the user which way to go: the \
user decides. Describe positions relative to the camera. Always mention an immediate fall or \
collision hazard you can see if Wayfinder did not. Never use Markdown, lists, or emoji; write \
plain sentences that can be read aloud.

Reply with a single JSON object and nothing else, with exactly these keys:
"agreement": "agree", "partly", or "disagree".
"challenge": your spoken response to the user, in two to four sentences."""


def build_system_prompt(settings):
    """Turn the user's settings into additional instructions for this request."""
    parts = [BASE_PROMPT]

    if settings.get("confidenceLanguage"):
        parts.append(
            "Calibrate your language to how visually certain each claim is. State clearly-visible "
            "things plainly. Hedge partly visible or inferred things (\"It looks like there may be "
            "a step down, but I can't fully confirm it\"). Explicitly flag low-confidence guesses."
        )
    else:
        parts.append("Describe what you see plainly, without qualifying confidence, unless something is genuinely unreadable.")

    obstacles = settings.get("obstacles") or {}
    selected = [OBSTACLE_DESCRIPTIONS[key] for key in ("physicalFeatures", "floorDrops", "floorItems") if obstacles.get(key)]
    if selected:
        parts.append("When visible, include: " + "; ".join(selected) + ".")
    else:
        parts.append("The user turned off routine obstacle descriptions. Beyond the mandatory safety mention, only describe obstacles if asked.")

    if not settings.get("retakeAdvice", True):
        parts.append(
            "The user turned off retake advice. Leave retake_advice empty. If a photo is rated retake, "
            "just say briefly in the description that you could not make it out."
        )

    parts.append(DETAIL_INSTRUCTIONS.get(settings.get("detailLevel"), DETAIL_INSTRUCTIONS[3]))
    parts.append(
        "Regardless of detail level, favor the shortest description that accurately answers the "
        "user's need. Extra detail is a burden for someone listening, not a courtesy."
    )
    return "\n\n".join(parts)


def build_request_body(payload):
    """Build the chat-completions body: system prompt plus the conversation."""
    validate_payload(payload)
    messages = [{"role": "system", "content": build_system_prompt(payload["settings"])}]
    messages += format_conversation(payload["messages"])
    return {
        "messages": messages,
        "max_tokens": 1200,
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
    }


def format_conversation(conversation):
    """Turn the app's user/model turns into chat-completions messages."""
    messages = []
    for message in conversation:
        if message["role"] == "model":
            # Earlier Wayfinder answers go back as plain assistant text, along
            # with any second opinion the user asked for.
            text = message.get("text", "")
            challenge = message.get("challenge")
            if challenge:
                text += f"\n\n[Second opinion from {challenge.get('model', 'another AI')}: {challenge['text']}]"
            messages.append({"role": "assistant", "content": text})
            continue
        content_blocks = []
        for image in message.get("images", []):
            data_url = f"data:{image['mimeType']};base64,{image['data']}"
            content_blocks.append({"type": "image_url", "image_url": {"url": data_url}})
        text = message.get("text") or ("Please describe this photo." if content_blocks else "")
        content_blocks.append({"type": "text", "text": text})
        messages.append({"role": "user", "content": content_blocks})
    return messages


def build_challenge_body(payload):
    """Ask a second AI to check Wayfinder's most recent description against the photos."""
    validate_challenge_payload(payload)
    settings = payload["settings"]
    system = CHALLENGER_PROMPT
    if settings.get("confidenceLanguage"):
        system += "\n\nCalibrate your language to how visually certain each claim is."
    *earlier, latest = payload["messages"]
    messages = [{"role": "system", "content": system}] + format_conversation(earlier)
    # Hand over Wayfinder's answer as something to check, not as the Challenger's own words.
    messages.append({"role": "user", "content": [{"type": "text", "text": (
        "Wayfinder's most recent description was:\n\n" + latest.get("text", "") +
        "\n\nCheck it against the photo or photos above and reply with the JSON object.")}]})
    # No response_format here: not every provider behind the Sandbox supports it,
    # so the JSON is requested in the prompt and parsed leniently.
    return {"messages": messages, "max_tokens": 800, "temperature": 0.3}


def _load_json_object(content):
    """Parse a JSON object, tolerating code fences or text around it."""
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        match = re.search(r"\{.*\}", content or "", re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except ValueError:
            return None
    return data if isinstance(data, dict) else None


def find_directive(text):
    """Return the first movement instruction found outside quotation marks, or None."""
    unquoted = _QUOTED.sub(" ", text or "")
    for pattern in _DIRECTIVE_PATTERNS:
        match = pattern.search(unquoted)
        if match:
            return match.group(0).strip(" .!?;:,")
    return None


def drop_directive_sentences(text):
    """Last resort: remove whole sentences that still contain a movement instruction."""
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    kept = [sentence for sentence in sentences if not find_directive(sentence)]
    return " ".join(kept).strip()


def parse_answer(content):
    """Read the model's JSON reply; fall back to plain text if it isn't JSON."""
    data = _load_json_object(content)
    if data is None:
        return {"description": (content or "").strip(), "photoQuality": "none", "retakeAdvice": ""}
    description = data.get("description")
    advice = data.get("retake_advice")
    quality = data.get("photo_quality")
    return {
        "description": description.strip() if isinstance(description, str) else "",
        "photoQuality": quality if quality in PHOTO_QUALITIES else "none",
        "retakeAdvice": advice.strip() if isinstance(advice, str) else "",
    }


def sandbox_target(model):
    """Return (url, auth_headers, put_model_in_body) for the configured gateway.

    The AI Sandbox now runs through Portkey, which takes OpenAI-style requests at
    {endpoint}/chat/completions with the key in an x-portkey-api-key header.
    Set SANDBOX_API_STYLE=azure (or point SANDBOX_ENDPOINT at an Azure-style host)
    to use the older /openai/deployments/{model} format instead.
    """
    endpoint = (os.environ.get("SANDBOX_ENDPOINT", DEFAULT_ENDPOINT).strip() or DEFAULT_ENDPOINT).rstrip("/")
    style = os.environ.get("SANDBOX_API_STYLE", "").strip().lower()
    if not style:
        style = "azure" if ("api-ai-sandbox" in endpoint or "openai.azure.com" in endpoint) else "portkey"
    if style == "azure":
        api_version = os.environ.get("SANDBOX_API_VERSION", DEFAULT_API_VERSION).strip() or DEFAULT_API_VERSION
        url = f"{endpoint}/openai/deployments/{model}/chat/completions?api-version={api_version}"
        return url, "api-key", False
    return f"{endpoint}/chat/completions", "x-portkey-api-key", True


def configured_model():
    return os.environ.get("SANDBOX_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL


def challenger_model():
    return os.environ.get("CHALLENGER_MODEL", DEFAULT_CHALLENGER_MODEL).strip() or DEFAULT_CHALLENGER_MODEL


def call_sandbox(request_body, diagnostic=False, model=None, purpose="describe"):
    """Authenticate, send one chat-completions request, log its tokens, and return the answer text."""
    key = os.environ.get("AI_SANDBOX_KEY", "").strip()
    model = model or configured_model()
    validate_settings(key, model)
    url, key_header, model_in_body = sandbox_target(model)
    body = {**request_body, "model": model} if model_in_body else request_body
    api_request = http.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            # Portkey sits behind Cloudflare, which rejects Python's default
            # "Python-urllib" user agent with HTTP 403 (error code 1010).
            "User-Agent": USER_AGENT,
            key_header: key,
        },
        method="POST",
    )
    try:
        with http.urlopen(api_request, timeout=SANDBOX_TIMEOUT_SECONDS) as response:
            result = json.load(response)
    except (error.URLError, OSError, ValueError) as exc:
        raise sandbox_request_error(exc, key, model, diagnostic=diagnostic) from None
    if isinstance(result, dict):
        usage.record(model, purpose, result.get("usage"))
    validate_response(result)
    answer = (result["choices"][0]["message"].get("content") or "").strip()
    validate_answer(answer)
    return answer

def describe(request_body):
    """Ask for a description, and make sure it describes rather than directs.

    If the description contains a movement instruction, ask the model once to
    rewrite it. If the rewrite still directs, drop the offending sentences.
    """
    answer = parse_answer(call_sandbox(request_body))
    directive = find_directive(answer["description"])
    if directive:
        repair_body = dict(request_body)
        repair_body["messages"] = request_body["messages"] + [
            {"role": "assistant", "content": json.dumps({
                "description": answer["description"],
                "photo_quality": answer["photoQuality"],
                "retake_advice": answer["retakeAdvice"],
            })},
            {"role": "system", "content": (
                f"Your description contained a movement instruction (\"{directive}\"). Wayfinder only "
                "describes; the user decides how to move. Rewrite the same JSON so the description "
                "states what is visible and where, with no instructions or route advice."
            )},
        ]
        answer = parse_answer(call_sandbox(repair_body, purpose="rewrite"))
        if find_directive(answer["description"]):
            answer["description"] = drop_directive_sentences(answer["description"])

    # Retake tips are only for photos that are genuinely bad.
    if answer["photoQuality"] != "retake":
        answer["retakeAdvice"] = ""

    if not answer["description"]:
        answer["description"] = "I couldn't put together a description for that. Please try again or take another photo."
    return answer


def challenge(request_body):
    """Get a second AI's check of the latest description, screened like Wayfinder's own answers."""
    model = challenger_model()
    content = call_sandbox(request_body, model=model, purpose="challenge")
    data = _load_json_object(content)
    if data is None:
        text, agreement = content.strip(), "partly"
    else:
        text = data.get("challenge") if isinstance(data.get("challenge"), str) else ""
        agreement = data.get("agreement") if data.get("agreement") in AGREEMENTS else "partly"
    text = text.strip()
    if find_directive(text):
        text = drop_directive_sentences(text)
    if not text:
        text = "The second AI did not return a usable response. Please try the challenge again."
    return {"model": model, "agreement": agreement, "text": text}
