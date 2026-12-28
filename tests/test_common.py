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
