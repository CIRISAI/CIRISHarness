"""A worker types the texts the coordinator's plan holds for its device.

A step carries the name of its text, never the words. The coordinator's own device is driven with the plan's
texts; a worker on another runner has to arrive at the same words from the same run spec. Found on the first scene
across real runners (CIRISClient, a desktop and a phone): the worker held the defaults and the scene's content, so
the phone would have named itself `gate` where the plan says `qa-<run>-android-b`.

Fakes: the host's Screen (a tree of tags, the texts typed into it) and a directory mailbox. The coordinator side
is the engine's own RemoteExecutor.
"""

from __future__ import annotations

import subprocess
import threading
import urllib.request
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import card_coordinator as cc
from ciris_harness import card_dial as cd
from ciris_harness import card_plan as cp
from ciris_harness import first_run as fr
from ciris_harness import harness_ports as ports
from ciris_harness import scene

SCENE = {"harness_run": 1, "scene": "add_phone",
         "devices": {"a": {"platform": "linux", "destination": "new_id",
                           "answers": {"name": "Maya Okafor", "age": "adult", "visible": False}},
                     "b": {"platform": "android", "destination": "add_device", "of": "a",
                           "answers": {"visible": False}, "texts": {"note": "the phone's own"}}},
         "content": {"username": "maya", "password": "QaAdmin!2345"},
         "beats": [{"name": "all", "device": "b", "to": "add_device"}]}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    ports.reset()

    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    yield
    ports.reset()


class Phone:
    """A fake Screen: the add-device section's two Fields, and what was typed into each."""

    def __init__(self):
        self.typed = {}

    def tree(self):
        return [SimpleNamespace(test_tag=t, text="", input_value=self.typed.get(t))
                for t in ("input_add_device_name", "input_setup_you_username")]

    def input(self, tag, text):
        self.typed[tag] = text

    def click(self, tag):
        raise AssertionError(f"nothing is pressed here, and {tag} was")

    def screen(self):
        return "Setup"


def test_the_worker_s_texts_are_the_plan_s_for_its_device():
    """Word for word what card_dial gives the coordinator for the same device of the same spec."""
    planned = {d: cd._answers_and_texts(d, {k: v for k, v in b.items() if k in cd.DEVICE_KEYS},
                                        scene.dial_doc(SCENE)["texts"])[1]
               for d, b in scene.dial_doc(SCENE)["devices"].items()}
    for d in ("a", "b"):
        got = fr.worker_texts(SCENE, d, dict(fr.DEFAULT_TEXTS))
        assert {k: got[k] for k in planned[d]} == planned[d], d
    b = fr.worker_texts(SCENE, "b", dict(fr.DEFAULT_TEXTS))
    assert b["name"] == b["label"] == "qa-{run}-android-b", "the device's name is its test name, not the default"
    assert (b["username"], b["note"]) == ("maya", "the phone's own")
    a = fr.worker_texts(SCENE, "a", dict(fr.DEFAULT_TEXTS))
    assert (a["name"], a["person_name"]) == ("qa-{run}-linux-a", "Maya Okafor")
    # a dial's shared texts are `texts`, as crossdial.dial_doc reads them
    dial = {"dial": "two", "texts": {"username": "sam"}, "devices": {"b": {"platform": "ios", "destination": "new_id"}}}
    assert fr.worker_texts(dial, "b", dict(fr.DEFAULT_TEXTS))["username"] == "sam"
    assert fr.worker_texts(dial, "b", dict(fr.DEFAULT_TEXTS))["name"] == "qa-{run}-ios-b"
    # a device the spec does not place keeps the defaults and the shared texts, as before
    assert fr.worker_texts(SCENE, "z", dict(fr.DEFAULT_TEXTS))["name"] == fr.DEFAULT_TEXTS["name"]


def test_a_worker_on_another_runner_types_its_test_name_where_the_plan_says_so(tmp_path):
    """The whole command: `worker --spec` over a mailbox, driven by the coordinator's RemoteExecutor. The step
    names the text `name`; the phone must be typed with `qa-<run>-android-b`."""
    phone = Phone()
    ports.register("h", screen=lambda url: phone)
    spec = tmp_path / "add_phone.yaml"
    spec.write_text(yaml.safe_dump(SCENE), encoding="utf-8")
    box = tmp_path / "mailbox"
    rc = {}
    worker = threading.Thread(target=lambda: rc.update(rc=fr.main([
        "worker", "--device", "b", "--platform", "android", "--test-url", "http://127.0.0.1:1", "--rendezvous",
        str(box), "--run", "4881-1", "--spec", str(spec), "--capture", "none", "--capture-dir",
        str(tmp_path / "capture"), "--idle-timeout", "20", "--record", str(tmp_path / "worker.json")])))
    worker.start()
    remote = cc.RemoteExecutor(cc.DirRendezvous(box), "4881-1", "b", timeout=10, resend=1)
    remote.hello(10)
    steps = [cp.Step(38, "CSD-093", "edit", "type name", inst="name", tags=["input_add_device_name"],
                     text_key="name", device="b"),
             cp.Step(39, "CSD-083", "edit", "type you_username", inst="you_username",
                     tags=["input_setup_you_username"], text_key="username", device="b")]
    results = [remote.execute(s, {}) for s in steps]
    remote.stop()
    worker.join(20)
    assert [r.get("ok") for r in results] == [True, True], results
    assert rc == {"rc": 0}
    assert phone.typed == {"input_add_device_name": "qa-4881-1-android-b", "input_setup_you_username": "maya"}
