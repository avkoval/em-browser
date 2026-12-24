---
name: em-browser-qa
description: Prepare the QA hand-over of a project that has an event-model.yaml — connect business requirements to the model's cards and write human-friendly test cases that cover every scenario, linked to cards and requirements, for a tester to follow in em-browser's HTML page or in Excel. Use when the user says "write test cases", "prepare this for QA", "QA hand-over", "map requirements to cards and tests", "update the test cases after the model changed", "зроби тест-кейси", "підготуй для QA".
---

# Test cases for QA from an Event Model

You connect three things: business requirement ↔ card (slice) with its scenarios ↔ test case. A tester who has never
seen the model or the code must be able to follow a test case on the screens, and everything the cards promise must be
tested. **Never edit `test-cases.yaml` by hand**: `em-browser tests --write` gives the numbers and remembers which
version of each scenario a test case was written for.

## The loop

1. `em-browser tests MODEL --todo --json` lists the gaps:

   | Gap | What to do |
   |---|---|
   | `requirements_without_cards`, `cards_without_requirement` | see "Requirements" below |
   | `not_covered` | write a test case, extend one, or record it as automated only |
   | `outdated` | the scenario changed: read it again and rewrite the test case, same `id` |
   | `scenario_missing` | the scenario was renamed or removed: rewrite the test case with its `id`, or remove it |
   | `repeated` | several test cases check it: merge them, unless the repetition has a reason |

2. Read the slices in the model (scenarios, screens, mockups, glossary), the requirement texts, and the real screens
   when the system runs: buttons and fields must have the names the tester sees.
3. Write the change to a file inside the project (or pipe it to `--write -`), then
   `em-browser tests MODEL --write FILE`. A refusal names the test case and step; nothing was written. Delete the file
   afterwards.
4. Repeat until `--todo` shows only what you can explain. Report what is left, and why.
5. Hand over: the user reviews the test cases and comments; apply every comment through `--write`. For QA,
   `em-browser MODEL` writes the offline HTML page with all links, `em-browser tests MODEL --export-xlsx` the workbook.

## The format

```yaml
cases:
  - title: Borrow a book and return it          # add id: TC-4 to rewrite an existing test case
    basis:                                      # optional: why this test case exists
      why: A copy that is out must not be lent twice
      source: R-04, second sentence             # optional: requirement clause, ticket, review decision, regression
      question: May staff lend a reserved copy? # optional: only while the BA has not answered it
    before: [Ann and Bob are members, The Pragmatic Programmer has one free copy]
    steps:
      - do: As Ann, open the catalogue and press Borrow next to The Pragmatic Programmer
        expect: The loan is confirmed; the due date is 21 days from today
        checks: {borrow-copy: [an available copy is lent for 21 days]}
      - do: As Bob, open the same book
        expect: No copy is available
remove: [TC-7]
automated_only:
  - {slice: remind-overdue, scenario: one reminder per overdue loan per day, reason: runs at night}
```

`checks` names the card and its scenarios exactly as in the model. A step that only leads to the next one has none.
Rewriting a test case replaces all of it: repeat its `basis` and `before`, or they are gone.

## A good test case

- **A natural flow, not a scenario retold.** Go through the screens as a person would: borrow, try to borrow the same
  copy again, return it. One flow often checks scenarios of several cards; do not set up the same thing again and
  again in separate test cases.
- **The refusals too.** What must not be possible is half of the model. Put a refusal right after the normal path
  that prepares it.
- **Short enough to finish and to report.** Up to about ten steps, one goal, a title that says the goal. When a step
  fails, the tester should not lose half a day of later steps.
- **Words from the screen.** No event names, commands, ids or field names from the model, unless the screen shows them.
- **Concrete data and an exact expected result**: "the due date is 21 days from today", not "it works". Avoid fixed
  dates that will be in the past.
- **`before` is what must already be true**: accounts, roles, data. Say how to get it when it is not obvious.
- **`basis` is why this case is worth running**, not what must be set up. A card can link to several requirements, so
  name the one (and the clause) behind this case. Name only a source you have read; without one, write the reason alone
  and never invent a ticket or decision. Put what the requirement leaves open in `question`, and remove it once answered.
- **Automated only is the exception**: night jobs, two saves at the same moment, internal files. Give the real reason;
  "hard to test" is not one.
- Write in the language of the project (`lang` in `em-browser.yaml`), with the words of its glossary.

## Requirements

Requirements live in the CSV registers named by `requirements:` in `em-browser.yaml`; a card names their codes in
`req:`. Link a card only when its behaviour really comes from that requirement, and never invent a requirement or a
code. The model is changed through its own review (the `event-model` skill): propose the links there, and name in your
report the requirements that no card implements. A project without a register still gets test cases.

## Never

- Never say that something passed or was tested: you write test cases, a person runs them.
- Never change a scenario so that a test case fits. When the model and the running system disagree, report it.
- No passwords, tokens or personal data: write "sign in as a member", not the credentials.

<!-- installed by em-browser 0.24.0; sha256 d4cbcf071b9970517da1a1160ff36f600726248b344cbdec327812664febf57c -->
