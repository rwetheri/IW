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
  URL,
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
      reply(text, ok = true, verification = "off", direction = "none", suggestion = undefined) {
        resolve({ ok, json: async () => (ok ? { text, verification, direction, ...(suggestion ? { suggestion } : {}) } : { error: text }) });
      },
    }));
  },
});

// Run the real implementation files in this simulated browser context.
vm.runInContext(readFileSync("app_helpers.js", "utf8").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("haptics.js", "utf8").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("app_ui.js", "utf8").replace(/^import .*;[^\n]*\n/gm, "").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("live.js", "utf8").replace(/^import .*;[^\n]*\n/gm, "").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("quiz.js", "utf8").replace(/^import .*;[^\n]*\n/gm, "").replaceAll("export ", ""), context);
vm.runInContext(readFileSync("app.js", "utf8").replace(/^import .*;[^\n]*\n/gm, ""), context);
const run = (code) => vm.runInContext(code, context);
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

// Default settings load correctly when localStorage is empty.
assert.equal(run("settings.confidenceLanguage"), true);
assert.equal(run("settings.navigationMode"), null);
assert.equal(run("settings.detailLevel"), 3);

assert.equal(run("settings.directionStyle"), "leftRight");
assert.equal(run("settings.distanceUnit"), "feet");
assert.equal(run("settings.mobilityAid"), null);
assert.equal(run("settings.landmarks.signs"), true);

// On first run the setup quiz opens. Skipping it goes to Settings, where a
// navigation style is still required: Exit is disabled until one is picked.
assert.equal(elements.get("#quiz-view").hidden, false);
assert.equal(elements.get("#main-view").hidden, true);
assert.equal(elements.get("#settings-view").hidden, true);
assert.equal(elements.get("#quiz-question").textContent, "How do you usually get around?");
assert.equal(elements.get("#quiz-question").focused, true, "the question gets focus so screen readers read it");
assert.equal(elements.get("#quiz-progress").textContent, "Question 1 of 7");
assert.equal(elements.get("#quiz-choices").children.length, 4);
elements.get("#quiz-skip").listeners.click();
assert.equal(localStorageStore.get("wayfinder-quiz-done"), "yes", "skipping means it won't reopen by itself");
assert.equal(elements.get("#quiz-view").hidden, true);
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
assert.equal(JSON.stringify(vibrations.at(-1)), "[60]", "a queued photo gives the Got it tap");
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
assert.equal(JSON.stringify(vibrations.at(-1)), "[60]", "Send gives the Got it tap");
calls[0].reply("You're facing room 108. There's an elevator about 13 feet ahead on your right.", true, "revised", "right");
await tick();
// The second-AI note is shown with the answer but never sent back to the server.
const answerArticle = elements.get("#chat-messages").children.at(-1);
assert.equal(answerArticle.children.some((child) => child.textContent === "Corrected by a second AI before you received it."), true);
assert.equal(JSON.stringify(vibrations.at(-1)), "[60,220,60,220,60]", "a reply going right gives the Right pattern");
assert.equal(run("conversation.messages[1].direction"), "right");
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
assert.equal("direction" in calls[1].body.messages[1], false);
calls[1].reply("Quota reached", false);
await tick();
assert.equal(JSON.stringify(vibrations.at(-1)), "[400,200,400]", "an error gives the Problem pattern");
assert.equal(elements.get("#retry-button").hidden, false);
assert.equal(elements.get("#chat-error").hidden, false);

// Retry resends the same unanswered message instead of duplicating it.
elements.get("#retry-button").listeners.click();
assert.deepEqual(calls[2].body, calls[1].body);
const beforeNoDirection = vibrations.length;
calls[2].reply("It's 3 feet from you on your left.");
await tick();
assert.equal(vibrations.length, beforeNoDirection, "a reply without a direction doesn't buzz");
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

// The newer settings write straight through too.
elements.get("#setting-direction-clock").checked = true;
elements.get("#setting-direction-clock").listeners.change();
assert.equal(run("settings.directionStyle"), "clock");
elements.get("#setting-distance-unit").value = "meters";
elements.get("#setting-distance-unit").listeners.change();
assert.equal(run("settings.distanceUnit"), "meters");
elements.get("#setting-aid-cane").checked = true;
elements.get("#setting-aid-cane").listeners.change();
assert.equal(run("settings.mobilityAid"), "cane");
elements.get("#setting-usable-vision").checked = true;
elements.get("#setting-usable-vision").listeners.change();
assert.equal(run("settings.usableVision"), true);
elements.get("#setting-landmark-restrooms").checked = true;
elements.get("#setting-landmark-restrooms").listeners.change();
assert.equal(run("settings.landmarks.restrooms"), true);
assert.equal(JSON.parse(localStorageStore.get("wayfinder-settings")).landmarks.restrooms, true);
elements.get("#setting-speech-rate").value = "1.3";
elements.get("#setting-speech-rate").listeners.change();
assert.equal(localStorageStore.get("wayfinder-speech-rate"), "1.3");
assert.equal(run("speechRate()"), 1.3);
assert.equal("speechRate" in run("settings"), false, "speaking speed stays on the device");

// The quiz can be retaken from Settings. Answers are saved only at the end.
run("settings.detailLevel = 3; settings.directionStyle = 'leftRight';");
elements.get("#open-settings").listeners.click();
elements.get("#retake-quiz").listeners.click();
assert.equal(elements.get("#quiz-view").hidden, false);
const answer = (index) => elements.get("#quiz-choices").children[index].listeners.click();
assert.equal(elements.get("#quiz-back").hidden, true, "no Back on the first question");
answer(1); // guide dog
assert.equal(elements.get("#quiz-question").textContent, "How much can you see?");
elements.get("#quiz-back").listeners.click();
assert.equal(elements.get("#quiz-question").textContent, "How do you usually get around?", "Back returns to the last question");
answer(1); // guide dog
answer(1); // some usable vision
answer(1); // VoiceOver or braille
answer(1); // tell me what to do
answer(0); // just the essentials
answer(1); // clock positions
assert.equal(run("settings.detailLevel"), 3, "nothing is saved until the end");
answer(1); // steps
assert.equal(elements.get("#quiz-question").textContent, "You're set up.");
assert.match(elements.get("#quiz-hint").textContent, /guide dog/);
assert.match(elements.get("#quiz-hint").textContent, /clock positions/);
assert.match(elements.get("#quiz-hint").textContent, /braille/);
elements.get("#speak-toggle").checked = true;
answer(0); // Start using Wayfinder
assert.equal(run("settings.mobilityAid"), "guideDog");
assert.deepEqual(JSON.parse(JSON.stringify(run("settings.obstacles"))), { physicalFeatures: false, floorDrops: true, floorItems: false },
  "guide dog users don't hear about every item on the floor");
assert.equal(run("settings.usableVision"), true);
assert.equal(run("settings.navigationMode"), "device");
assert.equal(run("settings.detailLevel"), 2);
assert.equal(run("settings.directionStyle"), "clock");
assert.equal(run("settings.distanceUnit"), "steps");
assert.equal(elements.get("#speak-toggle").checked, false, "VoiceOver or braille turns off Wayfinder's own voice");
assert.equal(JSON.parse(localStorageStore.get("wayfinder-settings")).distanceUnit, "steps");
assert.equal(elements.get("#quiz-view").hidden, true);
assert.equal(elements.get("#main-view").hidden, false);
assert.equal(elements.get("#setting-direction-clock").checked, true, "Settings shows the quiz's choices");
elements.get("#speak-toggle").checked = false; // as the rest of the tests expect

// Vibration can be turned off in Settings, is remembered, and is not sent to the server.
assert.equal(elements.get("#setting-haptics").checked, true);
assert.equal(elements.get("#setting-haptics").disabled, false);
elements.get("#setting-haptics").checked = false;
elements.get("#setting-haptics").listeners.change();
assert.equal(localStorageStore.get("wayfinder-haptics"), "off");
const before = vibrations.length;
run('vibrate("left")');
assert.equal(vibrations.length, before);
assert.equal("haptics" in run("settings"), false);
elements.get("#setting-haptics").checked = true;
elements.get("#setting-haptics").listeners.change();
assert.equal(run('vibrate("done")'), true);

// On iPhone, a short buzz is one tick and a long buzz is a run of ticks.
// Left is two pairs, right is steady, and only the hazard is rapid.
assert.equal(JSON.stringify(run("tickTimes(PATTERNS.left)")), "[0,140,460,600]");
assert.equal(JSON.stringify(run("tickTimes(PATTERNS.right)")), "[0,280,560]");
assert.equal(JSON.stringify(run("tickTimes(PATTERNS.hazard)")), "[0,140,280,420,560,700,840,980]");
assert.equal(JSON.stringify(run("tickTimes(PATTERNS.problem)")), "[0,40,80,120,160,200,240,280,320,360,600,640,680,720,760,800,840,880,920,960]");
// Directions map to patterns; ahead, back and none get no buzz; stop always buzzes.
assert.equal(run('cueForDirection("left")'), "left");
assert.equal(run('cueForDirection("arrived")'), "arrived");
assert.equal(run('cueForDirection("stop")'), "hazard");
assert.equal(run('cueForDirection("ahead")'), null);
assert.equal(run('cueForDirection("none")'), null);
elements.get("#setting-direction-buzzes").checked = false;
elements.get("#setting-direction-buzzes").listeners.change();
assert.equal(localStorageStore.get("wayfinder-direction-buzzes"), "off");
assert.equal(run('cueForDirection("left")'), null);
assert.equal(run('cueForDirection("stop")'), "hazard", "hazard buzzing can't be turned off with directions");
elements.get("#setting-direction-buzzes").checked = true;
elements.get("#setting-direction-buzzes").listeners.change();
assert.equal(run('cueForDirection("left")'), "left");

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
run("stopVibration()");
liveCalls[0].reply({ kind: "say", text: "Doorway ahead on your left.", direction: "left" });
await tick();
assert.equal(JSON.stringify(vibrations.at(-1)), "[60,80,60,260,60,80,60]", "a Live update going left gives the Left pattern");
assert.equal(elements.get("#live-update").textContent, "Doorway ahead on your left.");
run("session.cancelWait()");
await tick(); await tick();
const beforeQuiet = vibrations.length;
liveCalls.at(-1).reply({ kind: "quiet", text: "", direction: "none" });
await tick();
assert.equal(vibrations.length, beforeQuiet, "a quiet frame gives no buzz");
assert.equal(elements.get("#live-update").textContent, "Doorway ahead on your left.");
// Skip the wait between frames and answer the next one with a hazard.
run("session.cancelWait()");
await tick(); await tick();
assert.equal(liveCalls.length, 3);
assert.equal(liveCalls[2].body.recent.length, 1);
assert.equal(liveCalls[2].body.recent[0].text, "Doorway ahead on your left.");
assert.equal(liveCalls[2].body.recent[0].direction, "left", "each update carries its direction");
assert.equal(typeof liveCalls[2].body.recent[0].secondsAgo, "number", "and how long ago it was said");
liveCalls[2].reply({ kind: "hazard", text: "Stop. Chair directly ahead.", direction: "stop" });
await new Promise((resolve) => setTimeout(resolve, 80));
assert.equal(JSON.stringify(vibrations.at(-1)), "[80,60,80,60,80,60,80,60,80,60,80,60,80,60,80]");
assert.equal(elements.get("#live-hazard").textContent, "Stop. Chair directly ahead.");
// A hazard's buzzes can't be cut off by anything else, but a second hazard still plays.
const afterHazard = vibrations.length;
assert.equal(run('vibrate("done")'), false);
assert.equal(run('vibrate("problem")'), false);
assert.equal(vibrations.length, afterHazard);
assert.equal(run('vibrate("hazard")'), true);
// Opening Settings stops Live mode and releases the camera.
run("stopVibration()");
elements.get("#open-settings").listeners.click();
assert.equal(JSON.stringify(vibrations.at(-1)), "[60]", "stopping Live mode yourself gives the Got it tap");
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
run("stopVibration()");
patternButtons[1].listeners.click();
assert.equal(JSON.stringify(vibrations.at(-1)), "[60,80,60,260,60,80,60]");
assert.equal(run('patternDuration("left")'), 660);
for (const old of ["tap", "listen", "liveOn", "liveOff", "success", "warning"]) {
  assert.equal(run(`vibrate("${old}")`), false, `old pattern "${old}" is gone`);
}

// Practice game: play a random pattern, pick its meaning, get right/wrong feedback.
assert.equal(elements.get("#practice-choices").hidden, true);
elements.get("#practice-play").listeners.click();
const played = run("practice.current");
assert.equal(run("MEANINGS.some(([name]) => name === practice.current)"), true);
assert.equal(JSON.stringify(vibrations.at(-1)), JSON.stringify(run(`PATTERNS["${played}"]`)));
assert.equal(elements.get("#practice-choices").hidden, false);
assert.equal(elements.get("#practice-repeat").disabled, false);
const choiceButtons = elements.get("#practice-choices").children;
const rightIndex = run(`MEANINGS.findIndex(([name]) => name === "${played}")`);
choiceButtons[rightIndex].listeners.click();
assert.match(elements.get("#practice-feedback").textContent, /^Correct, that was .*\. 1 of 1 right\.$/);
elements.get("#practice-play").listeners.click();
assert.notEqual(run("practice.current"), played, "the same pattern isn't played twice in a row");
const wrongIndex = run("MEANINGS.findIndex(([name]) => name !== practice.current)");
choiceButtons[wrongIndex].listeners.click();
assert.match(elements.get("#practice-feedback").textContent, /^Not quite: that was .*, not .*\. 1 of 2 right\.$/);
assert.equal(elements.get("#practice-repeat").disabled, true);

// A setting suggested from the chat waits for yes or no; nothing changes before that.
run('reset()');
run("settings.obstacles.floorItems = true");
run('sendMessage("Stop telling me about bags on the floor.", [])');
calls.at(-1).reply("Okay. The hallway ahead is clear.", true, "off", "none",
  { key: "obstacles.floorItems", value: false, question: "Stop describing items on the floor, like bags and furniture?" });
await tick(); await tick();
assert.equal(elements.get("#suggestion").hidden, false);
assert.equal(elements.get("#suggestion-question").textContent, "Stop describing items on the floor, like bags and furniture?");
assert.equal(run("settings.obstacles.floorItems"), true, "asked, not changed");
elements.get("#suggestion-yes").listeners.click();
assert.equal(run("settings.obstacles.floorItems"), false);
assert.equal(JSON.parse(localStorageStore.get("wayfinder-settings")).obstacles.floorItems, false);
assert.equal(elements.get("#setting-obstacle-items").checked, false, "Settings shows the change");
assert.equal(elements.get("#suggestion").hidden, true);

// Answering "no" in the chat declines it without sending anything to the AI.
run('sendMessage("Use clock positions from now on.", [])');
calls.at(-1).reply("Sure.", true, "off", "none", { key: "directionStyle", value: "clock", question: "Give directions as clock positions?" });
await tick(); await tick();
const callsBeforeNo = calls.length;
run("settings.directionStyle = 'leftRight'");
run('sendMessage("No thanks", [])');
assert.equal(calls.length, callsBeforeNo, "a plain no answers the question locally");
assert.equal(run("settings.directionStyle"), "leftRight");
assert.equal(elements.get("#suggestion").hidden, true);
// And "yes" accepts it.
run('sendMessage("Use clock positions.", [])');
calls.at(-1).reply("Sure.", true, "off", "none", { key: "directionStyle", value: "clock", question: "Give directions as clock positions?" });
await tick(); await tick();
run('sendMessage("yes", [])');
assert.equal(run("settings.directionStyle"), "clock");
// Any other message just moves on, and the question is dropped.
run('sendMessage("Too much detail, keep it short.", [])');
calls.at(-1).reply("Okay.", true, "off", "none", { key: "detailLevel", value: 2, question: "Use less detail (level 2 of 5)?" });
await tick(); await tick();
run('sendMessage("Where is the elevator?", [])');
assert.equal(elements.get("#suggestion").hidden, true);
calls.at(-1).reply("On your right.");
await tick();
run("settings.directionStyle = 'leftRight'; settings.obstacles.floorItems = true;");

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

// Outside the app, the server link setting is hidden and requests go to the same server.
assert.equal(elements.get("#server-settings").hidden, true);
assert.equal(run("isApp()"), false);
assert.deepEqual(JSON.parse(run('JSON.stringify(parseServerLink("http://192.168.1.20:4173/?code=abc123"))')),
  { base: "http://192.168.1.20:4173", code: "abc123" });
assert.equal(run('parseServerLink("http://192.168.1.20:4173/")'), null, "a link without its code is rejected");
assert.equal(run('parseServerLink("not a link")'), null);

// Inside the iPhone app, patterns play through the native Haptics plugin, each buzz at its exact length.
{
  const nativeCalls = [];
  const appContext = vm.createContext({
    setTimeout, clearTimeout, Date,
    navigator: { userAgent: "iPhone", maxTouchPoints: 5 },
    localStorage: { getItem: () => null, setItem() {} },
    window: { Capacitor: { isNativePlatform: () => true, Plugins: { Haptics: {
      vibrate: async ({ duration }) => { nativeCalls.push({ duration, at: Date.now() }); },
    } } } },
  });
  vm.runInContext(readFileSync("haptics.js", "utf8").replaceAll("export ", ""), appContext);
  assert.equal(vm.runInContext("isNativeApp() && hapticsSupported()", appContext), true);
  const started = Date.now();
  assert.equal(vm.runInContext('vibrate("left")', appContext), true);
  await new Promise((resolve) => setTimeout(resolve, 700));
  assert.deepEqual(nativeCalls.map((call) => call.duration), [60, 60, 60, 60]);
  const offsets = nativeCalls.map((call) => call.at - started);
  assert.ok(offsets[1] >= 130 && offsets[2] >= 450 && offsets[3] >= 590, `left rhythm timing: ${offsets}`);
  nativeCalls.length = 0;
  vm.runInContext('vibrate("problem")', appContext);
  await new Promise((resolve) => setTimeout(resolve, 700));
  assert.deepEqual(nativeCalls.map((call) => call.duration), [400, 400], "long buzzes play at full length");
}

console.log("PASS: setup quiz, chat-suggested settings, native app haptics, Live mode, direction buzzes, practice game, vibration feedback, photo queueing, multi-photo messages, settings persistence, retries, reset/cancellation, and conversation limits.");
