"""Split Python by definitions; keep other text files as one block."""
import ast
from pathlib import Path


def chunk_file(path, source):
    lines = source.splitlines(keepends=True)
    chunks = []

    def add(kind, name, start, end):
        text = "".join(lines[start - 1:end])
        if text.strip():
            chunks.append({"kind": kind, "name": name, "start_line": start,
                           "end_line": end, "text": text})

    if Path(path).suffix.lower() != ".py":
        add("text", "file", 1, len(lines))
        return chunks
    try:
        tree = ast.parse(source)
    except SyntaxError:
        # A half-written file should not stop the watcher.
        add("unparsed_python", "file", 1, len(lines))
        return chunks

    definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

    def start(node):
        return min([node.lineno] + [d.lineno for d in node.decorator_list])

    def visit(node, scope="", parent_kind=""):
        if isinstance(node, definitions):
            name = f"{scope}.{node.name}" if scope else node.name
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            if kind == "function" and parent_kind == "class":
                kind = "method"
            add(kind, name, start(node), node.end_lineno)
            scope, parent_kind = name, kind
        for child in ast.iter_child_nodes(node):
            visit(child, scope, parent_kind)

    visit(tree)
    # Keep imports, settings, comments and code between top-level definitions.
    cursor = 1
    for node in tree.body:
        if isinstance(node, definitions):
            add("module", "module", cursor, start(node) - 1)
            cursor = node.end_lineno + 1
    add("module", "module", cursor, len(lines))
    return chunks
