"""Point every test at the made-up data set in tests/fixtures/data, never at the real data/.

The real data/ is rewritten by CI four times a day, and a kuntapaatokset checkout carries none,
so tests that read it would pass or fail with the data. Every test module that reaches the
data imports this one; where in its imports does not matter. Importing it sets
KUNTAPAATOKSET_DATA for modules not yet imported and rebinds DATA_ROOT in those already
imported (each `from .crawl import DATA_ROOT` is a copy). Discovery imports every test module
before running any test, and test_bot.FixtureDataTest checks the result.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

FIXTURE_DATA = Path(__file__).resolve().parent / "fixtures" / "data"


def _data_modules():
    for name, module in list(sys.modules.items()):
        if (name == "bot" or name.startswith(("bot.", "kuntapaatokset"))) and hasattr(module, "DATA_ROOT"):
            yield module


def use_fixture_data() -> None:
    os.environ["KUNTAPAATOKSET_DATA"] = str(FIXTURE_DATA)
    for module in _data_modules():
        module.DATA_ROOT = FIXTURE_DATA


def data_roots() -> set[Path]:
    """DATA_ROOT of every loaded module that has one: a test checks it is the fixture only."""
    return {Path(module.DATA_ROOT) for module in _data_modules()}


use_fixture_data()
