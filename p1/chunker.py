"""Split Python by definitions and other text into bounded chunks using regex."""
import ast
from pathlib import Path
import re


def chunk_generic(path, source, max_chars=3000):
    """Use simple format boundaries, then cap the size of each section."""
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")

    suffix = Path(path).suffix.lower()
    if suffix in {".yaml", ".yml"}:
        # Top-level keys keep their indented settings together.
        boundary = r"^(?:[\w.-]+|'[^'\r\n]+'|\"[^\"\r\n]+\")[ \t]*:"
    elif suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}:
        # Unindented declarations are a useful approximation of top-level code.
        boundary = r"^(?:export[ \t]+(?:default[ \t]+)?)?(?:async[ \t]+)?(?:function|class|const|let|var|interface|type|enum)\b"
    elif suffix in {".md", ".markdown"}:
        boundary = r"^#{1,6}[ \t]+"
    else:
        # Unknown formats: start a new section after a blank line.
        boundary = r"(?<=\n)[ \t]*\r?\n"

    chunks = []
    line = 1
    # A lookahead preserves the key, declaration or heading in the next section.
    for text in re.split(r"(?=" + boundary + r")", source, flags=re.MULTILINE):
        for start in range(0, len(text), max_chars):
            piece = text[start:start + max_chars]
            newlines = piece.count("\n")
            if piece.strip():
                chunks.append({"kind": "text", "name": "file",
                               "start_line": line,
                               "end_line": line + newlines - int(piece.endswith("\n")),
                               "text": piece})
            line += newlines
    return chunks


def chunk_file(path, source):
    lines = source.splitlines(keepends=True)
    chunks = []

    def add(kind, name, start, end):
        text = "".join(lines[start - 1:end])
        if text.strip():
            chunks.append({"kind": kind, "name": name, "start_line": start,
                           "end_line": end, "text": text})

    if Path(path).suffix.lower() != ".py":
        return chunk_generic(path, source)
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
