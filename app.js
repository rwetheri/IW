import { apiFetch, isApp, loadServer, preparePhoto, validateAnswer, startRequest, loadSettings, saveSettings, MAX_CONVERSATION_MESSAGES, MAX_IMAGES_PER_MESSAGE } from "./app_helpers.js";
import { showModel, updatePage, showStatus, showError, clearPage, renderPendingPhotos, speak, unlockSpeech, renderSettings, bindSettings, showSettingsView, showMainView, openAbout, showIntroOnce, cueThenSpeak } from "./app_ui.js";
import { startQuiz, quizDone } from "./quiz.js";
import { vibrate } from "./haptics.js";
import { startLive, stopLive, isLive, initLiveSettings } from "./live.js";

// One conversation in memory. Starting over replaces this object.
let conversation;
// Photos the user has taken but not yet sent, attachable to the next message.
let pendingPhotos = [];
// Persisted across reloads via localStorage; the settings view edits this object directly.
const settings = loadSettings();

function reset() {
  stopLive();
  clearSuggestion();
  if (conversation && conversation.request) {
    conversation.request.cancel();
  }
  conversation = { messages: [], busy: false };
  pendingPhotos = [];
  renderPendingPhotos(pendingPhotos, removePendingPhoto);
  clearPage();
  updatePage(conversation);
}

function removePendingPhoto(index) {
  pendingPhotos.splice(index, 1);
  renderPendingPhotos(pendingPhotos, removePendingPhoto);
}

// --- Settings suggested from the chat ------------------------------------------
// When the user says something like "stop telling me about chairs", the server
// returns a suggestion with a yes-or-no question. Nothing changes until the user
// says yes, by button or by answering "yes" in the chat.
const suggestionBox = document.querySelector("#suggestion");
const suggestionQuestion = document.querySelector("#suggestion-question");
let pendingSuggestion = null;

function showSuggestion(suggestion) {
  pendingSuggestion = suggestion;
  suggestionQuestion.textContent = suggestion.question;
  suggestionBox.hidden = false;
}

function clearSuggestion() {
  pendingSuggestion = null;
  suggestionBox.hidden = true;
  suggestionQuestion.textContent = "";
}

function setByPath(target, key, value) {
  const [group, name] = key.split(".");
  if (name) {
    target[group] = { ...target[group], [name]: value };
  } else {
    target[key] = value;
  }
}

function answerSuggestion(accepted) {
  if (!pendingSuggestion) return;
  const suggestion = pendingSuggestion;
  clearSuggestion();
  if (accepted) {
    setByPath(settings, suggestion.key, suggestion.value);
    saveSettings(settings);
    renderSettings(settings);
    vibrate("done");
    showStatus("Setting changed. You can change it back in Settings.");
    speak("Done. You can change it back in Settings.");
  } else {
    showStatus("No change.");
    speak("Okay, no change.");
  }
  document.querySelector("#chat-input").focus();
}

document.querySelector("#suggestion-yes").addEventListener("click", () => { unlockSpeech(); answerSuggestion(true); });
document.querySelector("#suggestion-no").addEventListener("click", () => { unlockSpeech(); answerSuggestion(false); });

const YES = /^(yes|yeah|yep|yup|sure|ok|okay|please do|do it|go ahead)\b[.!]*$/i;
const NO = /^(no|nope|nah|no thanks|no thank you|don't|do not|leave it)\b[.!]*$/i;

// Send the conversation (with any new text and photos) to Python, which adds
// the key, includes the current settings in the prompt, and calls Gemini.
async function sendMessage(text, images) {
  // A plain "yes" or "no" right after a suggestion answers it instead of going to the AI.
  if (pendingSuggestion && text !== undefined && !(images && images.length)) {
    const reply = (text || "").trim();
    if (YES.test(reply) || NO.test(reply)) {
      answerSuggestion(YES.test(reply));
      return;
    }
  }
  if (text !== undefined || images !== undefined) clearSuggestion();
  const activeConversation = conversation;
  const requestInProgress = activeConversation.busy;
  const conversationIsFull = activeConversation.messages.length >= MAX_CONVERSATION_MESSAGES;
  if (requestInProgress || conversationIsFull) {
    return;
  }

  // Retry calls this without arguments, so the unanswered message is not added twice.
  if (text !== undefined || images !== undefined) {
    const trimmedText = (text || "").trim();
    const messageImages = images || [];
    const lastMessage = activeConversation.messages.at(-1);
    const waitingForAnswer = lastMessage && lastMessage.role === "user";
    if ((!trimmedText && messageImages.length === 0) || waitingForAnswer) {
      return;
    }
    activeConversation.messages.push({ role: "user", text: trimmedText, images: messageImages });
  }
  const lastMessage = activeConversation.messages.at(-1);
  if (!lastMessage || lastMessage.role !== "user") {
    return;
  }

  activeConversation.busy = true;
  activeConversation.request = startRequest();
  showStatus("Asking Wayfinder…");
  updatePage(activeConversation);
  try {
    // Send the request to the Python backend.
    const response = await apiFetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // Send only what the server needs; the second-check note stays in the browser.
      body: JSON.stringify({
        messages: activeConversation.messages.map(({ role, text, images }) => (images ? { role, text, images } : { role, text })),
        settings,
      }),
      signal: activeConversation.request.signal,
    });
    // Read the backend response and retain the answer in our conversation.
    const data = await response.json();
    validateAnswer(response, data);
    const answer = data.text;
    // Ignore an answer that belongs to a conversation the user has cleared.
    if (activeConversation !== conversation) {
      return;
    }
    // Push the answer to the conversation.
    activeConversation.messages.push({ role: "model", text: answer, verification: data.verification, direction: data.direction });
    // After a reply, say nothing more: the reply itself is what the user needs.
    // (Repeating "take a photo or ask a follow-up" after every answer adds noise.)
    if (activeConversation.messages.length >= MAX_CONVERSATION_MESSAGES) {
      showStatus("Start over to begin another conversation.");
    } else {
      showStatus("");
    }
    // Direction buzz first (left, right, arrived, or stop), then the words.
    // Replies without a direction get no buzz: the speech is the signal.
    // A suggested setting is asked right after the reply, in the same breath.
    if (data.suggestion && data.suggestion.question) {
      showSuggestion(data.suggestion);
      cueThenSpeak(`${answer} ${data.suggestion.question}`, data.direction);
    } else {
      cueThenSpeak(answer, data.direction);
    }
  } catch (error) {
    if (activeConversation === conversation) {
      vibrate("problem");
      showError(error);
    }
  } finally {
    activeConversation.request.finish();
    activeConversation.busy = false;
    if (activeConversation === conversation) {
      updatePage(activeConversation);
    }
  }
}

// --- Photo capture ---------------------------------------------------------
// Photos can be taken and attached at any point in the conversation, not just
// at the start: each Take Photo tap queues a photo; Send dispatches whatever
// text and photos are currently queued together as one message.
const imageInput = document.querySelector("#image-input");
document.querySelector("#take-photo").addEventListener("click", () => {
  // The phone's camera can't be used by Live mode and the photo camera at once.
  stopLive();
  if (pendingPhotos.length >= MAX_IMAGES_PER_MESSAGE) {
    vibrate("problem");
    showStatus(`You can attach up to ${MAX_IMAGES_PER_MESSAGE} photos to one message. Send or remove one first.`);
    return;
  }
  imageInput.click();
});
imageInput.addEventListener("change", async () => {
  const files = Array.from(imageInput.files || []).slice(0, MAX_IMAGES_PER_MESSAGE - pendingPhotos.length);
  imageInput.value = "";
  let added = 0;
  for (const file of files) {
    try {
      const prepared = await preparePhoto(file);
      pendingPhotos.push(prepared);
      added += 1;
    } catch (error) {
      vibrate("problem");
      showError(error);
    }
  }
  if (added > 0) {
    vibrate("done");
    showStatus(`${pendingPhotos.length} photo${pendingPhotos.length === 1 ? "" : "s"} ready to send.`);
  }
  renderPendingPhotos(pendingPhotos, removePendingPhoto);
});

// --- Chat / Speak ------------------------------------------------------------
// Types into the text field, or dictates into it using the browser's speech
// recognition when available. Either way the result lands in #chat-input, so
// the same Send button and message pipeline handles both.
const messageInput = document.querySelector("#chat-input");
const chatSpeakButton = document.querySelector("#chat-speak");
// The message box starts one line tall and grows with what's typed or dictated.
function fitMessageInput() {
  if (!messageInput.style) return;
  messageInput.style.height = "auto";
  messageInput.style.height = `${Math.min(messageInput.scrollHeight + 4, 200)}px`;
}
messageInput.addEventListener("input", fitMessageInput);
const SpeechRecognitionClass = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognizer = null;
let listening = false;

if (SpeechRecognitionClass) {
  recognizer = new SpeechRecognitionClass();
  recognizer.continuous = false;
  recognizer.interimResults = false;
  recognizer.addEventListener("result", (event) => {
    const transcript = Array.from(event.results).map((result) => result[0].transcript).join(" ");
    messageInput.value = messageInput.value ? `${messageInput.value} ${transcript}` : transcript;
    fitMessageInput();
  });
  recognizer.addEventListener("end", () => {
    listening = false;
    chatSpeakButton.setAttribute("aria-pressed", "false");
    showStatus("");
  });
  recognizer.addEventListener("error", () => {
    vibrate("problem");
    listening = false;
    chatSpeakButton.setAttribute("aria-pressed", "false");
  });
}

chatSpeakButton.addEventListener("click", () => {
  if (!recognizer) {
    // No speech recognition in this browser: fall back to just focusing the field.
    messageInput.focus();
    return;
  }
  vibrate("done");
  if (listening) {
    recognizer.stop();
    return;
  }
  listening = true;
  chatSpeakButton.setAttribute("aria-pressed", "true");
  showStatus("Listening…");
  recognizer.start();
});

// --- Core actions ------------------------------------------------------------
const chatForm = document.querySelector("#chat-form");
const retryControl = document.querySelector("#retry-button");

chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = messageInput.value;
  const images = pendingPhotos.map((entry) => entry.photo);
  if (text.trim() || images.length) {
    vibrate("done");
  }
  // iPhones only allow speech after a tap; this tap lets the reply be spoken later.
  unlockSpeech();
  messageInput.value = "";
  fitMessageInput();
  pendingPhotos = [];
  renderPendingPhotos(pendingPhotos, removePendingPhoto);
  sendMessage(text, images);
});
// --- Live mode ----------------------------------------------------------------
// The goal Live mode works toward: whatever is typed now, or the user's latest message.
function currentGoal() {
  const typed = messageInput.value.trim();
  if (typed) return typed;
  const lastUserText = conversation.messages.filter((message) => message.role === "user" && message.text).at(-1);
  return lastUserText ? lastUserText.text : "";
}
initLiveSettings();
document.querySelector("#live-button").addEventListener("click", () => {
  unlockSpeech();
  if (isLive()) {
    stopLive();
  } else {
    startLive(() => settings, currentGoal);
  }
});

retryControl.addEventListener("click", () => {
  vibrate("done");
  unlockSpeech();
  sendMessage();
});
document.querySelector("#new-observation").addEventListener("click", reset);

// --- Settings view ------------------------------------------------------------
// A navigation style is required up front: on first run (or if storage was
// cleared) the app opens straight into Settings and the Exit button stays
// disabled — see updateNavigationGate() in app_ui.js — until one is picked.
renderSettings(settings);
bindSettings(settings);
document.querySelector("#open-settings").addEventListener("click", () => {
  stopLive();
  showSettingsView(settings);
});
document.querySelector("#exit-settings").addEventListener("click", () => {
  showMainView();
  showIntroOnce();
});
document.querySelector("#open-about").addEventListener("click", openAbout);
// The setup quiz chooses settings in a few questions. It opens by itself the first
// time (unless the iPhone app still needs its server link), and from Settings after that.
function afterQuiz({ openSettings }) {
  renderSettings(settings);
  if (openSettings || !settings.navigationMode) {
    showSettingsView(settings);
  } else {
    showMainView();
    showIntroOnce();
  }
}
document.querySelector("#retake-quiz").addEventListener("click", () => startQuiz(settings, afterQuiz));
if (isApp() && !loadServer()) {
  showSettingsView(settings);
} else if (!settings.navigationMode && !quizDone()) {
  startQuiz(settings, afterQuiz);
} else if (!settings.navigationMode) {
  showSettingsView(settings);
} else {
  showIntroOnce();
}

// Load configuration from Python; the UI helper only displays it.
async function loadModelStatus() {
  try {
    const response = await apiFetch("/api/status");
    if (!response.ok) {
      throw new Error("Server unavailable");
    }
    const config = await response.json();
    showModel(config);
  } catch {
    showModel(null);
  }
}

reset();
loadModelStatus();
