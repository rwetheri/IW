// Live mode: the camera stays on, and every few seconds Wayfinder looks at a new
// frame and decides whether anything is worth saying. Most frames get no reply;
// new useful information is spoken briefly, and hazards are spoken immediately
// with their own vibration pattern. Kept separate from the photo-and-chat flow in app.js.
import { speak, showStatus, cueThenSpeak } from "./app_ui.js";
import { vibrate } from "./haptics.js";
import { apiFetch } from "./app_helpers.js";

const INTERVAL_STORAGE_KEY = "wayfinder-live-interval";
const INTERVAL_CHOICES = [3, 5, 8, 12]; // seconds between frames
const DEFAULT_INTERVAL = 5;
const MAX_LIVE_MS = 10 * 60 * 1000;    // stop after 10 minutes to protect battery and quota
const FRAME_TIMEOUT_MS = 25000;
const MAX_FAILURES = 3;
const FRAME_MAX_DIMENSION = 1024;
const RECENT_LIMIT = 8;           // must not exceed MAX_RECENT_UPDATES in live.py

const liveButton = document.querySelector("#live-button");
const livePanel = document.querySelector("#live-panel");
const video = document.querySelector("#live-video");
const liveUpdate = document.querySelector("#live-update");
const liveHazard = document.querySelector("#live-hazard");
const intervalInput = document.querySelector("#setting-live-interval");

let session = null;

export function liveSupported() {
  return Boolean(typeof navigator !== "undefined" && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
}

export function isLive() {
  return Boolean(session);
}

function loadInterval() {
  try {
    const stored = Number(localStorage.getItem(INTERVAL_STORAGE_KEY));
    return INTERVAL_CHOICES.includes(stored) ? stored : DEFAULT_INTERVAL;
  } catch {
    return DEFAULT_INTERVAL;
  }
}

export function initLiveSettings() {
  intervalInput.value = String(loadInterval());
  intervalInput.addEventListener("change", () => {
    try {
      localStorage.setItem(INTERVAL_STORAGE_KEY, intervalInput.value);
    } catch {
      // Storage unavailable: the choice lasts for this visit.
    }
  });
  if (!liveSupported()) {
    liveButton.disabled = true;
    liveButton.title = "Live mode needs camera access. On a phone, open the https link from python3 server.py --phone.";
  }
}

// Grab the current video frame as a resized JPEG, the same format as photos.
function captureFrame() {
  if (!video.videoWidth || !video.videoHeight) return null;
  const scale = Math.min(1, FRAME_MAX_DIMENSION / Math.max(video.videoWidth, video.videoHeight));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
  return { mimeType: "image/jpeg", data: canvas.toDataURL("image/jpeg", 0.8).split(",")[1] };
}

function wait(ms, current) {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    current.cancelWait = () => {
      clearTimeout(timer);
      resolve();
    };
  });
}

function announce(kind, text, direction) {
  if (kind === "hazard") {
    cueThenSpeak(text, "stop"); // rapid buzzing, spoken at once
    // Clearing first means a repeated warning is announced again by screen readers.
    liveHazard.textContent = "";
    setTimeout(() => { liveHazard.textContent = text; }, 50);
  } else {
    liveHazard.textContent = "";
    liveUpdate.textContent = text;
    cueThenSpeak(text, direction); // left/right/arrived buzz first, if any
  }
  // Speaking cancels anything older, so a hazard always cuts in.
}

function recentForRequest(current) {
  const now = Date.now();
  return current.recent.map(({ text, direction, at }) => ({
    text, direction, secondsAgo: Math.min(3600, Math.max(0, Math.round((now - at) / 1000))),
  }));
}

async function checkFrame(current, getSettings, getGoal) {
  const frame = captureFrame();
  if (!frame) return;
  const controller = new AbortController();
  current.controller = controller;
  const timeout = setTimeout(() => controller.abort(), FRAME_TIMEOUT_MS);
  try {
    const response = await apiFetch("/api/live", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // What Live mode said, with its direction and how long ago, so the model knows
      // which direction the user is already following and doesn't keep repeating it.
      body: JSON.stringify({ frame, settings: getSettings(), goal: getGoal(), recent: recentForRequest(current) }),
      signal: controller.signal,
    });
    const data = await response.json();
    if (session !== current) return; // stopped while waiting
    if (!response.ok) throw new Error(data.error || "Live mode request failed.");
    current.failures = 0;
    if ((data.kind === "say" || data.kind === "hazard") && data.text) {
      const direction = data.kind === "hazard" ? "stop" : (data.direction || "none");
      current.recent = [...current.recent, { text: data.text, direction, at: Date.now() }].slice(-RECENT_LIMIT);
      announce(data.kind, data.text, data.direction);
    }
  } catch (error) {
    if (session !== current) return;
    current.failures += 1;
    if (current.failures >= MAX_FAILURES) {
      stopLive(`Live mode stopped: ${error.name === "AbortError" ? "Wayfinder took too long to answer" : error.message}`, true);
    }
  } finally {
    clearTimeout(timeout);
  }
}

async function run(current, getSettings, getGoal) {
  while (session === current) {
    if (Date.now() - current.startedAt > MAX_LIVE_MS) {
      stopLive("Live mode stopped after 10 minutes. Tap Live mode to continue.", true);
      return;
    }
    const started = Date.now();
    await checkFrame(current, getSettings, getGoal);
    // Requests never overlap: wait out the rest of the interval after each answer.
    const remaining = loadInterval() * 1000 - (Date.now() - started);
    if (remaining > 0 && session === current) await wait(remaining, current);
  }
}

export async function startLive(getSettings, getGoal) {
  if (session || !liveSupported()) return;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
  } catch (error) {
    vibrate("problem");
    showStatus(error.name === "NotAllowedError"
      ? "Live mode needs camera permission. Allow the camera for this page and try again."
      : "Could not start the camera for Live mode.");
    return;
  }
  const current = { stream, recent: [], failures: 0, startedAt: Date.now(), controller: null, cancelWait: null, wakeLock: null };
  session = current;
  video.srcObject = stream;
  try { await video.play(); } catch { /* muted inline video normally plays */ }
  try {
    if (navigator.wakeLock) current.wakeLock = await navigator.wakeLock.request("screen");
  } catch {
    // Keeping the screen on is best effort.
  }
  livePanel.hidden = false;
  if (livePanel.scrollIntoView) livePanel.scrollIntoView({ block: "start" });
  liveUpdate.textContent = "";
  liveHazard.textContent = "";
  liveButton.setAttribute("aria-pressed", "true");
  liveButton.textContent = "Stop Live";
  vibrate("done");
  showStatus("Live mode on. Hold the phone at chest height, pointing ahead. Wayfinder speaks only when something changes.");
  run(current, getSettings, getGoal);
}

export function stopLive(message = "Live mode off.", automatic = false) {
  const current = session;
  if (!current) return;
  session = null;
  if (current.controller) current.controller.abort();
  if (current.cancelWait) current.cancelWait();
  current.stream.getTracks().forEach((track) => track.stop());
  if (current.wakeLock) current.wakeLock.release().catch(() => {});
  video.srcObject = null;
  livePanel.hidden = true;
  liveButton.setAttribute("aria-pressed", "false");
  liveButton.textContent = "Live mode";
  // Stopping by choice is confirmed with "Got it". Stopping by itself (a failure,
  // the 10-minute limit, or the screen locking) is a "Problem", and is spoken too,
  // since the user didn't ask for it.
  if (automatic) {
    vibrate("problem");
    speak(message);
  } else {
    vibrate("done");
  }
  showStatus(message);
}

// iPhones stop the camera when the screen locks or another app opens.
if (typeof document !== "undefined" && document.addEventListener) {
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && session) {
      stopLive("Live mode stopped because Wayfinder left the screen. Tap Live mode to continue.", true);
    }
  });
}

