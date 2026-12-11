"""A hand-dispatched caller's own inputs reach a reusable workflow's `inputs` too; resolve drops exactly those."""
import json

import pytest

from ciris_harness import resolve as r


def test_the_callers_own_inputs_are_dropped():
    got = r.inputs_from(json.dumps({"target": "new_id", "first_run": "card"}), json.dumps({"first_run": "card"}))
    assert got["target"] == "new_id" and "first_run" not in got


def test_a_misspelt_harness_input_is_still_refused():
    with pytest.raises(r.ResolveFailure, match="tagret"):
        r.inputs_from(json.dumps({"tagret": "new_id"}), json.dumps({"first_run": "card"}))


def test_a_harness_input_the_caller_also_has_is_kept():
    got = r.inputs_from(json.dumps({"target": "x"}), json.dumps({"target": "y"}))
    assert got["target"] == "x"
