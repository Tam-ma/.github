"""The shared steps around a release: may it start, how did it end, is main live.

What went live is recorded as a GitHub deployment with the tag as its ref.
A record is only made after the whole release succeeded.
"""
import json
import os
import sys
import time

from common import Api, git, output, run_url, say, tag_number, tags_on
from issues import FAILED, NOT_LIVE, report_bad, report_good
from live_files import live_changes, read_list

TASK = "release"


def live_records(api, environment):
    """The tags that went live, newest record first."""
    records = api.pages(f"deployments?task={TASK}&environment={environment}")
    records.sort(key=lambda record: record["id"], reverse=True)
    return [record["ref"] for record in records if tag_number(record["ref"])]


def may_start(tag, going_back, tags, records):
    """Return (proceed, reason). A request that makes no sense raises."""
    if tag not in tags:
        raise RuntimeError("this is not a version tag on main")
    if going_back:
        if tag not in records:
            raise RuntimeError(f"{tag} was never live, so there is no going back to it")
        return True, f"going back to {tag}"
    if tag != tags[-1]:
        return False, f"{tags[-1]} is newer than {tag}: nothing to do"
    return True, f"{tag} is the newest"


def outcome(proceed, needs):
    """good, bad, or none when the release had nothing to do."""
    results = {job.get("result") for job in needs.values()}
    if results & {"failure", "cancelled"} or not results:
        return "bad"
    if not proceed:
        return "none"
    return "good" if results == {"success"} else "bad"


def record_live(api, tag, environment):
    _, record = api.call("POST", "deployments", {
        "ref": tag,
        "task": TASK,
        "environment": environment,
        "auto_merge": False,
        "required_contexts": [],
        "description": f"{tag} is live",
    })
    api.call("POST", f"deployments/{record['id']}/statuses", {
        "state": "success", "log_url": run_url(), "description": f"{tag} is live",
    })


def compare(live, tags, commit, not_live, grace, now, cwd="."):
    """Return (state, reason); state is same, waiting or different."""
    if not tags and not live:
        return "waiting", "there is no release yet"
    if live and live not in tags:
        return "different", f"{live} is live, but it is not a tag on main"
    if live == tags[-1] and not live_changes(live, commit, not_live, cwd):
        return "same", f"main is live with {live}"
    if now - waiting_since(live, tags, commit, not_live, cwd) < grace:
        return "waiting", "the newest change is still on its way"
    return "different", (f"live is {live or 'nothing'}, the newest tag is {tags[-1]}, "
                         "and main has changes that are not live")


def waiting_since(live, tags, commit, not_live, cwd):
    """When the oldest change that is not live landed on main."""
    first = tags[0]
    if live:
        steps = git("rev-list", "--first-parent", "--reverse", f"{live}..{commit}", cwd=cwd).split()
        first = next((step for step in steps if live_changes(f"{step}^1", step, not_live, cwd)), None)
    return int(git("log", "-1", "--format=%ct", first, "--", cwd=cwd)) if first else 0


def start(api, env):
    going_back = env["GOING_BACK"] == "true"
    records = live_records(api, env["LIVE_NAME"])
    proceed, reason = may_start(env["TAG"], going_back, tags_on("HEAD"), records)
    output(proceed=str(proceed).lower(), live=records[0] if records else "")
    say(reason)
    return True


def finish(api, env):
    tag, link = env["TAG"], run_url()
    if tag_number(tag) is None:
        tag = "(no valid tag)"
    state = outcome(env["PROCEED"] == "true", json.loads(env["NEEDS"]))
    if state == "good":
        record_live(api, tag, env["LIVE_NAME"])
        report_good(api, FAILED, f"{tag} is live: {link}")
    elif state == "bad":
        report_bad(api, FAILED, "A release failed",
                   f"The release {tag} did not finish: {link}", repeat=True)
    say({"good": f"{tag} is live", "bad": f"{tag} failed", "none": f"{tag} had nothing to do"}[state])
    return True


def check(api, env):
    records = live_records(api, env["LIVE_NAME"])
    state, reason = compare(
        records[0] if records else None, tags_on("HEAD"), "HEAD",
        read_list(env["NOT_LIVE"]), int(env["GRACE_MINUTES"]) * 60, time.time(),
    )
    if state == "same":
        report_good(api, NOT_LIVE, f"{reason}: {run_url()}")
    elif state == "different":
        report_bad(api, NOT_LIVE, "main is not live", f"{reason}: {run_url()}", repeat=False)
    say(f"{state}: {reason}")
    return state != "different"


if __name__ == "__main__":
    step = {"start": start, "finish": finish, "check": check}[sys.argv[1]]
    sys.exit(0 if step(Api(), os.environ) else 1)
