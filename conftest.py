"""Test-suite settings. Derived diagrams (a sequence per slice, context maps, a mind map) start PlantUML and D2 for
every generated page; the suite builds hundreds of pages, so they are off here and on in test_diagrams.py."""

import os

os.environ.setdefault("EM_BROWSER_DERIVED_DIAGRAMS", "0")
