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

    def test_reports_for_one_commit_come_one_after_the_other(self):
        for name in ("newest-main", "report-checks"):
            self.assertRegex(job(name), r"    concurrency:\n      group: shared-.*sha.*\n      queue: max", name)

    def test_the_announced_list_is_an_output(self):
        text = read(".github", "workflows", "report-checks.yml")
        self.assertIn("value: ${{ jobs.report.outputs.checks }}", text)
        self.assertIn("checks: ${{ steps.report.outputs.checks }}", text)

    def test_works_on_the_tip_of_main(self):
        for name in ("tag", "release-start", "release-finish", "live-check"):
            self.assertIn("          ref: refs/heads/main\n          path: repo\n", job(name), name)

    def test_checkout_leaves_no_access_behind(self):
        for name in os.listdir(os.path.join(ROOT, ".github", "workflows")):
            text = read(".github", "workflows", name)
            self.assertEqual(text.count("uses: actions/checkout@"), text.count("persist-credentials: false"), name)


class Readme(unittest.TestCase):
    def test_every_reported_check_is_wanted_as_a_required_check(self):
        block = re.search(r"checks: &reported \|.*\n((?: {8}\S.*\n)+)", read("README.md"))[1]
        names = [line.split(": ", 1)[1] for line in block.splitlines()]
        wanted = json.loads(read("scripts", "wanted-settings.json"))["required checks"]
        self.assertLessEqual(set(names), set(wanted))

    def job_block(self, name):
        return re.search(rf"\n  {name}:.*\n((?: {{4}}.*\n|\n)+)", read("README.md"))[1]

    def test_no_check_waits_for_the_job_that_announces_them(self):
        self.assertIn("needs: [announce, ", self.job_block("report"))
        for name in ("unit", "browser", "e2e", "newest-main"):
            self.assertNotIn("announce", self.job_block(name), name)

    def test_the_first_job_of_a_release_may_write_its_record(self):
        self.assertIn("deployments: write", self.job_block("start"))
        self.assertIn("deployments: write", job("release-start"))

    def test_deploy_checks_out_the_commit_from_start(self):
        self.assertIn("ref: ${{ needs.start.outputs.commit }}", read("README.md"))
