import { preparePhoto, validateAnswer, formatAnswer, startRequest, loadSettings, MAX_CONVERSATION_MESSAGES, MAX_IMAGES_PER_MESSAGE } from "./app_helpers.js";
import { showModel, updatePage, showStatus, showError, clearPage, renderPendingPhotos, speak, renderSettings, bindSettings, showSettingsView, showMainView, setChallengeHandler, describeChallenge } from "./app_ui.js";

// One conversation in memory. Starting over replaces this object.
let conversation;
// Photos the user has taken but not yet sent, attachable to the next message.
let pendingPhotos = [];
// Persisted across reloads via localStorage; the settings view edits this object directly.
const settings = loadSettings();

function reset() {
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

// Send the conversation (with any new text and photos) to Python, which adds
// the key, includes the current settings in the prompt, and calls the AI Sandbox.
async function sendMessage(text, images) {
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
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: activeConversation.messages, settings }),
      signal: activeConversation.request.signal,
    });
    // Read the backend response and retain the answer in our conversation.
    const data = await response.json();
    validateAnswer(response, data);
    const answer = formatAnswer(data);
    // Ignore an answer that belongs to a conversation the user has cleared.
    if (activeConversation !== conversation) {
      return;
    }
    // Push the answer (description plus any photo tip) to the conversation.
    activeConversation.messages.push({ role: "model", text: answer });
    if (activeConversation.messages.length >= MAX_CONVERSATION_MESSAGES) {
      showStatus("Start over to begin another conversation.");
    } else if (data.photoQuality === "retake") {
      showStatus("Wayfinder suggests retaking the photo. Take another, or ask a question about this one.");
    } else {
      showStatus("Take another photo, ask a follow-up, or say what you disagree with.");
    }
    speak(answer);
  } catch (error) {
    if (activeConversation === conversation) {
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

// --- Challenge ----------------------------------------------------------------
// Sends the conversation, ending with Wayfinder's latest answer, to a second AI
// in the Princeton AI Sandbox, which checks that answer against the photos.
async function challengeLatest() {
  const activeConversation = conversation;
  const latest = activeConversation.messages.at(-1);
  if (activeConversation.busy || !latest || latest.role !== "model" || latest.challenge) {
    return;
  }
  activeConversation.busy = true;
  activeConversation.request = startRequest();
  showStatus("Asking a second AI to check that description…");
  updatePage(activeConversation);
  try {
    const response = await fetch("/api/challenge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: activeConversation.messages, settings }),
      signal: activeConversation.request.signal,
    });
    const data = await response.json();
    validateAnswer(response, data);
    if (activeConversation !== conversation) {
      return;
    }
    latest.challenge = { model: data.model, agreement: data.agreement, text: data.text.trim() };
    showStatus("Second opinion received. You decide which account to trust.");
    speak(describeChallenge(latest.challenge));
  } catch (error) {
    if (activeConversation === conversation) {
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
setChallengeHandler(challengeLatest);

// --- Photo capture ---------------------------------------------------------
// Photos can be taken and attached at any point in the conversation, not just
// at the start: each Take Photo tap queues a photo; Send dispatches whatever
// text and photos are currently queued together as one message.
const imageInput = document.querySelector("#image-input");
document.querySelector("#take-photo").addEventListener("click", () => {
  if (pendingPhotos.length >= MAX_IMAGES_PER_MESSAGE) {
    showStatus(`You can attach up to ${MAX_IMAGES_PER_MESSAGE} photos to one message. Send or remove one first.`);
    return;
  }
  imageInput.click();
});
imageInput.addEventListener("change", async () => {
  const files = Array.from(imageInput.files || []).slice(0, MAX_IMAGES_PER_MESSAGE - pendingPhotos.length);
  imageInput.value = "";
  for (const file of files) {
    try {
      const prepared = await preparePhoto(file);
      pendingPhotos.push(prepared);
    } catch (error) {
      showError(error);
    }
  }
  renderPendingPhotos(pendingPhotos, removePendingPhoto);
});

// --- Chat / Speak ------------------------------------------------------------
// Types into the text field, or dictates into it using the browser's speech
// recognition when available. Either way the result lands in #chat-input, so
// the same Send button and message pipeline handles both.
const messageInput = document.querySelector("#chat-input");
const chatSpeakButton = document.querySelector("#chat-speak");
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
  });
  recognizer.addEventListener("end", () => {
    listening = false;
    chatSpeakButton.setAttribute("aria-pressed", "false");
    showStatus("Take another photo, ask a follow-up, or say what you disagree with.");
  });
  recognizer.addEventListener("error", () => {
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
  messageInput.value = "";
  pendingPhotos = [];
  renderPendingPhotos(pendingPhotos, removePendingPhoto);
  sendMessage(text, images);
});
retryControl.addEventListener("click", () => sendMessage());
document.querySelector("#new-observation").addEventListener("click", reset);

// --- Settings view ------------------------------------------------------------
// No navigation-style choice on this branch, so the app opens on the main view.
renderSettings(settings);
bindSettings(settings);
document.querySelector("#open-settings").addEventListener("click", () => showSettingsView(settings));
document.querySelector("#exit-settings").addEventListener("click", showMainView);

// Load configuration from Python; the UI helper only displays it.
async function loadModelStatus() {
  try {
    const response = await fetch("/api/status");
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
