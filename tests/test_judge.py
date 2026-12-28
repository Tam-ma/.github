import base64
import json
import os
import unittest
from unittest import mock

from fake import FakeApi
import judge
from newest_main import MOVED

BASE, HEAD, GROUP, OTHER = "a" * 40, "b" * 40, "c" * 40, "d" * 40
BRANCH = f"gh-readonly-queue/main/pr-7-{BASE}"
WORKFLOW = "on:\n  merge_group:\njobs:\n  e2e:\n    uses: ./.github/workflows/e2e.yml\n"
JOBS = ["e2e / browser", "e2e / api"]
APPROVAL = {"environment": "checks-change", "by": ["Owner"]}


class World(FakeApi):
    """A repository with a pull request, its queue commit and the runs GitHub has recorded."""

    def __init__(self, **settings):
        super().__init__()
        self.main, self.behind, self.reads, self.now = BASE, 0, 0, 0
        self.settings = {"jobs": JOBS, **settings}
        self.files = {commit: {judge.CHECKS: WORKFLOW, judge.SETTINGS: json.dumps(self.settings)}
                      for commit in (BASE, HEAD, GROUP)}
        self.runs, self.jobs, self.reviews, self.blobs = [], {}, {}, {}
        self.trees = {HEAD: "same", GROUP: "same"}
        self.changed, self.later = [], {}
        self.own = self.add_run(1, "Tam-ma/.github/.github/workflows/judge.yml", "merge_group", GROUP, workflow=50)
        self.add_run(2, judge.CHECKS, "merge_group", GROUP)
        self.set_jobs(2, **{name: "success" for name in JOBS})

    def add_run(self, number, path, event, commit, branch=BRANCH, workflow=60, repo=FakeApi.repo, **more):
        run = {"id": number, "path": path, "event": event, "head_sha": commit, "head_branch": branch,
               "workflow_id": workflow, "repository": {"full_name": repo}, "status": "completed",
               "conclusion": "success", "run_attempt": 1, **more}
        self.runs.append(run)
        return run

    def set_jobs(self, run, attempt=1, **jobs):
        self.jobs[run, attempt] = [
            {"name": name, "conclusion": result, "status": "completed"} for name, result in jobs.items()]

    def change(self, path, text):
        """The pull request changes this file; None takes it away."""
        for commit in (HEAD, GROUP):
            self.files[commit].pop(path, None)
            if text is not None:
                self.files[commit][path] = text

    def review(self, state="approved", login="owner", commit=HEAD, workflow=50, environment="checks-change",
               event="pull_request", path="Tam-ma/.github/.github/workflows/judge.yml"):
        number = len(self.runs) + 10
        self.add_run(number, path, event, commit, "change", workflow)
        self.reviews[number] = [{"state": state, "user": {"login": login}, "environments": [{"name": environment}]}]

    def sleep(self, seconds):
        self.now += seconds
        for when in sorted(self.later):
            if when <= self.now:
                self.later.pop(when)()

    def call(self, method, path, body=None, allow=()):
        assert method == "GET", "it only reads"
        self.reads += 1
        path, _, query = path.partition("?")
        if path.startswith("contents/"):
            files = self.files[query.removeprefix("ref=")]
            folder = path.removeprefix("contents/")
            self.blobs.update({f"sha-{text}": text for text in files.values()})
            return 200, [{"path": name, "type": "file", "sha": f"sha-{text}"}
                         for name, text in files.items() if name.rsplit("/", 1)[0] == folder]
        if path.startswith("git/blobs/"):
            text = self.blobs[path.removeprefix("git/blobs/")]
            return 200, {"content": base64.b64encode(text if isinstance(text, bytes) else text.encode()).decode()}
        if path == "git/ref/heads/main":
            return 200, {"object": {"sha": self.main}}
        if path.startswith("git/commits/"):
            return 200, {"tree": {"sha": self.trees[path.removeprefix("git/commits/")]}}
        if path == "pulls/7":
            return 200, {"head": {"sha": HEAD}, "title": "Add a thing"}
        if path.startswith("compare/"):
            return 200, {"behind_by": self.behind, "total_commits": 1, "files": self.changed,
                         "commits": [{"commit": {"message": "Add a thing"}}]}
        parts = path.split("/")
        if parts[:2] == ["actions", "runs"]:
            if len(parts) == 2:
                return 200, {"workflow_runs": self.runs}
            if parts[3:] == ["approvals"]:
                return 200, self.reviews.get(int(parts[2]), [])
            if parts[3:4] == ["attempts"]:
                return 200, {"jobs": self.jobs[int(parts[2]), int(parts[4])]}
            return 200, next(run for run in self.runs if run["id"] == int(parts[2]))
        return super().call(method, path, body, allow)


class JudgeCase(unittest.TestCase):
    EVENTS = {
        "pull_request": {"pull_request": {"number": 7, "head": {"sha": HEAD}}},
        "merge_group": {"merge_group": {"head_ref": f"refs/heads/{BRANCH}", "base_sha": BASE, "head_sha": GROUP}},
    }

    def judge(self, world, event="merge_group", step="judge"):
        """Return (green?, the summary, the outputs)."""
        env = {"GITHUB_EVENT_NAME": event, "GITHUB_RUN_ID": "1", "GITHUB_SERVER_URL": "https://example.invalid"}
        with mock.patch.dict(os.environ, env), mock.patch.object(judge, "Api", lambda: world), \
                mock.patch.object(judge, "event", lambda: self.EVENTS[event]), \
                mock.patch.object(judge, "say") as said, mock.patch.object(judge, "output") as output, \
                mock.patch.object(judge.time, "sleep", world.sleep), \
                mock.patch.object(judge.time, "monotonic", lambda: world.now), mock.patch("builtins.print"):
            ok = judge.run(step)
        self.assertEqual(world.sent, [])
        return ok, "\n".join(call.args[0] for call in said.call_args_list), {
            name: value for call in output.call_args_list for name, value in call.kwargs.items()}

    def green(self, world, *args):
        ok, text, _ = self.judge(world, *args)
        self.assertTrue(ok, text)
        return text

    def red(self, world, part, *args):
        ok, text, _ = self.judge(world, *args)
        self.assertFalse(ok, text)
        self.assertIn(part, text)
        return text


class PullRequest(JudgeCase):
    def test_contains_the_newest_main(self):
        self.assertIn("contains main", self.green(World(), "pull_request"))

    def test_main_has_moved(self):
        world = World()
        world.behind = 1
        self.red(world, MOVED, "pull_request")

    def test_other_events_are_red(self):
        with mock.patch.dict(self.EVENTS, {"push": {}}):
            self.red(World(), "unexpected event", "push")


class Queue(JudgeCase):
    def test_every_expected_job_succeeded(self):
        world = World()
        world.jobs[2, 1].append({"name": "unit", "conclusion": "skipped", "status": "completed"})
        self.assertIn("every expected job succeeded", self.green(world))
        self.assertEqual(world.now, 0)

    def test_the_verdict_about_the_queue_commit_comes_first(self):
        world = World()
        world.trees[GROUP] = "other"
        self.red(world, "differs from the checked pull request")
        world = World()
        world.main = OTHER
        self.red(world, MOVED)

    def test_counts_only_the_jobs_of_the_checks_workflow(self):
        world = World()
        world.set_jobs(2, **{"e2e / browser": "success"})
        world.add_run(3, ".github/workflows/other.yml", "merge_group", GROUP)
        world.set_jobs(3, **{name: "success" for name in JOBS})
        self.red(world, "e2e / api: missing")

    def test_a_changed_checks_workflow_with_the_same_job_names(self):
        world = World()
        world.change(judge.CHECKS, WORKFLOW.replace("e2e.yml", "short.yml"))
        self.red(world, judge.CHANGED)

    def test_each_expected_job_is_there_once_and_succeeded(self):
        for result in ("skipped", "cancelled", "failure", "neutral", "timed_out", "action_required", None):
            world = World()
            world.set_jobs(2, **{JOBS[0]: "success", JOBS[1]: result})
            self.red(world, f"{JOBS[1]}: {result or 'completed'}")
        world = World()
        world.jobs[2, 1].append(world.jobs[2, 1][0])
        self.red(world, f"{JOBS[0]}: there 2 times")
        world = World()
        world.jobs[2, 1].pop()
        self.red(world, f"{JOBS[1]}: missing")

    def test_without_a_run_it_waits_a_few_minutes(self):
        world = World()
        world.runs.pop()
        self.red(world, "there is no run")
        self.assertEqual(world.now, judge.NO_RUN)

    def test_only_the_run_for_this_commit_branch_and_event_counts(self):
        for change in ({"head_sha": HEAD}, {"head_branch": "other"}, {"event": "pull_request"}, {"event": "push"},
                       {"path": ".github/workflows/checks.yaml"}, {"path": "x/y/.github/workflows/checks.yml"},
                       {"repository": {"full_name": "fork/x"}}):
            world = World()
            world.runs[1].update(change)
            self.red(world, "there is no run")

    def test_two_runs_are_not_one(self):
        world = World()
        world.add_run(3, judge.CHECKS, "merge_group", GROUP)
        self.red(world, "there are 2 runs")

    def test_the_newest_attempt_counts(self):
        for first, second, ok in (("success", "failure", False), ("failure", "success", True)):
            world = World()
            world.runs[1]["run_attempt"] = 2
            for attempt, result in ((1, first), (2, second)):
                world.set_jobs(2, attempt, **{name: result for name in JOBS})
            self.assertEqual(self.judge(world)[0], ok, (first, second))

    def test_waits_until_the_run_is_completed(self):
        world = World()
        world.runs[1]["status"] = "in_progress"
        world.later[600] = lambda: world.runs[1].update(status="completed")
        self.green(world)
        self.assertEqual(world.now, 600)

    def test_a_run_that_appears_a_little_later(self):
        world = World()
        run = world.runs.pop()
        world.later[60] = lambda: world.runs.append(run)
        self.green(world)

    def test_main_moves_while_it_waits(self):
        world = World()
        world.runs[1]["status"] = "in_progress"
        world.later[300] = lambda: setattr(world, "main", OTHER)
        self.red(world, MOVED)
        self.assertEqual(world.now, 300)

    def test_main_is_read_once_more_right_before_green(self):
        world = World()
        real = judge.look

        def look(*args):
            world.main = OTHER
            return real(*args)

        with mock.patch.object(judge, "look", look):
            self.red(world, MOVED)

    def test_time_limit(self):
        world = World()
        world.runs[1]["status"] = "in_progress"
        self.red(world, "no result after 55 minutes")
        self.assertLessEqual(world.now, judge.LIMIT)
        self.assertLess(world.reads, 250)

    def test_an_error_is_tried_again_a_few_times(self):
        for errors, ok in ((judge.ERRORS - 1, True), (judge.ERRORS, False)):
            world, real, left = World(), judge.look, [errors]

            def look(*args):
                if left[0]:
                    left[0] -= 1
                    raise OSError("no answer")
                return real(*args)

            with mock.patch.object(judge, "look", look):
                self.assertEqual(self.judge(world)[0], ok, errors)


class Settings(JudgeCase):
    def test_the_list_comes_from_main(self):
        world = World()
        world.set_jobs(2, **{JOBS[0]: "success"})
        world.change(judge.SETTINGS, json.dumps({"jobs": JOBS[:1]}))
        self.red(world, judge.CHANGED)
        world = World(approval=APPROVAL)
        world.set_jobs(2, **{JOBS[0]: "success"})
        world.change(judge.SETTINGS, json.dumps({"jobs": JOBS[:1], "approval": APPROVAL}))
        world.review()
        self.red(world, f"{JOBS[1]}: missing")

    def test_settings_that_can_not_be_used_are_red(self):
        for text in (None, "", "x", "[]", "{}", b"\xff", '{"jobs": []}', '{"jobs": "e2e"}', '{"jobs": [1]}', '{"jobs": [" "]}',
                     '{"jobs": ["a", "a"]}', '{"jobs": ["a"], "other": 1}', '{"jobs": ["a"], "show": "x"}',
                     '{"jobs": ["a"], "approval": true}', '{"jobs": ["a"], "approval": {"environment": "x"}}',
                     '{"jobs": ["a"], "approval": {"environment": "x y", "by": ["a"]}}',
                     '{"jobs": ["a"], "approval": {"environment": "x", "by": []}}'):
            for event in ("merge_group", "pull_request"):
                world = World()
                for files in world.files.values():
                    files.pop(judge.SETTINGS)
                    if text is not None:
                        files[judge.SETTINGS] = text
                self.assertFalse(self.judge(world, event)[0], (text, event))


class Change(JudgeCase):
    NEW = WORKFLOW + "  lint:\n    uses: ./.github/workflows/lint.yml\n"

    def world(self, **settings):
        world = World(**settings)
        world.change(judge.CHECKS, self.NEW)
        return world

    def test_without_the_setting_it_is_refused(self):
        for event in ("pull_request", "merge_group"):
            world = self.world()
            world.review()
            self.red(world, judge.CHANGED, event)
        for path in (judge.CHECKS, judge.SETTINGS):
            world = World()
            world.change(path, None)
            self.red(world, judge.CHANGED)

    def test_the_setting_in_the_pull_request_does_not_count(self):
        world = World()
        world.change(judge.SETTINGS, json.dumps({"jobs": JOBS, "approval": APPROVAL}))
        world.review()
        for event in ("pull_request", "merge_group"):
            self.red(world, judge.CHANGED, event)

    def test_the_pull_request_asks_for_the_approval(self):
        ok, text, output = self.judge(self.world(approval=APPROVAL), "pull_request")
        self.assertEqual((ok, output), (True, {"environment": "checks-change"}))
        self.assertIn("checks added: `lint`", text)
        self.assertIn(f"https://example.invalid/{FakeApi.repo}/compare/{BASE}...{HEAD}", text)
        self.assertEqual(self.judge(World(approval=APPROVAL), "pull_request")[2], {})

    def test_an_approved_commit_goes_on(self):
        world = self.world(approval=APPROVAL)
        self.red(world, "no approval")
        self.red(world, "no approval", "pull_request", "confirm")
        world.review()
        self.green(world)
        self.green(world, "pull_request", "confirm")
        self.assertEqual(self.judge(world, "pull_request")[2], {})

    def test_which_approvals_count(self):
        for change in ({"commit": OTHER}, {"workflow": 60}, {"path": ".github/workflows/judge.yml"},
                       {"event": "merge_group"}, {"environment": "other"}, {"login": "someone"},
                       {"state": "pending"}, {"state": "rejected"}):
            world = self.world(approval=APPROVAL)
            world.review(**change)
            self.red(world, "no approval")

    def test_a_rejected_commit_stays_rejected(self):
        world = self.world(approval=APPROVAL)
        world.review("rejected", login="someone")
        world.review()
        self.red(world, "no approval")

    def test_the_approved_pull_request_is_what_the_queue_has(self):
        world = self.world(approval=APPROVAL)
        world.review()
        world.trees[HEAD] = "other"
        with mock.patch.object(judge, "judge_group", lambda *args: (True, "")):
            self.red(world, "no approval")


class Information(JudgeCase):
    def test_names_the_other_changes_that_the_settings_want_to_see(self):
        for event in ("pull_request", "merge_group"):
            world = World(show=["tests/", ".github/workflows/e2e*.yml"])
            world.changed = [{"filename": "tests/a"}, {"filename": "app"},
                             {"filename": "x", "previous_filename": ".github/workflows/e2e.yml"}]
            text = self.green(world, event)
            self.assertIn("also changed: `.github/workflows/e2e.yml`, `tests/a`", text)
            self.assertNotIn("`app`", text)

    def test_it_never_changes_the_verdict(self):
        world = World(show=["tests/"])
        world.changed = None
        self.green(world)
