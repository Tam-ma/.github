"""Show which settings of a repository differ from the wanted ones. Changes nothing.

Usage: GH_TOKEN=$(gh auth token) python3 scripts/show_settings.py owner/repository
"""
import json
import os
import sys
from urllib.parse import quote

from common import Api

ACTIONS_APP = 15368


def differences(api, wanted):
    """Return the differences as lines of text. Only reads."""
    found = []

    def expect(name, want, have):
        if want != have:
            found.append(f"{name}: wanted {want}, is {have}")

    active = {}
    for rule in api.pages("rules/branches/main"):
        active.setdefault(rule["type"], []).append(rule.get("parameters") or {})
    for kind, settings in wanted["rules on main"].items():
        if kind not in active:
            found.append(f"main, rule {kind}: missing")
            continue
        for name, allowed in settings.items():
            for rule in active[kind]:
                if rule.get(name) not in allowed:
                    found.append(f"main, {kind}, {name}: wanted {allowed}, is {rule.get(name)}")

    checks = {
        check["context"]: check.get("integration_id")
        for rule in active.get("required_status_checks", [])
        for check in rule["required_status_checks"]
    }
    for name in wanted["required checks"]:
        if name not in checks:
            found.append(f"main, required check {name!r}: missing")
        else:
            expect(f"main, required check {name!r}, app", ACTIONS_APP, checks[name])

    kinds = set()
    for entry in api.pages("rulesets"):
        if entry["target"] == "tag" and entry["enforcement"] == "active":
            ruleset = api.get(f"rulesets/{entry['id']}")
            names = ruleset["conditions"]["ref_name"]
            if {"refs/tags/v*", "~ALL"} & set(names["include"]) and not names["exclude"]:
                kinds |= {rule["type"] for rule in ruleset["rules"]}
    for kind in wanted["rules on v* tags"]:
        if kind not in kinds:
            found.append(f"tags v*, rule {kind}: missing")

    name = wanted["environment"]["name"]
    status, environment = api.call("GET", f"environments/{quote(name, safe='')}", allow=(404,))
    if status == 404:
        found.append(f"environment {name}: missing")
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
    return found


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with open(os.path.join(os.path.dirname(__file__), "wanted-settings.json"), encoding="utf-8") as file:
        lines = differences(Api(repo=sys.argv[1]), json.load(file))
    print("\n".join(lines) or "Everything is as wanted.")
    sys.exit(1 if lines else 0)
