// Tells the Discord thread that a Claude run failed, in plain English, so no
// request is dropped silently. Env: ISSUE, REASON (optional), GITHUB_TOKEN,
// DISCORD_BOT_TOKEN.

import { changesButton, intArg, loadIssue, post, retireButtons, runUrl, saveState } from "./lib.mjs";

const REASONS = {
  protected:
    "Claude's change touched parts of the site's setup that requests from Discord aren't allowed to change, so I threw it away.",
  stale: "Someone else's change to this request landed while Claude was working, so I set this attempt aside.",
};

const issueNumber = intArg(process.env.ISSUE, "issue");
const { state } = await loadIssue(issueNumber);
if (!state?.thread_id) {
  console.log("No thread to tell.");
} else {
  const why = REASONS[process.env.REASON] || "Something went wrong while Claude was working on this.";
  await retireButtons(state);
  const msg = await post(
    state,
    `${why} Nothing on the live site has changed. Click **Request changes** to try again, or let the site owner know (details for them: ${runUrl()}).`,
    changesButton(issueNumber),
  );
  await saveState(issueNumber, { buttons_message_id: msg.id });
}
