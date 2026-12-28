import json
import os
import unittest

from fake import FakeApi
import show_settings

with open(os.path.join(os.path.dirname(show_settings.__file__), "wanted-settings.json"), encoding="utf-8") as file:
    WANTED = json.load(file)


def good():
    queue = {name: values[0] for name, values in WANTED["rules on main"]["merge_queue"].items()}
    checks = [{"context": name, "integration_id": 15368} for name in WANTED["required checks"]]
    return {
        "GET rules/branches/main": [
            {"type": "deletion"}, {"type": "non_fast_forward"}, {"type": "pull_request", "parameters": {}},
            {"type": "merge_queue", "parameters": queue},
            {"type": "required_status_checks", "parameters": {"required_status_checks": checks}}],
        "GET rulesets": [{"id": 1, "target": "tag", "enforcement": "active"}],
        "GET rulesets/1": {"conditions": {"ref_name": {"include": ["refs/tags/v*"], "exclude": []}},
                           "rules": [{"type": "deletion"}, {"type": "update"}]},
        "GET environments/production": {"deployment_branch_policy": {"protected_branches": False}},
        "GET environments/production/deployment-branch-policies": {
            "branch_policies": [{"name": "main", "type": "branch"}]},
        "GET actions/permissions/workflow": WANTED["workflow token"],
    }


class Settings(unittest.TestCase):
    def test_all_as_wanted_and_nothing_sent(self):
        api = FakeApi(good())
        self.assertEqual(show_settings.differences(api, WANTED), [])
        self.assertEqual(api.sent, [])

    def test_each_difference_is_shown(self):
        table = good()
        table["GET rules/branches/main"][3]["parameters"]["max_entries_to_build"] = 5
        table["GET rules/branches/main"][4]["parameters"]["required_status_checks"].pop()
        table["GET rulesets"] = []
        table["GET environments/production"] = {"deployment_branch_policy": None}
        found = "\n".join(show_settings.differences(FakeApi(table), WANTED))
        for part in ("max_entries_to_build", "e2e / result", "tags v*, rule update", "every branch"):
            self.assertIn(part, found)

    def test_nothing_set_up(self):
        table = {**good(), "GET rules/branches/main": [], "GET rulesets": [],
                 "GET environments/production": (404, "")}
        self.assertEqual(len(show_settings.differences(FakeApi(table), WANTED)), 9)
