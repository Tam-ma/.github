"""The required check "e2e": it always reports, and in the queue it proves that
the queue check passed and that every e2e job really ran and succeeded."""
import json
import os
import sys

from common import Api, event, say
from newest_main import judge_group


GUARD = "newest-main"


def problems(jobs, needs):
    """What is wrong with the e2e jobs. jobs: expected names; needs: GitHub's results,
    with the guard job."""
    if not jobs:
        return ["no e2e job is listed"]
    if GUARD in jobs:
        return [f"{GUARD} is not an e2e job: it belongs into needs, not into the list"]
    results = {name: "missing" for name in [GUARD, *jobs]}
    results.update({name: job.get("result") or "missing" for name, job in needs.items()})
    return [f"{name}: {result}" for name, result in results.items() if result != "success"]


def judge(name, jobs, needs, check_queue):
    """Return (ok, reason)."""
    if name == "merge_group":
        found = problems(jobs, needs)
        ok, reason = check_queue()
        if not ok:
            found.insert(0, reason)
        return not found, "; ".join(found) or "every e2e job passed"
    if name == "pull_request":
        return True, "runs in the merge queue"
    return False, f"unexpected event {name}"


def run():
    api, data = Api(), event()
    ok, reason = judge(
        os.environ["GITHUB_EVENT_NAME"],
        os.environ["JOBS"].split(),
        json.loads(os.environ["NEEDS"]),
        lambda: judge_group(api, data),
    )
    say(f"{'Green' if ok else 'Red'}: {reason}")
    return ok


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
