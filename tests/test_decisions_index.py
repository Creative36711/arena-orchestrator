"""card-12, пункт 7: каждый номер D-NNN, который встречается в репозитории, имеет
заголовок в docs/process/DECISIONS.md, а описания не содержат сведений о ПК и Drive."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DECISIONS = ROOT / "docs" / "process" / "DECISIONS.md"
SUFFIXES = {".py", ".md", ".txt", ".json", ".yml", ".yaml", ".html", ".js", ".toml", ".cfg"}
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "google_drive"}
ID_RE = re.compile(r"\bD-\d{3}\b")
HEADER_RE = re.compile(r"^## (D-\d{3})\b", re.M)


def _repo_files():
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix in SUFFIXES and not (set(path.relative_to(ROOT).parts) & SKIP_DIRS):
            yield path


class TestDecisionHeaders(unittest.TestCase):

    def test_every_decision_id_in_repo_has_header(self):
        headers = set(HEADER_RE.findall(DECISIONS.read_text(encoding="utf-8")))
        used = {}
        for path in _repo_files():
            if path == DECISIONS:
                continue
            for found in ID_RE.findall(path.read_text(encoding="utf-8", errors="ignore")):
                used.setdefault(found, path.relative_to(ROOT).as_posix())
        missing = {ident: where for ident, where in used.items() if ident not in headers}
        self.assertEqual(missing, {}, "нет заголовка в DECISIONS.md")

    def test_decisions_do_not_name_pc_supabase_or_drive_ids(self):
        text = DECISIONS.read_text(encoding="utf-8")
        for forbidden in ("DESKTOP-", "ubqutgduaoggrojjgrgp", "1uCQ", "supabase.co"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
