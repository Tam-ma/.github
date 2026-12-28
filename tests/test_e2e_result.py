import unittest

import fake  # noqa: F401  (sets the path)
from e2e_result import judge

QUEUE = "refs/heads/gh-readonly-queue/main/pr-7-" + "a" * 40


def queue(needs, jobs=("one", "two"), check=(True, "")):
    needs = {name: {"result": result} for name, result in needs.items()}
    return judge("merge_group", QUEUE, list(jobs), needs, lambda: check)


class Result(unittest.TestCase):
    def test_all_passed(self):
        self.assertTrue(queue({"one": "success", "two": "success"})[0])

    def test_anything_else_is_red(self):
        for result in ("failure", "skipped", "cancelled", "", None):
            self.assertFalse(queue({"one": "success", "two": result})[0], result)

    def test_missing_job(self):
        self.assertEqual(queue({"one": "success"}), (False, "two: missing"))
        self.assertFalse(queue({}, jobs=())[0])

    def test_a_needed_job_that_is_not_listed_counts_too(self):
        self.assertFalse(queue({"one": "success", "two": "success", "guard": "skipped"})[0])

    def test_queue_check_must_pass(self):
        self.assertFalse(queue({"one": "success", "two": "success"}, check=(False, "main moved"))[0])

    def test_pull_request_is_green_without_asking(self):
        for name in ("pull_request", "workflow_dispatch"):
            self.assertTrue(judge(name, "refs/heads/x", [], {}, None)[0])

    def test_no_green_for_the_queue_by_another_event(self):
        self.assertFalse(judge("workflow_dispatch", QUEUE, [], {}, None)[0])
        self.assertFalse(judge("push", "refs/heads/main", [], {}, None)[0])
