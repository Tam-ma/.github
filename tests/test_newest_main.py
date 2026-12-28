import os
import unittest
from unittest import mock

from fake import FakeApi
import newest_main as nm

BASE, HEAD, GROUP = "a" * 40, "b" * 40, "c" * 40
REF = f"refs/heads/gh-readonly-queue/main/pr-7-{BASE}"


def commits(*texts, behind=0):
    return {"behind_by": behind, "total_commits": len(texts), "commits": [{"commit": {"message": text}} for text in texts]}


def answers(**change):
    table = {
        "GET git/ref/heads/main": {"object": {"sha": BASE}},
        "GET pulls/7": {"head": {"sha": HEAD}, "title": "Add a thing"},
        f"GET compare/{BASE}...{HEAD}": commits("Add a thing"),
        f"GET compare/{BASE}...{GROUP}": commits("Add a thing (#7)"),
        f"GET git/commits/{HEAD}": {"tree": {"sha": "tree1"}},
        f"GET git/commits/{GROUP}": {"tree": {"sha": "tree1"}},
    }
    table.update(change)
    return table


class Queue(unittest.TestCase):
    def judge(self, change=None, ref=REF, base=BASE):
        return nm.judge_queue(FakeApi(answers(**(change or {}))), ref, base, GROUP)[0]

    def test_same_content_passes(self):
        self.assertTrue(self.judge())

    def test_main_moved(self):
        self.assertFalse(self.judge({"GET git/ref/heads/main": {"object": {"sha": "d" * 40}}}))

    def test_main_moving_while_the_queue_is_checked(self):
        tips = iter([BASE, "d" * 40])
        api = FakeApi(answers(**{"GET git/ref/heads/main": lambda: {"object": {"sha": next(tips)}}}))
        self.assertEqual(nm.judge_queue(api, REF, BASE, GROUP), (False, nm.MOVED))

    def test_outdated_pull_request(self):
        self.assertFalse(self.judge({f"GET compare/{BASE}...{HEAD}": commits("x", behind=1)}))

    def test_other_content(self):
        self.assertFalse(self.judge({f"GET git/commits/{GROUP}": {"tree": {"sha": "tree2"}}}))

    def test_skip_word_in_the_message_that_lands(self):
        self.assertFalse(self.judge({f"GET compare/{BASE}...{GROUP}": commits("x [skip ci]")}))

    def test_not_a_queue_branch(self):
        self.assertFalse(self.judge(ref="refs/heads/main"))
        self.assertFalse(self.judge(ref=REF.replace("/main/", "/other/")))


class Pull(unittest.TestCase):
    def test_reports_the_verdict(self):
        api = FakeApi(answers())
        self.assertTrue(nm.check_pull(api, HEAD, 7)[0])
        self.assertEqual([body["state"] for _, _, body in api.sent], ["pending", "success"])

    def setUp(self):
        os.environ.update(GITHUB_SERVER_URL="https://example.invalid",
                          GITHUB_REPOSITORY="someone/something", GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1")

    def test_main_moving_while_it_is_checked(self):
        new = "d" * 40
        tips = iter([BASE, new, new, new])
        api = FakeApi(answers(**{
            "GET git/ref/heads/main": lambda: {"object": {"sha": next(tips)}},
            f"GET compare/{new}...{HEAD}": commits("x", behind=1),
        }))
        self.assertFalse(nm.check_pull(api, HEAD, 7)[0])
        self.assertEqual([body["state"] for _, _, body in api.sent], ["pending", "pending", "failure"])

    def test_main_moving_right_after_the_verdict(self):
        new = "d" * 40
        tips = iter([BASE, BASE, new, new, new, new])
        api = FakeApi(answers(**{
            "GET git/ref/heads/main": lambda: {"object": {"sha": next(tips)}},
            f"GET compare/{new}...{HEAD}": commits("x", behind=1),
        }))
        self.assertFalse(nm.check_pull(api, HEAD, 7)[0])
        self.assertEqual([body["state"] for _, _, body in api.sent], ["pending", "success", "pending", "failure"])

    def test_red_is_the_last_word_if_main_keeps_moving(self):
        tips = (f"{n:040x}" for n in range(1, 99))
        api = FakeApi(answers(**{"GET git/ref/heads/main": lambda: {"object": {"sha": next(tips)}}}))
        api.answers.update({f"GET compare/{n:040x}...{HEAD}": commits("x") for n in range(1, 99)})
        self.assertFalse(nm.check_pull(api, HEAD, 7)[0])
        self.assertEqual(api.sent[-1][2]["state"], "failure")

    def test_skip_words(self):
        for text in ("x [skip ci]", "[CI SKIP]", "a\n\n[no ci]", "[skip actions]", "[actions skip]",
                     "x\n\n\nskip-checks: true", "x\n\n\nskip-checks:true"):
            table = answers(**{f"GET compare/{BASE}...{HEAD}": commits("fine", text)})
            self.assertFalse(nm.judge_pull(FakeApi(table), HEAD, 7, BASE)[0], text)
        table = answers(**{"GET pulls/7": {"title": "x [skip ci]"}})
        self.assertFalse(nm.judge_pull(FakeApi(table), HEAD, 7, BASE)[0])
        for text in ("skip ci", "about skip-checks: true words"):
            self.assertIsNone(nm.SKIP.search(text), text)

    def test_marks_only_outdated_and_goes_on_after_an_error(self):
        api = FakeApi(answers(**{
            "GET pulls": [{"number": n, "head": {"sha": sha}} for n, sha in
                          ((1, "e" * 40), (2, HEAD), (3, "f" * 40))],
            f"GET compare/{BASE}...{'e' * 40}": (500, "broken"),
            f"GET compare/{BASE}...{'f' * 40}": commits("x", behind=2),
        }))
        self.assertEqual(nm.mark_outdated(api), ([3], [1]))
        self.assertEqual([api.states(sha * 40).get(nm.CONTEXT) for sha in "ef"], ["failure", "failure"])
        self.assertEqual(api.states(HEAD), {})

    def test_no_answer_for_one_pull_request_does_not_stop_the_others(self):
        def no_answer():
            raise OSError("no answer")

        api = FakeApi(answers(**{
            "GET pulls": [{"number": 1, "head": {"sha": "e" * 40}}, {"number": 3, "head": {"sha": "f" * 40}}],
            f"GET compare/{BASE}...{'e' * 40}": no_answer,
            f"GET compare/{BASE}...{'f' * 40}": commits("x", behind=2),
        }))
        self.assertEqual(nm.mark_outdated(api), ([3], [1]))
        self.assertEqual([api.states(sha * 40).get(nm.CONTEXT) for sha in "ef"], ["failure", "failure"])

    def test_an_empty_or_short_comparison_is_an_error(self):
        for answer in (commits(), {**commits("x"), "total_commits": 2}):
            with self.assertRaises(RuntimeError):
                nm.judge_pull(FakeApi(answers(**{f"GET compare/{BASE}...{HEAD}": answer})), HEAD, 7, BASE)
            with self.assertRaises(RuntimeError):
                nm.judge_queue(FakeApi(answers(**{f"GET compare/{BASE}...{GROUP}": answer})), REF, BASE, GROUP)


class WholeRun(unittest.TestCase):
    """run() as the workflow starts it, for every event that gives a verdict."""

    EVENTS = {
        "pull_request": (HEAD, {"pull_request": {"number": 7, "head": {"sha": HEAD}}}),
        "merge_group": (GROUP, {"merge_group": {"head_ref": REF, "base_sha": BASE, "head_sha": GROUP}}),
    }

    def api(self, **change):
        pull = {"number": 7, "head": {"sha": HEAD}, "title": "Add a thing"}
        return FakeApi(answers(**{"GET pulls/7": pull, **change}))

    def run_it(self, api, name, data=None):
        env = {"GITHUB_EVENT_NAME": name, "GITHUB_RUN_ID": "5", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_STEP_SUMMARY": "",
               "GITHUB_SERVER_URL": "https://example.invalid", "GITHUB_REPOSITORY": FakeApi.repo}
        data = self.EVENTS[name][1] if data is None else data
        with mock.patch.dict(os.environ, env), mock.patch.object(nm, "Api", lambda: api), \
                mock.patch.object(nm, "event", lambda: data):
            return nm.run()

    def test_pending_comes_first_and_the_verdict_last(self):
        for name, (commit, _) in self.EVENTS.items():
            api = self.api()
            self.assertTrue(self.run_it(api, name), name)
            self.assertEqual([body["state"] for _, _, body in api.sent], ["pending", "success"], name)
            self.assertEqual(api.states(commit), {nm.CONTEXT: "success"})

    def test_an_error_becomes_a_failure(self):
        for name, (commit, _) in self.EVENTS.items():
            api = self.api(**{f"GET compare/{BASE}...{HEAD}": (500, "broken")})
            with self.assertRaises(RuntimeError):
                self.run_it(api, name)
            self.assertEqual(api.states(commit), {nm.CONTEXT: "failure"}, name)

    def test_if_even_that_can_not_be_written_it_stays_pending(self):
        for name, (commit, _) in self.EVENTS.items():
            api = self.api(**{f"GET compare/{BASE}...{HEAD}": (500, "broken")})
            real = api.call

            def only_pending(method, path, body=None, allow=()):
                if method == "POST" and body["state"] != "pending":
                    raise RuntimeError("not written")
                return real(method, path, body, allow)

            with mock.patch.object(api, "call", only_pending), self.assertRaises(RuntimeError):
                self.run_it(api, name)
            self.assertEqual(api.states(commit), {nm.CONTEXT: "pending"}, name)

    def test_other_events_are_an_error(self):
        api = self.api()
        with self.assertRaises(RuntimeError):
            self.run_it(api, "workflow_dispatch", {})
        self.assertEqual(api.sent, [])

    def test_a_merge_marks_outdated_pull_requests(self):
        api = self.api(**{"GET pulls": [{"number": 7, "head": {"sha": HEAD}}],
                          f"GET compare/{BASE}...{HEAD}": commits("x", behind=1)})
        self.assertTrue(self.run_it(api, "push", {}))
        self.assertEqual(api.states(HEAD), {nm.CONTEXT: "failure"})

    def test_if_main_has_moved_the_status_and_the_summary_say_what_to_do(self):
        moved = "main has moved: merge main into this branch, push, and queue it again"
        for name in ("pull_request", "push", "merge_group"):
            api = self.api(**{"GET pulls": [{"number": 7, "head": {"sha": HEAD}}],
                              f"GET compare/{BASE}...{HEAD}": commits("x", behind=1)})
            with mock.patch.object(nm, "say") as said:
                self.run_it(api, name, {} if name == "push" else None)
            # also from the queue the pull request itself gets the status
            self.assertEqual(api.statuses[HEAD][nm.CONTEXT]["description"], moved, name)
            self.assertIn(moved, said.call_args[0][0], name)
            if name == "merge_group":
                self.assertEqual(api.statuses[GROUP][nm.CONTEXT]["description"], moved)

    def queue_after_a_merge(self, pulls, **change):
        """The queue check when main has moved on. pulls: the answers for the pull request, one after the other."""
        pulls = iter(pulls)
        api = self.api(**{"GET git/ref/heads/main": {"object": {"sha": "d" * 40}},
                          "GET pulls/7": lambda: next(pulls), **change})
        with mock.patch.object(nm, "say") as said:
            self.assertFalse(self.run_it(api, "merge_group"))
        self.assertEqual(api.statuses[GROUP][nm.CONTEXT]["description"], nm.MOVED)
        self.assertIn(nm.MOVED, said.call_args[0][0])
        return api

    def test_the_queue_leaves_a_note_on_the_current_head_if_that_is_behind_main(self):
        new = "e" * 40
        for behind, states in ((1, {nm.CONTEXT: "failure"}), (0, {})):
            api = self.queue_after_a_merge([{"head": {"sha": new}}], **{
                f"GET compare/{'d' * 40}...{new}": commits("x", behind=behind)})
            self.assertEqual((api.states(new), api.states(HEAD)), (states, {}))

    def test_an_error_while_the_note_is_written_changes_nothing_else(self):
        for change in ({"GET pulls/7": (500, "broken")}, {f"GET compare/{'d' * 40}...{HEAD}": (500, "broken")},
                       {f"GET compare/{'d' * 40}...{HEAD}": commits("x", behind=1), f"POST statuses/{HEAD}": (500, "")}):
            api = self.queue_after_a_merge([{"head": {"sha": HEAD}}], **change)
            self.assertEqual(api.states(HEAD), {}, change)

    def test_an_error_in_the_queue_check_leaves_the_pull_request_alone(self):
        api = self.api(**{f"GET git/commits/{GROUP}": (500, "broken")})
        with self.assertRaises(RuntimeError):
            self.run_it(api, "merge_group")
        self.assertEqual((api.states(GROUP), api.states(HEAD)), ({nm.CONTEXT: "failure"}, {}))
