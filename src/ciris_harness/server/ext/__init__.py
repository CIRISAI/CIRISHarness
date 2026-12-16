"""Feature modules of the harness: one file per feature.

A module here may define any of `STAGES`, `SCENARIOS`, `PLANS` (the shapes of
the same names in `ciris_harness/server/scenarios.py`) and `TOPOLOGIES` (the shape
of `topology.BUILTIN`). `scenarios.py` merges them when it is imported, so a
feature's scenarios are run like any other: `ciris-harness server <name>`.
A module imports what it needs with `from ..scenarios import Ctx, ...`.
"""
