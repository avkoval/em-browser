# Using em-browser

em-browser turns an [Event Model](https://eventmodeling.org) written as YAML into a page you can browse, and lets
you review the decisions behind it. There are three ways to use it. They build on each other, and you can switch
between them at any time, because everything lives in two plain files:

| File | What it holds |
|---|---|
| `event-model.yaml` | the model: slices (screens, commands, events, read models) and their Given/When/Then scenarios |
| `review-YYYY-MM-DD-topic.org` | the review: decisions to make, slices to check, open questions, the approval line |

Installation is in the [README](../README.md#install).

## 1. Static browser: read and share a model

```sh
em-browser model/event-model.yaml --open
em-browser model/event-model.yaml --review model/review-2026-11-28-topic.org -o model/event-model.html
```

You get **one HTML file** that works offline, from disk or as an e-mail attachment. Nothing is installed or loaded
from the network.

- The index lists chapters with counts of slices and scenarios, and the glossary.
- A chapter is a timeline in the usual lanes: screens, commands / automations, read models, events.
- **Click a card** for the slice: its screen, command, events, requirements and every scenario.
  **Click an event** to see which slices produce and read it. **Click an arrow** for only the scenarios behind that
  connection. A dashed event comes from another chapter; its panel jumps there.
- **Search** with `/`. **Esc** closes panels. Zoom and the light/dark choice are remembered in your browser.
- Every view has its own link (`event-model.html#lending/cmd-borrow-copy`), good for chat messages and tickets.
- With `--review`, the **Review** button shows the review state read-only: the gate status (READY, NEEDS REVIEW,
  BLOCKED), decisions, the slice checklist and open questions, and each card shows whether its slice is reviewed.

Regenerate the file after every change to the YAML or the review file; it is a snapshot.

## 2. Live reviewer: make the decisions

```sh
em-browser review model/event-model.yaml --review model/review-2026-11-28-topic.org --open
```

This starts a local server (only on `127.0.0.1`) that shows the same page, but the review is editable and live.

- **Decisions**: pick TODO, COMMENTED, ACCEPTED or REJECTED with one click. Typing a comment on a TODO decision
  marks it COMMENTED; you can still change it afterwards.
- **Slices**: tick a slice when you have reviewed its behaviour and scenarios, in the checklist or in the slice's own
  panel.
- **Questions**: type the answer; it is saved into the Org file and the question becomes DECIDED.
- Text is saved 3 seconds after you stop typing; the field turns green when it is saved.
- Everything is written straight into the Org file, keeping the rest of the file as it was. Each save keeps a
  backup (`review.org.~1~`, `~2~` …, the newest five); in Emacs Dired, `~` or `.` marks them for deletion.
- **Edit in Emacs at the same time**: when the Org or YAML file changes on disk, the page updates by itself. A save
  based on an outdated file is refused with a message rather than overwriting someone else's edit.

When everything is decided, the gate shows **READY**. Add a line `Approved 2026-11-28` to the Org file (or ask the
agent to) to record that implementation may start.

From a terminal, in CI, or for an agent: `em-browser check model/event-model.yaml --review model/review-….org` prints
the gate and what is still open, and exits 0 only when the review is READY and approved (1: still open, 2: blocked
or the model does not load).

## 3. With an AI agent: the modelling loop

The two files are designed so an AI coding agent and a person can work on them in turns. The agent rules are in
[AGENTS.md](../AGENTS.md); put that section into your project's `AGENTS.md` (or `CLAUDE.md`).

1. **Ask the agent to model the problem.** Give it the context, constraints and examples, and ask for both files,
   without implementation:

   > Create an Event Model for the lending desk. Write model/event-model.yaml and
   > model/review-2026-11-28-lending.org. Put uncertain choices into TODO decisions and missing information into
   > open questions. Do not implement anything yet.

2. **Review** with the live reviewer (mode 2), alone or with the customer: accept or reject decisions, comment,
   tick slices, answer questions. Or edit the Org file in Emacs; both work.

3. **Hand back**: tell the agent to re-read both files.

   > Re-read the model and the review. Apply the accepted decisions and my comments to the model; ask about every
   > COMMENTED decision. Don't change my states or ticks.

   The agent updates scenarios, adds decisions for new consequences, and tells you which slices you ticked now have
   new scenarios.

4. **Repeat** until the gate is READY, then approve. From then on, ask for behaviour changes by describing them; the
   agent changes the model first, then the code.

The deciding is always yours: the agent proposes, but never changes a decision's state, ticks a slice, or answers a
question on your behalf.

## Which mode when

| You want to… | Use |
|---|---|
| look at a model, send it to someone, link to a slice | static browser |
| decide, comment, answer questions, track readiness | live reviewer |
| create or evolve a model with an AI agent | the loop, reviewing in the live reviewer |
| see the history of decisions | the Org file in git; backups for the last few saves |

More detail on the review conventions, with examples: [ai-agent-review-flow.org](ai-agent-review-flow.org).
