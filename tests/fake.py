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


class Hub(FakeApi):
    """A stand-in that remembers deployment records, issues and runs."""

    RUNS = f"https://example.invalid/{FakeApi.repo}/actions/runs"

    def __init__(self, *live, broken_status=False):
        super().__init__()
        self.records, self.issues, self.broken_status = [], [], broken_status
        self.run = {"path": ".github/workflows/release.yml", "event": "workflow_dispatch",
                    "head_branch": "main", "head_sha": "main", "repository": {"full_name": self.repo}}
        self.runs = {"1": self.run}
        for tag in live:
            self.record(tag, "success")

    def record(self, tag, *states, url=f"{RUNS}/1", sha=None, creator="github-actions[bot]"):
        """A record; states are its statuses, oldest first."""
        if "success" in states:
            self.retire()
        self.records.append({"id": len(self.records) + 1, "ref": tag, "payload": {"tag": tag},
                             "states": list(states), "url": url,
                             "sha": sha, "creator": {"login": creator}})

    def retire(self):
        """GitHub sets earlier records to inactive when a new one succeeds."""
        for record in self.records:
            if record["states"][-1:] == ["success"]:
                record["states"].append("inactive")

    @staticmethod
    def commit_of(tag):
        found = subprocess.run(["git", "rev-parse", "--verify", "-q", f"refs/tags/{tag}"],
                               check=False, capture_output=True, text=True)
        return found.stdout.strip()

    def live(self):
        return [entry["payload"]["tag"] for entry in self.records if entry["states"][-1:] == ["success"]]

    def open_kinds(self):
        return [issue["body"].split("<!-- ")[-1].split(" ")[0] for issue in self.issues if issue["state"] == "open"]

    def call(self, method, path, body=None, allow=()):
        parts = path.split("?")[0].split("/")
        if parts[:2] == ["actions", "runs"]:
            if parts[2] in self.runs:
                return 200, self.runs[parts[2]]
            if 404 in allow:
                return 404, ""
            raise RuntimeError("no such run")
        if parts[0] == "deployments":
            if len(parts) == 3:
                record = self.records[int(parts[1]) - 1]
                if method == "GET":
                    return 200, [{"id": n, "state": state, "log_url": record["url"], "creator": record["creator"]}
                                 for n, state in enumerate(record["states"])]
                if self.broken_status:
                    raise RuntimeError("no status")
                self.retire()
                record["states"].append(body["state"])
                record["url"] = body["log_url"]
                return 201, {}
            if method == "GET":
                return 200, [{**{name: entry[name] for name in ("id", "ref", "payload", "creator")},
                              "sha": entry["sha"] or self.commit_of(entry["payload"]["tag"])} for entry in self.records]
            self.record(body["ref"], sha=body["ref"])
            self.records[-1]["payload"] = body.get("payload", {"tag": body["ref"]})
            return 201, {"id": len(self.records)}
        if parts[0] == "issues":
            if method == "GET":
                return 200, [issue for issue in self.issues if issue["state"] == "open"]
            if len(parts) == 1:
                self.issues.append({"number": len(self.issues) + 1, "state": "open", "body": body["body"],
                                    "user": {"login": "github-actions[bot]"}})
            elif method == "PATCH":
                self.issues[int(parts[1]) - 1].update(body)
            return 201, {}
        return super().call(method, path, body, allow)
