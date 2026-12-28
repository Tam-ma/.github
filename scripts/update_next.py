"""After a merge: pull main into the next pull request that is marked ready."""
import os
import sys
from urllib.parse import quote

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


def update_next(api, label, workflow):
    """Return what was done, as text."""
    main, passed = main_tip(api), []
    pulls = api.pages("pulls?state=open&base=main")
    for pull in sorted(pulls, key=lambda entry: entry["number"]):
        if not ready(pull, label, api.repo):
            continue
        number, head = pull["number"], pull["head"]["sha"]
        if contains(api, head, main):
            statuses = api.get(f"commits/{quote(head)}/status?per_page=100")["statuses"]
            if not any(status["context"] == CONTEXT for status in statuses):
                start_checks(api, pull, workflow)
            return f"Pull request {number} already contains the newest main. Passed over: {passed or 'none'}."
        status, _ = api.call("POST", "merges", {
            "base": pull["head"]["ref"],
            "head": main,
            "commit_message": "Merge main into this branch",
        }, allow=(403, 404, 409, 422))
        if status == 201:
            start_checks(api, pull, workflow)
            return f"Pulled main into pull request {number}. Passed over: {passed or 'none'}."
        reason = "there is a conflict" if status == 409 else f"GitHub refused it ({status})"
        note(api, pull, f"main could not be merged into this branch by itself: {reason}. "
                        "Please merge main by hand.")
        passed.append(number)
    return f"No pull request to update. Passed over: {passed or 'none'}."


if __name__ == "__main__":
    say(update_next(Api(), os.environ["LABEL"], os.environ["CHECKS_WORKFLOW"]))
    sys.exit(0)
