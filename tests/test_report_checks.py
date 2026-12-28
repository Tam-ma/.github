import json
import os
import tempfile
import unittest
from unittest import mock

from fake import FakeApi
import report_checks

HEAD = "b" * 40
CHECKS = "unit: unit\n\ne2e: e2e / result\n"


def needs(**results):
    return given(LIST, **results)


def given(announced, **results):
    """What GitHub gives the last job; announced is the list that came out of the first one."""
    jobs = {name: {"result": result, "outputs": {}} for name, result in results.items()}
    if results.get("announce") == "success":
        jobs["announce"]["outputs"]["checks"] = json.dumps(announced)
    return json.dumps(jobs)


LIST = {"unit": "unit", "e2e": "e2e / result"}
GOOD = needs(announce="success", unit="success", e2e="success")


class Report(unittest.TestCase):
    def setUp(self):
        pull = {"head": {"sha": HEAD, "repo": {"full_name": FakeApi.repo}}, "state": "open", "base": {"ref": "main"}}
        self.api = FakeApi({"GET pulls/7": pull})
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = os.path.join(folder.name, "output")

    def run_it(self, needs="", checks=CHECKS, run="5", attempt="1", name="workflow_dispatch"):
        """Without needs it is the first job, which announces the checks."""
        env = {"GITHUB_EVENT_NAME": name, "GITHUB_SHA": HEAD, "GITHUB_REF": "refs/heads/x",
               "GITHUB_RUN_ID": run, "GITHUB_RUN_ATTEMPT": attempt, "GITHUB_STEP_SUMMARY": "",
               "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": FakeApi.repo,
               "CHECKS": checks, "NEEDS": needs, "GITHUB_OUTPUT": self.out}
        with mock.patch.dict(os.environ, env), mock.patch("time.sleep"), mock.patch.object(report_checks, "Api", lambda: self.api), \
                mock.patch.object(report_checks, "event", lambda: {"inputs": {"pull_request": "7"}}):
            return report_checks.run()

    def states(self):
        return self.api.states(HEAD)

    def both(self, state):
        return {"unit": state, "e2e / result": state}

    def test_announced_as_pending_then_replaced_by_the_results(self):
        self.run_it()
        self.assertEqual(self.states(), self.both("pending"))
        self.run_it(GOOD)
        self.assertEqual(self.states(), self.both("success"))

    def test_only_success_passes(self):
        for result in ("skipped", "failure", "cancelled"):
            self.run_it(needs(announce="success", unit="success", e2e=result))
            self.assertEqual(self.states(), {"unit": "success", "e2e / result": "failure"}, result)

    def test_a_report_that_breaks_off_leaves_pending(self):
        self.run_it(GOOD, run="4")
        self.run_it()
        self.api.answers[f"POST statuses/{HEAD}"] = (500, "broken")
        with self.assertRaises(RuntimeError):
            self.run_it(GOOD)
        self.assertEqual(self.states(), self.both("pending"))

    def test_a_cancelled_run_is_not_green(self):
        self.run_it(GOOD, run="4")
        self.run_it()
        self.assertEqual(self.states(), self.both("pending"))  # the report never ran
        self.run_it(needs(announce="success", unit="success", e2e="cancelled"))
        self.assertEqual(self.states()["e2e / result"], "failure")

    def test_without_the_announcement_everything_is_a_failure(self):
        for result in ("failure", "cancelled", "skipped"):
            with self.assertRaises(RuntimeError):
                self.run_it(needs(announce=result, unit="success", e2e="success"))
            self.assertEqual(self.states(), self.both("failure"), result)

    def test_two_runs_on_one_commit_in_both_orders(self):
        bad = needs(announce="success", unit="failure", e2e="failure")
        for older, newer in (("5", "1"), ("6", "1")), (("9", "1"), ("10", "1")), (("5", "1"), ("5", "2")):
            self.api.statuses.clear()
            self.run_it("", CHECKS, *older)
            self.run_it("", CHECKS, *newer)
            with self.assertRaisesRegex(RuntimeError, "newer run"):
                self.run_it(GOOD, CHECKS, *older)
            self.assertEqual(self.states(), self.both("pending"))
            self.run_it(bad, CHECKS, *newer)
            for late in ("", GOOD):
                with self.assertRaisesRegex(RuntimeError, "newer run"):
                    self.run_it(late, CHECKS, *older)
            self.assertEqual(self.states(), self.both("failure"))
            self.api.statuses.clear()
            self.run_it("", CHECKS, *older)
            self.run_it(bad, CHECKS, *older)
            self.run_it("", CHECKS, *newer)
            self.run_it(GOOD, CHECKS, *newer)
            self.assertEqual(self.states(), self.both("success"))

    def test_a_faulty_list_is_an_error(self):
        for checks in ("", "unit", "unit: unit\ne2e: Unit", "unit: unit\nunit: e2e / result",
                       "unit: unit\ne2e: contains newest main", "unit: unit\ne2e: Contains Newest Main",
                       "announce: unit\ne2e: e2e / result"):
            for late in ("", GOOD):
                self.api.statuses.clear()
                with self.assertRaises(RuntimeError, msg=(checks, late)):
                    self.run_it(late, checks)
                names = {line.partition(": ")[2] for line in checks.splitlines()} | set(LIST.values() if late else ())
                self.assertEqual(self.states(), {name: "failure" for name in names if name}, (checks, late))

    def test_a_refused_write_is_tried_again(self):
        self.run_it(GOOD, run="4")
        real, refused = self.api.call, [2]

        def sometimes(method, path, body=None, allow=()):
            if method == "POST" and refused[0]:
                refused[0] -= 1
                raise RuntimeError("refused")
            return real(method, path, body, allow)

        with mock.patch.object(self.api, "call", sometimes):
            self.run_it()
        self.assertEqual(self.states(), self.both("pending"))

    def test_one_name_that_is_refused_does_not_keep_the_others_from_failing(self):
        real = self.api.call

        def picky(method, path, body=None, allow=()):
            if method == "POST" and body["context"] == "odd":
                raise RuntimeError("refused")
            return real(method, path, body, allow)

        with mock.patch.object(self.api, "call", picky), self.assertRaises(RuntimeError):
            self.run_it("", "odd: odd\nunit: unit\nunit: again")
        self.assertEqual(self.states(), {"unit": "failure", "again": "failure"})

    def test_the_first_job_gives_out_its_list(self):
        self.run_it("", "  e2e: e2e / result \n\nunit: unit")
        with open(self.out, encoding="utf-8") as file:
            name, _, value = file.read().strip().partition("=")
        self.assertEqual((name, json.loads(value)), ("checks", LIST))

    def test_another_list_than_the_announced_one_fails_every_name_in_either(self):
        for announced in ({"unit": "unit"}, {**LIST, "lint": "lint"}, {"unit": "e2e / result", "e2e": "unit"},
                          {"unit": "unit", "e2e": "old name"}, {}):
            self.api.statuses.clear()
            with self.assertRaises(RuntimeError, msg=announced):
                self.run_it(given(announced, announce="success", unit="success", e2e="success"))
            names = {*LIST.values(), *announced.values()}
            self.assertEqual(self.states(), {name: "failure" for name in names}, announced)

    def test_the_list_and_the_jobs_waited_for_are_the_same(self):
        for late in (needs(announce="success", unit="success"),
                      needs(announce="success", unit="success", e2e="success", more="success"),
                      needs(unit="success", e2e="success")):
            with self.assertRaises(RuntimeError, msg=late):
                self.run_it(late)
            self.assertEqual(self.states(), self.both("failure"), late)

    def test_only_for_a_run_started_by_hand_on_the_head_of_the_pull_request(self):
        with self.assertRaises(RuntimeError):
            self.run_it(GOOD, name="pull_request")
        self.assertEqual(self.states(), {})
        self.api.answers["GET pulls/7"]["head"]["sha"] = "c" * 40
        with self.assertRaises(RuntimeError):
            self.run_it(GOOD)
        self.assertNotIn("success", self.states().values())
