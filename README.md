# em-browser

Turns an [Event Modeling](https://eventmodeling.org) model written as YAML (`event-model.yaml`) into one self-contained HTML
page you can open in any browser, offline. The YAML stays the source of truth; the page is a generated, read-only view
that you regenerate after every model change.

![chapter view](docs/screenshot.png)

**How to use it** — static browser, live reviewer, and the loop with an AI agent: [docs/user-guide.md](docs/user-guide.md).
Instructions for AI agents writing models and review files: [AGENTS.md](AGENTS.md).

## What the page shows

- **Index:** chapters with counts of slices by type and scenarios; the model's glossary.
- **One timeline per chapter**, in the usual Event Modeling lanes: screens, commands / automations / translations, read
  models, events. Slices are columns.
- **Click a card:** the slice — type, screen and channels, command, read model, events, requirements with their text, a
  task link, the YAML line, and every scenario as Given / When / Then.
- **Click an event:** which slices produce it and which read it (across chapters), with an example.
- **Click an arrow:** only the scenarios behind that connection (e.g. the scenarios in which this command produces this
  event).
- **Events read from another chapter** are dashed cards that jump to the producing chapter.
- **Search** (`/`) over slices, commands, events, read models and requirement codes in all chapters.
- Zoom, light/dark theme, and a URL per view (`page.html#lending/cmd-borrow-copy`) for bookmarks and links.
- **Review gate:** optionally inspect an Org review's decisions, slice checklist, open questions, approval marker, and
  model/reference mismatches without leaving the generated page.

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

For local development, use an editable installation so changes in the checkout
are immediately available:

```sh
uv tool install --editable '.[server]'
```

The `[server]` extra installs Starlette, Uvicorn, Datastar, and the form parser.
No manual symlink or system-wide Python installation is required. Manage the
standalone command with:

```sh
uv tool list
uv tool upgrade em-browser
uv tool uninstall em-browser
```

The generated browser is one self-contained, network-free HTML file. The
interactive reviewer serves the same page and saves your review changes:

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
```

Install the optional local reviewer with `uv sync --extra server`. It serves the same model browser and lets a reviewer
change Org decision states, checklist items, and open-question answers. It binds to `127.0.0.1` by default and uses
the review file's SHA-256 fingerprint to reject stale saves. Each save keeps an Emacs numbered backup
(`review.org.~N~`, 5 newest) next to the file; in Emacs Dired, `~` or `.` flags them for deletion.

The page is rendered entirely in Python (Jinja2 templates in `em_browser_ui/`); its only script is the vendored
[Datastar](https://data-star.dev) bundle, inlined so the file works offline. Styling uses shadcn theme tokens and a
small vendored [Basecoat](https://basecoatui.com) subset. See "Datastar implementation" in
`docs/ai-agent-review-flow.org`.

## Model format

```yaml
model: library
glossary: {loan: a copy lent to a member}          # optional
chapters:                                          # optional: chapter titles (map or list of {id, title})
  - {id: lending, title: 2 Lending}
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

Events and commands are flat maps with a `type`. Other keys on a slice (`phase`, `route`, `task`) are shown when present.
Full examples: [lending library](examples/library/event-model.yaml) and [Em Browser's own workflow](examples/em-browser/event-model.yaml).

## Config

`em-browser.yaml` next to the model (or `--config PATH`); every key is optional, paths are relative to the config file.

```yaml
title: Library                     # page title (default: the model's `model` key)
lang: en                           # en | uk
output: viewer.html                # default: <model>.html next to the model
chapters: {lending: 2 Lending}     # chapter titles; override the model's own
requirements: [requirements.csv]   # CSV registers with the requirement text, shown on the slice
requirement_columns: {code: code, text: text}
task_id: "T-{n:04d}"               # a task code per slice; n = slice order in the model (or set `task:` on a slice)
task_url: "https://tracker.example.com/issue/{task}"   # makes the task code a link
review: review-2026-11-27.org             # optional Org review, relative to this config file
diagram: mkdocs-sync.svg                  # optional diagram/source path shown in the review panel
```

The review parser understands headings using the standard states `TODO`, `COMMENTED`, `ACCEPTED`, and `REJECTED`,
checklist entries such as `- [ ] =slice-id= — description`, `OPEN`/`DECIDED` question sub-headings under
`* Open questions` (answer in an `*** Answer` sub-heading; numbered list items still work), and model
references such as `[[file:event-model.yaml::id: slice-id][...]]`. Use the **Review** button in the generated page.
It reports `READY`, `NEEDS REVIEW`, or `BLOCKED`; it never changes the YAML model or the Org review.

In server mode, the browser watches both the model YAML and the Org review file
over a live connection. Saving the YAML updates the timeline, slice details, and
search results without reloading the page. The browser keeps displaying the
last valid model while a YAML edit is incomplete. Saving the Org file refreshes
the review panel and its status indicators. A standalone HTML export reflects
the model as it was when the export was generated.

In the interactive server panel, decision and checklist changes are submitted
immediately. A slice on the checklist can also be marked **Slice reviewed**
from its detail panel. Each rationale or answer saves after three seconds without input,
including while the textarea still has focus. The backend checks the review
file hash before applying each change.

Each edited textarea is lightly red until its text saves successfully. Only
that textarea turns lightly green, fading to its normal color over about five
seconds. Failed or stale saves remain visibly unsynchronized.

For the complete AI-agent collaboration loop—from model creation, through
customer decisions in Org mode, to the reviewed handoff back to the agent—see
[docs/ai-agent-review-flow.org](docs/ai-agent-review-flow.org).

## Development

```sh
uv sync --extra server
uv run pytest                                        # rendering contract, review editor, server fragments
uv run --with playwright pytest test_browser.py      # drives the generated page in Chromium (opt-in)
uv run --no-project --with tinycss2 python tools/vendor_basecoat.py 1.3.0   # re-vendor the Basecoat subset
```

## Licence

MIT, see [LICENSE](LICENSE).
