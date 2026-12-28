"""Commit statuses. For each commit the newest run has the say: an older run or attempt
never writes over it. The address of a status says which run wrote it.
"""
import os
import re
import time
from contextlib import contextmanager

from common import run_url, runs_url


class NewerRun(RuntimeError):
    pass


def run_number(url):
    """(run, attempt) from the address of a run; (0, 0) for any other address."""
    match = re.fullmatch(re.escape(runs_url()) + "([0-9]+)(?:/attempts/([0-9]+))?", url or "")
    return (int(match[1]), int(match[2] or 1)) if match else (0, 0)


def report(api, commit, results):
    """Write {name: (state, text)}, or nothing at all if a newer run has written one of the names."""
    found = api.pages(f"commits/{commit}/status", key="statuses")
    latest = {status["context"].casefold(): status["target_url"] for status in found}
    for name in results:
        if run_number(latest.get(name.casefold())) > run_number(run_url()):
            raise NewerRun(f"{name}: a newer run reports for this commit")
    for name, (state, text) in results.items():
        body = {"context": name, "state": state, "description": text[:140], "target_url": run_url()}
        for wait in (2, 5, None):  # seconds until the next try
            try:
                api.call("POST", f"statuses/{commit}", body)
                break
            except (RuntimeError, OSError):
                if wait is None:
                    raise
                time.sleep(wait)


@contextmanager
def failure_on_error(api, commit, names):
    """Try to turn an error into a failure of these names. A name for which that fails too stays as it is."""
    try:
        yield
    except Exception:
        for name in names:
            try:
                report(api, commit, {name: ("failure", "the run had an error")})
            except Exception as error:
                print(f"The failure could not be written: {error}")
        raise
