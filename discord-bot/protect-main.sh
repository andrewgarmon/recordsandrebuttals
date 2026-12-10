#!/usr/bin/env sh
# Protects main with a repository ruleset: no merge or push unless the site's
# checks have passed on that commit, no force-pushes, no deleting main.
# A ruleset (not classic branch protection) because the Discord workflows read
# its list of required checks (GET /rules/branches/main), so the list lives here
# only. Run once, as a repo admin, with the GitHub CLI:
#
#   sh discord-bot/protect-main.sh
#
# Re-running creates a second ruleset; edit the first in Settings → Rules instead.
set -eu
repo="${1:-andrewgarmon/recordsandrebuttals}"

gh api -X POST "repos/$repo/rulesets" --input - <<'JSON'
{
  "name": "main: checks must pass",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "bypass_actors": [],
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    {
      "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": false,
        "required_status_checks": [
          { "context": "test (3.11)" },
          { "context": "test (3.12)" },
          { "context": "test (3.13)" },
          { "context": "worker-bundle" },
          { "context": "smoke" },
          { "context": "discord-bot" },
          { "context": "Workers Builds: recordsandrebuttals" }
        ]
      }
    }
  ]
}
JSON
echo "Ruleset created. See Settings → Rules → Rulesets."
