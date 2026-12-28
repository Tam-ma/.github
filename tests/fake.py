"""A stand-in for the GitHub API and a throwaway git repository."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))


class FakeApi:
    """Answers from a table {"METHOD path": data or (status, data) or function}."""

    repo = "someone/something"

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.sent = []

    def call(self, method, path, body=None, allow=()):
        path = path.split("?")[0]
        if method != "GET":
            self.sent.append((method, path, body))
        answer = self.answers.get(f"{method} {path}", None if method != "GET" else KeyError)
        if answer is KeyError:
            raise AssertionError(f"unexpected {method} {path}")
        if callable(answer):
            answer = answer()
        status, data = answer if isinstance(answer, tuple) else (200, answer)
        if status >= 300 and status not in allow:
            raise RuntimeError(f"{path}: {status}")
        return status, data

    def get(self, path):
        return self.call("GET", path)[1]

    def pages(self, path, key=None):
        data = self.get(path)
        return data[key] if key else data


class GitCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        self.git("init", "-q", "-b", "main")

    def git(self, *args, **env):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
            cwd=self.dir, check=True, capture_output=True, text=True, env={**os.environ, **env},
        ).stdout.strip()

    def commit(self, name, text="x", when=None):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)
        self.git("add", "-A")
        dates = {"GIT_COMMITTER_DATE": f"@{when} +0000"} if when else {}
        self.git("commit", "-qm", f"change {name}", **dates)
        return self.git("rev-parse", "HEAD")
