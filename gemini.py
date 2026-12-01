"""Package a wayfinding conversation and call the Princeton AI Sandbox.

The file keeps its original name; the model is now reached through the AI Sandbox.
"""
import io
import json
import os
from urllib import error, request as http

from directions import DIRECTION_RULE
from preferences import SUGGESTION_RULE, preference_prompt_parts
from errors import validate_payload, validate_settings, sandbox_request_error, validate_response, validate_answer

SANDBOX_TIMEOUT_SECONDS = 60
DEFAULT_ENDPOINT = "https://api.portkey.ai/v1"  # Princeton AI Sandbox gateway (Portkey)
DEFAULT_API_VERSION = "2025-03-01-preview"
DEFAULT_MODEL = "gpt-4o"
USER_AGENT = "Wayfinder/1.0"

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


# Applies at every detail level: the user is listening while moving, often while
# also using a cane or guide dog and paying attention to sound around them.
LISTENING_LOAD_RULES = (
    "Keep the user's mental load low; they are listening while walking and paying attention to "
    "their surroundings. Say the single most important thing first: a hazard if there is one, "
    "otherwise the next thing to do or know. Give at most one movement step at a time, then let "
    "the user act and check back, instead of a chain of several turns. Use at most two numbers "
    "(such as distances) in a reply. Don't list everything in view; mention only what affects their "
    "path or goal.\n\n"
    "End as soon as the useful information ends. Never close with an offer or check-in, such as "
    "\"Let me know if you need anything else,\" \"Would you like more help?\", \"Feel free to ask,\" "
    "\"I'm here to help,\" or \"Is there anything else?\" The user will ask when they want more. Ask a "
    "question only when you truly need an answer to guide them safely, and make it specific "
    "(\"Is the door on your left open?\"), never a general offer.\n\n"
    "Say only what is new since your earlier replies in this conversation. Don't re-describe the "
    "scene, restate earlier directions, or repeat earlier warnings, even in different words, unless "
    "something changed, the user asked, or a hazard you mentioned is now directly in their path "
    "(then mention it again in a few words). Getting closer to something you already described is "
    "not new. If a new photo shows nothing new, say so in one short sentence and give the next step."
)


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

    parts.extend(preference_prompt_parts(settings))

    parts.append(LISTENING_LOAD_RULES)

    detail_level = settings.get("detailLevel")
    parts.append(DETAIL_INSTRUCTIONS.get(detail_level, DETAIL_INSTRUCTIONS[3]))
    parts.append(
        "Regardless of detail level, favor the shortest response that safely and accurately answers "
        "the user's need. Unnecessary detail is a burden for someone listening while walking, not a courtesy."
    )
    parts.append(DIRECTION_RULE)

    return "\n\n".join(parts)


def build_chat_system_prompt(settings):
    """The chat prompt: the shared rules plus the rule for suggesting settings.

    Live mode and the second check use build_system_prompt without it, since they
    never suggest settings.
    """
    return build_system_prompt(settings) + "\n\n" + SUGGESTION_RULE


def build_request_body(payload):
    """Build the complete body: system prompt, conversation, and settings."""
    validate_payload(payload)

    messages = [{"role": "system", "content": build_chat_system_prompt(payload["settings"])}]
    for message in payload["messages"]:
        content_blocks = []
        for image in message.get("images", []):
            data_url = f"data:{image['mimeType']};base64,{image['data']}"
            content_blocks.append({"type": "image_url", "image_url": {"url": data_url}})
        if message.get("text"):
            content_blocks.append({"type": "text", "text": message["text"]})
        # The browser labels Wayfinder's earlier answers "model"; the AI Sandbox
        # expects "assistant", with the content as a plain string.
        if message["role"] == "model":
            messages.append({"role": "assistant", "content": message.get("text", "")})
        else:
            messages.append({"role": "user", "content": content_blocks})

    return {"messages": messages, "max_tokens": 2000, "temperature": 0.0}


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


# Models that rejected a temperature setting during this run; it's left out for them.
_NO_TEMPERATURE = set()


def call_gemini(request_body, diagnostic=False, model=None, timeout=SANDBOX_TIMEOUT_SECONDS):
    """Authenticate, send one chat-completions request, and return the answer text.

    model defaults to SANDBOX_MODEL; verify.py passes a different one for the second check.
    """
    key = os.environ.get("AI_SANDBOX_KEY", "").strip()
    model = model or os.environ.get("SANDBOX_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    validate_settings(key, model)
    url, key_header, model_in_body = sandbox_target(model)
    body = {**request_body, "model": model} if model_in_body else dict(request_body)
    if model in _NO_TEMPERATURE:
        body.pop("temperature", None)

    def send(body):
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
        with http.urlopen(api_request, timeout=timeout) as response:
            return json.load(response)

    try:
        try:
            result = send(body)
        except error.HTTPError as exc:
            # Some newer models (such as recent Claude models) reject a temperature
            # setting with HTTP 400. Retry once without it, and remember the model.
            details = exc.read()
            if exc.code == 400 and "temperature" in body and b"temperature" in details:
                _NO_TEMPERATURE.add(model)
                body.pop("temperature")
                result = send(body)
            else:
                raise error.HTTPError(exc.url, exc.code, exc.reason, exc.headers, io.BytesIO(details)) from None
    except (error.URLError, OSError, ValueError) as exc:
        raise sandbox_request_error(exc, key, model, diagnostic=diagnostic) from None
    validate_response(result)
    answer = (result["choices"][0]["message"].get("content") or "").strip()
    validate_answer(answer)
    return answer

