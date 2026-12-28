"""Report the results of a run started by hand as commit statuses.

GitHub doesn't count the job checks of such a run for a pull request. Commit
statuses do count, so the results of the required jobs are repeated as such.
A first job announces them as pending. The last job replaces that by the results.
"""
import json
import os
import sys

from common import Api, event, say
from newest_main import CONTEXT, asked_for, check_head
from statuses import failure_on_error, report

ANNOUNCE = "announce"


def listed(checks):
    """{job: check name} from lines "job: check name"."""
    found = {}
    for line in filter(None, map(str.strip, checks.splitlines())):
        job, _, name = line.partition(": ")
        name = name.strip()
        if not name or job == ANNOUNCE:
            raise RuntimeError(f"not in the form 'job: check name': {line}")
        if job in found or name.casefold() in {CONTEXT, *map(str.casefold, found.values())}:
            raise RuntimeError(f"this job or this name is already taken: {line}")
        found[job] = name
    if not found:
        raise RuntimeError("no check is listed")
    return found


def results(checks, needs):
    """{check name: (state, text)}. Raises unless the jobs waited for are exactly the listed ones."""
    if needs.pop(ANNOUNCE, {}).get("result") != "success":
        raise RuntimeError(f"the job {ANNOUNCE!r} did not succeed")
    if set(checks) != set(needs):
        raise RuntimeError(f"only listed or only waited for: {', '.join(sorted(set(checks) ^ set(needs)))}")
    return {
        name: ("success", "passed") if needs[job]["result"] == "success" else ("failure", "did not pass")
        for job, name in checks.items()
    }


def run():
    if os.environ["GITHUB_EVENT_NAME"] != "workflow_dispatch":
        raise RuntimeError("only for a run started by hand")
    api, commit, needs = Api(), os.environ["GITHUB_SHA"], os.environ["NEEDS"]
    number, checks = asked_for(event(), os.environ["GITHUB_REF"]), listed(os.environ["CHECKS"])
    with failure_on_error(api, commit, checks.values()):
        check_head(api, number, commit)
        states = results(checks, json.loads(needs)) if needs else {
            name: ("pending", "started") for name in checks.values()}
        report(api, commit, states)
    for name, (_, text) in states.items():
        say(f"{name}: {text}")


if __name__ == "__main__":
    sys.exit(run())
