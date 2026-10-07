"""Validation, AI Sandbox failures, and error responses."""
import base64
import binascii
import json
import re
import socket
import ssl
from urllib import error

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES_PER_MESSAGE = 4
MAX_IMAGES_PER_CONVERSATION = 24
MAX_MESSAGES = 39  # 20 user turns and 19 previous model answers.
MAX_USER_CHARACTERS = 4000
MAX_ANSWER_CHARACTERS = 16000
MAX_CONVERSATION_CHARACTERS = 150000
SUPPORTED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}


class APIError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def validate_settings(key, model):
    if not key:
        raise APIError(503, "The server needs AI_SANDBOX_KEY. Add it to your .env file and restart the server.")
    if not re.fullmatch(r"[a-zA-Z0-9._-]+", model):
        raise APIError(503, "Check the server's SANDBOX_MODEL setting.")


def _validate_image(image):
    if not isinstance(image, dict) or image.get("mimeType") not in SUPPORTED_IMAGE_TYPES:
        raise APIError(400, "Choose a JPG, PNG or WebP photo.")
    data = image.get("data")
    # Base64 uses four characters for every three bytes (rounded up).
    max_encoded_length = ((MAX_IMAGE_BYTES + 2) // 3) * 4
    if not isinstance(data, str) or len(data) > max_encoded_length:
        raise APIError(413, "Each photo must be under 10 MB.")
    try:
        decoded = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error):
        raise APIError(400, "Could not read the photo data.") from None
    signatures = {
        "image/jpeg": decoded.startswith(b"\xff\xd8\xff"),
        "image/png": decoded.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": decoded.startswith(b"RIFF") and decoded[8:12] == b"WEBP",
    }
    if not decoded or len(decoded) > MAX_IMAGE_BYTES or not signatures[image["mimeType"]]:
        raise APIError(400, "The photo data does not match its image format.")


def _validate_wayfinder_settings(settings):
    if not isinstance(settings, dict):
        raise APIError(400, "Missing settings.")
    if not isinstance(settings.get("confidenceLanguage"), bool):
        raise APIError(400, "Invalid settings.")
    obstacles = settings.get("obstacles")
    if not isinstance(obstacles, dict) or not all(
        isinstance(obstacles.get(key), bool) for key in ("physicalFeatures", "floorDrops", "floorItems")
    ):
        raise APIError(400, "Invalid settings.")
    # This branch has no navigation mode: Wayfinder only describes.
    if not isinstance(settings.get("retakeAdvice", True), bool):
        raise APIError(400, "Invalid settings.")
    detail_level = settings.get("detailLevel")
    if not isinstance(detail_level, int) or isinstance(detail_level, bool) or not 1 <= detail_level <= 5:
        raise APIError(400, "Invalid settings.")


def validate_payload(payload, ends_with="user"):
    """Reject invalid or oversized inputs before building the API contents.

    A normal request ends with the user's new message. A challenge request ends
    with the Wayfinder answer being challenged.
    """
    if not isinstance(payload, dict):
        raise APIError(400, "Expected a conversation and settings.")
    messages = payload.get("messages")
    _validate_wayfinder_settings(payload.get("settings"))
    expected_parity = 1 if ends_with == "user" else 0
    max_messages = MAX_MESSAGES if ends_with == "user" else MAX_MESSAGES + 1
    if (not isinstance(messages, list) or not 1 <= len(messages) <= max_messages
            or len(messages) % 2 != expected_parity):
        raise APIError(400, "Start a new conversation after 20 messages.")

    total_characters = 0
    total_images = 0
    for index, message in enumerate(messages):
        # Turns alternate: user, model, user, model, ...
        if index % 2 == 0:
            role = "user"
            character_limit = MAX_USER_CHARACTERS
        else:
            role = "model"
            character_limit = MAX_ANSWER_CHARACTERS
        if not isinstance(message, dict) or message.get("role") != role:
            raise APIError(400, "Invalid conversation order.")

        text = message.get("text", "")
        if not isinstance(text, str) or len(text) > character_limit:
            raise APIError(400, "A conversation message is invalid or too long.")

        images = message.get("images", [])
        if role == "model":
            if images:
                raise APIError(400, "Invalid conversation order.")
            challenge = message.get("challenge")
            if challenge is not None:
                if (not isinstance(challenge, dict) or not isinstance(challenge.get("text"), str)
                        or len(challenge["text"]) > MAX_ANSWER_CHARACTERS
                        or not isinstance(challenge.get("model", ""), str) or len(challenge.get("model", "")) > 100):
                    raise APIError(400, "A second opinion in this conversation is invalid.")
                total_characters += len(challenge["text"])
        else:
            if not isinstance(images, list) or len(images) > MAX_IMAGES_PER_MESSAGE:
                raise APIError(400, f"A message can include at most {MAX_IMAGES_PER_MESSAGE} photos.")
            for image in images:
                _validate_image(image)
            total_images += len(images)
            if not text.strip() and not images:
                raise APIError(400, "Add a message or attach a photo.")

        total_characters += len(text)

    if total_characters > MAX_CONVERSATION_CHARACTERS:
        raise APIError(400, "This conversation is too long. Start a new one.")
    if total_images > MAX_IMAGES_PER_CONVERSATION:
        raise APIError(400, "This conversation has too many photos. Start a new one.")


def validate_challenge_payload(payload):
    validate_payload(payload, ends_with="model")
    latest = payload["messages"][-1]
    if not latest.get("text", "").strip():
        raise APIError(400, "There is no description to challenge yet.")


def error_detail(exc, key):
    """Read the AI Sandbox's diagnostic message without printing the API key."""
    detail = "No readable error details returned."
    raw = b""
    try:
        raw = exc.read(65536)
    except (AttributeError, OSError):
        pass
    try:
        message = json.loads(raw).get("error", {}).get("message")
        if isinstance(message, str):
            message = message.replace(key, "[REDACTED]")
            detail = " ".join(message.split())[:1500]
    except (ValueError, AttributeError):
        if raw:
            text = raw.decode("utf-8", errors="replace").replace(key, "[REDACTED]")
            detail = "Non-JSON response: " + " ".join(text.split())[:1500]
    return detail


def connection_error(exc):
    """Describe network failures without exposing request details or credentials."""
    reason = exc
    if isinstance(exc, error.URLError):
        reason = exc.reason
    if isinstance(reason, TimeoutError):
        return APIError(504, "The AI Sandbox request timed out after waiting up to 60 seconds for network activity. Please retry.")
    if isinstance(reason, ssl.SSLCertVerificationError):
        return APIError(502, "Python could not verify the AI Sandbox's HTTPS certificate. Check the certificates for the Python installation running this server.")
    if isinstance(reason, socket.gaierror):
        return APIError(502, "Python could not resolve the AI Sandbox's server address. Check your internet connection or DNS settings and retry.")
    if isinstance(reason, ssl.SSLError):
        return APIError(502, "The secure connection to the AI Sandbox failed. Check your network or proxy settings and retry.")
    return APIError(502, "The connection to the AI Sandbox failed or was interrupted. Check your network or proxy settings and retry.")


def sandbox_request_error(exc, key, model, diagnostic=False):
    """Translate a failed request into an APIError; this makes no network calls."""
    if isinstance(exc, error.HTTPError):
        if diagnostic:
            detail = error_detail(exc, key)
            return APIError(502, f"AI Sandbox HTTP {exc.code}; model={model}\n{detail}")
        # Never return the AI Sandbox's raw error body: it may contain request details.
        messages = {
            400: "The AI Sandbox rejected the request. Check your key and try another photo.",
            401: "The AI Sandbox could not authenticate the API key. Check the server's key and restart it.",
            403: "The AI Sandbox denied access. Check your API key permissions and project access.",
            404: "The configured model is unavailable. Set SANDBOX_MODEL to a model your AI Sandbox key can use, such as gpt-4o.",
            429: "The AI Sandbox's quota or rate limit was reached. Wait and retry, or check your AI Sandbox quota.",
        }
        return APIError(429 if exc.code == 429 else 502,
                       messages.get(exc.code, "The AI Sandbox is temporarily unavailable. Please retry."))
    if isinstance(exc, (TimeoutError, error.URLError, OSError)):
        return connection_error(exc)
    return APIError(502, "The AI Sandbox returned an unreadable response. Please retry.")

def validate_response(result):
    """Check that the AI Sandbox returned a completed answer."""
    if not isinstance(result, dict):
        raise APIError(502, "The AI Sandbox returned an unexpected response. Please retry.")
    choices = result.get("choices") or []
    if not choices or not isinstance(choices[0], dict) or not isinstance(choices[0].get("message"), dict):
        raise APIError(422, "The AI Sandbox returned no answer for this photo or question. Try a different photo or wording.")
    finish_reason = choices[0].get("finish_reason")
    if finish_reason == "content_filter":
        raise APIError(422, "The AI Sandbox's content filter blocked this answer. Try a different photo or wording.")
    if finish_reason not in (None, "stop"):
        raise APIError(422, "The AI Sandbox could not complete this answer. Try a shorter question or a different photo.")


def validate_answer(text):
    if not text or len(text) > MAX_ANSWER_CHARACTERS:
        raise APIError(502, "The AI Sandbox returned no usable answer. Please retry.")


def model_error(exc):
    return {"error": exc.message}, exc.status


def request_error(exc):
    return {"error": exc.description}, exc.code
