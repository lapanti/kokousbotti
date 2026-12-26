"""scripts/sync-data.sh, run on a copy in a temporary tree against a throwaway git repository."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import kuntapaatokset

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "sync-data.sh"
# A throwaway repository: none of the user's git config (signing, hooks) applies to it.
# Inherited GIT_DIR or GIT_INDEX_FILE (a git hook sets them) would point it at the real repository.
GIT_ENV = {
    **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}

# The parser package the tests run with: the throwaway checkout below holds only data.
KP_PATH = str(Path(kuntapaatokset.__file__).resolve().parent.parent)
MINUTES = {
    "id": "1",
    "doctype": "Pöytäkirja",
    "date": "2026-09-01",
    "items": [{"title": "Testiasia", "sections": {"selostus": "Teksti."}}],
}


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=GIT_ENV, check=True, capture_output=True, text=True
    ).stdout.strip()


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
class SyncDataTest(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bot = tmp / "bot"
        (self.bot / "scripts").mkdir(parents=True)
        shutil.copy(SCRIPT, self.bot / "scripts" / "sync-data.sh")
        shutil.copytree(SCRIPT.parent.parent / "bot", self.bot / "bot")  # the script runs `bot trim`
        self.kp = tmp / "kp"
        src = self.kp / "data" / "testikunta"
        for slug in ("lautakunta", "testineuvosto"):
            (src / "meetings" / slug).mkdir(parents=True)
            (src / "meetings" / slug / "1.json").write_text(json.dumps(MINUTES))
        (src / "bodies.json").write_text(json.dumps([{"name": "Lautakunta"}, {"name": "Testineuvosto"}]))
        (src / "candidates-2025.json").write_text("[]")  # derived: not copied
        _git("init", "-q", "-b", "main", cwd=self.kp)
        _git("add", ".", cwd=self.kp)
        _git("commit", "-q", "-m", "data", cwd=self.kp)
        self.rev = _git("rev-parse", "HEAD", cwd=self.kp)

    def _push(self):
        remote = self.kp.parent / "remote.git"
        _git("init", "-q", "--bare", str(remote), cwd=self.kp)
        _git("remote", "add", "origin", str(remote), cwd=self.kp)
        _git("push", "-q", "origin", "main", cwd=self.kp)

    def _sync(self, muni: str = "testikunta") -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(self.bot / "scripts" / "sync-data.sh"), str(self.kp), muni],
            env={**GIT_ENV, "PYTHONPATH": KP_PATH},
            cwd=self.kp.parent,  # not the repository: `-m bot` would find its package there
            capture_output=True,
            text=True,
        )

    def test_trims_the_copy(self):
        exclude = self.bot / "data" / "testikunta" / "EXCLUDE"
        exclude.parent.mkdir(parents=True)
        exclude.write_text("testineuvosto\n")
        self._push()
        proc = self._sync()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        meetings = exclude.parent / "meetings"
        self.assertEqual([p.name for p in meetings.iterdir()], ["lautakunta"])
        item = json.loads((meetings / "lautakunta" / "1.json").read_text())["items"][0]
        self.assertEqual(item, {"title": "Testiasia"})

    def test_copies_without_rosters_and_records_the_ref(self):
        self._push()
        proc = self._sync()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        dst = self.bot / "data" / "testikunta"
        self.assertTrue((dst / "meetings" / "lautakunta" / "1.json").exists())
        self.assertFalse((dst / "candidates-2025.json").exists())
        self.assertTrue((dst / "SOURCE").read_text().startswith(f"kuntapaatokset {self.rev[:7]}\n"))
        self.assertEqual((self.bot / "KUNTAPAATOKSET_REF").read_text().strip(), self.rev)

    def test_copies_rosters(self):
        (self.kp / "data" / "testikunta" / "roster-KV-2025.json").write_text("{}")
        _git("add", ".", cwd=self.kp)
        _git("commit", "-q", "-m", "roster", cwd=self.kp)
        self._push()
        self.assertEqual(self._sync().returncode, 0)
        self.assertTrue((self.bot / "data" / "testikunta" / "roster-KV-2025.json").exists())

    def test_refuses_an_unpushed_commit(self):
        proc = self._sync()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("push it first", proc.stderr)
        self.assertFalse((self.bot / "data").exists())
        self.assertFalse((self.bot / "KUNTAPAATOKSET_REF").exists())

    def test_refuses_bad_slug(self):
        self._push()
        for muni in ("../x", ".hidden"):
            self.assertEqual(self._sync(muni).returncode, 1, muni)


if __name__ == "__main__":
    unittest.main()
