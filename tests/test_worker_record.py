"""A worker's record has its own steps, timed on its own runner.

The coordinator's record times a remote step from writing it to the mailbox until the result is read back. On the
first scene across real runners (CIRISClient run 49221559712) that was about 5 seconds a step for the phone and 0.2
for the coordinator's own desktop: the phone's figures were the mailbox's. The worker's driver times each step where
it runs, and the worker's record now keeps those rows.

Fakes: the host's Screen and a directory mailbox, as in test_worker_texts.py.
"""

from __future__ import annotations

import json
import subprocess
import threading
import urllib.request

import pytest
import yaml

from ciris_harness import card_coordinator as cc
from ciris_harness import card_plan as cp
from ciris_harness import first_run as fr
from ciris_harness import harness_ports as ports

from test_worker_texts import SCENE, Phone


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    ports.reset()

    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    yield
    ports.reset()


def test_the_worker_s_record_has_the_steps_it_performed_with_their_own_seconds(tmp_path):
    phone = Phone()
    ports.register("h", screen=lambda url: phone)
    spec = tmp_path / "add_phone.yaml"
    spec.write_text(yaml.safe_dump(SCENE), encoding="utf-8")
    box, record = tmp_path / "mailbox", tmp_path / "worker.json"
    worker = threading.Thread(target=lambda: fr.main([
        "worker", "--device", "b", "--platform", "android", "--test-url", "http://127.0.0.1:1", "--rendezvous",
        str(box), "--run", "4881-1", "--spec", str(spec), "--capture", "none", "--capture-dir",
        str(tmp_path / "capture"), "--idle-timeout", "20", "--record", str(record)]))
    worker.start()
    remote = cc.RemoteExecutor(cc.DirRendezvous(box), "4881-1", "b", timeout=10, resend=1)
    remote.hello(10)
    for n, inst, tag, key in ((38, "name", "input_add_device_name", "name"),
                              (39, "you_username", "input_setup_you_username", "username")):
        assert remote.execute(cp.Step(n, "CSD-093", "edit", f"type {inst}", inst=inst, tags=[tag], text_key=key,
                                      device="b"), {})["ok"]
    remote.stop()
    worker.join(20)
    doc = json.loads(record.read_text(encoding="utf-8"))
    assert doc["command"] == "worker" and doc["verdict"] == "pass"
    assert [(s["n"], s["device"], s["label"], s["ok"]) for s in doc["steps"]] == [
        (38, "b", "type name", True), (39, "b", "type you_username", True)]
    assert all(isinstance(s["seconds"], float) and s["seconds"] < 5 for s in doc["steps"]), doc["steps"]
