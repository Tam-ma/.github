"""Which files count as live. Everything does, except what the caller's list names."""
import os
import re

from common import git


def pattern(line):
    """`*` and `?` stay inside a folder, `**` crosses folders, `docs/` is all below docs."""
    if line.endswith("/"):
        line += "**"
    parts = re.split(r"(\*\*/|\*\*|\*|\?)", line)
    known = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    return re.compile("".join(known.get(part) or re.escape(part) for part in parts), re.DOTALL)


def read_list(path):
    """The patterns of files that are not live. No list: everything is live."""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as file:
        lines = [line.strip() for line in file]
    return [pattern(line) for line in lines if line and not line.startswith("#")]


def live_changes(old, new, not_live, cwd="."):
    """The live files that differ between two commits. A renamed file counts twice."""
    names = git("diff", "--name-only", "--no-renames", "-z", old, new, "--", cwd=cwd)
    files = [name for name in names.split("\0") if name]
    return [name for name in files if not any(rule.fullmatch(name) for rule in not_live)]
