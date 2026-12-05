# Sheet script

`Code.js` is the Apps Script bound to the club's Google Sheet. On any change
to the sheet it starts the **Refresh club data** workflow, so the site updates
within a few minutes. The half-hourly schedule stays as a backup.

Pushed by hand with [clasp](https://github.com/google/clasp). Only `Code.js`
and `appsscript.json` are pushed (`.claspignore`). `.clasp.json` (the script's
id) stays local and out of git.

## One-time setup

1. **GitHub token.** GitHub → Settings → Developer settings → Fine-grained
   tokens → Generate new token. Repository access: only `recordsandrebuttals`.
   Permissions: **Actions: Read and write**, nothing else. Copy it.
2. **Script project.** In the sheet: Extensions → Apps Script. In the editor,
   Project Settings (gear):
   - copy the **Script ID**;
   - under **Script properties**, add `GITHUB_TOKEN` = the token.
3. **Apps Script API.** Turn it on at <https://script.google.com/home/usersettings>
   (clasp needs it).
4. **clasp.** On your computer, from a checkout of the repo:

   ```sh
   npm install -g @google/clasp
   clasp login
   cd sheet
   echo '{"scriptId":"PASTE_SCRIPT_ID","rootDir":"."}' > .clasp.json
   clasp push --force
   ```

   `--force` replaces the editor's starter `Code.gs` and the manifest.
5. **Trigger.** Reload the Apps Script editor, pick `setup` in the function
   menu, click **Run**, and approve the permissions. It installs the
   **On change** trigger and starts one refresh: a "Refresh club data" run
   should appear in the repo's Actions tab.

## After a change to `Code.js`

```sh
cd sheet && git pull && clasp push
```

## When something's off

- Apps Script editor → **Executions** lists each trigger run and any error,
  such as `HTTP 401` (the token expired or was revoked: make a new one and
  replace `GITHUB_TOKEN`).
- Fine-grained tokens expire (a year at most). Until it's renewed, the
  half-hourly schedule still keeps the site up to date.
