# em-browser

Turns an [Event Modeling](https://eventmodeling.org) model written as YAML (`event-model.yaml`) into one self-contained HTML
page you can open in any browser, offline. The YAML stays the source of truth; the page is a generated, read-only view
that you regenerate after every model change.

![chapter view](docs/screenshot.png)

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

## Install

Python 3.10+ and PyYAML (Arch: `pacman -S python-yaml`; elsewhere `pip install pyyaml`). No other dependencies; the
page itself loads nothing from the network.

```sh
git clone <this repo> ~/dev/em-browser
ln -s ~/dev/em-browser/em_browser.py ~/bin/em-browser     # any directory on PATH
```

## Use

```sh
em-browser model/event-model.yaml                 # -> model/event-model.html
em-browser model/event-model.yaml -o docs/em.html --open
em-browser model/event-model.yaml --lang uk       # page labels: en (default) or uk
em-browser examples/library/event-model.yaml --open
```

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
A full example: [examples/library/event-model.yaml](examples/library/event-model.yaml).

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
```

## Licence

MIT, see [LICENSE](LICENSE).
