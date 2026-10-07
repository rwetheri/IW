"""Wayfinder (describe-and-retake): receive a conversation and settings, ask the AI Sandbox, return a description."""
import os
import sys
from dotenv import load_dotenv

# Reads AI_SANDBOX_KEY and SANDBOX_MODEL from .env next to this file. The key
# never leaves the server: the browser only ever sees whether one is present.
load_dotenv()

from flask import Flask, abort, request, send_from_directory
from werkzeug.exceptions import HTTPException
from sandbox import build_request_body, call_sandbox, describe, DEFAULT_MODEL
from errors import APIError, model_error, request_error, MAX_IMAGE_BYTES, MAX_IMAGES_PER_MESSAGE

app = Flask(__name__, static_folder=None)
# A message can carry several photos; leave headroom above the raw image limit.
app.config["MAX_CONTENT_LENGTH"] = (MAX_IMAGE_BYTES * MAX_IMAGES_PER_MESSAGE) + (2 * 1024 * 1024)
app.config["TRUSTED_HOSTS"] = ["localhost", "127.0.0.1"]


def configured_model():
    return os.environ.get("SANDBOX_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL


@app.post("/api/chat")
def chat():
    payload = request.get_json()
    request_body = build_request_body(payload)
    answer = describe(request_body)
    return {
        "text": answer["description"],
        "photoQuality": answer["photoQuality"],
        "retakeAdvice": answer["retakeAdvice"],
    }


@app.get("/api/status")
def status():
    return {
        "configured": bool(os.environ.get("AI_SANDBOX_KEY", "").strip()),
        "model": configured_model(),
    }


@app.get("/")
@app.get("/<path:filename>")
def page(filename="index.html"):
    # Serve only public files, never keys, Python source, or Git metadata.
    if filename not in {"index.html", "app.js", "app_helpers.js", "app_ui.js", "styles.css"}:
        abort(404)
    return send_from_directory(app.root_path, filename)


@app.before_request
def check_origin():
    origin = request.headers.get("Origin")
    different_origin = origin and origin != request.host_url.rstrip("/")
    cross_site_request = request.headers.get("Sec-Fetch-Site") == "cross-site"
    if different_origin or cross_site_request:
        abort(403, description="Open Wayfinder from its local server address.")


@app.after_request
def response_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


app.register_error_handler(APIError, model_error)
app.register_error_handler(HTTPException, request_error)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        from diagnostics import run_cli
        run_cli(call_sandbox, APIError)
    else:
        print("AI Sandbox model:", configured_model())
        app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "4173")))
