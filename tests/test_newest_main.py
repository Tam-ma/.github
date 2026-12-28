import unittest

from fake import FakeApi
import newest_main as nm

BASE, HEAD, GROUP = "a" * 40, "b" * 40, "c" * 40
REF = f"refs/heads/gh-readonly-queue/main/pr-7-{BASE}"


def commits(*texts, behind=0):
    return {"behind_by": behind, "commits": [{"commit": {"message": text}} for text in texts]}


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
        self.assertEqual([body["state"] for _, _, body in api.sent], ["success"])

    def setUp(self):
        import os
        os.environ.update(GITHUB_SERVER_URL="https://example.invalid",
                          GITHUB_REPOSITORY="someone/something", GITHUB_RUN_ID="1")

    def test_main_moving_meanwhile_leaves_no_old_green(self):
        new = "d" * 40
        tips = iter([BASE, new, new, new])
        api = FakeApi(answers(**{
            "GET git/ref/heads/main": lambda: {"object": {"sha": next(tips)}},
            f"GET compare/{new}...{HEAD}": commits("x", behind=1),
        }))
        self.assertFalse(nm.check_pull(api, HEAD, 7)[0])
        self.assertEqual([body["state"] for _, _, body in api.sent], ["success", "failure"])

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
        self.assertEqual([path for _, path, _ in api.sent], [f"statuses/{'f' * 40}"])
