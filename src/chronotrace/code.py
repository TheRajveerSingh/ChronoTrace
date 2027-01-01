"""Read a repository's Python code and record what uses what.

The code is parsed, never run. Uses are either certain (an import or a name that can be
followed to its definition) or possible (a method called on an object of unknown type, or a
module named in a string).
"""

import ast
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from chronotrace.git import read_files

SCHEMA = """
CREATE OR REPLACE TABLE code_files (
    path TEXT PRIMARY KEY, module TEXT, is_test BOOLEAN, runs_directly BOOLEAN, parsed BOOLEAN
);
CREATE OR REPLACE TABLE code_symbols (
    path TEXT, name TEXT, kind TEXT, line INTEGER, decorated BOOLEAN
);
CREATE OR REPLACE TABLE code_uses (
    path TEXT, line INTEGER, inside TEXT, target_path TEXT, target_name TEXT, how TEXT,
    certain BOOLEAN, text TEXT
);
"""
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+(?::[A-Za-z_][\w.]*)?")


@dataclass(frozen=True)
class Module:
    """A dotted module name. It may be outside the repository."""

    name: str


@dataclass(frozen=True)
class Symbol:
    """Something defined in a file of the repository."""

    path: str
    name: str


@dataclass
class SourceFile:
    path: str
    module: str
    tree: ast.Module
    lines: list[str]
    symbols: dict[str, tuple[str, int, bool]] = field(default_factory=dict)
    bases: dict[str, list[ast.expr]] = field(default_factory=dict)
    imports: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    stars: list[str] = field(default_factory=list)

    @property
    def folder(self) -> str:
        """The file's folder as a dotted name, which relative imports start from."""
        return ".".join(PurePosixPath(self.path).parent.parts)


def is_test(path: str) -> bool:
    parts = PurePosixPath(path).parts
    name = parts[-1]
    in_tests = any(part in ("test", "tests", "testing") for part in parts[:-1])
    return (
        in_tests or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
    )


def _module_name(path: str, packages: set[str]) -> str:
    """The name used to import a file: its path from the outermost package folder.

    Folders inside a package count even if they have no __init__.py.
    """
    parts = list(PurePosixPath(path).with_suffix("").parts)
    folders = range(1, len(parts))
    start = next((i - 1 for i in folders if "/".join(parts[:i]) in packages), len(parts) - 1)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts[start:]) or parts[-1]


def _flat(body: list[ast.stmt]):
    """Module-level statements, including those inside if, try and with blocks."""
    for statement in body:
        yield statement
        if isinstance(statement, (ast.If, ast.Try, ast.TryStar, ast.With)):
            for name in ("body", "orelse", "finalbody"):
                yield from _flat(getattr(statement, name, []))
            for handler in getattr(statement, "handlers", []):
                yield from _flat(handler.body)


def _import_names(file: SourceFile, node: ast.Import | ast.ImportFrom):
    """Yield (local name, module, name in that module or None)."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            # "import a.b" makes the name "a" available; "import a.b as x" makes x mean a.b.
            local = alias.asname or alias.name.split(".")[0]
            yield local, alias.name if alias.asname else local, None
        return
    module = node.module or ""
    if node.level:
        parts = file.folder.split(".") if file.folder else []
        parts = parts[: len(parts) - node.level + 1]
        module = ".".join([*parts, *([module] if module else [])])
    for alias in node.names:
        yield alias.asname or alias.name, module, alias.name


def _targets(node: ast.stmt) -> list[ast.expr]:
    if isinstance(node, ast.Assign):
        return node.targets
    return [node.target] if isinstance(node, ast.AnnAssign) else []


class Code:
    """All the Python files of a repository, and how to follow names between them."""

    def __init__(self, sources: dict[str, bytes]):
        packages = {str(PurePosixPath(p).parent) for p in sources if p.endswith("__init__.py")}
        self.files: dict[str, SourceFile] = {}
        self.unparsed: dict[str, str] = {}
        self.modules: dict[str, list[str]] = defaultdict(list)
        for path, content in sources.items():
            module = _module_name(path, packages)
            try:
                tree = ast.parse(content)
            except (SyntaxError, ValueError, RecursionError):
                self.unparsed[path] = module
                continue
            lines = content.decode("utf-8", errors="replace").splitlines()
            file = SourceFile(path, module, tree, lines)
            self.files[path] = file
            whole = ".".join(PurePosixPath(path).with_suffix("").parts).removesuffix(".__init__")
            for name in {module, whole}:
                self.modules[name].append(path)
            self._define(file)

    def _define(self, file: SourceFile) -> None:
        def add(name: str, kind: str, node) -> None:
            decorated = bool(getattr(node, "decorator_list", []))
            file.symbols.setdefault(name, (kind, node.lineno, decorated))

        for node in _flat(file.tree.body):
            if isinstance(node, FUNCTIONS):
                add(node.name, "function", node)
            elif isinstance(node, ast.ClassDef):
                add(node.name, "class", node)
                file.bases.setdefault(node.name, node.bases)
                for item in _flat(node.body):
                    if isinstance(item, FUNCTIONS):
                        add(f"{node.name}.{item.name}", "method", item)
                    for target in _targets(item):
                        if isinstance(target, ast.Name):
                            add(f"{node.name}.{target.id}", "attribute", item)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for local, module, name in _import_names(file, node):
                    if name == "*":
                        file.stars.append(module)
                    else:
                        file.imports[local] = (module, name)
            for target in _targets(node):
                if isinstance(target, ast.Name):
                    add(target.id, "variable", node)

    def find_module(self, name: str, importer: str) -> str | None:
        """The file for a module name. With several matches, the one nearest the importer."""
        paths = self.modules.get(name)
        if not paths:
            return None
        here = PurePosixPath(importer).parts

        def shared(path: str) -> int:
            pairs = zip(here, PurePosixPath(path).parts, strict=False)
            return next((i for i, (a, b) in enumerate(pairs) if a != b), 0)

        return max(sorted(paths), key=shared)

    def member(
        self, module: str, name: str, importer: str, seen: frozenset = frozenset()
    ) -> Module | Symbol | None:
        """What `module.name` is, following re-exports such as those in __init__.py."""
        path = self.find_module(module, importer)
        if path and (path, name) not in seen:
            seen |= {(path, name)}
            file = self.files[path]
            if name in file.symbols:
                return Symbol(path, name)
            if name in file.imports:
                source, original = file.imports[name]
                if original is None:
                    return Module(source)
                return self.member(source, original, path, seen)
            for star in file.stars:
                if found := self.member(star, name, path, seen):
                    return found
        return Module(f"{module}.{name}") if self.is_module(f"{module}.{name}") else None

    def is_module(self, name: str) -> bool:
        return name in self.modules

    def attribute(self, symbol: Symbol, name: str, depth: int = 0) -> Symbol | None:
        """A method or attribute of a class, looking in its base classes too."""
        file = self.files[symbol.path]
        if f"{symbol.name}.{name}" in file.symbols:
            return Symbol(symbol.path, f"{symbol.name}.{name}")
        if depth < 10:
            for base in file.bases.get(symbol.name, []):
                found = self.follow(file, base, {})
                if isinstance(found, Symbol) and (it := self.attribute(found, name, depth + 1)):
                    return it
        return None

    def lookup(self, file: SourceFile, name: str) -> Module | Symbol | None:
        """What a module-level name means in a file."""
        if name in file.symbols:
            return Symbol(file.path, name)
        if name in file.imports:
            module, original = file.imports[name]
            if original is None:
                return Module(module)
            return self.member(module, original, file.path) or Module(f"{module}.{original}")
        for star in file.stars:
            if found := self.member(star, name, file.path):
                return found
        return None

    def follow(self, file: SourceFile, node: ast.expr, local: dict) -> Module | Symbol | None:
        """What an expression such as `a.b.c` refers to, if that can be known."""
        if isinstance(node, ast.Name):
            return local[node.id] if node.id in local else self.lookup(file, node.id)
        if not isinstance(node, ast.Attribute):
            return None
        owner = self.follow(file, node.value, local)
        if isinstance(owner, Module):
            return self.member(owner.name, node.attr, file.path) or Module(
                f"{owner.name}.{node.attr}"
            )
        return self.attribute(owner, node.attr) if owner else None


class _Uses(ast.NodeVisitor):
    def __init__(self, code: Code, file: SourceFile, methods: set[str]):
        self.code, self.file, self.methods = code, file, methods
        self.local: dict[str, Module | Symbol | None] = {}
        self.inside: str | None = None
        self.class_name: str | None = None
        self.rows: list[tuple] = []

    def record(self, node, path: str | None, name: str | None, how: str, certain: bool) -> None:
        if path == self.file.path and name and self.inside:
            if self.inside == name or self.inside.startswith(name + "."):
                return  # a function calling itself, or a class using its own name
        # In a call chain over several lines, the name itself is on the last one.
        number = node.end_lineno if isinstance(node, ast.Attribute) else node.lineno
        line = self.file.lines[number - 1].strip()
        row = (self.file.path, number, self.inside, path, name, how, certain, line[:160])
        self.rows.append(row)

    def record_target(self, node, target, how: str, certain: bool = True) -> None:
        if isinstance(target, Symbol):
            self.record(node, target.path, target.name, how, certain)
        elif isinstance(target, Module):
            if path := self.code.find_module(target.name, self.file.path):
                self.record(node, path, None, how, certain)

    # --- imports
    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.record_target(node, Module(alias.name), "import")
        self._bind(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for _, module, name in _import_names(self.file, node):
            direct = self.code.find_module(module, self.file.path)
            target = None if name == "*" else self.code.member(module, name, self.file.path)
            if target:
                self.record_target(node, target, "import")
            # The module named here also has to exist, even if it only passes the name on.
            if direct and not (isinstance(target, Symbol) and target.path == direct):
                self.record(node, direct, None, "import", True)
        self._bind(node)

    def _bind(self, node) -> None:
        if self.inside is None:
            return
        for local, module, name in _import_names(self.file, node):
            if name is None:
                self.local[local] = Module(module)
            elif name != "*":
                found = self.code.member(module, name, self.file.path)
                self.local[local] = found or Module(f"{module}.{name}")

    # --- definitions
    def _function(self, node) -> None:
        for part in (
            *node.decorator_list,
            node.args,
            node.returns,
            *getattr(node, "type_params", []),
        ):
            if part:
                self.visit(part)
        saved = self.local, self.inside
        if self.inside is None or self.inside == self.class_name:
            self.inside = f"{self.class_name}.{node.name}" if self.class_name else node.name
        arguments = node.args
        names = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        names += [a for a in (arguments.vararg, arguments.kwarg) if a]
        self.local = self.local | {a.arg: None for a in names} | _assigned(node.body)
        is_static = any(
            isinstance(d, ast.Name) and d.id == "staticmethod" for d in node.decorator_list
        )
        if self.class_name and saved[1] == self.class_name and names and not is_static:
            self.local[names[0].arg] = Symbol(self.file.path, self.class_name)
        for statement in node.body:
            self.visit(statement)
        self.local, self.inside = saved

    visit_FunctionDef = visit_AsyncFunctionDef = _function

    def visit_Lambda(self, node: ast.Lambda) -> None:
        saved = self.local
        names = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        names += [a for a in (node.args.vararg, node.args.kwarg) if a]
        self.visit(node.args)
        self.local = self.local | {a.arg: None for a in names}
        self.visit(node.body)
        self.local = saved

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for part in (*node.decorator_list, *node.bases, *node.keywords):
            self.visit(part)
        saved = self.inside, self.class_name
        if self.inside is None:
            self.inside = self.class_name = node.name
        else:
            self.class_name = None  # a class inside a function or another class
        members = {
            name.rpartition(".")[2]: Symbol(self.file.path, name)
            for name in self.file.symbols
            if self.class_name and name.startswith(f"{self.class_name}.")
        }
        for statement in node.body:
            # Names defined in a class are visible in its body, but not inside its methods.
            outer = self.local
            if not isinstance(statement, FUNCTIONS):
                self.local = self.local | members
            self.visit(statement)
            self.local = outer
        self.inside, self.class_name = saved

    # --- uses
    def visit_Name(self, node: ast.Name) -> None:
        if not isinstance(node.ctx, ast.Store) and node.id not in ("self", "cls"):
            self.record_target(node, self.code.follow(self.file, node, self.local), "use")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        target = self.code.follow(self.file, node, self.local)
        if isinstance(target, Symbol):
            self.record_target(node, target, "use")
        elif target is None and node.attr in self.methods:
            # An object of unknown type: any method with this name could be meant.
            self.record(node, None, node.attr, "same name", False)
        elif isinstance(target, Module) and self.code.is_module(target.name):
            self.record_target(node, target, "use")
        if not isinstance(target, Module):
            self.visit(node.value)

    def visit_Constant(self, node: ast.Constant) -> None:
        if not isinstance(node.value, str) or not DOTTED.fullmatch(node.value):
            return
        module, _, rest = node.value.partition(":")
        parts = module.split(".") + (rest.split(".") if rest else [])
        for size in range(len(parts), 0, -1):
            name = ".".join(parts[:size])
            if not self.code.is_module(name):
                continue
            if size == len(parts):
                self.record_target(node, Module(name), "named in text", False)
            elif target := self.code.member(name, parts[size], self.file.path):
                self.record_target(node, target, "named in text", False)
            return


def _assigned(body: list[ast.stmt]) -> dict[str, None]:
    """Names given a value in a function, which hide module-level names."""
    names: dict[str, None] = {}
    shared: set[str] = set()
    waiting: list[ast.AST] = list(body)
    while waiting:
        node = waiting.pop()
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            names[node.name] = None
            continue
        if isinstance(
            node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
        ):
            continue
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            shared |= set(node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names[node.id] = None
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names[node.name] = None
        waiting.extend(ast.iter_child_nodes(node))
    return {name: None for name in names if name not in shared}


def _runs_directly(file: SourceFile) -> bool:
    checks = (n.test for n in file.tree.body if isinstance(n, ast.If))
    names = (n.id for check in checks for n in ast.walk(check) if isinstance(n, ast.Name))
    return file.path.endswith("__main__.py") or "__name__" in names


def analyse(repo: Path) -> dict[str, list[tuple]]:
    """Return rows for the code tables, from the latest commit."""
    code = Code(read_files(repo, ".py"))
    files = [
        (f.path, f.module, is_test(f.path), _runs_directly(f), True) for f in code.files.values()
    ]
    files += [(path, module, is_test(path), False, False) for path, module in code.unparsed.items()]
    symbols = [
        (file.path, name, kind, line, decorated)
        for file in code.files.values()
        for name, (kind, line, decorated) in file.symbols.items()
    ]
    methods = {name.rpartition(".")[2] for _, name, kind, *_ in symbols if kind == "method"}
    uses: list[tuple] = []
    too_deep: set[str] = set()
    for file in code.files.values():
        visitor = _Uses(code, file, methods)
        try:
            visitor.visit(file.tree)
        except RecursionError:  # an enormous expression, usually generated code
            too_deep.add(file.path)
        uses += dict.fromkeys(visitor.rows)
    files = [(*row[:4], row[4] and row[0] not in too_deep) for row in files]
    return {"code_files": files, "code_symbols": symbols, "code_uses": uses}
