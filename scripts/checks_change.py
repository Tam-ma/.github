"""Say in one sentence what a pull request changes in the files that say what is checked.

The texts come from the pull request. Names from them are shown as code, with invisible
characters and backticks replaced. No verdict depends on this sentence.
"""
import hashlib
import json
import re

SHOWN = 20  # so many names of one kind are written out


def code(name):
    """This text as code in Markdown, on one line."""
    text = "".join(char if char.isprintable() and char != "`" else "?" for char in str(name))
    return f"`{text[:100] or '?'}`"


def code_names(names):
    names = list(names)
    more = f" and {len(names) - SHOWN} more" if len(names) > SHOWN else ""
    return ", ".join(map(code, names[:SHOWN])) + more


def read_jobs(text):
    """Return ({job: its lines}, the other lines) of a workflow in the usual layout, otherwise None."""
    jobs, other, name, inside = {}, [], None, False
    for line in map(str.rstrip, text.split("\n")):
        comment = line.lstrip().startswith("#")
        if not line:
            continue
        if line[0] not in " #":  # a key of the workflow itself
            key = re.fullmatch(r"([A-Za-z-]+):( .*)?", line)
            if not key or key[1] == "jobs" and (key[2] or "jobs:" in other):
                return None
            inside = key[1] == "jobs"
            other.append(line)
        elif inside and (job := re.fullmatch(r"  ([A-Za-z_][A-Za-z0-9_-]*):(?: *#.*)?", line)):
            name = job[1]
            if name in jobs:
                return None
            jobs[name] = []
        elif inside and not comment and (name is None or not line.startswith("   ")):
            return None
        else:
            (jobs[name] if inside and name else other).append(line)
    return (jobs, other) if jobs else None


def differences(title, before, after):
    """What was added, removed or changed between two dictionaries, as parts of the sentence."""
    kinds = {
        "added": [name for name in after if name not in before],
        "removed": [name for name in before if name not in after],
        "changed": [name for name in after if name in before and before[name] != after[name]],
    }
    return [f"{title} {kind}: {code_names(names)}" for kind, names in kinds.items() if names]


def workflow_parts(before, after):
    old, new = read_jobs(before or ""), read_jobs(after or "")
    if not old or not new:
        return ["the checks workflow changed, and its jobs can't be listed here"]
    parts = differences("checks", old[0], new[0])
    if old[1] != new[1]:
        parts.append("something outside the jobs changed")
    return parts or ["the order or the empty lines of the checks workflow changed"]


def settings_parts(before, after):
    try:
        old, new = json.loads(before), json.loads(after)
        jobs = [dict.fromkeys(settings.pop("jobs")) for settings in (old, new)]
        parts = differences("expected jobs", *jobs) + differences("settings", old, new)
    except (ValueError, TypeError, AttributeError, KeyError):
        return ["the settings changed, and can't be listed here"]
    return parts or ["the text of the settings changed"]


def sentence(before, after, link, paths):
    """before, after: the texts of the workflow and of the settings, None for a file that isn't there."""
    parts, links = [], []
    for old, new, path, describe in zip(before, after, paths, (workflow_parts, settings_parts)):
        if old != new:
            parts += describe(old, new)
            links.append(f"[{path}]({link}#diff-{hashlib.sha256(path.encode()).hexdigest()})")
    return (f"This pull request changes the checks themselves: {'; '.join(parts) or 'the kind of a file changed'}. "
            f"See the difference: {', '.join(links) or f'[all files]({link})'}.")
