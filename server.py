"""Wayfinder: receive a conversation and settings, ask the AI Sandbox, return its answer."""
import hmac
import os
import secrets
import socket
import sys
from dotenv import load_dotenv

# Reads AI_SANDBOX_KEY and SANDBOX_MODEL from .env; the key never reaches the browser.
load_dotenv()

from flask import Flask, abort, redirect, request, send_from_directory
from werkzeug.exceptions import HTTPException
from gemini import build_request_body, call_gemini, DEFAULT_MODEL
from verify import verifier_model, verify_answer, verify_live_reply
from live import LIVE_TIMEOUT_SECONDS, build_live_body, is_continuation, is_repeat, parse_live_reply, recent_texts, recent_updates
from closers import trim_closers
from directions import split_direction
from preferences import split_setting
from errors import APIError, model_error, request_error, MAX_IMAGE_BYTES, MAX_IMAGES_PER_MESSAGE

app = Flask(__name__, static_folder=None)
# A message can carry several photos; leave headroom above the raw image limit.
app.config["MAX_CONTENT_LENGTH"] = (MAX_IMAGE_BYTES * MAX_IMAGES_PER_MESSAGE) + (2 * 1024 * 1024)
app.config["TRUSTED_HOSTS"] = ["localhost", "127.0.0.1"]
# Set only in phone mode: a random code that other devices must present once.
app.config["ACCESS_CODE"] = None
ACCESS_COOKIE = "wayfinder_access"
ACCESS_HEADER = "X-Wayfinder-Code"
# Where pages inside the Wayfinder app (Capacitor) come from, on iPhone and Android.
APP_ORIGINS = {"capacitor://localhost", "http://localhost", "https://localhost"}


def app_request():
    return request.headers.get("Origin") in APP_ORIGINS

# Flask connects URLs to Python functions and converts dictionaries to JSON.
@app.post("/api/chat")
def chat():
    payload = request.get_json()
    request_body = build_request_body(payload)
    draft = call_gemini(request_body)
    # A suggested setting is taken out first, so the second check never sees or drops it.
    draft, suggestion = split_setting(draft, payload["settings"])
    # A different AI model double-checks the answer (when VERIFIER_MODEL is set).
    answer, verification = verify_answer(payload, draft)
    # The model's last line names a direction; it becomes a vibration, not words.
    text, direction = split_direction(answer)
    text = trim_closers(text)  # no "Let me know if you need anything else." at the end
    if not text:
        raise APIError(502, "The AI Sandbox returned no usable answer. Please retry.")
    reply = {"text": text, "verification": verification, "direction": direction}
    if suggestion:
        # The app asks the user; nothing changes unless they say yes.
        reply["suggestion"] = suggestion
    return reply


@app.post("/api/live")
def live():
    # Live mode: one camera frame in, "quiet", a short update, or a hazard warning out.
    payload = request.get_json()
    request_body = build_live_body(payload)
    draft = parse_live_reply(call_gemini(request_body, timeout=LIVE_TIMEOUT_SECONDS))
    # The embedded challenger: a different model reviews QUIET and SAY drafts (when
    # VERIFIER_MODEL is set) and can turn a missed obstacle into a hazard. Hazards
    # skip the check and are passed on at once.
    result, verification = verify_live_reply(payload, draft, call_gemini)
    # Drop updates that only restate a recent one, or only repeat the direction the
    # user is already following. Hazards are always passed on.
    if result["kind"] == "say" and (is_repeat(result["text"], recent_texts(payload))
                                    or is_continuation(result, recent_updates(payload))):
        result = {"kind": "quiet", "text": "", "direction": "none"}
    return {**result, "verification": verification}


@app.get("/api/status")
def status():
    return {
        "configured": bool(os.environ.get("AI_SANDBOX_KEY", "").strip()),
        "model": os.environ.get("SANDBOX_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        "verifierModel": verifier_model(),
    }


@app.get("/")
@app.get("/<path:filename>")
def page(filename="index.html"):
    # Serve only public files, never keys, Python source, or Git metadata.
    if filename not in {"index.html", "app.js", "app_helpers.js", "app_ui.js", "haptics.js", "live.js", "quiz.js", "styles.css",
                        "fonts/atkinson-hyperlegible-400.woff2", "fonts/atkinson-hyperlegible-700.woff2"}:
        abort(404)
    return send_from_directory(app.root_path, filename)


@app.before_request
def answer_app_preflight():
    # If the app's requests ever go through the web view instead of natively,
    # the browser first asks permission (CORS preflight), without the code.
    if request.method == "OPTIONS" and app_request():
        return app.make_default_options_response()
    return None


@app.before_request
def check_access_code():
    # In phone mode the server is reachable by anything on the Wi-Fi network, and
    # every request spends your AI Sandbox key, so other devices need the code
    # from the printed link. It is remembered in a cookie after the first visit.
    code = app.config["ACCESS_CODE"]
    if not code or request.remote_addr in {"127.0.0.1", "::1"}:
        return None
    offered = request.args.get("code")
    if offered is not None and hmac.compare_digest(offered, code):
        # Lax, not Strict: Safari can drop Strict cookies when the link is opened from
        # another app (such as the Camera after scanning the QR code), which locked
        # phones out even with the right code. Cross-site posts are still blocked by
        # check_origin below.
        response = redirect(request.path)
        response.set_cookie(ACCESS_COOKIE, code, max_age=60 * 60 * 24 * 30,
                            httponly=True, samesite="Lax", secure=request.is_secure)
        return response
    # The app sends the code in a header; browsers use the cookie.
    offered = request.headers.get(ACCESS_HEADER) or request.cookies.get(ACCESS_COOKIE, "")
    if not hmac.compare_digest(offered, code):
        abort(403, description="This phone needs the access code. Scan the QR code in the computer's terminal, "
                               "or type the full link it shows, including the part after ?code=")
    return None


@app.before_request
def check_origin():
    origin = request.headers.get("Origin")
    if app_request():
        return  # the Wayfinder app; it is still checked for the access code
    different_origin = origin and origin != request.host_url.rstrip("/")
    cross_site_request = request.headers.get("Sec-Fetch-Site") == "cross-site"
    if different_origin or cross_site_request:
        abort(403, description="Open Wayfinder from its local server address.")


@app.after_request
def response_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if app_request():
        response.headers["Access-Control-Allow-Origin"] = request.headers["Origin"]
        response.headers["Access-Control-Allow-Headers"] = f"Content-Type, {ACCESS_HEADER}"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Vary"] = "Origin"
    return response


# Error response functions live together in errors.py.
app.register_error_handler(APIError, model_error)
app.register_error_handler(HTTPException, request_error)


def print_models():
    primary = os.environ.get("SANDBOX_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    print("AI Sandbox model:", primary)
    checker = verifier_model()
    if checker:
        print("Second-check model:", checker)
    elif os.environ.get("VERIFIER_MODEL", "").strip() == primary:
        print("Second check is off: VERIFIER_MODEL must be a different model from SANDBOX_MODEL.")
    else:
        print("Second check is off. Set VERIFIER_MODEL in .env to have a different AI double-check answers.")


def lan_address():
    """This computer's address on the local network (no traffic is actually sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 80))
            return probe.getsockname()[0]
        except OSError:
            return None


def print_qr(url):
    try:
        import qrcode
    except ImportError:
        print("(Install the optional qrcode package to show a scannable QR code here.)")
        return
    code = qrcode.QRCode(border=1)
    code.add_data(url)
    code.print_ascii(invert=True)


ACCESS_CODE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".wayfinder-access-code")


def saved_access_code():
    """Reuse the same code across restarts, so a phone that already opened the link keeps working.

    Delete .wayfinder-access-code to make a new one (for example, to lock out an old phone).
    """
    try:
        with open(ACCESS_CODE_FILE, encoding="utf-8") as saved:
            code = saved.read().strip()
        if code:
            return code
    except OSError:
        pass
    code = secrets.token_urlsafe(6)
    try:
        with open(ACCESS_CODE_FILE, "w", encoding="utf-8") as saved:
            saved.write(code + "\n")
    except OSError:
        pass  # can't save it: a new code next time, as before
    return code


def run_phone_mode(port, use_https):
    address = os.environ.get("WAYFINDER_LAN_ADDRESS") or lan_address()
    if not address:
        sys.exit("Could not find this computer's Wi-Fi address. Set WAYFINDER_LAN_ADDRESS and retry.")
    app.config["TRUSTED_HOSTS"] = ["localhost", "127.0.0.1", address]
    app.config["ACCESS_CODE"] = os.environ.get("WAYFINDER_ACCESS_CODE") or saved_access_code()

    ssl_context = None
    if use_https:
        cert, key = os.environ.get("SSL_CERT_FILE_PATH"), os.environ.get("SSL_KEY_FILE_PATH")
        ssl_context = (cert, key) if cert and key else "adhoc"
    scheme = "https" if ssl_context else "http"
    url = f"{scheme}://{address}:{port}/?code={app.config['ACCESS_CODE']}"

    print_models()
    print("\nPhone mode. On a phone connected to the same Wi-Fi, open:\n\n   ", url, "\n")
    print_qr(url)
    if ssl_context == "adhoc":
        print("The certificate is self-signed, so the phone will warn that the connection is not private.")
        print("On iPhone: tap Show Details, then 'visit this website'. On Android: Advanced, then Proceed.")
    if ssl_context:
        print("For the Wayfinder iPhone app, restart with: python3 server.py --phone --no-https")
    else:
        print("For the Wayfinder iPhone app, paste this link into the app's Settings, under Server.")
    print("Anyone with this link can use your AI Sandbox key while the server runs. Press Ctrl+C to stop.\n")
    app.run(host="0.0.0.0", port=port, ssl_context=ssl_context)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "4173"))
    args = sys.argv[1:]
    if args and args[0] == "--phone" and set(args[1:]) <= {"--no-https"}:
        run_phone_mode(port, use_https="--no-https" not in args)
    elif args:
        from diagnostics import run_cli
        run_cli(call_gemini, APIError)
    else:
        print_models()
        print("To use Wayfinder from a phone, run: python3 server.py --phone")
        app.run(host="127.0.0.1", port=port)
