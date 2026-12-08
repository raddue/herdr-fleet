# herdr-config

My Herdr app setup: the Fleet dashboard (a `fleet` layout and mod) and the synthwave84 theme it uses in dark mode.

## Install

Clone this repo, then copy the files into your Herdr app folder (`~/.config/herdr-app`, or `$HERDR_APP_HOME`). Don't overwrite a layout, mod or theme you already have with the same name.

```sh
git clone git@github.com:raddue/herdr-config.git
cd herdr-config
cp layouts/fleet.json ~/.config/herdr-app/layouts/
cp themes/synthwave84.json ~/.config/herdr-app/themes/
cp -r mods/fleet ~/.config/herdr-app/mods/
herdr-app check ~/.config/herdr-app/mods/fleet
```

Open it from the command palette ("Fleet dashboard") or with `herdr-app do layout.switch '{"name":"fleet"}'`. "Back to Herdr" in its top bar returns to the main layout.

## What Fleet reads

The mod runs `mods/fleet/collect.py` (Python 3, stdlib only) and reads local data. Panels whose source is missing show an empty or unavailable state.

- Pi session logs under `~/.pi/agent/sessions`
- Herdr's agents and terminals
- `nvidia-smi`, `/proc` and disk usage for the machine panel
- `gh` for open PRs and issues owned by the logged-in account
- a local 9router gateway on `127.0.0.1:20128` for plan limits (reads its CLI token from `~/.9router`; the token is never printed or stored)
- a Strata server on `127.0.0.1:8090` and its log under `~/repos/Strata/terminal/`
- pi-subagents run records in `/tmp/pi-subagents-uid-<uid>/async-subagent-runs`

Caches go to `~/.cache/herdr-fleet/`.

## Tests

```sh
cd mods/fleet && python3 test_collect.py
```
