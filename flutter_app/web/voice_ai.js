// On-device AI for the Voice Assistant: turns a spoken update into a clean, rephrased task list
// inside the user's browser. No API key, no server model.
//
//   1. Chrome's built-in model (Gemini Nano, Prompt API), where the laptop supports it
//   2. else an open model run in the page with WebLLM (WebGPU), downloaded once and cached
//   3. else nothing: the server's built-in rules read the tasks instead
//
// Flutter talks to this through window.gbeVoiceAI (lib/services/voice_ai.dart).

const WEBLLM_URL = "https://esm.run/@mlc-ai/web-llm@0.2.89";
// Small enough for laptops with integrated graphics (~1 GB download, cached by the browser).
const WEBLLM_MODEL = "Qwen2.5-1.5B-Instruct-q4f16_1-MLC";
const READY_KEY = "gbeVoiceAI.engine";
const MAX_CHUNK_CHARS = 2500; // keeps each request well inside a small model's context

const STATUSES = ["not started", "in progress", "blocked", "done", "unknown"];
const PRIORITIES = ["", "low", "medium", "high", "critical"];
const TEXT = { type: "string" };
const TASK_FIELDS = ["task", "assignee", "deadline_said", "status", "progress_pct", "priority",
  "details", "tradeoffs", "blockers", "dependencies", "source_quote"];

// Every field is a string ("" = not said): the simplest shape for constrained decoding.
export const SCHEMA = {
  type: "object",
  properties: {
    title: TEXT,
    tasks: {
      type: "array",
      items: {
        type: "object",
        properties: {
          task: TEXT, assignee: TEXT, deadline_said: TEXT,
          status: { type: "string", enum: STATUSES },
          progress_pct: TEXT,
          priority: { type: "string", enum: PRIORITIES },
          details: TEXT, tradeoffs: TEXT, blockers: TEXT, dependencies: TEXT, source_quote: TEXT,
        },
        required: TASK_FIELDS,
      },
    },
    decisions: { type: "array", items: TEXT },
    open_questions: { type: "array", items: TEXT },
  },
  required: ["title", "tasks", "decisions", "open_questions"],
};

export function systemPrompt() {
  return `You turn a spoken work update into a clean task list for Global Buildestate, an Indian construction company.
The text comes from speech recognition: expect filler words, misheard words (e.g. "empier" or "m p r" = "MPR", "b b s" = "BBS") and Hindi-English mixing.

For each distinct task or action item, fill:
- task: REWRITE it as a short, clear English action of 4-12 words starting with a verb. Never copy the speech. Example: "Build an MPR module that consolidates all reports".
- assignee: who must do it. "I", "me", "main", "mujhe" = the speaker. "assign Diya", "Diya will", "Diya ko", "Diya, please" = "Diya". "" if nobody is named.
- deadline_said: the deadline words exactly as spoken, e.g. "10th of January", "kal tak", "by Friday". "" if none.
- status: "done", "in progress", "blocked", "not started" (planned or newly assigned) or "unknown".
- progress_pct: digits only if a percentage was said, e.g. "60". Otherwise "".
- priority: "critical" if urgent or asap, "high", "medium", "low", or "".
- details: requirements or specifics in clear English, e.g. "Take each project report as input; one sheet per report". "" if none.
- tradeoffs: options or compromises weighed, in English. "" if none.
- blockers: what is stopping it, in English. "" if none.
- dependencies: people, teams or things it waits on. "" if none.
- source_quote: the exact words from the transcript this task came from, copied character for character.
Also list decisions that were agreed and open_questions raised, each as one clear English sentence.
title: 3-6 words naming the update.
Do not invent names, dates or numbers. Use "" for anything not said.

Example
Transcript: "Hello can you assign Rahul ki usko site inspection report banana hai aur client ko bhejna hai, deadline 15th December. Aur Priya ka billing wala kaam done ho gaya."
Answer: {"title":"Site report and billing","tasks":[{"task":"Prepare the site inspection report and send it to the client","assignee":"Rahul","deadline_said":"15th December","status":"not started","progress_pct":"","priority":"","details":"Send the finished report to the client","tradeoffs":"","blockers":"","dependencies":"","source_quote":"assign Rahul ki usko site inspection report banana hai aur client ko bhejna hai, deadline 15th December"},{"task":"Complete the billing work","assignee":"Priya","deadline_said":"","status":"done","progress_pct":"","priority":"","details":"","tradeoffs":"","blockers":"","dependencies":"","source_quote":"Priya ka billing wala kaam done ho gaya"}],"decisions":[],"open_questions":[]}`;
}

export function userPrompt(transcript, ctx) {
  const people = (ctx.people || []).length ? `\nPeople in the team: ${ctx.people.join(", ")}.` : "";
  return `Today is ${ctx.today} (${ctx.weekday}). The speaker is ${ctx.speaker}.${people}

Transcript:
"""
${transcript}
"""`;
}

/** Split a long transcript at sentence ends so each piece fits the model. */
export function chunk(text, max = MAX_CHUNK_CHARS) {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= max) return [clean];
  const sentences = clean.split(/(?<=[.!?])\s+/);
  const out = [];
  let cur = "";
  for (const s of sentences) {
    if (cur && (cur + " " + s).length > max) {
      out.push(cur);
      cur = "";
    }
    // a single sentence longer than max is cut at a word boundary
    let rest = s;
    while (rest.length > max) {
      const cut = rest.lastIndexOf(" ", max) > 0 ? rest.lastIndexOf(" ", max) : max;
      out.push(rest.slice(0, cut));
      rest = rest.slice(cut).trim();
    }
    cur = cur ? `${cur} ${rest}` : rest;
  }
  if (cur) out.push(cur);
  return out;
}

/** Model output -> a checked object of the expected shape (or throws). */
export function parseAnswer(text) {
  let s = String(text || "").trim();
  const fence = s.match(/```(?:json)?\s*([\s\S]*?)```/);
  if (fence) s = fence[1];
  const start = s.indexOf("{");
  const end = s.lastIndexOf("}");
  if (start < 0 || end <= start) throw new Error("The on-device model gave no JSON.");
  const data = JSON.parse(s.slice(start, end + 1));
  const str = (v) => (v === null || v === undefined ? "" : String(v)).trim();
  const tasks = (Array.isArray(data.tasks) ? data.tasks : [])
    .filter((t) => t && str(t.task))
    .map((t) => Object.fromEntries(TASK_FIELDS.map((k) => [k, str(t[k])])));
  const list = (v) => (Array.isArray(v) ? v.map(str).filter(Boolean) : []);
  return { title: str(data.title), tasks, decisions: list(data.decisions), open_questions: list(data.open_questions) };
}

/** Results of several chunks -> one answer (the server merges duplicate tasks). */
export function combine(parts) {
  const uniq = (xs) => [...new Set(xs)];
  return {
    title: parts.map((p) => p.title).find(Boolean) || "",
    tasks: parts.flatMap((p) => p.tasks),
    decisions: uniq(parts.flatMap((p) => p.decisions)),
    open_questions: uniq(parts.flatMap((p) => p.open_questions)),
  };
}

// ─── Engines ────────────────────────────────────────────────────────────────

const LANG = { expectedInputs: [{ type: "text", languages: ["en"] }], expectedOutputs: [{ type: "text", languages: ["en"] }] };

class ChromeEngine {
  constructor(g = globalThis) { this.name = "chrome-ai"; this.base = null; this.g = g; }

  static async availability(g = globalThis) {
    if (!("LanguageModel" in g)) return "unavailable";
    try {
      return await g.LanguageModel.availability(LANG);
    } catch (_) {
      return "unavailable";
    }
  }

  async load(onProgress) {
    this.base = await this.g.LanguageModel.create({
      ...LANG,
      initialPrompts: [{ role: "system", content: systemPrompt() }],
      monitor(m) {
        m.addEventListener("downloadprogress", (e) => onProgress(e.loaded, "Downloading Chrome's on-device model"));
      },
    });
  }

  async ask(prompt) {
    const s = await this.base.clone();
    try {
      return await s.prompt(prompt, { responseConstraint: SCHEMA });
    } finally {
      s.destroy();
    }
  }
}

class WebLLMEngine {
  constructor() { this.name = "webllm"; this.engine = null; this.lib = null; }

  static async supported(g = globalThis) {
    try {
      return !!(g.navigator && g.navigator.gpu && (await g.navigator.gpu.requestAdapter()));
    } catch (_) {
      return false;
    }
  }

  async library() {
    this.lib = this.lib || (await import(/* webpackIgnore: true */ WEBLLM_URL));
    return this.lib;
  }

  async isCached() {
    try {
      return await (await this.library()).hasModelInCache(WEBLLM_MODEL);
    } catch (_) {
      return false;
    }
  }

  async load(onProgress) {
    const lib = await this.library();
    this.engine = await lib.CreateMLCEngine(WEBLLM_MODEL, {
      initProgressCallback: (r) => onProgress(r.progress, r.text),
    });
  }

  async ask(prompt) {
    const r = await this.engine.chat.completions.create({
      messages: [{ role: "system", content: systemPrompt() }, { role: "user", content: prompt }],
      temperature: 0,
      max_tokens: 2000,
      response_format: { type: "json_object", schema: JSON.stringify(SCHEMA) },
    });
    return r.choices[0].message.content;
  }
}

// ─── The object Flutter uses ────────────────────────────────────────────────

export class VoiceAI {
  constructor(g = globalThis) {
    this.g = g;
    this.engine = null;      // ChromeEngine | WebLLMEngine once chosen
    this.state = { status: "checking", engine: "", progress: 0, message: "" };
    this.listeners = [];
    this.busy = null;        // the running init/setup promise
  }

  status() { return JSON.stringify(this.state); }

  onChange(fn) { this.listeners.push(fn); }

  set(patch) {
    this.state = { ...this.state, ...patch };
    for (const fn of this.listeners) {
      try { fn(this.status()); } catch (_) { /* a listener's problem isn't ours */ }
    }
  }

  remember(name) {
    try { this.g.localStorage && this.g.localStorage.setItem(READY_KEY, name); } catch (_) { /* private mode */ }
  }

  remembered() {
    try { return (this.g.localStorage && this.g.localStorage.getItem(READY_KEY)) || ""; } catch (_) { return ""; }
  }

  /**
   * Works out what this browser can do. If a model is already on this machine it is loaded
   * right away (no download, no click needed). Otherwise status becomes "needs-setup" and
   * setup() must be called from a click, because the first download needs the user's go-ahead.
   */
  init() {
    if (this.busy) return this.busy;
    this.busy = (async () => {
      this.set({ status: "checking", message: "" });
      const chrome = await ChromeEngine.availability(this.g);
      if (chrome === "available") {
        this.engine = new ChromeEngine(this.g);
        return this.loadNow("Starting Chrome's on-device model");
      }
      if (chrome === "downloadable" || chrome === "downloading") {
        this.engine = new ChromeEngine(this.g);
        return this.set({ status: "needs-setup", engine: "chrome-ai",
          message: "Chrome can download its on-device model (one time)." });
      }
      if (await WebLLMEngine.supported(this.g)) {
        this.engine = new WebLLMEngine();
        if (this.remembered() === "webllm" && (await this.engine.isCached())) {
          return this.loadNow("Loading the on-device model");
        }
        return this.set({ status: "needs-setup", engine: "webllm",
          message: "A one-time download of about 1 GB sets up on-device AI in this browser." });
      }
      this.engine = null;
      this.set({ status: "unsupported", engine: "",
        message: "This browser can't run on-device AI, so basic mode is used. Chrome or Edge on a recent laptop works best." });
    })().finally(() => { this.busy = null; });
    return this.busy;
  }

  /** The one-time download. Call from a button click. */
  setup() {
    if (!this.engine) return Promise.resolve();
    return this.loadNow(this.engine.name === "webllm" ? "Downloading the on-device model" : "Downloading Chrome's on-device model");
  }

  async loadNow(message) {
    this.set({ status: "loading", engine: this.engine.name, progress: 0, message });
    try {
      await this.engine.load((p, text) => this.set({ progress: Math.max(0, Math.min(1, Number(p) || 0)),
        message: text || message }));
      this.remember(this.engine.name);
      this.set({ status: "ready", progress: 1, message: "" });
    } catch (e) {
      this.set({ status: "error", message: `On-device AI couldn't start (${(e && e.message) || e}). Basic mode is used.` });
    }
  }

  /**
   * payload (JSON string): {transcript, today, weekday, speaker, people}
   * returns (JSON string): {engine, title, tasks, decisions, open_questions}
   */
  async extract(payload) {
    if (this.state.status !== "ready" || !this.engine) throw new Error("On-device AI isn't ready.");
    const ctx = typeof payload === "string" ? JSON.parse(payload) : payload;
    const parts = [];
    for (const piece of chunk(ctx.transcript || "")) {
      parts.push(parseAnswer(await this.engine.ask(userPrompt(piece, ctx))));
    }
    return JSON.stringify({ engine: this.engine.name, ...combine(parts) });
  }
}

// In the page: one shared instance for Flutter.
if (typeof window !== "undefined") {
  const ai = new VoiceAI(window);
  window.gbeVoiceAI = {
    init: () => ai.init(),
    setup: () => ai.setup(),
    status: () => ai.status(),
    onChange: (fn) => ai.onChange(fn),
    extract: (payload) => ai.extract(payload),
  };
}

export { ChromeEngine, WebLLMEngine, WEBLLM_MODEL };
