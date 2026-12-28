import unittest

import fake  # noqa: F401  (sets the path)
from e2e_result import judge


def queue(needs, jobs=("one", "two"), check=(True, "")):
    needs = {name: {"result": result} for name, result in needs.items()}
    return judge("merge_group", list(jobs), needs, lambda: check, None)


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
        self.assertTrue(judge("pull_request", [], {}, None, None)[0])

    def test_started_by_hand_only_for_the_head_of_a_pull_request(self):
        self.assertTrue(judge("workflow_dispatch", [], {}, None, lambda: 7)[0])

        def refuse():
            raise RuntimeError
        with self.assertRaises(RuntimeError):
            judge("workflow_dispatch", [], {}, None, refuse)

    def test_other_events_are_red(self):
        self.assertFalse(judge("push", [], {}, None, None)[0])
