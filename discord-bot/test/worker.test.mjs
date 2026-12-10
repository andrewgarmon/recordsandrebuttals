import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { parseState } from "../src/shared.js";

const keys = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
const publicHex = Buffer.from(await crypto.subtle.exportKey("raw", keys.publicKey)).toString("hex");

const env = {
  DISCORD_PUBLIC_KEY: publicHex,
  DISCORD_APPLICATION_ID: "app",
  DISCORD_GUILD_ID: "guild",
  DISCORD_BOT_TOKEN: "bot",
  GITHUB_TOKEN: "gh",
  GITHUB_REPO: "o/r",
};

async function signed(payload, { tamper = false } = {}) {
  const body = JSON.stringify(payload);
  const ts = "1700000000";
  const sig = Buffer.from(await crypto.subtle.sign("Ed25519", keys.privateKey, new TextEncoder().encode(ts + body))).toString("hex");
  return new Request("https://bot/", {
    method: "POST",
    headers: { "X-Signature-Ed25519": sig, "X-Signature-Timestamp": ts },
    body: tamper ? body.replace("}", ',"x":1}') : body,
  });
}

// A fake GitHub + Discord. Routes are "METHOD url-suffix" → response body.
let calls, routes, pending;
const ctx = { waitUntil: (p) => pending.push(p) };
beforeEach(() => {
  calls = [];
  pending = [];
  routes = {};
  globalThis.fetch = async (url, init = {}) => {
    const method = init.method || "GET";
    calls.push({ method, url: String(url), body: init.body ? JSON.parse(init.body) : undefined });
    const key = Object.keys(routes).find((k) => {
      const [m, suffix] = k.split(" ");
      return m === method && String(url).endsWith(suffix);
    });
    const r = key ? routes[key] : {};
    const status = r?.__status || 200;
    return new Response(JSON.stringify(r?.__body ?? r), { status });
  };
});
const settle = () => Promise.all(pending);
const call = async (payload, opts) => (await worker.fetch(await signed(payload, opts), env, ctx));
const member = { nick: "Sam", user: { username: "sam" } };

test("rejects bad signatures", async () => {
  const res = await call({ type: 1 }, { tamper: true });
  assert.equal(res.status, 401);
});

test("answers PING", async () => {
  assert.deepEqual(await (await call({ type: 1 })).json(), { type: 1 });
});

test("refuses other servers and DMs", async () => {
  for (const guild_id of ["elsewhere", undefined]) {
    const out = await (await call({ type: 2, guild_id, data: { name: "claude" } })).json();
    assert.equal(out.data.flags, 64);
    assert.match(out.data.content, /home server/);
  }
  assert.equal(calls.length, 0);
});

test("/claude acknowledges, starts a thread, files the issue and dispatches", async () => {
  routes["GET /messages/@original"] = { id: "msg1" };
  routes["POST /channels/chan/messages/msg1/threads"] = { id: "thread1" };
  routes["POST /repos/o/r/issues"] = { number: 9 };
  const res = await call({
    type: 2,
    guild_id: "guild",
    channel_id: "chan",
    channel: { type: 0 },
    token: "tok",
    member,
    data: { name: "claude", options: [{ name: "request", value: "add a page of every album @everyone" }] },
  });
  const out = await res.json();
  assert.equal(out.type, 4);
  assert.deepEqual(out.data.allowed_mentions, { parse: [] });
  await settle();
  const issue = calls.find((c) => c.url.endsWith("/repos/o/r/issues"));
  const state = parseState(issue.body.body);
  assert.equal(state.thread_id, "thread1");
  assert.equal(state.request, "add a page of every album @everyone");
  assert.deepEqual(issue.body.labels, ["discord"]);
  const dispatch = calls.find((c) => c.url.endsWith("/dispatches"));
  assert.deepEqual(dispatch.body.client_payload, { issue: 9, kind: "request" });
  assert.ok(calls.some((c) => c.url.endsWith("/channels/thread1/messages")));
});

test("/claude reports a GitHub failure in plain English", async () => {
  routes["GET /messages/@original"] = { id: "msg1" };
  routes["POST /channels/chan/messages/msg1/threads"] = { id: "thread1" };
  routes["POST /repos/o/r/issues"] = { __status: 500, __body: { message: "boom" } };
  await call({ type: 2, guild_id: "guild", channel_id: "chan", channel: { type: 0 }, token: "t", member, data: { name: "claude", options: [{ name: "request", value: "x" }] } });
  await settle();
  const msg = calls.filter((c) => c.url.endsWith("/channels/thread1/messages")).at(-1);
  assert.match(msg.body.content, /couldn't start/);
});

const issueBody = (thread) => `<!-- discord-bot-state\n${JSON.stringify({ v: 1, thread_id: thread, requester: "Sam", request: "x" })}\n-->\nbody`;

test("Request changes opens a modal, and the modal files feedback and dispatches", async () => {
  const modal = await (await call({ type: 3, guild_id: "guild", channel_id: "thread1", member, data: { custom_id: "changes:9" } })).json();
  assert.equal(modal.type, 9);
  assert.equal(modal.data.custom_id, "changes-modal:9");

  routes["GET /repos/o/r/issues/9"] = { state: "open", labels: [{ name: "discord" }], body: issueBody("thread1"), title: "Discord: x" };
  const out = await (
    await call({
      type: 5,
      guild_id: "guild",
      channel_id: "thread1",
      member,
      token: "t",
      message: { id: "m5", channel_id: "thread1", components: [{ type: 1, components: [{ type: 2, style: 2, custom_id: "changes:9" }] }] },
      data: { custom_id: "changes-modal:9", components: [{ type: 1, components: [{ custom_id: "text", value: "make it blue" }] }] },
    })
  ).json();
  assert.equal(out.type, 4);
  await settle();
  const c = calls.find((x) => x.url.endsWith("/issues/9/comments"));
  assert.match(c.body.body, /^<!-- discord-bot:feedback -->/);
  assert.match(c.body.body, /make it blue/);
  assert.deepEqual(calls.find((x) => x.url.endsWith("/dispatches")).body.client_payload, { issue: 9, kind: "feedback" });
  assert.equal(calls.find((x) => x.method === "PATCH" && x.url.endsWith("/messages/m5")).body.components[0].components[0].disabled, true);
});

test("buttons from another thread are refused", async () => {
  routes["GET /repos/o/r/issues/9"] = { state: "open", labels: [{ name: "discord" }], body: issueBody("other"), title: "Discord: x" };
  await call({ type: 5, guild_id: "guild", channel_id: "thread1", member, token: "t", data: { custom_id: "answer-modal:9", components: [{ type: 1, components: [{ value: "yes" }] }] } });
  await settle();
  assert.ok(!calls.some((x) => x.url.endsWith("/dispatches")));
  assert.match(calls.at(-1).body.content, /different thread/);
});

const sha = "c".repeat(40);
const shipPayload = { type: 3, guild_id: "guild", channel_id: "thread1", member, token: "t", message: { id: "m1", channel_id: "thread1", components: [] }, data: { custom_id: `ship:9:4:${sha}` } };

test("Ship it squash-merges the exact commit that was previewed", async () => {
  routes["GET /repos/o/r/issues/9"] = { state: "open", labels: [{ name: "discord" }], body: issueBody("thread1"), title: "Discord: add a page" };
  routes["GET /repos/o/r/pulls/4"] = { state: "open", merged: false, head: { sha, ref: "discord/issue-9" } };
  routes["PUT /repos/o/r/pulls/4/merge"] = { merged: true };
  const out = await (await call(shipPayload)).json();
  assert.equal(out.type, 5);
  await settle();
  const merge = calls.find((c) => c.method === "PUT");
  assert.equal(merge.body.merge_method, "squash");
  assert.equal(merge.body.sha, sha);
  assert.match(merge.body.commit_message, /Closes #9/);
  assert.match(calls.find((c) => c.method === "PATCH" && c.url.includes("@original")).body.content, /Shipped/);
});

test("Ship it refuses when the PR has moved on, and explains a failed check", async () => {
  routes["GET /repos/o/r/issues/9"] = { state: "open", labels: [{ name: "discord" }], body: issueBody("thread1"), title: "Discord: x" };
  routes["GET /repos/o/r/pulls/4"] = { state: "open", merged: false, head: { sha: "d".repeat(40), ref: "discord/issue-9" } };
  await call(shipPayload);
  await settle();
  assert.ok(!calls.some((c) => c.method === "PUT"));
  assert.match(calls.at(-1).body.content, /newer version/);

  calls.length = 0;
  pending.length = 0;
  routes["GET /repos/o/r/pulls/4"] = { state: "open", merged: false, head: { sha, ref: "discord/issue-9" } };
  routes["PUT /repos/o/r/pulls/4/merge"] = { __status: 405, __body: { message: "Repository rule violations found\n\nRequired status check \"smoke\" is failing." } };
  await call(shipPayload);
  await settle();
  assert.match(calls.at(-1).body.content, /checks haven't all passed/);
});
