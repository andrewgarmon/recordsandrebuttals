// Discord interactions endpoint for /claude (see README: "Discord → Claude").
//
// Discord gives us 3 seconds to answer an interaction, so every handler
// answers at once and does the slow part (GitHub, starting threads) in
// ctx.waitUntil. Anything that goes wrong there is posted back to Discord in
// plain English rather than dropped.
//
// Secrets (npx wrangler secret put NAME, from discord-bot/):
//   DISCORD_PUBLIC_KEY, DISCORD_APPLICATION_ID, DISCORD_GUILD_ID,
//   DISCORD_BOT_TOKEN, GITHUB_TOKEN (fine-grained PAT, this repo only)
// Var (wrangler.jsonc): GITHUB_REPO

import {
  LABEL,
  SITE_URL,
  branchFor,
  clip,
  comment,
  disabled,
  mdEscape,
  newIssueBody,
  parseCustomId,
  parseState,
  quote,
  textModal,
  truncate,
  NO_MENTIONS,
} from "./shared.js";

const PING = 1;
const APPLICATION_COMMAND = 2;
const MESSAGE_COMPONENT = 3;
const MODAL_SUBMIT = 5;

const PONG = 1;
const CHANNEL_MESSAGE = 4;
const DEFERRED_CHANNEL_MESSAGE = 5;

const THREAD_TYPES = new Set([10, 11, 12]);
const EPHEMERAL = 64;

export default {
  async fetch(request, env, ctx) {
    if (request.method !== "POST") return new Response("Not found", { status: 404 });

    const body = await request.text();
    const ok = await verifySignature(
      env.DISCORD_PUBLIC_KEY,
      request.headers.get("X-Signature-Ed25519"),
      request.headers.get("X-Signature-Timestamp"),
      body,
    );
    if (!ok) return new Response("Bad signature", { status: 401 });

    const interaction = JSON.parse(body);
    if (interaction.type === PING) return json({ type: PONG });

    // Only the home server. DMs and other servers get a polite no.
    if (!interaction.guild_id || interaction.guild_id !== env.DISCORD_GUILD_ID) {
      return json(reply("This bot only works in its home server.", { ephemeral: true }));
    }

    const api = clients(env);
    try {
      switch (interaction.type) {
        case APPLICATION_COMMAND:
          return json(onCommand(interaction, api, ctx));
        case MESSAGE_COMPONENT:
          return json(await onButton(interaction, api, ctx));
        case MODAL_SUBMIT:
          return json(onModal(interaction, api, ctx));
        default:
          return json(reply("I don't know how to handle that.", { ephemeral: true }));
      }
    } catch (err) {
      console.error(err);
      return json(reply(`Sorry, something went wrong on my end: ${plain(err)}`, { ephemeral: true }));
    }
  },
};

// ---- /claude <request> -----------------------------------------------------

function onCommand(interaction, api, ctx) {
  if (interaction.data?.name !== "claude") return reply("Unknown command.", { ephemeral: true });
  const request = String(interaction.data.options?.find((o) => o.name === "request")?.value ?? "").trim();
  if (!request) return reply("Tell me what you'd like changed, e.g. `/claude add a page listing every album we've scored`.", { ephemeral: true });

  const name = displayName(interaction);
  ctx.waitUntil(startRequest(interaction, api, request, name));
  return reply(`**${mdEscape(name)}** asked Claude:\n${quote(clip(request, 1700))}\n\nOn it. Follow along in the thread.`);
}

async function startRequest(interaction, api, request, name) {
  let threadId = null;
  try {
    if (THREAD_TYPES.has(interaction.channel?.type)) {
      threadId = interaction.channel_id; // already in a thread: use it
    } else {
      const original = await api.webhook(interaction, "GET", "/messages/@original");
      const thread = await api.discord("POST", `/channels/${interaction.channel_id}/messages/${original.id}/threads`, {
        name: truncate(request, 90) || "Claude request",
        auto_archive_duration: 10080,
      });
      threadId = thread.id;
    }

    const state = { v: 1, thread_id: threadId, guild_id: interaction.guild_id, requester: name, request, round: 1 };
    const issue = await api.github("POST", "/issues", {
      title: `Discord: ${truncate(request, 80)}`,
      body: newIssueBody(state),
      labels: [LABEL],
    });
    await api.dispatch(issue.number, "request");
    await api.post(threadId, "Claude is working on it. This usually takes 5 to 15 minutes, and I'll post here when there's something to look at.");
  } catch (err) {
    console.error(err);
    const msg = `Sorry, I couldn't start on that: ${plain(err)} Try again in a bit, or let the site owner know.`;
    if (threadId) await api.post(threadId, msg).catch(console.error);
    else await api.webhook(interaction, "POST", "", { content: msg, allowed_mentions: NO_MENTIONS }).catch(console.error);
  }
}

// ---- Buttons -----------------------------------------------------------------

async function onButton(interaction, api, ctx) {
  const id = parseCustomId(interaction.data?.custom_id);
  if (!id) return reply("That button doesn't do anything any more.", { ephemeral: true });

  if (id.action === "answer") {
    return textModal(`answer-modal:${id.issue}`, "Answer Claude", "Your answer", "Type your answer to Claude's question");
  }
  if (id.action === "changes") {
    return textModal(`changes-modal:${id.issue}`, "Request changes", "What should change?", "e.g. make the list sort by score, highest first");
  }
  if (id.action === "ship") {
    ctx.waitUntil(ship(interaction, api, id));
    return { type: DEFERRED_CHANNEL_MESSAGE };
  }
  return reply("That button doesn't do anything any more.", { ephemeral: true });
}

async function ship(interaction, api, { issue, pr, sha }) {
  const name = displayName(interaction);
  const done = (content) => api.webhook(interaction, "PATCH", "/messages/@original", { content, allowed_mentions: NO_MENTIONS });
  try {
    const { state, iss } = await api.requestIssue(issue, interaction.channel_id);
    const pull = await api.github("GET", `/pulls/${pr}`);
    if (pull.head.ref !== branchFor(issue)) throw new Plain("that button doesn't belong to this request.");
    if (pull.merged) return void (await done("This change is already shipped."));
    if (pull.state !== "open") return void (await done("This change was closed without shipping, so there's nothing to ship."));
    if (pull.head.sha !== sha) {
      return void (await done("There's a newer version of this change than the one you clicked. Use the buttons on the latest preview."));
    }

    const res = await api.github(
      "PUT",
      `/pulls/${pr}/merge`,
      {
        merge_method: "squash",
        sha,
        commit_title: `${iss.title.replace(/^Discord: /, "")} (#${pr})`,
        commit_message: `Requested on Discord by ${state.requester}; shipped by ${name}.\n\nCloses #${issue}`,
      },
      { allowError: true },
    );
    if (!res.ok) return void (await done(mergeRefusal(res.status, res.data?.message)));

    await disableButtons(api, interaction);
    await api.github("DELETE", `/git/refs/heads/${branchFor(issue)}`, undefined, { allowError: true });
    await api.github("POST", `/issues/${issue}/comments`, { body: comment("shipped", `Shipped by ${name} (via Discord)`, `Merged as #${pr}.`) });
    await done(`**Shipped** by ${mdEscape(name)}. It'll be live at ${SITE_URL} in a minute or two.`);
  } catch (err) {
    console.error(err);
    await done(`Sorry, I couldn't ship it: ${plain(err)} Nothing has changed on the live site.`).catch(console.error);
  }
}

function mergeRefusal(status, message = "") {
  const m = message.toLowerCase();
  if (status === 409) return "There's a newer version of this change than the one you clicked. Use the buttons on the latest preview. Nothing was shipped.";
  if (m.includes("conflict") || m.includes("not mergeable")) {
    return "This change clashes with something else that shipped since it was made, so I couldn't ship it. Click **Request changes** and say \"bring it up to date\", and Claude will sort it out.";
  }
  if (m.includes("status check") || m.includes("required") || m.includes("rule")) {
    return "GitHub won't ship this yet because the site's checks haven't all passed. Nothing was shipped. Wait for the next preview, or click **Request changes**.";
  }
  return `GitHub wouldn't ship this (${message || `error ${status}`}). Nothing was shipped; let the site owner know.`;
}

// ---- Modals (answer / request changes) ----------------------------------------

function onModal(interaction, api, ctx) {
  const id = parseCustomId(interaction.data?.custom_id);
  if (!id || !["answer-modal", "changes-modal"].includes(id.action)) {
    return reply("That form doesn't do anything any more.", { ephemeral: true });
  }
  const text = String(interaction.data.components?.[0]?.components?.[0]?.value ?? "").trim();
  if (!text) return reply("That was empty, so I didn't send anything.", { ephemeral: true });

  const name = displayName(interaction);
  const isAnswer = id.action === "answer-modal";
  ctx.waitUntil(sendFollowUp(interaction, api, id.issue, isAnswer ? "answer" : "feedback", text, name));
  return reply(`**${mdEscape(name)}** ${isAnswer ? "answered" : "asked for changes"}:\n${quote(clip(text, 1700))}\n\nGot it. Claude is on it.`);
}

async function sendFollowUp(interaction, api, issue, kind, text, name) {
  try {
    const { iss } = await api.requestIssue(issue, interaction.channel_id);
    if (iss.state !== "open") throw new Plain("this request is already finished. Start a new one with /claude.");
    await disableButtons(api, interaction);
    const heading = kind === "answer" ? `Answer from ${name} (via Discord)` : `Change request from ${name} (via Discord)`;
    await api.github("POST", `/issues/${issue}/comments`, { body: comment(kind, heading, text) });
    await api.dispatch(issue, kind);
  } catch (err) {
    console.error(err);
    await api
      .webhook(interaction, "POST", "", { content: `Sorry, I couldn't pass that on: ${plain(err)}`, allowed_mentions: NO_MENTIONS })
      .catch(console.error);
  }
}

// ---- Helpers ---------------------------------------------------------------------

async function disableButtons(api, interaction) {
  const msg = interaction.message;
  if (!msg?.id || !msg.components?.length) return;
  await api
    .discord("PATCH", `/channels/${msg.channel_id || interaction.channel_id}/messages/${msg.id}`, { components: disabled(msg.components) })
    .catch(console.error); // cosmetic: never fail the action over it
}

function displayName(interaction) {
  const m = interaction.member;
  return m?.nick || m?.user?.global_name || m?.user?.username || "someone";
}

function reply(content, { ephemeral = false } = {}) {
  return { type: CHANNEL_MESSAGE, data: { content, allowed_mentions: NO_MENTIONS, ...(ephemeral ? { flags: EPHEMERAL } : {}) } };
}

function json(data) {
  return new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json" } });
}

// An error whose message is already fit for the thread.
class Plain extends Error {}

function plain(err) {
  if (err instanceof Plain) return err.message.replace(/^./, (c) => c.toUpperCase());
  return "something went wrong talking to GitHub or Discord.";
}

export async function verifySignature(publicKeyHex, signatureHex, timestamp, body) {
  if (!publicKeyHex || !signatureHex || !timestamp) return false;
  try {
    const key = await crypto.subtle.importKey("raw", hex(publicKeyHex), { name: "Ed25519" }, false, ["verify"]);
    return await crypto.subtle.verify("Ed25519", key, hex(signatureHex), new TextEncoder().encode(timestamp + body));
  } catch {
    return false;
  }
}

function hex(s) {
  if (!/^(?:[0-9a-f]{2})+$/i.test(s)) throw new Error("bad hex");
  return new Uint8Array(s.match(/../g).map((b) => parseInt(b, 16)));
}

// ---- API clients -------------------------------------------------------------------

function clients(env) {
  const repo = env.GITHUB_REPO;

  async function github(method, path, body, { allowError = false } = {}) {
    const res = await fetch(`https://api.github.com/repos/${repo}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "recordsandrebuttals-discord-bot",
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await res.text();
    const data = text ? JSON.parse(text) : null;
    if (allowError) return { ok: res.ok, status: res.status, data };
    if (!res.ok) throw new Error(`GitHub ${method} ${path}: ${res.status} ${text.slice(0, 300)}`);
    return data;
  }

  async function discord(method, path, body) {
    const res = await fetch(`https://discord.com/api/v10${path}`, {
      method,
      headers: {
        Authorization: `Bot ${env.DISCORD_BOT_TOKEN}`,
        "Content-Type": "application/json",
        "User-Agent": "DiscordBot (https://github.com/andrewgarmon/recordsandrebuttals, 1)",
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await res.text();
    if (!res.ok) throw new Error(`Discord ${method} ${path}: ${res.status} ${text.slice(0, 300)}`);
    return text ? JSON.parse(text) : null;
  }

  // Interaction webhooks need no bot token; they work for 15 minutes.
  async function webhook(interaction, method, suffix, body) {
    const res = await fetch(`https://discord.com/api/v10/webhooks/${env.DISCORD_APPLICATION_ID}/${interaction.token}${suffix}`, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await res.text();
    if (!res.ok) throw new Error(`Discord webhook ${method} ${suffix}: ${res.status} ${text.slice(0, 300)}`);
    return text ? JSON.parse(text) : null;
  }

  return {
    github,
    discord,
    webhook,
    post: (channelId, content, components) =>
      discord("POST", `/channels/${channelId}/messages`, { content: clip(content), components, allowed_mentions: NO_MENTIONS }),
    dispatch: (issue, kind) => github("POST", "/dispatches", { event_type: "discord-claude", client_payload: { issue, kind } }),
    // The issue a button or form points at, checked against the thread it was used in.
    async requestIssue(issue, channelId) {
      const iss = await github("GET", `/issues/${issue}`);
      const state = parseState(iss.body);
      const labelled = (iss.labels || []).some((l) => (l.name || l) === LABEL);
      if (!state || !labelled || iss.pull_request) throw new Plain("I couldn't find the request this belongs to.");
      if (state.thread_id !== channelId) throw new Plain("that button belongs to a different thread.");
      return { iss, state };
    },
  };
}
