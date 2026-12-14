# herdr-fleet

A dashboard for the [Herdr](https://herdr.dev) desktop app. It adds a `fleet` layout with two pages: Work, for the agent you're focused on, and Stats, for token use, plan limits, subagent runs and open GitHub work. The synthwave84 theme it uses in dark mode is included.

The Work page reads session details from Pi, Claude Code and Codex. Every data source is optional: a panel whose source is missing says so and the rest of the dashboard still works.

## Requirements

- Herdr desktop app (`herdr-app`), tested with 0.1.21
- Python 3.9 or newer on `PATH` as `python3` (standard library only)
- Linux or macOS. The CPU, RAM and disk panel reads `/proc` on Linux and `top`, `vm_stat` and `sysctl` on macOS. Windows is not supported.

## Install

```sh
git clone https://github.com/raddue/herdr-fleet.git
cd herdr-fleet
APP="${HERDR_APP_HOME:-$HOME/.config/herdr-app}"
mkdir -p "$APP/layouts" "$APP/themes" "$APP/mods"
cp layouts/fleet.json "$APP/layouts/"
cp themes/synthwave84.json "$APP/themes/"
cp -r mods/fleet "$APP/mods/"
herdr-app check "$APP/mods/fleet"
```

The copy overwrites any layout, theme or mod you already have named `fleet` or `synthwave84`, so check first.

Open it from the command palette ("Fleet dashboard") or run `herdr-app do layout.switch '{"name":"fleet"}'`. "Back to Herdr" in its top bar returns you to the layout you came from.

To remove it, delete those three paths and `~/.cache/herdr-fleet/`.

## Data sources

The mod runs `mods/fleet/collect.py`, which reads local files and services and prints JSON. It writes caches to `~/.cache/herdr-fleet/` and sends nothing off the machine except the `gh` calls below.

| Panel | Source | Without it |
| --- | --- | --- |
| Tokens | Claude Code logs in `~/.claude/projects`, Codex logs in `~/.codex/sessions`, and Pi logs in `~/.pi/agent/sessions` (`$PI_CODING_AGENT_DIR` is honored). Tokens count input, output and cache. | empty charts |
| Session header | Pi, Claude Code and Codex session logs | session details unavailable |
| Session insights | Pi session logs only | empty charts |
| Agents list | Herdr's own agent and terminal list | always available |
| This machine | `/proc` (Linux) or `top`/`vm_stat`/`sysctl` (macOS), disk usage, `pmset` (macOS) or `/sys/class/power_supply` (Linux) for the battery, and `nvidia-smi` for VRAM | VRAM and battery rows hidden without them. Time left comes from macOS only. |
| GitHub, PRs going quiet | `gh` CLI, logged in; lists open PRs and issues you own | shows the `gh` error |
| Plan limits, quota runway | a local [9router](https://github.com/decolua/9router) gateway, using the CLI token it keeps in `~/.9router` (never printed or stored). Without 9router, the Usage Widget's `usage-current.json` (monthly percent and reset only) | panels hidden when neither source is set up |
| Missions | [pi-subagents](https://github.com/nicobailon/pi-subagents) async run records in its temp folder | empty |
| Strata incidents | a local Strata model server's `/health` and log | "No Strata server or log found" |

The + in the Agents card opens a plain terminal in a new space of its own, so renaming it never renames another agent's space. It shows under Terminals in the Agents card and on the Work page right away.

A session counts as working while one of its Herdr workers or background pi-subagents runs is working. The Working and Needs you totals count every agent once, workers included.

Clicking a session's last message jumps to it in Pi. That click runs `hc keys`, so it needs Herdr Core's `hc` on `PATH`.

### Settings

Defaults suit one particular machine. Override them with environment variables set where `herdr-app` starts:

- `FLEET_USAGE_WIDGET_FILE` (default `~/Library/Application Support/com.usagewidget.app/usage-current.json`)
- `FLEET_9ROUTER_URL` (default `http://127.0.0.1:20128`) and `FLEET_9ROUTER_HOME` (default `~/.9router`)
- `FLEET_STRATA_URL` (default `http://127.0.0.1:8090`) and `FLEET_STRATA_LOG` (default `~/repos/Strata/terminal/strata-qwen4-35b-a3b-compact.log`)
- `PI_CODING_AGENT_DIR` and `PI_SUBAGENTS_TEMP_ROOT`, the same variables Pi and pi-subagents read
- `FLEET_HERDR_TERMINALS` (default `~/.local/state/herdr-core/default/terminals.json`), where Herdr Core lists terminals and their program PIDs

## Tests

```sh
cd mods/fleet && python3 test_collect.py
```

The last check renders the Strata card through `main.js` and needs Node 22 or newer; it is skipped when `node` is missing.

## License

MIT
