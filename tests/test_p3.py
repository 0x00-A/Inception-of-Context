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

    def test_prompt_for_commit_flag(self):
        from p3.loop import prompt_for
        without_commit = prompt_for("add health", "app.py", "original", "", "")
        self.assertNotIn("commit_message", without_commit)

        with_commit = prompt_for("add health", "app.py", "original", "", "", commit=True)
        self.assertIn('"commit_message":"concise git commit message"', with_commit)
        self.assertIn('Include a concise, descriptive "commit_message"', with_commit)

    def test_validate_patch_preserves_commit_message(self):
        patch_data = {
            "summary": "add feature",
            "commit_message": "feat: add feature",
            "files": [{"path": "app.py", "op": "modify", "content": self.original}]
        }
        validated, _ = validate_patch(patch_data, self.root)
        self.assertEqual(validated.get("commit_message"), "feat: add feature")

    def test_git_commit_on_successful_patch(self):
        import subprocess
        # Initialize git repo in self.root
        subprocess.run(["git", "init"], cwd=self.root, capture_output=True, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=self.root, capture_output=True, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.root, capture_output=True, check=True)
        # Commit original state
        subprocess.run(["git", "add", "app.py", "ioc.config.yml"], cwd=self.root, capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=self.root, capture_output=True, check=True)

        # Create an unrelated untracked file to verify only touched files are staged/committed
        (self.root / "unrelated.txt").write_text("untracked", encoding="utf-8")

        patch_data = {
            "summary": "update hello",
            "commit_message": "feat: update hello greeting",
            "files": [{"path": "app.py", "op": "modify", "content": "def hello():\n    return 'committed'\n"}]
        }
        result = run_patch_loop("update greeting", self.root, "app.py", lambda _: json.dumps(patch_data), commit=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("commit", result)
        self.assertTrue(result["commit"]["committed"])
        self.assertEqual(result["commit"]["message"], "feat: update hello greeting")
        self.assertTrue(result["commit"]["hash"])

        # Check that unrelated.txt is still untracked
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True, text=True, check=True)
        self.assertIn("?? unrelated.txt", status.stdout)

    def test_git_commit_failure_handled_gracefully(self):
        # self.root is not a git repo
        patch_data = {
            "summary": "update hello",
            "commit_message": "feat: update hello greeting",
            "files": [{"path": "app.py", "op": "modify", "content": "def hello():\n    return 'committed'\n"}]
        }
        result = run_patch_loop("update greeting", self.root, "app.py", lambda _: json.dumps(patch_data), commit=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("commit", result)
        self.assertFalse(result["commit"]["committed"])
        self.assertIn("Not a git repository", result["commit"]["error"])


if __name__ == "__main__":
    unittest.main()
