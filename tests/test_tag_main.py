import os
import unittest

from fake import FakeApi, GitCase
from live_files import pattern, read_list
from tag_main import next_tag, set_tag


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
    def tag(self):
        return next_tag("HEAD", os.path.join(self.dir, "list.txt"), self.dir)[0]

    def setUp(self):
        super().setUp()
        self.commit("list.txt", "# not live\n\ndocs/\n")
        self.git("tag", "v1.0.1")

    def test_number_is_the_count_of_commits(self):
        self.commit("docs/a")
        self.commit("app")
        self.assertEqual(self.tag(), "v1.0.3")

    def test_docs_only(self):
        self.commit("docs/a")
        self.assertIsNone(self.tag())

    def test_unknown_file_and_odd_names_are_live(self):
        self.commit("docs/a")
        self.commit("neu \"ü\"\n.txt")
        self.assertEqual(self.tag(), "v1.0.3")

    def test_moving_a_live_file_into_docs_is_live(self):
        self.commit("app")
        self.git("tag", "v1.0.2")
        os.mkdir(os.path.join(self.dir, "docs"))
        self.git("mv", "app", "docs/app")
        self.git("commit", "-qm", "move")
        self.assertEqual(self.tag(), "v1.0.3")

    def test_a_missed_tag_is_made_good_by_the_next_merge(self):
        self.commit("app")
        self.commit("docs/a")
        self.assertEqual(self.tag(), "v1.0.3")

    def test_run_again_gives_the_same_tag(self):
        self.assertEqual(self.tag(), "v1.0.1")

    def test_first_tag_and_missing_list(self):
        self.git("tag", "-d", "v1.0.1")
        self.assertEqual(self.tag(), "v1.0.1")
        self.assertEqual(read_list("/does/not/exist"), [])

    def test_other_tags_do_not_count(self):
        self.git("tag", "v1.0.x")
        self.git("tag", "part-v1.0.9")
        self.commit("docs/a")
        self.assertIsNone(self.tag())

    def test_a_tag_is_never_moved(self):
        api = FakeApi({"GET git/ref/tags/v1.0.1": {"object": {"sha": "other"}}})
        with self.assertRaises(RuntimeError):
            set_tag(api, "v1.0.1", "mine")
        self.assertEqual(api.sent, [])

    def test_a_new_tag_is_created(self):
        api = FakeApi({"GET git/ref/tags/v1.0.2": (404, "")})
        set_tag(api, "v1.0.2", "mine")
        self.assertEqual(api.sent, [("POST", "git/refs", {"ref": "refs/tags/v1.0.2", "sha": "mine"})])
