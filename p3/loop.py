"""Generate, check, apply, validate, and roll back small JSON patches."""
from __future__ import annotations

import ast
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys

class PatchError(ValueError):
    """A patch is unsafe or does not match the required JSON shape."""


@dataclass
class Change:
    path: Path
    relative: str
    op: str
    content: str


@dataclass
class Snapshot:
    content: bytes
    mode: int


def target_path(root: Path, relative: str) -> Path:
    """Resolve one relative path and refuse paths outside the target project."""
    if not isinstance(relative, str) or not relative.strip():
        raise PatchError("Every patch file needs a non-empty relative path.")
    requested = Path(relative)
    if requested.is_absolute():
        raise PatchError("Patch paths must be relative to the target project.")
    unresolved = root / requested
    for parent in (unresolved, *unresolved.parents):
        if parent.is_symlink():
            raise PatchError(f"Patch paths cannot use symlinks: {relative}")
        if parent == root:
            break
    path = unresolved.resolve()
    try:
        path.relative_to(root)
    except ValueError as error:
        raise PatchError(f"Patch path is outside the target project: {relative}") from error
    return path


def is_stub_python(source: str) -> bool:
    """Return True if any Python function has only pass, ..., or return None."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False  # The validation command reports syntax errors clearly.
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = node.body[:]
        if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body = body[1:]  # A docstring does not make a stub useful.
        if len(body) != 1:
            continue
        statement = body[0]
        ellipsis = (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)
                    and statement.value.value is Ellipsis)
        returns_none = (isinstance(statement, ast.Return) and
                        (statement.value is None or
                         isinstance(statement.value, ast.Constant) and statement.value.value is None))
        if isinstance(statement, ast.Pass) or ellipsis or returns_none:
            return True
    return False


def validate_patch(data: object, root: Path) -> tuple[dict, list[Change]]:
    """Validate the JSON contract and all six required hard refusals."""
    if not isinstance(data, dict) or not isinstance(data.get("summary"), str):
        raise PatchError("Patch must be an object with a string summary.")
    files = data.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= 3:
        raise PatchError("A patch must touch between one and three files.")

    changes, public_files, seen = [], [], set()
    for item in files:
        if not isinstance(item, dict):
            raise PatchError("Each item in files must be an object.")
        op, content = item.get("op"), item.get("content")
        if op not in {"create", "modify", "delete"}:
            raise PatchError("Each operation must be create, modify, or delete.")
        if not isinstance(content, str):
            raise PatchError("Each file content value must be a string.")
        path = target_path(root, item.get("path"))
        relative = path.relative_to(root).as_posix()
        if relative in seen:
            raise PatchError(f"A patch may only mention {relative} once.")
        seen.add(relative)

        exists = path.exists()
        if op == "create" and exists:
            raise PatchError(f"Cannot create an existing file: {relative}")
        if op in {"modify", "delete"} and not path.is_file():
            raise PatchError(f"Can only {op} an existing file: {relative}")
        if op in {"create", "modify"}:
            if "--- file:" in content.lower():
                raise PatchError(f"Retrieval marker leaked into {relative}.")
            if path.suffix == ".py" and is_stub_python(content):
                raise PatchError(f"Stub function body in {relative}.")
        if op == "modify":
            old = path.read_bytes()
            if old and content.strip() in {"", "None", "null"}:
                raise PatchError(f"Cannot empty non-empty file: {relative}")
            if old and len(content.encode("utf-8")) < len(old) * 0.4:
                raise PatchError(f"Cannot shrink {relative} by more than 60%.")

        changes.append(Change(path, relative, op, content))
        public_files.append({"path": relative, "op": op, "content": content})
    validated = {"summary": data["summary"], "files": public_files}
    if isinstance(data.get("commit_message"), str) and data["commit_message"].strip():
        validated["commit_message"] = data["commit_message"].strip()
    return validated, changes


def snapshot(changes: list[Change]) -> tuple[dict[Path, Snapshot], set[Path]]:
    """Save every existing touched file before any write happens."""
    before, created = {}, set()
    for change in changes:
        if change.path.exists():
            before[change.path] = Snapshot(change.path.read_bytes(),
                                           stat.S_IMODE(change.path.stat().st_mode))
        elif change.op == "create":
            created.add(change.path)
    return before, created


def write_temp(path: Path, content: bytes, mode: int | None = None) -> Path:
    temporary = path.with_name(path.name + ".ioc.tmp")
    if temporary.exists():
        raise PatchError(f"Temporary file already exists: {temporary.name}")
    temporary.write_bytes(content)
    if mode is not None:
        os.chmod(temporary, mode)
    return temporary


def apply_changes(changes: list[Change], before: dict[Path, Snapshot], created_dirs: set[Path]) -> None:
    """Stage every replacement first, then replace files only when all are ready."""
    temporary = []
    try:
        for change in changes:
            if change.op == "delete":
                continue
            parent = change.path.parent
            while parent.exists() is False:
                created_dirs.add(parent)
                parent = parent.parent
            change.path.parent.mkdir(parents=True, exist_ok=True)
            old = before.get(change.path)
            temporary.append((write_temp(change.path, change.content.encode("utf-8"),
                                         old.mode if old else None), change.path))
        for temp, path in temporary:
            os.replace(temp, path)
        for change in changes:
            if change.op == "delete":
                change.path.unlink()
    except Exception:
        for temp, _ in temporary:
            temp.unlink(missing_ok=True)
        raise


def restore(before: dict[Path, Snapshot], created: set[Path], created_dirs: set[Path]) -> None:
    """Restore the files and directories exactly as they were before an attempt."""
    for path, saved in before.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = write_temp(path, saved.content, saved.mode)
        os.replace(temp, path)
    for path in created:
        if path.exists():
            path.unlink()
    for directory in sorted(created_dirs, key=lambda item: len(item.parts), reverse=True):
        directory.rmdir()  # It is only ours; non-empty means something else changed it.


def validation_command(root: Path, files: list[str]) -> list[str]:
    """Read the optional target-root command, or use Python compilation."""
    config = root / "ioc.config.yml"
    if not config.exists():
        return [sys.executable, "-m", "py_compile", *files]
    try:
        text = config.read_text(encoding="utf-8")
        match = re.search(r"^\s*command\s*:\s*(.*?)\s*$", text, re.MULTILINE)
        command = match.group(1).strip() if match else ""
        if len(command) >= 2 and command[0] == command[-1] and command[0] in "\"'":
            command = command[1:-1]
        if not isinstance(command, str) or not command.strip():
            raise ValueError("validation.command must be a non-empty string")
    except (OSError, ValueError) as error:
        raise PatchError(f"Cannot read ioc.config.yml: {error}") from error
    arguments = []
    for word in shlex.split(command):
        if word == "{files}":
            arguments.extend(files)
        else:
            arguments.append(word.replace("{file}", files[0] if files else ""))
    return arguments


def validate(root: Path, changes: list[Change]) -> tuple[bool, str]:
    """Run the configured command over changed (not deleted) files."""
    files = [change.relative for change in changes if change.op != "delete"]
    if not files:
        return True, "No remaining files need validation."
    try:
        completed = subprocess.run(validation_command(root, files), cwd=root,
                                   text=True, capture_output=True, check=False)
    except (OSError, PatchError) as error:
        return False, str(error)
    output = (completed.stdout + completed.stderr).strip()
    return completed.returncode == 0, output or "Validation succeeded."


def prompt_for(intent: str, target: str, source: str, context: str, feedback: str,
               commit: bool = False) -> str:
    """Keep the model instruction small and require complete replacement content."""
    shape = (
        f'{{"summary":"short description","commit_message":"concise git commit message",'
        f'"files":[{{"path":"{target}","op":"modify","content":"complete file text"}}]}}'
        if commit else
        f'{{"summary":"short description","files":[{{"path":"{target}","op":"modify","content":"complete file text"}}]}}'
    )
    commit_rule = '- Include a concise, descriptive "commit_message" explaining the change.\n' if commit else ""
    prompt = f"""Return only JSON with this exact shape:
{shape}

The allowed operations are create, modify, and delete. Paths must be relative.
Do not include retrieval labels such as --- File: in generated file content.

IMPORTANT RULES FOR FILE CONTENT:
- The "content" field must contain raw source code only.
- Never wrap source code in Markdown fences such as ```python or ```.
- Do not include explanations, comments outside the code, or formatting markers.
- The content must be valid code that can be written directly to the target file.
- Return the complete updated file, preserving existing functionality.
- Ensure the final response is valid JSON with properly escaped newlines and quotes.
- Respect the indentation style of the target language and existing file.
- If the existing code uses spaces, use spaces. If it uses tabs, use tabs.
- Preserve the existing indentation width (e.g., 2 or 4 spaces).
- Never mix tabs and spaces for indentation.
- Ensure all generated code follows the language's indentation rules.
{commit_rule}
USER INTENT:
{intent}

CURRENT TARGET ({target}):
{source}
"""
    if context:
        prompt += f"\nRELATED CODE (reference only; never copy its labels):\n{context}\n"
    if feedback:
        prompt += f"\nPREVIOUS ATTEMPT FAILED:\n{feedback}\n"
    return prompt


def git_commit(root: Path, files: list[str], message: str) -> dict:
    """Stage and commit only touched files. If it fails, report without raising."""
    if not files:
        return {"committed": False, "error": "No files to commit."}
    try:
        probe = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"],
                               cwd=root, capture_output=True, text=True, check=False)
        if probe.returncode != 0:
            return {"committed": False, "error": "Not a git repository."}

        add = subprocess.run(["git", "add", "-A", "--", *files],
                             cwd=root, capture_output=True, text=True, check=False)
        if add.returncode != 0:
            return {"committed": False, "error": (add.stdout + add.stderr).strip()}

        git_cmd = ["git"]
        name_check = subprocess.run(["git", "config", "user.name"], cwd=root,
                                    capture_output=True, text=True, check=False)
        if not name_check.stdout.strip():
            git_cmd.extend(["-c", "user.name=IoC Assistant", "-c", "user.email=ioc@local"])

        commit = subprocess.run(
            [*git_cmd, "commit", "-m", message, "--", *files],
            cwd=root, capture_output=True, text=True, check=False
        )
        if commit.returncode != 0:
            return {"committed": False, "error": (commit.stdout + commit.stderr).strip()}

        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             cwd=root, capture_output=True, text=True, check=False)
        short_hash = rev.stdout.strip() if rev.returncode == 0 else ""
        return {"committed": True, "hash": short_hash, "message": message}
    except Exception as error:
        return {"committed": False, "error": str(error)}


def run_patch_loop(intent: str, root: Path, target_file: str, generate, context: str = "",
                   commit: bool = False) -> dict:
    """Run at most three attempts; each failed attempt is restored before retrying."""
    root = root.resolve()
    if not root.is_dir():
        raise PatchError("Target project does not exist.")
    selected = target_path(root, target_file)
    if not selected.is_file():
        raise PatchError(f"Target file does not exist: {target_file}")
    selected_relative = selected.relative_to(root).as_posix()
    attempts, feedback = [], ""
    for number in range(1, 4):
        try:
            source = selected.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, PatchError) as error:
            raise PatchError(f"Cannot read target file: {error}") from error
        raw = generate(prompt_for(intent, selected_relative, source, context, feedback, commit=commit))
        record = {"attempt": number}
        try:
            patch, changes = validate_patch(json.loads(raw), root)
            record["patch"] = patch
            record["sanity"] = "passed"
        except (TypeError, json.JSONDecodeError, PatchError) as error:
            feedback = f"Sanity check failed: {error}"
            record["error"] = feedback
            attempts.append(record)
            continue

        before, created = snapshot(changes)
        created_dirs = set()
        try:
            apply_changes(changes, before, created_dirs)
            passed, output = validate(root, changes)
            record["validation"] = {"passed": passed, "output": output}
            if passed:
                attempts.append(record)
                changed = [change.relative for change in changes]
                result = {"status": "success", "attempts": attempts, "patch": patch,
                          "changed_files": changed}
                if commit:
                    commit_msg = patch.get("commit_message") or patch.get("summary") or intent
                    result["commit"] = git_commit(root, changed, commit_msg)
                return result
            feedback = f"Validation failed:\n{output}"
        except Exception as error:
            feedback = f"Apply failed: {error}"
            record["error"] = feedback
        finally:
            if "validation" not in record or not record["validation"]["passed"]:
                try:
                    restore(before, created, created_dirs)
                except OSError as error:
                    feedback += f" Rollback failed: {error}"
        attempts.append(record)
    return {"status": "failed", "reason": "Validation did not pass after three attempts.",
            "attempts": attempts}
