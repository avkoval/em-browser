"""Exchange with Event Modelers JSON (examples/em-browser/event-model.yaml, chapter `exchange`; review 2026-11-29).

One test per model scenario, named after it (tools/model_check.py matches them).
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

import em_browser
import eventmodelers
import meeting

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "examples" / "library" / "event-model.yaml"
CART = ROOT / "examples" / "eventmodelers" / "cart.json"
SCHEMA = json.loads((ROOT / "examples" / "eventmodelers" / "eventmodeling.schema.json").read_text(encoding="utf-8"))

try:
    import jsonschema
except ImportError:  # dev dependency
    jsonschema = None


def export(model=LIBRARY, **options):
    cfg, base = em_browser.load_config(model, None)
    return eventmodelers.export_model(model, cfg, base, **options)


def slice_of(doc, title):
    return next(s for s in doc["slices"] if s["title"] == title)


def elements(s):
    return [e for key in ("screens", "commands", "events", "readmodels", "processors") for e in s[key]]


def project(model_text=None):
    """A temporary git project with the library model (or the given text) in model/."""
    directory = tempfile.TemporaryDirectory()
    folder = Path(directory.name)
    (folder / ".git").mkdir()
    (folder / "model").mkdir()
    (folder / "model" / "event-model.yaml").write_text(model_text or LIBRARY.read_text(encoding="utf-8"),
                                                       encoding="utf-8")
    return directory, folder


def without(model: dict, *keys) -> dict:
    return {**model, "slices": [{k: v for k, v in s.items() if k not in keys} for s in model["slices"]]}


class ExportEventmodelersJson(unittest.TestCase):
    @unittest.skipIf(jsonschema is None, "needs the dev dependency jsonschema")
    def test_the_library_model_exports_as_a_file_the_published_schema_accepts(self):
        doc, info = export()
        jsonschema.Draft7Validator(SCHEMA).validate(doc)
        self.assertEqual((len(doc["slices"]), info["specifications"], info["not_exported"]), (7, 9, ["glossary"]))

    def test_a_message_keeps_its_name_in_a_tag_next_to_a_human_title(self):
        event = slice_of(export()[0], "Borrow Copy")["events"][0]
        self.assertEqual((event["type"], event["title"]), ("EVENT", "Loan Started"))
        self.assertIn("em:loan/started", event["tags"])

    def test_field_types_are_inferred_from_the_scenario_values(self):
        fields = {f["name"]: f for f in slice_of(export()[0], "Borrow Copy")["events"][0]["fields"]}
        self.assertEqual((fields["loan"]["type"], fields["loan"]["example"]), ("String", "l-1"))
        self.assertEqual((fields["due"]["type"], fields["due"]["example"]), ("Date", "2026-12-15"))
        self.assertEqual(eventmodelers.infer_type(21), ("Int", "21"))
        self.assertEqual(eventmodelers.infer_type(1.5), ("Double", "1.5"))
        self.assertEqual(eventmodelers.infer_type(True), ("Boolean", "true"))

    def test_a_scenario_becomes_a_specification_with_example_values(self):
        spec = next(sp for sp in slice_of(export()[0], "Borrow Copy")["specifications"]
                    if sp["title"] == "a copy already out is a conflict")
        steps = lambda part: [(st["type"], st["title"]) for st in spec[part]]
        self.assertEqual(steps("given"), [("SPEC_EVENT", "Copy Added"), ("SPEC_EVENT", "Loan Started")])
        self.assertEqual(steps("when"), [("SPEC_COMMAND", "Loan Start")])
        self.assertEqual(steps("then"), [("SPEC_ERROR", "conflict")])
        self.assertIn({"name": "member", "type": "String", "example": "m-bob"}, spec["when"][0]["fields"])

    def test_a_read_model_scenario_becomes_a_specification_on_the_read_model_its_parameters_a_comment(self):
        spec = slice_of(export()[0], "Overdue Loans")["specifications"][0]
        self.assertEqual([(st["type"], st["title"]) for st in spec["then"]], [("SPEC_READMODEL", "Overdue Loans")])
        self.assertEqual(spec["comments"], [{"description": "params: {today: 2026-12-16}"}])

    def test_route_channels_requirements_task_and_chapter_are_carried_over(self):
        text = LIBRARY.read_text(encoding="utf-8").replace("    command: loan/start\n",
                                                           "    command: loan/start\n    route: POST /loans\n")
        directory, folder = project(text)
        self.addCleanup(directory.cleanup)
        shutil.copy(LIBRARY.parent / "em-browser.yaml", folder / "model")
        shutil.copy(LIBRARY.parent / "requirements.csv", folder / "model")
        s = slice_of(export(folder / "model" / "event-model.yaml")[0], "Borrow Copy")
        self.assertEqual((s["ticketNumber"], s["context"]), ("T-004", "Library"))
        self.assertEqual(s["commands"][0]["apiEndpoint"], "POST /loans")
        self.assertIn("req:R-04", s["commands"][0]["tags"])
        self.assertIn("channel:web", s["screens"][0]["tags"])
        self.assertTrue(all("chapter:lending" in e["tags"] for e in elements(s)))

    def test_storylines_screen_images_tables_and_processors_are_exported(self):
        text = LIBRARY.read_text(encoding="utf-8")
        text = text.replace("slices:\n", "storylines:\n  - {id: borrowing, title: Borrowing, slices: [borrow-copy, "
                                         "return-copy]}\n\nslices:\n", 1)
        text = text.replace("    screen: catalogue\n    channels: [web, mobile]\n    command: loan/start\n",
                            "    screen: catalogue\n    channels: [web, mobile]\n    command: loan/start\n"
                            "    screen_image: https://example.org/catalogue.png\n")
        text = text.replace("  - id: overdue-loans\n    chapter: lending\n    type: state-view\n",
                            "  - id: overdue-loans\n    chapter: lending\n    type: state-view\n    table: overdue_loans\n")
        text = text.replace("    read_model: overdue-loans\n    command: reminder/send\n",
                            "    read_model: overdue-loans\n    command: reminder/send\n    processor: send-reminders\n")
        directory, folder = project(text)
        self.addCleanup(directory.cleanup)
        doc, _ = export(folder / "model" / "event-model.yaml")
        if jsonschema:
            jsonschema.Draft7Validator(SCHEMA).validate(doc)
        borrow = slice_of(doc, "Borrow Copy")
        self.assertEqual([st["title"] for st in borrow["storylines"]], ["Borrowing"])
        self.assertEqual(borrow["screenImages"][0]["url"], "https://example.org/catalogue.png")
        table = slice_of(doc, "Overdue Loans")["tables"][0]
        self.assertEqual((table["title"], [f["name"] for f in table["fields"]]), ("overdue_loans", ["loans"]))
        self.assertEqual(slice_of(doc, "Remind Overdue")["processors"][0]["title"], "send-reminders")

    @unittest.skipIf(jsonschema is None, "needs the dev dependency jsonschema")
    def test_chapters_are_exported_in_the_tools_own_chapter_key_on_request(self):
        doc, _ = export(with_chapters=True)
        self.assertEqual(slice_of(doc, "Borrow Copy")["chapter"], "2 Lending")
        self.assertFalse(jsonschema.Draft7Validator(SCHEMA).is_valid(doc))
        self.assertNotIn("chapter", slice_of(export()[0], "Borrow Copy"))

    def test_element_ids_stay_the_same_from_one_export_to_the_next(self):
        self.assertEqual(export()[0], export()[0])
        ids = [e["id"] for s in export()[0]["slices"] for e in elements(s)]
        self.assertEqual(len(ids), len(set(ids)))

    def test_an_export_outside_the_project_root_is_refused(self):
        directory, folder = project()
        self.addCleanup(directory.cleanup)
        code = eventmodelers.cli(["export", str(folder / "model" / "event-model.yaml"), "-o",
                                  str(folder.parent / "x.json")])
        self.assertEqual(code, 2)
        self.assertFalse((folder.parent / "x.json").exists())


class ImportEventmodelersJson(unittest.TestCase):
    def test_an_exported_model_imports_back_unchanged(self):
        source = yaml.load(LIBRARY.read_text(encoding="utf-8"), em_browser.Loader)
        doc, _ = export(with_chapters=True)
        imported, warnings = eventmodelers.import_model(doc)
        # the task numbers come from the config, so the import adds them as `task`
        self.assertEqual(without(imported, "task")["slices"], source["slices"])
        self.assertEqual(imported["chapters"], source["chapters"])
        again = yaml.load(eventmodelers.to_yaml(imported), em_browser.Loader)
        self.assertEqual(without(again, "task")["slices"], source["slices"])

    def test_the_em_browser_model_round_trips_too(self):
        model = ROOT / "examples" / "em-browser" / "event-model.yaml"
        source = yaml.load(model.read_text(encoding="utf-8"), em_browser.Loader)
        imported, warnings = eventmodelers.import_model(export(model, with_chapters=True)[0])
        self.assertEqual(imported["slices"], source["slices"])
        self.assertEqual(warnings, [])

    def test_an_export_from_the_tool_becomes_slices_in_our_format(self):
        imported, _ = eventmodelers.import_model(json.loads(CART.read_text(encoding="utf-8")))
        s = next(s for s in imported["slices"] if s["id"] == "submit-cart")
        self.assertEqual((s["type"], s["command"], s["events"], s["chapter"]),
                         ("state-change", "cart/submit-cart", ["cart/cart-submitted"], "shopping"))
        self.assertEqual(imported["model"], "Cart demo")
        items = next(s for s in imported["slices"] if s["id"] == "cart-items")
        self.assertEqual((items["type"], items["read_model"], items["events"]),
                         ("state-view", "cart-items", ["cart/item-added"]))
        em_browser.build_model_data(Path("event-model.yaml"), {}, Path("."), "en",
                                    source=eventmodelers.to_yaml(imported).encode())

    def test_typed_fields_without_example_values_become_type_placeholders_in_the_scenarios(self):
        imported, _ = eventmodelers.import_model(json.loads(CART.read_text(encoding="utf-8")))
        sc = next(s for s in imported["slices"] if s["id"] == "add-item")["gwt"][0]
        self.assertEqual(sc["name"], "spec: At most 3 Items")
        self.assertEqual(sc["when"], {"type": "cart/add-item", "aggregateId": "UUID", "price": "Decimal"})
        self.assertEqual(sc["then_error"], "can only add 3 items to the cart")
        self.assertEqual(len(sc["given"]), 3)

    def test_storylines_screen_images_tables_and_processors_are_imported_into_their_optional_keys(self):
        imported, warnings = eventmodelers.import_model(json.loads(CART.read_text(encoding="utf-8")))
        by_id = {s["id"]: s for s in imported["slices"]}
        self.assertEqual(imported["storylines"], [{"id": "checkout", "title": "Checkout",
                                                   "slices": ["add-item", "submit-cart"]}])
        self.assertEqual(by_id["add-item"]["screen_image"], "https://example.org/cart.png")
        self.assertNotIn("screen_image", by_id["submit-cart"])
        self.assertIn("screenImages of submit-cart: not an http(s) URL", warnings)
        self.assertEqual(by_id["cart-items"]["table"], "cart_items")
        self.assertEqual(by_id["publish-carts"]["processor"], "cart-publisher")

    def test_keys_outside_the_schema_and_an_undefined_slice_type_are_read_with_warnings(self):
        imported, warnings = eventmodelers.import_model(json.loads(CART.read_text(encoding="utf-8")))
        self.assertEqual(next(s for s in imported["slices"] if s["id"] == "cart-published")["type"], "state-change")
        self.assertIn("cart-published: sliceType UNDEFINED, taken as state-change from its elements", warnings)
        self.assertIn("ignored keys: codeGen, lane, notes, screenLayouts", warnings)

    def test_a_file_that_is_not_an_event_model_is_refused(self):
        for doc in ({"name": "package", "version": "1.0"}, [], {"slices": "x"}, {"slices": [{"title": 3}]}):
            with self.subTest(doc=doc), self.assertRaises(eventmodelers.ImportError_) as caught:
                eventmodelers.import_model(doc)
            self.assertEqual(caught.exception.category, "invalid")

    def test_an_existing_model_is_not_overwritten(self):
        directory, folder = project()
        self.addCleanup(directory.cleanup)
        shutil.copy(CART, folder / "model" / "cart.json")
        before = (folder / "model" / "event-model.yaml").read_text(encoding="utf-8")
        code = eventmodelers.cli(["import", str(folder / "model" / "cart.json"), "-o",
                                  str(folder / "model" / "event-model.yaml")])
        self.assertEqual(code, 1)
        self.assertEqual((folder / "model" / "event-model.yaml").read_text(encoding="utf-8"), before)
        self.assertEqual(eventmodelers.cli(["import", str(folder / "model" / "cart.json"), "-o",
                                            str(folder / "model" / "cart.yaml")]), 0)
        self.assertIn("id: submit-cart", (folder / "model" / "cart.yaml").read_text(encoding="utf-8"))

    def test_a_source_file_outside_the_project_root_is_refused(self):
        directory, folder = project()
        self.addCleanup(directory.cleanup)
        shutil.copy(CART, folder.parent / "cart.json")
        self.addCleanup(lambda: (folder.parent / "cart.json").unlink(missing_ok=True))
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = eventmodelers.cli(["import", str(folder.parent / "cart.json"), "-o",
                                      str(folder / "model" / "cart.yaml")])
        self.assertEqual(code, 2)
        self.assertIn("copy it into the project first, e.g. model/inbox/", err.getvalue())

    def proposal_project(self):
        directory, folder = project()
        self.addCleanup(directory.cleanup)
        # the same project exports and imports: its config (task numbers, requirements) comes along
        shutil.copy(LIBRARY.parent / "em-browser.yaml", folder / "model")
        shutil.copy(LIBRARY.parent / "requirements.csv", folder / "model")
        (folder / "model" / "review.org").write_text("#+TODO: TODO COMMENTED | ACCEPTED REJECTED\n\n* Decisions\n",
                                                     encoding="utf-8")
        return folder

    def test_an_import_into_an_existing_model_becomes_one_proposal_in_the_review(self):
        folder = self.proposal_project()
        doc, _ = export(LIBRARY)
        borrow = slice_of(doc, "Borrow Copy")
        borrow["specifications"] = borrow["specifications"][:1]
        doc["slices"] = [borrow] + json.loads(CART.read_text(encoding="utf-8"))["slices"][:2]
        (folder / "model" / "inbox").mkdir()
        (folder / "model" / "inbox" / "cart.json").write_text(json.dumps(doc), encoding="utf-8")
        model = folder / "model" / "event-model.yaml"
        code = eventmodelers.cli(["import", str(folder / "model" / "inbox" / "cart.json"), "--propose",
                                  "--model", str(model), "--review", str(folder / "model" / "review.org")])
        self.assertEqual(code, 0)
        state = meeting.parse((folder / "model" / "review.org").read_text(encoding="utf-8"))
        proposal = state["proposals"]["D1"]
        self.assertEqual(proposal["title"], "Import cart.json: 2 new slices, 1 changed")
        self.assertEqual(meeting.change_summary(meeting.parse_change(proposal["change"])),
                         {"add_slices": ["add-item", "submit-cart"], "replace_slices": ["borrow-copy"],
                          "chapters": ["shopping"]})
        self.assertEqual(model.read_text(encoding="utf-8"), LIBRARY.read_text(encoding="utf-8"))

    def test_an_imported_slice_that_is_already_in_the_model_unchanged_is_left_out_of_the_proposal(self):
        folder = self.proposal_project()
        doc, _ = export(LIBRARY, with_chapters=True)
        (folder / "model" / "own.json").write_text(json.dumps(doc), encoding="utf-8")
        review = folder / "model" / "review.org"
        before = review.read_text(encoding="utf-8")
        code = eventmodelers.cli(["import", str(folder / "model" / "own.json"), "--propose",
                                  "--model", str(folder / "model" / "event-model.yaml"), "--review", str(review)])
        self.assertEqual(code, 0)
        self.assertEqual(review.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
