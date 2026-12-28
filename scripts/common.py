"""Small helpers shared by the scripts: GitHub API, git, version tags, output."""
import base64
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request

TAG = re.compile(r"v1\.0\.([1-9][0-9]*)")


class Api:
    """The GitHub REST API of one repository."""

    def __init__(self, repo=None, token=None):
        self.repo = repo or os.environ["GITHUB_REPOSITORY"]
        self.token = token or os.environ["GH_TOKEN"]
        self.base = os.environ.get("GITHUB_API_URL", "https://api.github.com")

    def call(self, method, path, body=None, allow=()):
        """Return (status, data). A status that is neither 2xx nor in allow raises."""
        request = urllib.request.Request(
            f"{self.base}/repos/{self.repo}{'/' if path else ''}{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        tries = 3 if method == "GET" else 1
        for left in reversed(range(tries)):
            try:
                with urllib.request.urlopen(request, timeout=30) as answer:
                    text = answer.read()
                    return answer.status, json.loads(text) if text else None
            except urllib.error.HTTPError as error:
                text = error.read().decode(errors="replace")
                if error.code in allow:
                    return error.code, text
                if error.code < 500 or not left:
                    raise RuntimeError(f"{method} {path}: {error.code} {text[:300]}") from error
            except OSError:  # no connection, or no answer in time
                if not left:
                    raise
            time.sleep(2)

    def get(self, path):
        return self.call("GET", path)[1]

    def pages(self, path, key=None):
        """All entries of a list, page by page."""
        entries, page = [], 1
        while True:
            data = self.get(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            part = data[key] if key else data
            entries += part
            if len(part) < 100:
                if key and len(entries) < data.get("total_count", 0):
                    raise RuntimeError(f"GET {path}: the list is not complete")
                return entries
            page += 1


def git(*args, cwd="."):
    """Run git. With GH_TOKEN it may fetch file contents that the checkout left out."""
    env = dict(os.environ)
    if token := env.get("GH_TOKEN"):
        server = env.get("GITHUB_SERVER_URL", "https://github.com")
        access = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"http.{server}/.extraheader",
            GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {access}",
        )
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, stdout=subprocess.PIPE, text=True
    ).stdout


def tag_number(tag):
    """The number of a version tag, or None if it isn't one."""
    match = TAG.fullmatch(tag or "")
    return int(match[1]) if match else None


def tag_ref(tag):
    return f"refs/tags/{tag}"


def tag_commit(tag, cwd="."):
    return git("rev-parse", "--verify", f"{tag_ref(tag)}^{{commit}}", cwd=cwd).strip()


def tags_on(commit, cwd="."):
    """The version tags on the line of merges that leads to this commit, oldest first.

    The number of a version tag is the number of commits up to it. Others are ignored.
    """
    if git("rev-parse", "--is-shallow-repository", cwd=cwd).strip() != "false":
        raise RuntimeError("the full history is needed")
    tags = git("tag", "--merged", commit, "--list", "v1.0.*", cwd=cwd).split()
    line = set(git("rev-list", "--first-parent", commit, "--", cwd=cwd).split())
    found, ignored = [], []
    for tag in tags:
        count = git("rev-list", "--count", tag_ref(tag), "--", cwd=cwd).strip()
        fits = tag == f"v1.0.{count}" and tag_commit(tag, cwd) in line
        (found if fits else ignored).append(tag)
    if ignored:
        print(f"Ignored, not the number of commits of a merge on main: {', '.join(ignored)}")
    return sorted(found, key=tag_number)


def event():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as file:
        return json.load(file)


def runs_url():
    return f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/"


def run_url():
    return f"{runs_url()}{os.environ['GITHUB_RUN_ID']}/attempts/{os.environ['GITHUB_RUN_ATTEMPT']}"


def say(text):
    """Write to the log and to the summary page of the run."""
    print(text, flush=True)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as file:
            file.write(text + "\n\n")


def output(**values):
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as file:
            for name, value in values.items():
                file.write(f"{name}={value}\n")
