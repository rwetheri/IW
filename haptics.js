// Vibration feedback for phones, kept separate from the conversation flow in app.js.
//
// Android browsers support the standard Vibration API (navigator.vibrate), which
// can play any on/off pattern.
//
// iPhone browsers do not: Safari ignores navigator.vibrate, and every iOS browser
// uses Safari's engine. Since iOS 18, though, Safari gives a light haptic tick when
// a native switch control (<input type="checkbox" switch>) is toggled. Clicking the
// label of a hidden switch triggers that tick, so a pattern on iPhone is played as
// a series of ticks. Limits on iPhone:
//   - Each tick is short and light; length and strength can't be controlled.
//   - iOS reliably plays it only during, or right after, a tap. A tick fired later
//     (for example when an answer arrives after a network request) may be skipped.
//   - iOS 17 and earlier, and Low Power Mode or system haptics turned off, give no tick.
// The hidden switch is display:none and aria-hidden, so VoiceOver never reaches it.

const STORAGE_KEY = "wayfinder-haptics";

// Patterns in milliseconds: vibrate, pause, vibrate, ...
// On iPhone each "vibrate" entry becomes one tick, spaced by the total step time.
export const PATTERNS = {
  tap: [15],                   // a control was pressed
  success: [40, 80, 40],       // Wayfinder's answer arrived
  warning: [80, 80, 80, 80, 80], // something went wrong
};

const nav = typeof navigator === "undefined" ? {} : navigator;
const hasVibrationApi = typeof nav.vibrate === "function";

function isIOS() {
  const ua = nav.userAgent || "";
  // iPadOS reports itself as a Mac, so also check for touch support.
  return /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && (nav.maxTouchPoints || 0) > 1);
}

const useSwitchTick = !hasVibrationApi && isIOS();

let enabled = loadEnabled();

function loadEnabled() {
  try {
    return localStorage.getItem(STORAGE_KEY) !== "off";
  } catch {
    return true;
  }
}

export function hapticsSupported() {
  return hasVibrationApi || useSwitchTick;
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

// Play a named pattern ("tap", "success", "warning") or an array of milliseconds.
export function vibrate(pattern = "tap") {
  if (!enabled) return false;
  const steps = Array.isArray(pattern) ? pattern : PATTERNS[pattern];
  if (!steps || steps.length === 0) return false;
  try {
    if (hasVibrationApi) {
      return nav.vibrate(steps);
    }
    if (useSwitchTick) {
      let delay = 0;
      for (let i = 0; i < steps.length; i += 2) {
        if (delay === 0) {
          switchTick(); // first tick runs synchronously, inside the user's tap
        } else {
          setTimeout(switchTick, delay);
        }
        delay += steps[i] + (steps[i + 1] || 0);
      }
      return true;
    }
  } catch {
    // Haptics are a convenience; never let them break the app.
  }
  return false;
}
