// Setup quiz: a few questions, one per screen, that choose Wayfinder's settings.
// Each screen has one heading (the question) and large buttons (the answers), so it
// works with VoiceOver, Switch Control, or a braille display. Answers are kept in a
// draft and saved only at the end, so going Back or skipping never half-changes
// the settings. The quiz can be retaken from Settings at any time.
import { saveSettings } from "./app_helpers.js";
import { speak, unlockSpeech, setSpeakAloud, showQuizView, isSpeakingAloud } from "./app_ui.js";
import { vibrate } from "./haptics.js";

const QUIZ_DONE_KEY = "wayfinder-quiz-done";

const allObstacles = { physicalFeatures: true, floorDrops: true, floorItems: true };

export const QUESTIONS = [
  {
    question: "How do you usually get around?",
    hint: "This changes which obstacles Wayfinder mentions.",
    choices: [
      // A cane finds the floor ahead; walls and doorways help with trailing and finding turns.
      { label: "White cane", apply: (d) => { d.mobilityAid = "cane"; d.obstacles = { ...allObstacles }; } },
      // A guide dog steers around obstacles, so floor items are left out; drops still matter.
      { label: "Guide dog", apply: (d) => { d.mobilityAid = "guideDog"; d.obstacles = { physicalFeatures: false, floorDrops: true, floorItems: false }; } },
      { label: "Sighted guide", apply: (d) => { d.mobilityAid = "sightedGuide"; d.obstacles = { physicalFeatures: false, floorDrops: true, floorItems: true }; } },
      { label: "None of these", apply: (d) => { d.mobilityAid = "none"; d.obstacles = { ...allObstacles }; } },
    ],
  },
  {
    question: "How much can you see?",
    hint: "With some usable vision, Wayfinder also mentions colors, contrast, and lighting.",
    choices: [
      { label: "No usable vision", apply: (d) => { d.usableVision = false; } },
      { label: "Some usable vision", apply: (d) => { d.usableVision = true; } },
    ],
  },
  {
    question: "How do you want to hear Wayfinder?",
    hint: "Choose VoiceOver or braille if you use a braille display, or if you can't hear speech. Vibrations still give directions.",
    choices: [
      { label: "Wayfinder's own voice", apply: (d) => { d.speakAloud = true; } },
      { label: "VoiceOver or a braille display", apply: (d) => { d.speakAloud = false; } },
    ],
  },
  {
    question: "How should Wayfinder guide you?",
    choices: [
      { label: "Describe the space, and I'll decide how to move", apply: (d) => { d.navigationMode = "user"; } },
      { label: "Tell me what to do", apply: (d) => { d.navigationMode = "device"; } },
    ],
  },
  {
    question: "How much should Wayfinder say?",
    choices: [
      { label: "Just the essentials", apply: (d) => { d.detailLevel = 2; } },
      { label: "A little more", apply: (d) => { d.detailLevel = 3; } },
      { label: "Lots of detail", apply: (d) => { d.detailLevel = 4; } },
    ],
  },
  {
    question: "How should Wayfinder give directions?",
    choices: [
      { label: "Left and right", apply: (d) => { d.directionStyle = "leftRight"; } },
      { label: "Clock positions, like a door at 2 o'clock", apply: (d) => { d.directionStyle = "clock"; } },
    ],
  },
  {
    question: "How should Wayfinder give distances?",
    choices: [
      { label: "Feet", apply: (d) => { d.distanceUnit = "feet"; } },
      { label: "Steps", apply: (d) => { d.distanceUnit = "steps"; } },
      { label: "Meters", apply: (d) => { d.distanceUnit = "meters"; } },
    ],
  },
];

const AID_WORDS = { cane: "a white cane", guideDog: "a guide dog", sightedGuide: "a sighted guide", none: "no cane or guide dog" };
const DETAIL_WORDS = { 1: "very little detail", 2: "just the essentials", 3: "a little more detail", 4: "lots of detail", 5: "as much detail as possible" };

// One plain sentence describing the setup, read at the end of the quiz.
export function describeSetup(settings, speakAloud) {
  const aid = settings.mobilityAid ? `You travel with ${AID_WORDS[settings.mobilityAid]}. ` : "";
  const guide = settings.navigationMode === "device"
    ? "Wayfinder tells you what to do"
    : "Wayfinder describes the space and you decide how to move";
  const detail = DETAIL_WORDS[settings.detailLevel] || "medium detail";
  const directions = settings.directionStyle === "clock" ? "clock positions" : "left and right";
  let sentence = `${aid}${guide}, with ${detail}. Directions use ${directions}, and distances are in ${settings.distanceUnit}.`;
  if (settings.usableVision) sentence += " Wayfinder also mentions colors and contrast.";
  sentence += speakAloud === false
    ? " Replies aren't read aloud, so use VoiceOver or your braille display."
    : " Replies are read aloud.";
  return sentence;
}

export function quizDone() {
  try {
    return Boolean(localStorage.getItem(QUIZ_DONE_KEY));
  } catch {
    return false;
  }
}

function markQuizDone() {
  try {
    localStorage.setItem(QUIZ_DONE_KEY, "yes");
  } catch {
    // Storage unavailable: the quiz may show again next visit.
  }
}

const progress = document.querySelector("#quiz-progress");
const heading = document.querySelector("#quiz-question");
const hint = document.querySelector("#quiz-hint");
const choicesBox = document.querySelector("#quiz-choices");
const backButton = document.querySelector("#quiz-back");
const skipButton = document.querySelector("#quiz-skip");

let quiz = null;

function button(label, onClick) {
  const element = document.createElement("button");
  element.type = "button";
  element.className = "quiz-choice";
  element.textContent = label;
  element.addEventListener("click", onClick);
  return element;
}

function showStep() {
  const { step, draft } = quiz;
  choicesBox.replaceChildren();
  backButton.hidden = step === 0;
  if (step >= QUESTIONS.length) {
    progress.textContent = "All set";
    heading.textContent = "You're set up.";
    hint.hidden = false;
    hint.textContent = describeSetup(draft, draft.speakAloud) + " You can change any of this in Settings, or by telling Wayfinder in the chat.";
    choicesBox.append(button("Start using Wayfinder", finish), button("Review in Settings", () => finish(true)));
    skipButton.hidden = true;
    heading.focus();
    if (draft.speakAloud !== false) speak(`${heading.textContent} ${hint.textContent}`);
    return;
  }
  const current = QUESTIONS[step];
  skipButton.hidden = false;
  progress.textContent = `Question ${step + 1} of ${QUESTIONS.length}`;
  heading.textContent = current.question;
  hint.textContent = current.hint || "";
  hint.hidden = !current.hint;
  for (const choice of current.choices) {
    choicesBox.append(button(choice.label, () => {
      unlockSpeech();
      choice.apply(draft);
      vibrate("done");
      quiz.step += 1;
      showStep();
    }));
  }
  // Moving focus to the question makes screen readers read it first; Wayfinder's own
  // voice reads it too, unless the user chose VoiceOver or braille.
  heading.focus();
  if (step > 0 && draft.speakAloud !== false && isSpeakingAloud()) {
    speak(`${current.question} ${current.choices.map((choice) => choice.label).join(". ")}.`);
  }
}

function finish(openSettings = false) {
  const { draft, settings, onDone } = quiz;
  const { speakAloud, ...chosen } = draft;
  Object.assign(settings, chosen);
  saveSettings(settings);
  if (speakAloud !== undefined) setSpeakAloud(speakAloud);
  markQuizDone();
  quiz = null;
  vibrate("done");
  onDone({ openSettings: openSettings === true, skipped: false });
}

backButton.addEventListener("click", () => {
  if (!quiz || quiz.step === 0) return;
  quiz.step -= 1;
  showStep();
});

skipButton.addEventListener("click", () => {
  if (!quiz) return;
  const { onDone } = quiz;
  quiz = null;
  markQuizDone();
  onDone({ openSettings: false, skipped: true });
});

// onDone({ openSettings, skipped }) runs when the user finishes or skips.
export function startQuiz(settings, onDone) {
  quiz = { step: 0, settings, onDone, draft: structuredClone(settings) };
  showQuizView();
  showStep();
}
