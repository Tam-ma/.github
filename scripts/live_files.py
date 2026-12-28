"""Which files count as live. Everything does, except what the caller's list names."""
import re

from common import git


def pattern(line):
    """`*` and `?` stay inside a folder, `**` crosses folders, `docs/` is all below docs."""
    if line.endswith("/"):
        line += "**"
    parts = re.split(r"(\*\*/|\*\*|\*|\?)", line)
    known = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    return re.compile("".join(known.get(part) or re.escape(part) for part in parts), re.DOTALL)


def read_list(commit, path, cwd="."):
    """The patterns of files that are not live, as of this commit. No list: everything is live."""
    entry = git("ls-tree", commit, "--", path, cwd=cwd).split()
    if not entry:
        return []
    lines = [line.strip() for line in git("cat-file", "blob", entry[2], cwd=cwd).splitlines()]
    return [pattern(line) for line in lines if line and not line.startswith("#")]


def live_changes(old, new, list_path, cwd="."):
    """The live files that differ between two commits. A renamed file counts twice.

    A file is only not live if the lists of both commits say so. The list itself is always live.
    """
    lists = [read_list(commit, list_path, cwd) for commit in (old, new)]
    names = git("diff", "--name-only", "--no-renames", "-z", old, new, "--", cwd=cwd)
    return [
        name for name in names.split("\0") if name
        and (name == list_path or not all(any(rule.fullmatch(name) for rule in rules) for rules in lists))
    ]
