"""Settings in the workflow files that the scripts rely on."""
import json
import os
import re
import unittest


ROOT = os.path.join(os.path.dirname(__file__), "..")


def read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as file:
        return file.read()


def job(name):
    return read(".github", "workflows", f"{name}.yml").split("\njobs:\n")[1]


class Workflows(unittest.TestCase):
    def test_one_after_the_other_and_nothing_dropped(self):
        for name in ("tag", "live-check"):
            self.assertIn("    concurrency:\n      group: shared-", job(name), name)
            self.assertIn("      queue: max", job(name), name)

    def test_works_on_the_tip_of_main(self):
        for name in ("tag", "release-start", "release-finish", "live-check"):
            self.assertIn("          ref: refs/heads/main\n          path: repo\n", job(name), name)

    def test_checkout_leaves_no_access_behind(self):
        for name in os.listdir(os.path.join(ROOT, ".github", "workflows")):
            text = read(".github", "workflows", name)
            self.assertEqual(text.count("uses: actions/checkout@"), text.count("persist-credentials: false"), name)


class Readme(unittest.TestCase):
    def test_every_reported_check_is_wanted_as_a_required_check(self):
        block = re.search(r"checks: \|.*\n((?: {8}\S.*\n)+)", read("README.md"))[1]
        names = [line.split(": ", 1)[1] for line in block.splitlines()]
        wanted = json.loads(read("scripts", "wanted-settings.json"))["required checks"]
        self.assertLessEqual(set(names), set(wanted))

    def test_deploy_checks_out_the_commit_from_start(self):
        self.assertIn("ref: ${{ needs.start.outputs.commit }}", read("README.md"))
