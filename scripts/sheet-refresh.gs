/**
 * Refreshes recordsandrebuttals.com whenever the club sheet changes.
 *
 * Paste this into the sheet's Apps Script editor (Extensions > Apps Script),
 * add the GitHub token as a script property, and run setup() once. See
 * "Refresh when the sheet changes" in the repository README.
 *
 * Each change starts the "Refresh club data" GitHub Action. Edits come in
 * bursts (a row of scores is ten edits), so it starts at most one run per
 * MIN_GAP_MINUTES: changes inside that window are picked up by one follow-up
 * run when the window ends, so the last edit is never missed.
 */

const REPO = "andrewgarmon/recordsandrebuttals";
const WORKFLOW = "refresh-data.yml";
const MIN_GAP_MINUTES = 2;

/** Run once by hand: installs the change trigger and checks the token. */
function setup() {
  deleteTriggers_("onSheetChange");
  ScriptApp.newTrigger("onSheetChange").forSpreadsheet(SpreadsheetApp.getActive()).onChange().create();
  startRefresh_();
  props_().setProperty("lastRun", String(Date.now()));
  Logger.log("Set up. A refresh just started: check the repository's Actions tab.");
}

/** Installed trigger: any edit, paste, new row or sheet change. */
function onSheetChange() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const props = props_();
    const gapMs = MIN_GAP_MINUTES * 60 * 1000;
    const sinceLast = Date.now() - Number(props.getProperty("lastRun") || 0);
    if (sinceLast >= gapMs) {
      startRefresh_();
      props.setProperty("lastRun", String(Date.now()));
    } else if (!props.getProperty("followUp")) {
      // Inside the window: one follow-up run catches this and later edits.
      ScriptApp.newTrigger("runFollowUp").timeBased().after(gapMs - sinceLast + 5000).create();
      props.setProperty("followUp", "scheduled");
    }
  } finally {
    lock.releaseLock();
  }
}

/** Time trigger set by onSheetChange. */
function runFollowUp() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    deleteTriggers_("runFollowUp");
    const props = props_();
    props.deleteProperty("followUp");
    startRefresh_();
    props.setProperty("lastRun", String(Date.now()));
  } finally {
    lock.releaseLock();
  }
}

function startRefresh_() {
  const token = props_().getProperty("GITHUB_TOKEN");
  if (!token) throw new Error("Add a GITHUB_TOKEN script property first (Project Settings > Script properties).");
  const resp = UrlFetchApp.fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`, {
    method: "post",
    contentType: "application/json",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    payload: JSON.stringify({ ref: "main" }),
    muteHttpExceptions: true,
  });
  if (resp.getResponseCode() !== 204) {
    throw new Error(`GitHub said ${resp.getResponseCode()}: ${resp.getContentText()}`);
  }
}

function deleteTriggers_(handler) {
  ScriptApp.getProjectTriggers()
    .filter((t) => t.getHandlerFunction() === handler)
    .forEach((t) => ScriptApp.deleteTrigger(t));
}

function props_() {
  return PropertiesService.getScriptProperties();
}
