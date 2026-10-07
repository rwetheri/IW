// DOM and network stubs exercise app state without contacting the AI Sandbox or a browser.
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
const fakeWindow = { SpeechRecognition: undefined, webkitSpeechRecognition: undefined, speechSynthesis: undefined };

const context = vm.createContext({
  console, AbortController, setTimeout, clearTimeout, structuredClone,
  window: fakeWindow, localStorage,
  URL: { createObjectURL: () => "blob:test", revokeObjectURL() {} },
  createImageBitmap: async () => ({ width: 2000, height: 1000, close() {} }),
  document: {
    querySelector(id) { if (!elements.has(id)) elements.set(id, makeElement()); return elements.get(id); },
    querySelectorAll: () => [], createElement: makeElement,
  },
  fetch: (url, options) => {
    if (url === "/api/status") return Promise.resolve({ ok: true, json: async () => ({ configured: true, model: "test-model" }) });
    assert.ok(url === "/api/chat" || url === "/api/challenge");
    return new Promise((resolve) => calls.push({
      url, body: JSON.parse(options.body), signal: options.signal,
      reply(text, ok = true, extra = {}) { resolve({ ok, json: async () => (ok ? { text, ...extra } : { error: text }) }); },
    }));
  },
});

// Run the real implementation files in this simulated browser context.
vm.runInContext(readFileSync("app_helpers.js", "utf8").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("app_ui.js", "utf8").replace(/^import .*;[^\n]*\n/gm, "").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("app.js", "utf8").replace(/^import .*;[^\n]*\n/gm, ""), context);
const run = (code) => vm.runInContext(code, context);
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

// Default settings load correctly when localStorage is empty.
assert.equal(run("settings.confidenceLanguage"), true);
assert.equal(run("settings.retakeAdvice"), true);
assert.equal(run("settings.detailLevel"), 3);
assert.equal(run("'navigationMode' in settings"), false);

// There is no navigation-style gate: the app opens on the main view.
assert.equal(elements.get("#settings-view").hidden, true);
assert.equal(elements.get("#exit-settings").disabled, false);

// Taking a photo queues it without sending anything yet.
elements.get("#image-input").files = [{ type: "image/jpeg", size: 100 }];
elements.get("#image-input").listeners.change();
await tick();
assert.equal(calls.length, 0);
assert.equal(run("pendingPhotos.length"), 1);
assert.equal(elements.get("#pending-photos").hidden, false);

// Sending a message attaches the queued photo and current settings.
elements.get("#chat-input").value = "Is there a sign for room 302?";
let prevented = false;
elements.get("#chat-form").listeners.submit({ preventDefault() { prevented = true; } });
assert.equal(prevented, true);
assert.equal(elements.get("#chat-input").value, "");
assert.equal(run("pendingPhotos.length"), 0);
assert.equal(calls.length, 1);
assert.equal(calls[0].body.messages.length, 1);
assert.equal(calls[0].body.messages[0].text, "Is there a sign for room 302?");
assert.equal(calls[0].body.messages[0].images.length, 1);
assert.deepEqual(calls[0].body.settings, run("settings"));
assert.equal(elements.get("#result-status").textContent, "Asking Wayfinder\u2026");
assert.equal(elements.get("#result-status").scrolled, true);
assert.equal(elements.get("#model-status").textContent, "Model: test-model. API key configured.");
assert.equal(elements.get("#send-button").disabled, true);
calls[0].reply("A sign on the right side of the photo reads Room 108.", true,
  { photoQuality: "retake", retakeAdvice: "Tilt the phone up slightly; the top of a second sign is cut off." });
await tick();
assert.equal(elements.get("#send-button").disabled, false);
// The photo tip is kept with the answer so it is shown, spoken, and sent back as context.
assert.equal(run("conversation.messages[1].text"),
  "A sign on the right side of the photo reads Room 108.\n\nPhoto tip: Tilt the phone up slightly; the top of a second sign is cut off.");
assert.match(elements.get("#result-status").textContent, /suggests retaking/);

// A text-only follow-up needs no photo.
elements.get("#chat-input").value = "I cannot find the elevator control panel.";
elements.get("#chat-form").listeners.submit({ preventDefault() {} });
assert.equal(calls.length, 2);
assert.equal(calls[1].body.messages.length, 3);
assert.equal(calls[1].body.messages[1].role, "model");
assert.equal(calls[1].body.messages[2].images.length, 0);
calls[1].reply("Quota reached", false);
await tick();
assert.equal(elements.get("#retry-button").hidden, false);
assert.equal(elements.get("#chat-error").hidden, false);

// Retry resends the same unanswered message instead of duplicating it.
elements.get("#retry-button").listeners.click();
assert.deepEqual(calls[2].body, calls[1].body);
calls[2].reply("A small panel is on the left side of the photo.", true, { photoQuality: "none", retakeAdvice: "" });
await tick();
assert.equal(run("conversation.messages.length"), 4);

// Challenge sends the conversation ending with the latest answer to a second AI,
// and attaches its response to that answer.
const latestArticle = elements.get("#chat-messages").children.at(-1);
const challengeButton = latestArticle.children.find((child) => child.textContent === "Challenge this description");
assert.ok(challengeButton, "the latest answer offers a Challenge button");
challengeButton.listeners.click();
assert.equal(calls.length, 4);
assert.equal(calls[3].url, "/api/challenge");
assert.equal(calls[3].body.messages.length, 4);
assert.equal(calls[3].body.messages.at(-1).role, "model");
run('challengeLatest()'); // A second click while busy sends nothing.
assert.equal(calls.length, 4);
calls[3].reply("I think the panel is on the right, not the left.", true, { model: "claude-sonnet-5-5", agreement: "disagree" });
await tick();
assert.deepEqual(JSON.parse(JSON.stringify(run("conversation.messages[3].challenge"))),
  { model: "claude-sonnet-5-5", agreement: "disagree", text: "I think the panel is on the right, not the left." });
assert.equal(run("conversation.messages.length"), 4);
assert.match(elements.get("#result-status").textContent, /You decide/);
const challenged = elements.get("#chat-messages").children.at(-1);
assert.equal(challenged.children.some((child) => child.textContent === "Challenge this description"), false);
run('challengeLatest()'); // Each answer can only be challenged once.
assert.equal(calls.length, 4);

// A follow-up carries the second opinion along with the answer it challenged.
run('sendMessage("Which side is it?", [])');
assert.equal(calls[4].body.messages[3].challenge.model, "claude-sonnet-5-5");
calls[4].reply("The photo shows the panel on the right side.");
await tick();

// Starting over cancels an in-flight request and clears the conversation.
run('sendMessage("What does the panel feel like?")');
elements.get("#new-observation").listeners.click();
assert.equal(calls[5].signal.aborted, true);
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

// Settings view: each control writes straight through to the persisted settings object.
elements.get("#open-settings").listeners.click();
assert.equal(elements.get("#main-view").hidden, true);
assert.equal(elements.get("#settings-view").hidden, false);
elements.get("#setting-retake-advice").checked = false;
elements.get("#setting-retake-advice").listeners.change();
assert.equal(run("settings.retakeAdvice"), false);
elements.get("#setting-obstacle-physical").checked = true;
elements.get("#setting-obstacle-physical").listeners.change();
assert.equal(run("settings.obstacles.physicalFeatures"), true);
elements.get("#setting-detail").value = "5";
elements.get("#setting-detail").listeners.input();
assert.equal(run("settings.detailLevel"), 5);
assert.equal(elements.get("#detail-value").textContent, "Very high detail");
assert.equal(localStorageStore.has("wayfinder-describe-settings"), true);
elements.get("#exit-settings").listeners.click();
assert.equal(elements.get("#settings-view").hidden, true);
assert.equal(elements.get("#main-view").hidden, false);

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

console.log("PASS: photo queueing, photo tips, challenges, settings persistence, retries, reset/cancellation, and conversation limits.");
