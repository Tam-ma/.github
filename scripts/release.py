"""The shared steps around a release: may it start, how did it end, is main live.

A release is recorded as a GitHub deployment of the released commit, with the tag and
the number of the run in its payload: in_progress before anything changes, success or
failure at the end. A record counts if it is for the commit of its tag, was written by
GitHub Actions, and its success points to the same run, one of the release workflow on main.
The newest record alone says what is live.
"""
import calendar
import json
import os
import re
import subprocess
import sys
import time

from common import Api, git, output, run_url, runs_url, say, tag_commit, tag_number, tag_ref, tags_on
from issues import FAILED, NOT_LIVE, report_bad, report_good
from live_files import live_changes

TASK = "release"
START = "start"
WRITER = "github-actions[bot]"
MAIN = "refs/heads/main"


def on_main(commit):
    """Is this commit part of the checked-out main?"""
    found = subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, "HEAD"], check=False, stderr=subprocess.DEVNULL)
    return found.returncode == 0


def written_by(entry):
    return (entry.get("creator") or {}).get("login")


def run_number(url):
    """The number of the run with this address, as text, or None."""
    match = re.fullmatch(re.escape(runs_url()) + "([0-9]+)(?:/attempts/[0-9]+)?", url or "")
    return match[1] if match else None


class Records:
    """The newest records of one name. workflow: file name of the release workflow."""

    HISTORY = 100  # so many records are looked at in all,
    OF_ONE_TAG = 10  # and so many of them to find out if a tag was live before

    def __init__(self, api, name, workflow, tags):
        self.api, self.name, self.workflow, self.tags = api, name, workflow, tags
        found = api.get(f"deployments?task={TASK}&environment={name}&per_page={self.HISTORY}")
        self.all = sorted(found, key=lambda entry: entry["id"], reverse=True)

    @staticmethod
    def payload(record, key):
        payload = record.get("payload")
        return payload.get(key) if isinstance(payload, dict) else None

    def statuses(self, record):
        """The statuses of a record, newest first."""
        found = self.api.get(f"deployments/{record['id']}/statuses?per_page=100")
        return sorted(found, key=lambda status: status["id"], reverse=True)

    def release_run(self, url):
        """Does this address belong to a run of the release workflow on main?"""
        number = run_number(url)
        status, run = self.api.call("GET", f"actions/runs/{number}", allow=(404,)) if number else (404, None)
        return (
            status == 200
            and run["repository"]["full_name"] == self.api.repo
            and run["path"].split("@")[0] == f".github/workflows/{self.workflow}"
            and run["event"] in ("push", "workflow_dispatch")
            and run["head_branch"] == "main"
            and on_main(run["head_sha"])
        )

    def valid(self, record):
        """Written by GitHub Actions, for the commit of its tag, and that is a version tag on main?"""
        tag = self.payload(record, "tag")
        return written_by(record) == WRITER and tag in self.tags and record["sha"] == tag_commit(tag)

    def counts(self, record, status):
        """Is this a success, written by the run that the record is of?"""
        return (
            status["state"] == "success"
            and written_by(status) == WRITER
            and self.payload(record, "run") == run_number(status["log_url"])
            and self.release_run(status["log_url"])
        )

    def newest(self):
        """Return (state, tag, since) of the newest record: nothing, running, live or unconfirmed."""
        if not self.all:
            return "nothing", None, None
        record = self.all[0]
        tag, last = self.payload(record, "tag"), next(iter(self.statuses(record)), None)
        tag = tag if tag in self.tags else None
        since = calendar.timegm(time.strptime((last or record)["created_at"], "%Y-%m-%dT%H:%M:%SZ"))
        if self.valid(record):
            if not last or last["state"] == "in_progress":
                return "running", tag, since
            if self.counts(record, last):
                return "live", tag, since
        return "unconfirmed", tag, since

    def was_live(self, tag):
        """Does one of the last records of this tag have a success that counts?"""
        same = [entry for entry in self.all if self.payload(entry, "tag") == tag]
        for record in filter(self.valid, same[:self.OF_ONE_TAG]):
            good = next((status for status in self.statuses(record) if status["state"] == "success"), None)
            if good and self.counts(record, good):
                return True
        return False

    def own(self):
        """The newest record of this run, unless it already had a success."""
        for record in self.all:
            if self.payload(record, "run") == os.environ["GITHUB_RUN_ID"] and written_by(record) == WRITER:
                done = any(status["state"] == "success" for status in self.statuses(record))
                return None if done else record
        return None

    def begin(self, tag, commit):
        """Record that this release starts. A re-run goes on with its own record."""
        record = self.own()
        if not record or record != self.all[0] or self.payload(record, "tag") != tag or not self.valid(record):
            _, record = self.api.call("POST", "deployments", {
                "ref": commit,
                "task": TASK,
                "environment": self.name,
                "auto_merge": False,
                "required_contexts": [],
                "payload": {"tag": tag, "run": os.environ["GITHUB_RUN_ID"]},
                "description": f"Release {tag}",
            })
        self.write(record, "in_progress")

    def write(self, record, state):
        self.api.call("POST", f"deployments/{record['id']}/statuses", {"state": state, "log_url": run_url()})


def may_start(tag, going_back, tags, records):
    """Return (proceed, reason, the tag that is live). A request that makes no sense raises."""
    if tag not in tags:
        raise RuntimeError("this is not a version tag on main")
    state, live, _ = records.newest()
    live = live if state == "live" else None
    if going_back:
        # Also to the version that is recorded as live: after a release that
        # failed halfway, that is the way back.
        if not records.was_live(tag):
            raise RuntimeError(f"the last records don't show that {tag} was live: no record, no going back")
        return True, f"going back to {tag}", live
    if tag != tags[-1]:
        return False, f"{tags[-1]} is newer than {tag}: nothing to do", live
    if tag == live:
        return False, f"{tag} is already live: nothing to do", live
    return True, f"{tag} is the newest", live


def outcome(jobs, needs):
    """Return (state, reason); state is good, bad, or none when there was nothing to do."""
    results = {name: job.get("result") for name, job in needs.items()}
    if results.pop(START, None) != "success":
        return "bad", f"the job {START!r} did not succeed"
    if not jobs or START in jobs:
        return "bad", f"the list of expected jobs must name the release jobs, without {START!r}"
    answer = (needs[START].get("outputs") or {}).get("proceed")
    if answer not in ("true", "false"):
        return "bad", f"the job {START!r} gave no answer"
    proceed = answer == "true"
    wanted = "success" if proceed else "skipped"
    wrong = [f"{name}: missing" for name in jobs if name not in results]
    wrong += [f"{name}: not in the list" for name in results if name not in jobs]
    wrong += [f"{name}: {result}" for name, result in results.items() if name in jobs and result != wanted]
    if wrong:
        return "bad", "; ".join(wrong)
    return ("good", "every job succeeded") if proceed else ("none", "nothing to do")


def end(records, record, state, tag, commit):
    """Write the end of a release into its record. Return the reason if it is not live after all, or None."""
    refusal = None
    if state == "good":
        if not record or record != records.all[0] or records.payload(record, "tag") != tag:
            refusal = "the newest record is not the one of this release"
        elif not records.valid(record) or record["sha"] != commit:
            refusal = "the tag is not on the commit that was released"
    if record:
        records.write(record, "success" if state == "good" and not refusal else "failure")
    return refusal


def landed(commit):
    return int(git("show", "-s", "--format=%ct", commit))


def changed_live(commit, list_path):
    """Did this commit on main change something live?"""
    parents = git("rev-parse", f"{commit}^@").split()
    return not parents or bool(live_changes(parents[0], commit, list_path))


def waiting_since(live, list_path):
    """Since when something on main waits for its release. Later merges don't restart the wait."""
    commits = git("rev-list", "--first-parent", "HEAD").split()
    if not live:  # before the first release: the newest commit that changed something live
        return landed(next(commit for commit in commits if changed_live(commit, list_path)))
    if live_changes(tag_ref(live), "HEAD", list_path):  # since main has differed from what is live
        since = commits[0]
        for commit in commits:
            if not live_changes(tag_ref(live), commit, list_path):
                break
            since = commit
        return landed(since)
    # The files are the same, but a newer tag was not released: the first live change after the live tag.
    later = git("rev-list", "--first-parent", "--reverse", f"{tag_ref(live)}..HEAD").split()
    return landed(next((commit for commit in later if changed_live(commit, list_path)), tag_ref(live)))


def compare(tags, records, list_path, grace):
    """Return (state, reason); state is same, waiting or different."""
    state, live, since = records.newest()
    if state == "running" and time.time() - since < grace:
        return "waiting", f"the release of {live} is running"
    if state in ("running", "unconfirmed"):
        why = "did not finish" if state == "running" else "has no confirmed success"
        return "different", (f"what is live can't be confirmed: the newest release ({live or 'no version tag on main'}) {why}. "
                             "Release the newest tag, or go back")
    newest = tags[-1] if tags else None
    if live and live == newest and not live_changes(tag_ref(live), "HEAD", list_path):
        return "same", f"main is live with {live}"
    if time.time() - waiting_since(live, list_path) < grace:
        return "waiting", "a change is still on its way"
    if live and live == newest:
        return "different", f"{live} is live, but main has newer live changes without a tag"
    return "different", f"live is {live or 'nothing'}, the newest tag is {newest or 'missing'}"


def own_workflow(env):
    """The file name of the workflow this run belongs to."""
    return env["GITHUB_WORKFLOW_REF"].split("@")[0].rsplit("/", 1)[1]


def start(api, env):
    if env["GITHUB_REF"] != MAIN:
        raise RuntimeError("start the release workflow on main")
    tag, going_back = env["TAG"], env["GOING_BACK"] == "true"
    tags = tags_on("HEAD")
    records = Records(api, env["LIVE_NAME"], own_workflow(env), tags)
    proceed, reason, live = may_start(tag, going_back, tags, records)
    commit = tag_commit(tag)
    if proceed:
        records.begin(tag, commit)
    output(
        proceed=str(proceed).lower(), commit=commit, live=live or "",
        attempt=env["GITHUB_RUN_ATTEMPT"], going_back=str(going_back).lower(),
    )
    say(reason)
    return True


def finish(api, env):
    """Record or report how the release ended. A bad end is red here too."""
    tag, link = env["TAG"], run_url()
    if tag_number(tag) is None:
        tag = "(no valid tag)"
    needs = json.loads(env["NEEDS"])
    first = needs.get(START, {})
    given = first.get("outputs") or {}
    going_back = given.get("going_back") == "true"
    if first.get("result") == "success" and given.get("attempt") != env["GITHUB_RUN_ATTEMPT"]:
        say("Only a part of this run was started again. Nothing was recorded. Re-run all jobs.")
        return False
    state, reason = outcome(env["JOBS"].split(), needs)
    if state != "none":
        try:
            tags = tags_on("HEAD")
            records = Records(api, env["LIVE_NAME"], own_workflow(env), tags)
            if refusal := end(records, records.own(), state, tag, given.get("commit")):
                state, reason = "bad", refusal
        except Exception as error:  # whatever it is, the record then stays unfinished
            print(f"{type(error).__name__}: {error}")
            state, reason = "bad", f"{reason}, but the end could not be recorded (re-run all jobs)"
    live = state == "good" or state == "none" and given.get("live") == tag
    if live and not going_back and tags_on("HEAD")[-1:] == [tag]:
        report_good(api, FAILED, f"{tag} is live: {link}")
    elif state == "bad":
        report_bad(api, FAILED, "A release failed",
                   f"The release {tag} did not finish: {reason}. {link}", repeat=True)
    say({"good": f"{tag} was released", "bad": f"{tag} failed: {reason}", "none": f"{tag}: {reason}"}[state])
    return state != "bad"


def check(api, env):
    tags = tags_on("HEAD")
    records = Records(api, env["LIVE_NAME"], env["RELEASE_WORKFLOW"], tags)
    state, reason = compare(tags, records, env["NOT_LIVE"], int(env["GRACE_MINUTES"]) * 60)
    if state == "same":
        report_good(api, NOT_LIVE, f"{reason}: {run_url()}")
    elif state == "different":
        report_bad(api, NOT_LIVE, "main is not live", f"{reason}: {run_url()}", repeat=False)
    say(f"{state}: {reason}")
    return state != "different"


if __name__ == "__main__":
    step = {"start": start, "finish": finish, "check": check}[sys.argv[1]]
    sys.exit(0 if step(Api(), os.environ) else 1)
