"""Small Python AST chunker for Lesson 7 (Python + small config files)."""
import ast
from pathlib import Path

DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
CONFIG_EXTENSIONS = {".json", ".yaml", ".yml", ".toml", ".ini"}


def _start(node):
    """The def/class lineno excludes decorator lines; include them."""
    decorators = getattr(node, "decorator_list", [])
    return min([node.lineno] + [d.lineno for d in decorators])


def _make_chunk(kind, symbol, start, end, content):
    return {
        "kind": kind,
        "symbol": symbol,
        "start_line": start,
        "end_line": end,
        "text": content.strip(),
    }


def chunk_python(source):
    """Chunk definitions plus module-level code without fixed token sizes."""
    lines = source.splitlines()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        # Starter fallback: index broken Python as one file-level block.
        # A production version should add a regex/tree-sitter fallback.
        return [_make_chunk("unparsed_python", "__file__", 1,
                            max(1, len(lines)), source)] if source.strip() else []

    chunks = []
    # This finds all top-level statements that are not classes/functions
    # It groups them into one module chunk
    module_nodes = [n for n in tree.body if not isinstance(n, DEFINITIONS)]
    if module_nodes:
        module_text = "\n\n".join(
            ast.get_source_segment(source, n) or "" for n in module_nodes
        )
        if module_text.strip():
            chunks.append(_make_chunk(
                "module", "__module__", module_nodes[0].lineno,
                module_nodes[-1].end_lineno, module_text
            ))

    class ScopeVisitor(ast.NodeVisitor):
        def __init__(self):
            self.scope = []  # (kind, name) pairs

        def qualified(self, name):
            return ".".join([*(name for _, name in self.scope), name])

        def visit_ClassDef(self, node):
            qualname = self.qualified(node.name)
            start = _start(node)
            # Class outline: header, docstring/class attributes, member names.
            # Deliberately avoid embedding every method twice.
            header_end = min((_start(s) for s in node.body),
                             default=node.end_lineno + 1) - 1
            header = "\n".join(lines[start - 1:header_end])
            class_level = [
                ast.get_source_segment(source, s) or ""
                for s in node.body if not isinstance(s, DEFINITIONS)
            ]
            members = [s.name for s in node.body if isinstance(s, DEFINITIONS)]
            text = "\n".join([
                header,
                *class_level,
                "Members: " + ", ".join(members) if members else "",
            ])
            chunks.append(_make_chunk("class", qualname, start, node.end_lineno, text))
            self.scope.append(("class", node.name))
            for child in node.body:
                self.visit(child)
            self.scope.pop()

        def visit_FunctionDef(self, node):
            qualname = self.qualified(node.name)
            start = _start(node)
            kind = "method" if self.scope and self.scope[-1][0] == "class" else "function"
            chunks.append(_make_chunk(kind, qualname, start,
                                      node.end_lineno,
                                      "\n".join(lines[start - 1:node.end_lineno])))
            self.scope.append(("function", node.name))
            for child in node.body:
                self.visit(child)
            self.scope.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

    visitor = ScopeVisitor()
    for item in tree.body:
        if isinstance(item, DEFINITIONS):
            visitor.visit(item)
    return chunks


def chunk_file(path, source):
    if path.suffix == ".py":
        return chunk_python(source)
    if path.suffix in CONFIG_EXTENSIONS and source.strip():
        return [_make_chunk("config", path.name, 1,
                            max(1, len(source.splitlines())), source)]
    return []
