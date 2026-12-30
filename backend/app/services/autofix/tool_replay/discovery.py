"""
app/services/autofix/tool_replay/discovery.py
---------------------------------------------
Finds the code behind an agent's tools. It only reads files: no code of the repo runs before a
person approved the tool list.

A tool called `issue_refund` is found as:
  * a function or method with that name, or with a usual addition (`_tool_issue_refund`)
  * a function with a decorator that names it: @tool("issue_refund")
  * the value in a table: {"issue_refund": do_refund}
When its class also has a method that picks tools by name (`getattr(self, f"_tool_{name}")`), the
tool is called through that method, because the app does the same.

Candidates are ranked: the inputs must fit the tool's schema, and code near the agent wins.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Set, Tuple, Union

from app.services.autofix.local_code_reader import _file_path_to_module, list_python_files

_Function = Union[ast.FunctionDef, ast.AsyncFunctionDef]
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)

_AFFIXES = r"(?:tool|handle|handler|do|run|execute|exec|call|impl|fn|func|activity)"
_TEST_FILE = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|conftest\.py$)")
# Libraries that reach a service outside the repo. Such a tool cannot run in the sandbox.
_SERVICE_LIBRARIES = {
    "aiohttp", "anthropic", "asyncpg", "azure", "boto3", "botocore", "elasticsearch", "google",
    "googleapiclient", "grpc", "httpx", "kafka", "mistralai", "mysql", "openai", "paramiko", "psycopg",
    "psycopg2", "pymongo", "redis", "requests", "sendgrid", "slack_sdk", "smtplib", "sqlalchemy",
    "stripe", "twilio", "urllib3", "websockets",
}


@dataclass
class ToolSpec:
    """A function tool as the agent sees it."""

    name: str
    properties: Set[str] = field(default_factory=set)


@dataclass
class Candidate:
    target: str
    style: str
    file: str
    line: int
    score: int
    problem: str = ""  # why it cannot run in the sandbox


@dataclass
class _Module:
    file: str
    tree: ast.Module
    functions: Dict[str, _Function]
    classes: Dict[str, ast.ClassDef]
    service_names: Set[str]  # names in this module that stand for a service library

    @property
    def name(self) -> str:
        return _file_path_to_module(self.file)


def _methods(cls: ast.ClassDef) -> Dict[str, _Function]:
    return {n.name: n for n in cls.body if isinstance(n, _FUNCTIONS)}


def _parse(file: str, source: str) -> Optional[_Module]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    services: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            services |= {(a.asname or a.name).split(".")[0] for a in node.names
                         if a.name.split(".")[0] in _SERVICE_LIBRARIES}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level \
                and node.module.split(".")[0] in _SERVICE_LIBRARIES:
            services |= {a.asname or a.name for a in node.names}
    for node in tree.body:  # client = httpx.Client()
        if isinstance(node, ast.Assign) and any(
            isinstance(n, ast.Name) and n.id in services for n in ast.walk(node.value)
        ):
            services |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return _Module(
        file=file, tree=tree, service_names=services,
        functions={n.name: n for n in tree.body if isinstance(n, _FUNCTIONS)},
        classes={n.name: n for n in tree.body if isinstance(n, ast.ClassDef)},
    )


# ── Checks on one function ────────────────────────────────────────────────────

def _parameters(fn: _Function, in_class: bool) -> Tuple[Set[str], Set[str], bool]:
    """(all names, names without a default, accepts any keyword)"""
    positional = [*fn.args.posonlyargs, *fn.args.args]
    is_static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in fn.decorator_list)
    required = {a.arg for a in positional[:len(positional) - len(fn.args.defaults)]}
    if in_class and not is_static and positional:
        required.discard(positional[0].arg)
        positional = positional[1:]
    required |= {a.arg for a, d in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True) if d is None}
    return {a.arg for a in [*positional, *fn.args.kwonlyargs]}, required, fn.args.kwarg is not None


def _fits(fn: _Function, in_class: bool, spec: ToolSpec) -> bool:
    names, required, any_keyword = _parameters(fn, in_class)
    return required <= spec.properties and (any_keyword or spec.properties <= names)


def _is_shell(fn: _Function) -> bool:
    """A declaration without code, such as a @client_tool that only describes the tool to the model."""
    for node in fn.body:
        if isinstance(node, ast.Pass) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            continue
        raised = node.exc if isinstance(node, ast.Raise) else None
        raised = raised.func if isinstance(raised, ast.Call) else raised
        if not (isinstance(raised, ast.Name) and raised.id == "NotImplementedError"):
            return False
    return True


def _uses_service(module: _Module, fn: _Function, cls: Optional[ast.ClassDef]) -> str:
    """The service library that the function uses, itself or through functions of the same file."""
    methods = _methods(cls) if cls else {}
    todo: List[_Function] = [fn, *([methods["__init__"]] if "__init__" in methods else [])]
    seen: Set[int] = set()
    while todo:
        current = todo.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        for node in ast.walk(current):
            if isinstance(node, ast.Name):
                if node.id in module.service_names:
                    return node.id
                if node.id in module.functions:
                    todo.append(module.functions[node.id])
            elif isinstance(node, ast.Attribute) and node.attr in methods:
                todo.append(methods[node.attr])
    return ""


def _problem(module: _Module, fn: _Function, cls: Optional[ast.ClassDef]) -> str:
    if cls:
        init = _methods(cls).get("__init__")
        needed = sorted(_parameters(init, True)[1]) if init else []
        if needed:
            return f"{cls.name} needs values to start: {', '.join(needed)}"
    library = _uses_service(module, fn, cls)
    return f"It uses an outside service ({library})" if library else ""


def _dispatcher(cls: ast.ClassDef, method: str, tool: str) -> Optional[str]:
    """The method of the class that calls `method` when it gets the tool's name, if there is one."""
    for name, fn in _methods(cls).items():
        if name.startswith("__") or len(_parameters(fn, True)[0]) != 2:
            continue
        parameters = [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs][1:2]
        name_parameter = parameters[0].arg if parameters else None
        for node in ast.walk(fn):
            built = ""
            if isinstance(node, ast.JoinedStr):  # getattr(self, f"_tool_{name}")
                for part in node.values:
                    if isinstance(part, ast.Constant):
                        built += str(part.value)
                    elif isinstance(part, ast.FormattedValue) and isinstance(part.value, ast.Name) \
                            and part.value.id == name_parameter:
                        built += tool
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" \
                    and len(node.args) > 1 and isinstance(node.args[1], ast.Name) \
                    and node.args[1].id == name_parameter:  # getattr(self, name)
                built = tool
            if built == method:
                return name
    return None


# ── Search ────────────────────────────────────────────────────────────────────

def _named_by_decorator(fn: _Function, tool: str) -> bool:
    for decorator in fn.decorator_list:
        if isinstance(decorator, ast.Call):
            values = [*decorator.args[:1], *(k.value for k in decorator.keywords if k.arg == "name")]
            if any(isinstance(v, ast.Constant) and v.value == tool for v in values):
                return True
    return False


def _table_values(module: _Module, tool: str) -> Iterator[ast.expr]:
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == tool:
                    yield value


def _matches(module: _Module, tool: str) -> Iterator[Tuple[_Function, Optional[ast.ClassDef], int]]:
    """Functions that could be the tool: (function, its class, how sure the name makes us)."""
    alias = re.compile(rf"^_*(?:{_AFFIXES}_)?{re.escape(tool)}(?:_{_AFFIXES})?$")
    table = {v.id for v in _table_values(module, tool) if isinstance(v, ast.Name)}
    table |= {v.attr for v in _table_values(module, tool) if isinstance(v, ast.Attribute)}
    scopes = [(None, module.functions), *((c, _methods(c)) for c in module.classes.values())]
    for cls, functions in scopes:
        for name, fn in functions.items():
            if _is_shell(fn):
                continue
            if _named_by_decorator(fn, tool):
                yield fn, cls, 4
            elif name == tool or name in table:
                yield fn, cls, 3
            elif alias.match(name):
                yield fn, cls, 2


def _candidates(module: _Module, spec: ToolSpec, near_agent: bool) -> Iterator[Candidate]:
    for fn, cls, score in _matches(module, spec.name):
        path, style = (f"{cls.name}.{fn.name}" if cls else fn.name), "kwargs"
        if _fits(fn, cls is not None, spec):
            score += 4
        else:
            score -= 4
        if near_agent:
            score += 2
        if _TEST_FILE.search(module.file):
            score -= 3
        entry = _dispatcher(cls, fn.name, spec.name) if cls else None
        if cls and entry:
            path, style = f"{cls.name}.{entry}", "name_and_args"
        problem = "" if _fits(fn, cls is not None, spec) else "Its inputs are not the inputs of the tool"
        yield Candidate(
            target=f"{module.name}:{path}", style=style, file=module.file, line=fn.lineno, score=score,
            problem=problem or _problem(module, fn, cls),
        )


def find_tools(repo_path: str, tools: Sequence[ToolSpec], agent_name: str = "") -> Dict[str, List[Candidate]]:
    """The candidates for every tool, best first. A tool that is not in the code gets []."""
    root = Path(repo_path).resolve()
    found: Dict[str, List[Candidate]] = {t.name: [] for t in tools}
    sources: Dict[str, str] = {}
    for file in list_python_files("", str(root)):
        try:
            sources[file] = (root / file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    agent_folders = {str(Path(f).parent) for f, text in sources.items() if agent_name and agent_name in text}
    for file, source in sources.items():
        wanted = [t for t in tools if t.name in source]
        module = _parse(file, source) if wanted else None
        if module is None:
            continue
        for spec in wanted:
            found[spec.name] += _candidates(module, spec, str(Path(file).parent) in agent_folders)
    for candidates in found.values():
        candidates.sort(key=lambda c: (-c.score, c.file, c.line))
    return found


def target_exists(repo_path: str, target: str) -> bool:
    """Whether 'package.module:function' or 'package.module:Class.method' is defined in the repo."""
    module_name, _, path = target.partition(":")
    file = next((f for f in list_python_files("", repo_path) if _file_path_to_module(f) == module_name), None)
    if file is None:
        return False
    module = _parse(file, (Path(repo_path) / file).read_text(encoding="utf-8", errors="replace"))
    if module is None:
        return False
    owner, dot, name = path.partition(".")
    if not dot:
        return owner in module.functions
    return owner in module.classes and name in _methods(module.classes[owner])
