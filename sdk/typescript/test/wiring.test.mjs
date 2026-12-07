// Wiring programs and Ada models into an application: a rrotor's programs (call, continue, status, log, and waiting
// for a run to end), and its Ada models through one client, reached from the Runtime (`runtime.ada`) or by the
// rrotor's address and a key (`new Ada({ url, key })`). No network: a fake transport answers.
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { Ada, ModelMissingError, RrotorError, Runtime } from "../dist/index.js";

const RROTOR = "https://rrotor.example.com";
const OTHER = "https://other.example.com";

function fake(answers) {
  const calls = [];
  const transport = async (method, url, headers, body) => {
    calls.push({ method, url, headers, body: body === undefined ? undefined : JSON.parse(body) });
    const [status, content] = answers.shift();
    return { status, body: JSON.stringify(content), headers: {} };
  };
  return { transport, calls };
}

function fakeClock() {
  const slept = [];
  let now = 0;
  return { slept, clock: { now: () => now, sleep: async (s) => { slept.push(s); now += s; } } };
}

const runBody = (status, data = null, step = null, prompt = null) => ({
  run_id: "r-1", program: "refunds", version: 3, function: "start", status, data, step, prompt, seconds: 0.2,
});

const statusBody = (status, result) => ({
  run_id: "r-1", program: "refunds", version: 3, function: "start", caller: "api", origin: "remote", status,
  created_at: "2026-12-03T10:00:00Z", updated_at: "2026-12-03T10:00:05Z", ended_at: null, seconds: 1.5, result,
});

test("a web app calls a program on a rrotor and waits for it", async () => {
  const { transport, calls } = fake([
    [200, { programs: [{ name: "refunds", kind: "program", active: 3, functions: { start: {} }, versions: [] }] }],
    [200, runBody("needs_approval", null, "pay", "Refund $42 to order 1042?")],
    [200, statusBody("needs_approval", { step: "pay", prompt: "Refund $42 to order 1042?", data: null })],
    [200, statusBody("running", null)],
    [200, statusBody("done", { status: "done", data: { refunded: 42 }, step: "end", prompt: null })],
    [200, { run_id: "r-1", lines: [{ event: "started" }, { event: "done" }] }],
  ]);
  const { slept, clock } = fakeClock();
  const rt = new Runtime({ url: `${RROTOR}/`, token: "a-first-key", transport, clock });
  assert.deepEqual((await rt.programs()).map((p) => p.name), ["refunds"]);
  const run = await rt.call("refunds", "start", { order: "1042" });
  assert.equal(run.status, "needs_approval");
  assert.equal(run.prompt, "Refund $42 to order 1042?");
  const done = await rt.wait(run, { poll: 1 }); // the person approves it elsewhere; the app waits for the end
  assert.deepEqual(done, {
    run_id: "r-1", program: "refunds", version: 3, function: "start", status: "done", seconds: 1.5,
    data: { refunded: 42 }, step: "end", prompt: null,
  });
  assert.deepEqual(await rt.log(run.run_id), [{ event: "started" }, { event: "done" }]);
  assert.deepEqual(calls.map((c) => `${c.method} ${c.url}`), [
    `GET ${RROTOR}/v1/programs`,
    `POST ${RROTOR}/v1/runs`,
    `GET ${RROTOR}/v1/runs/r-1`,
    `GET ${RROTOR}/v1/runs/r-1`,
    `GET ${RROTOR}/v1/runs/r-1`,
    `GET ${RROTOR}/v1/runs/r-1/log`,
  ]);
  assert.deepEqual(calls[1].body, { program: "refunds", function: "start", inputs: { order: "1042" } });
  for (const c of calls) assert.equal(c.headers.authorization, "Bearer a-first-key");
  assert.deepEqual(slept, [0.25, 0.5]);
});

test("continue answers a waiting run", async () => {
  const { transport, calls } = fake([[200, runBody("done", { refunded: 42 })]]);
  const rt = new Runtime({ url: RROTOR, token: "k", transport });
  const run = await rt.resume("r-1", { approved: true });
  assert.equal(run.status, "done");
  assert.equal(`${calls[0].method} ${calls[0].url}`, `POST ${RROTOR}/v1/runs/r-1/continue`);
  assert.deepEqual(calls[0].body, { answer: { approved: true } });
});

test("wait answers an ended run at once, a failed one as a Result, and gives up past its timeout", async () => {
  const { transport, calls } = fake([
    [200, statusBody("failed", { data: { code: "E_STEP", reason: "the card was refused" } })],
    ...Array.from({ length: 10 }, () => [200, statusBody("running", null)]),
  ]);
  const { clock } = fakeClock();
  const rt = new Runtime({ url: RROTOR, token: "k", transport, clock });
  const ended = runBody("done", { ok: true });
  assert.equal(await rt.wait(ended), ended);
  assert.equal(calls.length, 0);
  const failed = await rt.wait("r-1");
  assert.equal(failed.status, "failed");
  assert.deepEqual(failed.data, { code: "E_STEP", reason: "the card was refused" });
  await assert.rejects(rt.wait("r-1", { timeout: 1, poll: 0.5 }), (e) => {
    assert.ok(e instanceof RrotorError);
    assert.equal(e.code, "E_TIMEOUT");
    assert.deepEqual(e.detail, { run_id: "r-1", status: "running" });
    return true;
  });
});

const DECIDED = {
  outcome: "refund", probabilities: { refund: 0.9, deny: 0.1 }, expected_cost: 0.1, ask: false,
  receipts: [{ id: "p-1", outcome: "refund" }], model: "refunds", version: 2, ada: "ada-1-0",
};
const ran = (fn, data) => ({ run_id: "x", model: "refunds", version: 2, function: fn, status: "done", data, step: null, prompt: null, seconds: 0 });
const answers = () => [
  [200, { models: [{ name: "refunds", version: 2, precedents: 10, ada: "ada-1-0" }] }],
  [200, DECIDED],
  [200, ran("query", { sufficient: true, top: "refund" })],
  [200, ran("record", { id: "p-9", precedents: 11 })],
  [200, { id: "p-9", output: "default", value: "deny" }],
];

test("Ada models are the same calls through a Runtime and through Ada", async () => {
  const onRrotor = fake(answers());
  const onOther = fake(answers());
  const rt = new Runtime({ url: RROTOR, token: "a-runtime-key", transport: onRrotor.transport });
  assert.equal(rt.ada, rt.ada);
  assert.equal(rt.ada.url, RROTOR);
  const direct = new Ada({ url: `${OTHER}/`, key: "glyphh_ak_test", transport: onOther.transport });
  assert.equal(direct.url, OTHER);
  for (const [client, { calls }, token] of [[rt.ada, onRrotor, "a-runtime-key"], [direct, onOther, "glyphh_ak_test"]]) {
    const models = await client.models();
    assert.deepEqual(models.map((m) => m.name), ["refunds"]);
    const decided = await client.decide("refunds", { order: { total: 42 } });
    assert.equal(decided.outcome, "refund");
    assert.equal(decided.ask, false);
    const model = client.model("refunds");
    assert.equal((await model.query({ order: { total: 42 } })).data.top, "refund");
    assert.deepEqual((await model.record({ order: { total: 42 } }, "refund")).data, { id: "p-9", precedents: 11 });
    assert.deepEqual(await model.grade("p-9", "deny"), { id: "p-9", output: "default", value: "deny" });
    for (const c of calls) assert.equal(c.headers.authorization, `Bearer ${token}`);
  }
  const strip = (calls, base) => calls.map((c) => [c.method, c.url.slice(base.length), c.body]);
  const want = [
    ["GET", "/v1/models", undefined],
    ["POST", "/v1/decide", { model: "refunds", data: { order: { total: 42 } } }],
    ["POST", "/v1/runs", { model: "refunds", function: "query", inputs: { data: { order: { total: 42 } } } }],
    ["POST", "/v1/runs", { model: "refunds", function: "record", inputs: { data: { order: { total: 42 } }, outcome: "refund" } }],
    ["POST", "/v1/models/refunds/grade", { id: "p-9", value: "deny" }],
  ];
  assert.deepEqual(strip(onRrotor.calls, RROTOR), want);
  assert.deepEqual(strip(onOther.calls, OTHER), want);
});

test("a rrotor's Ada sends the token the Runtime reads, and refuses as Ada does", async () => {
  const saved = process.env.RROTOR_TOKEN;
  delete process.env.RROTOR_TOKEN;
  try {
    const dir = mkdtempSync(join(tmpdir(), "glyphh-wiring-"));
    const none = new Runtime({ url: RROTOR, tokenFile: join(dir, "missing"), transport: fake([]).transport });
    await assert.rejects(none.ada.models(), (e) => e instanceof RrotorError && e.code === "E_CONFIG");
    writeFileSync(join(dir, "token"), "from-the-file\n");
    const missing = { error: { code: "E_MODEL_MISSING", message: "There is no model named refunds here.", model: "refunds" } };
    const { transport, calls } = fake([[404, missing]]);
    const rt = new Runtime({ url: RROTOR, tokenFile: join(dir, "token"), transport });
    await assert.rejects(rt.ada.decide("refunds", { order: {} }), (e) => e instanceof ModelMissingError && e.status === 404);
    assert.equal(calls[0].headers.authorization, "Bearer from-the-file");
  } finally {
    if (saved !== undefined) process.env.RROTOR_TOKEN = saved;
  }
});
