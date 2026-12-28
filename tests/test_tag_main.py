import os
from contextlib import chdir
import unittest
from unittest import mock

from fake import FakeApi, GitCase
from live_files import pattern
import tag_main


class Patterns(unittest.TestCase):
    def test_patterns(self):
        for line, yes, no in (
            ("docs/", ["docs/a", "docs/a/b.txt"], ["docs", "x/docs/a", "docs2/a"]),
            ("*.md", ["a.md"], ["x/a.md", "a.mdx"]),
            ("**/*.md", ["a.md", "x/y/a.md"], ["a.md/x"]),
            ("a?.c", ["ab.c"], ["a/.c", "abxc"]),
        ):
            for name in yes:
                self.assertTrue(pattern(line).fullmatch(name), (line, name))
            for name in no:
                self.assertFalse(pattern(line).fullmatch(name), (line, name))


class Tags(GitCase):
    def run_job(self, started_by="HEAD"):
        """Run the tag job with main checked out. Return the new tag and what was sent."""
        api = FakeApi({f"GET git/ref/tags/v1.0.{n}": (404, "") for n in range(1, 9)})
        for tag in self.git("tag").split():
            api.answers[f"GET git/ref/tags/{tag}"] = {"object": {"sha": self.git("rev-parse", tag)}}
        env = {"GITHUB_REF": "refs/heads/main", "GITHUB_SHA": self.git("rev-parse", started_by),
               "NOT_LIVE": "list.txt", "RELEASE_WORKFLOW": "release.yml",
               "GITHUB_OUTPUT": "", "GITHUB_STEP_SUMMARY": ""}
        with chdir(self.dir), mock.patch.dict(os.environ, env), mock.patch.object(tag_main, "Api", lambda: api):
            tag_main.run()
        for _, path, body in api.sent:
            if path == "git/refs":
                self.git("tag", body["ref"].removeprefix("refs/tags/"), body["sha"])
        started = [body["inputs"]["tag"] for _, path, body in api.sent if path.endswith("/dispatches")]
        return started[0] if started else None

    def setUp(self):
        super().setUp()
        self.commit("list.txt", "# not live\n\ndocs/\n")
        self.git("tag", "v1.0.1")

    def test_number_is_the_count_of_commits(self):
        self.commit("docs/a")
        self.commit("app")
        self.assertEqual(self.run_job(), "v1.0.3")

    def test_docs_only(self):
        self.commit("docs/a")
        self.assertIsNone(self.run_job())

    def test_change_and_its_revert_with_the_jobs_in_reversed_order(self):
        self.commit("app", "1")
        self.git("tag", "v1.0.2")
        change = self.commit("app", "2")
        revert = self.commit("app", "1")
        self.assertIsNone(self.run_job(started_by=revert))
        self.assertIsNone(self.run_job(started_by=change))
        self.assertEqual(self.git("tag").split(), ["v1.0.1", "v1.0.2"])

    def test_compares_with_the_tag_also_if_a_branch_has_its_name(self):
        self.commit("app")
        self.git("tag", "v1.0.2")
        self.git("branch", "v1.0.2", "v1.0.1")
        self.commit("docs/a")
        self.assertIsNone(self.run_job())

    def test_a_late_job_tags_the_tip(self):
        change = self.commit("app", "1")
        tip = self.commit("app", "2")
        self.assertEqual(self.run_job(started_by=change), "v1.0.3")
        self.assertEqual(self.git("rev-parse", "v1.0.3"), tip)
        self.assertEqual(self.run_job(started_by=tip), "v1.0.3")

    def test_refuses_a_main_without_the_commit_that_started_it(self):
        self.git("switch", "-qc", "other")
        self.commit("app")
        self.git("switch", "-q", "main")
        with self.assertRaises(Exception):
            self.run_job(started_by="other")

    def test_unknown_file_and_odd_names_are_live(self):
        self.commit("docs/a")
        self.commit("neu \"ü\"\n.txt")
        self.assertEqual(self.run_job(), "v1.0.3")

    def test_moving_a_live_file_into_docs_is_live(self):
        self.commit("app")
        self.git("tag", "v1.0.2")
        os.mkdir(os.path.join(self.dir, "docs"))
        self.git("mv", "app", "docs/app")
        self.git("commit", "-qm", "move")
        self.assertEqual(self.run_job(), "v1.0.3")

    def test_a_missed_tag_is_made_good_by_the_next_merge(self):
        self.commit("app")
        self.commit("docs/a")
        self.assertEqual(self.run_job(), "v1.0.3")

    def test_a_change_of_the_list_is_live_even_if_the_list_names_itself(self):
        self.commit("list.txt", "docs/\nlist.txt\n")
        self.assertEqual(self.run_job(), "v1.0.2")
        self.commit("list.txt", "docs/\nlist.txt\nnotes/\n")
        self.assertEqual(self.run_job(), "v1.0.3")

    def test_not_live_only_if_the_old_and_the_new_list_say_so(self):
        from live_files import live_changes
        self.commit("app")
        self.commit("list.txt", "docs/\napp\n")
        with chdir(self.dir):
            self.assertEqual(live_changes("v1.0.1", "HEAD", "list.txt"), ["app", "list.txt"])
            self.commit("docs/b")
            self.commit("list.txt", "app\n")
            self.assertEqual(live_changes("HEAD~2", "HEAD", "list.txt"), ["docs/b", "list.txt"])

    def test_first_tag_is_always_made(self):
        self.git("tag", "-d", "v1.0.1")
        self.commit("docs/a")
        self.assertEqual(self.run_job(), "v1.0.2")

    def test_no_list_means_everything_is_live(self):
        self.git("rm", "-q", "list.txt")
        self.git("commit", "-qm", "no list")
        self.git("tag", "v1.0.2")
        self.commit("docs/a")
        self.assertEqual(self.run_job(), "v1.0.3")

    def test_other_tags_do_not_count(self):
        self.git("tag", "v1.0.x")
        self.git("tag", "part-v1.0.9")
        self.commit("docs/a")
        self.assertIsNone(self.run_job())

    def test_a_tag_whose_number_is_not_the_commit_count_is_ignored(self):
        self.git("tag", "v1.0.99")
        self.commit("docs/a")
        self.assertIsNone(self.run_job())
        self.commit("app")
        self.assertEqual(self.run_job(), "v1.0.3")

    def test_a_tag_is_never_moved(self):
        api = FakeApi({"GET git/ref/tags/v1.0.1": {"object": {"sha": "other"}}})
        with self.assertRaises(RuntimeError):
            tag_main.set_tag(api, "v1.0.1", "mine")
        self.assertEqual(api.sent, [])

    def test_an_annotated_tag_is_on_the_commit_it_points_to(self):
        def answers(commit):
            return FakeApi({
                "GET git/ref/tags/v1.0.1": {"object": {"type": "tag", "sha": "outer"}},
                "GET git/tags/outer": {"object": {"type": "tag", "sha": "inner"}},
                "GET git/tags/inner": {"object": {"type": "commit", "sha": commit}}})
        tag_main.set_tag(answers("mine"), "v1.0.1", "mine")
        with self.assertRaisesRegex(RuntimeError, "another commit"):
            tag_main.set_tag(answers("other"), "v1.0.1", "mine")
