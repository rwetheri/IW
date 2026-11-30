// Supporting browser details, separate from the conversation flow in app.js.
// These limits match the server checks in errors.py.
export const MAX_CONVERSATION_MESSAGES = 40;
export const MAX_IMAGES_PER_MESSAGE = 4;
const MAX_PHOTO_BYTES = 10 * 1024 * 1024;
const MAX_IMAGE_DIMENSION = 1600;
// Long enough for the answer (up to 60 s) plus the second-AI check (up to 30 s).
const REQUEST_TIMEOUT_MS = 100000;
const SUPPORTED_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"];
const SETTINGS_STORAGE_KEY = "wayfinder-settings";
const SERVER_STORAGE_KEY = "wayfinder-server";

// --- Server connection ---------------------------------------------------------
// In a browser, the page comes from the Python server, so requests go to the same
// place and the access code is in a cookie. In the iPhone app, the page is built
// into the app, so it needs the server's link (with its ?code=), saved in Settings.
export function isApp() {
  const cap = typeof window === "undefined" ? null : window.Capacitor;
  return Boolean(cap && typeof cap.isNativePlatform === "function" && cap.isNativePlatform());
}

export function parseServerLink(link) {
  let url;
  try {
    url = new URL(String(link || "").trim());
  } catch {
    return null;
  }
  const code = url.searchParams.get("code");
  if (!/^https?:$/.test(url.protocol) || !code) return null;
  return { base: url.origin, code };
}

export function loadServer() {
  try {
    const saved = JSON.parse(localStorage.getItem(SERVER_STORAGE_KEY) || "null");
    return saved && saved.base && saved.code ? saved : null;
  } catch {
    return null;
  }
}

export function saveServer(server) {
  try {
    localStorage.setItem(SERVER_STORAGE_KEY, JSON.stringify(server));
  } catch {
    // Storage unavailable: the link lasts for this visit only.
  }
}

// fetch() for Wayfinder's own API, pointed at the right server.
export function apiFetch(path, options = {}) {
  if (!isApp()) return fetch(path, options);
  const server = loadServer();
  if (!server) {
    return Promise.reject(new Error("Add the Wayfinder server link in Settings first."));
  }
  const headers = { ...(options.headers || {}), "X-Wayfinder-Code": server.code };
  return fetch(server.base + path, { ...options, headers });
}

// Defaults mirror the settings sketch: confidence language on, drops/items
// described but building-feature descriptions off, no navigation mode chosen
// yet (the user must pick one), medium detail.
export const DEFAULT_SETTINGS = {
  confidenceLanguage: true,
  obstacles: {
    physicalFeatures: false,
    floorDrops: true,
    floorItems: true,
  },
  navigationMode: null, // "user" | "device"
  detailLevel: 3, // 1 (low) .. 5 (high)
  directionStyle: "leftRight", // "leftRight" | "clock"
  distanceUnit: "feet", // "feet" | "steps" | "meters"
  mobilityAid: null, // "cane" | "guideDog" | "sightedGuide" | "none"
  usableVision: false,
  landmarks: { elevators: true, stairs: true, restrooms: false, exits: false, signs: true },
};

const pick = (value, choices, fallback) => (choices.includes(value) ? value : fallback);

export function loadSettings() {
  try {
    const raw = localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (!raw) return structuredClone(DEFAULT_SETTINGS);
    const parsed = JSON.parse(raw);
    return {
      confidenceLanguage: Boolean(parsed.confidenceLanguage),
      obstacles: {
        physicalFeatures: Boolean(parsed.obstacles?.physicalFeatures),
        floorDrops: Boolean(parsed.obstacles?.floorDrops),
        floorItems: Boolean(parsed.obstacles?.floorItems),
      },
      navigationMode: parsed.navigationMode === "user" || parsed.navigationMode === "device" ? parsed.navigationMode : null,
      detailLevel: Number.isInteger(parsed.detailLevel) && parsed.detailLevel >= 1 && parsed.detailLevel <= 5 ? parsed.detailLevel : 3,
      // Settings added later fall back to their defaults for people who saved settings before.
      directionStyle: pick(parsed.directionStyle, ["leftRight", "clock"], DEFAULT_SETTINGS.directionStyle),
      distanceUnit: pick(parsed.distanceUnit, ["feet", "steps", "meters"], DEFAULT_SETTINGS.distanceUnit),
      mobilityAid: pick(parsed.mobilityAid, ["cane", "guideDog", "sightedGuide", "none"], null),
      usableVision: Boolean(parsed.usableVision),
      landmarks: Object.fromEntries(Object.entries(DEFAULT_SETTINGS.landmarks).map(([key, fallback]) => (
        [key, typeof parsed.landmarks?.[key] === "boolean" ? parsed.landmarks[key] : fallback]))),
    };
  } catch {
    return structuredClone(DEFAULT_SETTINGS);
  }
}

export function saveSettings(settings) {
  try {
    localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // Storage can be unavailable (private browsing); settings just won't persist.
  }
}

export async function preparePhoto(file) {
  const supportedType = SUPPORTED_IMAGE_TYPES.includes(file.type);
  const withinSizeLimit = file.size <= MAX_PHOTO_BYTES;
  if (!supportedType || !withinSizeLimit) {
    throw new Error("Choose a JPG, PNG or WebP up to 10 MB.");
  }
  try {
    const image = await createImageBitmap(file);
    try {
      // Resize to reduce upload size; re-encoding removes original EXIF metadata.
      const longestSide = Math.max(image.width, image.height);
      const scale = Math.min(1, MAX_IMAGE_DIMENSION / longestSide);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(image.width * scale));
      canvas.height = Math.max(1, Math.round(image.height * scale));
      const context = canvas.getContext("2d");
      context.fillStyle = "white";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      const previewUrl = canvas.toDataURL("image/jpeg", 0.9);
      // A data URL has a format prefix, a comma, and then the Base64 image.
      const imageData = previewUrl.split(",")[1];
      return {
        previewUrl: previewUrl,
        photo: { mimeType: "image/jpeg", data: imageData },
      };
    } finally {
      image.close();
    }
  } catch {
    throw new Error("Could not read this photo. Choose another image.");
  }
}

export function describeError(error) {
  if (error.name === "AbortError") {
    return "The request timed out. Please retry.";
  }
  if (error instanceof TypeError || error instanceof SyntaxError) {
    return isApp()
      ? "Cannot reach the Wayfinder server. Check that python3 server.py --phone --no-https is running, the phone is on the same Wi-Fi, and the server link in Settings is current."
      : "Cannot reach the Wayfinder server. Check that python3 server.py is still running and that your phone is on the same Wi-Fi network.";
  }
  return error.message;
}

// Keep request timeout mechanics out of the main lesson.
export function startRequest() {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  return {
    signal: controller.signal,
    cancel() {
      controller.abort();
      clearTimeout(timeout);
    },
    finish() {
      clearTimeout(timeout);
    },
  };
}

export function validateAnswer(response, data) {
  if (!response.ok) {
    throw new Error(data.error || "Request failed. Please retry.");
  }
  if (typeof data.text !== "string" || !data.text.trim()) {
    throw new Error("No answer returned. Please retry.");
  }
}
