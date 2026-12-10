// After Claude's run: posts Claude's reply in the Discord thread (with a Reply
// button), records it on the issue, and opens the PR the first time Claude
// changes something. When there's a change, gate.mjs posts its preview and the
// Ship it button once the checks on it finish.
//
// Env: ISSUE, KIND, RESULT (Claude's structured output), PUSHED ("true" if a
// commit was pushed), GITHUB_TOKEN (issues), PR_TOKEN (opens the PR, so CI
// runs on it), DISCORD_BOT_TOKEN.

import {
  addComment,
  branchFor,
  gh,
  intArg,
  loadIssue,
  openPullFor,
  post,
  retireButtons,
  saveState,
  threadButtons,
  truncate,
} from "./lib.mjs";

const issueNumber = intArg(process.env.ISSUE, "issue");
const kind = process.env.KIND;
const pushed = process.env.PUSHED === "true";
const result = JSON.parse(process.env.RESULT || "{}");
if (!result.reply) throw new Error(`Claude gave no reply: ${process.env.RESULT}`);

const { issue, state } = await loadIssue(issueNumber);
const branch = branchFor(issueNumber);

await addComment(issueNumber, "claude", "Claude (in Discord)", result.reply);

let pr = await openPullFor(branch);
if (pushed && !pr) {
  pr = await gh("/pulls", {
    method: "POST",
    token: process.env.PR_TOKEN,
    body: {
      title: issue.title,
      head: branch,
      base: "main",
      body: `Asked for on Discord by ${state.requester}. Closes #${issueNumber}, which has the whole conversation.\n\nShip it, or keep talking to Claude, from the Discord thread.`,
    },
  });
}

await retireButtons(state);
let msg;
if (pushed) {
  msg = await post(state, `${result.reply}\n\n*Building a preview of this now. I'll post the link here in a few minutes.*`, threadButtons(issueNumber));
} else {
  // Nothing new to build: keep offering the current preview if it passed.
  const green = pr && state.green_sha === pr.head.sha;
  msg = await post(
    state,
    result.reply,
    threadButtons(issueNumber, green ? { pr: pr.number, sha: pr.head.sha, previewUrl: state.preview_url } : null),
  );
}

await saveState(issueNumber, {
  // Each message from a person starts a round; a failed build gets one fix run per round.
  round: kind === "reply" ? (state.round || 1) + 1 : state.round || 1,
  ...(pushed ? { preview_path: normalisePath(result.preview_path) } : {}),
  pr: pr?.number ?? state.pr ?? null,
  buttons_message_id: msg.id,
});

function normalisePath(p) {
  const s = truncate(p || "/", 200);
  return /^\/[A-Za-z0-9\-._~/?=&%#]*$/.test(s) ? s : "/";
}
