"""Each layer is one module, and a bare import of caselinker loads no model stack."""

from __future__ import annotations

import sys

LAYERS = (
    "caselinker.ingestion",
    "caselinker.processing",
    "caselinker.storage",
    "caselinker.analysis",
    "caselinker.visualization",
    "caselinker.collector",
    "caselinker.graphs",
)
BARE = {
    "storage",
    "processing",
    "analysis",
    "ingestion",
    "case_storage_utils",
    "assertions",
    "people_mask",
    "batching",
}


def test_each_layer_is_one_module_and_bare_names_stay_out():
    import caselinker
    import caselinker.analysis
    import caselinker.collector
    import caselinker.graphs
    import caselinker.ingestion
    import caselinker.processing
    import caselinker.storage
    import caselinker.visualization

    assert caselinker.ingestion is sys.modules["caselinker.ingestion"]
    for name in LAYERS:
        assert sys.modules[name] is __import__(name, fromlist=["_"])
    leaked = BARE & set(sys.modules)
    assert not leaked, sorted(leaked)


def test_import_caselinker_loads_no_model_stack():
    # A fresh interpreter, so this process's earlier imports cannot hide a load.
    import subprocess
    import sys as _sys

    code = (
        "import sys\n"
        "import caselinker\n"
        "names = [n for n in sys.modules if n == 'spacy' or n.startswith('spacy.') "
        "or n == 'stanza' or n.startswith('stanza.') "
        "or n == 'torch' or n.startswith('torch.')]\n"
        "print('\\n'.join(names))\n"
    )
    out = subprocess.check_output([_sys.executable, "-c", code], text=True)
    assert out.strip() == ""
