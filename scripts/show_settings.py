"""Show which settings of a repository differ from the wanted ones. Changes nothing.

Usage: GH_TOKEN=$(gh auth token) python3 scripts/show_settings.py owner/repository [wanted.json]

Without a file, scripts/wanted-settings.json is used. A repository whose required
checks have other names keeps its own copy.
"""
import json
import os
import sys
from urllib.parse import quote

from common import Api

ACTIONS_APP = 15368


def covering(api, entries, target, ref):
    """{id: ruleset} of the active rulesets for this target that cover all of ref, without exceptions."""
    found = {}
    for entry in entries:
        if entry["target"] == target and entry["enforcement"] == "active":
            ruleset = api.get(f"rulesets/{entry['id']}")
            names = ruleset["conditions"]["ref_name"]
            if {ref, "~ALL"} & set(names["include"]) and not names["exclude"]:
                found[entry["id"]] = ruleset
    return found


def differences(api, wanted):
    """Return (differences, optional settings that are off), each as lines of text. Only reads."""
    found, optional = [], []

    def expect(name, want, have):
        if want != have:
            found.append(f"{name}: differs from wanted ({want}), is {have}")

    rules = api.pages("rules/branches/main")
    active = {}
    for rule in rules:
        active.setdefault(rule["type"], []).append(rule.get("parameters") or {})
    for kind, settings in wanted["rules on main"].items():
        if kind not in active:
            expect(f"main, rule {kind}", "on", "off")
            continue
        for name, allowed in settings.items():
            for rule in active[kind]:
                if rule.get(name) not in allowed:
                    expect(f"main, {kind}, {name}", " or ".join(map(str, allowed)), rule.get(name))
    for name in wanted["optional on main"]:
        if not any(rule.get(name) for rule in active.get("pull_request", [])):
            optional.append(f"main, pull_request, {name}: off")

    checks = {
        check["context"]: check.get("integration_id")
        for rule in active.get("required_status_checks", [])
        for check in rule["required_status_checks"]
    }
    for name in wanted["required checks"]:
        if name not in checks:
            expect(f"main, required check {name!r}", "required", "not required")
        else:
            expect(f"main, required check {name!r}, app", ACTIONS_APP, checks[name])
    for name in checks:
        if name not in wanted["required checks"]:
            expect(f"main, required check {name!r}", "not in the list", "required")

    entries, rulesets = api.pages("rulesets"), {rule["ruleset_id"]: None for rule in rules}
    for title, target, ref in (("branches", "branch", "refs/heads/v*"), ("tags", "tag", "refs/tags/v*")):
        found_here = covering(api, entries, target, ref)
        rulesets.update(found_here)
        kinds = {rule["type"] for ruleset in found_here.values() for rule in ruleset["rules"]}
        for kind in wanted[f"rules on v* {title}"]:
            if kind not in kinds:
                expect(f"{title} v*, rule {kind}", "on", "off")

    for number, ruleset in rulesets.items():
        ruleset = ruleset or api.get(f"rulesets/{number}")
        actors = ruleset.get("bypass_actors")
        expect(f"ruleset {ruleset['name']!r}, bypass list", "empty", "empty" if actors == [] else "not readable"
               if actors is None else ", ".join(f"{actor['actor_type']} ({actor['bypass_mode']})" for actor in actors))

    name = wanted["environment"]["name"]
    status, environment = api.call("GET", f"environments/{quote(name, safe='')}", allow=(404,))
    if status == 404:
        expect(f"environment {name}", "present", "not there")
    else:
        policy, allowed = environment.get("deployment_branch_policy"), ["every branch and tag"]
        if policy and policy["protected_branches"]:
            allowed = ["every protected branch"]
        elif policy:
            entries = api.pages(
                f"environments/{quote(name, safe='')}/deployment-branch-policies", key="branch_policies"
            )
            allowed = sorted(f"{entry.get('type', 'branch')} {entry['name']}" for entry in entries)
        expect(f"environment {name}, allowed", wanted["environment"]["allowed"], allowed)

    token = api.get("actions/permissions/workflow")
    for name, value in wanted["workflow token"].items():
        expect(f"workflow token, {name}", value, token.get(name))
    return found, optional


def main(repo, path=os.path.join(os.path.dirname(__file__), "wanted-settings.json")):
    with open(path, encoding="utf-8") as file:
        found, optional = differences(Api(repo=repo), json.load(file))
    print("\n".join(found) or "Everything is as wanted.")
    if optional:
        print("\nOptional:\n" + "\n".join(optional))
    return 1 if found else 0


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
