// Apps Script bound to the club's Google Sheet. Starts the "Refresh club
// data" GitHub workflow whenever the sheet changes, so the site updates
// within a few minutes instead of waiting for the half-hourly run.
//
// Pushed with clasp (see sheet/README.md). The GitHub token lives in the
// script's properties as GITHUB_TOKEN, never in this file.

const WORKFLOW_DISPATCH_URL =
  'https://api.github.com/repos/andrewgarmon/recordsandrebuttals/actions/workflows/refresh-data.yml/dispatches';
const TOKEN_PROPERTY = 'GITHUB_TOKEN';
const HANDLER = 'refreshSite';

// Runs on every change to the sheet. Bursts of edits are fine: the workflow
// runs one at a time and keeps only the newest waiting run, so the last
// run always reads the latest edits.
function refreshSite(e) {
  if (e && e.changeType === 'FORMAT') return; // colours and fonts don't change the data
  const token = PropertiesService.getScriptProperties().getProperty(TOKEN_PROPERTY);
  if (!token) throw new Error('No ' + TOKEN_PROPERTY + ' in Project Settings > Script properties');
  const res = UrlFetchApp.fetch(WORKFLOW_DISPATCH_URL, {
    method: 'post',
    contentType: 'application/json',
    headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json' },
    payload: JSON.stringify({ ref: 'main' }),
    muteHttpExceptions: true,
  });
  // Only the status code: the response never needs logging, and the token stays out of the logs.
  if (res.getResponseCode() !== 204) throw new Error('GitHub refused the refresh: HTTP ' + res.getResponseCode());
}

// Run once by hand from the Apps Script editor after the first push (and
// again any time; it won't add a second trigger). Installs the "On change"
// trigger, then starts one refresh to prove the token works.
function setup() {
  const installed = ScriptApp.getProjectTriggers().some((t) => t.getHandlerFunction() === HANDLER);
  if (!installed) {
    ScriptApp.newTrigger(HANDLER).forSpreadsheet(SpreadsheetApp.getActive()).onChange().create();
  }
  refreshSite();
  console.log((installed ? 'Trigger was already installed. ' : 'Installed the On change trigger. ') +
    'Started a refresh: check the Actions tab on GitHub.');
}
