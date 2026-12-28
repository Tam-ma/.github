import unittest

import fake  # noqa: F401  (sets the path)
from e2e_result import judge


def queue(needs, jobs=("one", "two"), check=(True, ""), guard="success"):
    needs = {"newest-main": guard, **needs} if guard else needs
    needs = {name: {"result": result} for name, result in needs.items()}
    return judge("merge_group", list(jobs), needs, lambda: check)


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

    def test_the_guard_job_is_needed_and_not_listed(self):
        for guard in ("failure", "skipped", None):
            self.assertFalse(queue({"one": "success", "two": "success"}, guard=guard)[0], guard)
        self.assertFalse(queue({}, jobs=("newest-main",))[0])
        self.assertFalse(queue({"one": "success"}, jobs=("newest-main", "one"))[0])

    def test_queue_check_must_pass(self):
        self.assertFalse(queue({"one": "success", "two": "success"}, check=(False, "main moved"))[0])

    def test_pull_request_defers_e2e_to_queue(self):
        self.assertTrue(judge("pull_request", [], {}, None)[0])

    def test_other_events_are_red(self):
        for name in ("push", "workflow_dispatch"):
            self.assertFalse(judge(name, [], {}, None)[0], name)
