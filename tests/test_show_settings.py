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
    review = {name: True for name in WANTED["optional on main"]}
    main = [{"type": "deletion"}, {"type": "non_fast_forward"}, {"type": "pull_request", "parameters": review},
            {"type": "merge_queue", "parameters": queue},
            {"type": "required_status_checks", "parameters": {"required_status_checks": checks}}]
    return {
        "GET rules/branches/main": [{**rule, "ruleset_id": 2} for rule in main],
        "GET rules/branches/v1.0.1": [{"type": "creation", "ruleset_id": 3}],
        "GET rulesets": [{"id": 1, "target": "tag", "enforcement": "active"},
                         {"id": 2, "target": "branch", "enforcement": "active"},
                         {"id": 3, "target": "branch", "enforcement": "active"}],
        "GET rulesets/1": {"name": "tags", "bypass_actors": [],
                           "conditions": {"ref_name": {"include": ["refs/tags/v*"], "exclude": []}},
                           "rules": [{"type": "deletion"}, {"type": "update"}]},
        "GET rulesets/2": {"name": "main", "bypass_actors": [], "rules": main,
                           "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}},
        "GET rulesets/3": {"name": "names", "bypass_actors": [], "rules": [{"type": "creation"}],
                           "conditions": {"ref_name": {"include": ["refs/heads/v*"], "exclude": []}}},
        "GET environments/production": {"deployment_branch_policy": {"protected_branches": False}},
        "GET environments/production/deployment-branch-policies": {
            "branch_policies": [{"name": "main", "type": "branch"}]},
        "GET actions/permissions/workflow": WANTED["workflow token"],
    }


class Settings(unittest.TestCase):
    def compare(self, change=None):
        api = FakeApi({**good(), **(change or {})})
        found, optional = show_settings.differences(api, WANTED)
        self.assertEqual(api.sent, [])
        return found, optional

    def test_all_as_wanted_and_nothing_sent(self):
        self.assertEqual(self.compare(), ([], []))

    def test_each_difference_is_shown(self):
        table = good()
        table["GET rules/branches/main"][3]["parameters"]["max_entries_to_build"] = 5
        table["GET rules/branches/main"][4]["parameters"]["required_status_checks"].pop()
        table["GET rulesets"] = []
        table["GET rulesets/2"]["bypass_actors"] = [{"actor_type": "OrganizationAdmin", "bypass_mode": "always"}]
        table["GET environments/production"] = {"deployment_branch_policy": None}
        found, _ = self.compare(table)
        text = "\n".join(found)
        for part in ("max_entries_to_build", WANTED["required checks"][-1], "tags v*, rule update", "every branch",
                     "branches v*, rule creation", "bypass list", "OrganizationAdmin"):
            self.assertIn(part, text)
        self.assertTrue(all("differs from wanted" in line for line in found), found)

    def test_a_required_check_that_is_not_in_the_list_is_named(self):
        table = good()
        table["GET rules/branches/main"][4]["parameters"]["required_status_checks"].append(
            {"context": "old check", "integration_id": 15368})
        found, _ = self.compare(table)
        self.assertEqual(len(found), 1)
        self.assertIn("old check", found[0])

    def test_bypass_list_that_can_not_be_read(self):
        table = good()
        del table["GET rulesets/2"]["bypass_actors"]
        found, _ = self.compare(table)
        self.assertEqual(len(found), 1)

    def test_a_rule_for_branch_names_covers_all_of_them(self):
        for include, exclude, enough in (
            (["refs/heads/v*"], [], True), (["~ALL"], [], True), (["refs/heads/x", "refs/heads/v*"], [], True),
            (["refs/heads/v1.0.1"], [], False), (["refs/heads/v1*"], [], False),
            (["refs/heads/v*"], ["refs/heads/v2*"], False), (["refs/tags/v*"], [], False),
        ):
            table = good()
            table["GET rulesets/3"]["conditions"]["ref_name"] = {"include": include, "exclude": exclude}
            found, _ = self.compare(table)
            self.assertEqual([line.split(":")[0] for line in found],
                             [] if enough else ["branches v*, rule creation"], (include, exclude))

    def test_a_rule_that_is_not_active_does_not_count(self):
        table = good()
        table["GET rulesets"][2]["enforcement"] = "evaluate"
        self.assertEqual(len(self.compare(table)[0]), 1)

    def test_reviews_are_optional(self):
        table = good()
        table["GET rules/branches/main"][2]["parameters"] = {}
        found, optional = self.compare(table)
        self.assertEqual((found, len(optional)), ([], 3))

    def test_nothing_set_up(self):
        found, optional = self.compare({
            "GET rules/branches/main": [], "GET rulesets": [],
            "GET environments/production": (404, "")})
        self.assertEqual((len(found), len(optional)), (11, 3))
