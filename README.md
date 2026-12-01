# Wayfinder

> **Iteration 4 of 4 (in progress).** Branches: `reflective-design` is Iteration 1; `adversarial-design` is Iteration 2; `value-sensitive` is Iteration 3; `main` is the latest version (Iteration 4).
>
> Iteration 4 builds on Iteration 3 (`value-sensitive`). So far it brings the embedded challenger into Live mode, and makes Live mode remember the direction it last gave so it doesn't repeat "keep going straight" every few seconds. The challenger: a second AI model now reviews Live mode's ordinary updates, and the frames where it chose to stay quiet, before the user hears anything. It can correct a wrong direction or an invented fact, or turn a missed obstacle into a hazard warning. Hazard warnings themselves still skip the check and are spoken at once, because a late warning is worse than an unchecked one. It also adds a **setup quiz** (one question per screen, big buttons) so a blind user can set the app up without sighted help, **plain-language settings** with new options drawn from research (clock-position directions, distances in steps or meters, mobility aid, landmarks to always point out, usable vision, speaking speed), and **settings suggested from the chat**: say "stop telling me about bags on the floor" and Wayfinder asks whether to change that setting. Nothing changes until you say yes.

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
| `fonts/` | Atkinson Hyperlegible (Braille Institute), regular and bold, with its license |
| `styles.css` | Layout and high-contrast, large-touch-target styling |
| `app.js` | Event listeners, conversation state, photo queueing, speech input/output, settings wiring, requests to Python |
| `server.py` | Flask routes that serve the page and connect browser requests to the AI Sandbox |
| `gemini.py` | Builds the settings-aware system prompt, formats the conversation, calls the AI Sandbox (the file keeps its original name), extracts the answer |
| `live.py`, `live.js` | Live mode: the camera stays on and Wayfinder speaks only when something changes or there's a hazard |
| `directions.py` | Reads and removes the hidden DIRECTION line the model adds to each reply |
| `quiz.js` | The setup quiz: one question per screen, answers saved at the end |
| `preferences.py` | Newer settings (clock directions, distance units, mobility aid, landmarks, usable vision) and settings suggested from the chat |
| `evaluate.py` | Measures the challenger on your own photos and times it; writes a review page |
| `closers.py` | Trims closing offers ("Let me know if you need anything else") from the end of replies |
| `verify.py` | Second-AI check: a different model reviews each answer (and each Live mode update) against the photos and can correct it |
| `app_ui.js` | Page rendering (messages, pending photos, settings panel), speech synthesis, view switching |
| `ios/`, `capacitor.config.json`, `package.json`, `scripts/build-web.mjs` | The iPhone app wrapper (Capacitor) for full vibration |
| `haptics.js` | Vibration feedback: the Vibration API on Android, switch-toggle haptic ticks on iPhone (iOS 18+) |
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
  app opens directly into Settings, and `Done` stays disabled until one is picked.
- **Level-of-detail slider.** A 1–5 slider in Settings scales how much supporting detail Wayfinder
  includes. At every level, the system prompt tells the model to favor the shortest response that
  safely answers the need — extra detail is a burden for someone listening while walking, not a
  courtesy.
- **Conversational and correctable.** The user can ask follow-up questions, disagree with a
  description, or say it doesn't match what they're sensing. The system prompt instructs the model
  to take that seriously, reconsider the photo, and revise rather than repeat its first answer.
- **Photos and chat at any time.** Photos aren't gated behind an "upload first" step. `Take photo`
  queues up to 4 photos; they can be sent alone, with a typed caption, or attached to a question —
  and a conversation can freely mix photo-only, text-only, and photo-plus-text turns.
- **Speak.** Typing works as usual. Where the browser supports the Web Speech API, the
  `Speak` button also dictates into the text field by voice. Wayfinder's replies can be
  spoken aloud automatically (toggle in the main view) via speech synthesis, in addition to being
  readable by the user's own screen reader through the page's `role="log"` live region.

- **Live mode.** Instead of taking photos, the user turns on Live mode and points the phone ahead.
  Every few seconds (3, 5, 8 or 12, set in Settings) Wayfinder checks a new camera frame and decides
  whether to speak. Most frames get no reply. Something new and useful for the goal (whatever is
  typed in the text box, or the user's last message) gets a one- or two-sentence update, with a
  Left, Right, or Arrived buzz first when it includes one. A hazard is spoken at once, interrupting
  other speech, with rapid buzzing and a red banner. See [Live mode](#live-mode).
- **Low listening load.** Wayfinder is built for someone listening while walking. Replies lead
  with the single most important thing (a hazard first), give one movement step at a time, use at
  most two numbers, and don't repeat earlier information. The page announces only the newest
  reply instead of re-reading the conversation, doesn't add a hint after every answer, and when
  "Read replies aloud in Wayfinder's voice" (in Settings) is on, the conversation log stops announcing replies so a
  screen-reader user doesn't hear each one twice. The model and data information is in an About popup,
  which opens by itself on the first visit and from the About button after that, so the main screen
  starts with the controls.
- **Second-AI check.** When `VERIFIER_MODEL` is set, a different AI model reviews every answer
  before the user hears it, against the same photos, conversation, and settings. It approves by
  default and may only correct three clear mistakes: a missed hazard directly in the user's path,
  a wrong direction (left/right or ahead/behind swapped), or an invented fact such as a room number
  or sign that isn't there. It must name the reason (`REVISED (hazard): …`); a revision without one
  is ignored, so it can't rewrite answers for style, length, or vague doubts. Each correction is
  printed in the server's terminal with the before and after, and a short note appears under the
  answer. If the second model fails or replies in an unexpected way, the original answer is used.
- **Vibration designed from haptics research.** Six patterns, each with one meaning everywhere in
  the app. A direction buzz plays just before Wayfinder speaks; replies without a direction don't
  buzz, since the words are the signal.

  | Pattern | Meaning |
  | --- | --- |
  | One tap | Got it: a photo was added, a message sent, or Live mode started or stopped |
  | Two pairs of taps (tap-tap, tap-tap) | Left: the next step goes left |
  | Three steady taps (tap, tap, tap) | Right: the next step goes right |
  | Tap, tap, long buzz | Arrived at the goal |
  | Two long buzzes | Problem: something failed, or Live mode stopped by itself |
  | Rapid buzzing | Stop: hazard ahead. Spoken at once, can't be interrupted or turned off separately |

  The model ends each reply with a hidden `DIRECTION:` line (`directions.py`), which the server
  removes and returns as a `direction` field. Settings → Vibration lists every pattern with a button
  to feel it, has a practice game (Wayfinder plays a pattern, you pick its meaning, and it tells you
  if you were right), and switches for vibration and for direction buzzes. "Speak this again" under
  a reply replays its direction buzz, which always plays on iPhone because it follows a tap. See
  [Why the vibrations are designed this way](#why-the-vibrations-are-designed-this-way).
- **Works in a phone browser.** The layout adapts to narrow screens, keeps the main buttons within
  thumb reach at the bottom, respects the iPhone notch, and avoids iOS's zoom-on-focus.
  `python3 server.py --phone` lets a phone on the same Wi-Fi open the app (see
  [Using Wayfinder on a phone](#using-wayfinder-on-a-phone)).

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
# Optional: a different model that double-checks every answer
VERIFIER_MODEL=a-different-model-your-key-can-use
```

Start the server and open **http://127.0.0.1:4173**:

```sh
python3 server.py
```

| Environment variable | Purpose | Default |
| --- | --- | --- |
| `AI_SANDBOX_KEY` | Authenticates requests to the AI Sandbox (sent in the `x-portkey-api-key` header, never to the browser) | Required |
| `SANDBOX_MODEL` | Model to call | `gpt-4o` |
| `VERIFIER_MODEL` | A second, different model that reviews each answer. Must differ from `SANDBOX_MODEL`; leave unset or `off` to skip the check | Off |
| `VERIFIER_TIMEOUT` | Seconds to wait for the second model before using the original answer | `30` |
| `SANDBOX_ENDPOINT` | AI Sandbox gateway URL | `https://api.portkey.ai/v1` |
| `SANDBOX_API_STYLE` | `portkey`, or `azure` for the older `/openai/deployments/...` format | detected from the endpoint |
| `SANDBOX_API_VERSION` | API version, used only with the `azure` style | `2025-03-01-preview` |

The Princeton AI Sandbox routes requests through Portkey.ai, an OpenAI-compatible gateway. The older
`api-ai-sandbox.princeton.edu` address in Princeton's example script no longer resolves.
| `PORT` | Local web-server port | `4173` |

Restart the server after changing `.env`. On the computer itself, open the page at
`http://127.0.0.1`. To use a phone, see the next section.

## Using Wayfinder on a phone

The Python server still runs on your computer; the phone opens it over Wi-Fi.

```sh
python3 server.py --phone
```

This prints a link like `https://192.168.1.20:4173/?code=…` and, if the optional `qrcode`
package is installed, a QR code for it. Point the phone's camera at the QR code, or type the link
into Safari or Chrome. The phone and the computer must be on the same network.

- **Access code.** In phone mode, anything on the network could reach the server and spend your AI
  Sandbox key, so other devices must open the printed link once. The code is then remembered in a
  cookie for 30 days. The code is saved in `.wayfinder-access-code` (not committed), so it stays the same
  when you restart the server; delete that file to make a new one, or set `WAYFINDER_ACCESS_CODE`. The computer itself never needs the code.
- **HTTPS.** Speech input needs a secure (HTTPS) page, so phone mode uses a self-signed certificate
  by default. The phone will warn that the connection isn't private the first time. On iPhone,
  tap **Show Details**, then **visit this website**; on Android, tap **Advanced**, then **Proceed**.
  To avoid the warning, create a trusted certificate (for example with `mkcert`, installing its
  root certificate on the phone) and set `SSL_CERT_FILE_PATH` and `SSL_KEY_FILE_PATH`. Use
  `python3 server.py --phone --no-https` for plain HTTP; photos and vibration still work, but
  speech input may not.
- **Campus or public Wi-Fi.** Networks like eduroam often stop devices from reaching each other.
  If the phone can't load the page, turn on the phone's Personal Hotspot, connect the computer to
  it, and restart `python3 server.py --phone`.
- **Wrong address.** If the printed address is wrong (for example with a VPN running), set
  `WAYFINDER_LAN_ADDRESS` to the computer's Wi-Fi IP address.
- **Spoken replies on iPhone.** iOS only allows speech that starts from a tap, so Wayfinder unlocks
  speech when you tap Send. Keep the phone's silent switch in mind: Safari's speech is muted when
  the ringer is off.

| Phone-mode variable | Purpose |
| --- | --- |
| `WAYFINDER_ACCESS_CODE` | Use a fixed access code instead of a new random one each run |
| `WAYFINDER_LAN_ADDRESS` | Override the detected Wi-Fi address |
| `SSL_CERT_FILE_PATH`, `SSL_KEY_FILE_PATH` | Use your own trusted certificate instead of a self-signed one |

### Vibration on iPhone

Safari, and every other iPhone browser, ignores the standard web Vibration API that Android
supports. Since iOS 18, Safari plays a light haptic tick when a native switch control is toggled;
`haptics.js` toggles a hidden switch (invisible to VoiceOver) to borrow that tick, and plays the
reply and error patterns as two or more ticks. Limits:

- Ticks are light and their strength can't be changed. A long buzz is imitated with a rapid run
  of ticks, which feels more like a short rattle than Android's smooth buzz.
- iOS reliably plays them during or right after a tap. The "reply arrived" pulse comes after a
  network request, so if the answer takes several seconds iOS may skip it. Button-press taps are
  reliable.
- iOS 17 and earlier give no vibration, and none plays when System Haptics is off (Settings →
  Sounds & Haptics) or, on some models, in Low Power Mode. Settings → Vibration says when the
  browser can't vibrate.

Strong or patterned vibration on iPhone would need a native app or a wrapper such as Capacitor.

### Why the vibrations are designed this way

- **Few patterns.** In a study with 24 blind participants, people could memorize about 10 patterns
  with practice, but load rose with each one ([Sensors, 2022](https://www.mdpi.com/1424-8220/22/1/361)).
  Wayfinder uses six. "Ahead," "turn around," and "listen" have no buzz, since speech covers them.
- **Rhythm, not order or strength.** Rhythm is the strongest cue a single motor can give
  ([Brewster & Brown, Tactons](https://www.researchgate.net/publication/221155211_Tactons_Structured_Tactile_Messages_for_Non-Visual_Information_Display)),
  and iPhone websites can't control strength. Mirror-image patterns were the hardest to tell apart
  for visually impaired users ([PLOS ONE, 2019](https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.0225053)),
  so none are used.
- **Left and right differ in kind.** As on Apple Watch, where right is a steady stream of taps and
  left is pairs ([MacSparky](https://macsparky.com/blog/2015/6/directions-on-my-wrist)).
- **Urgent means rapid.** Short, fast patterns were recognized fastest and suit urgent messages
  ([Sensors, 2022](https://www.mdpi.com/1424-8220/22/1/361)). Only the hazard is rapid.
- **Built for walking.** Walking raised the vibration strength needed to notice a buzz by about 25%
  ([arXiv, 2023](https://ar5iv.arxiv.org/html/2305.06556)), so taps are 60 ms and directions repeat.
- **Practice with feedback.** It was the biggest factor in learning patterns, especially for
  visually impaired users ([PLOS ONE, 2019](https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.0225053)).
- **Always with speech, and optional.** Most blind and low-vision participants preferred haptics
  plus audio ([Tang & Huang, 2025](https://journals.sagepub.com/doi/10.1177/10711813251360706)),
  and Apple's guidelines say to use haptics consistently, sparingly, and make them optional
  ([Apple HIG](https://developer.apple.com/design/human-interface-guidelines/playing-haptics)).

These choices still need testing with blind users while walking: many of the studies above used
blindfolded sighted participants or special hardware rather than an iPhone in a pocket.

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
  -> verify.py: verify_answer(payload, answer)   (VERIFIER_MODEL reviews it; approves or corrects)
  -> server.py returns {"text": answer, "verification": "approved" | "revised" | "unavailable" | "off"}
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
    draft = call_gemini(request_body)
    answer, verification = verify_answer(payload, draft)
    return {"text": answer, "verification": verification}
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
  under Princeton's terms for that service. With `VERIFIER_MODEL` set, they are sent a second time
  to that model, which also roughly doubles AI Sandbox usage and adds a few seconds per answer.
- Wayfinder keeps the conversation in tab memory. Refreshing or starting over clears it. Settings
  persist in `localStorage` on the device, not on the backend.
- A conversation permits 20 messages, with up to 4,000 characters per user message and 24 photos
  total. Browser limits and server checks must remain consistent when edited.
- The backend uses a 60-second network timeout for AI Sandbox requests and 30 seconds for the
  second check; the browser cancels its request after 100 seconds.
- Descriptions are generated from a photo, not verified survey data. They can be wrong or miss
  something out of frame; treat them as a supplement to a cane, guide dog, or other mobility aid,
  not a replacement.
- The Flask server runs on the local computer and checks request origins. A public deployment would
  need authentication and usage controls, and a stronger privacy review before sending photos of
  real indoor spaces (which may include other people) to a third-party model.

## The Wayfinder iPhone app (for vibration)

Since iOS 26.5, Safari only lets a web page vibrate when your finger directly taps a toggle
switch, so a website can't play Wayfinder's direction or hazard patterns on iPhone. The `ios/`
folder wraps the same web app in a small iPhone app (using [Capacitor](https://capacitorjs.com/)),
which plays every pattern through Apple's Core Haptics at full strength, including with VoiceOver.
The Python server still does all the AI work; the app talks to it over Wi-Fi.

You need a Mac with Xcode, an iPhone and its cable, and a free Apple Account.

1. **Install Xcode** from the Mac App Store (large download), open it once, and accept its terms.
2. **Install Node.js** if `node -v` doesn't print a version: `brew install node`, or with conda,
   `conda install -c conda-forge nodejs`.
3. **Build the app project** in the Wayfinder folder:
   ```sh
   git checkout main
   npm install
   npm run sync     # copies the web files into the app; run again after changing them
   npm run open     # opens the project in Xcode
   ```
4. **Sign it.** In Xcode, click **App** in the left sidebar, then the **Signing & Capabilities** tab.
   Under Team, choose **Add an Account…** and sign in with your Apple Account, then pick it. If Xcode
   says the bundle identifier is taken, change `edu.princeton.wayfinder` to something unique, such as
   `edu.princeton.wayfinder.yourname`.
5. **Prepare the iPhone.** Connect it with the cable and tap **Trust**. Turn on Settings → Privacy &
   Security → **Developer Mode** (the iPhone restarts).
6. **Run it.** At the top of Xcode, choose your iPhone as the destination and press ▶ (Run).
   The first time, the iPhone may block the app: go to Settings → General → **VPN & Device
   Management**, tap your developer account, and tap **Trust**.
7. **Connect the app to the server.** On the Mac, run `python3 server.py --phone --no-https`.
   The app can't use the self-signed HTTPS certificate, so plain HTTP is used on your local
   network. In the app, open Settings, paste the printed link (including `?code=`) under
   **Server**, and tap **Save link**. Allow **Local Network** access when asked.

**After pulling new code**, rebuild the app's copy of the web files, then press ▶ in Xcode again:
```sh
git pull origin main
npm install      # only needed when package.json changed, harmless otherwise
npm run sync
```
Restart the server too (`python3 server.py --phone --no-https`) so it runs the new Python code.
For the second-AI check, `.env` needs `VERIFIER_MODEL` set to a model other than `SANDBOX_MODEL`
(for example `claude-sonnet-5-5`); without it, answers aren't checked.

With a free Apple Account the app stops opening after 7 days; connect the iPhone and press ▶
in Xcode again. A paid Apple Developer account ($99 a year) lasts a year and allows TestFlight.

Inside the app, requests go natively (Capacitor's HTTP plugin) to the saved server with the code in
an `X-Wayfinder-Code` header. The server accepts requests from the app's origin
(`capacitor://localhost`) only with a valid code. The app's settings
(`ios/App/App/Info.plist`) allow plain HTTP for this local testing setup; a public version should
use a server with a real HTTPS certificate instead.

## Live mode

Live mode sends single frames, not video: the AI Sandbox takes one request at a time, and it doesn't
list any real-time video models (services such as Gemini Live stream video, but would need a
separate API account and privacy review). Frames are sent one after another, never overlapping, so
an update can arrive several seconds after the camera saw something.

- **Hazards come first.** The model answers each frame with `QUIET`, `SAY: …`, or `HAZARD: …`
  (`live.py`). Anything else counts as quiet, so stray model text is never spoken. Hazards skip the
  second-AI check, since a late warning is worse than an unchecked one. Live mode gives up on a frame
  after 20 seconds.
- **Live mode remembers the direction it gave.** Each update the browser sends back includes its
  direction and how many seconds ago it was said (up to the last 8). Once Live mode says to go
  ahead, that becomes the *standing direction*: the prompt tells the model the user is following
  it, and that silence means "keep going," so it shouldn't say "keep going straight" every few
  seconds. As a backup, `is_continuation()` drops any update that only restates a standing ahead
  ("Continue forward down the hallway"), but keeps one that adds something new ("…the sign for
  room 302 is on your right"). Any turn, stop, arrival, or hazard ends the standing direction.
- **Interface designed for low vision and screen readers** (`styles.css`). The look comes from
  indoor wayfinding signage rather than app templates. Type is Atkinson Hyperlegible, the Braille
  Institute's typeface for low-vision readers (bundled in `fonts/`, SIL Open Font License), and on
  iPhone sizes start from the phone's text size setting. Colors are black on white, or white on
  black in dark mode, with a deep signage blue for actions (at least 7:1 contrast) and caution
  yellow for the focus ring and hazard warnings, like the high-contrast strips on stair edges.
  Every action sits in one dock at the bottom of the screen, within thumb reach and in the same
  place every time, and every control is at least 56 points tall. Wayfinder's replies are set
  largest, since they're what the user came for. Forced-color (high contrast) modes and reduced
  motion are respected.
- **Setup quiz** (`quiz.js`). Opens by itself on first run, and from Settings ("Answer the setup
  questions again") after that. Seven questions, one per screen, each a heading that gets focus so
  VoiceOver reads it, with large answer buttons: mobility aid, usable vision, Wayfinder's voice or
  VoiceOver/braille, describe or direct, detail, left/right or clock positions, and distance units.
  Answers are kept in a draft and saved only at the end, so Back and Skip never half-change the
  settings. The mobility aid also picks obstacle defaults: a guide dog steers around obstacles, so
  guide dog users don't hear about items on the floor; cane users hear about walls and doorways
  they can trail. The last screen reads back a one-sentence summary of the setup.
- **Newer settings** (`preferences.py`). Directions as left/right or clock positions; distances in
  feet, steps, or meters; mobility aid (cane, guide dog, sighted guide, none); some usable vision
  (adds colors, contrast, and lighting); landmarks to always point out (elevators, stairs,
  restrooms, exits, signs and room numbers); and speaking speed (a device preference, like
  vibration). They're optional in a request, so an older browser gets the old behavior. Why these:
  clock positions are taught in orientation and mobility training and preferred by most
  respondents in a recent navigation study (InSight, 2026); obstacle and landmark needs depend on
  the mobility aid (Kamikubo et al.); elevators, restrooms, and room numbers ranked highest in a
  survey of 614 blind users; and verbosity needs change with experience and context (Ahmetovic et
  al., 2019).
- **Settings suggested from the chat, asked first.** When the user states a lasting preference
  ("stop telling me about chairs", "too much detail", "use clock positions"), the model adds a
  hidden `SETTING: key=value` line. The server removes it before the second check, accepts only the
  keys and values in `preferences.SUGGESTABLE`, drops changes that wouldn't change anything, and
  writes the yes-or-no question itself. The app speaks the question after the reply and shows Yes
  and No buttons; a plain "yes" or "no" in the chat answers it too, without a call to the AI.
  Nothing changes until the user agrees.
- **The embedded challenger in Live mode.** When `VERIFIER_MODEL` is set, every `QUIET` or `SAY`
  reply is reviewed by the second model before anything is spoken (`verify.verify_live_reply`). It
  sees the same frame, goal, and recent updates, approves by default, and may only revise for the
  same three reasons as in chat: a missed `hazard` (it turns the reply into a `HAZARD` warning), a
  wrong `direction`, or an `invented` fact (it corrects the update, or makes it `QUIET`). The check
  has an 8-second limit (`LIVE_VERIFIER_TIMEOUT_SECONDS`); if it times out, fails, or replies with
  anything unreadable, the original reply is kept. Each Live response includes `verification`:
  `approved`, `revised`, `unavailable`, `off`, or `skipped` (hazards). Reviewing frames adds one more
  model call per frame, so with the check on, updates arrive a few seconds later than without it.
- **Phones.** The camera needs a secure page: use the HTTPS link from `python3 server.py --phone`.
  The phone should point forward at chest height, realistically on a lanyard or chest mount.
  The page asks the phone to keep the screen on.
- **Stopping.** Tap Stop Live. Live mode also stops when the screen locks or another app opens
  (iPhones stop the camera then), when Settings, Take photo, or Start over is used, after three
  failed frames in a row, and after 10 minutes, to protect battery and AI Sandbox quota.
- **Cost.** At one frame every 5 seconds, 10 minutes is about 120 AI Sandbox requests.
- **Privacy.** The camera captures continuously, including anyone nearby. Frames are sent to the AI
  Sandbox and not stored by Wayfinder.

## Measuring the challenger (`evaluate.py`)

Runs your own test photos through Wayfinder and shows three answers side by side: Iteration 1's
(the `reflective-design` branch, run from a temporary copy of that branch), Iteration 4's first
answer (what you'd hear without the challenger), and Iteration 4's final answer after the second
model's review. Add `--no-iteration-1` to skip Iteration 1.
It also times chat replies and Live mode with and without the check.

1. Put 20–30 photos in one folder (JPG, PNG, WebP, or iPhone HEIC on a Mac). Include photos
   *without* a sign or room number, and ask about one anyway: that's where models invent things.
2. `python3 evaluate.py ~/Desktop/eval-photos` writes `labels.csv` there. For each photo, fill in
   `truth` (what's really there) and change the question if you like.
3. Run the same command again. It needs `AI_SANDBOX_KEY` and a `VERIFIER_MODEL` in `.env`.
4. Open `results/review.html` in that folder and mark each answer **Accurate** or **Invented**.
   The table at the top counts invented facts with and without the challenger, how many it
   caught, how many it missed, how many correct answers it broke, and the timing.

`results/results.csv` has the raw answers and `results/timing.json` the timing.

If a run is cut short (a Wi-Fi drop, a timed-out check, a key limit), run the same command
again: photos that already finished are reused, and only the failed ones (and any missing
Iteration 1 answers) are asked again. Results are saved every five photos. Add `--fresh` to
redo everything.

Each run also writes `compare.html`: a blind side-by-side of Iteration 1's answer and Iteration
4's final answer. The two are labeled A and B in a random order per photo; you tick whether each
states something that isn't there, misses something important, or is clear and easy to act on,
and pick the more useful one. The summary reveals which was which and shows each one's median
reply time.

Add `--leading` to ask each photo a question that assumes something is there ("What room number
is on this door?", "What does the sign say?"), which is where models tend to invent things. Those
results go to `results-leading/`, so a neutral run and a leading run can be reported side by side.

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
