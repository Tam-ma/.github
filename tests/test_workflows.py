"""Settings in the workflow files that the scripts rely on."""
import os
import unittest


def job(name):
    path = os.path.join(os.path.dirname(__file__), "..", ".github", "workflows", f"{name}.yml")
    with open(path, encoding="utf-8") as file:
        return file.read().split("\njobs:\n")[1]


class Workflows(unittest.TestCase):
    def test_one_after_the_other_and_nothing_dropped(self):
        for name in ("tag", "live-check"):
            self.assertIn("    concurrency:\n      group: shared-", job(name), name)
            self.assertIn("      queue: max", job(name), name)

    def test_works_on_the_tip_of_main(self):
        for name in ("tag", "release-start", "release-finish", "live-check"):
            self.assertIn("          ref: main\n          path: repo\n", job(name), name)
