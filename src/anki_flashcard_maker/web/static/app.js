"use strict";
// Shows one step at a time. The deck is made by the server: this page only asks how it's going, so
// it can be closed and opened again. Everything is shown as plain text, never as HTML.

const $ = (id) => document.getElementById(id);
const MOST_CHARACTERS = 3000; // MAX_TEXT_CHARS in planning.py
const WORDS_SHOWN = 12;
const STEPS = { paste: 0, checked: 1, making: 2, problem: 2, done: 3 };

let shown = "loading";
let checked = null; // the last check's answer
let mine = null; // the job made from it
let job = null;
let soundWorks = null;
let percentLeft = null;
let timer = null;
let busy = false;

function plural(n, one, many) {
  return `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;
}

function show(step) {
  if (step === shown) return;
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== step;
  [...$("steps").children].forEach((item, n) => {
    item.classList.toggle("past", n < STEPS[step]);
    if (n === STEPS[step]) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
  const first = shown === "loading";
  shown = step;
  if (!first) {
    window.scrollTo(0, 0);
    $(step).querySelector("h1").focus({ preventScroll: true });
  }
}

async function ask(method, path, body) {
  const options = { method, headers: {} };
  if (method === "POST") {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body || {});
  }
  let reply;
  try {
    reply = await (await fetch(path, options)).json();
  } catch {
    $("offline").hidden = false;
    watch(2000);
    return null;
  }
  $("offline").hidden = true;
  if ("percent_left" in reply) {
    percentLeft = reply.percent_left;
    soundWorks = reply.sound_works ?? soundWorks;
    showToday();
  }
  return reply;
}

// One thing at a time: a double tap must not send twice.
async function once(button, words, work) {
  if (busy) return;
  busy = true;
  const before = button.textContent;
  button.disabled = true;
  button.textContent = words;
  try {
    await work();
  } finally {
    busy = false;
    button.disabled = false;
    button.textContent = before;
  }
}

function showToday() {
  const parts = [];
  if (soundWorks === false) parts.push(["Sound isn't working right now", "off"]);
  else if (soundWorks) parts.push(["Sound is working", ""]);
  if (percentLeft !== null) parts.push([`${percentLeft}% left this month`, ""]);
  $("today").replaceChildren(
    ...parts.flatMap(([words, kind], n) => {
      const span = document.createElement("span");
      span.textContent = words;
      span.className = kind;
      return n ? [" · ", span] : [span];
    }),
  );
}

// Step 1

function count() {
  const n = $("text").value.length;
  const over = n > MOST_CHARACTERS;
  $("count").classList.toggle("over", over);
  $("count").textContent = over
    ? `${(n - MOST_CHARACTERS).toLocaleString("en-GB")} characters too long`
    : n > MOST_CHARACTERS * 0.8
      ? `${(MOST_CHARACTERS - n).toLocaleString("en-GB")} characters left`
      : "";
}

function textProblem(problem) {
  const box = $("text-problem");
  box.hidden = !problem;
  if (problem) {
    box.querySelector("strong").textContent = problem.title;
    box.querySelector("span").textContent = problem.text;
  }
}

async function check() {
  textProblem(null);
  const reply = await ask("POST", "/api/check", { text: $("text").value, name: $("name").value });
  if (!reply) return;
  if (reply.problem) {
    show("paste");
    textProblem(reply.problem);
    window.scrollTo(0, 0);
    return;
  }
  checked = reply;
  showChecked();
}

async function toText() {
  await forget();
  show("paste");
}

// The last deck is finished with: the page starts from the text again.
async function forget() {
  if (job && job.state !== "running") {
    if (!(await ask("POST", "/api/clear"))) return;
    job = null;
  }
}

// Step 2

function showChecked() {
  const { words, minutes, percent, undecided } = checked;
  $("checked-title").textContent = plural(words.length, "card to make", "cards to make");
  $("checked-lead").textContent = `For the deck “${checked.name}”.`;
  $("fact-time").textContent = `About ${plural(minutes, "minute", "minutes")}`;
  $("fact-left").textContent = `${percent.left}% left`;
  $("fact-most").textContent = percent.most ? `${percent.most}% at most` : "Nothing";
  $("fact-note").textContent = percent.most
    ? "There is a monthly limit, to keep the cost down. Most decks use far less of it than the most shown here."
    : "Everything in this deck was made before, so it uses none of this month's limit.";
  const tight = checked.might_not_fit && !checked.sound_wont_fit;
  $("fit-note").hidden = !tight;
  $("fit-note").textContent = tight
    ? "This deck might not fit in what's left this month. If it doesn't, everything finished is kept for next month."
    : "";
  $("checked-choice").replaceChildren();
  $("make").hidden = checked.sound_wont_fit;
  if (checked.sound_wont_fit) {
    $("fit-note").hidden = false;
    $("fit-note").textContent =
      "There isn't enough left this month for the sound. Wait until next month, or make the deck without the missing sound.";
    offerWithoutSound($("checked-choice"));
  }
  $("undecided").hidden = !undecided;
  $("undecided").textContent = `${plural(undecided, "word has", "words have")} more than one possible meaning. The right one is picked from your text while the deck is made, so a card or two may change.`;
  listWords(WORDS_SHOWN);
  $("not-found").hidden = !checked.not_found.length;
  $("not-found-words").textContent = checked.not_found.join(", ");
  show("checked");
}

function listWords(most) {
  const words = checked.words.length <= most + 2 ? checked.words : checked.words.slice(0, most);
  $("words").replaceChildren(
    ...words.map(({ ru, en }) => {
      const item = document.createElement("li");
      const word = document.createElement("b");
      word.lang = "ru";
      word.textContent = ru;
      const meaning = document.createElement("span");
      meaning.textContent = en;
      item.append(word, meaning);
      return item;
    }),
  );
  $("more").hidden = words.length === checked.words.length;
  $("more").textContent = `Show all ${checked.words.length}`;
}

function offerWithoutSound(place) {
  const choice = $("without-sound").content.cloneNode(true);
  const tick = choice.querySelector("input");
  const button = choice.querySelector("button");
  tick.addEventListener("change", () => { button.disabled = !tick.checked; });
  button.addEventListener("click", async () => {
    if (!tick.checked) return;
    await once(button, "Starting…", () => make(true));
    button.disabled = !tick.checked;
  });
  place.replaceChildren(choice);
}

async function make(withoutMissingSound) {
  // After the app was restarted, or on another device, there is no check yet.
  if (!checked) {
    const reply = await ask("POST", "/api/check", { text: job.text, name: job.name });
    if (!reply) return;
    if (reply.problem) return showProblem(reply.problem);
    checked = reply;
  }
  const reply = await ask("POST", "/api/make", {
    check: checked.check,
    without_missing_sound: withoutMissingSound,
  });
  if (!reply) return;
  if (reply.problem && !(reply.job && reply.job.state === "running")) {
    checked = null;
    showProblem(reply.problem);
    return;
  }
  if (!reply.problem) mine = reply.job.id;
  follow(reply); // if another deck was already being made, this shows how that one is going
}

// Step 3

const STAGES = {
  words: "Choosing the right meanings",
  sentences: "Writing a sentence for each word",
  sound: "Recording the sound",
  saving: "Putting the deck together",
};

function showMaking() {
  const sound = job.stage === "sound" && job.total > 0 && !job.stopping;
  const words = job.stopping
    ? "Stopping…"
    : job.waiting
      ? "Having a short rest, then carrying on"
      : STAGES[job.stage] || "Getting ready";
  const amount = sound ? `: ${job.done} of ${job.total}` : "";
  if ($("stage").textContent !== words + amount) $("stage").textContent = words + amount;
  if ($("spoken").textContent !== words) $("spoken").textContent = words;
  if (sound) {
    $("progress").max = job.total;
    $("progress").value = job.done;
  } else {
    $("progress").removeAttribute("value");
  }
  $("time-left").textContent = sound && job.minutes_left ? `About ${plural(job.minutes_left, "minute", "minutes")} left` : "";
  $("cancel").disabled = job.stopping;
  document.title = sound ? `${job.done} of ${job.total} · Russian flashcards` : "Making your deck…";
  show("making");
}

function follow(state) {
  job = state.job;
  if (!job) {
    if (shown === "loading" || shown === "making") show("paste");
    return;
  }
  if (job.state === "running") {
    if (job.id !== mine) checked = null; // another tab's deck
    showMaking();
    watch(1000);
    return;
  }
  document.title = "Russian flashcards";
  $("spoken").textContent = "";
  if (job.state === "done") showDone();
  else if (job.state === "cancelled") {
    showProblem({
      title: "Stopped",
      text: "No deck was made. Everything finished so far is kept, so it will be quicker next time.",
      action: "again",
      button: "Carry on",
    });
  } else showProblem(job.problem);
}

function watch(delay) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    const state = await ask("GET", "/api/state");
    if (!state) return;
    if (shown === "loading" || shown === "making") follow(state);
  }, delay);
}

// Step 4

function showDone() {
  const { cards, left_out, not_found, missing_sound, unsure_stress } = job.result;
  $("done-lead").textContent = `${plural(cards, "card", "cards")} in “${job.name}”.`;
  $("download").href = `/api/deck/${job.id}`;
  const parts = [];
  const add = (title, text, words, warning) => {
    if (!words.length) return;
    const box = document.createElement("div");
    const heading = document.createElement("h2");
    heading.textContent = title;
    const about = document.createElement("p");
    about.className = warning ? "note warning" : "hint";
    about.textContent = text;
    const list = document.createElement("p");
    list.lang = "ru";
    list.className = "russian";
    list.textContent = words.join(", ");
    box.append(heading, about, list);
    parts.push(box);
  };
  add("Some sound is missing", "If these cards are already in Anki, adding this deck removes the sound they have now. To keep it, don't import this deck: make it again when sound is working.", missing_sound, true);
  add("Left out this time", "No good sentence could be written for these. If you already have cards for them, they stay as they are. Make the deck again to have another try.", left_out);
  add("No card for these", "They aren't in the dictionary.", not_found);
  add("Check how these are said", "The dictionary doesn't say which part to stress, so the voice made its own choice.", unsure_stress);
  $("summary").replaceChildren(...parts);
  show("done");
}

// A problem

function showProblem(problem) {
  $("problem-title").textContent = problem.title;
  $("problem-text").textContent = problem.text;
  $("again").hidden = problem.action !== "again";
  $("again").textContent = problem.button || "Try again";
  if (problem.without_sound) offerWithoutSound($("problem-choice"));
  else $("problem-choice").replaceChildren();
  show("problem");
}

// Start

$("text-form").addEventListener("submit", (event) => {
  event.preventDefault();
  once(event.submitter || $("text-form").querySelector("button"), "Checking…", check);
});
$("text").addEventListener("input", count);
$("make").addEventListener("click", () => once($("make"), "Starting…", () => make(false)));
$("more").addEventListener("click", () => listWords(Infinity));
$("cancel").addEventListener("click", async () => {
  $("cancel").disabled = true;
  const state = await ask("POST", "/api/cancel");
  if (state) follow(state);
});
$("again").addEventListener("click", () => once($("again"), "Checking…", async () => {
  if (job) {
    $("text").value = job.text;
    $("name").value = job.name;
    count();
  }
  await check();
}));
for (const button of document.querySelectorAll("[data-to-text]")) {
  button.addEventListener("click", () => {
    if (job && job.text) {
      $("text").value = job.text;
      $("name").value = job.name;
    }
    count();
    toText();
  });
}
document.querySelector("[data-clear]").addEventListener("click", async () => {
  const name = job ? job.name : "Russian";
  await forget();
  checked = null;
  $("text").value = "";
  $("name").value = name;
  count();
  textProblem(null);
  show("paste");
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && shown === "making") watch(0);
});

(async () => {
  count();
  const state = await ask("GET", "/api/state");
  if (state) follow(state);
  const sound = await ask("GET", "/api/sound");
  if (sound) {
    soundWorks = sound.working;
    showToday();
  }
})();
