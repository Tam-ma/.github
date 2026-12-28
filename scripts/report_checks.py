"""Report the results of a run started by hand as commit statuses.

GitHub doesn't count the job checks of such a run for a pull request. Commit
statuses do count, so the results of the required jobs are repeated as such.
"""
import json
import os
import sys

from common import Api, event, run_url, say
from newest_main import started_for


def results(checks, needs):
    """{check name: passed?} from lines "job: check name" and GitHub's results."""
    found = {}
    for line in filter(None, map(str.strip, checks.splitlines())):
        job, _, name = line.partition(": ")
        if not name:
            raise RuntimeError(f"not in the form 'job: check name': {line}")
        found[name.strip()] = needs.get(job, {}).get("result") == "success"
    if not found:
        raise RuntimeError("no check is listed")
    return found


def run():
    if os.environ["GITHUB_EVENT_NAME"] != "workflow_dispatch":
        raise RuntimeError("only for a run started by hand")
    api, commit = Api(), os.environ["GITHUB_SHA"]
    started_for(api, event(), os.environ["GITHUB_REF"], commit)
    for name, passed in results(os.environ["CHECKS"], json.loads(os.environ["NEEDS"])).items():
        api.call("POST", f"statuses/{commit}", {
            "context": name,
            "state": "success" if passed else "failure",
            "description": "passed" if passed else "did not pass",
            "target_url": run_url(),
        })
        say(f"{name}: {'passed' if passed else 'did not pass'}")


if __name__ == "__main__":
    sys.exit(run())
