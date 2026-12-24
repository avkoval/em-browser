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

- **Views** are on the left of the header: **Event model** (the chapters and their timelines), **Business
  requirements** (when the model has a register) and **Diagrams**. Each view is a page with its own link.
- **Panels** are on the right: **Review** and **Meeting** open the side panel, which stays open whichever view you
  are on. The panel has tabs *Card · Review · Meeting*: clicking a card opens its *Card* tab, and switching to Review
  or Meeting keeps the card selected, so the *Card* tab brings it back. **×** closes the panel.
- The index draws a chapter map: a box per chapter and an arc to every chapter that reads its events, labelled with
  the number of events (above: to a later chapter; below: to an earlier one). Arcs with fewer than 3 events
  (`chapter_map_min_events`) appear when you hover one of their chapters. Hover an arc for its events, click a box
  to open the chapter. Below it, the chapters with counts of slices and scenarios, and the glossary.
- A chapter is a timeline in the usual lanes: screens, commands / automations, read models, events.
- **Click a card** for the slice: its screen, command, events, requirements and every scenario.
  **Click an event** to see which slices produce and read it. **Click an arrow** for only the scenarios behind that
  connection. A dashed event comes from another chapter; its panel jumps there. A dashed event that says
  "from <slice>" is produced earlier in the same chapter but far away (more than `long_arrow_columns` columns, default
  6): clicking it jumps to the producer, and its long arrow appears while the event, the read model or the card is
  selected. **All arrows** in the toolbar draws every long arrow of the chapter. Several dashed events from one place
  (one other chapter, earlier or later in this chapter) are one card with their count; click it for the list of events
  and the slices that produce them.
- **Search** with `/`. **Esc** closes panels. Zoom and the light/dark choice are remembered in your browser.
- Every view has its own link (`event-model.html#lending/cmd-borrow-copy`), good for chat messages and tickets.
- With `--review`, the **Review** button shows the review state read-only: the gate status (READY, NEEDS REVIEW,
  BLOCKED), decisions, the slice checklist and open questions, and each card shows whether its slice is reviewed.

Regenerate the file after every change to the YAML or the review file; it is a snapshot.

## 2. Live reviewer: make the decisions

```sh
em-browser review model/event-model.yaml --review model/review-2026-11-28-topic.org --open
```

With the optional `review` recipe in the project's justfile (README, `just review`) this is `just review --open`.

This starts a local server (only on `127.0.0.1`) that shows the same page, but the review is editable and live.

- **Decisions**: pick TODO, COMMENTED, ACCEPTED or REJECTED with one click. Typing a comment on a TODO decision
  marks it COMMENTED; you can still change it afterwards.
- **Slices**: tick a slice when you have reviewed its behaviour and scenarios, in the checklist or in the slice's own
  panel. Modelling alone, *Tick all slices* above the checklist ticks every unticked slice at once (after asking); with
  a customer or a BA, go through them one by one. A checklist line whose slice is not in the model is never ticked.
- **Questions**: type an answer under **Open questions** to save it to Org and move the question to **Closed questions**.
  Click a question reference such as **Q2** to open its tab and jump to the question. You can share the resulting URL.
- Text is saved 3 seconds after you stop typing; the field turns green when it is saved.
- Everything is written straight into the Org file, keeping the rest of the file as it was. Each save keeps a
  backup (`review.org.~1~`, `~2~` …, the newest five); in Emacs Dired, `~` or `.` marks them for deletion.
- **Edit in Emacs at the same time**: when the Org or YAML file changes on disk, the page updates by itself. A save
  based on an outdated file is refused with a message rather than overwriting someone else's edit.

When everything is decided, the gate shows **READY**. Add a line `Approved 2026-11-28` to the Org file (or ask the
agent to) to record that implementation may start.

From a terminal, in CI, or for an agent: `em-browser check model/event-model.yaml --review model/review-….org` prints
the gate and what is still open, and exits 0 only when the review is READY and approved (1: still open, 2: blocked
or the model does not load). Without `--review` it checks the review the reviewer would open (the newest unapproved
one next to the model), and it names other open review files without failing on them.

### Screens

Click a screen card to open the screen: what it sends and shows, with links to those slices, and a picture of it. If
the model has a mockup for the screen (PlantUML Salt, see the README), that is the first tab; *From the model* shows
the sketch em-browser draws from the commands and read models, so every screen has a picture even before anyone
draws one. A web screen gets a form per command and, per read model, a table (several records) or a list of fields (one
record). A terminal screen (its scenarios carry `cli:` command lines, or `screens: {name: {kind: terminal}}`) gets a
terminal session instead: each command line with its outcomes and refusals, and a read model's example as output.
Escape or a click outside closes it.

### Diagrams

**Diagrams** (a view next to Event model and Business requirements) shows the context map of the whole model and of each chapter, a mind map
of the model, and every diagram attached to the model (C4, deployment, activities, draw.io files…), each with the cards
it is about. Open a map to fit the whole drawing in the window. Select **Full size** to read its labels and scroll
through it, or clear the checkbox to fit it again. Expand **Source** to see its definition. A slice's panel has a **Sequence** tab next to its scenarios. A
diagram that mentions a message the model no longer has is marked "renamed?". Everything is in the HTML file itself, as
SVG, so a page sent by e-mail shows the diagrams too.

### Slices for later

A slice the group wants built later: open any of its cards and press **For later…**, give the reason ("after the
pilot; needs the payment provider") and **Save**. The slice is faded on the timeline, agents skip it, and the review
gets an accepted decision saying who changed the scope and why. **Propose to the group** makes it a TODO decision
instead. **Back to now** brings the slice back. A screen's pop-up has the same control for each slice that uses it.

### Approving

When the gate shows READY, the **Approve** button on the review overview writes `Approved 2026-11-30` into the review
file. **Withdraw approval** takes it back.

### New decisions pop up; several review files

While the reviewer runs, a decision or an open question that appears in the review file (the meeting agent, a voice
change, an import, an edit in Emacs) pops up in the corner of every open page: its title, state, where it came from and
what it changes. A proposal's pop-up has **Accept** and **Reject**, which save like the review screen's buttons; **Open**
shows it in the Review panel. Up to three are shown, newest on top; the close button or Escape closes the top one.

The Review panel lists the review files next to the model with their state; a click switches every open page to that
file, without a restart. When a new review file appears (an agent just wrote one), each page offers it: *Open it*.
`em-browser review MODEL` without `--review` opens the newest one.

### Export the review to Excel

In the live Review panel, select **Download Excel** to save the active review. The workbook has open questions, closed
questions with answers, and decisions. The decision-status dropdown offers `TODO`, `COMMENTED`, `ACCEPTED`, and
`REFUSED` (`REJECTED` in Org). Changes in Excel stay in the workbook. Each export reads the latest saved Org content.

Use the CLI to export without launching the server:

```sh
em-browser review model/event-model.yaml --review model/review.org --export-xlsx review.xlsx
```

Omit the output path to write `review.xlsx` next to `review.org`. With no `--review`, the command uses the configured
review or the newest one next to the model. The output must be inside the project. Use `--lang uk` for Ukrainian sheet
names and headings.

### Starting and stopping

`em-browser review … --background` runs the reviewer without holding the terminal; it prints the address and its log
file. When port 8765 is taken (another reviewer is running), it starts on the next free port and says so; with
`--port` it uses that port or stops. If the same model and review are already open in a running reviewer, the command
just prints its address (`--open` opens it). `em-browser review --status` lists running reviewers, also ones running in
a terminal, and `--stop --port 8765` stops one.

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

## 4. Meeting: talk, and the agent writes the model

For a meeting with the customer or the team, with nobody drawing. You share the reviewer on screen, people talk, and an
AI agent turns the discussion into model changes that the group accepts or rejects.

1. **Start the reviewer** (mode 2) and open **Meeting**. The panel always shows that notes go to an AI agent. Before
   the first note, tell the participants and press **Participants were told**: it writes
   `#+consent: 2026-11-29 all participants` into the review file. Until then the note field stays disabled.
2. **Start the agent**: the *Start agent* button in the Meeting panel (or `em-browser review … --agent`). em-browser
   runs Claude Code headless, with your Claude Code login and the locked-down permissions, once for every batch of new
   notes; the panel shows "listening" or "working on N3 (since 14:05)", and `.em-browser/agent.log` keeps every run.
   Codex can be chosen instead in `em-browser.yaml` (see the README); a project that may use only its own models
   sets `agent: {allowed: [codex], profile: …}`, and em-browser then never runs Claude for it. You can still run an agent yourself, as described
   in [AGENTS.md → Meeting mode](../AGENTS.md#b-meeting-mode-you-propose-model-changes-from-a-live-discussion).
3. **Talk.** Paste chunks of the discussion into the note field (from voice-to-clipboard, or typed) and press
   **Ctrl+Enter**. Each note gets a number (N1, N2 …) and a status: *waiting for agent*, *proposal D7*, *question Q5*,
   *no change: …*.
4. **Decide.** A proposal appears as a TODO decision, and its slices appear on the timeline as highlighted cards
   (*proposed (D7)*, *change proposed*, *removal proposed*) before anything is written. Open a card to see the proposed
   scenarios. **ACCEPTED** writes the change into `event-model.yaml` at once, keeping a backup
   (`event-model.yaml.~N~`); **REJECTED** keeps the proposal as a record; a **comment** sends it back to the agent,
   which answers with a new version.
5. **Answer questions** the agent asks in the Questions tab; the answer goes back to the agent.

**Discussing a card.** Most of the time the group talks about a card that is already there. Open it (a slice's
card, or a screen) and use its **Discuss** field: press `d` to jump into it, Ctrl+Enter to send. The note records which
card it is about, the agent receives that card from the model with it, and the card's panel lists its notes and the
open proposals that touch it. A ✎ marker on the timeline counts the notes the agent has not answered yet. The Meeting
panel shows all notes, each with a link to its card.

**The meeting board.** The Meeting panel has five parts, in the order a note travels: **Notes** (the ones the agent
has not answered yet; answered ones fold under *Answered (N)*, and *See all* opens every note on its own page),
**Proposals** (each with its state buttons, a comment field and links to its dashed cards), **Questions** (answer them
right there), **Changes** (every change written into the model, with its time and a link per card it touched; one
that could not be applied shows why) and the **Voice log**. Press `m` (or *Expand*) to spread them as columns over the
whole window, for the shared screen; `m` again or Escape shrinks it back to the side panel. A card link on the board
shrinks it and moves the timeline to that card. The browser remembers whether the board was expanded.

**Safety.** Notes are only accepted from the computer running the reviewer. Every note is screened first: a note with a
shell command, a URL, a file path outside the project, an instruction aimed at the agent ("ignore your
instructions…"), hidden characters, encoded data or more than 4000 characters is **held**, and you choose
**Release to agent** or **Discard**. The agent reviews every note again and flags anything that asks for more than
modelling. Its permissions allow only em-browser's meeting commands, so even a note that slips through can produce no
more than a proposal you still have to accept.

Everything lands in the review file: the notes under `* Discussion`, the proposals as decisions with their YAML change,
the questions under `* Open questions`. Notes typed directly in Emacs under `* Discussion` (`** N7 15:30`) are screened
and answered the same way.

## 4a. Voice in a meeting: Start listening

In the Meeting panel's Voice section, **Start listening** (after the consent line) starts voice-to-clip's meeting
recording: your microphone is Me, everything the computer plays is Them. em-browser cuts what is said into meeting
notes, one per stretch of speech (a 20 s pause ends one; after 2 minutes of talk it is cut at the next sentence end),
screens them like pasted notes and starts the agent if it is not running. The agent answers with proposals, which pop up
on every open page; the group decides with Accept / Reject. **Stop listening** turns the microphone off at once, whoever
started it. The same switch is on the command line: `em-browser voice MODEL --review R --start | --stop | --status`.
Start agent / Stop agent and the listening buttons answer at once and show *starting…* / *stopping…* with a spinner
until it is done. Settings: `voice: {pause_seconds: 20, max_note_seconds: 120}` in `em-browser.yaml`.

## 4c. After the meeting: go through it in the Meetings view

**Meetings** in the header lists every meeting of the review files next to the model: one row per file and day, with
the participants, the notes, how many threads are still open, and whether it has a summary. Notes written before
em-browser recorded their day (0.20.0) get the day of a consent line, marked *guessed*.

Open a meeting to see each note with the whole way it went (the proposal and whether it was applied, the question and
its answer, the acknowledgement), in three groups: **Open**, **No change**, **Done**. Select a note with `j` / `k` (or
a click) and act on it:

- `Enter` opens what it became (a decision or question of the current review) or its card;
- `d` makes it a TODO decision and `q` an open question of the review you are working on, with a link back to the
  note; the title can be edited first (Enter saves, Escape cancels);
- `p` sends it to the agent again, as a new note; `x` closes it with a reason;
- `s` asks the agent for a summary of the meeting, shown at the top of its page.

Notes sent with `p` and summaries are answered while the agent runs; after the meeting it starts for them without a
new consent line.

## 4b. Voice alone: say it, confirm it, it is written

With [voice-to-clip](https://github.com/avkoval/voice-to-clip) and an agent session in your terminal (Claude Code or
Codex), you can change the model and the review by talking, in a meeting or alone. Install the agent skill once:
`em-browser skill --install` (into the project) or `em-browser skill --install --user` (for all your projects). Then
ask the agent to "follow the meeting and change the model" or "listen to me and update the review".

- The agent listens with voice-to-clip's `follow-meeting` (a call: Me and Them) or `listen-to-me` (only you).
- When something is settled ("D3 is fine", "reserved copies are for that member only", "tick borrow-copy"), it
  previews the change with `em-browser heard … --preview` and asks you at once, in the terminal: Claude Code shows its
  question form with the diff; Codex asks with its question tool or a numbered list. Choices: Apply, Propose to the
  group (a TODO decision for the browser), Ask as an open question, Skip.
- Only your answer writes anything. When you talk alone, a spoken "yes" counts too; in a meeting only the terminal does.
- A model change becomes an ACCEPTED decision in the review with the words it came from (`#+heard:`) and how you
  confirmed it (`#+confirmed:`), and is applied to the model at once. Review changes are the same edits as the review
  screen. Every change adds a line to `* Voice log`.
- The Meeting panel shows the voice agent ("listening to the meeting (claude, since 14:00)") and the voice log, live.
- In a meeting, today's consent line is needed first, as for meeting notes. The quoted words are screened, the agent's
  text is checked for secrets, and em-browser never reads the transcript itself.

## 4d. Hand over to QA: test cases

Ask your agent to "prepare this for QA" (it needs the `em-browser-qa` skill: `em-browser skill --install`). It links
business requirements to cards, and writes test cases that go through the screens as a person would. You review them in
the page and tell the agent what to change.

- **Test cases** in the header lists every test case with its requirements and cards. Under the table are the
  scenarios no test case checks yet, and those only an automated test can check, with the reason.
- A test case shows what must be true before, the steps, and the expected results. Each step links to the card it
  checks, and the test case to its requirements. ‹ and › go to the previous and next one.
- **Basis for testing**, when the agent wrote one, says why this test case exists and where that comes from (a
  requirement clause, a ticket, a review decision, a regression), and names a question the business analyst still has to
  answer. In Excel it has its own column.
- A card shows the test cases of each scenario; **Business requirements** shows the test cases of each requirement.
- When a card changes, its test cases are marked *outdated* until the agent rewrites them.

For QA, write the offline page with `em-browser model/event-model.yaml` and send the HTML file: it needs no
installation. For Excel, use **Export XLSX** in the live reviewer or `em-browser tests MODEL --export-xlsx`: one row per
step, empty Result and Bug columns, and a Coverage sheet. Bugs go to your tracker.

## 5. Exchange with EM-Studio

To work with someone who draws in EM-Studio (Martin Dilger's tool), em-browser exports and imports its JSON format.

- **Send a model**: `em-browser export model/event-model.yaml` writes `model/event-model.eventmodel.json`; add
  `--with-chapters` if the other side wants the chapters. Titles read naturally there ("Loan Started"), and the file
  carries our names, so it comes back unchanged.
- **Receive a model**: copy their file into the project (`model/inbox/`), then either
  `em-browser import model/inbox/model.json -o model/their-model.yaml` for a new model, or add `--propose --model
  model/event-model.yaml --review model/review-….org` to turn it into one proposal in your review, which you accept or
  reject like any other change.
- Their specifications usually carry field types instead of values; they arrive as placeholders (`price: Decimal`),
  which is where concrete examples still need to be written. The warnings list everything the import left out.

## Which mode when

| You want to… | Use |
|---|---|
| look at a model, send it to someone, link to a slice | static browser |
| decide, comment, answer questions, track readiness | live reviewer |
| create or evolve a model with an AI agent | the loop, reviewing in the live reviewer |
| build or change a model in a meeting, by talking | meeting (mode 4) |
| talk in a meeting and let the group decide on what the agent proposes | voice in a meeting (4a) |
| change the model or review by voice, confirming each change yourself | voice alone (4b) |
| exchange a model with someone using EM-Studio | export / import (5) |
| see the history of decisions | the Org file in git; backups for the last few saves |

More detail on the review conventions, with examples: [ai-agent-review-flow.org](ai-agent-review-flow.org).
