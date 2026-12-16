"""Record linkage for publications of the same criminal proceeding.

Runs after storage. Reads stored cases, writes nothing, and does not change case ids.
"""

from caselinker.linkage.engine import links_for_case, load_parameters

__all__ = ["links_for_case", "load_parameters"]
