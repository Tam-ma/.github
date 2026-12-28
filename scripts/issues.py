"""Issues that open and close by themselves. There is at most one open per kind."""

FAILED = "release-failed"
NOT_LIVE = "main-not-live"
BOT = "github-actions[bot]"


def mark(kind):
    return f"<!-- {kind} -->"


def open_issues(api, kind):
    return [
        issue for issue in api.pages("issues?state=open")
        if "pull_request" not in issue
        and issue["user"]["login"] == BOT
        and mark(kind) in (issue["body"] or "")
    ]


def report_bad(api, kind, title, text, repeat):
    """Open the issue. If it is open already, add a comment only if repeat is set."""
    issues = open_issues(api, kind)
    if not issues:
        api.call("POST", "issues", {
            "title": title,
            "body": f"{text}\n\nThis issue closes by itself when it is good again.\n\n{mark(kind)}",
        })
    elif repeat:
        api.call("POST", f"issues/{issues[0]['number']}/comments", {"body": text})


def report_good(api, kind, text):
    for issue in open_issues(api, kind):
        api.call("POST", f"issues/{issue['number']}/comments", {"body": text})
        api.call("PATCH", f"issues/{issue['number']}", {"state": "closed"})
