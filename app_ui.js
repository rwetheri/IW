// Page details: students can read this after the conversation flow in app.js.
import { describeError, MAX_CONVERSATION_MESSAGES, saveSettings, isApp, loadServer, saveServer, parseServerLink, apiFetch } from "./app_helpers.js";
import { hapticsSupported, hapticsEnabled, setHapticsEnabled, vibrate, MEANINGS, patternDuration, cueForDirection, directionBuzzesEnabled, setDirectionBuzzesEnabled, stopVibration } from "./haptics.js";

// 1. Find the HTML elements we will update.
const mainView = document.querySelector("#main-view");
const settingsView = document.querySelector("#settings-view");
const questionInput = document.querySelector("#chat-input");
const sendButton = document.querySelector("#send-button");
const retryButton = document.querySelector("#retry-button");
const statusLabel = document.querySelector("#result-status");
const errorMessage = document.querySelector("#chat-error");
const chatContainer = document.querySelector("#chat-messages");
const pendingPhotosContainer = document.querySelector("#pending-photos");
const speakToggle = document.querySelector("#speak-toggle");

// Shown under an answer to say whether a second AI model checked it.
// "Approved" shows nothing: the user only needs to know when something changed.
// The note is visible, and reachable by swiping, but not announced automatically.
const verificationNotes = {
  revised: "Corrected by a second AI before you received it.",
  unavailable: "Not double-checked: the second AI was unavailable.",
};

const detailLabels = { 1: "Very low detail", 2: "Low detail", 3: "Medium detail", 4: "High detail", 5: "Very high detail" };

// Only new messages are added to the page. Rebuilding the whole conversation on
// every update made screen readers re-read earlier replies, which is exactly the
// kind of repetition that overloads someone listening while walking.
let renderedMessages = [];

function renderMessages(messages) {
  const continuesPage = renderedMessages.length <= messages.length
    && renderedMessages.every((message, index) => message === messages[index]);
  if (!continuesPage) {
    chatContainer.replaceChildren();
    renderedMessages = [];
  }
  for (const message of messages.slice(renderedMessages.length)) {
    chatContainer.append(renderMessage(message));
  }
  renderedMessages = messages.slice();
}

function renderMessage(message) {
  const article = document.createElement("article");
  article.className = message.role;
  const name = document.createElement("strong");
  name.textContent = message.role === "user" ? "You" : "Wayfinder";
  article.append(name);
  if (message.images && message.images.length) {
    const photoRow = document.createElement("div");
    photoRow.className = "message-photos";
    for (const image of message.images) {
      const img = document.createElement("img");
      img.src = `data:${image.mimeType};base64,${image.data}`;
      img.alt = "Photo sent in this message";
      photoRow.append(img);
    }
    article.append(photoRow);
  }
  if (message.text) {
    const text = document.createElement("p");
    text.textContent = message.text; // Display model text without treating it as HTML.
    article.append(text);
  }
  if (message.role === "model" && verificationNotes[message.verification]) {
    const note = document.createElement("p");
    note.className = "verification";
    note.setAttribute("aria-live", "off");
    note.textContent = verificationNotes[message.verification];
    article.append(note);
  }
  if (message.role === "model" && message.text && "speechSynthesis" in window) {
    const speakAgain = document.createElement("button");
    speakAgain.type = "button";
    speakAgain.className = "speak-again";
    speakAgain.textContent = "Speak this again";
    // Replays the direction buzz too: on iPhone a buzz right after a tap always plays,
    // so this is the dependable way to feel a reply's direction.
    speakAgain.addEventListener("click", () => cueThenSpeak(message.text, message.direction));
    article.append(speakAgain);
  }
  return article;
}

export function renderPendingPhotos(pendingPhotos, onRemove) {
  pendingPhotosContainer.replaceChildren();
  pendingPhotosContainer.hidden = pendingPhotos.length === 0;
  pendingPhotos.forEach((photo, index) => {
    const wrapper = document.createElement("div");
    wrapper.className = "pending-photo";
    const img = document.createElement("img");
    img.src = photo.previewUrl;
    img.alt = `Photo ${index + 1} ready to send`;
    const removeButton = document.createElement("button");
    removeButton.type = "button";
    removeButton.textContent = "×";
    removeButton.setAttribute("aria-label", `Remove photo ${index + 1}`);
    removeButton.addEventListener("click", () => onRemove(index));
    wrapper.append(img, removeButton);
    pendingPhotosContainer.append(wrapper);
  });
}

export function showModel(config) {
  const label = document.querySelector("#model-status");
  if (!config) {
    label.textContent = "Cannot reach the Wayfinder server. Make sure python3 server.py is running and this page's address matches the one it printed.";
    // The About popup is usually closed, so problems are also shown on the main screen.
    showError(new Error(label.textContent));
    return;
  }
  let keyStatus = "Server needs AI_SANDBOX_KEY in .env.";
  if (config.configured) {
    keyStatus = "API key configured.";
  } else {
    showError(new Error("The server needs AI_SANDBOX_KEY in .env before Wayfinder can answer."));
  }
  const checkStatus = config.verifierModel ? ` Answers are double-checked by ${config.verifierModel}.` : "";
  label.textContent = `Model: ${config.model}. ${keyStatus}${checkStatus}`;
}

export function updatePage(conversation) {
  renderMessages(conversation.messages);
  if (conversation.busy) {
    statusLabel.scrollIntoView({ block: "nearest" });
  }
  const lastMessage = conversation.messages.at(-1);
  const waitingForAnswer = Boolean(lastMessage && lastMessage.role === "user");
  const conversationIsFull = conversation.messages.length >= MAX_CONVERSATION_MESSAGES;
  const canSend = !conversation.busy && !waitingForAnswer && !conversationIsFull;
  sendButton.disabled = !canSend;
  retryButton.hidden = !waitingForAnswer || conversation.busy;
}

export function showStatus(text) {
  statusLabel.textContent = text;
  errorMessage.hidden = true;
}

export function showError(error) {
  statusLabel.textContent = "Could not complete the request.";
  errorMessage.textContent = describeError(error);
  errorMessage.hidden = false;
}

export function clearPage() {
  questionInput.value = "";
  showStatus("Take a photo of your surroundings, or type a question, to begin.");
}

// --- Speech output -------------------------------------------------------
// Beyond a screen reader's own reading of the page (which works automatically
// because messages are in a role="log" aria-live region), Wayfinder can also
// speak replies directly, for users who aren't running separate screen-reader
// software. This is a plain convenience: it never blocks or replaces the text.
// iPhones block speech that isn't started by a tap. Speaking an empty utterance
// during a tap (Send or Retry) unlocks speech, so the reply that arrives
// seconds later can be read aloud.
let speechUnlocked = false;
export function unlockSpeech() {
  if (speechUnlocked || !("speechSynthesis" in window) || !speakToggle.checked) return;
  speechUnlocked = true;
  const primer = new SpeechSynthesisUtterance("");
  primer.volume = 0;
  window.speechSynthesis.speak(primer);
}

// When Wayfinder speaks replies itself, the conversation log stops announcing
// them too, so a screen-reader user doesn't hear every reply twice at once.
// The text is still there to read by swiping.
export function isSpeakingAloud() {
  return "speechSynthesis" in window && Boolean(window.speechSynthesis) && speakToggle.checked;
}

// Live mode's update and hazard areas follow the same rule as the conversation log.
const liveUpdateRegion = document.querySelector("#live-update");
const liveHazardRegion = document.querySelector("#live-hazard");

function syncLiveRegion() {
  const speaking = isSpeakingAloud();
  chatContainer.setAttribute("aria-live", speaking ? "off" : "polite");
  liveUpdateRegion.setAttribute("aria-live", speaking ? "off" : "polite");
  liveHazardRegion.setAttribute("aria-live", speaking ? "off" : "assertive");
}
speakToggle.addEventListener("change", syncLiveRegion);
syncLiveRegion();

// Play the reply's direction buzz (if any), then speak it, so the buzz says
// which way before the words explain. A hazard is spoken at once with its buzz.
export function cueThenSpeak(text, direction) {
  const cue = cueForDirection(direction);
  if (cue) vibrate(cue);
  speak(text, cue && cue !== "hazard" ? patternDuration(cue) : 0);
  return cue;
}

// delayMs lets the vibration finish first, so the buzz announces what kind of
// message is coming and the words follow it rather than overlapping.
let pendingSpeech = null;
export function speak(text, delayMs = 0) {
  if (!("speechSynthesis" in window) || !speakToggle.checked) return;
  clearTimeout(pendingSpeech);
  window.speechSynthesis.cancel();
  const say = () => {
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = speechRate();
    window.speechSynthesis.speak(utterance);
  };
  if (delayMs > 0) {
    pendingSpeech = setTimeout(say, delayMs);
  } else {
    say();
  }
}

// Speaking speed is a device preference, like vibration, so it's stored on its own.
const SPEECH_RATE_KEY = "wayfinder-speech-rate";
const SPEECH_RATES = ["0.8", "1", "1.3", "1.6"];
function speechRate() {
  try {
    const stored = localStorage.getItem(SPEECH_RATE_KEY);
    return SPEECH_RATES.includes(stored) ? Number(stored) : 1;
  } catch {
    return 1;
  }
}

// The quiz can turn Wayfinder's own voice on or off (off for braille-display users).
export function setSpeakAloud(on) {
  speakToggle.checked = Boolean(on);
  syncLiveRegion();
}

// --- Settings panel --------------------------------------------------------
const confidenceInput = document.querySelector("#setting-confidence");
const directionLeftRightInput = document.querySelector("#setting-direction-leftright");
const directionClockInput = document.querySelector("#setting-direction-clock");
const distanceUnitInput = document.querySelector("#setting-distance-unit");
const MOBILITY_AIDS = ["cane", "guideDog", "sightedGuide", "none"];
const aidInputs = Object.fromEntries(MOBILITY_AIDS.map((aid) => [aid, document.querySelector(`#setting-aid-${aid}`)]));
const usableVisionInput = document.querySelector("#setting-usable-vision");
const LANDMARK_KEYS = ["elevators", "stairs", "restrooms", "exits", "signs"];
const landmarkInputs = Object.fromEntries(LANDMARK_KEYS.map((key) => [key, document.querySelector(`#setting-landmark-${key}`)]));
const speechRateInput = document.querySelector("#setting-speech-rate");
const quizView = document.querySelector("#quiz-view");
const obstaclePhysicalInput = document.querySelector("#setting-obstacle-physical");
const obstacleDropsInput = document.querySelector("#setting-obstacle-drops");
const obstacleItemsInput = document.querySelector("#setting-obstacle-items");
const navUserInput = document.querySelector("#setting-nav-user");
const navDeviceInput = document.querySelector("#setting-nav-device");
const navRequiredNotice = document.querySelector("#nav-mode-required");
const exitSettingsButton = document.querySelector("#exit-settings");
const detailInput = document.querySelector("#setting-detail");
const detailValueLabel = document.querySelector("#detail-value");
const hapticsInput = document.querySelector("#setting-haptics");
const hapticsNote = document.querySelector("#haptics-unsupported");
const directionBuzzInput = document.querySelector("#setting-direction-buzzes");

// A navigation style is required before the user can leave Settings the first
// time; this just reflects that requirement in the two elements that show it.
function updateNavigationGate(settings) {
  const chosen = Boolean(settings.navigationMode);
  // In the app, the server link is required too.
  exitSettingsButton.disabled = !chosen || (isApp() && !loadServer());
  navRequiredNotice.hidden = chosen;
}

// --- Server link (iPhone app only) ----------------------------------------------
const serverSettings = document.querySelector("#server-settings");
const serverLinkInput = document.querySelector("#server-link");
const serverStatus = document.querySelector("#server-status");

function describeSavedServer() {
  const server = loadServer();
  return server ? `Using ${server.base}.` : "Add the server link to continue.";
}

export async function saveServerLink(settings) {
  const server = parseServerLink(serverLinkInput.value);
  if (!server) {
    vibrate("problem");
    serverStatus.textContent = "That link needs to start with http:// and include ?code= followed by the code.";
    return false;
  }
  saveServer(server);
  updateNavigationGate(settings);
  serverStatus.textContent = "Saved. Checking the connection…";
  try {
    const response = await apiFetch("/api/status");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    showModel(await response.json());
    errorMessage.hidden = true;
    vibrate("done");
    serverStatus.textContent = `Connected to ${server.base}.`;
    return true;
  } catch (error) {
    vibrate("problem");
    serverStatus.textContent = error.message === "HTTP 403"
      ? "Saved, but the server didn't accept the code. Copy the link again from the terminal."
      : "Saved, but the server couldn't be reached. Check it's running with --phone --no-https and the phone is on the same Wi-Fi.";
    return false;
  }
}

// "Feel each pattern" buttons in Settings, so users can learn the vocabulary
// before they need it. Built from MEANINGS so the list and the app never disagree.
const patternList = document.querySelector("#pattern-list");
function renderPatternList() {
  patternList.replaceChildren();
  for (const [name, label, meaning] of MEANINGS) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pattern-button";
    const title = document.createElement("strong");
    title.textContent = label;
    const description = document.createElement("span");
    description.textContent = meaning;
    button.append(title, description);
    button.addEventListener("click", () => vibrate(name));
    patternList.append(button);
  }
}
renderPatternList();

// --- Practice game --------------------------------------------------------------
// Research on learning vibration patterns found that practice with right/wrong
// feedback was the biggest help, especially for visually impaired users. Each
// round plays a random pattern (right after a tap, so it plays on iPhone too)
// and the user picks its meaning.
const practicePlay = document.querySelector("#practice-play");
const practiceRepeat = document.querySelector("#practice-repeat");
const practiceChoices = document.querySelector("#practice-choices");
const practiceFeedback = document.querySelector("#practice-feedback");
const practice = { current: null, last: null, right: 0, total: 0 };

function playPracticePattern() {
  stopVibration();
  vibrate(practice.current);
}

function choosePractice(name) {
  if (!practice.current) {
    practiceFeedback.textContent = "Tap Play a pattern first.";
    return;
  }
  const label = (key) => MEANINGS.find(([n]) => n === key)[1];
  practice.total += 1;
  if (name === practice.current) {
    practice.right += 1;
    practiceFeedback.textContent = `Correct, that was ${label(name)}. ${practice.right} of ${practice.total} right.`;
  } else {
    practiceFeedback.textContent = `Not quite: that was ${label(practice.current)}, not ${label(name)}. ${practice.right} of ${practice.total} right.`;
  }
  practice.current = null;
  practiceRepeat.disabled = true;
}

function renderPracticeChoices() {
  practiceChoices.replaceChildren();
  for (const [name, label] of MEANINGS) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "practice-choice";
    button.textContent = label;
    button.addEventListener("click", () => choosePractice(name));
    practiceChoices.append(button);
  }
}
renderPracticeChoices();

practicePlay.addEventListener("click", () => {
  const options = MEANINGS.map(([name]) => name).filter((name) => name !== practice.last);
  practice.current = options[Math.floor(Math.random() * options.length)];
  practice.last = practice.current;
  practiceChoices.hidden = false;
  practiceRepeat.disabled = false;
  practiceFeedback.textContent = "What did that mean? Choose below.";
  playPracticePattern();
});
practiceRepeat.addEventListener("click", () => {
  if (practice.current) playPracticePattern();
});

export function renderSettings(settings) {
  serverSettings.hidden = !isApp();
  if (isApp()) {
    const server = loadServer();
    serverLinkInput.value = server ? `${server.base}/?code=${server.code}` : "";
    serverStatus.textContent = describeSavedServer();
  }
  confidenceInput.checked = settings.confidenceLanguage;
  obstaclePhysicalInput.checked = settings.obstacles.physicalFeatures;
  obstacleDropsInput.checked = settings.obstacles.floorDrops;
  obstacleItemsInput.checked = settings.obstacles.floorItems;
  navUserInput.checked = settings.navigationMode === "user";
  navDeviceInput.checked = settings.navigationMode === "device";
  detailInput.value = String(settings.detailLevel);
  detailValueLabel.textContent = detailLabels[settings.detailLevel];
  directionLeftRightInput.checked = settings.directionStyle !== "clock";
  directionClockInput.checked = settings.directionStyle === "clock";
  distanceUnitInput.value = settings.distanceUnit;
  for (const aid of MOBILITY_AIDS) aidInputs[aid].checked = settings.mobilityAid === aid;
  usableVisionInput.checked = settings.usableVision;
  for (const key of LANDMARK_KEYS) landmarkInputs[key].checked = Boolean(settings.landmarks[key]);
  speechRateInput.value = String(speechRate());
  hapticsInput.checked = hapticsEnabled();
  hapticsInput.disabled = !hapticsSupported();
  hapticsNote.hidden = hapticsSupported();
  directionBuzzInput.checked = directionBuzzesEnabled();
  directionBuzzInput.disabled = !hapticsSupported();
  practicePlay.disabled = !hapticsSupported();
  updateNavigationGate(settings);
}

// Wires the settings form to a live settings object, persisting on every change.
export function bindSettings(settings) {
  confidenceInput.addEventListener("change", () => {
    settings.confidenceLanguage = confidenceInput.checked;
    saveSettings(settings);
  });
  obstaclePhysicalInput.addEventListener("change", () => {
    settings.obstacles.physicalFeatures = obstaclePhysicalInput.checked;
    saveSettings(settings);
  });
  obstacleDropsInput.addEventListener("change", () => {
    settings.obstacles.floorDrops = obstacleDropsInput.checked;
    saveSettings(settings);
  });
  obstacleItemsInput.addEventListener("change", () => {
    settings.obstacles.floorItems = obstacleItemsInput.checked;
    saveSettings(settings);
  });
  // Radio inputs share one name, so the browser already enforces that only
  // one of user-directed / device-directed navigation can be selected.
  navUserInput.addEventListener("change", () => {
    if (navUserInput.checked) {
      settings.navigationMode = "user";
      saveSettings(settings);
      updateNavigationGate(settings);
    }
  });
  navDeviceInput.addEventListener("change", () => {
    if (navDeviceInput.checked) {
      settings.navigationMode = "device";
      saveSettings(settings);
      updateNavigationGate(settings);
    }
  });
  // Vibration is a device preference, stored on its own rather than sent to the server.
  document.querySelector("#save-server").addEventListener("click", () => saveServerLink(settings));
  directionBuzzInput.addEventListener("change", () => {
    setDirectionBuzzesEnabled(directionBuzzInput.checked);
  });
  hapticsInput.addEventListener("change", () => {
    setHapticsEnabled(hapticsInput.checked);
    vibrate("done"); // lets the user feel the setting take effect
  });
  directionLeftRightInput.addEventListener("change", () => {
    if (directionLeftRightInput.checked) { settings.directionStyle = "leftRight"; saveSettings(settings); }
  });
  directionClockInput.addEventListener("change", () => {
    if (directionClockInput.checked) { settings.directionStyle = "clock"; saveSettings(settings); }
  });
  distanceUnitInput.addEventListener("change", () => {
    settings.distanceUnit = distanceUnitInput.value;
    saveSettings(settings);
  });
  for (const aid of MOBILITY_AIDS) {
    aidInputs[aid].addEventListener("change", () => {
      if (aidInputs[aid].checked) { settings.mobilityAid = aid; saveSettings(settings); }
    });
  }
  usableVisionInput.addEventListener("change", () => {
    settings.usableVision = usableVisionInput.checked;
    saveSettings(settings);
  });
  for (const key of LANDMARK_KEYS) {
    landmarkInputs[key].addEventListener("change", () => {
      settings.landmarks[key] = landmarkInputs[key].checked;
      saveSettings(settings);
    });
  }
  speechRateInput.addEventListener("change", () => {
    try {
      localStorage.setItem(SPEECH_RATE_KEY, speechRateInput.value);
    } catch {
      // Storage unavailable: the choice lasts for this visit.
    }
    speak("This is how fast Wayfinder will speak.");
  });
  detailInput.addEventListener("input", () => {
    settings.detailLevel = Number(detailInput.value);
    detailValueLabel.textContent = detailLabels[settings.detailLevel];
    saveSettings(settings);
  });
}

export function showSettingsView(settings) {
  mainView.hidden = true;
  quizView.hidden = true;
  settingsView.hidden = false;
  if (isApp() && !loadServer()) {
    serverLinkInput.focus();
  } else if (settings && !settings.navigationMode) {
    navUserInput.focus();
  } else {
    exitSettingsButton.focus();
  }
}

// --- About popup ---------------------------------------------------------------
// The model and data information lives in a popup instead of on the main screen,
// so screen-reader users reach Take Photo without hearing three paragraphs first.
// It opens by itself once, on the first visit, and from the About button after that.
const aboutDialog = document.querySelector("#about-dialog");
const INTRO_STORAGE_KEY = "wayfinder-intro-seen";

export function openAbout() {
  if (aboutDialog.open) return;
  if (typeof aboutDialog.showModal === "function") {
    aboutDialog.showModal(); // moves focus into the popup and blocks the page behind it
  } else {
    aboutDialog.open = true;
  }
}

export function showIntroOnce() {
  try {
    if (localStorage.getItem(INTRO_STORAGE_KEY)) return;
    localStorage.setItem(INTRO_STORAGE_KEY, "yes");
  } catch {
    // Storage unavailable: show it this time anyway.
  }
  openAbout();
}

export function showQuizView() {
  mainView.hidden = true;
  settingsView.hidden = true;
  quizView.hidden = false;
}

export function showMainView() {
  settingsView.hidden = true;
  quizView.hidden = true;
  mainView.hidden = false;
  document.querySelector("#open-settings").focus();
}
