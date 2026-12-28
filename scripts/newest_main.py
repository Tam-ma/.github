"""The check "contains newest main": on a pull request, in the queue, after a merge.

The verdict is a commit status, because a later status with the same name
replaces the earlier one. That is how a merge can turn other pull requests red.
"""
import os
import re
import sys

from common import Api, event, say
from statuses import NewerRun, failure_on_error, report

CONTEXT = "contains newest main"
QUEUE_REF = re.compile(r"refs/heads/gh-readonly-queue/main/pr-([0-9]+)-[0-9a-f]{40}")
SKIP = re.compile(
    r"\[(skip ci|ci skip|no ci|skip actions|actions skip)\]|^skip-checks: *true *$",
    re.IGNORECASE | re.MULTILINE,
)


def main_tip(api):
    return api.get("git/ref/heads/main")["object"]["sha"]


def contains(api, head, commit):
    return api.get(f"compare/{commit}...{head}?per_page=1")["behind_by"] == 0


def tree(api, commit):
    return api.get(f"git/commits/{commit}")["tree"]["sha"]


def messages(api, base, head):
    if base == head:
        return []
    commits = api.pages(f"compare/{base}...{head}", key="commits")
    if len(commits) < max(1, api.get(f"compare/{base}...{head}?per_page=1")["total_commits"]):
        raise RuntimeError(f"the comparison of {base[:7]} and {head[:7]} is not complete")
    return [commit["commit"]["message"] for commit in commits]


def judge_pull(api, head, number, main):
    """Return (ok, reason) for the head commit of a pull request."""
    if not contains(api, head, main):
        return False, "main has moved: merge main into this branch"
    texts = messages(api, main, head)
    texts.append(api.get(f"pulls/{number}")["title"])
    if any(SKIP.search(text) for text in texts):
        return False, "a commit message or the title tells GitHub to skip checks"
    return True, f"contains main at {main[:7]}"


def judge_queue(api, ref, base, head):
    """Return (ok, reason) for the commit the merge queue wants to land."""
    match = QUEUE_REF.fullmatch(ref)
    if not match:
        return False, "this is not a queue branch for main"
    if main_tip(api) != base:
        return False, "main has moved since the queue took this pull request"
    checked = api.get(f"pulls/{match[1]}")["head"]["sha"]
    if not contains(api, checked, base):
        return False, "the pull request does not contain the newest main"
    if tree(api, checked) != tree(api, head):
        return False, "the queue's content differs from the checked pull request"
    if any(SKIP.search(text) for text in messages(api, base, head)):
        return False, "the commit message tells GitHub to skip checks"
    return True, f"same content as pull request {match[1]}, main unchanged"


def judge_group(api, data):
    group = data["merge_group"]
    return judge_queue(api, group["head_ref"], group["base_sha"], group["head_sha"])


def asked_for(data, ref):
    """The number of the pull request that a run started by hand is for."""
    number = str((data.get("inputs") or {}).get("pull_request") or "")
    if QUEUE_REF.fullmatch(ref) or not re.fullmatch("[0-9]+", number):
        raise RuntimeError("start this on the branch of a pull request, with its number")
    return int(number)


def check_head(api, number, commit):
    """Raise unless this commit is the head of that open pull request."""
    pull = api.get(f"pulls/{number}")
    head = pull["head"]
    if pull["state"] != "open" or pull["base"]["ref"] != "main":
        raise RuntimeError(f"pull request {number} is not open for main")
    if head["sha"] != commit or (head["repo"] or {}).get("full_name") != api.repo:
        raise RuntimeError(f"this commit is not the head of pull request {number}")


def started_for(api, data, ref, commit):
    """The pull request a run started by hand is for. The commit must be its head."""
    number = asked_for(data, ref)
    check_head(api, number, commit)
    return number


def write(api, commit, state, reason):
    report(api, commit, {CONTEXT: (state, reason)})


def check_pull(api, head, number):
    """Judge and report. Green is written only while main is the one that was judged."""
    for _ in range(5):
        write(api, head, "pending", "being checked")
        main = main_tip(api)
        ok, reason = judge_pull(api, head, number, main)
        if not ok:
            write(api, head, "failure", reason)
            return False, reason
        if main_tip(api) == main:
            write(api, head, "success", reason)
            if main_tip(api) == main:
                return True, reason
    reason = "main keeps moving: run this check again"
    write(api, head, "failure", reason)
    return False, reason


def mark_outdated(api):
    """Turn the check red on every open pull request without the newest main."""
    main, marked, failed = main_tip(api), [], []
    for pull in api.pages("pulls?state=open&base=main"):
        head = pull["head"]["sha"]
        try:
            with failure_on_error(api, head, [CONTEXT]):
                if not contains(api, head, main):
                    write(api, head, "failure", "main has moved: merge main into this branch")
                    marked.append(pull["number"])
        except NewerRun:
            pass  # it started after this merge, so it has judged by this main or a newer one
        except Exception as error:  # the others still get their turn
            print(f"pull request {pull['number']}: {error}")
            failed.append(pull["number"])
    return marked, failed


def run():
    api, name, data = Api(), os.environ["GITHUB_EVENT_NAME"], event()
    if name == "push":
        marked, failed = mark_outdated(api)
        say(f"Set to red: {marked or 'none'}. With an error: {failed or 'none'}.")
        return not failed
    if name == "merge_group":
        commit = data["merge_group"]["head_sha"]
        with failure_on_error(api, commit, [CONTEXT]):
            write(api, commit, "pending", "being checked")
            ok, reason = judge_group(api, data)
            write(api, commit, "success" if ok else "failure", reason)
    elif name == "pull_request":
        commit = data["pull_request"]["head"]["sha"]
        with failure_on_error(api, commit, [CONTEXT]):
            ok, reason = check_pull(api, commit, data["pull_request"]["number"])
    elif name == "workflow_dispatch":
        commit, number = os.environ["GITHUB_SHA"], asked_for(data, os.environ["GITHUB_REF"])
        with failure_on_error(api, commit, [CONTEXT]):
            check_head(api, number, commit)
            ok, reason = check_pull(api, commit, number)
    else:
        raise RuntimeError(f"unexpected event {name}")
    say(f"{'Yes' if ok else 'No'}: {reason}")
    return ok


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
