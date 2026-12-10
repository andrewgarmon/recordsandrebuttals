// After Claude's run: records what Claude said on the issue, opens the PR if
// this is the first push, and tells the Discord thread what happens next.
// The preview and the ship/change buttons come from gate.mjs once the checks
// on the pushed commit finish.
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
  answerButton,
  changesButton,
  quote,
  truncate,
} from "./lib.mjs";
import { gate } from "./gate.mjs";

const issueNumber = intArg(process.env.ISSUE, "issue");
const kind = process.env.KIND;
const pushed = process.env.PUSHED === "true";
const result = JSON.parse(process.env.RESULT || "{}");
if (!["done", "question", "declined"].includes(result.status)) throw new Error(`Claude gave no usable result: ${process.env.RESULT}`);

const { issue, state } = await loadIssue(issueNumber);
const branch = branchFor(issueNumber);
const round = kind === "answer" || kind === "feedback" ? (state.round || 1) + 1 : state.round || 1;
const base = { round, summary: result.summary, preview_path: normalisePath(result.preview_path) };

if (result.status === "question" && result.question && !(state.questions_asked > 0)) {
  await addComment(issueNumber, "question", "Claude asked (in Discord)", result.question);
  await retireButtons(state);
  const msg = await post(state, `**Claude has a question before going further:**\n${quote(result.question)}`, answerButton(issueNumber));
  await saveState(issueNumber, { ...base, questions_asked: 1, buttons_message_id: msg.id });
} else if (result.status === "declined") {
  await addComment(issueNumber, "declined", "Claude declined (in Discord)", result.summary);
  await retireButtons(state);
  const msg = await post(state, `${result.summary}\n\nYou can click **Request changes** to ask for something different.`, changesButton(issueNumber));
  await saveState(issueNumber, { ...base, buttons_message_id: msg.id });
} else {
  await addComment(issueNumber, "summary", "Claude's summary (in Discord)", result.summary);
  let pr = await openPullFor(branch);
  if (pushed && !pr) {
    pr = await gh("/pulls", {
      method: "POST",
      token: process.env.PR_TOKEN,
      body: {
        title: issue.title,
        head: branch,
        base: "main",
        body: `Requested on Discord by ${state.requester}. Closes #${issueNumber}.\n\n${result.summary}\n\nShip it or ask for changes from the Discord thread. The conversation is on #${issueNumber}.`,
      },
    });
  }
  await saveState(issueNumber, { ...base, pr: pr?.number ?? state.pr ?? null });
  if (pushed) {
    await post(state, "Claude has made the change. I'm building a preview now and will post it here in a few minutes.");
  } else if (pr) {
    // Nothing new to build: show the current preview again with this summary.
    await post(state, "Claude didn't need to change anything further.");
    await gate(issueNumber, { force: true });
  } else {
    await retireButtons(state);
    const msg = await post(state, `${result.summary}\n\n(Nothing on the site needed to change.)`, changesButton(issueNumber));
    await saveState(issueNumber, { buttons_message_id: msg.id });
  }
}

function normalisePath(p) {
  const s = truncate(p || "/", 200);
  return /^\/[A-Za-z0-9\-._~/?=&%#]*$/.test(s) ? s : "/";
}
