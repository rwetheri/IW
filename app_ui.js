// Page details: students can read this after the conversation flow in app.js.
import { describeError, MAX_CONVERSATION_MESSAGES, saveSettings } from "./app_helpers.js";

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

const agreementLabels = { agree: "agrees", partly: "partly agrees", disagree: "disagrees" };

// app.js registers what the Challenge button does.
let challengeHandler = null;
export function setChallengeHandler(handler) {
  challengeHandler = handler;
}

export function describeChallenge(challenge) {
  return `Second opinion from ${challenge.model}, which ${agreementLabels[challenge.agreement] || "responds"}: ${challenge.text}`;
}

const detailLabels = { 1: "Very low detail", 2: "Low detail", 3: "Medium detail", 4: "High detail", 5: "Very high detail" };

function renderMessages(messages, busy) {
  chatContainer.replaceChildren();
  messages.forEach((message, index) => {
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
    if (message.role === "model" && message.text && "speechSynthesis" in window) {
      const speakAgain = document.createElement("button");
      speakAgain.type = "button";
      speakAgain.className = "speak-again";
      speakAgain.textContent = "Speak this again";
      speakAgain.addEventListener("click", () => speak(message.text));
      article.append(speakAgain);
    }
    if (message.role === "model" && message.challenge) {
      const section = document.createElement("section");
      section.className = `challenge ${message.challenge.agreement}`;
      const heading = document.createElement("strong");
      heading.textContent = `Second opinion: ${message.challenge.model} ${agreementLabels[message.challenge.agreement] || "responds"}`;
      const text = document.createElement("p");
      text.textContent = message.challenge.text;
      section.append(heading, text);
      article.append(section);
    }
    // Only the latest answer can be challenged, once.
    const isLatest = index === messages.length - 1;
    if (message.role === "model" && isLatest && !message.challenge && challengeHandler) {
      const challengeButton = document.createElement("button");
      challengeButton.type = "button";
      challengeButton.className = "challenge-button";
      challengeButton.textContent = "Challenge this description";
      challengeButton.disabled = Boolean(busy);
      challengeButton.addEventListener("click", () => challengeHandler());
      article.append(challengeButton);
    }
    chatContainer.append(article);
  });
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
    label.textContent = "Start the server with python3 server.py, then open http://127.0.0.1:4173.";
    return;
  }
  let keyStatus = "Server needs AI_SANDBOX_KEY in .env.";
  if (config.configured) {
    keyStatus = "API key configured.";
  }
  const challenger = config.challengerModel ? ` Challenger: ${config.challengerModel}.` : "";
  label.textContent = `Model: ${config.model}.${challenger} ${keyStatus}`;
}

export function updatePage(conversation) {
  renderMessages(conversation.messages, conversation.busy);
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
export function speak(text) {
  if (!("speechSynthesis" in window) || !speakToggle.checked) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  window.speechSynthesis.speak(utterance);
}

// --- Settings panel --------------------------------------------------------
const confidenceInput = document.querySelector("#setting-confidence");
const obstaclePhysicalInput = document.querySelector("#setting-obstacle-physical");
const obstacleDropsInput = document.querySelector("#setting-obstacle-drops");
const obstacleItemsInput = document.querySelector("#setting-obstacle-items");
const retakeAdviceInput = document.querySelector("#setting-retake-advice");
const exitSettingsButton = document.querySelector("#exit-settings");
const detailInput = document.querySelector("#setting-detail");
const detailValueLabel = document.querySelector("#detail-value");

export function renderSettings(settings) {
  confidenceInput.checked = settings.confidenceLanguage;
  obstaclePhysicalInput.checked = settings.obstacles.physicalFeatures;
  obstacleDropsInput.checked = settings.obstacles.floorDrops;
  obstacleItemsInput.checked = settings.obstacles.floorItems;
  retakeAdviceInput.checked = settings.retakeAdvice;
  detailInput.value = String(settings.detailLevel);
  detailValueLabel.textContent = detailLabels[settings.detailLevel];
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
  retakeAdviceInput.addEventListener("change", () => {
    settings.retakeAdvice = retakeAdviceInput.checked;
    saveSettings(settings);
  });
  detailInput.addEventListener("input", () => {
    settings.detailLevel = Number(detailInput.value);
    detailValueLabel.textContent = detailLabels[settings.detailLevel];
    saveSettings(settings);
  });
}

export function showSettingsView() {
  mainView.hidden = true;
  settingsView.hidden = false;
  exitSettingsButton.focus();
}

export function showMainView() {
  settingsView.hidden = true;
  mainView.hidden = false;
  document.querySelector("#open-settings").focus();
}
