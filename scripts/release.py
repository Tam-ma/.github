"""The shared steps around a release: may it start, how did it end, is main live.

What went live is recorded as a GitHub deployment of the released commit, with the
tag in its payload. A record counts if it is for the commit of its tag, was written
by GitHub Actions, and its success points to a run of the release workflow on main.
The newest record says what is live.
"""
import json
import os
import re
import subprocess
import sys
import time

from common import Api, git, output, run_url, say, tag_commit, tag_number, tag_ref, tags_on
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


class Records:
    """The records of one name, newest first. workflow: file name of the release workflow."""

    def __init__(self, api, name, workflow):
        self.api, self.name, self.workflow = api, name, workflow
        self.known_statuses, self.known_runs = {}, {}
        found = api.pages(f"deployments?task={TASK}&environment={name}")
        self.all = sorted((entry for entry in found if self.tag(entry)), key=lambda entry: entry["id"], reverse=True)

    @staticmethod
    def tag(record):
        payload = record.get("payload")
        tag = payload.get("tag") if isinstance(payload, dict) else None
        return tag if isinstance(tag, str) and tag_number(tag) else None

    def statuses(self, record):
        """All statuses of a record, newest first."""
        if record["id"] not in self.known_statuses:
            found = self.api.pages(f"deployments/{record['id']}/statuses")
            self.known_statuses[record["id"]] = sorted(found, key=lambda status: status["id"], reverse=True)
        return self.known_statuses[record["id"]]

    def release_run(self, url):
        """Does this address belong to a run of the release workflow on main?"""
        if url not in self.known_runs:
            self.known_runs[url] = self.look_up(url)
        return self.known_runs[url]

    def look_up(self, url):
        address = f"{os.environ['GITHUB_SERVER_URL']}/{self.api.repo}/actions/runs/"
        match = re.fullmatch(re.escape(address) + "([0-9]+)", url or "")
        if not match:
            return False
        status, run = self.api.call("GET", f"actions/runs/{match[1]}", allow=(404,))
        return (
            status == 200
            and run["repository"]["full_name"] == self.api.repo
            and run["path"].split("@")[0] == f".github/workflows/{self.workflow}"
            and run["event"] in ("push", "workflow_dispatch")
            and run["head_branch"] == "main"
            and on_main(run["head_sha"])
        )

    def valid(self, record):
        """Written by GitHub Actions, for the commit of its tag? The live check reports a tag that is gone."""
        tag = self.tag(record)
        if written_by(record) != WRITER:
            return False
        return not git("tag", "--list", tag).strip() or record["sha"] == tag_commit(tag)

    def counts(self, record, status):
        return (
            status["state"] == "success"
            and written_by(status) == WRITER
            and self.valid(record)
            and self.release_run(status.get("log_url"))
        )

    def released(self, record):
        return any(self.counts(record, status) for status in self.statuses(record))

    def live(self):
        """The tag that is live, or None."""
        for record in self.all:
            newest = self.statuses(record)[:1]
            if newest and self.counts(record, newest[0]):
                return self.tag(record)
        return None

    def was_live(self, tag):
        return any(self.tag(record) == tag and self.released(record) for record in self.all)

    def unconfirmed(self):
        """The tag of the newest record, if that record doesn't count."""
        newest = self.all[0] if self.all else None
        return self.tag(newest) if newest and not self.released(newest) else None

    def add(self, tag, commit):
        """Record that this tag is live. Complete an unfinished record of the same tag."""
        record = self.all[0] if self.all else None
        if not record or self.tag(record) != tag or self.statuses(record) or not self.valid(record):
            _, record = self.api.call("POST", "deployments", {
                "ref": commit,
                "task": TASK,
                "environment": self.name,
                "auto_merge": False,
                "required_contexts": [],
                "payload": {"tag": tag},
                "description": f"{tag} was released",
            })
        self.api.call("POST", f"deployments/{record['id']}/statuses", {
            "state": "success", "log_url": run_url(), "description": f"{tag} was released",
        })


def may_start(tag, going_back, tags, records):
    """Return (proceed, reason). A request that makes no sense raises."""
    if tag not in tags:
        raise RuntimeError("this is not a version tag on main")
    if going_back:
        # Also to the version that is recorded as live: after a release that
        # failed halfway, that is the way back.
        if not records.was_live(tag):
            raise RuntimeError(f"there is no record that {tag} was live, so there is no going back to it")
        return True, f"going back to {tag}"
    if tag != tags[-1]:
        return False, f"{tags[-1]} is newer than {tag}: nothing to do"
    if tag == records.live() and not records.unconfirmed():
        return False, f"{tag} is already live: nothing to do"
    return True, f"{tag} is the newest"


def outcome(jobs, needs):
    """Return (state, reason); state is good, bad, or none when there was nothing to do."""
    results = {name: job.get("result") for name, job in needs.items()}
    if results.pop(START, None) != "success":
        return "bad", f"the job {START!r} did not succeed"
    if not jobs or START in jobs:
        return "bad", f"the list of expected jobs must name the release jobs, without {START!r}"
    proceed = needs[START]["outputs"].get("proceed") == "true"
    wanted = "success" if proceed else "skipped"
    wrong = [f"{name}: missing" for name in jobs if name not in results]
    wrong += [f"{name}: not in the list" for name in results if name not in jobs]
    wrong += [f"{name}: {result}" for name, result in results.items() if name in jobs and result != wanted]
    if wrong:
        return "bad", "; ".join(wrong)
    return ("good", "every job succeeded") if proceed else ("none", "nothing to do")


def may_record(tag, commit, going_back, tags, live):
    """Return the reason why this tag must not be recorded as live, or None."""
    if tag not in tags:
        return "it is not a version tag on main"
    if tag_commit(tag) != commit:
        return "the tag is not on the commit that was released"
    if not going_back and live and tag_number(live) > tag_number(tag):
        return f"the newer {live} went live meanwhile"
    return None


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
    live, newest = records.live(), tags[-1] if tags else None
    if unconfirmed := records.unconfirmed():
        return "different", (f"what is live can't be confirmed: the newest record, for {unconfirmed}, "
                             "has no success from a release run. Re-run all jobs of its release")
    if live and live not in tags:
        return "different", f"{live} is recorded as live, but main has no such version tag"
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
    records = Records(api, env["LIVE_NAME"], own_workflow(env))
    proceed, reason = may_start(tag, going_back, tags_on("HEAD"), records)
    output(
        proceed=str(proceed).lower(), commit=tag_commit(tag), live=records.live() or "",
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
    if state == "good":
        tags, records = tags_on("HEAD"), Records(api, env["LIVE_NAME"], own_workflow(env))
        if refusal := may_record(tag, given.get("commit"), going_back, tags, records.live()):
            state, reason = "bad", refusal
        else:
            try:
                records.add(tag, given["commit"])
            except (RuntimeError, OSError) as error:
                print(error)
                state, reason = "bad", "it was released, but the record is incomplete (re-run all jobs)"
    if state == "good" and not going_back and tag == tags[-1]:
        report_good(api, FAILED, f"{tag} was released: {link}")
    elif state == "bad":
        report_bad(api, FAILED, "A release failed",
                   f"The release {tag} did not finish: {reason}. {link}", repeat=True)
    say({"good": f"{tag} was released", "bad": f"{tag} failed: {reason}", "none": f"{tag}: {reason}"}[state])
    return state != "bad"


def check(api, env):
    state, reason = compare(
        tags_on("HEAD"), Records(api, env["LIVE_NAME"], env["RELEASE_WORKFLOW"]), env["NOT_LIVE"], int(env["GRACE_MINUTES"]) * 60)
    if state == "same":
        report_good(api, NOT_LIVE, f"{reason}: {run_url()}")
    elif state == "different":
        report_bad(api, NOT_LIVE, "main is not live", f"{reason}: {run_url()}", repeat=False)
    say(f"{state}: {reason}")
    return state != "different"


if __name__ == "__main__":
    step = {"start": start, "finish": finish, "check": check}[sys.argv[1]]
    sys.exit(0 if step(Api(), os.environ) else 1)
