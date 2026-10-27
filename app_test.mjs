// DOM and network stubs exercise app state without contacting Google or a browser.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const elements = new Map();
const makeElement = () => ({
  textContent: "", value: "", hidden: true, disabled: false, checked: false, children: [],
  scrollIntoView() { this.scrolled = true; },
  focus() { this.focused = true; },
  classList: { add() {}, remove() {} },
  listeners: {},
  addEventListener(name, callback) { this.listeners[name] = callback; },
  setAttribute(name, val) { this[`attr_${name}`] = val; },
  getAttribute(name) { return this[`attr_${name}`]; },
  removeAttribute() {},
  replaceChildren() { this.children = []; },
  append(...items) { this.children.push(...items); },
  click() { if (this.listeners.click) this.listeners.click(); },
  getContext: () => ({ fillRect() {}, drawImage() {} }),
  toDataURL: () => "data:image/jpeg;base64,/9j/dGVzdA==",
});

const calls = [];
const localStorageStore = new Map();
const localStorage = {
  getItem: (key) => (localStorageStore.has(key) ? localStorageStore.get(key) : null),
  setItem: (key, value) => localStorageStore.set(key, value),
};
const vibrations = [];
const stoppedTracks = [];
const navigator = {
  userAgent: "Android", maxTouchPoints: 5,
  vibrate: (pattern) => { vibrations.push(pattern); return true; },
  mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop() { stoppedTracks.push(true); } }] }) },
};
const liveCalls = [];
const fakeWindow = { SpeechRecognition: undefined, webkitSpeechRecognition: undefined, speechSynthesis: undefined };

const context = vm.createContext({
  console, AbortController, setTimeout, clearTimeout, structuredClone,
  window: fakeWindow, localStorage, navigator,
  URL: { createObjectURL: () => "blob:test", revokeObjectURL() {} },
  createImageBitmap: async () => ({ width: 2000, height: 1000, close() {} }),
  document: {
    querySelector(id) { if (!elements.has(id)) elements.set(id, makeElement()); return elements.get(id); },
    querySelectorAll: () => [], createElement: makeElement,
  },
  fetch: (url, options) => {
    if (url === "/api/live") {
      return new Promise((resolve) => liveCalls.push({
        body: JSON.parse(options.body), signal: options.signal,
        reply(data) { resolve({ ok: true, json: async () => data }); },
      }));
    }
    if (url === "/api/status") return Promise.resolve({ ok: true, json: async () => ({ configured: true, model: "test-model", verifierModel: null }) });
    assert.equal(url, "/api/chat");
    return new Promise((resolve) => calls.push({
      body: JSON.parse(options.body), signal: options.signal,
      reply(text, ok = true, verification = "off") { resolve({ ok, json: async () => (ok ? { text, verification } : { error: text }) }); },
    }));
  },
});

// Run the real implementation files in this simulated browser context.
vm.runInContext(readFileSync("app_helpers.js", "utf8").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("haptics.js", "utf8").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("app_ui.js", "utf8").replace(/^import .*;[^\n]*\n/gm, "").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("live.js", "utf8").replace(/^import .*;[^\n]*\n/gm, "").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("app.js", "utf8").replace(/^import .*;[^\n]*\n/gm, ""), context);
const run = (code) => vm.runInContext(code, context);
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

// Default settings load correctly when localStorage is empty.
assert.equal(run("settings.confidenceLanguage"), true);
assert.equal(run("settings.navigationMode"), null);
assert.equal(run("settings.detailLevel"), 3);

// With no navigation mode chosen yet, the app opens straight into Settings
// and Exit is disabled until one is picked.
assert.equal(elements.get("#main-view").hidden, true);
assert.equal(elements.get("#settings-view").hidden, false);
assert.equal(elements.get("#exit-settings").disabled, true);
assert.equal(elements.get("#nav-mode-required").hidden, false);
elements.get("#setting-nav-device").checked = true;
elements.get("#setting-nav-device").listeners.change();
assert.equal(run("settings.navigationMode"), "device");
assert.equal(elements.get("#exit-settings").disabled, false);
assert.equal(elements.get("#nav-mode-required").hidden, true);
elements.get("#exit-settings").listeners.click();
assert.equal(elements.get("#main-view").hidden, false);
assert.equal(elements.get("#settings-view").hidden, true);
// The info popup opens by itself once, on first reaching the main screen, then only from About.
assert.equal(elements.get("#about-dialog").open, true);
assert.equal(localStorageStore.get("wayfinder-intro-seen"), "yes");
elements.get("#about-dialog").open = false;
run("showIntroOnce()");
assert.equal(elements.get("#about-dialog").open, false);
elements.get("#open-about").listeners.click();
assert.equal(elements.get("#about-dialog").open, true);
elements.get("#about-dialog").open = false;

// Taking a photo queues it without sending anything yet.
elements.get("#image-input").files = [{ type: "image/jpeg", size: 100 }];
elements.get("#image-input").listeners.change();
await tick();
assert.equal(calls.length, 0);
assert.equal(run("pendingPhotos.length"), 1);
assert.equal(elements.get("#pending-photos").hidden, false);
assert.equal(JSON.stringify(vibrations.at(-1)), "[40]", "a queued photo gives the done buzz");
assert.equal(elements.get("#result-status").textContent, "1 photo ready to send.");

// Sending a message attaches the queued photo and current settings.
elements.get("#chat-input").value = "I want to go to room 302.";
let prevented = false;
elements.get("#chat-form").listeners.submit({ preventDefault() { prevented = true; } });
assert.equal(prevented, true);
assert.equal(elements.get("#chat-input").value, "");
assert.equal(run("pendingPhotos.length"), 0);
assert.equal(calls.length, 1);
assert.equal(calls[0].body.messages.length, 1);
assert.equal(calls[0].body.messages[0].text, "I want to go to room 302.");
assert.equal(calls[0].body.messages[0].images.length, 1);
assert.deepEqual(calls[0].body.settings, run("settings"));
assert.equal(elements.get("#result-status").textContent, "Asking Wayfinder\u2026");
assert.equal(elements.get("#result-status").scrolled, true);
assert.equal(elements.get("#model-status").textContent, "Model: test-model. API key configured.");
assert.equal(elements.get("#send-button").disabled, true);
assert.equal(JSON.stringify(vibrations.at(-1)), "[40]", "Send gives the done buzz");
calls[0].reply("You're facing room 108. There's an elevator about 13 feet ahead on your right.", true, "revised");
await tick();
// The second-AI note is shown with the answer but never sent back to the server.
const answerArticle = elements.get("#chat-messages").children.at(-1);
assert.equal(answerArticle.children.some((child) => child.textContent === "Corrected by a second AI before you received it."), true);
assert.equal(JSON.stringify(vibrations.at(-1)), "[40,120,40]", "an answer gives the listen pattern");
assert.equal(elements.get("#send-button").disabled, false);

// After a reply, no extra hint is announced on top of it.
assert.equal(elements.get("#result-status").textContent, "");
// Wayfinder isn't speaking replies (no speech in this test browser), so the log announces them.
assert.equal(elements.get("#chat-messages").getAttribute("aria-live"), "polite");
const firstArticle = elements.get("#chat-messages").children[0];

// A text-only follow-up needs no photo.
elements.get("#chat-input").value = "I cannot find the elevator control panel.";
elements.get("#chat-form").listeners.submit({ preventDefault() {} });
assert.equal(calls.length, 2);
assert.equal(calls[1].body.messages.length, 3);
assert.equal(calls[1].body.messages[1].role, "model");
assert.equal(calls[1].body.messages[2].images.length, 0);
assert.equal("verification" in calls[1].body.messages[1], false);
calls[1].reply("Quota reached", false);
await tick();
assert.equal(JSON.stringify(vibrations.at(-1)), "[400,150,400]", "an error gives the problem pattern");
assert.equal(elements.get("#retry-button").hidden, false);
assert.equal(elements.get("#chat-error").hidden, false);

// Retry resends the same unanswered message instead of duplicating it.
elements.get("#retry-button").listeners.click();
assert.deepEqual(calls[2].body, calls[1].body);
calls[2].reply("It's 3 feet from you on your left.");
await tick();
assert.equal(run("conversation.messages.length"), 4);
// Earlier messages stay on the page untouched, so screen readers announce only new ones.
assert.equal(elements.get("#chat-messages").children[0], firstArticle);
assert.equal(elements.get("#chat-messages").children.length, 4);
// An approved or unchecked answer gets no extra note.
assert.equal(elements.get("#chat-messages").children.at(-1).children.some((child) => child.className === "verification"), false);

// Starting over cancels an in-flight request and clears the conversation.
run('sendMessage("What does the panel feel like?")');
elements.get("#new-observation").listeners.click();
assert.equal(calls[3].signal.aborted, true);
assert.equal(run("conversation.messages.length"), 0);

// Unsupported file types are rejected without crashing the queue.
elements.get("#image-input").files = [{ type: "text/plain", size: 100 }];
elements.get("#image-input").listeners.change();
await tick();
assert.equal(run("pendingPhotos.length"), 0);
assert.equal(elements.get("#chat-error").hidden, false);

// At most MAX_IMAGES_PER_MESSAGE photos queue at once.
elements.get("#image-input").files = [
  { type: "image/jpeg", size: 100 }, { type: "image/jpeg", size: 100 }, { type: "image/jpeg", size: 100 },
  { type: "image/jpeg", size: 100 }, { type: "image/jpeg", size: 100 },
];
elements.get("#image-input").listeners.change();
await tick();
assert.equal(run("pendingPhotos.length"), 4);
run("pendingPhotos = []; renderPendingPhotos(pendingPhotos, removePendingPhoto);");

// Settings view: navigation mode radios are mutually exclusive by construction,
// and each control writes straight through to the persisted settings object.
elements.get("#open-settings").listeners.click();
assert.equal(elements.get("#main-view").hidden, true);
assert.equal(elements.get("#settings-view").hidden, false);
elements.get("#setting-nav-device").checked = true;
elements.get("#setting-nav-device").listeners.change();
assert.equal(run("settings.navigationMode"), "device");
elements.get("#setting-nav-user").checked = true;
elements.get("#setting-nav-user").listeners.change();
assert.equal(run("settings.navigationMode"), "user");
elements.get("#setting-obstacle-physical").checked = true;
elements.get("#setting-obstacle-physical").listeners.change();
assert.equal(run("settings.obstacles.physicalFeatures"), true);
elements.get("#setting-detail").value = "5";
elements.get("#setting-detail").listeners.input();
assert.equal(run("settings.detailLevel"), 5);
assert.equal(elements.get("#detail-value").textContent, "Very high detail");
assert.equal(localStorageStore.has("wayfinder-settings"), true);
elements.get("#exit-settings").listeners.click();
assert.equal(elements.get("#settings-view").hidden, true);
assert.equal(elements.get("#main-view").hidden, false);

// Vibration can be turned off in Settings, is remembered, and is not sent to the server.
assert.equal(elements.get("#setting-haptics").checked, true);
assert.equal(elements.get("#setting-haptics").disabled, false);
elements.get("#setting-haptics").checked = false;
elements.get("#setting-haptics").listeners.change();
assert.equal(localStorageStore.get("wayfinder-haptics"), "off");
const before = vibrations.length;
run('vibrate("listen")');
assert.equal(vibrations.length, before);
assert.equal("haptics" in run("settings"), false);
elements.get("#setting-haptics").checked = true;
elements.get("#setting-haptics").listeners.change();
assert.equal(run('vibrate("done")'), true);

// On iPhone, a short buzz is one tick and a long buzz is a run of ticks.
assert.equal(JSON.stringify(run("tickTimes(PATTERNS.listen)")), "[0,160]");
assert.equal(JSON.stringify(run("tickTimes(PATTERNS.problem)")), "[0,40,80,120,160,200,240,280,320,360,550,590,630,670,710,750,790,830,870,910]");
assert.equal(JSON.stringify(run("tickTimes(PATTERNS.liveOn)")), "[0,190,230,270,310,350,390,430,470,510,550]");
assert.equal(JSON.stringify(run("tickTimes(PATTERNS.liveOff)")), "[0,40,80,120,160,200,240,280,320,360,550]");

// Live mode: camera on, frames sent with the goal; quiet frames say nothing, hazards cut in.
run("reset()");
const video = elements.get("#live-video");
video.play = async () => {};
video.videoWidth = 1280;
video.videoHeight = 720;
elements.get("#chat-input").value = "Find room 302.";
assert.equal(elements.get("#live-button").disabled, false);
elements.get("#live-button").listeners.click();
await tick(); await tick(); await tick();
assert.equal(run("isLive()"), true);
assert.equal(elements.get("#live-panel").hidden, false);
assert.equal(elements.get("#live-button").getAttribute("aria-pressed"), "true");
assert.equal(liveCalls.length, 1);
assert.equal(liveCalls[0].body.goal, "Find room 302.");
assert.equal(liveCalls[0].body.frame.mimeType, "image/jpeg");
assert.deepEqual(liveCalls[0].body.recent, []);
const beforeQuiet = vibrations.length;
liveCalls[0].reply({ kind: "quiet", text: "" });
await tick();
assert.equal(vibrations.length, beforeQuiet, "a quiet frame gives no buzz");
assert.equal(elements.get("#live-update").textContent, "");
// Skip the wait between frames and answer the next one with a hazard.
run("session.cancelWait()");
await tick(); await tick();
assert.equal(liveCalls.length, 2);
liveCalls[1].reply({ kind: "hazard", text: "Stop. Chair directly ahead." });
await new Promise((resolve) => setTimeout(resolve, 80));
assert.equal(JSON.stringify(vibrations.at(-1)), "[60,60,60,60,60,60,60,60,60,60,60]");
assert.equal(elements.get("#live-hazard").textContent, "Stop. Chair directly ahead.");
// A hazard's buzzes can't be cut off by anything else, but a second hazard still plays.
const afterHazard = vibrations.length;
assert.equal(run('vibrate("done")'), false);
assert.equal(run('vibrate("problem")'), false);
assert.equal(vibrations.length, afterHazard);
assert.equal(run('vibrate("hazard")'), true);
// Opening Settings stops Live mode and releases the camera.
elements.get("#open-settings").listeners.click();
assert.equal(run("isLive()"), false);
assert.equal(stoppedTracks.length, 1);
assert.equal(elements.get("#live-panel").hidden, true);
assert.equal(elements.get("#live-button").getAttribute("aria-pressed"), "false");
elements.get("#exit-settings").listeners.click();
elements.get("#chat-input").value = "";

// Settings lists every pattern with its meaning, and each one can be felt.
const patternButtons = elements.get("#pattern-list").children;
assert.equal(patternButtons.length, run("MEANINGS.length"));
assert.equal(patternButtons[0].children[0].textContent, "Got it");
assert.equal(patternButtons.at(-1).children[0].textContent, "Stop");
run("hazardUntil = 0");
patternButtons[1].listeners.click();
assert.equal(JSON.stringify(vibrations.at(-1)), "[40,120,40]");
assert.equal(run('patternDuration("listen")'), 200);
assert.equal(run('vibrate("tap")'), false, "old pattern names are gone");

// The conversation cap still disables sending once reached.
run('reset()');
for (let i = 0; i < 20; i++) {
  run(`sendMessage("Message ${i}", [])`);
  calls.at(-1).reply("Answer");
  await tick();
}
assert.equal(run("conversation.messages.length"), 40);
assert.equal(elements.get("#send-button").disabled, true);
const count = calls.length;
run('sendMessage("One too many", [])');
assert.equal(calls.length, count);

console.log("PASS: Live mode, vibration feedback, photo queueing, multi-photo messages, settings persistence, retries, reset/cancellation, and conversation limits.");
