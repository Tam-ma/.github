import json
import unittest

import fake  # noqa: F401  (sets the path)
from checks_change import code, read_jobs, sentence

OLD = "name: Checks\non:\n  merge_group:\njobs:\n  a:\n    uses: ./a.yml\n\n  b: # second\n    uses: ./b.yml\n"
SETTINGS = {"jobs": ["a", "b"]}


def say(workflow=OLD, settings=SETTINGS):
    settings = settings if settings is None or isinstance(settings, str) else json.dumps(settings)
    return sentence((OLD, json.dumps(SETTINGS)), (workflow, settings), "https://example.invalid/x", ("checks.yml", "judge.json"))


class Sentence(unittest.TestCase):
    def test_added_removed_and_changed_checks(self):
        new = OLD.replace("  a:\n    uses: ./a.yml\n", "").replace("./b.yml", "./other.yml") + "  c:\n    uses: ./c.yml\n"
        text = say(new)
        self.assertIn("checks added: `c`; checks removed: `a`; checks changed: `b`.", text)
        self.assertIn("[checks.yml](https://example.invalid/x#diff-", text)
        self.assertNotIn("judge.json", text)

    def test_other_parts(self):
        self.assertIn("something outside the jobs changed", say(OLD.replace("merge_group", "push")))
        text = say(settings={"jobs": ["b", "c / d"], "approval": None})
        self.assertIn("expected jobs added: `c / d`; expected jobs removed: `a`; settings added: `approval`", text)
        self.assertIn("order", say(OLD + "\n"))

    def test_what_can_not_be_listed_is_said(self):
        for workflow in (None, "", "jobs: {a: {uses: x}}\n", '"jobs":\n  a:\n    uses: x\n', OLD + "jobs:\n  c:\n    uses: x\n",
                         OLD + "  'c':\n    uses: x\n", OLD + "  c: {uses: x}\n", OLD + "  a:\n    uses: x\n",
                         "jobs:\n    a:\n        uses: x\n", OLD + "\tx\n"):
            self.assertIn("can't be listed here", say(workflow), workflow)
        for settings in (None, "x", "[]", {}, {"jobs": 1}, {"jobs": [{}]}):
            self.assertIn("can't be listed here", say(settings=settings), settings)

    def test_names_are_shown_as_code_on_one_line(self):
        for name, shown in (("a`b", "`a?b`"), ("a\n# b", "`a?# b`"), ("a\u202eb", "`a?b`"), ("a\u2028b", "`a?b`"),
                            ("[x](y) <b>@z", "`[x](y) <b>@z`"), ("", "`?`"), ("x" * 200, "`" + "x" * 100 + "`")):
            self.assertEqual(code(name), shown)
        text = say(settings={"jobs": ["a", "b", "`](x)\n::y"]})
        self.assertIn("`?](x)?::y`", text)
        self.assertEqual(len(text.splitlines()), 1)

    def test_long_lists_are_cut(self):
        self.assertIn(" and 5 more", say(settings={"jobs": ["a", "b", *map(str, range(25))]}))

    def test_reads_the_usual_layout(self):
        jobs, other = read_jobs(OLD)
        self.assertEqual((list(jobs), other), (["a", "b"], ["name: Checks", "on:", "  merge_group:", "jobs:"]))
