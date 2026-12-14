# em-browser's own tasks. `just` lists them.

model := "examples/em-browser/event-model.yaml"

default:
    @just --list

# the live reviewer of em-browser's own model (the first unfinished review); e.g. `just review --open`
review *args:
    uv run --extra server em-browser review {{model}} --verbose {{args}}

# the review gate of em-browser's own model
check *args:
    uv run em-browser check {{model}} {{args}}

# write the offline HTML browser of em-browser's own model
build *args:
    uv run em-browser {{model}} {{args}}

# the test suite
test *args:
    uv run --extra server pytest {{args}}
