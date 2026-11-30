# Event Modelers JSON fixtures

- `eventmodeling.schema.json`: the published schema, copied unchanged from [dilgerma/event-modeling-spec](https://github.com/dilgerma/event-modeling-spec) on 2026-11-29 (MIT, per its README). The tests validate em-browser's exports against it.
- `cart.json`: a small model written for em-browser's tests in the shape of the tool's real exports, including what the published schema does not allow (`chapter`, `codeGen`, `notes`, `screenLayouts`, `lane`, `sliceType: UNDEFINED`), typed fields without examples and an `Error-Case` specification.
