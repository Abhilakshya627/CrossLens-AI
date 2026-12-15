import ast
import re
import unittest
from pathlib import Path

from crosslens import labels


ROOT = Path(__file__).resolve().parents[1]
# States of a conversation being deleted, not verdicts.
CONVERSATION_STATES = {"ACTIVE", "DELETING", "DELETED", "NOT_FOUND"}
ALLOWED = {*labels.LABELS, labels.ANSWERED, *CONVERSATION_STATES}
OLD_LABELS = ("EVIDENCE_FOUND", "NO_DOCUMENTS", "Evidence found", "SUPPORTED", "NOT VERIFIED")
UPPERCASE = re.compile(r"[A-Z]{2,}(?:[ _][A-Z]+)*")


def mentions_status(node):
    """True for names such as status, det_result.status, row["status"] and x.get("label")."""
    if isinstance(node, ast.Call):
        return any(mentions_status(child) for child in (*node.args, node.func))
    name = getattr(node, "id", getattr(node, "attr", getattr(node, "value", None)))
    if isinstance(node, ast.Subscript):
        name = getattr(node.slice, "value", None)
    return isinstance(name, str) and bool(re.search(r"status|label|outcome", name, re.IGNORECASE))


def status_strings(source):
    for node in ast.walk(ast.parse(source)):
        values = []
        if isinstance(node, ast.Dict):
            values = [v for k, v in zip(node.keys, node.values) if k is not None and mentions_status(k)]
        elif isinstance(node, ast.keyword) and node.arg and re.search("status|label", node.arg):
            values = [node.value]
        elif isinstance(node, ast.Assign) and any(mentions_status(target) for target in node.targets):
            values = [node.value]
        elif isinstance(node, ast.Compare) and any(mentions_status(n) for n in (node.left, *node.comparators)):
            values = [node.left, *node.comparators]
        for value in values:
            for child in ast.walk(value):
                if isinstance(child, ast.Constant) and isinstance(child.value, str) and UPPERCASE.fullmatch(child.value):
                    yield child.value


class LabelTests(unittest.TestCase):
    def test_the_five_labels(self):
        self.assertEqual(labels.LABELS, (
            "VERIFIED", "PARTIALLY VERIFIED", "CONTRADICTED",
            "INSUFFICIENT EVIDENCE", "REQUIRES HUMAN REVIEW"
        ))

    def test_python_status_strings(self):
        self.assertEqual(list(status_strings('x = {"status": "EVIDENCE_FOUND"}')), ["EVIDENCE_FOUND"])
        self.assertEqual(list(status_strings('if result.status == "MAYBE": pass')), ["MAYBE"])
        for path in (ROOT / "crosslens").rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertEqual(set(status_strings(source)) - ALLOWED, set())
                if path.name != "labels.py":
                    literals = {
                        node.value for node in ast.walk(ast.parse(source))
                        if isinstance(node, ast.Constant) and isinstance(node.value, str)
                    }
                    self.assertEqual(literals & set(labels.LABELS), set())

    def test_web_labels(self):
        script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        listed = re.search(r"const LABELS = \[(.*?)\];", script, re.DOTALL).group(1)
        self.assertEqual(tuple(re.findall(r'"([^"]+)"', listed)), labels.LABELS)
        compared = re.findall(
            r'(?:status|label|outcome)\w*\s*[!=]==?\s*["\']([A-Z][A-Z _]+)["\']', script, re.IGNORECASE
        )
        self.assertEqual({value for value in compared if value.isupper()} - ALLOWED, set())

    def test_old_labels_are_gone(self):
        paths = [ROOT / "README.md", *(ROOT / "web").glob("*.*"), *(ROOT / "docs").glob("*.md"),
                 *(ROOT / "crosslens").rglob("*.py")]
        for path in paths:
            if path.name == "DEVELOPMENT_LOG.md":
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                if "Direct Assessment" in line or "or NOT VERIFIED / INSUFFICIENT EVIDENCE" in line:
                    continue  # chat prompt wording
                for old in OLD_LABELS:
                    self.assertNotRegex(line, rf"\b{old}\b", path.name)


if __name__ == "__main__":
    unittest.main()
