"""bot/trim.py: what stays of an earlier meeting, and that the brief does not change with it."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from kuntapaatokset import config

from bot.brief import analyze_meeting
from bot.related import Index
from bot.trim import trim_dir, trim_item, trim_meeting
from tests.fixture import FIXTURE_DATA

TODAY = "2026-10-01"
FIXTURE_MEETING = FIXTURE_DATA / "kirkkonummi" / "meetings" / "kunnanhallitus" / "9001.json"


def _minutes() -> dict:
    meeting = json.loads(FIXTURE_MEETING.read_text(encoding="utf-8"))
    vote = meeting["items"][1]["votes"][0]
    vote["jaa"] = ["Matti Mallikas"]
    vote["raw"] = "Jaa: Matti Mallikas"
    meeting["items"][1]["attachments"] = [{"title": "Liite 1"}]
    return meeting


def _agenda(date: str) -> dict:
    return {
        "id": "9200",
        "body": "Kunnanhallitus",
        "doctype": "Esityslista",
        "date": date,
        "url": "https://example.invalid/meeting/9200",
        "items": [
            {
                "id": "9200-3",
                "ordinal": "3",
                "title": "Testikadun liikennejärjestelyt",
                "case_no": "77/10.00.00/2026",
                "url": "https://example.invalid/item/9200-3",
                "sections": {"ehdotus": "Hyväksytään 120 000 euron määräraha."},
            }
        ],
    }


def _index(meeting: dict) -> Index:
    idx = Index()
    for item in meeting["items"]:
        entry = {
            "meeting_id": meeting["id"],
            "date": meeting["date"],
            "body": meeting["body"],
            "body_slug": "kunnanhallitus",
            "doctype": meeting["doctype"],
            "item": item,
        }
        idx.entries.append(entry)
        idx.by_case.setdefault(item["case_no"], []).append(entry)
    return idx


class TrimMeetingTest(unittest.TestCase):
    def test_minutes_lose_texts_and_voter_names(self):
        item = trim_meeting(_minutes(), TODAY)["items"][1]
        self.assertEqual(
            set(item),
            {"id", "ordinal", "title", "url", "decision", "case_no", "dissents", "votes", "proposals"},
        )
        self.assertEqual(item["dissents"], [{"parties": ["vihr"]}])
        self.assertEqual(set(item["votes"][0]), {"totals", "parties", "direction"})
        self.assertNotIn("Mallikas", json.dumps(item, ensure_ascii=False))

    def test_is_idempotent(self):
        once = trim_meeting(_minutes(), TODAY)
        self.assertEqual(trim_meeting(once, TODAY), once)

    def test_agenda_stays_whole_until_the_day_after(self):
        for date in (TODAY, "2026-10-05"):
            self.assertEqual(trim_meeting(_agenda(date), TODAY), _agenda(date))
        self.assertNotIn("sections", trim_meeting(_agenda("2026-09-30"), TODAY)["items"][0])

    def test_totals_are_counted_when_only_names_are_stored(self):
        vote = trim_item({"votes": [{"jaa": ["A", "B"], "ei": ["C"], "suspect": True}]})["votes"][0]
        self.assertEqual(vote["totals"], {"jaa": 2, "ei": 1, "tyhja": 0})
        self.assertTrue(vote["suspect"])

    def test_unnamed_initiative_stays_an_initiative(self):
        item = trim_item({"title": "Aloite", "initiative": {"proposer": "Matti Mallikas"}})
        self.assertEqual(item["initiative"], {"ref": None, "party": None, "name": None})

    def test_brief_is_the_same_from_trimmed_history(self):
        muni = config.load("kirkkonummi")
        full, trimmed = (
            analyze_meeting(muni, _agenda("2026-10-05"), "kunnanhallitus", idx=_index(m), focus="vihr")
            for m in (_minutes(), trim_meeting(_minutes(), TODAY))
        )
        self.assertTrue(full["items"][0]["history"])
        self.assertTrue(full["items"][0]["dissents"])
        self.assertEqual(trimmed, full)


class TrimDirTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bodies = [{"name": "Kunnanhallitus"}, {"name": "Testineuvosto"}]
        (self.root / "bodies.json").write_text(json.dumps(bodies), encoding="utf-8")
        for slug in ("kunnanhallitus", "testineuvosto"):
            (self.root / "meetings" / slug).mkdir(parents=True)
            (self.root / "meetings" / slug / "1.json").write_text(json.dumps(_minutes()), encoding="utf-8")

    def _bodies(self) -> list[str]:
        return [b["name"] for b in json.loads((self.root / "bodies.json").read_text(encoding="utf-8"))]

    def test_drops_excluded_bodies_and_then_changes_nothing(self):
        (self.root / "EXCLUDE").write_text("testineuvosto\n", encoding="utf-8")
        self.assertEqual(trim_dir(self.root, TODAY), {"toimielimia_pois": 1, "karsittu": 1})
        self.assertEqual(self._bodies(), ["Kunnanhallitus"])
        self.assertFalse((self.root / "meetings" / "testineuvosto").exists())
        self.assertEqual(trim_dir(self.root, TODAY), {"toimielimia_pois": 0, "karsittu": 0})

    def test_keeps_every_body_without_an_exclude_file(self):
        before = copy.deepcopy(self._bodies())
        self.assertEqual(trim_dir(self.root, TODAY), {"toimielimia_pois": 0, "karsittu": 2})
        self.assertEqual(self._bodies(), before)


if __name__ == "__main__":
    unittest.main()
