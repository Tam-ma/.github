"""The shared steps around a release: may it start, how did it end, is main live.

What went live is recorded as a GitHub deployment with the tag as its ref. The
newest record whose latest status is "success" says what is live. A record
without any success is incomplete and doesn't count.
"""
import json
import os
import sys
import time

from common import Api, git, output, run_url, say, tag_number, tags_on
from issues import FAILED, NOT_LIVE, report_bad, report_good
from live_files import live_changes

TASK = "release"
START = "start"


class Records:
    """The records of one name, newest first."""

    def __init__(self, api, name):
        self.api, self.name, self.known = api, name, {}
        found = api.pages(f"deployments?task={TASK}&environment={name}")
        found = [record for record in found if tag_number(record["ref"])]
        self.all = sorted(found, key=lambda record: record["id"], reverse=True)

    def states(self, record):
        """All states of a record, newest first."""
        if record["id"] not in self.known:
            found = self.api.pages(f"deployments/{record['id']}/statuses")
            found.sort(key=lambda status: status["id"], reverse=True)
            self.known[record["id"]] = [status["state"] for status in found]
        return self.known[record["id"]]

    def live(self):
        """The tag that is live, or None."""
        return next((record["ref"] for record in self.all if self.states(record)[:1] == ["success"]), None)

    def was_live(self, tag):
        return any(record["ref"] == tag and "success" in self.states(record) for record in self.all)

    def incomplete(self):
        """The newest record, if its success was never written."""
        newest = self.all[0] if self.all else None
        return newest if newest and "success" not in self.states(newest) else None

    def add(self, tag):
        """Record that this tag is live. Complete an unfinished record of the same tag."""
        record = self.incomplete()
        if not record or record["ref"] != tag:
            _, record = self.api.call("POST", "deployments", {
                "ref": tag,
                "task": TASK,
                "environment": self.name,
                "auto_merge": False,
                "required_contexts": [],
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
            raise RuntimeError(f"{tag} was never live, so there is no going back to it")
        return True, f"going back to {tag}"
    if tag != tags[-1]:
        return False, f"{tags[-1]} is newer than {tag}: nothing to do"
    if tag == records.live():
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


def may_record(tag, going_back, tags, live):
    """Return the reason why this tag must not be recorded as live, or None."""
    if tag not in tags:
        return "it is not a version tag on main"
    if not going_back and live and tag_number(live) > tag_number(tag):
        return f"the newer {live} went live meanwhile"
    return None


def waiting_since(live, list_path):
    """Since when main has differed from what is live, so more merges don't restart the wait.

    Before the first release: when the newest commit landed that changed something live.
    """
    commits = git("rev-list", "--first-parent", "HEAD").split()
    if live:
        since = commits[0]
        for commit in commits:
            if not live_changes(live, commit, list_path):
                break
            since = commit
        return int(git("show", "-s", "--format=%ct", since))
    for commit in commits:
        parents = git("rev-parse", f"{commit}^@").split()
        if not parents or live_changes(parents[0], commit, list_path):
            return int(git("show", "-s", "--format=%ct", commit))


def compare(tags, records, list_path, grace):
    """Return (state, reason); state is same, waiting or different."""
    live, newest = records.live(), tags[-1] if tags else None
    if live and live == newest and not live_changes(live, "HEAD", list_path):
        return "same", f"main is live with {live}"
    if time.time() - waiting_since(live, list_path) < grace:
        return "waiting", "a change is still on its way"
    if live and live == newest:
        reason = f"{live} is live, but main has newer live changes without a tag"
    else:
        reason = f"live is {live or 'nothing'}, the newest tag is {newest or 'missing'}"
    if unfinished := records.incomplete():
        reason += f", and the record of {unfinished['ref']} is incomplete (re-run all jobs of its release)"
    return "different", reason


def start(api, env):
    going_back = env["GOING_BACK"] == "true"
    records = Records(api, env["LIVE_NAME"])
    proceed, reason = may_start(env["TAG"], going_back, tags_on("HEAD"), records)
    output(
        proceed=str(proceed).lower(), live=records.live() or "",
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
    if first.get("result") == "success" and given.get("attempt") != env["GITHUB_RUN_ATTEMPT"]:
        say("Only a part of this run was started again. Nothing was recorded. Re-run all jobs.")
        return False
    state, reason = outcome(env["JOBS"].split(), needs)
    if state == "good":
        tags, records = tags_on("HEAD"), Records(api, env["LIVE_NAME"])
        if refusal := may_record(tag, given.get("going_back") == "true", tags, records.live()):
            state, reason = "bad", refusal
        else:
            try:
                records.add(tag)
            except (RuntimeError, OSError) as error:
                print(error)
                state, reason = "bad", "it was released, but the record is incomplete (re-run all jobs)"
    if state == "good" and tag == tags[-1]:
        report_good(api, FAILED, f"{tag} was released: {link}")
    elif state == "bad":
        report_bad(api, FAILED, "A release failed",
                   f"The release {tag} did not finish: {reason}. {link}", repeat=True)
    say({"good": f"{tag} was released", "bad": f"{tag} failed: {reason}", "none": f"{tag}: {reason}"}[state])
    return state != "bad"


def check(api, env):
    state, reason = compare(
        tags_on("HEAD"), Records(api, env["LIVE_NAME"]), env["NOT_LIVE"], int(env["GRACE_MINUTES"]) * 60)
    if state == "same":
        report_good(api, NOT_LIVE, f"{reason}: {run_url()}")
    elif state == "different":
        report_bad(api, NOT_LIVE, "main is not live", f"{reason}: {run_url()}", repeat=False)
    say(f"{state}: {reason}")
    return state != "different"


if __name__ == "__main__":
    step = {"start": start, "finish": finish, "check": check}[sys.argv[1]]
    sys.exit(0 if step(Api(), os.environ) else 1)
