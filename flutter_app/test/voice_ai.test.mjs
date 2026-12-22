// Tests for web/voice_ai.js with fake browser models. Run: node --test flutter_app/test/voice_ai.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { VoiceAI, chunk, parseAnswer, combine, userPrompt, systemPrompt, SCHEMA } from "../web/voice_ai.js";

const ANSWER = {
  title: "MPR module",
  tasks: [{
    task: "Build an MPR module that consolidates all reports", assignee: "Diya", deadline_said: "10th of January",
    status: "not started", progress_pct: "", priority: "", details: "One sheet per report", tradeoffs: "",
    blockers: "", dependencies: "", source_quote: "can you assign Diya",
  }],
  decisions: [], open_questions: [],
};

function fakeChrome(availability, answer = JSON.stringify(ANSWER)) {
  const calls = { created: 0, prompts: [], destroyed: 0 };
  const LanguageModel = {
    availability: async () => availability,
    create: async (opts) => {
      calls.created++;
      calls.system = opts.initialPrompts[0].content;
      const listeners = [];
      opts.monitor({ addEventListener: (_, fn) => listeners.push(fn) });
      listeners.forEach((fn) => fn({ loaded: 0.5 }));
      return {
        clone: async () => ({
          prompt: async (text, o) => { calls.prompts.push({ text, schema: o.responseConstraint }); return answer; },
          destroy: () => { calls.destroyed++; },
        }),
      };
    },
  };
  return { g: { LanguageModel, localStorage: memoryStorage() }, calls };
}

function memoryStorage() {
  const m = new Map();
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) };
}

const CTX = { today: "2026-12-11", weekday: "Friday", speaker: "Neha", people: ["Diya", "Rahul"] };

test("Chrome model already on the laptop: ready without a click", async () => {
  const { g, calls } = fakeChrome("available");
  const ai = new VoiceAI(g);
  const seen = [];
  ai.onChange((s) => seen.push(JSON.parse(s).status));
  await ai.init();
  assert.equal(JSON.parse(ai.status()).status, "ready");
  assert.equal(JSON.parse(ai.status()).engine, "chrome-ai");
  assert.equal(calls.created, 1);
  assert.deepEqual([...new Set(seen)], ["checking", "loading", "ready"]);

  const out = JSON.parse(await ai.extract(JSON.stringify({ transcript: "Hello can you assign Diya ...", ...CTX })));
  assert.equal(out.engine, "chrome-ai");
  assert.equal(out.tasks[0].task, "Build an MPR module that consolidates all reports");
  assert.equal(out.tasks[0].assignee, "Diya");
  assert.deepEqual(calls.prompts[0].schema, SCHEMA);       // answers are constrained to the schema
  assert.match(calls.prompts[0].text, /Today is 2026-12-11 \(Friday\)/);
  assert.match(calls.prompts[0].text, /People in the team: Diya, Rahul/);
  assert.match(calls.system, /REWRITE it as a short, clear English action/);
  assert.equal(calls.destroyed, 1);                         // per-request sessions are freed
});

test("Chrome model downloadable: waits for setup() from a click", async () => {
  const { g, calls } = fakeChrome("downloadable");
  const ai = new VoiceAI(g);
  await ai.init();
  assert.equal(JSON.parse(ai.status()).status, "needs-setup");
  assert.equal(calls.created, 0);
  await assert.rejects(ai.extract({ transcript: "x", ...CTX }), /isn't ready/);
  await ai.setup();
  assert.equal(JSON.parse(ai.status()).status, "ready");
  assert.equal(g.localStorage.getItem("gbeVoiceAI.engine"), "chrome-ai");
});

test("No Chrome model and no WebGPU: unsupported (server rules are used)", async () => {
  const ai = new VoiceAI({ navigator: {} });
  await ai.init();
  const s = JSON.parse(ai.status());
  assert.equal(s.status, "unsupported");
  assert.match(s.message, /basic mode/);
});

test("WebGPU without Chrome's model: offers the WebLLM download", async () => {
  const g = { navigator: { gpu: { requestAdapter: async () => ({}) } }, localStorage: memoryStorage() };
  const ai = new VoiceAI(g);
  await ai.init();
  const s = JSON.parse(ai.status());
  assert.equal(s.status, "needs-setup");
  assert.equal(s.engine, "webllm");
  assert.match(s.message, /1 GB/);
});

test("A model that fails to load leaves a clear error, not a hang", async () => {
  const { g } = fakeChrome("available");
  g.LanguageModel.create = async () => { throw new Error("out of memory"); };
  const ai = new VoiceAI(g);
  await ai.init();
  const s = JSON.parse(ai.status());
  assert.equal(s.status, "error");
  assert.match(s.message, /out of memory/);
});

test("long speech is split, sent in pieces and combined", async () => {
  const { g, calls } = fakeChrome("available");
  const ai = new VoiceAI(g);
  await ai.init();
  const long = Array.from({ length: 80 }, (_, i) => `Sentence number ${i} about the site work.`).join(" ");
  const out = JSON.parse(await ai.extract({ transcript: long, ...CTX }));
  assert.ok(calls.prompts.length >= 2);
  assert.equal(out.tasks.length, calls.prompts.length);    // one fake task per piece
});

test("chunk keeps every word and respects the size", () => {
  const text = "Alpha beta gamma. " + "x".repeat(30) + " delta. Epsilon zeta.";
  const parts = chunk(text, 25);
  assert.ok(parts.every((p) => p.length <= 25 + 31));
  assert.equal(parts.join("").replace(/\s+/g, ""), text.replace(/\s+/g, ""));  // nothing lost
  assert.deepEqual(chunk("short one."), ["short one."]);
});

test("parseAnswer copes with code fences, chatter, nulls and missing fields", () => {
  const messy = "Sure! Here it is:\n```json\n" + JSON.stringify({
    title: null, tasks: [{ task: "Send drawings", assignee: null, progress_pct: 40 }, { task: "  " }],
    decisions: ["Go with RMC", null], open_questions: "not a list",
  }) + "\n```";
  const a = parseAnswer(messy);
  assert.equal(a.title, "");
  assert.equal(a.tasks.length, 1);                          // the empty task is dropped
  assert.equal(a.tasks[0].assignee, "");
  assert.equal(a.tasks[0].progress_pct, "40");
  assert.equal(a.tasks[0].source_quote, "");
  assert.deepEqual(a.decisions, ["Go with RMC"]);
  assert.deepEqual(a.open_questions, []);
  assert.throws(() => parseAnswer("I can't help with that."), /no JSON/);
});

test("combine merges pieces", () => {
  const c = combine([{ title: "", tasks: [1], decisions: ["a"], open_questions: [] },
                     { title: "Site", tasks: [2], decisions: ["a", "b"], open_questions: ["q"] }]);
  assert.deepEqual(c, { title: "Site", tasks: [1, 2], decisions: ["a", "b"], open_questions: ["q"] });
});

test("prompts and schema hold together", () => {
  assert.match(userPrompt("hello", { ...CTX, people: [] }), /The speaker is Neha\.\n\nTranscript/);
  assert.ok(systemPrompt().includes('"assignee":"Rahul"'));
  const ex = JSON.parse(systemPrompt().split("Answer: ")[1]);  // the worked example is valid JSON of the schema
  for (const t of ex.tasks) assert.deepEqual(Object.keys(t).sort(), SCHEMA.properties.tasks.items.required.slice().sort());
});
