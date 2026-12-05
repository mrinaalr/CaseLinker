"""No two folders that still go on sys.path define the same module name.

Layer code is imported as caselinker.* and those directories are not put on
sys.path. The folders below are the ones a script still inserts, because they
are not packages in the map (run helpers, the triage trainer, the AfH research
tree, and the tests package).
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Folders a script still inserts. Layer directories are caselinker packages.
PATH_DIRS = (
    "run",
    "scripts/run",
    "ontology/platform_affordance_evidence/afh_manifest",
    "tests",
)

ALLOWED = {}


def _modules(folder: Path):
    for f in folder.glob("*.py"):
        if f.name != "__init__.py":
            yield f.stem
    for d in folder.iterdir():
        if d.is_dir() and (d / "__init__.py").exists():
            yield d.name


def test_no_module_name_is_defined_in_two_path_folders():
    where = defaultdict(set)
    for rel in PATH_DIRS:
        folder = ROOT / rel
        if folder.is_dir():
            for name in _modules(folder):
                where[name].add(rel)
    clashes = {n: sorted(d) for n, d in where.items() if len(d) > 1 and d != ALLOWED.get(n)}
    assert not clashes, clashes


def test_processing_layer_package_imports():
    import importlib.util
    import sys

    init = ROOT / "src/processing/__init__.py"
    spec = importlib.util.spec_from_file_location(
        "processing_layer_under_test", init, submodule_search_locations=[str(init.parent)]
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    assert mod.extract_features.__module__ == "caselinker.processing.pattern.pattern_processing"
    assert callable(mod.MergeProcessing)


def test_processing_resolves_to_the_wrapper_even_with_the_pattern_folder_first():
    import importlib.machinery

    order = [str(ROOT / "src/processing/pattern"), str(ROOT / "src/processing")]
    spec = importlib.machinery.PathFinder.find_spec("processing", order)
    assert spec is not None
    assert Path(spec.origin) == ROOT / "src/processing/processing.py"
