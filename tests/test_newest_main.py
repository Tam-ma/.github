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

    def test_outdated_pull_request(self):
        self.assertFalse(self.judge({f"GET compare/{BASE}...{HEAD}": commits("x", behind=1)}))

    def test_other_content(self):
        self.assertFalse(self.judge({f"GET git/commits/{GROUP}": {"tree": {"sha": "tree2"}}}))

    def test_skip_word_in_the_message_that_lands(self):
        self.assertFalse(self.judge({f"GET compare/{BASE}...{GROUP}": commits("x [skip ci]")}))

    def test_not_a_queue_branch(self):
        self.assertFalse(self.judge(ref="refs/heads/main"))
        self.assertFalse(self.judge(ref=REF.replace("/main/", "/other/")))


class StartedByHand(unittest.TestCase):
    def start(self, number="7", ref="refs/heads/x", commit=HEAD, repo=FakeApi.repo,
              state="open", base="main"):
        api = FakeApi({"GET pulls/7": {"state": state, "base": {"ref": base}, "head": {"sha": HEAD, "repo": {"full_name": repo}}}})
        return nm.started_for(api, {"inputs": {"pull_request": number}}, ref, commit)

    def test_head_of_the_pull_request(self):
        self.assertEqual(self.start(), 7)

    def test_anything_else_is_refused(self):
        for change in ({"number": ""}, {"number": "7/files"}, {"number": "\uff17"}, {"ref": REF}, {"commit": GROUP}, {"repo": "fork/x"},
                       {"state": "closed"}, {"base": "other"}):
            with self.assertRaises(RuntimeError, msg=change):
                self.start(**change)


class Pull(unittest.TestCase):
    def test_reports_the_verdict(self):
        api = FakeApi(answers())
        self.assertTrue(nm.check_pull(api, HEAD, 7)[0])
        self.assertEqual([body["state"] for _, _, body in api.sent], ["pending", "success"])

    def setUp(self):
        os.environ.update(GITHUB_SERVER_URL="https://example.invalid",
                          GITHUB_REPOSITORY="someone/something", GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1")

    def test_main_moving_meanwhile_leaves_no_old_green(self):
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
        "workflow_dispatch": (HEAD, {"inputs": {"pull_request": "7"}}),
        "merge_group": (GROUP, {"merge_group": {"head_ref": REF, "base_sha": BASE, "head_sha": GROUP}}),
    }

    def api(self, **change):
        pull = {"head": {"sha": HEAD, "repo": {"full_name": FakeApi.repo}}, "title": "Add a thing",
                "state": "open", "base": {"ref": "main"}}
        return FakeApi(answers(**{"GET pulls/7": pull, **change}))

    def run_it(self, api, name, run="5", attempt="1", data=None):
        env = {"GITHUB_EVENT_NAME": name, "GITHUB_SHA": HEAD, "GITHUB_REF": "refs/heads/x",
               "GITHUB_RUN_ID": run, "GITHUB_RUN_ATTEMPT": attempt, "GITHUB_STEP_SUMMARY": "",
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

            with mock.patch.object(api, "call", only_pending), mock.patch("time.sleep"), self.assertRaises(RuntimeError):
                self.run_it(api, name)
            self.assertEqual(api.states(commit), {nm.CONTEXT: "pending"}, name)

    def test_the_newer_run_has_the_say(self):
        for older, newer in (("5", "1"), ("6", "1")), (("9", "1"), ("10", "1")), (("5", "2"), ("5", "10")):
            for name, (commit, _) in self.EVENTS.items():
                api = self.api()
                self.run_it(api, name, *newer)
                before = api.statuses[commit].copy()
                with self.assertRaisesRegex(RuntimeError, "newer run"):
                    self.run_it(api, name, *older)
                self.assertEqual(api.statuses[commit], before, (older, newer))
                api = self.api()
                self.run_it(api, name, *older)
                self.assertTrue(self.run_it(api, name, *newer))
                self.assertIn(f"/runs/{newer[0]}/attempts/{newer[1]}", api.statuses[commit][nm.CONTEXT]["target_url"])

    def test_a_merge_marks_pull_requests_unless_a_newer_run_has_judged(self):
        pulls = [{"number": 7, "head": {"sha": HEAD}}]
        outdated = {"GET pulls": pulls, f"GET compare/{BASE}...{HEAD}": commits("x", behind=1)}
        api = self.api(**outdated)
        self.assertTrue(self.run_it(api, "push", data={}))
        self.assertEqual(api.states(HEAD), {nm.CONTEXT: "failure"})
        api = self.api(**outdated)
        self.run_it(api, "pull_request", run="8")
        sent = len(api.sent)
        self.assertTrue(self.run_it(api, "push", data={}))
        self.assertEqual(len(api.sent), sent)
