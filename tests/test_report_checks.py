import unittest

import fake  # noqa: F401  (sets the path)
from report_checks import results


class Report(unittest.TestCase):
    def test_only_success_passes(self):
        needs = {"unit": {"result": "success"}, "lint": {"result": "skipped"}, "e2e": {"result": "failure"}}
        self.assertEqual(
            results("unit: unit\nlint: lint\n\ne2e: e2e / result\ngone: gone\n", needs),
            {"unit": True, "lint": False, "e2e / result": False, "gone": False})

    def test_bad_list(self):
        for text in ("", "unit"):
            with self.assertRaises(RuntimeError):
                results(text, {})
