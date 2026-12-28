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
    def test_the_required_checks_are_the_wanted_ones(self):
        line = next(line for line in read("README.md").splitlines() if line.startswith("- Required checks"))
        for name in json.loads(read("scripts", "wanted-settings.json"))["required checks"]:
            self.assertIn(f"`{name}`", line)

    def test_says_what_to_do_when_main_has_moved(self):
        self.assertIn("main has moved: merge main into this branch, push, and queue it again", read("README.md"))

    def test_every_workflow_is_described_and_every_described_one_is_there(self):
        named = set(re.findall(r"^\| `([a-z0-9-]+\.yml)`", read("README.md"), re.MULTILINE))
        self.assertEqual(named, set(os.listdir(os.path.join(ROOT, ".github", "workflows"))) - {"test.yml"})

    def job_block(self, name):
        return re.search(rf"\n  {name}:.*\n((?: {{4}}.*\n|\n)+)", read("README.md"))[1]

    def test_the_first_job_of_a_release_may_write_its_record(self):
        self.assertIn("deployments: write", self.job_block("start"))
        self.assertIn("deployments: write", job("release-start"))

    def test_the_last_job_of_a_release_reads_no_runs(self):
        self.assertNotIn("actions: ", self.job_block("finish"))
        self.assertNotIn("actions: ", job("release-finish"))

    def test_the_guard_job_is_needed_and_not_listed(self):
        self.assertIn("needs: [newest-main, browser]", self.job_block("e2e"))
        self.assertRegex(self.job_block("e2e"), r"jobs: browser\b")

    def test_deploy_checks_out_the_commit_from_start(self):
        self.assertIn("ref: ${{ needs.start.outputs.commit }}", read("README.md"))
