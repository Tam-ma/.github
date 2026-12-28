"""After a merge: set the version tag and start the release, if something live changed.

These jobs run one after the other and always look at the newest main, not at the
commit that started them. A late job then can't tag a change that is already undone.
"""
import os
import sys

from common import Api, git, output, say, tag_number, tags_on
from live_files import live_changes


def next_tag(commit, list_path, cwd="."):
    """Return (tag or None, reason). Compared with the last tag, not with the last
    merge: a merge whose tag failed is then made good by the next one."""
    tag = f"v1.0.{git('rev-list', '--count', commit, cwd=cwd).strip()}"
    tags = tags_on(commit, cwd)
    if tag in tags or not tags:
        return tag, "this commit already has its tag" if tags else "the first tag, the starting point"
    if tag_number(tags[-1]) > tag_number(tag):
        raise RuntimeError(f"{tags[-1]} is already higher than {tag}")
    changed = live_changes(tags[-1], commit, list_path, cwd)
    if not changed:
        return None, f"nothing live changed since {tags[-1]}"
    return tag, f"{len(changed)} live files changed since {tags[-1]}"


def set_tag(api, tag, commit):
    """Create the tag. An existing one is never moved."""
    status, found = api.call("GET", f"git/ref/tags/{tag}", allow=(404,))
    if status == 404:
        api.call("POST", "git/refs", {"ref": f"refs/tags/{tag}", "sha": commit})
    elif found["object"]["sha"] != commit:
        raise RuntimeError(f"{tag} already exists on another commit")


def run():
    if os.environ["GITHUB_REF"] != "refs/heads/main":
        raise RuntimeError("tags are only set on main")
    commit = git("rev-parse", "HEAD").strip()
    git("merge-base", "--is-ancestor", os.environ["GITHUB_SHA"], commit)  # raises if it isn't
    tag, reason = next_tag(commit, os.environ["NOT_LIVE"])
    if tag:
        api = Api()
        set_tag(api, tag, commit)
        api.call(
            "POST",
            f"actions/workflows/{os.environ['RELEASE_WORKFLOW']}/dispatches",
            {"ref": "main", "inputs": {"tag": tag}},
        )
    output(tag=tag or "")
    say(f"{tag or 'No tag'}: {reason}")


if __name__ == "__main__":
    sys.exit(run())
