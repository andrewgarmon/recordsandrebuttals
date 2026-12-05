# Notes for Claude

- Any change to `public/` (HTML, CSS, JS) follows `DESIGN.md`. Read it first.
- Stats are computed in `pipeline/` (standard library only) and published as one JSON payload; the frontend only formats and draws them.
- Run `python -m pytest -q` before committing.
