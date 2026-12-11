"""A card that hands off nothing is a named planning error, not a TypeError from unpacking None.

`Journey.handoff()` returns None for a card with no `hands_off:`. `chain_context` and `handed_valuations` unpacked
it directly, so asking either about such a card crashed with "cannot unpack non-iterable NoneType object". These
tests failed that way before the fix. They use a stand-in journey: the real one needs a consumer's cards.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ciris_harness import card_plan as cp


class NoHandoff:
    def handoff(self, wizard):
        return None

    def graph(self, wizard):
        return SimpleNamespace(handoff=None)


def test_chain_context_of_a_card_that_hands_off_nothing_is_a_plan_error():
    with pytest.raises(cp.PlanError, match="CSD-082 hands off nothing"):
        cp.Journey.chain_context(NoHandoff(), "CSD-082", {})


def test_handed_valuations_of_a_card_that_hands_off_nothing_is_a_plan_error():
    with pytest.raises(cp.PlanError, match="CSD-082 hands off nothing"):
        cp.handed_valuations(NoHandoff(), "CSD-082", {})


def test_a_hand_off_with_no_hand_off_state_in_the_graph_is_a_plan_error():
    class Declared(NoHandoff):
        def handoff(self, wizard):
            return "CSD-147", {}, ["who"]
    with pytest.raises(cp.PlanError, match="CSD-082 declares `hands_off`.*no state"):
        cp.handed_valuations(Declared(), "CSD-082", {})
