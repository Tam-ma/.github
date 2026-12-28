import json
import os
import unittest
from unittest import mock

from fake import FakeApi
import report_checks

HEAD = "b" * 40
CHECKS = "unit: unit\n\ne2e: e2e / result\n"


def needs(**results):
    return json.dumps({name: {"result": result} for name, result in results.items()})


GOOD = needs(announce="success", unit="success", e2e="success")


class Report(unittest.TestCase):
    def setUp(self):
        pull = {"head": {"sha": HEAD, "repo": {"full_name": FakeApi.repo}}, "state": "open", "base": {"ref": "main"}}
        self.api = FakeApi({"GET pulls/7": pull})

    def run_it(self, needs="", checks=CHECKS, run="5", attempt="1", name="workflow_dispatch"):
        """Without needs it is the first job, which announces the checks."""
        env = {"GITHUB_EVENT_NAME": name, "GITHUB_SHA": HEAD, "GITHUB_REF": "refs/heads/x",
               "GITHUB_RUN_ID": run, "GITHUB_RUN_ATTEMPT": attempt, "GITHUB_STEP_SUMMARY": "",
               "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": FakeApi.repo,
               "CHECKS": checks, "NEEDS": needs}
        with mock.patch.dict(os.environ, env), mock.patch.object(report_checks, "Api", lambda: self.api), \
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
            for given in ("", GOOD):
                with self.assertRaises(RuntimeError, msg=(checks, given)):
                    self.run_it(given, checks)
            self.assertNotIn("success", self.states().values(), checks)

    def test_the_list_and_the_jobs_waited_for_are_the_same(self):
        for given in (needs(announce="success", unit="success"),
                      needs(announce="success", unit="success", e2e="success", more="success"),
                      needs(unit="success", e2e="success")):
            with self.assertRaises(RuntimeError, msg=given):
                self.run_it(given)
            self.assertEqual(self.states(), self.both("failure"), given)

    def test_only_for_a_run_started_by_hand_on_the_head_of_the_pull_request(self):
        with self.assertRaises(RuntimeError):
            self.run_it(GOOD, name="pull_request")
        self.assertEqual(self.states(), {})
        self.api.answers["GET pulls/7"]["head"]["sha"] = "c" * 40
        with self.assertRaises(RuntimeError):
            self.run_it(GOOD)
        self.assertNotIn("success", self.states().values())
