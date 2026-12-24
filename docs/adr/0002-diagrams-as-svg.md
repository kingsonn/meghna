# ADR 0002 — the diagrams are versioned SVG, and the README carries the architecture

- **Status:** accepted (2026-12-13)
- **Context:** README, `docs/images/process-flow.png`, `docs/images/architecture.png`

## Context

The README is the front door for anyone reviewing the system, and the two diagrams are what they look at first. Both were PNG-only: a binary nobody can review in a diff, produced from a toolchain that lived outside the repository. When the agent moved from modes to a skill book, the architecture picture kept calling the executor “plan python” and the process picture still showed a six-card grid of moments rather than a flow. Separately, the README quoted a **20/20** evaluation while the committed report showed **19/20**, and described the request path without naming the files.

The repository already ships the app’s typefaces (`@fontsource-variable/inter`, `newsreader`, `noto-sans-devanagari`), so a diagram can speak the product’s own visual language instead of default renderer fonts.

## Decision

1. **Diagrams are authored as SVG, committed next to their PNG.** `docs/images/process-flow.svg` and `docs/images/architecture.svg` are the source; `*.png` are renders at 2× for GitHub and for readers whose viewer blocks SVG fonts. Text in the SVG is real text, so a label change is a one-line diff.
2. **One visual language, the product’s.** Cream paper `#FFFBF3`, ink `#1C1410`, one orange `#E2570C`, plus violet for the model, blue for Python and green for what has been written — the same legend on both diagrams.
3. **The process flow shows a gate, not a feature list.** Two acts with the write line between them: above it a parked proposal, below it one transaction. The standouts sit under it as four one-line claims.
4. **The architecture shows containers and a trust boundary**: what each container may and may not do, the model boundary that makes caching and safety the same mechanism, and a failure-mode strip naming the file for each fallback.
5. **The README quotes only what `reports/` measured**, and every architectural claim names its file.

## Consequences

- A diagram change is reviewable, and the picture cannot silently drift from the words next to it.
- Rendering needs `cairosvg` and the three typefaces as static TTF (the fontsource files are variable WOFF2; they must be instanced before fontconfig will use them). Without them the SVG still renders, with fallback fonts.
- A PNG must be re-rendered whenever its SVG changes; the two can drift if that is forgotten.
- Diagrams are laid out by hand, so adding a box means moving the ones after it.

## Alternatives rejected

- **Mermaid in the README.** Renders on GitHub for free, but needs a renderer in CI for the PNG, and neither Mermaid theme can carry this much per-box copy without wrapping badly.
- **HTML + headless Chromium screenshot.** Best typography control, but adds a browser to every machine that edits a diagram, and the output is still a binary.
- **PNG only, as before.** Unreviewable, unsearchable, and it is how the drift started.
