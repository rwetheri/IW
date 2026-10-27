// Vibration feedback for phones, kept separate from the conversation flow in app.js.
//
// Best: the Wayfinder iPhone app (Capacitor, see README). There, every pattern plays
// through Apple's Core Haptics at full strength and exact length, at any time,
// including with VoiceOver.
//
// Android browsers support the standard Vibration API (navigator.vibrate), which
// can play any on/off pattern.
//
// iPhone browsers do not: Safari ignores navigator.vibrate, and every iOS browser
// uses Safari's engine. Since iOS 18, though, Safari gives a light haptic tick when
// a native switch control (<input type="checkbox" switch>) is toggled. Clicking the
// label of a hidden switch triggers that tick, so a pattern on iPhone is played as
// a series of ticks. A long buzz is imitated by a rapid run of ticks, which feels
// like a short rattle rather than a smooth buzz. Limits on iPhone:
//   - Each tick is light; strength can't be controlled.
//   - iOS reliably plays it only during, or right after, a tap. A tick fired later
//     (for example when an answer arrives after a network request) may be skipped.
//   - iOS 17 and earlier, and Low Power Mode or system haptics turned off, give no tick.
// The hidden switch is display:none and aria-hidden, so VoiceOver never reaches it.

const STORAGE_KEY = "wayfinder-haptics";

// The vibration vocabulary, designed from haptics research (see README):
//   - Few patterns. Each extra one makes the rest harder to learn and recognize.
//   - Told apart by rhythm, the strongest cue a single phone motor can give.
//     Strength can't be controlled on iPhone, and order alone is not used:
//     mirror-image patterns (A-then-B vs B-then-A) are the easiest to confuse.
//   - Left and right differ in kind, as on Apple Watch: pairs vs steady taps.
//   - Urgent means rapid. Only the hazard is rapid.
//   - Taps are 60 ms rather than 40 ms, since walking makes vibrations harder to feel.
//   - Vibration never replaces speech: replies without a direction get no buzz,
//     because the words themselves are the signal.
// Patterns are in milliseconds: vibrate, pause, vibrate, ...
// Short buzzes (under LONG_BUZZ_MS) are one tick on iPhone; long buzzes become
// a run of ticks lasting about as long as the buzz.
export const TAP = 60;
export const LONG = 400;
export const PATTERNS = {
  done: [TAP],                                       // Got it: one tap
  left: [TAP, 80, TAP, 260, TAP, 80, TAP],           // Left: two pairs of taps
  right: [TAP, 220, TAP, 220, TAP],                  // Right: three steady taps
  arrived: [TAP, 120, TAP, 120, LONG],               // Arrived: tap, tap, long
  problem: [LONG, 200, LONG],                        // Problem: two long buzzes
  hazard: [80, 60, 80, 60, 80, 60, 80, 60, 80, 60, 80, 60, 80, 60, 80], // Stop: eight rapid buzzes
};

// Plain-language meanings, in the order Settings lists them.
export const MEANINGS = [
  ["done", "Got it", "One tap. Your tap worked: a photo was added, a message sent, or Live mode started or stopped."],
  ["left", "Left", "Two pairs of taps: tap-tap, tap-tap. Wayfinder's next step goes left."],
  ["right", "Right", "Three steady taps: tap, tap, tap. Wayfinder's next step goes right."],
  ["arrived", "Arrived", "Tap, tap, then a long buzz. You've reached your goal."],
  ["problem", "Problem", "Two long buzzes. Something didn't work or stopped by itself; check the screen or listen."],
  ["hazard", "Stop", "Rapid buzzing. A hazard is ahead. Wayfinder speaks at once, and nothing cuts this off."],
];

// Directions that get their own buzz. Others ("ahead", "back", "none") get none:
// speech covers them, and fewer patterns are easier to learn.
const DIRECTION_PATTERNS = { left: "left", right: "right", arrived: "arrived", stop: "hazard" };
const DIRECTIONS_STORAGE_KEY = "wayfinder-direction-buzzes";
let directionsEnabled = loadFlag(DIRECTIONS_STORAGE_KEY);

function loadFlag(key) {
  try {
    return localStorage.getItem(key) !== "off";
  } catch {
    return true;
  }
}

export function directionBuzzesEnabled() {
  return directionsEnabled;
}

export function setDirectionBuzzesEnabled(value) {
  directionsEnabled = Boolean(value);
  try {
    localStorage.setItem(DIRECTIONS_STORAGE_KEY, directionsEnabled ? "on" : "off");
  } catch {
    // Storage unavailable: the choice lasts for this visit.
  }
}

// The pattern to play before a reply, or null for none. A "stop" (hazard) is
// always played, even when direction buzzes are turned off.
export function cueForDirection(direction) {
  if (direction === "stop") return "hazard";
  if (!directionsEnabled) return null;
  return DIRECTION_PATTERNS[direction] || null;
}

const LONG_BUZZ_MS = 100;
const TICK_SPACING_MS = 40;

const nav = typeof navigator === "undefined" ? {} : navigator;
const hasVibrationApi = typeof nav.vibrate === "function";

function isIOS() {
  const ua = nav.userAgent || "";
  // iPadOS reports itself as a Mac, so also check for touch support.
  return /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && (nav.maxTouchPoints || 0) > 1);
}

// Inside the Wayfinder app, Capacitor provides the native Haptics plugin.
const nativeHaptics = (() => {
  const cap = typeof window === "undefined" ? null : window.Capacitor;
  if (!cap || typeof cap.isNativePlatform !== "function" || !cap.isNativePlatform()) return null;
  return (cap.Plugins && cap.Plugins.Haptics) || (typeof cap.registerPlugin === "function" ? cap.registerPlugin("Haptics") : null);
})();

export function isNativeApp() {
  return Boolean(nativeHaptics);
}

const useSwitchTick = !nativeHaptics && !hasVibrationApi && isIOS();

// Only a hazard is protected: while its buzzes are still playing, any other
// pattern is skipped so the warning is never cut short. Otherwise the newest
// pattern replaces whatever was playing.
let hazardUntil = 0;
let pendingTicks = [];

// How long a pattern takes, so speech can start after the buzz, not on top of it.
export function patternDuration(pattern) {
  const steps = Array.isArray(pattern) ? pattern : PATTERNS[pattern];
  return steps ? steps.reduce((total, ms) => total + ms, 0) : 0;
}

let enabled = loadFlag(STORAGE_KEY);

export function hapticsSupported() {
  return Boolean(nativeHaptics) || hasVibrationApi || useSwitchTick;
}

export function hapticsEnabled() {
  return enabled;
}

export function setHapticsEnabled(value) {
  enabled = Boolean(value);
  try {
    localStorage.setItem(STORAGE_KEY, enabled ? "on" : "off");
  } catch {
    // Storage can be unavailable (private browsing); the choice lasts for this visit.
  }
  if (!enabled && hasVibrationApi) {
    nav.vibrate(0);
  }
}

function switchTick() {
  const label = document.createElement("label");
  label.setAttribute("aria-hidden", "true");
  label.style.display = "none";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.setAttribute("switch", "");
  label.append(input);
  document.body.append(label);
  label.click();
  label.remove();
}

// iPhone: turn a pattern into tick times. The first tick runs synchronously so
// it happens inside the user's tap, where iOS reliably plays it.
export function tickTimes(steps) {
  const times = [];
  let start = 0;
  for (let i = 0; i < steps.length; i += 2) {
    const length = steps[i];
    times.push(start);
    if (length >= LONG_BUZZ_MS) {
      for (let t = TICK_SPACING_MS; t < length; t += TICK_SPACING_MS) {
        times.push(start + t);
      }
    }
    start += length + (steps[i + 1] || 0);
  }
  return times;
}

function playTicks(steps) {
  pendingTicks.forEach(clearTimeout);
  pendingTicks = [];
  for (const time of tickTimes(steps)) {
    if (time === 0) {
      switchTick();
    } else {
      pendingTicks.push(setTimeout(switchTick, time));
    }
  }
}

// In the app: play each buzz for its exact length, at its time in the pattern.
function playNative(steps) {
  pendingTicks.forEach(clearTimeout);
  pendingTicks = [];
  let start = 0;
  for (let i = 0; i < steps.length; i += 2) {
    const duration = steps[i];
    const buzz = () => { nativeHaptics.vibrate({ duration }).catch(() => {}); };
    if (start === 0) {
      buzz();
    } else {
      pendingTicks.push(setTimeout(buzz, start));
    }
    start += duration + (steps[i + 1] || 0);
  }
}

// Stop anything playing and clear the hazard hold (used by the practice game).
export function stopVibration() {
  hazardUntil = 0;
  pendingTicks.forEach(clearTimeout);
  pendingTicks = [];
  if (hasVibrationApi) {
    try { nav.vibrate(0); } catch { /* ignore */ }
  }
}

// Play a named pattern from PATTERNS, or an array of milliseconds.
export function vibrate(pattern = "done") {
  if (!enabled) return false;
  const steps = Array.isArray(pattern) ? pattern : PATTERNS[pattern];
  if (!steps || steps.length === 0) return false;
  const now = Date.now();
  if (pattern !== "hazard" && now < hazardUntil) return false;
  hazardUntil = pattern === "hazard" ? now + patternDuration(steps) : 0;
  try {
    if (nativeHaptics) {
      playNative(steps);
      return true;
    }
    if (hasVibrationApi) {
      return nav.vibrate(steps);
    }
    if (useSwitchTick) {
      playTicks(steps);
      return true;
    }
  } catch {
    // Haptics are a convenience; never let them break the app.
  }
  return false;
}
