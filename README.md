# em-browser

Turns an [Event Modeling](https://eventmodeling.org) model written as YAML (`event-model.yaml`) into one self-contained HTML
page you can open in any browser, offline. The YAML stays the source of truth; the page is a generated, read-only view
that you regenerate after every model change.

![chapter view](docs/screenshot.png)

**How to use it** — static browser, live reviewer, and the loop with an AI agent: [docs/user-guide.md](docs/user-guide.md).
Instructions for AI agents writing models and review files: [AGENTS.md](AGENTS.md).

## What the page shows

- **Index:** a chapter map (how chapters read each other's events, with the number of events; links under
  `chapter_map_min_events` show on hover) in three layouts: a Graphviz graph (the default wherever `dot` is installed:
  drawn on the first click in the live reviewer, drawn once into the offline page when it is generated), arcs beside the
  chapters table (the default without Graphviz) and a row of boxes;
  a layout picked with the buttons is remembered in the browser. Then the chapters with counts of slices by type and
  scenarios, and the model's glossary.
- **One timeline per chapter**, in the usual Event Modeling lanes: screens, commands / automations / translations, read
  models, events. Slices are columns.
- **Click a card:** the slice — type, screen and channels, command, read model, events, requirements with their text, a
  task link, the YAML line, and every scenario as Given / When / Then.
- **Business requirements:** every registered requirement and its linked model cards. Cards link back to their
  requirement rows. Unlinked requirements and codes missing from the register are visible in the table.
- **Click an event:** which slices produce it and which read it (across chapters), with an example.
- **Click an arrow:** only the scenarios behind that connection (e.g. the scenarios in which this command produces this
  event).
- **Events read from another chapter** are dashed cards that jump to the producing chapter; several events from one
  chapter are one card ("from Tasks · 3 events"), which lists them with their producers. So are events produced
  more than `long_arrow_columns` columns earlier in the same chapter (default 6): the dashed card says which slice
  produced the event, and the long arrow is drawn only when the event, the read model or the card is selected, or with
  **All arrows** in the toolbar.
- **Search** (`/`) over slices, commands, events, read models and requirement codes in all chapters.
- Zoom, light/dark theme, and a URL per view (`page.html#lending/cmd-borrow-copy`) for bookmarks and links.
- **Review gate:** optionally inspect an Org review's decisions, slice checklist, open questions, approval marker, and
  model/reference mismatches without leaving the generated page.
- **Meeting assistant:** in the live reviewer, notes from a discussion go to an AI agent, which proposes model changes
  as review decisions; the group accepts them and em-browser writes them into the YAML. See
  [docs/user-guide.md → Meeting](docs/user-guide.md#4-meeting-talk-and-the-agent-writes-the-model).

## Install

### Standalone command with uv

Install [uv](https://docs.astral.sh/uv/) on macOS or Linux:

```sh
# macOS with Homebrew
brew install uv

# macOS or Linux without Homebrew
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Clone the repository and install the command with all reviewer dependencies:

```sh
git clone <this repo> ~/dev/em-browser
cd ~/dev/em-browser
uv tool install '.[server]'
uv tool update-shell
```

Restart the shell, or add uv's tool directory to the current shell:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

Verify the installation:

```sh
em-browser --version
em-browser --help
```

For local development, use an editable installation so changes in the checkout are immediately available:

```sh
uv tool install --editable '.[server]'
```

The `[server]` extra installs Starlette, Uvicorn, Datastar, and the form parser. No manual symlink or system-wide Python
installation is required. Manage the standalone command with:

```sh
uv tool list
uv tool upgrade em-browser
uv tool uninstall em-browser
```

The generated browser is one self-contained, network-free HTML file. The interactive reviewer serves the same page and
saves your review changes:

```sh
em-browser review \
  model/event-model.yaml \
  --review model/review-2026-11-27.org \
  --diagram model/model.svg \
  --open
```

## Use

```sh
em-browser model/event-model.yaml                 # -> model/event-model.html
em-browser model/event-model.yaml -o docs/em.html --open
em-browser model/event-model.yaml --lang uk       # page labels: en (default) or uk
em-browser model/event-model.yaml --review model/review-2026-11-27.org --diagram model/mkdocs-sync.svg
em-browser review model/event-model.yaml --review model/review-2026-11-27.org --open
em-browser check model/event-model.yaml --review model/review-2026-11-27.org   # gate status; exit 0 = READY + approved
em-browser examples/library/event-model.yaml --open

# meeting mode: the agent, run by em-browser (Claude Code headless; Codex read-only if configured)
em-browser agent model/event-model.yaml --review model/review.org --start      # or --status, --stop
em-browser review model/event-model.yaml --review model/review.org --agent     # the reviewer starts and stops it
# the agent's commands (see AGENTS.md → Meeting mode)
em-browser inbox model/event-model.yaml --review model/review.org --wait --json
em-browser propose model/event-model.yaml --review model/review.org --title "…" --notes N1 --change-yaml "…"
em-browser revise | ask | ack | flag …

# voice in a meeting: em-browser records (voice-to-clip), speech becomes meeting notes for the agent
em-browser voice model/event-model.yaml --review model/review.org --start     # or --stop, --status; also in the panel
# voice: an agent listens (voice-to-clip), you confirm each change (see AGENTS.md → Voice)
em-browser tests MODEL --todo                    # test cases for QA: what is missing; --write FILE, --export-xlsx [FILE]
em-browser skill --install                       # the em-browser skills (voice, qa) for Claude Code and Codex; --user
em-browser heard model/event-model.yaml --review model/review.org --preview --source listen \
  --heard "[03:10] Me: D3 is fine" --decision D3 --state ACCEPTED
em-browser heard model/event-model.yaml --review model/review.org --apply pv-… --confirmed-by terminal
```

em-browser reads and writes only inside the **project root**: the git repository that contains the model (or the
model's folder outside git). A config entry, review, output or change file outside it, also through a symlink, is
refused; `--root DIR` widens the root explicitly.

Install the optional local reviewer with `uv sync --extra server`. It serves the same model browser and lets a reviewer
change Org decision states, checklist items, and open-question answers. It binds to `127.0.0.1` by default and uses
the review file's SHA-256 fingerprint to reject stale saves. Each save keeps an Emacs numbered backup
(`review.org.~N~`, 5 newest) next to the file; in Emacs Dired, `~` or `.` flags them for deletion.

The page is rendered entirely in Python (Jinja2 templates in `em_browser_ui/`); its only script is the vendored
[Datastar](https://data-star.dev) bundle, inlined so the file works offline. Styling uses shadcn theme tokens and a
small vendored [Basecoat](https://basecoatui.com) subset. See "Datastar implementation" in
`docs/ai-agent-review-flow.org`.

## Running the reviewer

```sh
em-browser review model/event-model.yaml --review model/review.org --open          # foreground; Ctrl+C stops
em-browser review model/event-model.yaml --review model/review.org --background    # detached, logs to a file
em-browser review --status                       # background servers of this project
em-browser review --stop --port 8765
```

### `just review` (optional)

In a project that uses [just](https://just.systems), one recipe makes the reviewer a two-word command. em-browser finds
the model and the first unfinished review itself, so the recipe needs no paths (put the model path after `review` when
it is not `event-model.yaml` or `model/event-model.yaml`):

```just
# the em-browser live reviewer: the model and the first unfinished review are found; e.g. `just review --open`
review *args:
    em-browser review --verbose {{args}}
```

`just review --open`, `just review --background`, `just review --review model/review-x.org` and `just review --status`
pass their options through. AI agents hand over `just review` instead of the long command when the project's justfile
has the recipe (AGENTS.md). This repository's own [justfile](justfile) has `review`, `check`, `build` and `test` for
its example model.

Without `--port` the reviewer starts on 8765, or on the next free port up to 8784 when it is in use, and says which;
a port given with `--port` is used or refused. When a reviewer of the same model and review file already runs in the
project, the command prints its address (and opens it with `--open`) instead of starting a second one. `--status` and
`--stop` cover foreground reviewers too.

Without `--review` (and without `review:` in the config), the reviewer opens the newest review file next to the model
that has no `Approved` line yet, or the newest one when all are approved. Without a model path, `em-browser review`,
`check` and the static build look for `event-model.yaml` or `model/event-model.yaml` in the current folder and its
parents up to the git root, so `em-browser review --open` from anywhere in the project is enough.
The Review panel downloads an Excel snapshot of the active review. Use `em-browser review MODEL --export-xlsx [FILE]`
to export the selected review from the CLI without starting the server.
While it runs, the Review panel lists the review files next to the model and switches between them without a restart;
a review file that appears meanwhile is offered on every open page. New decisions and open questions (from the meeting
agent, a voice change, an import, Emacs) pop up on every open page, with Accept / Reject for a proposal and a link to it.

In the foreground the terminal shows the address and then only warnings (`--verbose` adds a line per request); the
browser opened by `--open` never writes into it. In the background the server logs to `.em-browser/review-PORT.log`
(moved to `.log.1` past 1 MB) and records itself in `.em-browser/review-PORT.pid`; `.em-browser/` ignores itself in git.
The review panel's **Approve** button writes the `Approved` line once the review is READY; **Withdraw approval**
removes it.

## Model format

```yaml
model: library
glossary: {loan: a copy lent to a member}          # optional
chapters:                                          # optional: chapter titles (map or list of {id, title})
  - {id: lending, title: 2 Lending}
storylines:                                        # optional: user journeys across slices, listed on the index
  - {id: borrowing, title: Borrowing, slices: [borrow-copy, return-copy]}
slices:
  - id: borrow-copy
    chapter: lending                               # optional; slices without a chapter go to one "Model" page
    type: state-change                             # state-change | state-view | automation | translation
    req: [R-04]                                    # optional requirement codes (also: requirements)
    screen: catalogue
    channels: [web, mobile]                        # optional
    command: loan/start
    events: [loan/started]                         # state-view: the events the read model reads
    read_model: overdue-loans                      # state-view and automation
    screen_image: https://example.org/catalogue.png  # optional wireframe link (http/https only, never downloaded)
    table: overdue_loans                           # optional, state-view: where the read model is stored
    processor: send-reminders                      # optional, automation: the processor's name on its card
    gwt:                                           # state-change, automation, translation
      - name: an available copy is lent for 21 days
        given: [{type: copy/added, copy: c-001}]
        when: {type: loan/start, loan: l-1, copy: c-001, member: m-ann}
        then: [{type: loan/started, loan: l-1, copy: c-001, due: 2026-12-15}]
      - name: a copy already out is a conflict
        given: [...]
        when: {...}
        then_error: conflict
    gt:                                            # state-view: Given / Then
      - name: ...
        given: [...]
        params: {today: 2026-12-16}                # optional
        then: {loans: [l-1]}
```

Screens can have a mockup in PlantUML Salt (rendered with the local `plantuml`, cached in `.em-browser/cache/`), in a
top-level section; clicking a screen card opens it, with a sketch drawn from the model as a second tab:

```yaml
screens:
  catalogue:
    mockup: |
      @startsalt
      {+ Search | "      " | [Find] }
      @endsalt
    image: https://example.org/catalogue.png       # optional link
  desk: {mockup_file: screens/desk.puml}           # or a .puml file inside the project
```

Events and commands are flat maps with a `type`. Other keys on a slice (`phase`, `route`, `task`) are shown when present.

A slice the group agreed on but wants built later carries `later: <reason>` (`later: after the pilot; needs the payment
provider`). The page draws its cards faded with the reason under its column, `em-browser check` prints `for later, do
not implement: …`, and agents skip it when implementing (AGENTS.md). In the reviewer, every card of a slice (and the
screen pop-up, per slice) has **For later…** / **Back to now**: it writes an accepted decision to the open review and
applies it to the model, or proposes it to the group. Export to Event Modelers writes it as
`status: Planned` with the reason on its main element; import reads it back. A `later` without a reason is a model
warning.
Full examples: [lending library](examples/library/event-model.yaml) and [Em Browser's own workflow](examples/em-browser/event-model.yaml).

## Test cases for QA

`test-cases.yaml` next to the model connects business requirement ↔ card and scenario ↔ test case. An agent writes it
(the `em-browser-qa` skill, installed by `em-browser skill --install`); a tester follows it in the page or in Excel.

```sh
em-browser tests model/event-model.yaml --todo             # gaps: scenarios without a test case, outdated ones, …; --json
em-browser tests model/event-model.yaml --write cases.yaml # write test cases (- reads stdin); em-browser gives the numbers
em-browser model/event-model.yaml                          # the offline page for QA, with the test cases and all links
em-browser tests model/event-model.yaml --export-xlsx      # test-cases.xlsx: one row per step, and the coverage
```

A test case is a natural flow; each step can name the scenarios it checks, also of several cards:

```yaml
cases:
  - title: Borrow a book and return it            # id: TC-4 rewrites an existing test case
    basis: {why: The due date was once a day short, source: R-04}   # optional; also question: an open BA question
    before: [Ann and Bob are members, one copy is free]
    steps:
      - do: As Ann, press Borrow
        expect: The due date is 21 days from today
        checks: {borrow-copy: [an available copy is lent for 21 days]}
remove: [TC-7]                                    # its number is never used again
automated_only: [{slice: remind-overdue, scenario: one reminder per overdue loan per day, reason: runs at night}]
```

`basis` (*Basis for testing*) says why this case exists: `why`, and optionally its `source` (a requirement clause,
ticket, review decision or regression) and an open `question` for the business analyst. The page and the workbook show
the same text, apart from the preconditions in `before`.

em-browser keeps a fingerprint of every scenario a test case checks, so a test case is marked *outdated* when the model
changes. Slices with `later:` need no test cases. Test cases do not affect the review gate. Example:
[library](examples/library/test-cases.yaml).

## Diagrams

The **Diagrams** view (`#!diagrams`) shows other views of the system next to the event model. em-browser draws three
from the model itself, so they never disagree with it: a **context map** (contexts from message names such as
`loan/started`, flows through automations and translations), a **sequence** per slice (a tab in the slice panel, with
refusals as alternative branches), and a **mind map** of chapters, slices and messages. Other diagrams are attached in
a `diagrams:` section with the cards they are about:

```yaml
diagrams:
  lending-containers:
    title: Lending containers
    kind: c4                       # sequence | activity | state | component | c4 | deployment | mindmap | context | other
    file: diagrams/lending.d2      # or source: | inline; the format from the extension, the text, or format:
    about: [chapter:lending, slice:borrow-copy]
  workshop: {title: Workshop board, kind: other, image: 'https://miro.com/app/board/…'}   # a link, never fetched
```

Formats: PlantUML, D2, Graphviz, Mermaid (with `mmdc`, or through draw.io) and draw.io files. Each is rendered at
generation time by its local command to cleaned SVG and put into the page inline, so the static file still works
offline and the page runs no diagram library; a format whose tool is missing shows its source with how to install it.
`em-browser tools` lists what renders on this computer (`--json` for agents); the reviewer prints it with `--verbose`.
Message names in a diagram that the model does not have are flagged as possibly stale.

## Exchange with Event Modelers (EM-Studio)

em-browser reads and writes the JSON of Martin Dilger's tooling (EM-Studio, [app.eventmodelers.ai](https://app.eventmodelers.ai),
its build kits), defined by [dilgerma/event-modeling-spec](https://github.com/dilgerma/event-modeling-spec):

```sh
em-browser export model/event-model.yaml                    # -> model/event-model.eventmodel.json, schema-valid
em-browser export model/event-model.yaml --with-chapters    # adds the tool's own `chapter` key (not in the schema)
em-browser import model/inbox/config.json -o model/shop.yaml          # a new model; never overwrites one
em-browser import model/inbox/config.json --propose --model model/event-model.yaml --review model/review.org
```

- **Export** is strict: the file validates against the published schema. A message gets a human title ("Loan Started")
  and keeps our name in a tag (`em:loan/started`); field types are inferred from the scenario values; scenarios become
  specifications. The glossary has no place in the schema and is not exported.
- **Import** is lenient: the tool's own exports carry keys the schema does not allow and `sliceType: UNDEFINED`; both
  are read, with warnings. Typed fields without examples become type placeholders (`price: Decimal`), and an
  `Error-Case` takes its reason from the specification's comment. Our own exports come back unchanged.
- `--propose` adds the import to a review as one meeting proposal (new and changed slices, new chapters), decided like
  any other change. Slices already in the model unchanged are left out.
- Imported files are untrusted: nothing in them is run or downloaded. Like every file em-browser reads, the source must
  be inside the project, so copy a download into `model/inbox/` first.

Declared field types, `pii` flags, actors, aggregates, slice status and screen layouts are not carried over yet; the
review [review-2026-11-29-eventmodelers-exchange.org](examples/em-browser/review-2026-11-29-eventmodelers-exchange.org)
lists what each direction loses and which of these concepts our format will adopt.

## Config

`em-browser.yaml` next to the model (or `--config PATH`); every key is optional, paths are relative to the config file.

```yaml
title: Library                     # page title (default: the model's `model` key)
lang: en                           # en | uk
output: viewer.html                # default: <model>.html next to the model
chapters: {lending: 2 Lending}     # chapter titles; override the model's own
requirements: [requirements.csv]   # CSV registers shown in Business requirements and on linked cards
requirement_columns: {code: code, text: text}  # optional fields: reference, source (URL), status
task_id: "T-{n:04d}"               # a task code per slice; n = slice order in the model (or set `task:` on a slice)
task_url: "https://tracker.example.com/issue/{task}"   # makes the task code a link
long_arrow_columns: 6              # farther event reads are dashed cards, their arrows drawn on selection; 0: off
chapter_map_min_events: 3          # chapter-map arcs with fewer events are shown on hover; 1: all
review: review-2026-11-27.org             # optional Org review, relative to this config file
agent:                                    # optional: the meeting agent run by em-browser
  cli: claude                             # claude (default) or codex (needs reads_outside_project: allowed)
  allowed: [claude, codex]                # the agents this project lets see it; [codex] = never Claude (below)
  profile: null                           # Codex: a profile in ~/.codex/config.toml, e.g. for an in-house model
  model: null                             # the CLI's own default model unless set
  run_seconds: 180                        # limits per run and per hour
  run_budget_usd: 0.5
  runs_per_hour: 30
diagram: mkdocs-sync.svg                  # optional diagram/source path shown in the review panel
```

**Projects that may use only their own models.** `agent: {allowed: [codex], profile: inhouse, reads_outside_project:
allowed}` makes Codex the only agent em-browser runs for the project: the meeting agent, *Start listening* and
`review --agent` start Codex (`codex exec --profile inhouse`, read-only, no saved session), never Claude; a `cli:
claude` is refused, and a failed Codex start says that Claude is not used instead. The in-house endpoint lives in
Codex's own configuration (a `model_provider` in the profile), not in em-browser. The start line and the Meeting panel
name the agent in force (`em-browser 0.21.0 · agent: Codex (codex), profile inhouse (this project allows only
Codex)`), the voice skill is installed for Codex only, and a voice agent that reports as `claude` is refused. Because
`em-browser.yaml` is committed, the rule holds on every computer that works on the project.

The review parser understands headings using the standard states `TODO`, `COMMENTED`, `ACCEPTED`, and `REJECTED`,
checklist entries such as `- [ ] =slice-id= — description`, `OPEN`/`DECIDED` question sub-headings under
`* Open questions` (answer in an `*** Answer` sub-heading; numbered list items still work), and model
references such as `[[file:event-model.yaml::id: slice-id][...]]`. Use the **Review** button in the generated page.
It reports `READY`, `NEEDS REVIEW`, or `BLOCKED`; it never changes the YAML model or the Org review. A REJECTED decision
blocks, unless a `#+superseded-by: D14` line under it names the decision of the same review that replaces it, or a
`#+final: <reason>` line marks it as "we do not do this" (the reviewer's *Final — nothing replaces it* button writes
it). A BLOCKED review lists each cause under the badge ("Blocked by") with what is wrong, the way out and a link to the
decision or checklist line; `em-browser check` prints the same lines, and `--json` has them as `blockers`. Review
texts are Org: `=code=`, `*bold*`, lists, tables and links are shown formatted.

In server mode, the browser watches both the model YAML and the Org review file over a live connection. Saving the YAML
updates the timeline, slice details, and search results without reloading the page. The browser keeps displaying the
last valid model while a YAML edit is incomplete. Saving the Org file refreshes the review panel and its status
indicators. A standalone HTML export reflects the model as it was when the export was generated.

In the interactive server panel, decision and checklist changes are submitted immediately. A slice on the checklist can
also be marked **Slice reviewed** from its detail panel. Each rationale or answer saves after three seconds without
input, including while the textarea still has focus. The backend checks the review file hash before applying each
change.

Each edited textarea is lightly red until its text saves successfully. Only that textarea turns lightly green, fading
to its normal color over about five seconds. Failed or stale saves remain visibly unsynchronized.

The meeting assistant adds three things to the review file: `#+consent:` lines, a `* Discussion` section with the notes
(`** N3 14:05`, each with a `#+screen:` status line), and proposals: decisions with a `#+proposal:` line and the change
as a `#+begin_src yaml` block. Text people or the agent wrote is escaped with Org's leading comma, so it can never become
a heading, a checklist item, a reviewer comment or an `Approved` line.

For the complete AI-agent collaboration loop—from model creation, through customer decisions in Org mode, to the
reviewed handoff back to the agent—see [docs/ai-agent-review-flow.org](docs/ai-agent-review-flow.org).

## Development

`just test`, `just review`, `just check` and `just build` wrap the common commands for the example model.

```sh
uv sync --extra server
uv run pytest                                        # rendering contract, review editor, server, meeting
uv run python tools/model_check.py --chapter meeting # every model scenario has a test named after it
uv run --with playwright pytest test_browser.py      # drives the generated page in Chromium (opt-in)
uv run --no-project --with tinycss2 python tools/vendor_basecoat.py 1.3.0   # re-vendor the Basecoat subset
```

## Licence

MIT, see [LICENSE](LICENSE).
