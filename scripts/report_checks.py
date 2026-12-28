"""Report the results of a run started by hand as commit statuses.

GitHub doesn't count the job checks of such a run for a pull request. Commit
statuses do count, so the results of the required jobs are repeated as such.
A first job announces them as pending. The last job replaces that by the results.
"""
import json
import os
import sys

from common import Api, event, output, say
from newest_main import CONTEXT, asked_for, check_head
from statuses import failure_on_error, report

ANNOUNCE = "announce"


def listed(checks):
    """Return ({job: check name}, every name, the wrong lines) from lines "job: check name"."""
    found, names, wrong = {}, [], []
    for line in filter(None, map(str.strip, checks.splitlines())):
        job, _, name = line.partition(": ")
        name = name.strip()
        if not name or job in (ANNOUNCE, *found) or name.casefold() in (CONTEXT, *map(str.casefold, names)):
            wrong.append(line)
        else:
            found[job] = name
        names += [name] if name else []
    return found, names, wrong


def results(checks, announced, first, needs):
    """{check name: (state, text)}. Raises unless the jobs waited for are exactly the announced and listed ones."""
    if first.get("result") != "success":
        raise RuntimeError(f"the job {ANNOUNCE!r} did not succeed")
    if checks != announced:
        raise RuntimeError(f"the list is not the one of the job {ANNOUNCE!r}: {announced}")
    if set(checks) != set(needs):
        raise RuntimeError(f"only listed or only waited for: {', '.join(sorted(set(checks) ^ set(needs)))}")
    return {
        name: ("success", "passed") if needs[job]["result"] == "success" else ("failure", "did not pass")
        for job, name in checks.items()
    }


def run():
    if os.environ["GITHUB_EVENT_NAME"] != "workflow_dispatch":
        raise RuntimeError("only for a run started by hand")
    api, commit, needs = Api(), os.environ["GITHUB_SHA"], json.loads(os.environ["NEEDS"] or "null")
    number, (checks, names, wrong) = asked_for(event(), os.environ["GITHUB_REF"]), listed(os.environ["CHECKS"])
    first = (needs or {}).pop(ANNOUNCE, {})
    announced = json.loads((first.get("outputs") or {}).get("checks") or "{}")
    with failure_on_error(api, commit, [*names, *announced.values()]):
        if wrong or not checks:
            raise RuntimeError(f"not 'job: check name' with each job and each name once: {wrong or 'empty list'}")
        check_head(api, number, commit)
        states = {name: ("pending", "started") for name in checks.values()} if needs is None else results(
            checks, announced, first, needs)
        report(api, commit, states)
    output(checks=json.dumps(checks))
    for name, (_, text) in states.items():
        say(f"{name}: {text}")


if __name__ == "__main__":
    sys.exit(run())
