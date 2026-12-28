import os
import unittest
from unittest import mock

import fake  # noqa: F401  (sets the path)
from common import git


class Git(unittest.TestCase):
    def test_git_gets_its_access_from_the_step(self):
        env = {"GH_TOKEN": "made-up", "GITHUB_SERVER_URL": "https://example.invalid"}
        with mock.patch.dict(os.environ, env):
            found = git("config", "--get-urlmatch", "http.extraheader", "https://example.invalid/x/y")
        self.assertEqual(found.strip(), "AUTHORIZATION: basic eC1hY2Nlc3MtdG9rZW46bWFkZS11cA==")
