"""The judging workflow. It runs from this repository and only reads.

On a pull request: does it contain the newest main? In the queue: is the queue commit
the checked pull request on an unchanged main, and did every expected job of the checks
workflow succeed for exactly this commit? The expected jobs are in a settings file on main.
"""
import base64
import json
import os
import re
import sys
import time

from checks_change import code_names, sentence
from common import Api, event, output, say
from live_files import pattern
from newest_main import MOVED, contains, judge_group, main_tip, tree

CHECKS = ".github/workflows/checks.yml"
SETTINGS = ".github/judge.json"
CHANGED = "this pull request changes the checks themselves"

PAUSE = 30  # seconds between two looks
LIMIT = 55 * 60  # the longest wait for the checks workflow
NO_RUN = 5 * 60  # the longest wait for its run to appear
ERRORS = 3  # so many looks in a row may fail


def read_files(api, commit):
    """{path: (type, sha) or None} of the judged files in this commit."""
    found = {}
    for folder in (".github", ".github/workflows"):
        status, entries = api.call("GET", f"contents/{folder}?ref={commit}", allow=(404,))
        if status == 200 and isinstance(entries, list):
            found.update({entry["path"]: (entry["type"], entry["sha"]) for entry in entries})
    return {path: found.get(path) for path in (CHECKS, SETTINGS)}


def text_of(api, entry):
    """The text of a file, or None if there is no file."""
    if not entry or entry[0] != "file":
        return None
    return base64.b64decode(api.get(f"git/blobs/{entry[1]}")["content"]).decode()


def names(value):
    return isinstance(value, list) and all(isinstance(name, str) and name.strip() for name in value)


def read_settings(text):
    """Return the settings as a dictionary. Raises if there are none or they can't be used."""
    if text is None:
        raise RuntimeError(f"there is no {SETTINGS} on main")
    try:
        found = json.loads(text)
    except ValueError as error:
        raise RuntimeError(f"{SETTINGS} on main can't be read: {error}") from error
    if not isinstance(found, dict) or not set(found) <= {"jobs", "show", "approval"}:
        raise RuntimeError(f"{SETTINGS} on main may only have jobs, show and approval")
    jobs, approval = found.get("jobs"), found.get("approval")
    if not names(jobs) or not jobs or len(set(jobs)) != len(jobs):
        raise RuntimeError(f"{SETTINGS} on main must list at least one job, and each one once")
    if not names(found.get("show", [])):
        raise RuntimeError(f"{SETTINGS} on main: show is a list of paths")
    if approval is not None and not (
        isinstance(approval, dict) and set(approval) == {"environment", "by"}
        and isinstance(approval["environment"], str) and re.fullmatch("[A-Za-z0-9_-]{1,100}", approval["environment"])
        and approval["by"] and names(approval["by"])
    ):
        raise RuntimeError(f"{SETTINGS} on main: approval has the name of an environment and a list by")
    return found


def refusal(approval, is_approved):
    """The one place that decides about a change of the judged files: the reason against it, or None."""
    if not approval:
        return CHANGED
    if is_approved():
        return None
    return f"{CHANGED}, and this commit has no approval"


def approved(api, head, approval):
    """Was this very commit approved in a run of this same workflow, and never rejected?"""
    own = api.get(f"actions/runs/{os.environ['GITHUB_RUN_ID']}")
    reviews = []
    for run in api.pages(f"actions/runs?event=pull_request&head_sha={head}", key="workflow_runs"):
        if (
            run["workflow_id"] == own["workflow_id"]
            and run["path"].split("@")[0] == own["path"].split("@")[0]
            and run["event"] == "pull_request"
            and run["head_sha"] == head
            and run["repository"]["full_name"] == api.repo
        ):
            reviews += api.get(f"actions/runs/{run['id']}/approvals")
    reviews = [
        review for review in reviews
        if approval["environment"] in [environment["name"] for environment in review["environments"]]
    ]
    allowed = {login.casefold() for login in approval["by"]}
    return all(review["state"] != "rejected" for review in reviews) and any(
        review["state"] == "approved" and ((review["user"] or {}).get("login") or "").casefold() in allowed
        for review in reviews
    )


def show_also_changed(api, base, head, patterns):
    """Name the changed files that the settings want to be shown. Never changes the verdict."""
    try:
        files = api.get(f"compare/{base}...{head}?per_page=1")["files"]
        wanted = [pattern(line) for line in patterns]
        paths = {path for file in files for path in (file["filename"], file.get("previous_filename")) if path}
        found = sorted(path for path in paths if any(line.fullmatch(path) for line in wanted))
        if patterns:
            say(f"For information, also changed: {code_names(found) if found else 'nothing of what is shown here'}"
                + (" (only the first 300 changed files were looked at)" if len(files) >= 300 else ""))
    except Exception as error:
        print(f"The list of other changes could not be made: {error}")


def checks_runs(api, commit, branch):
    """The runs of the checks workflow for exactly this queue commit and queue branch."""
    return [
        run for run in api.pages(f"actions/runs?event=merge_group&head_sha={commit}", key="workflow_runs")
        if run["path"].split("@")[0] == CHECKS
        and run["event"] == "merge_group"
        and run["head_sha"] == commit
        and run["head_branch"] == branch
        and run["repository"]["full_name"] == api.repo
    ]


def problems(expected, jobs):
    """What is wrong with the expected jobs. Each must be there exactly once and have succeeded."""
    found = []
    for name in expected:
        results = [job["conclusion"] or job["status"] for job in jobs if job["name"] == name]
        if len(results) != 1:
            found.append(f"{name}: " + (f"there {len(results)} times" if results else "missing"))
        elif results != ["success"]:
            found.append(f"{name}: {results[0]}")
    return found


def look(api, commit, branch, expected):
    """Return (state, reason); state is good, bad, running, or none without a run."""
    runs = checks_runs(api, commit, branch)
    if not runs:
        return "none", f"there is no run of {CHECKS} for this commit"
    if len(runs) > 1:
        return "bad", f"there are {len(runs)} runs of {CHECKS} for this commit"
    run = runs[0]
    if run["status"] != "completed":  # until then another job may still appear
        return "running", f"{CHECKS} is still running"
    jobs = api.pages(f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs", key="jobs")
    wrong = problems(expected, jobs)
    return ("bad", "; ".join(wrong)) if wrong else ("good", "every expected job succeeded")


def wait(api, commit, branch, base, expected):
    """Look until there is an answer. Main is read again after each look, so also right before green."""
    begin, errors = time.monotonic(), 0
    while True:
        try:
            state, reason = look(api, commit, branch, expected)
            if main_tip(api) != base:
                return False, MOVED
            errors = 0
        except Exception as error:
            errors += 1
            if errors == ERRORS:
                raise
            state, reason = "running", f"no answer from GitHub: {error}"
        passed = time.monotonic() - begin
        if state in ("good", "bad") or state == "none" and passed >= NO_RUN:
            return state == "good", reason
        if passed + PAUSE > LIMIT:
            return False, f"no result after {LIMIT // 60} minutes: {reason}"
        time.sleep(PAUSE)


def judge_pull_request(api, data):
    number, head = data["pull_request"]["number"], data["pull_request"]["head"]["sha"]
    main = main_tip(api)
    if not contains(api, head, main):
        return False, MOVED
    before, after = read_files(api, main), read_files(api, head)
    settings = read_settings(text_of(api, before[SETTINGS]))
    show_also_changed(api, main, head, settings.get("show", []))
    reason = f"contains main at {main[:7]}"
    if before != after:
        texts = [[text_of(api, files[path]) for path in (CHECKS, SETTINGS)] for files in (before, after)]
        link = f"{os.environ['GITHUB_SERVER_URL']}/{api.repo}/compare/{main}...{head}"
        say(sentence(*texts, link, (CHECKS, SETTINGS)))
        approval = settings.get("approval")
        against = refusal(approval, lambda: approved(api, head, approval))
        if against and not approval:
            return False, against
        if against:
            output(environment=approval["environment"])
            reason += f". Before pull request {number} enters the queue, this commit needs an approval"
    if main_tip(api) != main:
        return False, MOVED
    return True, reason


def judge_queue_commit(api, data):
    group = data["merge_group"]
    ok, reason = judge_group(api, data)
    if not ok:
        return False, reason
    base, commit, branch = group["base_sha"], group["head_sha"], group["head_ref"].removeprefix("refs/heads/")
    before, after = read_files(api, base), read_files(api, commit)
    settings = read_settings(text_of(api, before[SETTINGS]))
    show_also_changed(api, base, commit, settings.get("show", []))
    if before != after:
        approval = settings.get("approval")

        def is_approved():
            number = re.search("/pr-([0-9]+)-", branch)[1]
            head = api.get(f"pulls/{number}")["head"]["sha"]
            return tree(api, head) == tree(api, commit) and approved(api, head, approval)

        if against := refusal(approval, is_approved):
            return False, against
    return wait(api, commit, branch, base, settings["jobs"])


def confirm(api, data):
    """After the click: is the approval there?"""
    settings = read_settings(text_of(api, read_files(api, main_tip(api))[SETTINGS]))
    approval, head = settings.get("approval"), data["pull_request"]["head"]["sha"]
    if approval and approved(api, head, approval):
        return True, f"commit {head[:7]} is approved"
    return False, "this commit has no approval"


def run(step):
    try:
        api, name, data = Api(), os.environ["GITHUB_EVENT_NAME"], event()
        steps = {("judge", "pull_request"): judge_pull_request, ("judge", "merge_group"): judge_queue_commit,
                 ("confirm", "pull_request"): confirm}
        if (step, name) not in steps:
            raise RuntimeError(f"unexpected event {name}")
        ok, reason = steps[step, name](api, data)
    except Exception as error:
        ok, reason = False, f"{type(error).__name__}: {error}"
    reason = " ".join(reason.split())
    say(f"{'Green' if ok else 'Red'}: {reason}")
    return ok


if __name__ == "__main__":
    sys.exit(0 if run(sys.argv[1]) else 1)
