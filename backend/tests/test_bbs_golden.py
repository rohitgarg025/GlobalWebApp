"""Golden tests: the engine against approved BBS sheets, within rounding tolerance.

Past company BBS sheets are company data and must not be committed (the repo is public).
Put them as JSON files in a private folder and point BBS_GOLDEN_DIR at it; the committed
`fixtures/bbs_golden/` only holds made-up, hand-calculated cases that test this harness.

File format:
  {"name": "...", "settings": {<BbsSettings overrides>},
   "tolerance": {"cut_mm": 5, "weight_pct": 1.0},
   "members": [<MemberSpec>...],
   "expected": [{"bar_mark": "B1-1", "cut_length_mm": 5160, "nos": 4, "weight_kg": 18.35}, ...]}

Run: python -m unittest discover -s tests
"""
import json
import os
import unittest
from pathlib import Path

from app.services.bbs.calc import BbsSettings, MemberSpec, generate

COMMITTED = Path(__file__).parent / "fixtures" / "bbs_golden"


def golden_files() -> list[Path]:
    files = sorted(COMMITTED.glob("*.json"))
    extra = os.getenv("BBS_GOLDEN_DIR")
    if extra:
        files += sorted(Path(extra).glob("*.json"))
    return files


def compare(case: dict) -> list[str]:
    """Differences between the engine and an approved sheet (empty = within tolerance)."""
    s = BbsSettings(**case.get("settings", {}))
    tol = {"cut_mm": s.rounding_mm, "weight_pct": 1.0, **case.get("tolerance", {})}
    rows = {r.bar_mark: r for r in generate([MemberSpec(**m) for m in case["members"]], s)}
    errors = []
    for exp in case["expected"]:
        r = rows.get(exp["bar_mark"])
        if r is None:
            errors.append(f"{exp['bar_mark']}: not produced")
            continue
        if "cut_length_mm" in exp and abs(r.cut_length_mm - exp["cut_length_mm"]) > tol["cut_mm"]:
            errors.append(f"{exp['bar_mark']}: cut {r.cut_length_mm} vs {exp['cut_length_mm']}")
        if "nos" in exp and r.nos != exp["nos"]:
            errors.append(f"{exp['bar_mark']}: nos {r.nos} vs {exp['nos']}")
        if "weight_kg" in exp and exp["weight_kg"]:
            pct = abs(r.weight_kg - exp["weight_kg"]) / exp["weight_kg"] * 100
            if pct > tol["weight_pct"]:
                errors.append(f"{exp['bar_mark']}: weight {r.weight_kg} vs {exp['weight_kg']} ({pct:.1f}%)")
    return errors


class GoldenTests(unittest.TestCase):
    def test_golden_sheets(self):
        files = golden_files()
        self.assertTrue(files, "no golden files found")
        for f in files:
            with self.subTest(sheet=f.name):
                self.assertEqual(compare(json.loads(f.read_text())), [])

    @unittest.skipUnless(os.getenv("BBS_GOLDEN_DIR"), "set BBS_GOLDEN_DIR to the approved BBS sheets")
    def test_at_least_ten_company_sheets(self):
        self.assertGreaterEqual(len(list(Path(os.environ["BBS_GOLDEN_DIR"]).glob("*.json"))), 10)


if __name__ == "__main__":
    unittest.main()
