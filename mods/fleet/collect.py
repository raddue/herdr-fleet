"""Data for the fleet dashboard. Stdlib only.

python3 collect.py usage | system | github
Prints one JSON object. The mod runs it through exec().
"""
import glob, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from datetime import datetime, timedelta

PI_DIR = os.path.expanduser(os.environ.get("PI_CODING_AGENT_DIR") or "~/.pi/agent")
SESSIONS = os.path.join(PI_DIR, "sessions")
CACHE = os.path.expanduser("~/.cache/herdr-fleet/usage.json")
SESSION_CACHE = os.path.expanduser("~/.cache/herdr-fleet/session.json")
GROUPS = {"cc": "claude", "anthropic": "claude", "cx": "codex", "openai": "codex", "openai-codex": "codex"}


def group(provider, model):
    prefix = model.split("/")[0] if "/" in model else ""
    if prefix in GROUPS or provider in GROUPS:
        return GROUPS.get(prefix) or GROUPS[provider]
    return "local" if "local" in provider else (provider or "other")


def project(cwd):
    cwd = cwd.rstrip("/")
    return "~" if cwd == os.path.expanduser("~") else os.path.basename(cwd) or "?"


def new_entry():
    return {"offset": 0, "head": "", "project": None, "tokens": {}, "turns": {},
            "total": 0, "count": 0, "model": None, "thinking": None, "context": 0, "prompt": None, "asks": False,
            "last_id": None, "codex_total": 0}  # last Claude message id counted; Codex's running total


def fresh(e, path, size):
    """The cached entry if it still describes this file, else a new one.
    shortcut: a rewrite is detected by a shrink or a change in the first or last 4 KiB already read;
    a same-size edit only in the middle of a big file is missed. Pi only appends; hash all of it if
    that ever changes (slow: GBs of logs)."""
    if not valid(e) or e["offset"] > size:
        return new_entry()
    if e["offset"] and head(path, e["offset"]) != e["head"]:
        return new_entry()
    return e


def valid(e):
    """Only this script writes the cache, but a bad entry must not crash every later run."""
    ints = lambda d: isinstance(d, dict) and all(isinstance(v, int) for v in d.values())
    return (isinstance(e, dict) and not set(new_entry()) - set(e)
            and isinstance(e["offset"], int) and e["offset"] >= 0
            and (e["project"] is None or isinstance(e["project"], str))
            and isinstance(e["tokens"], dict) and all(ints(v) for v in e["tokens"].values())
            and ints(e["turns"]) and isinstance(e["head"], str)
            and all(isinstance(e[k], int) for k in ("total", "count", "context")))


def head(path, upto):
    """A fingerprint of what was already read: its first and last 4 KiB."""
    with open(path, "rb") as f:
        h = hashlib.sha1(f.read(min(upto, 4096)))
        if upto > 4096:
            f.seek(max(4096, upto - 4096))
            h.update(f.read(upto - f.tell()))
        return h.hexdigest()


def text_of(content):
    if isinstance(content, str):
        return content
    return " ".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


CLAUDE_DIR = os.path.expanduser("~/.claude/projects")
CODEX_DIR = os.path.expanduser("~/.codex/sessions")
OTHERS = [(CLAUDE_DIR, "claude"), (CODEX_DIR, "codex")]  # Claude Code and Codex session logs, read next to Pi's


def typed(content):
    """What the person typed in a Claude Code user message: its text, not a tool result."""
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return content.strip() if isinstance(content, str) and not content.lstrip().startswith("<") else None


def scan_other(kind, raw, entry):
    """One line of a Claude Code or Codex session log. Claude: an assistant message's four token counts,
    once per message id (a message is logged once per content block). Codex: the growth of its running total."""
    if kind == "claude":
        if all(key not in raw for key in (b'"usage"', b'"cwd"', b'"user"')):
            return
        o = json.loads(raw)
        if entry["project"] is None and o.get("cwd"):
            entry["project"] = project(o["cwd"])
        if o.get("type") == "user" and not o.get("isMeta") and not o.get("isSidechain"):
            entry["prompt"] = typed(o["message"].get("content")) or entry["prompt"]
        if o.get("type") != "assistant":
            return
        m = o["message"]
        if m.get("model") == "<synthetic>" or (m.get("id") and m["id"] == entry["last_id"]):
            return
        entry["last_id"] = m.get("id")
        u = m["usage"]
        n = sum(int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        model = m.get("model")
    else:
        if b'"token_count"' not in raw and b'"session_meta"' not in raw and b'"user_message"' not in raw and b'"turn_context"' not in raw:
            return
        o = json.loads(raw)
        p = o["payload"]
        if o.get("type") == "session_meta":
            entry["project"] = entry["project"] or project(p.get("cwd") or "")
            return
        if o.get("type") == "turn_context":
            entry["model"] = p.get("model") or entry["model"]
            return
        if p.get("type") == "user_message":
            entry["prompt"] = (p.get("message") or "").strip() or entry["prompt"]
            return
        info = p.get("info")
        if p.get("type") != "token_count" or not isinstance(info, dict):
            return
        total = int(info["total_token_usage"]["total_tokens"])
        n, entry["codex_total"] = total - entry["codex_total"], max(total, entry["codex_total"])
        if n <= 0:
            return
        model = None
    d = datetime.fromisoformat(o["timestamp"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    day = entry["tokens"].setdefault(d, {})
    day[kind] = day.get(kind, 0) + n
    entry["turns"][d] = entry["turns"].get(d, 0) + 1
    entry["total"] += n
    entry["count"] += 1
    entry["context"] = n
    entry["model"] = model or entry["model"]


def scan(path, entry, kind="pi"):
    """Read complete lines from entry['offset'] on; add to entry's buckets."""
    with open(path, "rb") as f:
        f.seek(entry["offset"])
        data = f.read()
    end = data.rfind(b"\n") + 1  # a half-written last line waits for the next run
    for raw in data[:end].splitlines():
        if kind != "pi":
            try:
                scan_other(kind, raw, entry)
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
            continue
        if b'"cwd"' in raw and entry["project"] is None:
            try:
                o = json.loads(raw)
                if o.get("type") == "session":
                    entry["project"] = project(o.get("cwd", ""))
            except ValueError:
                pass
        if b'"usage"' not in raw and b'"user"' not in raw and b"thinkingLevel" not in raw and b"modelId" not in raw:
            continue
        try:
            o = json.loads(raw)
            if o.get("type") == "thinking_level_change":
                entry["thinking"] = o.get("thinkingLevel")
                continue
            if o.get("type") == "model_change":
                entry["model"] = o.get("modelId")
                continue
            m = o["message"]
            if m.get("role") == "user":
                entry["prompt"] = text_of(m.get("content"))[:400] or entry["prompt"]
                entry["asks"] = False  # the person answered
                continue
            if m.get("role") != "assistant":
                continue
            entry["asks"] = ends_on_question(m.get("content") or [])  # a tool call means it kept working
            ts = datetime.fromisoformat(o["timestamp"].replace("Z", "+00:00")).astimezone()
            n = int(m["usage"].get("totalTokens") or 0)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        entry["total"] += n
        entry["count"] += 1
        entry["context"] = n
        entry["model"] = m.get("model") or entry["model"]
        entry["thinking"] = m.get("thinkingLevel") or entry["thinking"]
        d = ts.strftime("%Y-%m-%d")
        g = group(m.get("provider") or "", m.get("model") or "")
        day = entry["tokens"].setdefault(d, {})
        day[g] = day.get(g, 0) + n
        entry["turns"][d] = entry["turns"].get(d, 0) + 1
    entry["offset"] += end
    entry["head"] = head(path, entry["offset"])


def usage(root=SESSIONS, cache=CACHE, now=None, days=30, others=()):
    now = now or time.time()
    today = datetime.fromtimestamp(now).astimezone().date()
    window = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    old = load(cache)
    new, tokens, activity = {}, {}, {}
    for base, kind, dirpath, files in ((b, k, dp, fs) for b, k in [(root, "pi"), *others] for dp, _, fs in os.walk(b)):
        for name in files:
            if not name.endswith(".jsonl"):
                continue
            p = os.path.join(dirpath, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_mtime < now - (days + 1) * 86400:
                continue
            e = fresh(old.get(p), p, st.st_size)
            if e["offset"] < st.st_size:
                try:
                    scan(p, e, kind)
                except OSError:
                    continue
            new[p] = e
            proj = e["project"] or project(os.path.basename(dirpath).strip("-").replace("-", "/"))
            for d in window:
                for g, n in e["tokens"].get(d, {}).items():
                    tokens.setdefault(d, {})[g] = tokens.get(d, {}).get(g, 0) + n
                if e["turns"].get(d):
                    a = activity.setdefault(d, {})
                    a[proj] = a.get(proj, 0) + e["turns"][d]
    save(cache, new)
    return {"days": window, "tokens": tokens, "activity": activity}


def load(cache):
    try:
        with open(cache) as f:
            old = json.load(f)
        return old if isinstance(old, dict) else {}
    except Exception:
        return {}


def save(cache, data):
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(cache), suffix=".tmp")  # unique: two dashboards may save at once
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp, cache)
    except BaseException:
        os.unlink(tmp)
        raise


def session_files(kind, root, cwd):
    """Candidate session logs for a working folder, any order."""
    if kind == "pi":
        # Pi's folder name for a cwd: drop the leading slash, then / \\ : become "-".
        folder = os.path.join(root, "--" + re.sub(r"[/\\:]", "-", re.sub(r"^[/\\]", "", cwd)) + "--")
    elif kind == "claude":
        folder = os.path.join(root, re.sub(r"[^A-Za-z0-9]", "-", cwd))  # Claude Code's folder name for a cwd
    else:
        # Codex files its logs by date; the folder is in each log's first line. Look at the 200 newest.
        every = [os.path.join(d, n) for d, _, fs in os.walk(root) for n in fs if n.endswith(".jsonl")]
        out = []
        for f in sorted(every, key=os.path.getmtime, reverse=True)[:200]:
            try:
                with open(f, "rb") as h:
                    meta = json.loads(h.readline())
                if meta["payload"]["cwd"] == cwd:
                    out.append(f)
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return out
    try:
        return [os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".jsonl")]
    except OSError:
        return []


def session(cwd, root=None, cache=SESSION_CACHE, app="pi"):
    """The session for a working folder: model, context, last prompt, totals. app is the agent's
    program: pi (default), claude-code or codex.
    shortcut: neither Pi nor the others expose which file a live process writes, so this takes the
    newest session in the folder; two sessions in one folder show the busier one."""
    kind = {"claude-code": "claude", "codex": "codex"}.get(app, "pi")
    root = root or {"pi": SESSIONS, "claude": CLAUDE_DIR, "codex": CODEX_DIR}[kind]
    files = session_files(kind, root, cwd)
    if not files:
        return {"error": f"no {'Pi' if kind == 'pi' else app} session for {cwd}"}
    p = max(files, key=os.path.getmtime)
    old = load(cache)
    size = os.path.getsize(p)
    e = fresh(old.get(p), p, size)
    if e["offset"] < size:
        scan(p, e, kind)
    if e != old.get(p):
        save(cache, {k: v for k, v in old.items() if os.path.exists(k)} | {p: e})
    return {"file": p, "id": os.path.basename(p).rsplit("_", 1)[-1][:-6], "model": e["model"],
            "thinking": e["thinking"], "context": e["context"], "prompt": e["prompt"],
            "tokens": e["total"], "turns": e["count"], "updated": os.path.getmtime(p), "asks": e["asks"]}


def parse_top_cpu(text):
    """CPU busy % from the last "CPU usage:" line of `top -l 2` (the first sample is since boot)."""
    idle = re.findall(r"CPU usage:.*?([\d.]+)% idle", text)
    if not idle:
        raise ValueError("no CPU usage line")
    return round(100 - float(idle[-1]), 1)


def parse_vm_stat(text):
    """Bytes available to apps from `vm_stat`: free + inactive + speculative + purgeable pages."""
    page = re.search(r"page size of (\d+) bytes", text)
    pages = [re.search(rf"^Pages {k}:\s+(\d+)", text, re.M) for k in ("free", "inactive", "speculative")]
    if not page or not all(pages):
        raise ValueError("unrecognised vm_stat output")
    purgeable = re.search(r"^Pages purgeable:\s+(\d+)", text, re.M)
    return (sum(int(p.group(1)) for p in pages) + (int(purgeable.group(1)) if purgeable else 0)) * int(page.group(1))


def parse_pmset(text):
    """Battery from `pmset -g batt`: {pct, state, minutes left or to full}. None without a battery;
    minutes is None while macOS has no estimate ("(no estimate)", or 0:00 before it settles)."""
    m = re.search(r"(\d+)%;\s*([^;]+?)\s*(?:;\s*(?:(\d+):(\d+) remaining|\(no estimate\)))?\s+present", text)
    if not m:
        return None
    minutes = int(m.group(3)) * 60 + int(m.group(4)) if m.group(3) else None
    return {"pct": int(m.group(1)), "state": m.group(2), "minutes": minutes or None}


def battery():
    try:
        if sys.platform == "darwin":
            return parse_pmset(subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5, check=True).stdout)
        b = next(p for p in sorted(glob.glob("/sys/class/power_supply/BAT*")))  # shortcut: Linux gets percent and state, no ETA
        with open(b + "/capacity") as f, open(b + "/status") as g:
            return {"pct": int(f.read()), "state": g.read().strip().lower(), "minutes": None}
    except (OSError, subprocess.SubprocessError, ValueError, StopIteration):
        return None


def cpu_mem():
    """(cpu busy %, MemAvailable kB, MemTotal kB). /proc on Linux, top/vm_stat/sysctl on macOS."""
    if sys.platform == "darwin":
        run = lambda *a: subprocess.run(a, capture_output=True, text=True, timeout=10, check=True).stdout
        cpu = parse_top_cpu(run("top", "-l", "2", "-n", "0", "-s", "1"))
        return cpu, parse_vm_stat(run("vm_stat")) // 1024, int(run("sysctl", "-n", "hw.memsize")) // 1024
    if not os.path.exists("/proc/stat"):
        raise SystemExit("machine stats need Linux (/proc) or macOS")  # shortcut: no Windows reader
    def cpu_times():
        with open("/proc/stat") as f:
            v = [int(x) for x in f.readline().split()[1:]]
        return v[3] + v[4], sum(v)
    i1, t1 = cpu_times()
    time.sleep(0.25)
    i2, t2 = cpu_times()
    mem = {}
    with open("/proc/meminfo") as f:
        for l in f:
            k, v = l.split(":")
            mem[k] = int(v.split()[0])
    return 100 * (1 - (i2 - i1) / max(t2 - t1, 1)), mem["MemAvailable"], mem["MemTotal"]


def system():
    cpu, avail, total = cpu_mem()
    du = shutil.disk_usage(os.path.expanduser("~"))
    vram = None  # first GPU's [used, total] MiB; None without nvidia-smi
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5, check=True)
        vram = [int(x) for x in r.stdout.splitlines()[0].split(",")]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        pass
    return {
        "vram": round(100 * vram[0] / vram[1], 1) if vram else None,
        "vram_gb": [round(vram[0] / 1024, 1), round(vram[1] / 1024, 1)] if vram else None,
        "cpu": round(cpu, 1),
        "ram": round(100 * (1 - avail / total), 1),
        "ram_gb": [round((total - avail) / 1048576, 1), round(total / 1048576, 1)],
        "disk": round(100 * du.used / du.total, 1),
        "battery": battery(),
        "load": os.getloadavg()[0],
        "cores": os.cpu_count(),
    }


def github(gh="gh"):
    fields = "repository,number,title,url,updatedAt"
    out = {"prs": [], "issues": [], "error": None}
    try:
        login = subprocess.run([gh, "api", "user", "-q", ".login"], capture_output=True, text=True, timeout=20, check=True).stdout.strip()
        for kind, key in (("prs", "prs"), ("issues", "issues")):
            r = subprocess.run([gh, "search", kind, "--owner", login, "--state", "open", "--limit", "100",
                                "--sort", "updated", "--json", fields + (",isDraft" if kind == "prs" else "")],
                               capture_output=True, text=True, timeout=30, check=True)
            out[key] = [{**x, "repository": x["repository"]["name"]} for x in json.loads(r.stdout)]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as e:
        out["error"] = (getattr(e, "stderr", None) or str(e)).strip()[:200]
    return out



def asks(cwds, root=SESSIONS, cache=SESSION_CACHE):
    """{cwd: True} when that folder's Pi session ended its last turn on a question to the person.
    shortcut: Herdr reports a finished Pi as "done" whether it asked something or not, so this
    looks for a "?" near the end of the last reply; replace it when Pi reports a waiting state."""
    out = {}
    for cwd in cwds:
        s = session(cwd, root, cache)
        out[cwd] = bool(s.get("asks"))
    return out



NINEROUTER = os.environ.get("FLEET_9ROUTER_URL", "http://127.0.0.1:20128")
NINEROUTER_HOME = os.path.expanduser(os.environ.get("FLEET_9ROUTER_HOME", "~/.9router"))


def ninerouter_get(path):
    """GET a 9router dashboard API path with its CLI token: the same token the `9router` CLI
    derives from machine-id and auth/cli-secret. Never stored or printed; localhost only."""
    import urllib.request
    with open(os.path.join(NINEROUTER_HOME, "machine-id")) as f:
        raw = f.read().strip()
    with open(os.path.join(NINEROUTER_HOME, "auth", "cli-secret")) as f:
        secret = f.read().strip()
    token = hashlib.sha256((raw + "9r-cli-auth" + secret).encode()).hexdigest()[:16]
    req = urllib.request.Request(NINEROUTER + path, headers={"x-9r-cli-token": token})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def quota_label(key):
    """9router's quota names to short labels. Codex's only window ("session") is weekly."""
    k = key.lower()
    if "5h" in k or "five" in k:
        return "5h"
    if k == "session":
        return "Weekly"
    name = k.replace("(7d)", "").replace("weekly", "").strip()
    if "7d" in k or "weekly" in k:
        return "Weekly" + (" " + name if name else "")
    return key


def gemini_limits():
    """Manual snapshot only. Keep raw CLI output and account data out of Fleet."""
    try:
        # GUI launches may omit user bins and Homebrew from PATH.
        bins = [os.path.expanduser('~/.local/bin'), '/opt/homebrew/bin', '/usr/local/bin']
        exe = shutil.which('agy') or shutil.which('agy', path=os.pathsep.join(bins)) or 'agy'
        result = subprocess.run([exe, 'usage', '--json'], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, check=True, timeout=12)
        labels = {'Five Hour Limit Remaining': '5h', 'Weekly Limit Remaining': 'Weekly'}
        found = {}
        for line in json.loads(result.stdout)['response'].splitlines():
            fields = line.split('\t')
            if len(fields) != 4 or fields[0] != 'Gemini Models' or fields[1] not in labels:
                continue
            _, window, remaining, reset = fields
            if not re.fullmatch(r'\d{1,3}(?:\.\d+)?%', remaining) or float(remaining[:-1]) > 100:
                continue
            if reset:
                datetime.fromisoformat(reset.replace('Z', '+00:00'))
            label = labels[window]
            found[label] = dict(label=label, used=round(100 - float(remaining[:-1]), 2), resetAt=reset or None)
        if found:
            return dict(provider='gemini', quotas=[found[k] for k in ('5h', 'Weekly') if k in found])
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return dict(provider='gemini', quotas=[], error='Usage unavailable. Check agy usage.')


def limits(get=None):
    """Plan limits (5h, weekly) per active OAuth account, as 9router's Quota page shows them."""
WIDGET_FILE = os.path.expanduser(os.environ.get("FLEET_USAGE_WIDGET_FILE") or
                                 "~/Library/Application Support/com.usagewidget.app/usage-current.json")


def widget_limits(path=WIDGET_FILE):
    """Monthly plan use from the Usage Widget's usage-current.json (macOS menu bar app), in limits()'s shape.
    None when the file is missing or unreadable. Percent and reset only: dollar figures stay out of the UI."""
    try:
        with open(path) as f:
            w = json.load(f)
        out = {"accounts": [], "error": None}
        for p in ("claude", "codex"):
            v = w.get(p)
            if not isinstance(v, dict) or v.get("status") == "hidden":
                continue
            acct = {"provider": p, "key": hashlib.sha256(("fleet-widget:" + p).encode()).hexdigest()[:10],
                    "plan": None, "quotas": [], "error": None}
            if v.get("status") == "ok" and isinstance(v.get("percent_used"), (int, float)):
                acct["quotas"].append({"label": "Monthly", "used": round(v["percent_used"], 1), "resetAt": v.get("resets_on")})
            else:
                acct["error"] = "usage widget has no figure (" + str(v.get("status")) + ")"
            out["accounts"].append(acct)
        return out if out["accounts"] else None
    except (OSError, ValueError, AttributeError):
        return None


def limits(get=None, widget=WIDGET_FILE):
    """Plan limits (5h, weekly) per active OAuth account, as 9router's Quota page shows them.
    Without a reachable 9router, falls back to the Usage Widget's monthly figures."""
    get = get or ninerouter_get
    out = {"accounts": [], "error": None}
    try:
        conns = get("/api/providers").get("connections", [])
    except FileNotFoundError:  # no 9router on this machine: the mod hides the limits panels
        out["absent"] = True
        return widget_limits(widget) or out
    except Exception as e:
        out["error"] = str(e)[:200]
        return widget_limits(widget) or out
    for c in conns:
        if not c.get("isActive") or c.get("authType") != "oauth":
            continue  # API-key providers have no plan limits
        # key: an opaque, stable per-account id for the runway history; never the raw id, name or email.
        key = hashlib.sha256(("fleet-account:" + str(c.get("id"))).encode()).hexdigest()[:10]
        acct = {"provider": c.get("provider"), "key": key, "plan": None, "quotas": [], "error": None}
        try:
            u = get(f"/api/usage/{c['id']}")
            acct["plan"] = u.get("plan")
            for key, q in (u.get("quotas") or {}).items():
                if isinstance(q, dict) and isinstance(q.get("used"), (int, float)) and not q.get("unlimited"):
                    acct["quotas"].append({"label": quota_label(key), "used": q["used"], "resetAt": q.get("resetAt")})
            acct["quotas"].sort(key=lambda q: (q["label"] != "5h", q["label"]))
        except Exception as e:
            acct["error"] = str(e)[:200]
        out["accounts"].append(acct)
    return out


STRATA_LOG = os.path.expanduser(os.environ.get("FLEET_STRATA_LOG", "~/repos/Strata/terminal/strata-qwen4-35b-a3b-compact.log"))
STRATA = os.environ.get("FLEET_STRATA_URL", "http://127.0.0.1:8090")

def strata_health():
    import urllib.request
    with urllib.request.urlopen(STRATA + "/health", timeout=2) as r:
        return json.load(r)

STRATA_CACHE = os.path.expanduser("~/.cache/herdr-fleet/strata.json")

def strata(log=STRATA_LOG, health=None, cache=STRATA_CACHE):
    """Engine starts and startup faults from the Strata log (historical), plus /health now.
    Faults are named by a fixed category, never the raw line (paths, arguments).
    The log is read incrementally: untouched, not opened; appended, only new lines; replaced, from 0."""
    c = load(cache)
    e = c if c.get("version") == CACHE_VERSION and isinstance(c.get("events"), list) else {}
    e = {"offset": e.get("offset", 0), "head": e.get("head", ""), "stat": e.get("stat"), "at": e.get("at"),
         "starts": e.get("starts", 0), "faults": e.get("faults", 0), "events": e.get("events", [])}
    try:
        st = os.stat(log)
        go = resume(log, e, st)
        if go is not None:
            if not go:
                e.update(offset=0, head="", at=None, starts=0, faults=0, events=[])
            data, e["offset"] = read_from(log, e["offset"])
            for l in data.decode(errors="replace").splitlines():
                m = re.match(r"\[strata\] (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) engine started", l)
                if m:
                    e["at"] = m.group(1)
                    e["starts"] += 1
                    e["events"].append({"kind": "start", "at": e["at"]})
                elif "out of memory" in l.lower():
                    e["faults"] += 1
                    what = "MTP init: out of memory" if l.startswith("MTP init") else "engine: out of memory"  # fixed labels only
                    e["events"].append({"kind": "fault", "at": e["at"], "what": what})
            e["events"] = e["events"][-30:]
            e["head"] = head(log, e["offset"])
            e["stat"] = stat_id(st)  # identity seen, even with a half-written last line (offset stops before it)
            save(cache, {"version": CACHE_VERSION, **e})
    except OSError:
        e = {"starts": 0, "faults": 0, "events": []}
    try:
        h = (health or strata_health)()
        h = {"ok": h.get("status") == "ok", "loaded": bool(h.get("loaded")), "model": h.get("model")}
    except Exception:
        h = None
    return {"starts": e["starts"], "faults": e["faults"], "events": e["events"], "health": h}

# Same location pi-subagents uses: $PI_SUBAGENTS_TEMP_ROOT, else <tmp>/pi-subagents-uid-<uid> (or the user name).
_scope = f"uid-{os.getuid()}" if hasattr(os, "getuid") else os.environ.get("USERNAME") or os.environ.get("USER") or "user"
RUNS = os.path.join(os.environ.get("PI_SUBAGENTS_TEMP_ROOT") or os.path.join(tempfile.gettempdir(), "pi-subagents-" + _scope),
                    "async-subagent-runs")
RUNS_CACHE = os.path.expanduser("~/.cache/herdr-fleet/runs.json")
INSIGHTS_CACHE = os.path.expanduser("~/.cache/herdr-fleet/insights.json")
LIMITS_HISTORY = os.path.expanduser("~/.cache/herdr-fleet/limits-history.json")
MODELS = os.path.join(PI_DIR, "models.json")
CACHE_VERSION = 4  # bump when what a cache entry holds changes: older entries are rescanned
STALE_MS = 15 * 60 * 1000  # a "running" run with no activity this long is shown as stale

def read_from(path, offset):
    """Complete lines from offset on, and where the next read starts."""
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n") + 1
    return data[:end], offset + end

def stat_id(st):
    """A file's observed identity: inode, size and change time."""
    return [st.st_ino, st.st_size, st.st_mtime_ns]

def resume(path, e, st):
    """How to continue reading path for cache entry e (stat = identity last seen, offset = complete lines read):
    None = untouched, skip without opening; True = appended, read on from offset; False = changed, start over."""
    # shortcut: a same-inode, same-size write with an identical reported mtime_ns cannot be told apart;
    # hash the whole file if that ever matters (slow on GBs of logs).
    if stat_id(st) == e.get("stat"):
        return None
    ino, size, _ = e.get("stat") or [None, None, None]
    if ino is not None and (ino != st.st_ino or st.st_size <= size):
        return False  # replaced (new inode), shrunk, or rewritten in place at the same size
    if st.st_size < e["offset"]:
        return False
    return not e["offset"] or head(path, e["offset"]) == e["head"]  # growth: the read part must be unchanged

def median(xs):
    xs = sorted(xs)
    return (xs[(len(xs) - 1) // 2] + xs[len(xs) // 2]) / 2

def versioned(cache, key):
    """The cache's entries when written by this version, else none (everything is rescanned)."""
    c = load(cache)
    return c.get(key) if c.get("version") == CACHE_VERSION and isinstance(c.get(key), dict) else {}

def run_entry(d, old):
    """One async run: allowlisted status fields and its steps, reading only new events."""
    st = os.stat(os.path.join(d, "status.json"))
    e = old if isinstance(old, dict) and old.get("sstat") == stat_id(st) else None  # inode, size and mtime_ns
    if e is None:
        with open(os.path.join(d, "status.json")) as f:
            s = json.load(f)
        keep = ("runId", "mode", "state", "startedAt", "endedAt", "lastActivityAt", "lastUpdate", "deadlineAt", "parentWorkflowRunId")
        home = None
        sid = s.get("sessionId")
        if isinstance(sid, str) and sid.endswith(".jsonl") and os.path.isfile(sid):
            with open(sid, errors="replace") as f:
                try:
                    home = json.loads(f.readline()).get("cwd")
                except ValueError:
                    pass
        e = {"sstat": stat_id(st), "status": {k: s.get(k) for k in keep}, "cwd": project(s.get("cwd") or ""), "home": home,
             "offset": (old or {}).get("offset", 0), "head": (old or {}).get("head", ""), "stat": (old or {}).get("stat"),
             "steps": (old or {}).get("steps", {}), "last": (old or {}).get("last", 0)}
    ev = os.path.join(d, "events.jsonl")
    e["unread"] = False
    try:
        est = os.stat(ev)
    except FileNotFoundError:  # no events (yet, or any more): a status-only mission
        e.update(offset=0, head="", stat=None, steps={}, last=0)
        return e
    except OSError:
        e["unread"] = True  # keep what was read, but do not show it as current
        return e
    try:
        go = resume(ev, e, est)
        if go is None:
            return e  # untouched since the last read: not opened
        data, nxt = read_from(ev, e["offset"] if go else 0)
    except FileNotFoundError:  # removed after the stat: a status-only mission, as above
        e.update(offset=0, head="", stat=None, steps={}, last=0)
        return e
    except OSError:
        e["unread"] = True  # unreadable: keep what was read, shown as stale
        return e
    if not go:
        e["offset"], e["head"], e["steps"], e["last"] = 0, "", {}, 0
    if data:
        for raw in data.splitlines():
            if b"subagent.step." not in raw:
                continue
            try:
                o = json.loads(raw)
                kind = o["type"].rsplit(".", 1)[1]
                step = e["steps"].setdefault(str(o.get("stepIndex", 0)), {"agent": o.get("agent"), "start": o["ts"], "end": None})
                e["last"] = max(e["last"], o["ts"])
                if kind in ("completed", "failed"):
                    tok = o.get("tokens") or {}
                    step.update(end=o["ts"], ms=o.get("durationMs"), done=kind == "completed", exit=o.get("exitCode"),
                                tokens=tok.get("total") or 0, peak=tok.get("windowPeak") or 0)
            except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                continue
    e["offset"] = nxt
    try:
        e["head"] = head(ev, e["offset"])
    except OSError:  # gone or unreadable after the read: keep the steps, shown as stale, and reread next time
        e.update(unread=True, stat=None)
        return e
    e["stat"] = stat_id(est)  # identity seen; a half-written last line is resumed from offset once it grows
    return e

def missions(root=RUNS, cache=RUNS_CACHE, now=None):
    """Retained async subagent runs as missions: a root run (or workflow) with one lane per worker step."""
    now_ms = (now or time.time()) * 1000
    old, runs = versioned(cache, "runs"), {}
    try:
        names = os.listdir(root)
    except OSError:
        names = []
    for name in names:
        d = os.path.join(root, name)
        try:
            runs[name] = run_entry(d, json.loads(json.dumps(old.get(name))))  # a copy: changes must show against old
        except (OSError, ValueError, AttributeError):
            continue
    if runs != old:
        save(cache, {"version": CACHE_VERSION, "runs": runs})
    lanes, roles, state = {}, {}, {}
    for rid, e in runs.items():
        s = e["status"]
        last = max(e["last"], s.get("lastActivityAt") or 0, s.get("lastUpdate") or 0)
        stale = e.get("unread") or s.get("state") == "running" and (now_ms - last > STALE_MS or (s.get("deadlineAt") or now_ms + 1) < now_ms)
        # The run's own outcome, for a mission with no step events yet.
        state[rid] = "stale" if e.get("unread") else "failed" if s.get("state") == "failed" else "stale" if stale else "running" if s.get("state") == "running" else "ok" if s.get("state") == "complete" else "stale"
        for step in e["steps"].values():
            closed = step["end"] is not None
            outcome = "stale" if e.get("unread") else ("ok" if step["done"] and not step["exit"] else "failed") if closed else \
                      "failed" if s.get("state") == "failed" else "stale" if stale or s.get("state") != "running" else "running"
            lanes.setdefault(s.get("parentWorkflowRunId") if s.get("parentWorkflowRunId") in runs else rid, []).append({
                "run": rid, "agent": step["agent"] or "?", "start": step["start"], "end": step["end"],
                "ms": step["ms"] if closed else max(0, int(now_ms - step["start"])), "outcome": outcome,
                "tokens": step.get("tokens", 0), "peak": step.get("peak", 0), "exit": step.get("exit"),
                "deadline": s.get("deadlineAt"), "cwd": e["cwd"]})
            if closed and step["done"]:
                r = roles.setdefault(step["agent"] or "?", [])
                r.append((step["ms"] or 0, step["tokens"], step["peak"]))
    out = []
    for rid, e in runs.items():
        s = e["status"]
        if s.get("parentWorkflowRunId") in runs:
            continue
        ls = sorted(lanes.get(rid, []), key=lambda l: l["start"])
        kinds = {l["outcome"] for l in ls} or {state[rid]}
        out.append({"id": rid, "mode": s.get("mode"), "start": s.get("startedAt") or (ls[0]["start"] if ls else None), "home": e["home"], "cwd": e["cwd"],
                    "outcome": next((k for k in ("failed", "running", "stale") if k in kinds), "ok"),
                    "tokens": sum(l["tokens"] for l in ls), "lanes": ls})
    out.sort(key=lambda m: -(m["start"] or 0))
    return {"missions": out[:20], "runs": len(runs), "total": len(out),
            "roles": sorted(({"agent": a, "steps": len(v), "ms": median([x[0] for x in v]), "tokens": median([x[1] for x in v]),
                              "peak": max(x[2] for x in v)} for a, v in roles.items()), key=lambda r: -r["steps"])}

def ends_on_question(content):
    """A reply with no tool call whose end asks something: "Which first? I'll wait." still asks."""
    if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "toolCall" for c in content):
        return False
    return "?" in text_of(content).strip()[-300:]

def new_insight():
    return {"offset": 0, "head": "", "stat": None, "project": None, "cwd": None, "model": None, "selModel": None, "thinking": None, "await": None,
            "asks": False, "context": 0, "ctxModel": None, "turns": 0, "last": 0, "days": {}, "marks": []}

def mark(e, ts, kind, n=1):
    e["marks"].append([ts, kind, n])
    del e["marks"][:-120]  # a flight keeps its latest 120 markers

def scan_insight(path, e):
    """Read complete new lines: counts and categories only, never text, arguments or output."""
    with open(path, "rb") as f:
        f.seek(e["offset"])
        data = f.read()
    end = data.rfind(b"\n") + 1
    for raw in data[:end].splitlines():
        if not (b'"assistant"' in raw or b'"user"' in raw or b"pi-stamp" in raw or b'"compaction"' in raw or b"_change" in raw
                or b'"session"' in raw or (b'"isError":' in raw or b'"isError": ' in raw) and b"true" in raw):
            continue
        try:
            o = json.loads(raw)
            t = o.get("type")
            ts = int(datetime.fromisoformat(o["timestamp"].replace("Z", "+00:00")).timestamp() * 1000) if o.get("timestamp") else e["last"]
            d = datetime.fromtimestamp(ts / 1000).astimezone().strftime("%Y-%m-%d")
            day = e["days"].setdefault(d, {})
            if t == "session":
                e["cwd"] = o.get("cwd")
                e["project"] = project(o.get("cwd") or "")
                continue
            e["last"] = max(e["last"], ts)
            if t in ("model_change", "thinking_level_change"):
                if t == "model_change":
                    e["selModel"] = e["model"] = o.get("modelId") or e["model"]  # selModel: what TTFC groups by
                else:
                    e["thinking"] = o.get("thinkingLevel") or e["thinking"]
                if e["turns"]:
                    mark(e, ts, "model" if t == "model_change" else "thinking")
                continue
            if t == "compaction":
                day["cmp"] = day.get("cmp", 0) + 1
                mark(e, ts, "compaction")
                continue
            if t == "custom" and o.get("customType") == "pi-stamp":
                s = o["data"]
                if s.get("role") == "user":
                    e["await"] = s.get("timestamp")
                elif s.get("role") == "assistant" and e["await"]:
                    if isinstance(s.get("firstContentAt"), (int, float)):
                        k = f"{e['selModel'] or e['model']}|{e['thinking']}"  # the selected model; the reply's only without a model_change
                        day.setdefault("ttfc", {}).setdefault(k, []).append(round((s["firstContentAt"] - e["await"]) / 1000, 2))
                    e["await"] = None
                continue
            m = o["message"]
            role = m.get("role")
            if role == "user":
                e["turns"] += 1
                e["asks"] = False
                mark(e, ts, "user")
            elif role == "toolResult":
                if m.get("isError") is True:
                    n = m.get("toolName") or "?"
                    day.setdefault("tools", {}).setdefault(n, [0, 0])[1] += 1
                    day["failed"] = day.get("failed", 0) + 1
            elif role == "assistant":
                content = m.get("content") or []
                e["model"] = m.get("model") or e["model"]
                e["thinking"] = m.get("thinkingLevel") or e["thinking"]
                e["asks"] = ends_on_question(content)
                calls = [c.get("name") or "?" for c in content if isinstance(c, dict) and c.get("type") == "toolCall"] if isinstance(content, list) else []
                for n in calls:
                    day.setdefault("tools", {}).setdefault(n, [0, 0])[0] += 1
                if calls:
                    if e["marks"] and e["marks"][-1][1] == "tools":
                        e["marks"][-1][2] += len(calls)
                    else:
                        mark(e, ts, "tools", len(calls))
                if m.get("stopReason") in ("error", "aborted"):
                    k = 0 if m["stopReason"] == "error" else 1
                    day.setdefault("err", {}).setdefault(e["model"] or "?", [0, 0])[k] += 1
                    mark(e, ts, m["stopReason"])
                u = m.get("usage") or {}
                if u.get("totalTokens"):
                    e["context"], e["ctxModel"] = int(u["totalTokens"]), e["model"]
                g = day.setdefault("tok", {}).setdefault(group(m.get("provider") or "", m.get("model") or ""), [0, 0, 0, 0, 0])
                for i, k in enumerate(("input", "output", "cacheRead", "cacheWrite")):
                    g[i] += int(u.get(k) or 0)
                g[4] += float((u.get("cost") or {}).get("total") or 0)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    e["offset"] += end
    e["head"] = head(path, e["offset"])

def context_windows(models=MODELS):
    try:
        with open(models) as f:
            return {m["id"]: m["contextWindow"] for p in json.load(f).get("providers", {}).values()
                    for m in p.get("models", []) if isinstance(m.get("contextWindow"), int)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}

def name_is_top(p):
    """A person's Pi session, not a subagent's (those live in run-N/session.jsonl under the parent)."""
    return os.path.basename(p) != "session.jsonl"

def insights(root=SESSIONS, cache=INSIGHTS_CACHE, now=None, windows=None, cwds=()):
    """Stats-page panels from Pi sessions: tools and failures, time to first content, context cliffs,
    cache economics and per-session flights. Incremental like usage(), in its own cache."""
    now = now or time.time()
    windows = context_windows() if windows is None else windows
    today = datetime.fromtimestamp(now).astimezone().date()
    days14 = [(today - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    days7 = set(days14[-7:])
    old, new = versioned(cache, "files"), {}
    dirty = False  # entries are changed in place, so comparing with old would miss an append
    for dirpath, dirs, files in os.walk(root):
        if "subagent-artifacts" in dirs:
            dirs.remove("subagent-artifacts")  # transcript copies of subagent sessions that are also under the parent
        for name in files:
            if not name.endswith(".jsonl"):
                continue
            p = os.path.join(dirpath, name)
            try:
                st = os.stat(p)
                if st.st_mtime < now - 15 * 86400:
                    continue
                e = old.get(p)
                ok = isinstance(e, dict) and set(e) == set(new_insight()) and isinstance(e["offset"], int)
                go = resume(p, e, st) if ok else False
                if go is not None:  # untouched files are not opened
                    if not go:
                        e = new_insight()
                    if e["offset"] < st.st_size:
                        scan_insight(p, e)
                    e["stat"] = stat_id(st)
                    dirty = True
            except OSError:
                continue
            kept = {d: v for d, v in e["days"].items() if d in days14}
            dirty |= len(kept) != len(e["days"]) or e is not old.get(p)
            e["days"] = kept
            new[p] = e
    if dirty or set(new) != set(old):
        save(cache, {"version": CACHE_VERSION, "files": new})
    tools, errs, projs, ttfc, ctx, tok, flights = {}, {}, {}, {}, [], {}, []
    cwds = set(cwds)
    for p, e in new.items():
        proj = e["project"] or "?"
        sid = os.path.basename(p).rsplit("_", 1)[-1][:-6]
        cmp7 = 0
        for d, v in e["days"].items():
            if d in days14:
                for g, x in v.get("tok", {}).items():
                    y = tok.setdefault(d, {}).setdefault(g, {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "cost": 0})
                    for k, n in zip(("input", "output", "cacheRead", "cacheWrite", "cost"), x):
                        y[k] += n
            if d not in days7:
                continue
            for n, (c, f) in v.get("tools", {}).items():
                tools.setdefault(n, [0, 0])
                tools[n][0] += c
                tools[n][1] += f
            pr = projs.setdefault(proj, [0, 0, 0])
            pr[2] += v.get("failed", 0)
            for m, (er, ab) in v.get("err", {}).items():
                errs.setdefault(m, [0, 0])
                errs[m][0] += er
                errs[m][1] += ab
                pr[0] += er
                pr[1] += ab
            for k, xs in v.get("ttfc", {}).items():
                ttfc.setdefault(k, []).extend(xs)
            cmp7 += v.get("cmp", 0)
        win = windows.get(e["ctxModel"])
        pct = round(100 * e["context"] / win, 1) if win and e["context"] else None
        if (cmp7 or (pct or 0) >= 80) and e["last"] >= (now - 7 * 86400) * 1000:
            ctx.append({"id": sid, "project": proj, "cwd": e["cwd"], "model": e["ctxModel"], "compactions": cmp7,
                        "context": e["context"], "window": win, "pct": pct})
        if e["marks"] and name_is_top(p):
            flights.append({"id": sid, "project": proj, "cwd": e["cwd"], "model": e["model"], "turns": e["turns"],
                            "asks": e["asks"], "last": e["last"], "marks": e["marks"]})
    flights.sort(key=lambda f: -f["last"])  # newest first: the focused folder gets its latest session
    def p90(xs):
        xs = sorted(xs)
        return xs[max(0, -(-9 * len(xs) // 10) - 1)]
    return {
        "tools": [{"name": n, "calls": c, "failed": f} for n, (c, f) in sorted(tools.items(), key=lambda x: (-x[1][0], -x[1][1], x[0]))][:12],
        "errors": {"models": sorted(({"model": m, "error": a, "aborted": b} for m, (a, b) in errs.items() if a or b), key=lambda x: -(x["error"] + x["aborted"])),
                   "projects": sorted(({"project": p, "error": a, "aborted": b, "failedTools": f} for p, (a, b, f) in projs.items() if a or b or f),
                                      key=lambda x: -(x["error"] + x["aborted"] + x["failedTools"]))[:8]},
        "ttfc": sorted(({"model": k.split("|")[0], "thinking": k.split("|")[1], "n": len(xs), "median": round(median(xs), 1), "p90": round(p90(xs), 1)}
                        for k, xs in ttfc.items()), key=lambda x: -x["n"])[:10],
        "context": sorted(ctx, key=lambda c: (-c["compactions"], -(c["pct"] or 0)))[:8],
        "cache": {"days": days14, "tokens": tok},
        # The picker: today's sessions (local date) by last activity; the focused folders' newest sessions apart.
        "flights": [f for f in flights if datetime.fromtimestamp(f["last"] / 1000).astimezone().date() == today][:8],
        "focused": {c: next(f for f in flights if f["cwd"] == c) for c in cwds if any(f["cwd"] == c for f in flights)},
    }

def record_limits(snap, hist=LIMITS_HISTORY, now=None):
    """Append this limits read to a small local history; samples from before a reset are dropped."""
    now = now or time.time()
    h = {k: v for k, v in load(hist).items() if k.count("|") == 2}  # older provider|window keys merged accounts
    if snap.get("error") and not snap.get("accounts"):
        return  # a failed read: keep what was known
    # Current membership: the accounts and windows this successful read returned (failed accounts keep theirs).
    failed = {f"{a.get('provider')}|{a.get('key') or ''}|" for a in snap.get("accounts") or [] if a.get("error")}
    current = {f"{a.get('provider')}|{a.get('key') or ''}|{q['label']}" for a in snap.get("accounts") or [] if not a.get("error")
               for q in a.get("quotas") or []}
    h = {k: v for k, v in h.items() if k in current or any(k.startswith(x) for x in failed)}
    for a in snap.get("accounts") or []:
        for q in a.get("quotas") or [] if not a.get("error") else []:
            k = f"{a.get('provider')}|{a.get('key') or ''}|{q['label']}"
            xs = h.get(k) if isinstance(h.get(k), list) and all(isinstance(x, list) and len(x) == 3 for x in h[k]) else []
            reset = q.get("resetAt")
            if xs and (xs[-1][2] != reset or q["used"] < xs[-1][1]):
                try:
                    moved = abs(datetime.fromisoformat(reset.replace("Z", "+00:00")).timestamp() -
                                datetime.fromisoformat(xs[-1][2].replace("Z", "+00:00")).timestamp()) > 60
                except (AttributeError, ValueError):
                    moved = True
                if moved or q["used"] < xs[-1][1]:
                    xs = []
            h[k] = (xs + [[now, q["used"], reset]])[-100:]
    save(hist, h)

def runway(hist=LIMITS_HISTORY, now=None):
    """Per plan window: does use at the pace since the last reset last until the next one?
    shortcut: a straight line from the first to the latest sample; no projection until it moves."""
    now = now or time.time()
    out = []
    for k, xs in sorted(load(hist).items()):
        try:
            provider, key, label = k.split("|", 2)
            (t0, u0, _), (t1, u1, reset) = xs[0], xs[-1]
            r = {"provider": provider, "key": key, "label": label, "used": u1, "resetAt": reset, "samples": len(xs), "outOfAt": None, "lasts": None}
            end = datetime.fromisoformat(reset.replace("Z", "+00:00")).timestamp() if reset else None
            if len(xs) >= 2 and u1 > u0 and t1 > t0 and end and end > now:
                out_at = t1 + (100 - u1) / ((u1 - u0) / (t1 - t0))
                r["lasts"] = out_at >= end
                r["outOfAt"] = None if r["lasts"] else out_at
            out.append(r)
        except (ValueError, TypeError, AttributeError, IndexError):
            continue
    for r in out:  # number accounts of one provider: "Codex · Weekly (2)"
        same = sorted({x["key"] for x in out if x["provider"] == r["provider"]})
        r["n"], r["of"] = same.index(r["key"]) + 1, len(same)
    return out

TERMINALS_JSON = os.path.expanduser(os.environ.get("FLEET_HERDR_TERMINALS") or "~/.local/state/herdr-core/default/terminals.json")
LIVE_RUN = {"queued", "pending", "running"}


def ppid_of(pid):
    try:
        if sys.platform == "darwin":
            result = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True,
                                    text=True, timeout=5, check=True)
            return int(result.stdout)
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0


def subruns(runs=RUNS, terms=TERMINALS_JSON, parent=ppid_of):
    """Live pi-subagents async runs per Herdr terminal: {address: count}.
    A run's owner is the Pi process that launched it; walk its parents up to a terminal's program."""
    try:
        with open(terms) as f:
            t = json.load(f)
    except (OSError, ValueError):
        return {}
    t = t.get("terminals", t) if isinstance(t, dict) else t  # {"next_id", "holder_pids", "terminals": {...}}
    by_pid = {}
    for x in (t.values() if isinstance(t, dict) else t):
        if isinstance(x, dict) and x.get("state") == "live" and x.get("pid"):
            by_pid[int(x["pid"])] = x["address"]
    out = {}
    try:
        names = os.listdir(runs)
    except OSError:
        return {}
    for name in names:
        try:
            with open(os.path.join(runs, name, "status.json")) as f:
                st = json.load(f)
        except (OSError, ValueError):
            continue
        if st.get("state") not in LIVE_RUN:
            continue
        pid = (st.get("completionOwnerProcess") or {}).get("pid")
        for _ in range(12):
            if not pid or pid <= 1:
                break
            if pid in by_pid:
                out[by_pid[pid]] = out.get(by_pid[pid], 0) + 1
                break
            pid = parent(pid)
    return out


if __name__ == "__main__":
    out = (session(sys.argv[2], app=(sys.argv[3] if len(sys.argv) > 3 else "pi")) if sys.argv[1] == "session" else asks(sys.argv[2:]) if sys.argv[1] == "asks" else
           insights(cwds=sys.argv[2:]) if sys.argv[1] == "insights" else
           {"usage": lambda: usage(others=OTHERS), "system": system, "github": github, "limits": limits, "gemini": gemini_limits, "missions": missions,
            "insights": insights, "strata": strata, "runway": runway, "subruns": subruns}[sys.argv[1]]())
    if sys.argv[1] == "limits":
        try:
            record_limits(out)
        except Exception:
            pass  # the history only feeds the runway; plan limits still show
    print(json.dumps(out))

