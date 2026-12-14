"""Checks for collect.py. Run: python3 test_collect.py"""
import json, os, re, sys, tempfile, time
sys.dont_write_bytecode = True  # a __pycache__ in the mod folder reloads the mod
from datetime import datetime
import collect


def line(**kw):
    return json.dumps(kw) + "\n"


def msg(ts, model, total, provider="9router", role="assistant"):
    return line(type="message", timestamp=ts,
                message={"role": role, "provider": provider, "model": model, "usage": {"totalTokens": total}})


def make(root):
    d = os.path.join(root, "--mnt-x-demo--")
    os.makedirs(d)
    p = os.path.join(d, "a.jsonl")
    with open(p, "w") as f:
        f.write(line(type="session", cwd="/mnt/x/demo"))
        f.write(msg("2026-12-07T10:00:00Z", "cc/claude-opus-5-5", 100))
        f.write(msg("2026-12-07T11:00:00Z", "cx/gpt-6.2-sol", 50))
        f.write(msg("2026-12-06T11:00:00Z", "qwen4-35b", 7, provider="strata-local"))
        f.write(msg("2026-12-07T11:00:00Z", "cc/x", 999, role="user"))  # user turns are not tokens
        f.write("{not json\n")                                          # torn last-write lines are skipped
        f.write(msg("2025-01-01T00:00:00Z", "cc/old", 5))               # outside the window
    return p


def day(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")


with tempfile.TemporaryDirectory() as root:
    p = make(root)
    cache = os.path.join(root, "cache.json")
    now = datetime.fromisoformat("2026-12-07T23:00:00+00:00").timestamp()
    out = collect.usage(root, cache, now=now, days=30)

    d7, d6 = day("2026-12-07T10:00:00Z"), day("2026-12-06T11:00:00Z")
    assert out["tokens"][d7] == {"claude": 100, "codex": 50}, out["tokens"]
    assert out["tokens"][d6] == {"local": 7}, out["tokens"]
    assert out["activity"][d7] == {"demo": 2}, out["activity"]
    assert len(out["days"]) == 30 and out["days"][-1] == day("2026-12-07T23:00:00Z")
    assert all(k in out["days"] for k in out["tokens"])

    # Unchanged file is served from cache; appended turns are picked up.
    assert collect.usage(root, cache, now=now) == out
    assert json.load(open(cache))[p]["offset"] == os.path.getsize(p)
    with open(p, "a") as f:
        f.write(msg("2026-12-07T12:00:00Z", "cc/claude", 1))
    again = collect.usage(root, cache, now=now)
    assert again["tokens"][d7]["claude"] == 101

    # A bad entry in a valid cache is rescanned, not fatal.
    json.dump({p: {"offset": "x"}}, open(cache, "w"))
    assert collect.usage(root, cache, now=now)["tokens"][d7]["claude"] == 101
    # Bad values inside an entry are rescanned too, and the bad cache is replaced.
    for bad in ({"tokens": {d7: "x"}}, {"project": [1]}, {"turns": {d7: "x"}}, {"offset": -5},
                {"total": "x", "offset": 0}, {"count": None, "offset": 0}, {"context": "x", "offset": 0}):
        e = json.load(open(cache))[p]
        e.update(bad)
        json.dump({p: e}, open(cache, "w"))
        assert collect.usage(root, cache, now=now)["tokens"][d7]["claude"] == 101, bad
    # Corrupt cache is ignored, not fatal.
    open(cache, "w").write("garbage")
    assert collect.usage(root, cache, now=now)["tokens"][d7]["claude"] == 101

# macOS readers parse real tool output (fixtures are verbatim `top -l 2` and `vm_stat`).
top = "CPU usage: 12.88% user, 11.75% sys, 75.36% idle \nCPU usage: 11.52% user, 6.87% sys, 81.59% idle \n"
assert collect.parse_top_cpu(top) == 18.4, collect.parse_top_cpu(top)  # last sample, not since-boot
vm = "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:      100.\nPages active:    5.\nPages inactive:  200.\nPages speculative: 50.\n"
assert collect.parse_vm_stat(vm) == (100 + 200 + 50) * 16384, collect.parse_vm_stat(vm)
# Battery from `pmset -g batt`: percent, state, minutes left (None when macOS has no estimate yet).
batt = lambda body: "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=22675555)\t" + body + " present: true\n"
assert collect.parse_pmset(batt("87%; discharging; 4:32 remaining")) == {"pct": 87, "state": "discharging", "minutes": 272}
assert collect.parse_pmset(batt("12%; discharging; (no estimate)")) == {"pct": 12, "state": "discharging", "minutes": None}
assert collect.parse_pmset(batt("30%; discharging; 0:00 remaining")) == {"pct": 30, "state": "discharging", "minutes": None}  # still calculating
assert collect.parse_pmset(batt("55%; charging; 1:10 remaining")) == {"pct": 55, "state": "charging", "minutes": 70}
assert collect.parse_pmset(batt("100%; charged; 0:00 remaining")) == {"pct": 100, "state": "charged", "minutes": None}
assert collect.parse_pmset("Now drawing from 'AC Power'\n") is None  # desktop Mac: no battery
for bad in ("", "garbage"):
    for fn in (collect.parse_top_cpu, collect.parse_vm_stat):
        try:
            fn(bad)
        except ValueError:
            pass
        else:
            raise AssertionError((fn.__name__, bad))

# System numbers are sane.
s = collect.system()
assert 0 <= s["cpu"] <= 100 and 0 < s["ram"] <= 100 and 0 < s["disk"] <= 100, s
assert s["vram"] is None or 0 <= s["vram"] <= 100, s

# GitHub failure is reported, not raised.
g = collect.github(gh="/nonexistent/gh")
assert g["error"] and g["prs"] == [] and g["issues"] == [], g

print("ok")

# ---- rewrite, partial line, session info ----
with tempfile.TemporaryDirectory() as root:
    cache = os.path.join(root, "c.json")
    now = datetime.fromisoformat("2026-12-07T23:00:00+00:00").timestamp()
    d7 = day("2026-12-07T10:00:00Z")
    p = make(root)
    collect.usage(root, cache, now=now)
    # Same-size rewrite with different content is rescanned, not served stale.
    body = open(p).read()
    open(p, "w").write(body.replace('"cc/claude-opus-5-5", "usage": {"totalTokens": 100}', '"cx/claude-opus-5-5", "usage": {"totalTokens": 100}'))
    assert len(open(p).read()) == len(body)
    out = collect.usage(root, cache, now=now)
    assert out["tokens"][d7] == {"codex": 150}, out["tokens"]
    # A same-size rewrite past the first 4 KiB is rescanned too.
    pad = line(type="custom", data="x" * 5000)
    lines = open(p).read().splitlines(keepends=True)
    open(p, "w").write(lines[0] + pad + "".join(lines[1:]))
    collect.usage(root, cache, now=now)
    body = open(p).read()
    open(p, "w").write(body.replace('"cx/gpt-6.2-sol", "usage": {"totalTokens": 50}', '"cc/gpt-6.2-sol", "usage": {"totalTokens": 50}'))
    assert len(open(p).read()) == len(body)
    out = collect.usage(root, cache, now=now)
    assert out["tokens"][d7] == {"codex": 100, "claude": 50}, out["tokens"]
    # A half-written last line counts once, after it is finished.
    full = msg("2026-12-07T13:00:00Z", "cc/x", 3)
    with open(p, "a") as f:
        f.write(full[:20])
    assert collect.usage(root, cache, now=now)["tokens"][d7]["claude"] == 50
    with open(p, "a") as f:
        f.write(full[20:])
    assert collect.usage(root, cache, now=now)["tokens"][d7]["claude"] == 53

    # Session info: newest file in the cwd's session folder.
    with open(p, "a") as f:
        f.write(line(type="thinking_level_change", thinkingLevel="high"))
        f.write(line(type="message", timestamp="2026-12-07T14:00:00Z",
                     message={"role": "user", "content": [{"type": "text", "text": "build the dashboard"}]}))
        f.write(msg("2026-12-07T14:01:00Z", "cc/claude-opus-5-5", 42000))
    s = collect.session("/mnt/x/demo", root=root, cache=cache)
    assert s["model"] == "cc/claude-opus-5-5" and s["thinking"] == "high", s
    assert s["context"] == 42000 and s["prompt"] == "build the dashboard", s
    assert s["tokens"] == 100 + 50 + 7 + 5 + 3 + 42000 and s["turns"] == 6, s  # whole file, not the 30-day window
    assert collect.session("/nope", root=root, cache=cache) == {"error": "no Pi session for /nope"}


    # The last assistant reply is kept, so a session that ended on a question can be told apart.
    with open(p, "a") as f:
        f.write(line(type="message", timestamp="2026-12-07T15:00:00Z", message={"role": "assistant", "provider": "9router",
                     "model": "cc/x", "content": [{"type": "text", "text": "Which do you want first? I will wait here."}], "usage": {"totalTokens": 1}}))
    a = collect.asks(["/mnt/x/demo", "/nope"], root=root, cache=cache)
    assert a == {"/mnt/x/demo": True, "/nope": False}, a
    with open(p, "a") as f:
        f.write(line(type="message", timestamp="2026-12-07T15:01:00Z", message={"role": "assistant", "provider": "9router",
                     "model": "cc/x", "content": [{"type": "toolCall", "name": "bash"}], "usage": {"totalTokens": 1}}))
    assert collect.asks(["/mnt/x/demo"], root=root, cache=cache) == {"/mnt/x/demo": False}  # a tool call ends the question
    with open(p, "a") as f:
        f.write(line(type="message", timestamp="2026-12-07T15:02:00Z", message={"role": "assistant", "provider": "9router",
                     "model": "cc/x", "content": [{"type": "text", "text": "Which one?"}], "usage": {"totalTokens": 1}}))
        f.write(line(type="message", timestamp="2026-12-07T15:03:00Z", message={"role": "user", "content": "the first"}))
    assert collect.asks(["/mnt/x/demo"], root=root, cache=cache) == {"/mnt/x/demo": False}  # answered, even if no reply came


# ---- plan limits through 9router ----
def fake_get(path):
    if path == "/api/providers":
        return {"connections": [
            {"id": "c1", "provider": "claude", "name": "Account 1", "authType": "oauth", "isActive": True},
            {"id": "x1", "provider": "codex", "name": "me@example.com", "authType": "oauth", "isActive": True},
            {"id": "o1", "provider": "ollama", "name": "local", "authType": "apikey", "isActive": True},
            {"id": "k1", "provider": "kimi", "name": "old", "authType": "oauth", "isActive": False},
            {"id": "e1", "provider": "gemini-cli", "name": "g", "authType": "oauth", "isActive": True}]}
    if path == "/api/usage/c1":
        return {"plan": "Claude Code", "quotas": {
            "session (5h)": {"used": 20, "resetAt": "2026-12-08T01:49:59Z"},
            "weekly (7d)": {"used": 6, "resetAt": "2026-12-14T03:59:59Z"},
            "weekly fable (7d)": {"used": 0, "resetAt": "2026-12-14T04:00:00Z"}}}
    if path == "/api/usage/x1":
        return {"plan": "prolite", "quotas": {"session": {"used": 54, "resetAt": "2026-12-10T07:38:07Z"}}}
    if path == "/api/usage/e1":
        raise OSError("timed out")
    raise AssertionError("unexpected call " + path)  # inactive and API-key connections are not asked

L = collect.limits(get=fake_get)
assert [a["provider"] for a in L["accounts"]] == ["claude", "codex", "gemini-cli"], L
c, x, g = L["accounts"]
assert [(q["label"], q["used"]) for q in c["quotas"]] == [("5h", 20), ("Weekly", 6), ("Weekly fable", 0)], c
assert [(q["label"], q["used"]) for q in x["quotas"]] == [("Weekly", 54)], x  # Codex has no 5h window
assert g["quotas"] == [] and "timed out" in g["error"], g
assert "me@example.com" not in json.dumps(L)  # account emails stay out of the UI
assert c["key"] != x["key"] and re.fullmatch(r"[0-9a-f]{10}", c["key"]) and c["key"] != "c1", L  # opaque per-account key, not the raw id
assert collect.limits(get=fake_get)["accounts"][0]["key"] == c["key"]  # stable across reads
assert collect.limits(get=lambda p: (_ for _ in ()).throw(OSError("refused")), widget="/nonexistent")["error"]

# ---- tokens from Claude Code and Codex logs ----
with tempfile.TemporaryDirectory() as tmp:
    cl, cx, cache = os.path.join(tmp, "claude", "-Users-me-software-factory"), os.path.join(tmp, "codex", "2026", "12", "07"), os.path.join(tmp, "c.json")
    os.makedirs(cl); os.makedirs(cx)
    now = datetime.fromisoformat("2026-12-07T23:00:00+00:00").timestamp()
    d7 = day("2026-12-07T10:00:00Z")
    def cc(ts, mid, i, o, cw=0, cr=0, model="claude-opus-5-5", kind="assistant"):
        return line(type=kind, timestamp=ts, cwd="/Users/me/software-factory",
                    message={"id": mid, "role": kind, "model": model,
                             "usage": {"input_tokens": i, "output_tokens": o, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr}})
    cp = os.path.join(cl, "s.jsonl")
    with open(cp, "w") as f:
        f.write(cc("2026-12-07T10:00:00Z", "m1", 2, 10, 100, 1000))  # 1112
        f.write(cc("2026-12-07T10:00:01Z", "m1", 2, 10, 100, 1000))  # same message, second content block: counted once
        f.write(cc("2026-12-07T10:00:02Z", "m2", 1, 5))              # 6
        f.write(cc("2026-12-07T10:00:03Z", "m3", 0, 0, model="<synthetic>"))  # not a model call
        f.write(cc("2026-12-07T10:00:04Z", "u1", 99, 99, kind="user"))  # only assistant lines count
    def tc(ts, total):
        return line(timestamp=ts, type="event_msg", payload={"type": "token_count", "info": {"total_token_usage": {"total_tokens": total}}})
    xp = os.path.join(cx, "rollout-a.jsonl")
    with open(xp, "w") as f:
        f.write(line(timestamp="2026-12-07T09:00:00Z", type="session_meta", payload={"cwd": "/Users/me/pathfinder"}))
        f.write(tc("2026-12-07T09:01:00Z", 100))
        f.write(tc("2026-12-07T09:01:01Z", 100))  # repeated event: no new tokens
        f.write(line(timestamp="2026-12-07T09:01:02Z", type="event_msg", payload={"type": "token_count", "info": None}))
        f.write(tc("2026-12-07T09:02:00Z", 250))
    out = collect.usage(os.path.join(tmp, "none"), cache, now=now, others=[(os.path.join(tmp, "claude"), "claude"), (os.path.join(tmp, "codex"), "codex")])
    assert out["tokens"][d7] == {"claude": 1118, "codex": 250}, out
    assert out["activity"][d7] == {"software-factory": 2, "pathfinder": 2}, out  # project from cwd, not the folder name
    # Appended lines are added once, including a repeat of the last message id across the read boundary.
    with open(cp, "a") as f:
        f.write(cc("2026-12-07T10:00:05Z", "m2", 1, 5))
        f.write(cc("2026-12-07T10:00:06Z", "m4", 1, 1))
    with open(xp, "a") as f:
        f.write(tc("2026-12-07T09:03:00Z", 300))
    out = collect.usage(os.path.join(tmp, "none"), cache, now=now, others=[(os.path.join(tmp, "claude"), "claude"), (os.path.join(tmp, "codex"), "codex")])
    assert out["tokens"][d7] == {"claude": 1120, "codex": 300}, out
    assert collect.usage(os.path.join(tmp, "none"), cache, now=now)["tokens"] == {}  # no others: nothing read from them

# ---- plan limits from the usage widget (no 9router) ----
with tempfile.TemporaryDirectory() as tmp:
    wf = os.path.join(tmp, "usage-current.json")
    gone = lambda p: (_ for _ in ()).throw(FileNotFoundError(p))
    assert collect.limits(get=gone, widget=wf)["absent"], "no 9router or widget file: hide plan limits"
    open(wf, "w").write(json.dumps({"schema_version": 1, "written_at": "2026-12-09T16:14:05Z",
        "claude": {"status": "ok", "percent_used": 13.51675, "resets_on": "2027-01-01T00:00:00Z", "used": 1622.01},
        "codex": {"status": "ok", "percent_used": 1.7164, "resets_on": "2027-01-01T00:00:00Z"},
        "other": {"status": "ok", "percent_used": 5}}))  # unknown providers are not shown
    W = collect.limits(get=gone, widget=wf)
    assert W["error"] is None and [a["provider"] for a in W["accounts"]] == ["claude", "codex"], W
    assert [(q["label"], q["used"], q["resetAt"]) for q in W["accounts"][0]["quotas"]] == [("Monthly", 13.5, "2027-01-01T00:00:00Z")], W
    assert W["accounts"][0]["key"] != W["accounts"][1]["key"] and "1622" not in json.dumps(W), W  # dollar amounts stay out
    open(wf, "w").write(json.dumps({"claude": {"status": "unavailable"}, "codex": {"status": "ok", "percent_used": 2, "resets_on": "x"}}))
    W = collect.limits(get=gone, widget=wf)
    assert W["accounts"][0]["error"] and not W["accounts"][0]["quotas"] and W["accounts"][1]["quotas"], W  # a dash, not 0%
    open(wf, "w").write("garbage")
    assert collect.limits(get=gone, widget=wf)["absent"], "corrupt widget file: hide plan limits"
    assert collect.limits(get=fake_get, widget=wf)["accounts"][0]["quotas"][0]["label"] == "5h"  # 9router wins when it works

print("ok 2")

# ---- Strata incident strip ----
with tempfile.TemporaryDirectory() as root:
    log = os.path.join(root, "strata.log")
    with open(log, "w") as f:
        f.write("[strata] 2026-12-04 10:45:42 engine started: /x/strata-q4-lite --serve --model /secret/path\n")
        f.write("MTP init: cudaMalloc (MTP scratch + KV): out of memory\n")
        f.write("q4lite elastic: KV grows\n")
        f.write("PLE table: the lock in RAM failed (): reading rows from the drive\n")  # a warning, not a fault
        f.write("[strata] 2026-12-04 10:47:44 engine started: /x/strata-q4-lite --serve\n")
    S = collect.strata(log, health=lambda: {"status": "ok", "loaded": True, "model": "qwen", "api_key": "nope"}, cache=os.path.join(root, "strata.json"))
    assert S["starts"] == 2 and S["faults"] == 1, S
    assert [e["kind"] for e in S["events"]] == ["start", "fault", "start"], S
    assert S["events"][1] == {"kind": "fault", "at": "2026-12-04 10:45:42", "what": "MTP init: out of memory"}, S
    assert S["health"] == {"ok": True, "loaded": True, "model": "qwen"}, S  # allowlisted fields only
    assert "/secret" not in json.dumps(S) and "cudaMalloc" not in json.dumps(S)
    # Fault labels come from a fixed list: nothing from the log line itself.
    with open(log, "a") as f:
        f.write("MTP init PRIVATE-MARKER: out of memory\n")
        f.write("PRIVATE-MARKER2 cudaMalloc failed out of memory\n")
    S = collect.strata(log, health=lambda: {}, cache=os.path.join(root, "strata.json"))
    assert S["faults"] == 3 and "PRIVATE-MARKER" not in json.dumps(S), S
    assert {e["what"] for e in S["events"] if e["kind"] == "fault"} <= {"MTP init: out of memory", "engine: out of memory"}, S
    down = collect.strata(os.path.join(root, "missing.log"), health=lambda: (_ for _ in ()).throw(OSError("refused")), cache=os.path.join(root, "strata.json"))
    assert down["starts"] == 0 and down["events"] == [] and down["health"] is None, down

print("ok 3")

# ---- async subagent runs: missions and roles ----
def run_dir(root, rid, status, events):
    d = os.path.join(root, rid)
    os.makedirs(d)
    json.dump(status, open(os.path.join(d, "status.json"), "w"))
    with open(os.path.join(d, "events.jsonl"), "w") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")
    return d

T0 = 1_796_000_000_000  # ms
with tempfile.TemporaryDirectory() as root:
    cache = os.path.join(root, "runs-cache.json")
    runs = os.path.join(root, "runs")
    os.makedirs(runs)
    parent = os.path.join(root, "parent.jsonl")
    open(parent, "w").write(line(type="session", cwd="/srv/parent"))
    run_dir(runs, "W", {"runId": "W", "mode": "workflow", "state": "complete", "startedAt": T0, "endedAt": T0 + 400_000, "sessionId": parent,
                        "cwd": "/home/user/proj", "sessionName": "SECRET-PROMPT", "totalTokens": {"total": 999}},
            [{"type": "subagent.workflow.started", "ts": T0, "runId": "W"}])
    run_dir(runs, "C1", {"runId": "C1", "mode": "single", "state": "complete", "startedAt": T0 + 1000, "deadlineAt": T0 + 600_000,
                         "parentWorkflowRunId": "W", "cwd": "/tmp/scratch-a", "totalTokens": {"total": 507562}},
            [{"type": "subagent.step.started", "ts": T0 + 1000, "runId": "C1", "stepIndex": 0, "agent": "reviewer"},
             {"type": "message_end", "ts": T0 + 2000, "message": {"content": "SECRET-OUT"}},
             {"type": "subagent.step.completed", "ts": T0 + 194_388, "runId": "C1", "stepIndex": 0, "agent": "reviewer",
              "exitCode": 0, "durationMs": 193_388, "tokens": {"total": 507_562, "windowPeak": 52_422}}])
    run_dir(runs, "C2", {"runId": "C2", "mode": "single", "state": "failed", "startedAt": T0 + 2000, "parentWorkflowRunId": "W", "cwd": "/tmp/b"},
            [{"type": "subagent.step.started", "ts": T0 + 2000, "runId": "C2", "stepIndex": 0, "agent": "worker"},
             {"type": "subagent.step.failed", "ts": T0 + 38_789, "runId": "C2", "stepIndex": 0, "agent": "worker",
              "exitCode": 1, "durationMs": 36_789, "tokens": {"total": 29_689, "windowPeak": 20_472}}])
    now = (T0 + 3_600_000) / 1000
    run_dir(runs, "S", {"runId": "S", "mode": "single", "state": "running", "startedAt": T0 + 3_000_000, "lastActivityAt": T0 + 3_590_000, "cwd": "/x/live"},
            [{"type": "subagent.step.started", "ts": T0 + 3_000_000, "runId": "S", "stepIndex": 0, "agent": "scout"}])
    run_dir(runs, "R", {"runId": "R", "mode": "single", "state": "running", "startedAt": T0 + 500_000, "lastActivityAt": T0 + 600_000, "cwd": "/x/dead"},
            [{"type": "subagent.step.started", "ts": T0 + 500_000, "runId": "R", "stepIndex": 0, "agent": "reviewer"}])
    os.makedirs(os.path.join(runs, "nostatus"))  # half-made dirs are skipped

    M = collect.missions(runs, cache, now=now)
    assert [m["id"] for m in M["missions"]] == ["S", "R", "W"], M  # roots only, newest first
    s, r, w = M["missions"]
    assert [(l["agent"], l["ms"], l["outcome"], l["tokens"], l["peak"], l["exit"]) for l in w["lanes"]] == [
        ("reviewer", 193_388, "ok", 507_562, 52_422, 0), ("worker", 36_789, "failed", 29_689, 20_472, 1)], w
    assert w["tokens"] == 507_562 + 29_689 and w["outcome"] == "failed", w  # step totals once, never plus run totals
    assert w["lanes"][0]["deadline"] == T0 + 600_000 and w["lanes"][0]["cwd"] == "scratch-a", w
    assert w["home"] == "/srv/parent" and s["home"] is None, M  # the parent Pi's folder, to find its agent
    assert s["lanes"][0]["outcome"] == "running" and s["lanes"][0]["end"] is None, s
    assert r["lanes"][0]["outcome"] == "stale" and r["outcome"] == "stale", r  # no activity for 50 min
    assert M["runs"] == 5 and M["total"] == 3, M  # 5 retained runs make 3 missions
    roles = {x["agent"]: x for x in M["roles"]}
    assert roles["reviewer"] == {"agent": "reviewer", "steps": 1, "ms": 193_388, "tokens": 507_562, "peak": 52_422}, roles
    assert set(roles) == {"reviewer"}, roles  # completed steps only
    out = json.dumps(M)
    assert "SECRET" not in out and "/home/user/proj" not in out, out  # cwd basename only, no names or outputs

    # Cached: same answer; an appended event is picked up.
    assert collect.missions(runs, cache, now=now) == M
    with open(os.path.join(runs, "S", "events.jsonl"), "a") as f:
        f.write(json.dumps({"type": "subagent.step.completed", "ts": T0 + 3_100_000, "runId": "S", "stepIndex": 0, "agent": "scout",
                            "exitCode": 0, "durationMs": 100_000, "tokens": {"total": 10, "windowPeak": 5}}) + "\n")
    assert collect.missions(runs, cache, now=now)["missions"][0]["lanes"][0]["outcome"] == "ok"
    # The advanced offset is saved, so the next process does not reread the appended events.
    sev = os.path.join(runs, "S", "events.jsonl")
    assert json.load(open(cache))["runs"]["S"]["offset"] == os.path.getsize(sev), json.load(open(cache))["runs"]["S"]
    # A same-size replacement of events.jsonl is reread, not served from the old steps.
    body = open(sev).read()
    swapped = body.replace('"agent": "scout"', '"agent": "spork"')
    assert len(swapped) == len(body)
    open(sev, "w").write(swapped)
    os.utime(os.path.join(runs, "S", "status.json"))  # status untouched otherwise; prove events are checked on their own
    lanes = collect.missions(runs, cache, now=now)["missions"][0]["lanes"]
    assert [l["agent"] for l in lanes] == ["spork"], lanes
    # A half-written last event waits until it is complete.
    full = json.dumps({"type": "subagent.step.started", "ts": T0 + 3_200_000, "runId": "S", "stepIndex": 1, "agent": "late"}) + "\n"
    with open(sev, "a") as f:
        f.write(full[:30])
    assert len(collect.missions(runs, cache, now=now)["missions"][0]["lanes"]) == 1
    with open(sev, "a") as f:
        f.write(full[30:])
    assert [l["agent"] for l in collect.missions(runs, cache, now=now)["missions"][0]["lanes"]] == ["spork", "late"]
    open(cache, "w").write("garbage")
    assert collect.missions(runs, cache, now=now)["runs"] == 5
    assert collect.missions(os.path.join(root, "none"), cache, now=now) == {"missions": [], "roles": [], "runs": 0, "total": 0}
    # A retained run with a status but no step events yet is still a mission, with no lanes.
    only = os.path.join(root, "only")
    os.makedirs(only)
    run_dir(only, "Q", {"runId": "Q", "mode": "single", "state": "running", "startedAt": T0 + 3_500_000, "lastActivityAt": T0 + 3_590_000, "cwd": "/x/queued"}, [])
    q = collect.missions(only, os.path.join(root, "only.json"), now=now)
    assert q["runs"] == 1 and q["total"] == 1, q
    assert q["missions"][0]["lanes"] == [] and q["missions"][0]["outcome"] == "running" and q["missions"][0]["start"] == T0 + 3_500_000, q

print("ok 4")

# ---- Pi session insights ----
def ms(iso):
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)

def amsg(ts, model, usage=None, content=None, stop="stop", **kw):
    return line(type="message", timestamp=ts, message={"role": "assistant", "provider": "9router", "model": model, "thinkingLevel": "high",
                "content": content or [{"type": "text", "text": "fine"}], "stopReason": stop, "usage": usage or {"totalTokens": 1}, **kw})

with tempfile.TemporaryDirectory() as root:
    cache = os.path.join(root, "ins.json")
    d = os.path.join(root, "--mnt-x-demo--")
    os.makedirs(d)
    p = os.path.join(d, "2026-12-07T09-00-00-000Z_abc123.jsonl")
    with open(p, "w") as f:
        f.write(line(type="session", cwd="/mnt/x/demo", timestamp="2026-12-07T09:00:00Z"))
        f.write(line(type="model_change", modelId="cc/opus", timestamp="2026-12-07T09:00:01Z"))
        f.write(line(type="thinking_level_change", thinkingLevel="high", timestamp="2026-12-07T09:00:01Z"))
        f.write(msg("2025-01-01T00:00:00Z", "cc/old", 5))  # outside the window
        f.write(line(type="message", timestamp="2026-12-07T10:00:00Z", message={"role": "user", "content": "SECRET-PROMPT-BODY"}))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "user", "timestamp": ms("2026-12-07T10:00:00Z")}))
        f.write(amsg("2026-12-07T10:00:00.050Z", "cc/opus", usage={"input": 100, "output": 20, "cacheRead": 1000, "cacheWrite": 50, "totalTokens": 1170,
                     "cost": {"total": 0}}, content=[{"type": "toolCall", "name": "bash", "arguments": {"command": "cat .envrc SECRET-ARG"}},
                     {"type": "toolCall", "name": "bash", "arguments": {}}, {"type": "toolCall", "name": "read", "arguments": {}}], stop="toolUse"))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "assistant", "timestamp": ms("2026-12-07T10:00:00.050Z"),
                     "firstContentAt": ms("2026-12-07T10:00:04Z"), "completedAt": ms("2026-12-07T10:00:05Z")}))
        f.write(line(type="message", timestamp="2026-12-07T10:00:06Z", message={"role": "toolResult", "toolName": "bash", "content": [{"type": "text", "text": "SECRET-OUT"}], "isError": True}))
        f.write(line(type="message", timestamp="2026-12-07T10:00:06Z", message={"role": "toolResult", "toolName": "bash", "content": [{"type": "text", "text": "\"isError\":true"}], "isError": False}))
        f.write(line(type="message", timestamp="2026-12-07T10:00:07Z", message={"role": "toolResult", "toolName": "read", "content": [], "isError": False}))
        # second tool-loop request: not a user-to-first-content sample
        f.write(amsg("2026-12-07T10:00:08Z", "cc/opus", usage={"input": 10, "output": 5, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 15},
                     content=[{"type": "toolCall", "name": "bash"}], stop="toolUse"))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "assistant", "timestamp": ms("2026-12-07T10:00:08Z"),
                     "firstContentAt": ms("2026-12-07T10:00:30Z"), "completedAt": ms("2026-12-07T10:00:31Z")}))
        f.write(line(type="compaction", timestamp="2026-12-07T11:00:00Z", summary="SECRET-SUMMARY", tokensBefore=900_000))
        f.write(line(type="model_change", modelId="cx/sol", timestamp="2026-12-07T11:30:00Z"))
        f.write(line(type="message", timestamp="2026-12-07T12:00:00Z", message={"role": "user", "content": "again"}))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "user", "timestamp": ms("2026-12-07T12:00:00Z")}))
        f.write(amsg("2026-12-07T12:00:01Z", "cx/sol", stop="error", errorMessage="SECRET-ERR 401 Bearer abc", usage={"totalTokens": 0}))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "assistant", "timestamp": ms("2026-12-07T12:00:01Z")}))  # no content: no sample
        f.write(amsg("2026-12-07T12:00:02Z", "cx/sol", stop="aborted", usage={"totalTokens": 0}))
        f.write(line(type="message", timestamp="2026-12-07T12:01:00Z", message={"role": "user", "content": "go"}))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "user", "timestamp": ms("2026-12-07T12:01:00Z")}))
        f.write(amsg("2026-12-07T12:01:00Z", "cx/sol", usage={"input": 900_000, "output": 10, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 900_010,
                     "cost": {"total": 0.25}}, content=[{"type": "text", "text": "Which one should I do first?"}]))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "assistant", "timestamp": ms("2026-12-07T12:01:00Z"),
                     "firstContentAt": ms("2026-12-07T12:01:02Z"), "completedAt": ms("2026-12-07T12:01:03Z")}))
    # A subagent's transcript copy is not counted twice; its own session counts but is not a flight.
    art = os.path.join(d, "subagent-artifacts")
    child = os.path.join(d, "2026-12-07T09-00-00-000Z_abc123", "run1", "run-0")
    for folder, name in ((art, "r_worker_transcript.jsonl"), (child, "session.jsonl")):
        os.makedirs(folder)
        with open(os.path.join(folder, name), "w") as f:
            f.write(line(type="session", cwd="/mnt/x/demo", timestamp="2026-12-07T09:00:00Z"))
            f.write(amsg("2026-12-07T10:00:00Z", "cc/opus", content=[{"type": "toolCall", "name": "grep"}], stop="toolUse"))
    now = datetime.fromisoformat("2026-12-07T23:00:00+00:00").timestamp()
    windows = {"cx/sol": 1_000_000}
    I = collect.insights(root, cache, now=now, windows=windows)
    d7 = day("2026-12-07T10:00:00Z")

    assert I["tools"] == [{"name": "bash", "calls": 3, "failed": 1}, {"name": "grep", "calls": 1, "failed": 0}, {"name": "read", "calls": 1, "failed": 0}], I["tools"]
    assert [f["id"] for f in I["flights"]] == ["abc123"], I["flights"]
    assert I["errors"]["models"] == [{"model": "cx/sol", "error": 1, "aborted": 1}], I["errors"]
    assert I["errors"]["projects"] == [{"project": "demo", "error": 1, "aborted": 1, "failedTools": 1}], I["errors"]
    t = {(x["model"], x["thinking"]): x for x in I["ttfc"]}
    assert t[("cc/opus", "high")] == {"model": "cc/opus", "thinking": "high", "n": 1, "median": 4.0, "p90": 4.0}, t
    assert t[("cx/sol", "high")]["n"] == 1 and t[("cx/sol", "high")]["median"] == 2.0, t
    c = I["context"][0]
    assert c["id"] == "abc123" and c["project"] == "demo" and c["cwd"] == "/mnt/x/demo", c
    assert c["compactions"] == 1 and c["context"] == 900_010 and c["window"] == 1_000_000 and c["pct"] == 90.0, c
    # A thinking switch then replies that do not carry thinkingLevel: samples go under the new level.
    p2 = os.path.join(d, "2026-12-07T09-00-00-000Z_think1.jsonl")
    with open(p2, "w") as f:
        f.write(line(type="session", cwd="/mnt/x/demo", timestamp="2026-12-07T09:00:00Z"))
        f.write(line(type="model_change", modelId="cc/think", timestamp="2026-12-07T09:00:01Z"))
        f.write(line(type="thinking_level_change", thinkingLevel="low", timestamp="2026-12-07T09:00:01Z"))
        for i, lvl in ((0, None), (1, "xhigh")):
            if lvl:
                f.write(line(type="thinking_level_change", thinkingLevel=lvl, timestamp=f"2026-12-07T09:0{i}:02Z"))
            f.write(line(type="message", timestamp=f"2026-12-07T09:0{i}:03Z", message={"role": "user", "content": "x"}))
            f.write(line(type="custom", customType="pi-stamp", data={"role": "user", "timestamp": ms(f"2026-12-07T09:0{i}:03Z")}))
            f.write(line(type="message", timestamp=f"2026-12-07T09:0{i}:04Z", message={"role": "assistant", "model": "cc/think", "content": [], "usage": {"totalTokens": 1}}))
            f.write(line(type="custom", customType="pi-stamp", data={"role": "assistant", "timestamp": ms(f"2026-12-07T09:0{i}:04Z"),
                         "firstContentAt": ms(f"2026-12-07T09:0{i}:06Z")}))
    T = {(x["model"], x["thinking"]): x["n"] for x in collect.insights(root, os.path.join(root, "think.json"), now=now, windows=windows)["ttfc"]}
    assert T.get(("cc/think", "low")) == 1 and T.get(("cc/think", "xhigh")) == 1, T
    os.unlink(p2)
    assert I["cache"]["days"][-1] == d7 and len(I["cache"]["days"]) == 14, I["cache"]["days"]
    assert I["cache"]["tokens"][d7]["claude"] == {"input": 110, "output": 25, "cacheRead": 1000, "cacheWrite": 50, "cost": 0}, I["cache"]
    assert I["cache"]["tokens"][d7]["codex"]["cost"] == 0.25, I["cache"]
    f = I["flights"][0]
    assert f["id"] == "abc123" and f["asks"] is True and f["turns"] == 3, f
    kinds = [k for _, k, _ in f["marks"]]
    assert kinds == ["user", "tools", "compaction", "model", "user", "error", "aborted", "user"], f["marks"]
    assert [n for _, k, n in f["marks"] if k == "tools"] == [4], f["marks"]  # one burst per user turn: 4 calls
    out = json.dumps(I)
    for bad in ("SECRET", ".envrc", "Bearer", "arguments", "Which one"):
        assert bad not in out, bad

    # Warm: same answer; appending is picked up; an old cache version rescans.
    assert collect.insights(root, cache, now=now, windows=windows) == I
    old = json.load(open(cache))
    old["version"] = 0
    old["files"][p]["tools"] = {}
    json.dump(old, open(cache, "w"))
    assert collect.insights(root, cache, now=now, windows=windows)["tools"][0]["calls"] == 3
    with open(p, "a") as fh:
        fh.write(amsg("2026-12-07T13:00:00Z", "cx/sol", content=[{"type": "toolCall", "name": "bash"}], stop="toolUse"))
    assert collect.insights(root, cache, now=now, windows=windows)["tools"][0]["calls"] == 4
    assert json.load(open(cache))["files"][p]["offset"] == os.path.getsize(p)  # saved, not only in memory
    calls = []
    real = collect.scan_insight
    collect.scan_insight = lambda *a: (calls.append(a), real(*a))
    try:
        assert collect.insights(root, cache, now=now, windows=windows)["tools"][0]["calls"] == 4
    finally:
        collect.scan_insight = real
    assert calls == [], calls  # unchanged files: nothing read
    open(cache, "w").write("garbage")
    assert collect.insights(root, cache, now=now, windows=windows)["tools"][0]["calls"] == 4

print("ok 5")

# ---- quota runway ----
with tempfile.TemporaryDirectory() as root:
    hist = os.path.join(root, "limits-history.json")
    H = 3600
    snap = lambda used, reset="2026-12-08T05:00:00Z": {"accounts": [{"provider": "claude", "quotas": [{"label": "5h", "used": used, "resetAt": reset}]}]}
    base = datetime.fromisoformat("2026-12-08T00:00:00+00:00").timestamp()
    collect.record_limits(snap(10), hist, now=base)
    R = collect.runway(hist, now=base)
    assert R == [{"provider": "claude", "key": "", "label": "5h", "used": 10, "resetAt": "2026-12-08T05:00:00Z", "samples": 1, "outOfAt": None, "lasts": None, "n": 1, "of": 1}], R
    collect.record_limits(snap(10), hist, now=base + H)
    assert collect.runway(hist, now=base + H)[0]["lasts"] is None  # no change yet: no projection
    collect.record_limits(snap(40), hist, now=base + 2 * H)    # 30 points in 2 h: 100 at +6 h, after the reset at +5 h
    r = collect.runway(hist, now=base + 2 * H)[0]
    assert r["samples"] == 3 and r["lasts"] is True and r["outOfAt"] is None, r
    collect.record_limits(snap(80), hist, now=base + 3 * H)    # 70 points in 3 h: 100 at ~+3.86 h, before the reset
    r = collect.runway(hist, now=base + 3 * H)[0]
    assert r["lasts"] is False and abs(r["outOfAt"] - (base + 3 * H + 20 / (70 / (3 * H)))) < 1, r
    collect.record_limits(snap(5, "2026-12-08T10:00:00Z"), hist, now=base + 6 * H)  # reset: older samples dropped
    r = collect.runway(hist, now=base + 6 * H)[0]
    assert r["samples"] == 1 and r["lasts"] is None and r["used"] == 5, r
    collect.record_limits({"accounts": [], "error": "refused"}, hist, now=base + 7 * H)  # a failed read records nothing
    assert collect.runway(hist, now=base + 7 * H)[0]["samples"] == 1
    # Two accounts of one provider stay apart: one row each, numbered, keyed by an opaque hash.
    two = {"accounts": [{"provider": "codex", "key": "k1", "quotas": [{"label": "Weekly", "used": 10, "resetAt": "2026-12-10T00:00:00Z"}]},
                        {"provider": "codex", "key": "k2", "quotas": [{"label": "Weekly", "used": 70, "resetAt": "2026-12-11T00:00:00Z"}]}]}
    collect.record_limits(two, hist, now=base + 7 * H)
    rows = [r for r in collect.runway(hist, now=base + 7 * H) if r["provider"] == "codex"]
    assert [(r["label"], r["used"], r["samples"], r["n"], r["of"]) for r in rows] == [("Weekly", 10, 1, 1, 2), ("Weekly", 70, 1, 2, 2)], rows
    open(hist, "w").write("garbage")
    assert collect.runway(hist, now=base) == []

print("ok 6")

# ---- batch 2: stat fast path, strata incremental, runway membership, today's flights, main.js guards ----
class Opens:
    """Counts opens of files under a folder, through collect's open() and head()."""
    def __init__(self, under):
        self.under, self.paths = under, []
    def __enter__(self):
        import builtins
        self.real_open, self.real_head = builtins.open, collect.head
        def counted(path, *a, **k):
            if str(path).startswith(self.under):
                self.paths.append(str(path))
            return self.real_open(path, *a, **k)
        collect.open = counted
        collect.head = lambda path, upto: (self.paths.append(str(path)), self.real_head(path, upto))[1]
        return self
    def __exit__(self, *a):
        del collect.open
        collect.head = self.real_head

def bump(path, ns=10**9):
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + ns))

with tempfile.TemporaryDirectory() as root:
    # Pi sessions: unchanged files are not opened; a same-size edit in the middle of a big file is reread.
    src = os.path.join(root, "src")
    d = os.path.join(src, "--mnt-x-big--")
    os.makedirs(d)
    p = os.path.join(d, "2026-12-07T09-00-00-000Z_big1.jsonl")
    pad = "".join(line(type="custom", customType="pad", data="x" * 200) for _ in range(30))  # > 8 KiB each side
    call = lambda n: amsg("2026-12-07T10:00:00Z", "cc/opus", content=[{"type": "toolCall", "name": n}], stop="toolUse")
    open(p, "w").write(line(type="session", cwd="/mnt/x/big") + pad + call("alpha") + pad)
    cache = os.path.join(root, "ins.json")
    now = datetime.fromisoformat("2026-12-07T23:00:00+00:00").timestamp()
    assert [t["name"] for t in collect.insights(src, cache, now=now, windows={})["tools"]] == ["alpha"]
    with Opens(src + os.sep) as o:
        collect.insights(src, cache, now=now, windows={})
        collect.insights(src, cache, now=now, windows={})
    assert o.paths == [], o.paths  # unchanged: no source file opened, not even for the fingerprint
    body = open(p).read()
    open(p, "w").write(body.replace('"alpha"', '"gamma"'))
    assert len(open(p).read()) == len(body)
    bump(p)
    assert [t["name"] for t in collect.insights(src, cache, now=now, windows={})["tools"]] == ["gamma"]

    # Async runs: the same for events.jsonl.
    runs = os.path.join(root, "runs")
    os.makedirs(runs)
    step = lambda a: json.dumps({"type": "subagent.step.started", "ts": T0, "runId": "B", "stepIndex": 0, "agent": a}) + "\n"
    filler = "".join(json.dumps({"type": "message_end", "ts": T0, "pad": "y" * 200}) + "\n" for _ in range(30))
    run_dir(runs, "B", {"runId": "B", "mode": "single", "state": "complete", "startedAt": T0, "cwd": "/x/b"}, [])
    ev = os.path.join(runs, "B", "events.jsonl")
    open(ev, "w").write(filler + step("alpha") + filler)
    rc = os.path.join(root, "runs.json")
    mnow = (T0 + 3_600_000) / 1000
    assert collect.missions(runs, rc, now=mnow)["missions"][0]["lanes"][0]["agent"] == "alpha"
    with Opens(runs + os.sep) as o:
        collect.missions(runs, rc, now=mnow)
        collect.missions(runs, rc, now=mnow)
    assert o.paths == [], o.paths
    body = open(ev).read()
    open(ev, "w").write(body.replace('"alpha"', '"gamma"'))
    bump(ev)
    assert collect.missions(runs, rc, now=mnow)["missions"][0]["lanes"][0]["agent"] == "gamma"

    # Strata: unchanged log is not reread; an append parses only new lines; a shrink starts over.
    log = os.path.join(root, "s.log")
    sc = os.path.join(root, "strata.json")
    open(log, "w").write("[strata] 2026-12-04 10:45:42 engine started: x\nMTP init: cudaMalloc (MTP scratch + KV): out of memory\n")
    up = lambda: {"status": "ok", "loaded": True, "model": "m"}
    assert (collect.strata(log, up, sc)["starts"], collect.strata(log, up, sc)["faults"]) == (1, 1)
    with Opens(log) as o:
        S = collect.strata(log, up, sc)
    assert o.paths == [] and S["starts"] == 1 and S["health"]["ok"], (o.paths, S)  # /health is still asked
    assert collect.strata(log, lambda: (_ for _ in ()).throw(OSError("down")), sc)["health"] is None
    with open(log, "a") as f:
        f.write("[strata] 2026-12-04 10:47:44 engine started: x\n[strata] 2026-12-04 10:48:0")  # last line half-written
    reads = []
    real_read = collect.read_from
    collect.read_from = lambda path, offset: (reads.append(offset), real_read(path, offset))[1]
    try:
        S = collect.strata(log, up, sc)
    finally:
        collect.read_from = real_read
    assert reads and reads[0] > 0 and S["starts"] == 2 and S["faults"] == 1, (reads, S)  # only the new bytes
    with open(log, "a") as f:
        f.write("0 engine started: x\n")
    assert collect.strata(log, up, sc)["starts"] == 3
    open(log, "w").write("[strata] 2026-12-05 09:00:00 engine started: x\n")  # rotated: shorter
    S = collect.strata(log, up, sc)
    assert (S["starts"], S["faults"], S["events"][0]["at"]) == (1, 0, "2026-12-05 09:00:00"), S

    # Runway: an account gone from a successful read is gone; a failed read keeps the last known accounts.
    hist = os.path.join(root, "h.json")
    acct = lambda k, used: {"provider": "codex", "key": k, "quotas": [{"label": "Weekly", "used": used, "resetAt": "2026-12-10T00:00:00Z"}]}
    base = datetime.fromisoformat("2026-12-08T00:00:00+00:00").timestamp()
    collect.record_limits({"accounts": [acct("k1", 10), acct("k2", 20)], "error": None}, hist, now=base)
    assert [(r["key"], r["n"], r["of"]) for r in collect.runway(hist, now=base)] == [("k1", 1, 2), ("k2", 2, 2)]
    collect.record_limits({"accounts": [], "error": "refused"}, hist, now=base + 60)
    assert [r["key"] for r in collect.runway(hist, now=base)] == ["k1", "k2"]  # failure: unchanged
    collect.record_limits({"accounts": [acct("k2", 25)], "error": None}, hist, now=base + 120)
    assert [(r["key"], r["used"], r["n"], r["of"]) for r in collect.runway(hist, now=base)] == [("k2", 25, 1, 1)]  # k1 removed

    # Flights: today's sessions (local date) for the picker; a focused folder's session even from yesterday.
    fs = os.path.join(root, "fl")
    local = lambda *a: datetime(*a).astimezone()
    iso = lambda dt: dt.astimezone(__import__("datetime").timezone.utc).isoformat().replace("+00:00", "Z")
    for sid, cwd, at in (("yday", "/w/yday", local(2026, 12, 7, 23, 50)), ("tday", "/w/tday", local(2026, 12, 8, 0, 5))):
        dd = os.path.join(fs, "--" + cwd.strip("/").replace("/", "-") + "--")
        os.makedirs(dd)
        with open(os.path.join(dd, f"2026-12-07T00-00-00-000Z_{sid}.jsonl"), "w") as f:
            f.write(line(type="session", cwd=cwd, timestamp=iso(at)))
            f.write(line(type="message", timestamp=iso(at), message={"role": "user", "content": "x"}))
    I = collect.insights(fs, os.path.join(root, "fl.json"), now=local(2026, 12, 8, 0, 10).timestamp(), windows={}, cwds=["/w/yday", "/w/none"])
    assert [f["id"] for f in I["flights"]] == ["tday"], I["flights"]
    assert I["focused"]["/w/yday"]["id"] == "yday" and "/w/none" not in I["focused"], I["focused"]

    # TTFC when the model is only known from model_change.
    td = os.path.join(root, "tt", "--x--")
    os.makedirs(td)
    with open(os.path.join(td, "2026-12-07T09-00-00-000Z_mc.jsonl"), "w") as f:
        f.write(line(type="session", cwd="/x", timestamp="2026-12-07T09:00:00Z"))
        f.write(line(type="model_change", modelId="cx/only", timestamp="2026-12-07T09:00:01Z"))
        f.write(line(type="thinking_level_change", thinkingLevel="low", timestamp="2026-12-07T09:00:01Z"))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "user", "timestamp": ms("2026-12-07T10:00:00Z")}))
        f.write(line(type="message", timestamp="2026-12-07T10:00:01Z", message={"role": "assistant", "content": [], "usage": {"totalTokens": 1}}))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "assistant", "timestamp": ms("2026-12-07T10:00:01Z"), "firstContentAt": ms("2026-12-07T10:00:03Z")}))
    T = collect.insights(os.path.join(root, "tt"), os.path.join(root, "tt.json"), now=now, windows={})["ttfc"]
    assert [(x["model"], x["thinking"], x["n"], x["median"]) for x in T] == [("cx/only", "low", 1, 3.0)], T

# main.js: new Stats kinds never show collector stderr; every PR link opens only github.com.
js = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.js")).read()
assert "Unavailable: ${this.err[kind]}" not in js
calls = re.findall(r'(?<![\w.])exec\(("[^"]+"|\.\.\.)', js)
assert calls.count("...") == 1 and set(calls) == {'"python3"', '"hc"', "..."}, calls
assert js.count('"xdg-open"') == 1 and 'url?.startsWith("https://github.com/")' in js, "one guarded opener"
assert sorted(re.findall(r'exec\("hc", \["([^"]+)"', js)) == ["keys", "keys", "read"]

print("ok 7")

# ---- batch 3: file identity across partial lines, status identity, missing events, TTFC selection, UI error state ----
def put(path, text, mtime_ns=None):
    """Write text by atomic replacement (a new inode); optionally keep an exact mtime."""
    tmp = path + ".new"
    open(tmp, "w").write(text)
    if mtime_ns is not None:
        os.utime(tmp, ns=(mtime_ns, mtime_ns))
    os.replace(tmp, path)

def rewrite_in_place(path, old, new):
    """Same inode, same size, new mtime: replace a middle-only byte run."""
    body = open(path).read()
    assert len(old) == len(new) and body.count(old) == 1
    with open(path, "r+") as f:
        f.write(body.replace(old, new))
    bump(path)

with tempfile.TemporaryDirectory() as root:
    now = datetime.fromisoformat("2026-12-07T23:00:00+00:00").timestamp()
    pad = "".join(line(type="custom", customType="pad", data="x" * 200) for _ in range(30))  # > 8 KiB each side

    # Each scanner: a file whose last line is still being written.
    src = os.path.join(root, "src", "--x--")
    os.makedirs(src)
    sp = os.path.join(src, "2026-12-07T09-00-00-000Z_part.jsonl")
    call = lambda n: amsg("2026-12-07T10:00:00Z", "cc/opus", content=[{"type": "toolCall", "name": n}], stop="toolUse")
    tail = line(type="custom", customType="pad", data="z")[:15]  # unfinished
    sbody = line(type="session", cwd="/x") + pad + call("alpha") + pad + tail
    open(sp, "w").write(sbody)
    icache = os.path.join(root, "i.json")
    tools = lambda: [t["name"] for t in collect.insights(os.path.join(root, "src"), icache, now=now, windows={})["tools"]]

    runs = os.path.join(root, "runs")
    os.makedirs(runs)
    run_dir(runs, "P", {"runId": "P", "mode": "single", "state": "complete", "startedAt": T0, "cwd": "/x/p"}, [])
    ev = os.path.join(runs, "P", "events.jsonl")
    step = lambda a: json.dumps({"type": "subagent.step.started", "ts": T0, "runId": "P", "stepIndex": 0, "agent": a}) + "\n"
    filler = "".join(json.dumps({"type": "message_end", "ts": T0, "pad": "y" * 200}) + "\n" for _ in range(30))
    ebody = filler + step("alpha") + filler + '{"type": "subagent.st'
    open(ev, "w").write(ebody)
    rcache = os.path.join(root, "r.json")
    mnow = (T0 + 3_600_000) / 1000
    agent = lambda: [l["agent"] for m in collect.missions(runs, rcache, now=mnow)["missions"] for l in m["lanes"]]

    log = os.path.join(root, "s.log")
    lpad = "".join("q4lite elastic: KV grows " + "k" * 200 + "\n" for _ in range(40))
    lbody = lpad + "[strata] 2026-12-04 10:45:42 engine started: x\n" + lpad + "[strata] 2026-12-04 1"
    open(log, "w").write(lbody)
    scache = os.path.join(root, "s.json")
    up = lambda: {"status": "ok", "loaded": True, "model": "m"}
    at = lambda: [x["at"] for x in collect.strata(log, up, scache)["events"]]

    cases = [("insights", sp, tools, '"alpha"', '"gamma"', '"delta"', ["alpha"], ["gamma"], ["delta"]),
             ("runs", ev, agent, '"alpha"', '"gamma"', '"delta"', ["alpha"], ["gamma"], ["delta"]),
             ("strata", log, at, "10:45:42", "10:45:43", "10:45:44", ["2026-12-04 10:45:42"], ["2026-12-04 10:45:43"], ["2026-12-04 10:45:44"])]
    for name, path, value, a, g, dl, va, vg, vd in cases:
        assert value() == va, (name, value())
        with Opens(path) as o:
            value()
            value()
        assert o.paths == [], (name, "unchanged partial file opened", o.paths)
        rewrite_in_place(path, a, g)  # same inode and size, new mtime: before the last line completes
        assert value() == vg, (name, "same-size rewrite kept stale data", value())
        # New inode, same sampled head and tail, the last line now complete: a replacement, not an append.
        body = open(path).read().replace(g, dl)
        put(path, body + "\n")
        assert value() == vd, (name, "replacement accepted as an append", value())

    # status.json replaced atomically with the same size and exactly the same mtime: the new state shows.
    sj = os.path.join(runs, "P", "status.json")
    st0 = os.stat(sj)
    put(sj, json.dumps({"runId": "P", "mode": "single", "state": "failed", "startedAt": T0, "cwd": "/x/p", "pad": "aa"}), st0.st_mtime_ns)
    o1 = collect.missions(runs, rcache, now=mnow)["missions"][0]
    assert o1["outcome"] == "failed" or o1["lanes"][0]["outcome"] == "failed", o1
    with Opens(runs + os.sep) as o:
        collect.missions(runs, rcache, now=mnow)
    assert o.paths == [], o.paths

    # A removed events.jsonl leaves a status-only mission: warm equals cold.
    os.unlink(ev)
    warm = collect.missions(runs, rcache, now=mnow)
    cold = collect.missions(runs, os.path.join(root, "cold.json"), now=mnow)
    assert warm == cold and warm["missions"][0]["lanes"] == [] and warm["roles"] == [], (warm, cold)
    # An unreadable events.jsonl keeps the cache but is not shown as current.
    run_dir(runs, "U", {"runId": "U", "mode": "single", "state": "running", "startedAt": T0 + 1, "lastActivityAt": T0 + 3_590_000, "cwd": "/x/u"},
            [{"type": "subagent.step.started", "ts": T0 + 1, "runId": "U", "stepIndex": 0, "agent": "scout"}])
    assert collect.missions(runs, rcache, now=mnow)["missions"][0]["lanes"][0]["outcome"] == "running"
    uev = os.path.join(runs, "U", "events.jsonl")
    os.unlink(uev)
    os.mkdir(uev)  # stat works, reading fails
    u = collect.missions(runs, rcache, now=mnow)["missions"][0]
    assert u["id"] == "U" and [l["outcome"] for l in u["lanes"]] == ["stale"] and u["outcome"] == "stale", u

    # events.jsonl removed between stat and read: status-only, no stale lanes kept.
    os.rmdir(uev)
    run_dir(runs, "V", {"runId": "V", "mode": "single", "state": "running", "startedAt": T0 + 2, "lastActivityAt": T0 + 3_590_000, "cwd": "/x/v"},
            [{"type": "subagent.step.started", "ts": T0 + 2, "runId": "V", "stepIndex": 0, "agent": "scout"}])
    collect.missions(runs, rcache, now=mnow)
    vev = os.path.join(runs, "V", "events.jsonl")
    with open(vev, "a") as f:
        f.write(line(type="subagent.step.started", ts=T0 + 3, runId="V", stepIndex=1, agent="scout"))
    real_read, real_head = collect.read_from, collect.head
    def gone(p, o):
        raise FileNotFoundError(p)
    collect.read_from = gone
    try:
        v = next(m for m in collect.missions(runs, rcache, now=mnow)["missions"] if m["id"] == "V")
    finally:
        collect.read_from = real_read
    assert v["lanes"] == [], v
    # head() failing after a successful read keeps the mission, shown as stale.
    with open(vev, "a") as f:
        f.write(line(type="subagent.step.started", ts=T0 + 4, runId="V", stepIndex=2, agent="scout"))
    def denied(p, o):
        raise PermissionError(p)
    collect.head = denied
    try:
        v = next((m for m in collect.missions(runs, rcache, now=mnow)["missions"] if m["id"] == "V"), None)
    finally:
        collect.head = real_head
    assert v and v["lanes"] and all(l["outcome"] == "stale" for l in v["lanes"]), v

    # TTFC follows the selected model (model_change), not the model a reply reports.
    td = os.path.join(root, "tt", "--x--")
    os.makedirs(td)
    with open(os.path.join(td, "2026-12-07T09-00-00-000Z_sel.jsonl"), "w") as f:
        f.write(line(type="session", cwd="/x", timestamp="2026-12-07T09:00:00Z"))
        f.write(line(type="model_change", modelId="sel/A", timestamp="2026-12-07T09:00:01Z"))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "user", "timestamp": ms("2026-12-07T10:00:00Z")}))
        f.write(line(type="message", timestamp="2026-12-07T10:00:01Z", message={"role": "assistant", "model": "obs/B", "stopReason": "error",
                     "content": [], "usage": {"totalTokens": 5}}))
        f.write(line(type="custom", customType="pi-stamp", data={"role": "assistant", "timestamp": ms("2026-12-07T10:00:01Z"), "firstContentAt": ms("2026-12-07T10:00:04Z")}))
    I = collect.insights(os.path.join(root, "tt"), os.path.join(root, "tt.json"), now=now, windows={})
    assert [(x["model"], x["n"]) for x in I["ttfc"]] == [("sel/A", 1)], I["ttfc"]
    assert I["errors"]["models"] == [{"model": "obs/B", "error": 1, "aborted": 0}], I["errors"]  # errors keep the observed model

# main.js: a failing Stats kind shows "unavailable" (never its stderr), and recovers. Runs main.js in node with stub modules.
import shutil, subprocess
if shutil.which("node"):
    here = os.path.dirname(os.path.abspath(__file__))
    harness = r"""
import { registerHooks } from "node:module";
const el = () => new Proxy(function () {}, { get: (_t, k) => k === "child" ? (x) => { if (typeof x === "string") globalThis.__texts.push(x); return el(); }
  : k === "children" ? (xs) => { for (const x of xs ?? []) if (typeof x === "string") globalThis.__texts.push(x); return el(); }
  : (...a) => (k === "when" && a[0] ? a[1](el()) : el()), apply: () => el() });
globalThis.__el = el;
const stubs = {
  "gpui-kit": "const el = globalThis.__el; export class View {}; export const div = el, svg = el, image = el; export const PathBuilder = el(); export const Background = el();",
  "gpui-base": "const el = globalThis.__el; export const v_flex = el, h_flex = el;",
  "herdr": "export const exec = (...a) => globalThis.__exec(...a); const n = () => null; export const agents = () => [], terminals = () => [], spaces = () => [], panes = () => [], " +
    "theme = () => new Proxy({}, { get: () => '#112233' }), run = n, appHome = () => '', checking = () => true, window = n, layout = n, layouts = () => [], " +
    "shared = n, setShared = n, focused = n, props = () => ({}), openOverlay = n;",
};
registerHooks({ resolve: (s, c, next) => (stubs[s] !== undefined ? { url: "data:text/javascript," + encodeURIComponent(stubs[s]), shortCircuit: true } : next(s, c)) });
globalThis.window = { paint_path: () => el() };
const { default: Fleet } = await import(process.argv[2]);
const f = new Fleet();
Object.assign(f, { part: "stats", err: {}, extra: {}, script: "x" });
const cx = { spawn: (fn) => fn(cx), notify: () => {} };
const texts = async (result) => {
  globalThis.__exec = async () => result;
  await f.load("strata", cx);
  globalThis.__texts = [];
  f.strataCard(new Proxy({}, { get: () => '#112233' }));
  return globalThis.__texts.join(" | ");
};
const ok = { code: 0, stdout: JSON.stringify({ starts: 1, faults: 0, events: [], health: { ok: true, loaded: true, model: "m" } }), stderr: "" };
console.log(JSON.stringify([await texts(ok), await texts({ code: 1, stdout: "", stderr: "Traceback\nOSError: PRIVATE-MARKER /secret/path" }), await texts(ok)]));
"""
    with tempfile.TemporaryDirectory() as tmp:
        hp = os.path.join(tmp, "h.mjs")
        open(hp, "w").write(harness)
        r = subprocess.run(["node", hp, os.path.join(here, "main.js")], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr[-2000:]
        first, failed, back = json.loads(r.stdout.strip().splitlines()[-1])
    assert "now: up" in first, first
    assert "unavailable" in failed and "PRIVATE-MARKER" not in failed and "now:" not in failed, failed
    assert "now: up" in back, back
else:
    print("skip: node not found, main.js error-state check not run")

# No 9router: limits says absent (the mod hides its panels), not an error.
real = collect.NINEROUTER_HOME
collect.NINEROUTER_HOME = "/nonexistent-9router"
try:
    assert collect.limits(widget="/nonexistent-fleet-widget") == {"accounts": [], "error": None, "absent": True}
finally:
    collect.NINEROUTER_HOME = real

# subruns: a live pi-subagents run counts toward the Herdr terminal whose program launched it.
d = tempfile.mkdtemp()
for i, (state, pid) in enumerate([("running", 500), ("complete", 500), ("queued", 700), ("running", 999)]):
    os.makedirs(f"{d}/r{i}")
    json.dump({"state": state, "completionOwnerProcess": {"pid": pid}}, open(f"{d}/r{i}/status.json", "w"))
os.makedirs(f"{d}/broken")
tj = f"{d}/terminals.json"
json.dump({"a": {"address": "t1", "state": "live", "pid": "100"}, "b": {"address": "t2", "state": "live", "pid": "700"},
           "c": {"address": "t3", "state": "finished", "pid": "999"}}, open(tj, "w"))
tree = {500: 300, 300: 100, 999: 1}
assert collect.subruns(runs=d, terms=tj, parent=lambda p: tree.get(p, 0)) == {"t1": 1, "t2": 1}
assert collect.subruns(runs=d + "/missing", terms=tj) == {}
# Herdr Core's real file nests the terminals under "terminals", beside next_id and holder_pids.
json.dump({"next_id": 9, "holder": None, "holder_pids": {"h": 1}, "terminals": json.load(open(tj))}, open(tj, "w"))
assert collect.subruns(runs=d, terms=tj, parent=lambda p: tree.get(p, 0)) == {"t1": 1, "t2": 1}
assert collect.ppid_of(os.getpid()) == os.getppid()

# Session header for Claude Code and Codex logs: model, context, tokens, turns, last prompt.
with tempfile.TemporaryDirectory() as tmp:
    cl, cx, cache = os.path.join(tmp, "claude"), os.path.join(tmp, "codex"), os.path.join(tmp, "s.json")
    d = os.path.join(cl, "-mnt-x-demo")
    os.makedirs(d)
    use = lambda i, o, c, r: {"input_tokens": i, "output_tokens": o, "cache_creation_input_tokens": c, "cache_read_input_tokens": r}
    with open(os.path.join(d, "a.jsonl"), "w") as f:
        f.write(line(type="user", cwd="/mnt/x/demo", timestamp="2026-12-07T10:00:00Z", message={"role": "user", "content": "fix the build"}))
        f.write(line(type="assistant", timestamp="2026-12-07T10:00:05Z", message={"id": "m1", "model": "claude-opus-5-5", "usage": use(1, 2, 3, 4)}))
        f.write(line(type="user", timestamp="2026-12-07T10:00:06Z", message={"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}))  # not typed by the person
        f.write(line(type="user", timestamp="2026-12-07T10:00:08Z", message={"role": "user", "content": "try a clean build"}))
        f.write(line(type="assistant", timestamp="2026-12-07T10:00:09Z", message={"id": "m2", "model": "claude-opus-5-5", "usage": use(10, 20, 30, 40)}))
    s = collect.session("/mnt/x/demo", root=cl, cache=cache, app="claude-code")
    assert s["model"] == "claude-opus-5-5" and s["context"] == 100 and s["tokens"] == 110 and s["turns"] == 2, s
    assert s["prompt"] == "try a clean build", s
    assert collect.session("/nope", root=cl, cache=cache, app="claude-code") == {"error": "no claude-code session for /nope"}

    d = os.path.join(cx, "2026", "12", "07")
    os.makedirs(d)
    tc = lambda total: line(type="event_msg", timestamp="2026-12-07T10:00:09Z", payload={"type": "token_count", "info": {"total_token_usage": {"total_tokens": total}}})
    with open(os.path.join(d, "rollout-a.jsonl"), "w") as f:
        f.write(line(type="session_meta", timestamp="2026-12-07T10:00:00Z", payload={"cwd": "/mnt/x/demo"}))
        f.write(line(type="turn_context", timestamp="2026-12-07T10:00:01Z", payload={"model": "gpt-6.1-sol"}))
        f.write(line(type="event_msg", timestamp="2026-12-07T10:00:02Z", payload={"type": "user_message", "message": "run the review"}))
        f.write(tc(500))
        f.write(tc(1200))
    with open(os.path.join(d, "rollout-b.jsonl"), "w") as f:  # another folder's log must not be picked
        f.write(line(type="session_meta", timestamp="2026-12-07T10:00:00Z", payload={"cwd": "/mnt/x/other"}))
    s = collect.session("/mnt/x/demo", root=cx, cache=cache, app="codex")
    assert s["model"] == "gpt-6.1-sol" and s["prompt"] == "run the review" and s["tokens"] == 1200 and s["turns"] == 2 and s["context"] == 700, s

print("ok 9")
