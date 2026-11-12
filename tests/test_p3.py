"""Part 3 safety checks, retry behaviour, and exact rollback."""
import json
from pathlib import Path
import tempfile
import unittest

from p3.loop import PatchError, run_patch_loop, validate_patch


class PatchLoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="p3-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = self.root / "app.py"
        self.original = "def hello():\n    return 'hello'\n"
        self.app.write_text(self.original, encoding="utf-8")
        (self.root / "ioc.config.yml").write_text(
            'validation:\n  command: "python -m py_compile {files}"\n', encoding="utf-8")

    def patch(self, content, path="app.py", op="modify"):
        return {"summary": "test", "files": [{"path": path, "op": op, "content": content}]}

    def test_hard_refusals_and_path_containment(self):
        cases = [
            self.patch(self.original, "app.py", "create"),
            self.patch("", "app.py"),
            self.patch("x", "app.py"),
            self.patch("def blank() -> None:\n    pass\n", "new.py", "create"),
            self.patch("# --- File: app.py\n" + self.original),
            self.patch("x = 1\n", "../outside.py", "create"),
            {"summary": "many", "files": [
                {"path": f"new{i}.py", "op": "create", "content": "x = 1\n"}
                for i in range(4)]},
            self.patch("x = 1\n", "missing.py", "modify"),
            self.patch("x = 1\n", "app.py", "unknown"),
        ]
        for data in cases:
            with self.subTest(data=data), self.assertRaises(PatchError):
                validate_patch(data, self.root)

    def test_failed_attempt_is_restored_before_retry(self):
        bad = self.patch("def hello()\n    return 'bad'\n")
        good = self.patch("def hello():\n    return 'patched'\n")
        replies = iter([json.dumps(bad), json.dumps(good)])
        prompts = []

        def generate(prompt):
            prompts.append(prompt)
            return next(replies)

        result = run_patch_loop("change greeting", self.root, "app.py", generate)
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["attempts"]), 2)
        self.assertIn("return 'patched'", self.app.read_text(encoding="utf-8"))
        self.assertIn(self.original, prompts[1])
        self.assertNotIn("return 'bad'", prompts[1])

    def test_three_failures_restore_every_touched_file(self):
        (self.root / "check.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
        (self.root / "ioc.config.yml").write_text(
            'validation:\n  command: "python check.py"\n', encoding="utf-8")
        patch = {"summary": "change two files", "files": [
            {"path": "app.py", "op": "modify", "content": "def hello():\n    return 'changed'\n"},
            {"path": "new.py", "op": "create", "content": "value = 1\n"},
        ]}
        result = run_patch_loop("always fail", self.root, "app.py", lambda _: json.dumps(patch))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["attempts"]), 3)
        self.assertEqual(self.app.read_text(encoding="utf-8"), self.original)
        self.assertFalse((self.root / "new.py").exists())
        self.assertFalse((self.root / "app.py.ioc.tmp").exists())


if __name__ == "__main__":
    unittest.main()
