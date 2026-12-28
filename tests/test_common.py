import os
import unittest
from unittest import mock

import fake  # noqa: F401  (sets the path)
from common import Api, git


class Git(unittest.TestCase):
    def test_git_gets_its_access_from_the_step(self):
        env = {"GH_TOKEN": "made-up", "GITHUB_SERVER_URL": "https://example.invalid"}
        with mock.patch.dict(os.environ, env):
            found = git("config", "--get-urlmatch", "http.extraheader", "https://example.invalid/x/y")
        self.assertEqual(found.strip(), "AUTHORIZATION: basic eC1hY2Nlc3MtdG9rZW46bWFkZS11cA==")


class Calls(unittest.TestCase):
    def test_reading_is_tried_again_and_writing_is_not(self):
        for method, times in (("GET", 3), ("POST", 1)):
            with mock.patch("urllib.request.urlopen", side_effect=TimeoutError) as asked, mock.patch("time.sleep"):
                with self.assertRaises(TimeoutError):
                    Api("someone/something", "made-up").call(method, "x")
            self.assertEqual(asked.call_count, times, method)

    def test_a_list_has_as_many_entries_as_it_says(self):
        def read(total, *pages):
            api = Api("someone/something", "made-up")
            answers = [{"total_count": total, "jobs": [{"id": n} for n in range(count)]} for count in pages]
            with mock.patch.object(api, "get", side_effect=answers):
                return len(api.pages("x", key="jobs"))

        self.assertEqual(read(0, 0), 0)
        self.assertEqual(read(101, 100, 1), 101)
        for total, pages in ((2, [1]), (101, [100, 0]), (1, [0])):
            with self.assertRaisesRegex(RuntimeError, "not complete", msg=total):
                read(total, *pages)
