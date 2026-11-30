# Adversarial Design Wayfinder (describe-and-retake branch)

> **Iteration 2 of 4: Adversarial Design.** Branches: `reflective-design` is Iteration 1; `adversarial-design` is Iteration 2; `value-sensitive` is Iteration 3; `main` is the latest version (Iteration 4).
>
> In testing, the Iteration 1 prototype said there was a sign in front of me when there wasn't. A sighted tester can catch that; a blind user can't. That led to adversarial design, which Carl DiSalvo describes as design that builds disagreement into a technology instead of hiding it. The question for this iteration: *what if users could question the AI?* Two changes follow from it. First, Wayfinder stops giving directions. Instead of "walk along the wall until you feel the elevator panel," it says "there's an elevator panel on the wall to your right," a description users can check by cane or hand, so they decide where to go. Second, a **Challenge** button sends the answer to a second AI, which rechecks the photos and the first answer for hallucinations. The second AI can be wrong too, but when the two disagree, that's a signal to slow down. Blind users shouldn't have to verify the AI alone.

Wayfinder is a photo-and-chat app for blind and low-vision users. On this branch it does two
things and deliberately stops there:

1. **Describes photos.** It says what is in the photo, reads signs word for word, and says where
   things are *in the photo* ("a door near the left edge, roughly ten feet from the camera").
2. **Coaches retakes, only when needed.** When a photo is too blurry, dark, tilted, blocked, or
   badly aimed to describe what matters, it gives one short, non-visual tip for handling the camera ("hold the phone upright and tilt it
   up slightly; the top of the sign is cut off").

It **never tells the user where to go or how to move**. Asked "which way is room 302?", it
describes every sign, number, and doorway in view that bears on the question and leaves the
decision to the user. The `main` branch keeps the original navigation assistant, including
device-directed navigation.

### Two AIs that can disagree
Every Wayfinder answer has a **Challenge this description** button. It sends the conversation,
ending with that answer, to a second model in the AI Sandbox (`CHALLENGER_MODEL`, by default
`claude-sonnet-5-5`). The Challenger looks at the photos itself and replies with whether it
agrees, partly agrees, or disagrees, and why. Its answer is shown and spoken under the original,
and it is sent back as context on later turns so Wayfinder can respond to it. The Challenger
follows the same rules: it describes only and never gives directions. The user decides which
account to trust.

### How "describe only" is enforced
- The system prompt (`sandbox.py`, `BASE_PROMPT`) defines Wayfinder as a describer, not a
  navigator, and requires hazards to be stated as descriptions rather than commands.
- The model replies in JSON (`description`, `photo_quality`, `retake_advice`), so the photo tip
  is kept apart from the description.
- `find_directive()` checks every description for movement instructions such as "turn left",
  "walk forward", "you should head…", or "I recommend…". It ignores quoted sign text and
  camera-handling phrases like "turn the phone". If it finds one, the model is asked once to
  rewrite. If the rewrite still directs, those sentences are dropped.

## Codebase map
| File | Responsibility |
| --- | --- |
| `index.html` | Main chat view (take photo, chat/speak, conversation log) and the Settings view |
| `styles.css` | Layout and high-contrast, large-touch-target styling |
| `app.js` | Event listeners, conversation state, photo queueing, speech input/output, settings wiring, requests to Python |
| `server.py` | Flask routes that serve the page and connect browser requests to the AI Sandbox |
| `usage.py` | Logs tokens for every AI Sandbox call and summarizes them for the developer |
| `sandbox.py` | Builds the describe-only system prompt, formats the conversation, calls the AI Sandbox, parses the JSON answer, and screens out movement instructions |
| `app_ui.js` | Page rendering (messages, pending photos, settings panel), speech synthesis, view switching |
| `app_helpers.js` | Image resizing/encoding, settings load/save, timeouts, cancellation, response checks |
| `errors.py` | Input/settings validation, response checks, error messages, API-key redaction |
| `diagnostics.py` | `--check-model` command for checking AI Sandbox access |
| `requirements.txt` | Python dependencies |
| `test_server.py`, `app_test.mjs` | Backend and browser lifecycle tests using simulated responses |
## Features

- **Photo descriptions.** Scene, objects, people, openings, readable text and signs, and where
  each appears relative to the camera.
- **Retake advice, only when needed.** Every photo is rated good, usable, or retake. Minor flaws
  count as usable and get no tip. Only a "retake" photo gets a "Photo tip: …", and the server drops
  any tip on other ratings. You can turn tips off in Settings.
- **No navigation decisions.** There is no navigation-mode setting on this branch. Wayfinder
  never gives directions (see above).
- **Confidence-calibrated language**, **obstacle toggles** (building features, floor-level
  changes, items on the floor), and a **1–5 detail slider**, as on `main`. An immediate
  collision or fall hazard is always mentioned, as a description.
- **Conversational and correctable.** Follow-up questions, disagreement ("that doesn't match
  what my cane is telling me"), up to 4 photos per message, typing or dictation, and optional
  spoken replies.

## Setup and configuration

You need Python 3.10+ and a Princeton AI Sandbox key. From the project directory:

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

Put your settings in a `.env` file next to `server.py`. It is listed in `.gitignore`, so it is
never committed:

```properties
AI_SANDBOX_KEY=your-key-here
SANDBOX_MODEL=gpt-4o
```

Start the server and open **http://127.0.0.1:4173**:

```sh
python3 server.py
```

| Environment variable | Purpose | Default |
| --- | --- | --- |
| `AI_SANDBOX_KEY` | Authenticates requests to the AI Sandbox (sent in the `x-portkey-api-key` header, never to the browser) | Required |
| `SANDBOX_MODEL` | Model to call | `gpt-4o` |
| `CHALLENGER_MODEL` | Second model used by the Challenge button | `claude-sonnet-5-5` |
| `SANDBOX_ENDPOINT` | AI Sandbox gateway URL | `https://api.portkey.ai/v1` |
| `SANDBOX_API_STYLE` | `portkey`, or `azure` for the older `/openai/deployments/...` format | detected from the endpoint |
| `SANDBOX_API_VERSION` | API version, used only with the `azure` style | `2025-03-01-preview` |

The Princeton AI Sandbox routes requests through Portkey.ai, an OpenAI-compatible gateway. The older
`api-ai-sandbox.princeton.edu` address in Princeton's example script no longer resolves.
| `PORT` | Local web-server port | `4173` |

Restart the server after changing `.env`. The camera needs a secure origin, so open the page
at `http://127.0.0.1`, not a LAN IP address.

## The request pipeline

```text
User takes photo(s) and/or types or speaks a message
  -> app.js: sendMessage(text, images)
  -> POST /api/chat  { messages, settings }
  -> sandbox.py: build_system_prompt(settings)   (describe-only rules, retake advice, obstacles, detail)
  -> sandbox.py: build_request_body(payload)     (chat-completions format, JSON response)
  -> sandbox.py: describe() -> call_sandbox()    (+ one rewrite if a movement instruction slipped in)
  -> server.py returns {"text", "photoQuality", "retakeAdvice"}
  -> app.js stores "description + Photo tip: …" and app_ui.js shows and speaks it
```

```javascript
{
  settings: {
    confidenceLanguage: true,
    obstacles: { physicalFeatures: false, floorDrops: true, floorItems: true },
    retakeAdvice: true,
    detailLevel: 3            // 1 (low) .. 5 (high)
  },
  messages: [
    { role: "user", text: "Is there a sign for room 302?", images: [{ mimeType: "image/jpeg", data: "..." }] }
  ]
}
```

## Data handling and limits

- The model is reached through Princeton's AI Sandbox; inference does not happen on your device.
- The browser accepts JPG, PNG, and WebP files up to 10 MB each, up to 4 photos per message. It
  resizes them to at most 1,600 pixels on the longest edge and re-encodes them as JPEG, removing
  original EXIF metadata.
- Each message sends its photos, the settings, and the full conversation to the AI Sandbox,
  under Princeton's terms for that service.
- Wayfinder keeps the conversation in tab memory. Refreshing or starting over clears it. Settings
  persist in `localStorage` on the device, not on the backend.
- A conversation permits 20 user messages, with up to 4,000 characters per user message and 24 photos
  total. Browser limits and server checks must remain consistent when edited.
- The backend uses a 60-second network timeout for AI Sandbox requests; the browser cancels its request
  after 75 seconds.
- Descriptions are generated from a photo, not verified survey data. They can be wrong or miss
  something out of frame; treat them as a supplement to a cane, guide dog, or other mobility aid,
  not a replacement.
- The Flask server runs on the local computer and checks request origins. A public deployment would
  need authentication and usage controls, and a stronger privacy review before sending photos of
  real indoor spaces (which may include other people) to a third-party model.

## Diagnostics and token usage

```sh
python3 server.py --check-model              # check SANDBOX_MODEL
python3 server.py --check-model gemini-2.5-flash   # check any model name
python3 server.py --check-challenger         # check CHALLENGER_MODEL
python3 server.py --usage                    # this month's tokens and estimated cost
python3 server.py --usage 2026-09            # another month
```

Every AI Sandbox call (descriptions, rewrites, challenges, and checks) is logged to
`usage_log.jsonl`, which is git-ignored, with its model, purpose, and prompt and completion
tokens. While the server runs, each call also prints a line such as:

```text
[usage] describe gpt-4o: 1843 in + 96 out = 1939 tokens ~$0.0056 | this month: 20411 tokens in 14 calls, ~$0.06 of $250
```

`http://127.0.0.1:4173/api/usage` returns the same monthly summary as JSON. The Sandbox caps use
at $250 a month and has no real-time report, so this log is the running count. Cost estimates
use `PRICES_PER_MILLION` in `usage.py`. Only gpt-4o and gpt-4o-mini are filled in; add other
models from Portkey's cost table. Models without a price still have their tokens counted.

## Tests

```sh
python3 -m unittest test_server -v
node app_test.mjs
```

The tests use simulated responses and never contact the AI Sandbox. They cover the describe-only
prompt, the movement-instruction screen (including quoted sign text and camera tips that must
*not* be flagged), JSON parsing and fallbacks, error sanitizing, photo tips in the UI, settings
persistence, retries, and conversation limits.

For a live check, take a photo of a hallway with a sign and ask "which way should I go?".
Wayfinder should read the sign and describe the doorways without choosing one for you. Then take
a deliberately tilted or dark photo and check that you get a concrete photo tip.

## AI Use Disclosure

This app was adapted from a Fieldnote demo (originally developed with the help of ChatGPT) with the
help of Claude, based on the developer's hand-drawn wireframes and a feature list for a blind/low-vision
indoor wayfinding assistant. The developer is solely responsible for reviewing the result, especially
given that this app is meant to support real accessibility needs.
