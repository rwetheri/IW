# Wayfinder

> **Iteration 1 of 4: Reflective Design.** Branches: `reflective-design` is Iteration 1; `adversarial-design` is Iteration 2; `value-sensitive` is Iteration 3; `main` is the latest version (Iteration 4).
>
> The first strategy was reflective design. The idea, from Sengers and colleagues, is to bring the hidden assumptions built into technology into the open, so they become conscious choices instead of defaults. The question for this iteration: *what if users could change what the AI assumes?* Wayfinder is a chat-based wayfinder: take a photo, ask a question, and follow up. Settings that most tools lock in place become choices: how much detail to hear, which kinds of obstacles to mention (like changes in flooring), whether to hedge uncertain claims, and whether Wayfinder describes the space or gives directions. Feedback at open studio pointed out the cost: every setting is one more thing to manage. Giving users control also gave them cognitive burden, a tension that runs through the rest of the project.

Wayfinder is a photo-and-chat app that helps blind and low-vision users navigate unmapped indoor
spaces. A user takes one or more photos of what's around them, optionally types or speaks a
message, and gets a short, speakable description of the space, obstacles, and what to do next.
They can disagree, ask follow-up questions, or take another photo at any point.

This is a fork of a "Fieldnote" bird-identification demo, restructured for a wayfinding use case.
The request pipeline (browser → Flask → model) is unchanged in shape; the model is now reached through Princeton's AI Sandbox; what changed is what's in
the conversation and how the system prompt is built.

## Codebase map
| File | Responsibility |
| --- | --- |
| `index.html` | Main chat view (take photo, chat/speak, conversation log) and the Settings view |
| `styles.css` | Layout and high-contrast, large-touch-target styling |
| `app.js` | Event listeners, conversation state, photo queueing, speech input/output, settings wiring, requests to Python |
| `server.py` | Flask routes that serve the page and connect browser requests to the AI Sandbox |
| `gemini.py` | Builds the settings-aware system prompt, formats the conversation, calls the AI Sandbox (the file keeps its original name), extracts the answer |
| `app_ui.js` | Page rendering (messages, pending photos, settings panel), speech synthesis, view switching |
| `app_helpers.js` | Image resizing/encoding, settings load/save, timeouts, cancellation, response checks |
| `errors.py` | Input/settings validation, response checks, error messages, API-key redaction |
| `diagnostics.py` | `--check-model` command for checking AI Sandbox access |
| `requirements.txt` | Python dependencies |
| `test_server.py`, `app_test.mjs` | Backend and browser lifecycle tests using simulated responses |
## Features

- **Confidence-calibrated language.** When enabled in Settings, Wayfinder states clearly-visible
  facts plainly and hedges partially-visible or inferred ones ("it looks like there may be a step
  down, but I can't fully confirm it") instead of presenting every claim with equal certainty.
- **Configurable obstacle descriptions.** Three independent toggles control whether Wayfinder
  volunteers descriptions of building features (walls, doorways, open space), floor-level changes
  (steps, thresholds, rugs), and items on the floor (bags, trash cans, furniture). An immediate
  collision or fall hazard is always mentioned, regardless of these settings.
- **User-directed vs. device-directed navigation.** A pair of mutually exclusive radio buttons
  (native HTML radios sharing one `name`, so only one can ever be selected) chooses whether
  Wayfinder describes the space and lets the user decide how to move, or gives direct movement
  instructions. This choice is required up front: on first launch (or after clearing storage) the
  app opens directly into Settings, and `Exit Settings` stays disabled until one is picked.
- **Level-of-detail slider.** A 1–5 slider in Settings scales how much supporting detail Wayfinder
  includes. At every level, the system prompt tells the model to favor the shortest response that
  safely answers the need — extra detail is a burden for someone listening while walking, not a
  courtesy.
- **Conversational and correctable.** The user can ask follow-up questions, disagree with a
  description, or say it doesn't match what they're sensing. The system prompt instructs the model
  to take that seriously, reconsider the photo, and revise rather than repeat its first answer.
- **Photos and chat at any time.** Photos aren't gated behind an "upload first" step. `Take Photo`
  queues up to 4 photos; they can be sent alone, with a typed caption, or attached to a question —
  and a conversation can freely mix photo-only, text-only, and photo-plus-text turns.
- **Chat / Speak.** Typing works as usual. Where the browser supports the Web Speech API, the
  `Chat / Speak` button also dictates into the text field by voice. Wayfinder's replies can be
  spoken aloud automatically (toggle in the main view) via speech synthesis, in addition to being
  readable by the user's own screen reader through the page's `role="log"` live region.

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
  -> app.js: pendingPhotos queue (preparePhoto per photo)
  -> app.js: sendMessage(text, images) on Send
  -> POST /api/chat  { messages, settings }
  -> server.py: chat()
  -> gemini.py: build_system_prompt(settings)   (confidence language, obstacles, nav mode, detail level)
  -> gemini.py: build_request_body(payload)
  -> gemini.py: call_gemini(request_body)
  -> the AI Sandbox generates an answer
  -> server.py returns {"text": answer}
  -> app.js stores the answer
  -> app_ui.js displays it and (optionally) speaks it aloud
```

Each POST body now contains `messages` (any user turn may carry 0–4 photos and optional text) and
`settings` (the four Settings-view controls), rather than a single top-level photo. `gemini.py`
rebuilds the system prompt from `settings` on every request, so changing a setting takes effect on
the next message without restarting the server.

```javascript
{
  settings: {
    confidenceLanguage: true,
    obstacles: { physicalFeatures: false, floorDrops: true, floorItems: true },
    navigationMode: "device", // "user" | "device" | null
    detailLevel: 3            // 1 (low) .. 5 (high)
  },
  messages: [
    { role: "user", text: "I want to go to room 302.", images: [{ mimeType: "image/jpeg", data: "..." }] }
  ]
}
```

### Flask: receive the request

```python
@app.post("/api/chat")
def chat():
    payload = request.get_json()
    request_body = build_request_body(payload)
    answer = call_gemini(request_body)
    return {"text": answer}
```

The server also provides:

| Route | Response |
| --- | --- |
| `/` and `/index.html` | The webpage |
| `/app.js`, `/app_helpers.js`, `/app_ui.js` | Browser JavaScript modules |
| `/styles.css` | Stylesheet |
| `/api/status` | Configured model name and whether an API key is present |

Only these public files are served. Python files, credentials, and repository metadata are not
exposed through the file route.

### The system prompt

`gemini.SYSTEM_PROMPT` from the original demo is now `gemini.BASE_PROMPT` (the fixed part — role,
grounding in the photo, relative directions, mandatory hazard warnings, plain speakable text, and
how to handle disagreement) plus `build_system_prompt(settings)`, which appends instructions for
the four Settings-view controls. See `gemini.py` for the exact wording sent to the model.

## Data handling and limits

- The model is reached through Princeton's AI Sandbox; inference does not happen on your device.
- The browser accepts JPG, PNG, and WebP files up to 10 MB each, up to 4 photos per message. It
  resizes them to at most 1,600 pixels on the longest edge and re-encodes them as JPEG, removing
  original EXIF metadata.
- Each message sends its photos, the settings, and the full conversation to the AI Sandbox,
  under Princeton's terms for that service.
- Wayfinder keeps the conversation in tab memory. Refreshing or starting over clears it. Settings
  persist in `localStorage` on the device, not on the backend.
- A conversation permits 20 messages, with up to 4,000 characters per user message and 24 photos
  total. Browser limits and server checks must remain consistent when edited.
- The backend uses a 60-second network timeout for AI Sandbox requests; the browser cancels its request
  after 75 seconds.
- Descriptions are generated from a photo, not verified survey data. They can be wrong or miss
  something out of frame; treat them as a supplement to a cane, guide dog, or other mobility aid,
  not a replacement.
- The Flask server runs on the local computer and checks request origins. A public deployment would
  need authentication and usage controls, and a stronger privacy review before sending photos of
  real indoor spaces (which may include other people) to a third-party model.

## Diagnostics

```sh
python3 server.py --check-model
```

Sends one small text request and reports success or a redacted error. It does not test photos.

## Tests

```sh
python3 -m unittest test_server -v
node app_test.mjs
```

The tests use simulated responses and never contact the AI Sandbox.

## AI Use Disclosure

This app was adapted from a Fieldnote demo (originally developed with the help of ChatGPT) with the
help of Claude, based on the developer's hand-drawn wireframes and a feature list for a blind/low-vision
indoor wayfinding assistant. The developer is solely responsible for reviewing the result, especially
given that this app is meant to support real accessibility needs.
