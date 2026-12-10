// Shared by the Discord Worker (src/index.js) and the GitHub Actions scripts
// (.github/discord/*.mjs). Pure functions only: no Worker or Node APIs.
//
// One GitHub issue per Discord request is the source of truth. Its body holds
// a hidden state block (thread, PR, what has been posted) and its comments hold
// the conversation: the request, Claude's question and the answer, each round
// of feedback, and build failures.

export const LABEL = "discord";
export const BRANCH_PREFIX = "discord/issue-";
export const SITE_URL = "https://recordsandrebuttals.com";

// Paths a Discord request may never change. The workflow throws away any
// change that touches one (.github/workflows/discord-claude.yml), whatever
// Claude says. The build files are here too: Cloudflare runs them, with its
// own credentials, on every branch push.
export const PROTECTED_PATHS = [
  ".github/",
  "discord-bot/",
  "scripts/",
  "CLAUDE.md",
  "wrangler.jsonc",
  "pyproject.toml",
  "uv.lock",
];

export function isProtected(path) {
  return PROTECTED_PATHS.some((p) => (p.endsWith("/") ? path.startsWith(p) : path === p));
}

export function branchFor(issue) {
  return `${BRANCH_PREFIX}${issue}`;
}

export function issueFromBranch(branch) {
  const m = /^discord\/issue-(\d+)$/.exec(branch || "");
  return m ? Number(m[1]) : null;
}

// ---- State block in the issue body -------------------------------------

const STATE_RE = /<!-- discord-bot-state\n([\s\S]*?)\n-->/;

// "<" and ">" are escaped so nothing in the state (a requester's name, the
// request text) can close the HTML comment early.
function encodeState(state) {
  return JSON.stringify(state).replace(/</g, "\\u003c").replace(/>/g, "\\u003e");
}

export function parseState(body) {
  const m = STATE_RE.exec(body || "");
  if (!m) return null;
  try {
    return JSON.parse(m[1]);
  } catch {
    return null;
  }
}

export function withState(body, state) {
  const block = `<!-- discord-bot-state\n${encodeState(state)}\n-->`;
  return STATE_RE.test(body) ? body.replace(STATE_RE, () => block) : `${block}\n${body}`;
}

export function newIssueBody(state) {
  return withState(
    [
      `**Requested on Discord by ${mdEscape(state.requester)}**`,
      "",
      quote(state.request),
      "",
      "---",
      "_Made with `/claude` in Discord. Answers and feedback from the Discord thread are added here as comments, and Claude reads this whole issue on every run. Leave the hidden state block above alone._",
    ].join("\n"),
    state,
  );
}

// ---- Conversation comments ------------------------------------------------

// Kinds: answer, feedback (people, via the Worker); question, summary,
// declined, ci, shipped (the bot).
export const COMMENT_RE = /^<!-- discord-bot:([a-z]+) -->\n/;

export function comment(kind, heading, text) {
  return `<!-- discord-bot:${kind} -->\n**${heading}**\n\n${quote(text)}`;
}

export function commentKind(body) {
  const m = COMMENT_RE.exec(body || "");
  return m ? m[1] : null;
}

// ---- Discord components -----------------------------------------------------

// custom_id formats (Discord allows 100 characters):
//   answer:<issue>            opens the answer modal
//   changes:<issue>           opens the feedback modal
//   ship:<issue>:<pr>:<sha>   merges the PR, only if its head is still <sha>
//   answer-modal:<issue>, changes-modal:<issue>   the modals' submits
export function parseCustomId(id) {
  const [action, ...rest] = String(id || "").split(":");
  const issue = Number(rest[0]);
  if (!Number.isInteger(issue) || issue <= 0) return null;
  if (action === "ship") {
    const pr = Number(rest[1]);
    const sha = rest[2];
    if (!Number.isInteger(pr) || pr <= 0 || !/^[0-9a-f]{40}$/.test(sha || "")) return null;
    return { action, issue, pr, sha };
  }
  if (["answer", "changes", "answer-modal", "changes-modal"].includes(action)) return { action, issue };
  return null;
}

const row = (...components) => ({ type: 1, components });

export function answerButton(issue) {
  return [row({ type: 2, style: 1, label: "Answer", custom_id: `answer:${issue}` })];
}

export function changesButton(issue) {
  return [row({ type: 2, style: 2, label: "Request changes", custom_id: `changes:${issue}` })];
}

export function reviewButtons(issue, pr, sha, previewUrl) {
  const buttons = [
    { type: 2, style: 3, label: "Looks good, ship it", custom_id: `ship:${issue}:${pr}:${sha}` },
    { type: 2, style: 2, label: "Request changes", custom_id: `changes:${issue}` },
  ];
  if (previewUrl) buttons.push({ type: 2, style: 5, label: "Open preview", url: previewUrl });
  return [row(...buttons)];
}

// The same rows with every clickable button switched off (link buttons stay).
export function disabled(components) {
  return (components || []).map((r) => ({
    ...r,
    components: (r.components || []).map((c) => (c.type === 2 && c.style !== 5 ? { ...c, disabled: true } : c)),
  }));
}

export function textModal(customId, title, label, placeholder) {
  return {
    type: 9,
    data: {
      custom_id: customId,
      title,
      components: [
        row({ type: 4, custom_id: "text", label, style: 2, min_length: 1, max_length: 1500, required: true, placeholder }),
      ],
    },
  };
}

// ---- Text helpers -----------------------------------------------------------

export function truncate(text, n) {
  const s = String(text ?? "").replace(/\s+/g, " ").trim();
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

export function quote(text) {
  return String(text ?? "")
    .split("\n")
    .map((l) => `> ${l}`)
    .join("\n");
}

export function mdEscape(text) {
  return String(text ?? "").replace(/([\\`*_~|>#[\]()<])/g, "\\$1");
}

// Discord messages are capped at 2000 characters.
export function clip(text, n = 1900) {
  const s = String(text ?? "");
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

// Never ping anyone from bot messages, whatever the text says.
export const NO_MENTIONS = { parse: [] };
