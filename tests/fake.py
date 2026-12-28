"""A stand-in for the GitHub API and a throwaway git repository."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from common import Api


class FakeApi:
    """Answers from a table {"METHOD path": data or (status, data) or function}.

    Remembers commit statuses, except where the table has its own answer.
    """

    repo = "someone/something"

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.sent, self.statuses = [], {}

    def states(self, commit):
        """{name: state} as GitHub shows them for this commit."""
        return {name: status["state"] for name, status in self.statuses.get(commit, {}).items()}

    def call(self, method, path, body=None, allow=()):
        path = path.split("?")[0]
        if method != "GET":
            self.sent.append((method, path, body))
        parts = path.split("/")
        if f"{method} {path}" not in self.answers:
            if method == "POST" and parts[0] == "statuses":
                self.statuses.setdefault(parts[1], {})[body["context"]] = body
                return 201, body
            if method == "GET" and parts[0] == "commits" and parts[2:] == ["status"]:
                return 200, {"statuses": list(self.statuses.get(parts[1], {}).values())}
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
        self.reads = 0
        self.records, self.issues, self.broken_status = [], [], broken_status
        self.run = {"path": ".github/workflows/release.yml", "event": "workflow_dispatch",
                    "head_branch": "main", "head_sha": "main", "repository": {"full_name": self.repo}}
        self.runs = {"1": self.run, "100": self.run}
        for tag in live:
            self.record(tag, "success")

    def record(self, tag, *states, url=f"{RUNS}/100", sha=None, creator="github-actions[bot]", age=0, **payload):
        """A record; states are its statuses, oldest first, all written age seconds ago."""
        run = (url or "").split("/runs/")[-1].split("/")[0]
        if "success" in states:
            self.retire()
        self.records.append({"id": len(self.records) + 1, "ref": tag, "payload": {"tag": tag, "run": run, **payload},
                             "when": self.time(age),
                             "states": list(states), "url": url,
                             "sha": sha, "creator": {"login": creator}})

    @staticmethod
    def time(age=0):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age))

    def begin(self, tag, run="1", **more):
        """The record that the first job of a release writes."""
        self.record(tag, "in_progress", url=f"{self.RUNS}/{run}/attempts/1", **more)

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

    def pages(self, path, key=None):
        return Api.pages(self, path, key)

    def call(self, method, path, body=None, allow=()):
        self.reads += method == "GET"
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
                    return 200, [{"id": n, "state": state, "log_url": record["url"], "creator": record["creator"],
                                  "created_at": record["when"]}
                                 for n, state in enumerate(record["states"])]
                if self.broken_status:
                    raise RuntimeError("no status")
                if body["state"] == "success":
                    self.retire()
                record["states"].append(body["state"])
                record["when"] = self.time()
                record["url"] = body["log_url"]
                return 201, {}
            if method == "GET":
                query = dict(part.split("=") for part in path.split("?")[1].split("&"))
                size, page = int(query.get("per_page", 30)), int(query.get("page", 1))
                return 200, [{**{name: entry[name] for name in ("id", "ref", "payload", "creator")},
                              "created_at": entry["when"],
                              "sha": entry["sha"] or self.commit_of((entry["payload"] or {}).get("tag"))}
                             for entry in self.records[::-1][size * (page - 1):size * page]]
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
