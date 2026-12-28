import unittest

from fake import FakeApi
from newest_main import CONTEXT
from update_next import update_next

MAIN = "a" * 40


def pull(number, label="ready", draft=False, repo=FakeApi.repo):
    return {"number": number, "draft": draft, "labels": [{"name": label}],
            "head": {"sha": f"sha{number}", "ref": f"branch{number}", "repo": {"full_name": repo}}}


def run(pulls, merges=(201, {}), behind=1, statuses=(), comments=()):
    api = FakeApi({
        "GET git/ref/heads/main": {"object": {"sha": MAIN}},
        "GET pulls": pulls,
        "POST merges": merges,
        **{f"GET compare/{MAIN}...sha{n}": {"behind_by": behind} for n in range(9)},
        **{f"GET commits/sha{n}/status": {"statuses": list(statuses)} for n in range(9)},
        **{f"GET issues/{n}/comments": list(comments) for n in range(9)},
    })
    update_next(api, "ready", "checks.yml")
    return [(path, (body.get("base") or body.get("ref") or "note")) for _, path, body in api.sent]


START = "actions/workflows/checks.yml/dispatches"


class UpdateNext(unittest.TestCase):
    def test_only_the_oldest_ready_one(self):
        pulls = [pull(5), pull(4), pull(1, label="x"), pull(2, draft=True), pull(3, repo="fork/x")]
        self.assertEqual(run(pulls), [("merges", "branch4"), (START, "branch4")])

    def test_conflict_gets_a_note_and_the_next_is_taken(self):
        results = iter([(409, ""), (201, {})])
        self.assertEqual(run([pull(4), pull(5)], merges=lambda: next(results)), [
            ("merges", "branch4"), ("issues/4/comments", "note"),
            ("merges", "branch5"), (START, "branch5")])

    def test_only_one_note_for_the_same_state(self):
        comments = [{"body": "x <!-- update-next sha4 -->"}]
        self.assertEqual(run([pull(4)], merges=(409, ""), comments=comments), [("merges", "branch4")])

    def test_already_updated(self):
        self.assertEqual(run([pull(4)], behind=0, statuses=[{"context": CONTEXT}]), [])
        self.assertEqual(run([pull(4)], behind=0), [(START, "branch4")])
