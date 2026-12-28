import unittest

from fake import FakeApi, GitCase
from issues import BOT, FAILED, NOT_LIVE, mark, report_bad, report_good
from live_files import pattern
from release import compare, live_records, may_start, outcome

TAGS = ["v1.0.2", "v1.0.9", "v1.0.10"]


class Start(unittest.TestCase):
    def test_newest_starts_older_does_nothing(self):
        self.assertTrue(may_start("v1.0.10", False, TAGS, [])[0])
        self.assertFalse(may_start("v1.0.9", False, TAGS, ["v1.0.10"])[0])

    def test_going_back_only_to_what_was_live(self):
        self.assertTrue(may_start("v1.0.2", True, TAGS, ["v1.0.10", "v1.0.2"])[0])
        with self.assertRaises(RuntimeError):
            may_start("v1.0.9", True, TAGS, ["v1.0.10", "v1.0.2"])

    def test_unknown_tag(self):
        for back in (True, False):
            with self.assertRaises(RuntimeError):
                may_start("v1.0.11", back, TAGS, ["v1.0.11"])

    def test_newest_record_first_and_only_version_tags(self):
        api = FakeApi({"GET deployments": [
            {"id": 1, "ref": "v1.0.2"}, {"id": 3, "ref": "v1.0.10"}, {"id": 2, "ref": "main"}]})
        self.assertEqual(live_records(api, "live"), ["v1.0.10", "v1.0.2"])


class Outcome(unittest.TestCase):
    def test_outcome(self):
        for proceed, results, want in (
            (True, ["success", "success"], "good"),
            (True, ["success", "failure"], "bad"),
            (True, ["success", "cancelled"], "bad"),
            (True, ["success", "skipped"], "bad"),
            (False, ["success", "skipped"], "none"),
            (False, ["failure", "skipped"], "bad"),
            (True, [], "bad"),
        ):
            needs = {str(n): {"result": result} for n, result in enumerate(results)}
            self.assertEqual(outcome(proceed, needs), want, (proceed, results))


class Issues(unittest.TestCase):
    def issue(self, number, kind, login=BOT, **more):
        return {"number": number, "user": {"login": login}, "body": f"x {mark(kind)}", **more}

    def test_opens_one_then_comments(self):
        api = FakeApi({"GET issues": []})
        report_bad(api, FAILED, "title", "text", repeat=True)
        self.assertEqual(api.sent[0][1], "issues")
        self.assertIn(mark(FAILED), api.sent[0][2]["body"])
        api = FakeApi({"GET issues": [self.issue(4, FAILED)]})
        report_bad(api, FAILED, "title", "text", repeat=True)
        report_bad(api, FAILED, "title", "text", repeat=False)
        self.assertEqual([path for _, path, _ in api.sent], ["issues/4/comments"])

    def test_closes_only_its_own_kind(self):
        api = FakeApi({"GET issues": [
            self.issue(4, FAILED), self.issue(5, NOT_LIVE), self.issue(6, FAILED, login="someone"),
            self.issue(7, FAILED, pull_request={})]})
        report_good(api, FAILED, "fine")
        self.assertEqual([path for _, path, _ in api.sent], ["issues/4/comments", "issues/4"])


class Compare(GitCase):
    def setUp(self):
        super().setUp()
        self.commit("app", "1", when=1000)
        self.git("tag", "v1.0.1")

    def state(self, live, now, tags=None):
        tags = tags if tags is not None else self.git("tag").split()
        return compare(live, tags, "HEAD", [pattern("docs/")], 60, now, self.dir)[0]

    def test_same_also_with_newer_docs(self):
        self.commit("docs/a", when=2000)
        self.assertEqual(self.state("v1.0.1", 9000), "same")

    def test_time_counts_from_the_first_change_that_is_not_live(self):
        self.commit("docs/a", when=2000)
        self.commit("app", "2", when=3000)
        self.assertEqual(self.state("v1.0.1", 3030), "waiting")
        self.commit("app", "3", when=3050)
        self.assertEqual(self.state("v1.0.1", 3100), "different")

    def test_change_undone_but_its_tag_never_went_live(self):
        self.commit("app", "2", when=3000)
        self.git("tag", "v1.0.2")
        self.commit("app", "1", when=3010)
        self.assertEqual(self.state("v1.0.1", 9000), "different")

    def test_nothing_live_yet(self):
        self.assertEqual(self.state(None, 1010), "waiting")
        self.assertEqual(self.state(None, 9000), "different")
        self.assertEqual(self.state(None, 9000, tags=[]), "waiting")

    def test_live_tag_is_gone(self):
        self.assertEqual(self.state("v1.0.5", 9000), "different")
