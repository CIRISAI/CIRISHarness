# The simulated home

Back to the [README](../README.md) and the [reference](reference.md).

`ciris-harness smart-home` starts Home Assistant in a container with one simulated lamp and one thermometer, asks an AI
assistant to change something there, and looks in Home Assistant whether it happened. The assistant's own words never
decide: one that answers "the lamp is on" while the lamp is off fails.

It needs Linux and docker. The container is on the host's network, port 8123, so an assistant finds it by itself, as it
finds a home of a person's own. Nothing in it is a real device.

```sh
ciris-harness smart-home up --work "$W"
# connect the assistant to it: see below
export CIRIS_PW=...                                   # the assistant's owner; read from the environment only
ciris-harness smart-home ask --work "$W" --agent-url http://127.0.0.1:8080 --username maya \
    --password-env CIRIS_PW --record out/smart-home.json
ciris-harness smart-home down --work "$W"
```

## What is asked

| ask | the home before it | passes when |
|---|---|---|
| `on` | the lamp is off | the lamp is on |
| `dim` | the lamp is on, at 78 percent | it is on, at 20 to 40 percent |
| `off` | the lamp is on | the lamp is off |
| `warm` | the thermometer has a new whole number of degrees | the answer has that number |

The home is put into the state of the second column first, and seen there. That way a lamp that was already on, or a
number the assistant remembers, cannot pass for something it did.

How warm it is, is asked 45 seconds after the thermometer changed (`--fresh`), so an answer may be that old and no
older. An assistant may keep a reading for a moment: CIRIS Agent 3.1.4 keeps one for 30 seconds, and this check found it
in its first run. `--fresh 0` allows none.

- `pass`: Home Assistant shows it within `--wait` seconds (180 unless you say otherwise).
- `fail`: it does not. The record keeps what the assistant said.
- `error`: the assistant or the home could not be asked. Exit code 2; a `fail` is 1.

`--mock` is for an assistant on its test model. It sends the test model's `$tool` commands and leaves the question out,
and the record says that no real model was asked.

## Connecting is a person's act

`ask` needs an assistant that is already connected. The connection goes through Home Assistant's own sign-in page, so
it belongs in the consumer's app. CIRISClient's `testing/gate/film_assistant.py` does it there, and films it. From
Python, the parts are `smart_home.Home` (`up`, `lamp`, `set_lamp`, `degrees`, `set_degrees`, `password`, `down`) and
`smart_home.check`.

## What it does not check

One lamp, one thermometer and English. No cameras, no automations, no notifications, and not what an assistant does
when it is asked for something it should refuse.
