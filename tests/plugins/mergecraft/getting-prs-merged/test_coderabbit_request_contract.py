"""Two narrow checks on what the merge procedure says about CodeRabbit.

The first check reads the "CodeRabbit request" section of `getting-prs-merged`
and confirms that every code span that directly follows the word `select` (any
case, then whitespace), after whitespace normalization, is exactly
`@coderabbitai review` or `@coderabbitai full review`, and both occur. Other
phrasings ("selects", "selected", "post", "use") are outside this check and
settled by review. The second confirms that the released instruction to
request `@coderabbitai approve` is absent from the procedure. Whether the
section directs a forbidden command anywhere else is settled by review, not by
this file.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[4]
SKILL = REPOSITORY / "plugins/mergecraft/skills/getting-prs-merged/SKILL.md"

REVIEW = "@coderabbitai review"
FULL_REVIEW = "@coderabbitai full review"
SELECTION = re.compile(r"\bselect\s+`([^`]*)`?", re.I)

# The wording that shipped before this correction.
RELEASED_WORDING = (
    "When the diff is already clean and CodeRabbit approval is the only "
    "remaining branch-protection gate, request approval with the documented "
    "top-level command `@coderabbitai approve` rather than another review; "
    "CodeRabbit submits that approval only when the repository enables "
    "`reviews.request_changes_workflow`."
)


def normalize(text: str) -> str:
    return " ".join(text.split())


def request_section() -> str:
    skill = SKILL.read_text(encoding="utf-8")
    match = re.search(r"^## CodeRabbit request\n(.*?)(?=^## )", skill, re.S | re.M)
    assert match, "the procedure has no CodeRabbit request section"
    return match.group(1)


class ForbiddenCommandTests(unittest.TestCase):
    def test_the_released_approval_instruction_is_absent(self):
        self.assertNotIn(
            normalize(RELEASED_WORDING), normalize(SKILL.read_text(encoding="utf-8"))
        )


class SelectionTests(unittest.TestCase):
    def test_select_phrases_name_only_review_and_full_review(self):
        self.assertEqual(
            {REVIEW, FULL_REVIEW}, set(SELECTION.findall(normalize(request_section())))
        )


if __name__ == "__main__":
    unittest.main()
