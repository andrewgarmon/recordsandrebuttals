"""The sheet's Apps Script (sheet/) must start a workflow that exists and accepts manual runs."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_script_dispatches_the_refresh_workflow():
    code = (ROOT / "sheet" / "Code.js").read_text()
    url = re.search(r"'(https://api\.github\.com/repos/[^']+/dispatches)'", code).group(1)
    repo, workflow = re.match(r"https://api\.github\.com/repos/([^/]+/[^/]+)/actions/workflows/([^/]+)/dispatches", url).groups()
    assert repo == "andrewgarmon/recordsandrebuttals"
    path = ROOT / ".github" / "workflows" / workflow
    assert path.exists()
    assert "workflow_dispatch" in path.read_text()


def test_manifest_parses_and_asks_only_what_it_needs():
    manifest = json.loads((ROOT / "sheet" / "appsscript.json").read_text())
    assert sorted(s.rsplit("/", 1)[1] for s in manifest["oauthScopes"]) == [
        "script.external_request", "script.scriptapp", "spreadsheets.currentonly",
    ]


def test_script_id_stays_out_of_git():
    assert ".clasp.json" in (ROOT / "sheet" / ".gitignore").read_text()
