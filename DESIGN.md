# Design rules

The site is for ten friends checking in on their record club. It should read
like something a person made for them, not a generated dashboard. Every change
to `public/` follows these rules; break one only on purpose, and say why in the
PR.

## Content

1. **Lead with the interesting thing.** Each page opens with the one thing most
   worth seeing right now (the next pick, a verdict), said in a sentence. Detail
   comes after.
2. **Sentences, not stat tiles.** No boxes holding an uppercase label and a big
   number. Write "We pick Alternative most: **31 albums**." Bold the number.
3. **Plain words, not notation.** No σ, r, RMSE or MAE on the page. Say
   "spread", "typical miss", "how closely they track". If a label needs a
   parenthetical to explain it, rewrite the label.
4. **Say each thing once.** A number or table appears once per page. Secondary
   detail (per-listener breakdowns, try-it forms) goes behind a `<details>`.
5. **Every section answers a question.** Its heading is that question or its
   answer ("Biggest surprises", "Who'll like it?"), not a data type ("Table",
   "Distribution"). If a new section doesn't fit a page's question, it may not
   belong.

## Look

6. **Score colors are the identity.** Scores are colored good/mid/bad
   (`scoreClass`, `--rr-good/mid/bad`, the `RYG` scale) everywhere a score
   appears. Genres keep their fixed colors. Don't add color for decoration.
7. **Headings and space separate sections, not boxes.** Use a card only for a
   thing (an album, a person), never just to wrap a section.
8. **Defaults are decisions.** No emoji as UI. Sort arrows show only on the
   sorted column and on hover. Axis titles only when the axis isn't obvious.
   Stock Plotly/Pico looks get adjusted to match the site.
9. **Phones are first-class.** Check at 390px wide, in light and dark mode,
   before opening a PR.

## Checking a change

Screenshot the changed pages in light, dark and at phone width (Playwright,
see the PR history for the scripts) and look at them. Wait for the real state
(a selector, a computed color) rather than a fixed delay: Pico's 0.2s color
transitions make early screenshots lie.
