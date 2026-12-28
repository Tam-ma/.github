"""After a merge: pull main into the next pull request that is marked ready."""
import os
import sys

from common import Api, say
from newest_main import CONTEXT, contains, main_tip


def ready(pull, label, repo):
    return (
        not pull["draft"]
        and (pull["head"]["repo"] or {}).get("full_name") == repo
        and any(entry["name"] == label for entry in pull["labels"])
    )


def note(api, pull, text):
    """One note per state of the pull request, however often main moves."""
    mark = f"<!-- update-next {pull['head']['sha']} -->"
    comments = api.pages(f"issues/{pull['number']}/comments")
    if not any(mark in (comment["body"] or "") for comment in comments):
        api.call("POST", f"issues/{pull['number']}/comments", {"body": f"{text}\n\n{mark}"})


def start_checks(api, pull, workflow):
    """A push with the workflow token starts no checks, so start them here."""
    api.call("POST", f"actions/workflows/{workflow}/dispatches", {
        "ref": pull["head"]["ref"], "inputs": {"pull_request": str(pull["number"])},
    })


def up_to_date(api, pull, main, workflow):
    """Does it contain the newest main? Then make sure that its checks were started."""
    head = pull["head"]["sha"]
    if not contains(api, head, main):
        return False
    statuses = api.pages(f"commits/{head}/status", key="statuses")
    if not any(status["context"] == CONTEXT for status in statuses):
        start_checks(api, pull, workflow)
    return True


def update_next(api, label, workflow):
    """Return what was done, as text. Any answer that isn't expected raises."""
    main, passed = main_tip(api), []
    pulls = api.pages("pulls?state=open&base=main")
    for pull in sorted(pulls, key=lambda entry: entry["number"]):
        if not ready(pull, label, api.repo):
            continue
        number = pull["number"]
        already = f"Pull request {number} already contains the newest main. Passed over: {passed or 'none'}."
        if up_to_date(api, pull, main, workflow):
            return already
        status, _ = api.call("POST", "merges", {
            "base": pull["head"]["ref"],
            "head": main,
            "commit_message": "Merge main into this branch",
        }, allow=(409,))
        if status == 201:
            start_checks(api, pull, workflow)
            return f"Pulled main into pull request {number}. Passed over: {passed or 'none'}."
        if status == 204:  # nothing to merge: someone else was faster
            if up_to_date(api, api.get(f"pulls/{number}"), main, workflow):
                return already
            raise RuntimeError(f"pull request {number}: nothing was merged, but it is still outdated")
        if status != 409:
            raise RuntimeError(f"pull request {number}: unexpected answer {status}")
        note(api, pull, "main could not be merged into this branch by itself: there is a conflict. "
                        "Please merge main by hand.")
        passed.append(number)
    return f"No pull request to update. Passed over: {passed or 'none'}."


if __name__ == "__main__":
    say(update_next(Api(), os.environ["LABEL"], os.environ["CHECKS_WORKFLOW"]))
    sys.exit(0)
