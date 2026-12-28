import json
import os
import time
import unittest
from contextlib import chdir
from unittest import mock

from fake import FakeApi, GitCase, Hub
from issues import BOT, FAILED, NOT_LIVE, mark, report_bad, report_good
import release

HOUR = 3600


class ReleaseCase(GitCase):
    """A repository with v1.0.1 to v1.0.3 on main; each one changed the app."""

    def setUp(self):
        super().setUp()
        self.old = int(time.time()) - 100 * HOUR
        for number in (1, 2, 3):
            self.commit("app", str(number), when=self.old)
            self.git("tag", f"v1.0.{number}")

    def step(self, name, api, **env):
        """Run a step like the workflow does. Return (result, its outputs)."""
        out = os.path.join(self.dir, ".git", "output")
        open(out, "w", encoding="utf-8").close()
        env = {
            "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": "someone/something",
            "GITHUB_REF": "refs/heads/main", "RELEASE_WORKFLOW": "release.yml",
            "GITHUB_WORKFLOW_REF": "someone/something/.github/workflows/release.yml@refs/heads/main",
            "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_OUTPUT": out, "GITHUB_STEP_SUMMARY": "",
            "LIVE_NAME": "live", "NOT_LIVE": "list.txt", "GRACE_MINUTES": "60",
            "GOING_BACK": "false", "PROCEED": "true", **env,
        }
        with chdir(self.dir), mock.patch.dict(os.environ, env):
            result = getattr(release, name)(api, os.environ)
        with open(out, encoding="utf-8") as file:
            return result, dict(line.rstrip("\n").split("=", 1) for line in file)


class Start(ReleaseCase):
    def start(self, api, tag, back=False):
        return self.step("start", api, TAG=tag, GOING_BACK=str(back).lower())[1]

    def test_newest_starts_older_does_nothing(self):
        self.assertEqual(self.start(Hub("v1.0.1"), "v1.0.3")["proceed"], "true")
        self.assertEqual(self.start(Hub("v1.0.1"), "v1.0.2")["proceed"], "false")

    def test_gives_out_the_attempt(self):
        self.assertEqual(self.start(Hub(), "v1.0.3")["attempt"], "1")

    def test_already_live_does_nothing(self):
        self.assertEqual(self.start(Hub("v1.0.3"), "v1.0.3")["proceed"], "false")

    def test_going_back_only_to_what_was_live(self):
        self.assertEqual(self.start(Hub("v1.0.1", "v1.0.3"), "v1.0.1", back=True)["proceed"], "true")
        with self.assertRaises(RuntimeError):
            self.start(Hub("v1.0.1", "v1.0.3"), "v1.0.2", back=True)

    def test_going_back_to_the_recorded_version_after_a_half_failed_release(self):
        self.assertEqual(self.start(Hub("v1.0.2"), "v1.0.2", back=True)["proceed"], "true")

    def test_unknown_tag(self):
        for back in (True, False):
            with self.assertRaises(RuntimeError):
                self.start(Hub("v1.0.9"), "v1.0.9", back=back)

    def test_gives_out_the_commit_of_the_tag(self):
        self.git("branch", "v1.0.3", "v1.0.1")
        self.assertEqual(self.start(Hub(), "v1.0.3")["commit"], self.git("rev-parse", "refs/tags/v1.0.3"))

    def test_only_on_main(self):
        with self.assertRaises(RuntimeError):
            self.step("start", Hub(), TAG="v1.0.3", GITHUB_REF="refs/heads/other")

    def test_a_tag_whose_number_is_not_the_commit_count_is_ignored_and_named(self):
        self.git("tag", "v1.0.99")
        with mock.patch("builtins.print") as log:
            self.assertEqual(self.start(Hub(), "v1.0.3")["proceed"], "true")
        self.assertIn("v1.0.99", str(log.mock_calls))
        with self.assertRaises(RuntimeError):
            self.start(Hub(), "v1.0.99")

    def test_a_version_tag_is_on_the_line_of_merges(self):
        self.git("switch", "-qc", "part")
        self.commit("part")
        self.git("tag", "v1.0.4")
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge part", "part")
        self.git("tag", "v1.0.5")
        self.assertEqual(self.start(Hub(), "v1.0.5")["proceed"], "true")
        with self.assertRaisesRegex(RuntimeError, "not a version tag"):
            self.start(Hub(), "v1.0.4")

    def test_already_live_is_not_said_while_the_newest_record_is_unfinished(self):
        api = Hub("v1.0.1", "v1.0.3")
        api.record("v1.0.1")
        self.assertEqual(self.start(api, "v1.0.3")["proceed"], "true")

    def test_an_incomplete_record_is_not_live(self):
        api = Hub("v1.0.1")
        api.record("v1.0.3")
        found = self.start(api, "v1.0.3")
        self.assertEqual((found["live"], found["proceed"]), ("v1.0.1", "true"))
        with self.assertRaises(RuntimeError):
            self.start(api, "v1.0.3", back=True)


class RecordCheck(ReleaseCase):
    """A record counts if it points to a run of the release workflow on main."""

    def live(self, api):
        return self.step("start", api, TAG="v1.0.3")[1]["live"]

    def test_run_of_the_release_workflow_counts(self):
        for event in ("workflow_dispatch", "push"):
            api = Hub("v1.0.2")
            api.run["event"] = event
            self.assertEqual(self.live(api), "v1.0.2")

    def test_any_other_run_does_not_count(self):
        self.git("switch", "-qc", "other")
        other = self.commit("other")
        self.git("switch", "-q", "main")
        for change in ({"path": ".github/workflows/other.yml"}, {"event": "pull_request"}, {"head_branch": "other"},
                       {"head_sha": other}, {"repository": {"full_name": "fork/x"}}):
            api = Hub("v1.0.2")
            api.run.update(change)
            self.assertEqual(self.live(api), "", change)

    def test_other_addresses_and_missing_runs_do_not_count(self):
        for url in ("", None, f"{Hub.RUNS}/2", f"{Hub.RUNS}/1/x", "https://example.invalid/fork/x/actions/runs/1"):
            api = Hub()
            api.record("v1.0.2", "success", url=url)
            self.assertEqual(self.live(api), "", url)

    def test_record_of_another_commit_or_writer_does_not_count(self):
        for change in ({"sha": self.git("rev-parse", "v1.0.1")}, {"creator": "someone"}):
            api = Hub()
            api.record("v1.0.2", "success", **change)
            self.assertEqual(self.live(api), "", change)

    def test_going_back_needs_a_record_that_counts(self):
        api = Hub("v1.0.1", "v1.0.3")
        api.records[0]["url"] = ""
        with self.assertRaises(RuntimeError):
            self.step("start", api, TAG="v1.0.1", GOING_BACK="true")


class Finish(ReleaseCase):
    def finish(self, api, tag="v1.0.3", jobs="deploy", back=False, attempt="1", proceed="true", start="success", commit=None, **results):
        commit = commit or self.git("rev-parse", f"refs/tags/{tag}")
        outputs = {"proceed": proceed, "attempt": "1", "commit": commit, "going_back": str(back).lower()}
        needs = {"start": {"result": start, "outputs": outputs if start == "success" else {}}}
        needs.update({name: {"result": result, "outputs": {}} for name, result in results.items()})
        return self.step("finish", api, TAG=tag, JOBS=jobs, NEEDS=json.dumps(needs), PROCEED=proceed,
                         GOING_BACK=str(back).lower(), GITHUB_RUN_ATTEMPT=attempt)[0]

    def test_good(self):
        api = Hub("v1.0.1")
        self.assertTrue(self.finish(api, deploy="success"))
        self.assertEqual((api.live(), api.open_kinds()), (["v1.0.3"], []))

    def test_anything_but_exactly_the_expected_jobs_is_bad_and_red(self):
        for jobs, results in (
            ("deploy", {"deploy": "failure"}), ("deploy", {"deploy": "cancelled"}), ("deploy", {"deploy": "skipped"}),
            ("one two", {"one": "success"}), ("one", {"one": "success", "two": "success"}),
            ("", {}), ("start", {}), ("deploy", {}), ("", {"deploy": "success"}),
        ):
            api = Hub("v1.0.1")
            self.assertFalse(self.finish(api, jobs=jobs, **results), (jobs, results))
            self.assertEqual((api.live(), api.open_kinds()), (["v1.0.1"], [FAILED]), (jobs, results))

    def test_failed_start_is_bad(self):
        api = Hub()
        self.assertFalse(self.finish(api, start="failure", proceed="", deploy="skipped"))
        self.assertEqual(api.open_kinds(), [FAILED])

    def test_nothing_to_do(self):
        api = Hub("v1.0.3")
        self.assertTrue(self.finish(api, tag="v1.0.2", proceed="false", deploy="skipped"))
        self.assertEqual((len(api.records), api.issues), (1, []))
        self.assertFalse(self.finish(api, tag="v1.0.2", proceed="false", deploy="success"))

    def test_partial_re_run_is_red_and_records_nothing(self):
        api = Hub("v1.0.1")
        self.assertFalse(self.finish(api, attempt="2", deploy="success"))
        self.assertEqual((api.live(), api.issues), (["v1.0.1"], []))

    def test_does_not_record_an_older_tag_over_a_newer_live_one(self):
        api = Hub("v1.0.3")
        self.assertFalse(self.finish(api, tag="v1.0.2", deploy="success"))
        self.assertEqual((api.live(), api.open_kinds()), (["v1.0.3"], [FAILED]))

    def test_records_the_truth_if_a_newer_tag_waits(self):
        api = Hub("v1.0.1")
        self.assertTrue(self.finish(api, tag="v1.0.2", deploy="success"))
        self.assertEqual(api.live(), ["v1.0.2"])

    def test_only_the_newest_tag_closes_the_issue(self):
        api = Hub("v1.0.1", "v1.0.2")
        self.finish(api, deploy="failure")
        self.assertTrue(self.finish(api, tag="v1.0.1", back=True, deploy="success"))
        self.assertEqual((api.live(), api.open_kinds()), (["v1.0.1"], [FAILED]))
        self.assertTrue(self.finish(api, deploy="success"))
        self.assertEqual(api.open_kinds(), [])

    def test_going_back_never_closes_the_issue(self):
        api = Hub("v1.0.2", "v1.0.3")
        self.finish(api, deploy="failure")
        self.assertTrue(self.finish(api, back=True, deploy="success"))
        self.assertEqual(api.open_kinds(), [FAILED])

    def test_records_the_commit_that_start_gave_out(self):
        api = Hub()
        self.assertTrue(self.finish(api, deploy="success"))
        self.assertEqual(api.records[0]["ref"], self.git("rev-parse", "refs/tags/v1.0.3"))
        self.assertFalse(self.finish(Hub(), commit=self.git("rev-parse", "v1.0.1"), deploy="success"))

    def test_incomplete_record_is_reported_and_completed_by_a_re_run(self):
        api = Hub("v1.0.1", broken_status=True)
        self.assertFalse(self.finish(api, deploy="success"))
        self.assertEqual((api.live(), api.open_kinds()), (["v1.0.1"], [FAILED]))
        api.broken_status = False
        self.assertTrue(self.finish(api, deploy="success"))
        self.assertEqual((api.live()[-1], len(api.records), api.open_kinds()), ("v1.0.3", 2, []))

    def test_completes_only_a_record_that_can_count(self):
        for change in ({"sha": "other"}, {"creator": "someone"}):
            api = Hub()
            api.record("v1.0.3", **change)
            self.assertTrue(self.finish(api, deploy="success"))
            self.assertEqual((len(api.records), api.records[0]["states"]), (2, []), change)

    def test_an_incomplete_record_before_another_release_is_not_reused(self):
        api = Hub("v1.0.1")
        api.record("v1.0.3")
        api.record("v1.0.1", "success")
        self.assertTrue(self.finish(api, deploy="success"))
        self.assertEqual(len(api.records), 4)


class Check(ReleaseCase):
    def check(self, api):
        return self.step("check", api)[0], api.open_kinds()

    def test_same_also_with_newer_docs(self):
        self.commit("list.txt", "docs/\n", when=self.old)
        self.git("tag", "v1.0.4")
        self.commit("docs/a")
        self.assertEqual(self.check(Hub("v1.0.4")), (True, []))

    def test_waits_only_after_a_new_live_change(self):
        self.commit("app", "4")
        self.assertEqual(self.check(Hub("v1.0.3")), (True, []))

    def test_more_merges_do_not_restart_the_wait(self):
        self.commit("app", "4", when=self.old)
        self.commit("app", "5")
        self.assertEqual(self.check(Hub("v1.0.3")), (False, [NOT_LIVE]))

    def test_a_change_that_was_taken_back_does_not_count(self):
        before = self.git("show", "HEAD:app")
        self.commit("app", "4", when=self.old)
        self.commit("app", before, when=self.old)
        self.commit("app", "5")
        self.assertEqual(self.check(Hub("v1.0.3")), (True, []))

    def test_docs_do_not_make_it_wait_longer(self):
        self.commit("list.txt", "docs/\n", when=self.old)
        self.commit("docs/a")
        self.assertEqual(self.check(Hub("v1.0.3")), (False, [NOT_LIVE]))

    def test_no_tag_and_no_record(self):
        self.git("tag", "-d", "v1.0.1", "v1.0.2", "v1.0.3")
        self.assertEqual(self.check(Hub()), (False, [NOT_LIVE]))
        self.commit("app", "4")
        self.assertEqual(self.check(Hub()), (True, []))

    def test_tag_without_a_release(self):
        self.assertEqual(self.check(Hub("v1.0.2")), (False, [NOT_LIVE]))
        self.assertEqual(self.check(Hub()), (False, [NOT_LIVE]))

    def test_after_going_back_the_issue_opens(self):
        self.assertEqual(self.check(Hub("v1.0.1", "v1.0.3", "v1.0.1")), (False, [NOT_LIVE]))

    def test_incomplete_record(self):
        api = Hub("v1.0.2")
        api.record("v1.0.3")
        self.assertEqual(self.check(api), (False, [NOT_LIVE]))

    def test_unfinished_record_never_says_same_nor_closes_the_issue(self):
        for tag in ("v1.0.3", "v1.0.1"):
            api = Hub("v1.0.2")
            self.check(api)
            api.record("v1.0.3", "success")
            api.record(tag)
            self.assertEqual(self.check(api), (False, [NOT_LIVE]), tag)

    def test_undone_change_whose_tag_never_went_live_stays_overdue(self):
        self.commit("list.txt", "docs/\n", when=self.old)
        self.git("tag", "v1.0.4")
        self.commit("app", "new", when=self.old)
        self.git("tag", "v1.0.5")
        self.commit("app", "3", when=self.old)
        self.commit("docs/a")
        self.assertEqual(self.check(Hub("v1.0.4")), (False, [NOT_LIVE]))

    def test_live_tag_is_gone(self):
        self.git("tag", "-d", "v1.0.2")
        self.assertEqual(self.check(Hub("v1.0.2")), (False, [NOT_LIVE]))
        self.git("tag", "-d", "v1.0.3")
        self.assertEqual(self.check(Hub("v1.0.3")), (False, [NOT_LIVE]))

    def test_closes_its_issue(self):
        api = Hub("v1.0.2")
        self.check(api)
        api.record("v1.0.3", "success")
        self.assertEqual(self.check(api), (True, []))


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
