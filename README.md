# Wayfinder

Wayfinder is a photo-and-chat app that helps blind and low-vision users find their way through
indoor spaces that have no map. The user takes a photo or turns on Live mode, asks a question or
names a goal ("I want to go to room 302"), and hears a short description of the space, what's in
the way, and what to do next.

## Branches

| Branch | Iteration | What it contains |
| --- | --- | --- |
| `reflective-design` | 1 | Chat wayfinder with settings for detail, obstacles, hedging, and describe vs. direct |
| `adversarial-design` | 2 | Describe-only answers, retake tips, and a Challenge button that asks a second AI |
| `value-sensitive` | 3 | iPhone app, vibration, Live mode, and an automatic second-AI check |
| `main` | 4 | Setup quiz, more settings, settings suggested from the chat, and the check in Live mode |

## Features (`main`)

- **Photos and chat.** Up to 4 photos per message, with typed or spoken text. Replies are read
  aloud or by the user's screen reader, and the user can disagree or ask follow-up questions.
- **Settings.** A setup quiz on first run, plus settings for detail level, obstacles, hedging
  uncertain claims, describe vs. direct, clock-position directions, distance units, and landmarks.
  Saying "stop telling me about bags on the floor" makes Wayfinder ask before changing a setting.
- **Second-AI check.** A different model reviews every answer and may only correct a missed hazard,
  a wrong direction, or an invented fact. Immediate hazards are always mentioned.
- **Live mode.** Checks a camera frame every few seconds and speaks only when something new matters.
  Hazards are spoken at once and skip the check.
- **Vibration.** Six patterns, with a practice game in Settings. A direction buzz plays just before
  Wayfinder speaks.

  | Pattern | Meaning |
  | --- | --- |
  | One tap | Got it: photo added, message sent, or Live mode started or stopped |
  | Two pairs of taps | Left |
  | Three steady taps | Right |
  | Tap, tap, long buzz | Arrived |
  | Two long buzzes | Problem: something failed |
  | Rapid buzzing | Stop: hazard ahead |
- **Low vision.** High contrast, large controls in one bottom dock, and the Atkinson Hyperlegible
  font.

## How it works

```text
photo(s) and message -> app.js -> Flask server (server.py)
  -> gemini.py: builds the prompt from the settings and calls the model through the AI Sandbox
  -> verify.py: a second model approves or corrects the answer
  -> reply is shown, spoken, and its direction played as a vibration
```

## Files

| File | What it does |
| --- | --- |
| `index.html`, `styles.css`, `fonts/` | Page layout, styling, and font |
| `app.js`, `app_ui.js`, `app_helpers.js` | Conversation, photos, speech, settings, and page display |
| `quiz.js` | Setup quiz |
| `live.js`, `live.py` | Live mode |
| `haptics.js` | Vibration patterns |
| `server.py` | Flask server connecting the app to the AI Sandbox |
| `gemini.py` | Builds the prompt and calls the model (keeps its original file name) |
| `verify.py` | Second-AI check |
| `directions.py` | Turns each reply's direction into a vibration |
| `preferences.py` | Newer settings and settings suggested from the chat |
| `closers.py` | Removes closing offers like "Let me know if you need anything else" |
| `errors.py` | Input checks and error messages |
| `diagnostics.py` | Checks AI Sandbox access |
| `evaluate.py` | Comparison study |
| `ios/`, `capacitor.config.json`, `package.json`, `scripts/` | iPhone app |
| `test_server.py`, `app_test.mjs` | Tests |

## Setup

You need Python 3.10+ and a Princeton AI Sandbox key.

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

Create a `.env` file next to `server.py` (it is never committed):

```properties
AI_SANDBOX_KEY=your-key-here
SANDBOX_MODEL=gpt-4o
VERIFIER_MODEL=claude-sonnet-5-5
```

Start the server and open http://127.0.0.1:4173:

```sh
python3 server.py
```

Leave `VERIFIER_MODEL` unset to turn off the second-AI check. Run `python3 server.py --check-model`
to test your key.

**On a phone:** run `python3 server.py --phone` and open the printed link on a phone on the same
Wi-Fi. Accept the certificate warning the first time. On eduroam, use the phone's hotspot instead.

**iPhone app (for full vibration):** on a Mac with Xcode, run `npm install`, `npm run sync`, and
`npm run open`, then sign the app with your Apple Account and press ▶ with your iPhone connected.
Start the server with `python3 server.py --phone --no-https` and paste its link under Settings →
Server in the app.

## Measuring the challenger

`evaluate.py` compares Iteration 1, Iteration 4's draft, and Iteration 4's checked answer on your own
photos, using the same settings for every photo.

```sh
python3 evaluate.py PHOTO_FOLDER            # writes labels.csv; fill in what's really in each photo
python3 evaluate.py PHOTO_FOLDER --leading  # asks questions that assume a sign or room is there
```

Open `results/review.html` to mark answers accurate or invented, and `results/compare.html` for a
blind A/B comparison of Iteration 1 and Iteration 4.

## Limits

- Photos: JPG, PNG, or WebP, up to 10 MB each and 4 per message, resized to 1,600 pixels on the
  longest side with EXIF metadata removed
- Conversation: up to 20 user messages, 4,000 characters per message, and 24 photos in total; kept
  only in the open tab
- Timeouts: 60 seconds for the model, 30 seconds for the second-AI check, and 100 seconds in the
  browser
- Live mode: a frame every 3, 5, 8, or 12 seconds; 20 seconds per frame, 8 seconds for its check;
  stops after 10 minutes or three failed frames in a row

## Data and privacy

Photos, settings, and the conversation are sent to the Princeton AI Sandbox with each message, and
to the second model when the check is on. Wayfinder does not store them, but photos may include
other people. Descriptions can be wrong, so Wayfinder is meant to be used alongside a cane, guide
dog, or other mobility aid.

## Tests

```sh
python3 -m unittest test_server -v
node app_test.mjs
```

## AI use

Wayfinder began as a fork of Erick Xue's "Fieldnote" bird identification demo, originally developed
with the help of ChatGPT. Most code changes since then were written by Claude (Claude Code) under my
direction, based on my wireframes, feature lists, research, and testing; the commit history shows
which changes Claude made. The design decisions, AI instructions, testing, and evaluation are my
own.
