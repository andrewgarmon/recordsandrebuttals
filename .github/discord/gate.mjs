// Runs when a check finishes on a discord/issue-N branch (discord-gate.yml), or
// from publish.mjs. Once every required check on the PR's head commit has
// finished, it posts exactly one message for that commit:
//   - all passed: Claude's summary, the preview URL (read off Cloudflare's
//     Workers Builds check) and the ship / request-changes buttons;
//   - something failed: the failure goes on the issue for Claude, and Claude
//     gets one try to fix it per round of feedback; if that fails too, the
//     thread is told in plain English.
// While checks are still running it does nothing; the next check to finish
// runs it again.
//
// Usage: node gate.mjs --branch discord/issue-12   (or --issue 12)
// Env: GITHUB_TOKEN (checks, actions and issues read; issues write; contents
// write for the fix dispatch), DISCORD_BOT_TOKEN, WORKERS_SUBDOMAIN.

import { pathToFileURL } from "node:url";
import {
  WORKERS_BUILDS,
  addComment,
  branchFor,
  changesButton,
  dispatch,
  evaluateChecks,
  gh,
  ghAll,
  issueFromBranch,
  loadIssue,
  openPullFor,
  post,
  previewUrlFromBranch,
  previewUrlFromCheck,
  requiredChecks,
  retireButtons,
  reviewButtons,
  saveState,
} from "./lib.mjs";

export async function gate(issueNumber, { force = false } = {}) {
  const { issue, state } = await loadIssue(issueNumber);
  if (!state || issue.state !== "open") return log("not an open Discord request");
  const branch = branchFor(issueNumber);
  const pr = await openPullFor(branch);
  if (!pr) return log("no open PR");
  const sha = pr.head.sha;
  if (!force && state.handled_sha === sha) return log(`already posted for ${sha}`);

  const runs = await ghAll(`/commits/${sha}/check-runs`);
  const { pending, failed } = evaluateChecks(runs, await requiredChecks());
  if (pending.length) return log(`waiting for: ${pending.join(", ")}`);

  if (failed.length) return onFailure(issueNumber, state, pr, failed);

  const subdomain = process.env.WORKERS_SUBDOMAIN;
  const cf = runs.find((r) => WORKERS_BUILDS.test(r.name));
  const worker = /services\/view\/([^/]+)\//.exec(cf?.details_url || "")?.[1] || "recordsandrebuttals";
  const preview = previewUrlFromCheck(cf, subdomain) || previewUrlFromBranch(branch, worker, subdomain);
  const page = `${preview}${state.preview_path && state.preview_path !== "/" ? state.preview_path : ""}`;

  await retireButtons(state);
  const msg = await post(
    state,
    `**Ready to look at.** ${state.summary || ""}\n\nPreview: ${page}\n\nNothing is live yet. Click **Looks good, ship it** to put it on the real site, or **Request changes**.`,
    reviewButtons(issueNumber, pr.number, sha, page),
  );
  await saveState(issueNumber, { handled_sha: sha, buttons_message_id: msg.id, pr: pr.number });
}

async function onFailure(issueNumber, state, pr, failed) {
  const sha = pr.head.sha;
  const names = [...new Set(failed.map((r) => r.name))];
  const details = [];
  for (const run of failed) {
    const job = /\/job\/(\d+)/.exec(run.details_url || "")?.[1];
    let tail = run.output?.summary || run.output?.title || "";
    if (job) {
      const logText = await gh(`/actions/jobs/${job}/logs`, { raw: true, allowError: true });
      if (logText) tail = logText.split("\n").slice(-80).join("\n");
    }
    details.push(`${run.name}: ${run.conclusion}\n${tail}`.trim());
  }
  await addComment(
    issueNumber,
    "ci",
    `Checks failed on ${sha.slice(0, 7)}: ${names.join(", ")}`,
    "```\n" + details.join("\n\n").replace(/```/g, "'''").slice(-12000) + "\n```",
  );

  const round = state.round || 1;
  await retireButtons(state);
  if (state.fix_round !== round) {
    await post(state, "The preview didn't build cleanly (one of the site's automatic checks failed). Claude is taking one more pass to fix it.");
    await saveState(issueNumber, { handled_sha: sha, fix_round: round, buttons_message_id: null });
    await dispatch(issueNumber, "fix");
  } else {
    const msg = await post(
      state,
      `Claude couldn't get this change to pass the site's automatic checks, so there's nothing safe to ship. Nothing on the live site has changed. You can click **Request changes** to try a different approach, or ask the site owner to take a look (${pr.html_url}).`,
      changesButton(issueNumber),
    );
    await saveState(issueNumber, { handled_sha: sha, buttons_message_id: msg.id });
  }
}

function log(msg) {
  console.log(`gate: ${msg}`);
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const args = process.argv.slice(2);
  const flag = (name) => args[args.indexOf(name) + 1];
  const issueNumber = args.includes("--branch") ? issueFromBranch(flag("--branch")) : Number(flag("--issue"));
  if (!issueNumber) {
    log("not a Discord request branch");
  } else {
    await gate(issueNumber, { force: args.includes("--force") });
  }
}
