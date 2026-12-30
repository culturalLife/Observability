"""
Imports the module under repair the way the target repo runs it. Standard library only: this
file runs inside the target repo's interpreter. The pytest plugin imports it (it is copied into
the sandbox next to the plugin), and static_checks.import_check runs it as a script.

Many repos start their code with `python folder/main.py`, which puts `folder/` on sys.path, so
the files in it import each other by bare name (`from helpers import x`). Imported from the repo
root as `folder.main`, those imports fail. import_target() then adds the folder that holds the
missing file and tries again. A repo that imports normally is not affected.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Optional

_MAX_ADDED_FOLDERS = 5


def _sibling_folder(module_name: str, missing: str) -> Optional[Path]:
    """The folder nearest to the module, below the working directory, that holds `missing`."""
    try:
        spec = importlib.util.find_spec(module_name)
    except Exception:
        return None
    if spec is None or not spec.origin:
        return None
    root = Path.cwd().resolve()
    for folder in Path(spec.origin).resolve().parents:
        if folder == root or root not in folder.parents:
            return None
        if (folder / f"{missing}.py").is_file() or (folder / missing / "__init__.py").is_file():
            return folder
    return None


def import_target(module_name: str) -> ModuleType:
    """Imports `module_name`; raises the original ImportError when no sibling file explains it."""
    added = []
    while True:
        try:
            return importlib.import_module(module_name)
        except ImportError as exc:
            missing = (exc.name or "").split(".")[0]
            folder = None
            if missing and missing not in sys.stdlib_module_names and len(added) < _MAX_ADDED_FOLDERS:
                folder = _sibling_folder(module_name, missing)
            if folder is None or str(folder) in added:
                for path in added:
                    sys.path.remove(path)
                raise
            # An installed package with the same name may have been imported instead.
            for name in [n for n in sys.modules if n == missing or n.startswith(f"{missing}.")]:
                del sys.modules[name]
            sys.path.insert(0, str(folder))
            added.append(str(folder))


if __name__ == "__main__":
    sys.path[0] = str(Path.cwd())  # the repo root, not this file's own folder
    import_target(sys.argv[1])
