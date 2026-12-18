"""Two people and their pair room, and nothing after it.

- `pair_room`: two nodes linked by contact code alone, each claimed, a pair
  room between their owners with a message read each way. It proves what
  `codes` proves up to the room and then stops, so a run with `--keep` leaves
  exactly that standing: `ciris-harness call-matrix` (docs/call-matrix.md)
  starts here and hands the two nodes to a consumer's own clients.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "pair_room": ("pair-codes-only", ["boot", "claim", "codes", "codes_chat"]),
}
