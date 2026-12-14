// Fleet dashboard: live agents by Herdr status, 30 days of Pi activity and tokens,
// open GitHub work and this machine's load. Data that is not live comes from collect.py.
import { View, div, svg, image, PathBuilder, Background } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { agents, terminals, spaces, panes, theme, run, exec, appHome, checking, window as appWindow, layout, layouts, shared, setShared, focused, props, openOverlay } from "herdr";

// Harness icons are Herdr's own (~/.config/herdr-app/icons), keyed by the detected app; Pi's is a tinted glyph.
const HARNESS = { "claude-code": ["icons/claude.svg", false], claude: ["icons/claude.svg", false], codex: ["icons/codex.svg", false], pi: ["icons/pi.svg", true] };
const harnessIcon = (t, a) => {
  const [path, tint] = HARNESS[a.app] ?? ["icons/agent.svg", true];
  return (tint ? svg(path).size(13).text_color(t.muted) : image(path).w(13).h(13)).flex_none();
};

const STATUSES = [
  { id: "blocked", label: "Needs you" },
  { id: "working", label: "Working" },
  { id: "done", label: "Done" },
  { id: "idle", label: "Idle" },
];
const TOKEN_GROUPS = ["claude", "codex", "local"];

const fmt = (n) => (n >= 1e9 ? (n / 1e9).toFixed(1) + "B" : n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "k" : String(Math.round(n)));
const sum = (o) => Object.values(o ?? {}).reduce((a, b) => a + b, 0);
const ago = (ms) => {
  if (!ms) return "";
  const m = Math.max(0, Math.round((Date.now() - ms) / 60000));
  return m < 1 ? "now" : m < 60 ? `${m}m` : m < 1440 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${Math.floor(m / 1440)}d`;
};
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
// A layer that fills its (relative) parent with a gradient.
const RECT = () => PathBuilder.fill().move_to("0%", "0%").line_to("100%", "0%").line_to("100%", "100%").line_to("0%", "100%").close().build();
const glow = (from, to, angle) => window.paint_path(RECT(), Background.linear_gradient(angle, from, to)).absolute().top(0).left(0).size_full();
// Theme colors are #rrggbb; add an alpha byte for the soft neon edges.
const alpha = (c, a) => (/^#[0-9a-f]{6}$/i.test(c) ? c + a : c);

// The layout to return to: the one shown before the fleet, else main.
// No 9router on this machine: plan limits and runway are hidden, not shown as errors.
const noLimits = () => !!shared(KEY_LIMITS)?.absent && !shared(GEMINI_KEY);
const backLayout = () => {
  const prev = shared("layout.previous");
  return typeof prev === "string" && prev !== "fleet" && layouts().includes(prev) ? prev : "main";
};
// Show the agent in the Work page's agent block.
// Agents whose session log the Work header can read (collect.py session).
const SESSION_APPS = ["pi", "claude-code", "codex"];
const KEY_VIEW = "fleet.view"; // "work" | "stats"
// "term" shows the selected terminal tab of the active space.
const showView = (v) => { setShared(KEY_VIEW, v); run("layout.select", { stack: "fleet-view", child: v }); run(v === "stats" ? "layout.hide" : "layout.show", { id: "work-side" }); }; // one side panel, hidden only on Stats
const openAgent = (a) => { run("agent.focus", { terminal: a.address }); showView("work"); };
// Pi runs fullscreen, so its transcript scrolls inside Pi, not in Herdr's scrollback.
// Pi's own keys: ctrl+end follows the end, ctrl+shift+up jumps to the previous (= last) user message.
const jumpToLast = (address) => exec("hc", ["keys", address, "ctrl+end", "ctrl+shift+up"]).catch(() => {});
// Synchronous render only. Event handlers outside render always read fresh state.
let frame;
function snapshot() {
  const rows = terminals(), children = new Map(), cwd = new Map();
  for (const x of rows) {
    cwd.set(x.address, x.cwd);
    if (!x.parent || x.state !== "live") continue;
    if (!children.has(x.parent)) children.set(x.parent, []);
    children.get(x.parent).push(x);
  }
  return { rows, children, cwd, asks: shared(KEY_ASKS), runs: shared(KEY_SUBRUNS), statuses: new Map() };
}
const childrenOf = (p) => frame ? frame.children.get(p.address) ?? [] :
  terminals().filter((x) => x.parent === p.address && x.state === "live");
const cwdOf = (address) => (frame ? frame.cwd.get(address) : terminals().find((x) => x.address === address)?.cwd) ?? null;
// agents() skips pane-less sub-agents (hc run children, e.g. a Khal's thanes); build them from terminals().
// Tab label as the main layout's sheet-tabs mod shows it: a given name, else the agent's live title, else the program.
const tabLabel = (tab, lead) => {
  const prog = lead?.program?.name, base = tab.named ? tab.name : prog ?? "Terminal";
  if (!lead?.program?.agent || (tab.named && tab.name !== prog)) return base;
  const live = (lead.title ?? "").replace(/^[^\p{L}\p{N}\p{Ps}\p{Pi}]+/u, "").replace(/^\[ [!.] \] /, "").trim();
  return live && live !== prog && !/^[~/]/.test(live) && !live.includes("@") ? live : base;
};
// Every agent, workers under orchestrators included: for the working / needs-you counts.
const everyone = (all) => [...all, ...all.flatMap(subsOf)];
// Counts use each agent's own status, so a parent busy only through its workers is not counted twice.
const countOf = (all, st) => everyone(all).filter((a) => (needsYou(a) ? "blocked" : a.status) === st).length;
const subsOf = (p) => childrenOf(p).filter((x) => x.status)
  .map((x) => ({ address: x.address, status: x.status, app: x.agent ?? x.app ?? x.program?.key ?? null, space_name: x.name ?? x.address, tab_name: `↳ ${p.space_name}`, pane_name: null, since: null, sub: true }));
// Plain child terminals have no agent status, but belong alongside their parent's workers.
const childTermsOf = (p) => childrenOf(p).filter((x) => !x.status)
  .map((x) => ({ address: x.address, status: "idle", app: x.agent ?? x.app ?? x.program?.key ?? null, space_name: x.name ?? x.address, tab_name: `↳ ${p.space_name}`, pane_name: null, since: null, sub: true, term: true }));
// Herdr shows a finished Pi as "done" even when it ended on a question, and Pi never reports
// "blocked". The collector reads each session's last reply; those agents count as needing you.
const KEY_ASKS = "fleet.asks"; // { cwd: true } from collect.py asks
const KEY_FOLDED = "fleet.folded"; // { address: true } for agents whose sub-agents are hidden
const KEY_TOKRANGE = "fleet.tokRange"; // 1 | 7 | 14 | 30
// Token groups from collect.py: a model prefix (cc/, cx/) or the Pi provider name.
const PROVIDER_LABEL = { claude: "Claude", codex: "Codex", local: "Local (Strata)", "9router": "9router (other models)" };
const KEY_LIMITS = "fleet.limits"; // collect.py limits: plan 5h/weekly use per account, with when it was read
const GEMINI_KEY = "fleet.manualGemini";
function planSnapshot() {
  const L = shared(KEY_LIMITS), manual = shared(GEMINI_KEY);
  if (!manual) return L;
  const accounts = (L?.accounts ?? []).filter(a => PROVIDER_NAME[a.provider] !== "Gemini");
  const quotas = (manual.quotas ?? []).filter(q => !q.resetAt || Date.parse(q.resetAt) > Date.now());
  return { ...L, accounts: [...accounts, { ...manual, quotas, error: manual.error || (!quotas.length && "Refresh limits for current usage") }] };
}
const LIMITS_EVERY = 30 * 60 * 1000;
const LIMITS_RETRY = 60 * 1000; // a read with an error (a provider briefly unavailable) is tried again sooner
const PROVIDER_NAME = { claude: "Claude", codex: "Codex", "gemini-cli": "Gemini", gemini: "Gemini", antigravity: "Gemini" };
const WINDOW_LABELS = ["5h", "Weekly"];
const quotaGroups = (L) => {
  const accounts = L?.accounts ?? [];
  const totals = {}, seen = {};
  for (const a of accounts) {
    const base = PROVIDER_NAME[a.provider] ?? a.provider;
    totals[base] = (totals[base] ?? 0) + 1;
  }
  return accounts.map((acct) => {
    const base = PROVIDER_NAME[acct.provider] ?? acct.provider;
    seen[base] = (seen[base] ?? 0) + 1;
    const name = totals[base] > 1 ? `${base} (${seen[base]})` : base;
    const quotas = acct.error ? [] : (acct.quotas ?? []);
    const labels = quotas.some((q) => q?.label === "Monthly")
      ? [...WINDOW_LABELS.filter((k) => quotas.some((q) => q?.label === k)), "Monthly"] : WINDOW_LABELS;
    const windows = labels.map((label) => {
      const q = quotas.find((x) => x?.label === label && typeof x.used === "number" && Number.isFinite(x.used));
      return q
        ? { label, available: true, used: Math.max(0, Math.min(100, q.used)), resetAt: q.resetAt ?? null }
        : { label, available: false, used: null, resetAt: null };
    });
    return { provider: acct.provider, name, manual: Boolean(acct.at), at: acct.at ?? L.at ?? null, error: acct.error || null, windows };
  });
};
const untilText = (iso) => {
  if (!iso) return "?";
  const ms = Date.parse(iso) - Date.now();
  if (Number.isNaN(ms)) return "?";
  if (ms <= 0) return "now";
  const m = Math.round(ms / 60000);
  return m < 60 ? `${m}m` : m < 1440 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${Math.floor(m / 1440)}d ${Math.floor((m % 1440) / 60)}h`;
};
// Last screen of an agent -> { lines: question text, opts: [{n, label}] }. Claude Code and similar
// prompts list options as "1. Yes" / "❯ 2. No"; digits pick them directly.
const parsePrompt = (text) => {
  const rows = text.split("\n").map((l) => l.replace(/[│╭╮╰╯─┃┌┐└┘]/g, "").trim()).filter(Boolean).slice(-30);
  const optRe = /^[❯>›●○]?\s*(\d{1,2})[.)]\s+(.+)$/;
  const first = rows.findIndex((l) => optRe.test(l));
  if (first < 0) return { lines: rows.slice(-5), opts: [] };
  const opts = [];
  for (const l of rows.slice(first)) { const m = optRe.exec(l); if (m) opts.push({ n: m[1], label: m[2] }); }
  return { lines: rows.slice(Math.max(0, first - 4), first), opts: opts.slice(0, 9) };
};
const needsYou = (a) => a.status === "blocked" || ((a.status === "done" || a.status === "idle") && a.app === "pi" && !!(frame ? frame.asks : shared(KEY_ASKS))?.[cwdOf(a.address)]);
const KEY_SUBRUNS = "fleet.subruns"; // { address: n } live pi-subagents runs per terminal (collect.py subruns)
// A session counts as working while it, a Herdr worker under it, or one of its background subagents is.
const busyBelow = (a) => !a.sub && (childrenOf(a).some((k) => k.status === "working") || ((frame ? frame.runs : shared(KEY_SUBRUNS))?.[a.address] ?? 0) > 0);
const statusOf = (a) => {
  if (frame?.statuses.has(a)) return frame.statuses.get(a);
  const status = needsYou(a) ? "blocked" : a.status !== "working" && busyBelow(a) ? "working" : a.status;
  frame?.statuses.set(a, status);
  return status;
};

// The Stats page's heavier collector kinds: read only while that page shows, at most once a minute.
const STATS_KINDS = ["missions", "insights", "strata", "runway"];
const STATS_EVERY = 60 * 1000;
// The fleet-view stack's shown page (also set by commands and saved clicks).
const stackActive = (n) => n?.id === "fleet-view" ? n.active : (n?.children ?? []).map(stackActive).find(Boolean);
const dur = (ms) => {
  const s = Math.max(0, Math.round((ms ?? 0) / 1000));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
};
const clock = (ms) => { const d = new Date(ms); return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
// A live Pi agent working in that folder, if any (best effort: the first one).
const agentIn = (cwd) => (cwd ? agents().find((a) => a.app === "pi" && cwdOf(a.address) === cwd) ?? null : null);

// A PR row's click: opens only github.com links (the URL comes from gh output).
const openPr = (p, view) => (p.url?.startsWith("https://github.com/")
  ? () => exec(...{ macos: ["open", [p.url]], windows: ["explorer.exe", [p.url]] }[appWindow()?.platform] ?? ["xdg-open", [p.url]]).catch((e) => { view.err.github = String(e.message ?? e); }) : null);

const short = (d) => `${MONTHS[+d.slice(5, 7) - 1]} ${+d.slice(8, 10)}`; // locale formatting is ignored here

export default class Fleet extends View {
  init(given, cx) {
    // Read props once: props() in a later callback can answer for another copy.
    this.part = ((given && Object.keys(given).length ? given : props()) || {}).part ?? "stats";
    this.usage = null;
    this.sys = null;
    this.gh = null;
    this.sess = null;
    this.err = {};
    this.extra = {}; // Stats-page kinds, by name
    this.extraAt = {};
    this.open = {}; // expanded missions
    this.flight = null; // the session picked in the flight recorder
    this.script = appHome() + "/mods/fleet/collect.py";
    if (checking()) return;
    if (this.part === "bar") {
      // One copy (the bar) reads which Pi sessions ended on a question, for every part to use.
      this.loadAsks(cx);
      this.loadSubruns(cx);
      this.loadLimits(cx);
      // A tab opened anywhere (the + menu, a shortcut) shows at once on the terminal page.
      const tabIds = () => new Set((spaces().find((s) => s.active)?.tabs ?? []).map((x) => x.id));
      let seen = tabIds();
      cx.timer.every(1000, () => {
        const now = tabIds();
        if ([...now].some((id) => !seen.has(id))) showView("term");
        seen = now;
      });
      cx.timer.every(5000, (cx) => {
        if (!appWindow()?.visible) return;
        this.loadAsks(cx);
        this.loadSubruns(cx);
        this.loadLimits(cx);
      });
      return;
    }
    const wants = { stats: ["usage", "system", "github"], side: ["usage", "system"], session: [] }[this.part] ?? [];
    for (const k of wants) this.load(k, cx);
    if (this.part === "stats") this.loadStatsKinds(cx);
    if (this.part === "session") this.loadSession(cx);
    if (this.part === "side") {
      this.prompts = {}; // address -> { lines, opts } parsed from the blocked agent's screen
      cx.timer.every(2000, (cx) => { if (appWindow()?.visible) this.loadPrompts(cx); });
    }
    // Poll only while someone can see it; usage and GitHub are slow and change slowly.
    let tick = 0;
    // The session header checks every second for a newly shown agent (cheap), and rereads the
    // session file every 5 s; other parts tick every 5 s.
    cx.timer.every(this.part === "session" ? 1000 : 5000, (cx) => {
      if (!appWindow()?.visible) return;
      tick++;
      if (this.part === "session") {
        if (this.current()?.address !== this.sessFor || tick % 5 === 0) this.loadSession(cx);
        return;
      }
      this.load("system", cx);
      if (this.part === "stats") this.loadStatsKinds(cx); // no subprocess unless due (60 s) and shown
      if (tick % 12 === 0) this.load("usage", cx);
      if (tick % 60 === 0 && this.part === "stats") this.load("github", cx);
    });
  }

  // Reads each blocked agent's screen (hc read) so its question and numbered options can be
  // answered from the side panel without switching to its pane.
  loadPrompts(cx) {
    const blocked = agents().flatMap((a) => [a, ...subsOf(a)]).filter((a) => statusOf(a) === "blocked").map((a) => a.address);
    let changed = false;
    for (const k of Object.keys(this.prompts)) if (!blocked.includes(k)) { delete this.prompts[k]; changed = true; }
    if (changed) cx.notify();
    for (const addr of blocked) {
      if (this.busy_prompt?.[addr]) continue;
      (this.busy_prompt ??= {})[addr] = true;
      cx.spawn(async (cx) => {
        try {
          const r = await exec("hc", ["read", addr], { timeout: 10000 });
          if (r.code === 0) {
            const next = parsePrompt(r.stdout);
            if (JSON.stringify(next) !== JSON.stringify(this.prompts[addr])) { this.prompts[addr] = next; cx.notify(); }
          }
        } catch {}
        this.busy_prompt[addr] = false;
      });
    }
  }

  // "Needs you" card: the question, one button per numbered option, Enter / Esc, and Open.
  needsCard(t, list) {
    const answer = (a, key) => exec("hc", ["keys", a.address, key]).catch(() => {}).then(() => { delete this.prompts[a.address]; });
    const chip = (id, label, onClick, tone) => div().id(id).on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .px(8).py(3).rounded(5).border(1).border_color(alpha(tone ?? t.border, "88")).text_size(11).text_color(tone ?? t.muted)
      .hover((x) => x.bg(t.hover)).cursor_pointer().on_click(() => onClick()).child(label);
    const item = (a) => {
      const p = this.prompts?.[a.address];
      const opts = p?.opts ?? [];
      return v_flex().id(`nm-${a.address}`).gap(6).p(8).rounded(8).bg(t.surface).border(1).border_color(alpha(t.blocked, "55"))
        .child(h_flex().gap(8).items_center()
          .child(div().w(7).h(7).rounded(4).flex_shrink_0().bg(t.blocked))
          .child(div().flex_1().min_w(0).truncate().text_size(13).font_weight(600).text_color(t.foreground).child(a.sub ? a.tab_name : a.space_name))
          .child(div().flex_shrink_0().text_size(11).text_color(t.dim).child(ago(a.since)))
          .child(chip(`nm-open-${a.address}`, "Open", () => openAgent(a), t.accent)))
        .children((p?.lines ?? []).map((l, i) => div().text_size(12).text_color(t.muted).child(l)))
        .when(!p, (el) => el.child(div().text_size(12).text_color(t.dim).child("Reading screen…")))
        .children(opts.map((o) => h_flex().id(`nm-o-${a.address}-${o.n}`).gap(8).items_center().px(6).py(4).rounded(6).cursor_pointer()
          .hover((x) => x.bg(t.hover)).on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .on_click(() => answer(a, o.n))
          .child(div().px(5).rounded(4).border(1).border_color(t.border).text_size(11).text_color(t.dim).child(o.n))
          .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.foreground).child(o.label))))
        .child(h_flex().gap(6)
          .child(chip(`nm-enter-${a.address}`, "Enter", () => answer(a, "enter")))
          .child(chip(`nm-esc-${a.address}`, "Esc", () => answer(a, "esc"))));
    };
    return this.card(t, "sd-needs", `Needs you · ${list.length}`, list.map(item));
  }

  loadStatsKinds(cx) {
    if (stackActive(layout()) !== "stats") return;
    for (const k of STATS_KINDS) {
      if (Date.now() - (this.extraAt[k] ?? 0) < STATS_EVERY) continue;
      this.extraAt[k] = Date.now();
      // insights also returns the newest session of the folder the Work page shows.
      const cwd = cwdOf(this.current()?.address);
      this.load(k, cx, k === "insights" && cwd ? [cwd] : []);
    }
  }

  loadSubruns(cx) {
    if (this.busy_subruns) return;
    this.busy_subruns = true;
    cx.spawn(async (cx) => {
      try {
        const r = await exec("python3", [this.script, "subruns"], { timeout: 30000 });
        const next = r.code === 0 ? JSON.parse(r.stdout) : null;
        if (next && JSON.stringify(next) !== JSON.stringify(shared(KEY_SUBRUNS) ?? {})) setShared(KEY_SUBRUNS, next);
      } catch {}
      this.busy_subruns = false;
    });
  }

  loadAsks(cx) {
    const cwds = [...new Set(agents().filter((a) => a.app === "pi").map((a) => cwdOf(a.address)).filter(Boolean))];
    if (this.busy_asks || !cwds.length) return;
    this.busy_asks = true;
    cx.spawn(async (cx) => {
      try {
        const r = await exec("python3", [this.script, "asks", ...cwds], { timeout: 60000 });
        const next = r.code === 0 ? JSON.parse(r.stdout) : null;
        if (next && JSON.stringify(next) !== JSON.stringify(shared(KEY_ASKS))) setShared(KEY_ASKS, next);
      } catch {}
      this.busy_asks = false;
    });
  }

  // Plan limits change slowly and each read asks the providers, so only every 30 minutes
  // (or at once from the Refresh button, which clears the time).
  refreshLimits(cx) {
    this.loadLimits(cx, true);
    if (this.busyGemini) return;
    this.busyGemini = true;
    cx.spawn(async () => {
      try {
        const r = await exec("python3", [this.script, "gemini"], { timeout: 16000 });
        const data = JSON.parse(r.stdout);
        if (r.code || !Array.isArray(data.quotas)) throw new Error("Invalid usage");
        setShared(GEMINI_KEY, { ...data, at: Date.now() });
      } catch {
        setShared(GEMINI_KEY, { provider: "gemini", quotas: [], at: Date.now(), error: "Usage unavailable" });
      } finally { this.busyGemini = false; }
    });
  }

  loadLimits(cx, force) {
    const L = shared(KEY_LIMITS), at = L?.at ?? 0;
    const failing = !!L && (!!L.error || (L.accounts ?? []).some((a) => a.error));
    if (this.busy_limits || (!force && Date.now() - at < (failing ? LIMITS_RETRY : LIMITS_EVERY))) return;
    this.busy_limits = true;
    cx.spawn(async (cx) => {
      try {
        const r = await exec("python3", [this.script, "limits"], { timeout: 120000 });
        const data = r.code === 0 ? JSON.parse(r.stdout) : { accounts: [], error: r.stderr.trim().split("\n").pop() };
        setShared(KEY_LIMITS, { ...data, at: Date.now() });
      } catch (e) {
        setShared(KEY_LIMITS, { accounts: [], error: String(e.message ?? e), at: Date.now() });
      }
      this.busy_limits = false;
    });
  }

  // One bar per plan window: name, % used, time to reset.
  limitBars(t, compact) {
    const L = planSnapshot();
    if (!L) return [div().text_size(12).text_color(t.dim).child("Loading…")];
    if (L.error && !L.accounts?.length) return [div().text_size(11).text_color(t.blocked).child(`Plan limits need a local 9router or the Usage Widget: ${L.error}`)];
    const rows = [];
    for (const acct of L.accounts) {
      const name = PROVIDER_NAME[acct.provider] ?? acct.provider;
      if (acct.error) { rows.push(div().text_size(11).text_color(t.blocked).truncate().child(`${name}: ${acct.error}`)); continue; }
      const qs = (acct.quotas ?? []).filter((q) => !compact || q.label === "5h" || q.label === "Weekly" || q.label === "Monthly");
      if (!qs.length) { rows.push(div().text_size(11).text_color(t.dim).truncate().child(`${name}: unavailable`)); continue; }
      for (const q of qs) {
        if (typeof q?.used !== "number" || !Number.isFinite(q.used)) {
          rows.push(h_flex().justify_between().text_size(12)
            .child(div().text_color(t.muted).child(`${name} · ${q?.label ?? "?"}${acct.at ? ` · manual ${ago(acct.at)}` : ""}`))
            .child(div().text_color(t.dim).child("unavailable")));
          continue;
        }
        const pct = Math.max(0, Math.min(100, q.used));
        const c = pct >= 90 ? t.blocked : pct >= 70 ? t.ansi3 : t.done;
        rows.push(v_flex().gap(3)
          .child(h_flex().justify_between().text_size(12)
            .child(div().text_color(t.muted).child(`${name} · ${q.label}${acct.at ? ` · manual ${ago(acct.at)}` : ""}`))
            .child(h_flex().gap(8)
              .child(div().text_color(c).font_weight(600).child(`${pct}%`))
              .child(div().text_color(t.dim).child(`resets ${untilText(q.resetAt)}`))))
          .child(div().h(6).w_full().bg(t.raised).rounded(3)
            .child(div().h_full().w(`${pct}%`).relative().rounded(3).child(glow(t.ansi6, c, 90)))));
      }
    }
    rows.push(div().text_size(10).text_color(t.dim).child(L.at ? `read ${ago(L.at) === "now" ? "just now" : ago(L.at) + " ago"} · 9router every 30 min` : "manual limits only"));
    return rows;
  }

  // Dedicated compact quota strip below the session title: grouped by provider (5h + Weekly),
  // reset times on hover, unavailable windows shown honestly, scrollable on narrow widths.
  headerLimits(t) {
    const L = planSnapshot();
    if (!L) return null;
    if (L.error && !L.accounts?.length) {
      return h_flex().id("hdr-limits").w_full().min_w(0).gap(8).items_center().overflow_x_scroll()
        .child(h_flex().id("hl-err").flex_none().gap(6).items_center().px(8).py(2).rounded(6)
          .bg(t.surface).border(1).border_color(alpha(t.blocked, "55"))
          .tooltip(`Plan limits unavailable: ${L.error}`)
          .child(div().text_size(11).font_weight(600).text_color(t.muted).child("Plan limits"))
          .child(div().text_size(11).text_color(t.blocked).child("unavailable")));
    }
    const groups = quotaGroups(L);
    if (!groups.length) return null;
    const items = groups.map((g, i) => {
      const age = g.at ? `${g.manual ? "manual" : "read"} ${ago(g.at)}` : "";
      const tip = [
        age ? `${g.name} · ${age}` : g.name,
        ...g.windows.map((w) => w.available ? `${w.label}: ${w.used}% used · resets ${untilText(w.resetAt)}` : `${w.label}: unavailable`),
        ...(g.error ? [g.error] : []),
      ].join("\n");
      return h_flex().id(`hl-${i}`).flex_none().gap(8).items_center().px(10).py(2).rounded(4)
        .bg(t.background).when(!!g.error, (el) => el.border(1).border_color(t.blocked))
        .tooltip(tip)
        .child(div().text_size(11).font_weight(600).text_color("#ebe6ff").child(g.name))
        .children(g.windows.map((w) => {
          if (!w.available) {
            return h_flex().gap(4).items_center()
              .child(div().text_size(10).text_color(t.dim).child(w.label))
              .child(div().text_size(11).text_color(g.error ? t.blocked : t.dim).child("n/a"));
          }
          const c = w.used >= 90 ? t.blocked : w.used >= 70 ? t.ansi3 : t.muted;
          return h_flex().gap(4).items_center()
            .child(div().text_size(10).text_color(t.muted).child(w.label))
            .child(div().h(4).w(28).bg(t.raised).rounded(2)
              .child(div().h_full().w(`${w.used}%`).relative().rounded(2).child(glow(t.ansi4, w.used >= 70 ? c : t.ansi6, 90))))
            .child(div().text_size(11).font_weight(600).text_color(c).child(`${w.used}%`));
        }));
    });
    return h_flex().id("hdr-limits").w_full().min_w(0).gap(8).items_center().overflow_x_scroll().children(items);
  }

  // The agent the Work page shows: the one agent.focus chose, else the first.
  current() {
    const all = agents();
    const id = focused()?.agent;
    const term = (frame?.rows ?? terminals()).find((x) => x.address === id && x.state === "live"); // a plain shell started from +
    return all.find((a) => a.address === id) ?? all.flatMap(subsOf).find((a) => a.address === id) ??
      (term ? { address: id, status: "idle", app: term.agent ?? null, space_name: term.name ?? id, tab_name: term.where ?? "", pane_name: null, since: null } : null) ??
      all[0] ?? null;
  }

  loadSession(cx) {
    const a = this.current();
    const cwd = a && cwdOf(a.address);
    if (!cwd || !SESSION_APPS.includes(a.app)) { this.sess = null; this.sessFor = a?.address; return cx.notify(); }
    this.load("session", cx, [cwd, a.app], a.address);
  }

  load(kind, cx, extra = [], tag) {
    if (this[`busy_${kind}`]) return;
    this[`busy_${kind}`] = true;
    cx.spawn(async (cx) => {
      try {
        const r = await exec("python3", [this.script, kind, ...extra], { timeout: 120000 });
        if (r.code !== 0) throw new Error(r.stderr.trim().split("\n").pop() || `exit ${r.code}`);
        const data = JSON.parse(r.stdout);
        if (kind === "usage") this.usage = data;
        else if (kind === "system") this.sys = data;
        else if (kind === "session") { this.sess = data; this.sessFor = tag; }
        else if (STATS_KINDS.includes(kind)) this.extra[kind] = data;
        else this.gh = data;
        this.err[kind] = Array.isArray(data) ? null : data.error ?? null;
      } catch (e) {
        this.err[kind] = String(e.message ?? e);
        // A failed Stats kind drops its data: the card says "unavailable", not stale numbers or health.
        if (STATS_KINDS.includes(kind)) delete this.extra[kind];
        // A failed session read still counts as read for that agent, so the 1 s check doesn't rerun it.
        if (kind === "session") { this.sess = { error: this.err.session }; this.sessFor = tag; }
      }
      this[`busy_${kind}`] = false;
      cx.notify();
    });
  }

  // ---- pieces ----
  section(t, title, ink) {
    return h_flex().items_center().gap(10).pt(4)
      .child(div().text_size(12).font_weight(700).text_color(ink).child(title))
      .child(div().flex_1().h(2).relative().child(glow(alpha(ink, "99"), alpha(ink, "00"), 90)));
  }

  card(t, id, title, body, right) {
    const ink = id.endsWith("-sys") || id === "c-lim" || id === "c-run" ? t.ansi3
      : id.endsWith("-tok") || id === "c-act" ? t.ansi5 : t.ansi6;
    return v_flex().id(id).bg(t.surface).border(1).border_color(alpha(t.accent, "44")).rounded(8).p(12).gap(9).min_w(0)
      .child(h_flex().justify_between().items_center().gap(6).flex_wrap()
        .child(h_flex().items_center().min_w(0).gap(7)
          .child(div().w(3).h(14).rounded(1).bg(ink).flex_none())
          .child(div().min_w(0).text_size(12).font_weight(700).text_color(ink).child(title.toUpperCase())))
        .child(right ?? div()))
      .children(Array.isArray(body) ? body : [body]);
  }

  // Tokens over a chosen range (1, 7, 14 or 30 days), the total, and each provider's share.
  tokCard(t, u) {
    const range = [1, 7, 14, 30].includes(shared(KEY_TOKRANGE)) ? shared(KEY_TOKRANGE) : 14;
    const pick = div().id("tok-range").flex().gap(2).p(2).rounded(6).bg(t.surface).children([[1, "Day"], [7, "7d"], [14, "14d"], [30, "30d"]].map(([n, label]) =>
      div().id(`tr-${n}`).px(7).py(2).rounded(4).text_size(11).font_weight(600).cursor_pointer()
        .bg(n === range ? t.accent : t.surface).text_color(n === range ? t.accent_foreground : t.muted)
        .hover((x) => (n === range ? x : x.bg(t.hover)))
        .on_click(() => setShared(KEY_TOKRANGE, n)).child(label)));
    if (!u) return this.card(t, "sd-tok", "Tokens", div().text_size(12).text_color(t.dim).child("Loading…"), pick);
    const days = u.days.slice(-range);
    const by = {};
    for (const d of days) for (const [g, n] of Object.entries(u.tokens?.[d] ?? {})) by[g] = (by[g] ?? 0) + n;
    const total = sum(by);
    const palette = { claude: t.ansi5, codex: t.ansi6, local: t.ansi3 };
    const spare = [t.ansi2, t.ansi4, t.ansi1, t.dim];
    const series = Object.keys(by).sort((x, y) => by[y] - by[x]).map((g, i) => [g, palette[g] ?? spare[i % spare.length]]);
    const label = range === 1 ? "today" : `${range} days`;
    return this.card(t, "sd-tok", `Tokens · ${label}`, [
      div().text_size(22).font_weight(700).text_color(t.foreground).child(fmt(total)),
      ...(range > 1 ? [this.bars(t, "sdtok", days, series, (d, g) => u.tokens?.[d]?.[g] ?? 0, 60)] : []),
      v_flex().gap(4).children(series.map(([g, c]) => {
        const pct = total ? (100 * by[g]) / total : 0;
        return v_flex().gap(2)
          .child(h_flex().gap(6).items_center()
            .child(div().w(8).h(8).rounded(2).bg(c))
            .child(div().flex_1().text_size(12).text_color(t.foreground).child(PROVIDER_LABEL[g] ?? g))
            .child(div().text_size(12).text_color(t.muted).child(`${fmt(by[g])} · ${pct.toFixed(pct < 1 ? 1 : 0)}%`)))
          .child(div().h(3).w_full().bg(t.raised).rounded(2).child(div().h_full().w(`${pct}%`).bg(c).rounded(2)));
      })),
    ], pick);
  }

  legend(t, items) {
    return h_flex().gap(10).flex_wrap().children(items.map(([name, color]) =>
      h_flex().gap(4).items_center()
        .child(div().w(8).h(8).rounded(2).bg(color))
        .child(div().text_size(11).text_color(t.muted).child(name))));
  }

  // Stacked columns, one per day. series: [[name, color]], value(day, name) -> number.
  bars(t, id, days, series, value, height) {
    const totals = days.map((d) => series.reduce((a, [n]) => a + value(d, n), 0));
    const max = Math.max(1, ...totals);
    const cols = days.map((d, i) =>
      v_flex().id(`${id}-${i}`).flex_1().h(height).justify_end().gap(1)
        .tooltip([`${short(d)} · ${fmt(totals[i])}`, ...series.filter(([n]) => value(d, n) > 0).sort(([x], [y]) => value(d, y) - value(d, x))
          .map(([n]) => `${n}  ${fmt(value(d, n))} · ${Math.round(100 * value(d, n) / Math.max(1, totals[i]))}%`)].join("\n"))
        .hover((s) => s.opacity(0.75))
        .children(series.slice().reverse().filter(([n]) => value(d, n) > 0).map(([n, c]) =>
          div().w_full().h(Math.max(1, (value(d, n) / max) * (height - 2))).bg(c).rounded(2))));
    return v_flex().gap(4)
      .child(h_flex().gap(3).items_end().h(height).children(cols))
      .child(h_flex().justify_between().text_size(10).text_color(t.dim)
        .child(days.length ? short(days[0]) : "")
        .child(days.length > 15 ? short(days[Math.floor(days.length / 2)]) : "")
        .child("today"));
  }

  spark(t, values, color) {
    const max = Math.max(1, ...values);
    return h_flex().h(28).gap(2).items_end().children(values.map((v) =>
      div().flex_1().h(Math.max(2, (v / max) * 28)).bg(color).opacity(0.55).rounded(1)));
  }

  kpi(t, id, title, value, sub, color, spark) {
    const c = color ?? t.accent;
    return v_flex().id(id).relative().flex_1().min_w(140).bg(t.background).border(1).border_color(alpha(c, "66")).rounded(8).p(12).gap(5)
      .child(glow(alpha(c, "20"), alpha(t.background, "00"), 120))
      .child(div().text_size(11).font_weight(600).text_color(t.muted).child(title.toUpperCase()))
      .child(div().text_size(30).font_weight(700).text_color(c).child(value))
      .child(div().text_size(11).text_color(t.muted).truncate().tooltip(sub).child(sub))
      .child(spark ?? div().h(28));
  }

  // Battery: the bar is the charge left, so low is the bad end. Minutes are macOS's own estimate.
  battery(t, b) {
    const left = (m) => (m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m}m`);
    const note = b.state === "discharging" ? (b.minutes ? `${left(b.minutes)} left` : "on battery")
      : b.state === "charging" ? (b.minutes ? `charging, ${left(b.minutes)} to full` : "charging") : b.state;
    return this.meter(t, "Battery", b.pct, `${b.pct}% · ${note}`, true);
  }

  meter(t, label, pct, detail, low = false) {
    const bad = low ? 100 - pct : pct;
    const color = bad >= 90 ? t.blocked : bad >= 70 ? t.ansi3 : t.working;
    return v_flex().gap(4)
      .child(h_flex().justify_between().text_size(12)
        .child(div().text_color(t.muted).child(label))
        .child(div().text_color(t.foreground).child(detail ?? `${pct}%`)))
      .child(div().h(6).w_full().bg(t.raised).rounded(3)
        .child(div().h_full().w(`${Math.min(100, pct)}%`).relative().rounded(3).child(glow(t.accent, color, 90))));
  }

  agentRow(t, a, color) {
    return h_flex().id(`ag-${a.address}`).gap(8).items_center().px(8).py(5).rounded(4)
      .when(color === t.blocked, (el) => el.bg(alpha(color, "20")))
      .hover((s) => s.bg(t.hover)).cursor_pointer()
      .tooltip(`${a.address} · ${a.title || a.app || ""} · click to open`)
      .on_click(() => openAgent(a))
      .child(div().w(4).h(14).rounded(2).bg(color).flex_shrink_0())
      .child(harnessIcon(t, a))
      .child(div().w(150).flex_shrink_0().truncate().text_size(13).text_color(t.foreground).child(a.space_name))
      .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.muted).child(a.pane_name ? `${a.tab_name} · ${a.pane_name}` : a.tab_name))
      .child(div().flex_shrink_0().text_size(11).text_color(t.dim).child(ago(a.since)));
  }

  render(cx) {
    const previous = frame;
    frame = snapshot();
    try { return this.renderPart(); }
    finally { frame = previous; }
  }

  renderPart() {
    if (this.part === "bar") return this.renderBar();
    if (this.part === "session") return this.renderSession();
    if (this.part === "side") return this.renderSide();
    return this.renderStats();
  }

  renderStats() {
    const t = theme();
    const all = agents();
    const color = new Proxy({ blocked: t.blocked, working: t.working, done: t.done, idle: t.idle, error: t.blocked }, { get: (o, k) => o[k] ?? t.idle });
    const by = Object.fromEntries(STATUSES.map((s) => [s.id, all.filter((a) => statusOf(a) === s.id).sort((a, b) => (b.since ?? 0) - (a.since ?? 0))]));
    const u = this.usage;
    const days = u?.days ?? [];
    const today = days[days.length - 1];
    const tokDay = (d) => sum(u?.tokens?.[d]);
    const turnDay = (d) => sum(u?.activity?.[d]);
    const week = (f, off) => days.slice(days.length - 7 - off, days.length - off).reduce((a, d) => a + f(d), 0);
    const palette = [t.ansi4, t.ansi3, t.ansi6, t.ansi5, t.ansi2, t.ansi1, t.dim];

    // Activity: top 6 projects over the window, the rest as "other".
    const projTotals = {};
    for (const d of days) for (const [p, n] of Object.entries(u?.activity?.[d] ?? {})) projTotals[p] = (projTotals[p] ?? 0) + n;
    const top = Object.entries(projTotals).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([p]) => p);
    const projSeries = [...top.map((p, i) => [p, palette[i]]), ...(Object.keys(projTotals).length > top.length ? [["other", palette[6]]] : [])];
    const projValue = (d, p) => p === "other"
      ? Object.entries(u?.activity?.[d] ?? {}).filter(([k]) => !top.includes(k)).reduce((a, [, n]) => a + n, 0)
      : u?.activity?.[d]?.[p] ?? 0;
    const tokSeries = [["claude", t.ansi5], ["codex", t.ansi6], ["local", t.ansi3]];
    const tokOther = (d) => tokDay(d) - TOKEN_GROUPS.reduce((a, g) => a + (u?.tokens?.[d]?.[g] ?? 0), 0);
    if (days.some((d) => tokOther(d) > 0)) tokSeries.push(["other", t.dim]);
    const tokValue = (d, g) => (g === "other" ? tokOther(d) : u?.tokens?.[d]?.[g] ?? 0);

    const s = this.sys;
    const gh = this.gh;
    const loading = (what) => div().text_size(12).text_color(this.err[what] ? t.blocked : t.dim).child(this.err[what] ? `Error: ${this.err[what]}` : "Loading…");
    const turns7 = week(turnDay, 0), turnsPrev = week(turnDay, 7);
    const tokY = u ? tokDay(days[days.length - 2]) : 0;

    // ---- KPI row ----
    const kpis = h_flex().gap(12).flex_wrap()
      .child(this.kpi(t, "k-work", "Agents working", String(countOf(all, "working")), `of ${everyone(all).length} agents`, t.working,
        u && this.spark(t, days.slice(-14).map(turnDay), t.working)))
      .child(this.kpi(t, "k-need", "Needs you", String(countOf(all, "blocked")), `${countOf(all, "done")} done, unseen`, countOf(all, "blocked") ? t.blocked : t.accent))
      .child(this.kpi(t, "k-turns", "Turns · 7d", u ? fmt(turns7) : "…", u ? `${turnsPrev ? Math.round(((turns7 - turnsPrev) / turnsPrev) * 100) : 0}% vs previous 7d` : "", t.ansi6,
        u && this.spark(t, days.slice(-14).map(turnDay), t.ansi4)))
      .child(this.kpi(t, "k-gh", "Open PRs", gh ? (gh.error ? "!" : `${gh.prs.length}${gh.prs.length >= 100 ? "+" : ""}`) : "…", gh ? (gh.error ? "GitHub error, see the card" : `${gh.issues.length}${gh.issues.length >= 100 ? "+" : ""} open issues`) : "", gh?.error ? t.blocked : t.ansi4))
      .child(this.kpi(t, "k-cpu", "This machine", s ? `${s.cpu}%` : "…", s ? `CPU · load ${s.load.toFixed(1)} on ${s.cores} cores` : "", s && s.cpu >= 85 ? t.blocked : t.done))
      .child(this.kpi(t, "k-tok", "Tokens today", u ? fmt(tokDay(today)) : "…", u ? `${tokY ? Math.round(((tokDay(today) - tokY) / tokY) * 100) : 0}% vs yesterday` : "", t.ansi3,
        u && this.spark(t, days.slice(-14).map(tokDay), t.ansi3)));

    // ---- agents list ----
    const list = this.card(t, "c-agents", `Agents · ${all.length}`,
      v_flex().id("agents-scroll").gap(10).h(400).overflow_y_scrollbar().children(
        all.length === 0 ? [div().text_size(12).text_color(t.dim).child("No agents running.")] :
        STATUSES.filter((st) => by[st.id].length).map((st) =>
          v_flex().gap(2)
            .child(div().text_size(11).text_color(color[st.id]).font_weight(600).px(8).child(`${st.label} · ${by[st.id].length}`))
            .children(by[st.id].map((a) => this.agentRow(t, a, color[st.id]))))))
      .flex_1();

    // ---- charts ----
    const activity = this.card(t, "c-act", u ? `Activity · ${fmt(sum(projTotals))} turns · ${days.length} days` : "Activity",
      u ? this.bars(t, "act", days, projSeries, projValue, 150) : loading("usage"), u && this.legend(t, projSeries)).flex_1();
    const tokens = this.card(t, "c-tok", u ? `Tokens per day · ${fmt(days.reduce((a, d) => a + tokDay(d), 0))} · ${days.length} days` : "Tokens per day",
      u ? this.bars(t, "tok", days, tokSeries, tokValue, 110) : loading("usage"), u && this.legend(t, tokSeries)).flex_1();

    // ---- board: one column per Herdr status ----
    const board = this.card(t, "c-board", `Board · ${all.length} agents`,
      h_flex().gap(10).items_start().children(STATUSES.map((st) =>
        v_flex().flex_1().min_w(0).gap(6)
          .child(h_flex().gap(6).items_center()
            .child(div().w(7).h(7).rounded(4).bg(color[st.id]))
            .child(div().text_size(12).text_color(t.muted).child(`${st.label} ${by[st.id].length}`)))
          .children(by[st.id].slice(0, 6).map((a) =>
            v_flex().id(`bd-${a.address}`).bg(t.surface).border(1).border_color(t.border).rounded(8).p(8).gap(2)
              .hover((s) => s.border_color(color[st.id]).bg(t.hover)).cursor_pointer()
              .tooltip(`${a.address} · click to open`)
              .on_click(() => openAgent(a))
              .child(div().text_size(12).text_color(t.foreground).truncate().child(a.space_name))
              .child(div().text_size(11).text_color(t.dim).truncate().child(`${a.tab_name} · ${a.address} · ${ago(a.since)}`))))
          .when(by[st.id].length > 6, (el) => el.child(div().text_size(11).text_color(t.dim).child(`+${by[st.id].length - 6} more`))))))
      .flex_1();

    // ---- GitHub ----
    const repos = {};
    for (const i of gh?.issues ?? []) repos[i.repository] = (repos[i.repository] ?? 0) + 1;
    const github = this.card(t, "c-gh", !gh ? "GitHub" : gh.error ? "GitHub · error" : `GitHub · ${gh.prs.length} PRs open`,
      !gh ? loading("github") : [
        v_flex().id("gh-scroll").gap(2).h(190).overflow_y_scrollbar().children(gh.prs.slice(0, 30).map((p) =>
          h_flex().id(`pr-${p.repository}-${p.number}`).gap(8).px(6).py(3).rounded(6).items_center()
            .hover((s) => s.bg(t.hover)).cursor_pointer().tooltip(p.url)
            .when(!!openPr(p, this), (el) => el.on_click(openPr(p, this)))
            .child(div().flex_shrink_0().text_size(11).text_color(p.isDraft ? t.dim : t.done).child(p.isDraft ? "draft" : "open"))
            .child(div().flex_shrink_0().w(130).truncate().text_size(11).text_color(t.muted).child(`${p.repository}#${p.number}`))
            .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.foreground).child(p.title))
            .child(div().flex_shrink_0().text_size(11).text_color(t.dim).child(ago(Date.parse(p.updatedAt)))))),
        h_flex().gap(6).flex_wrap().children(Object.entries(repos).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([r, n]) =>
          div().px(8).py(2).rounded(10).bg(t.raised).text_size(11).text_color(t.muted).child(`${r} ${n}`))),
        ...(this.err.github ? [div().text_size(11).text_color(t.blocked).child(this.err.github)] : []),
      ]).flex_1();

    // ---- system ----
    const system = this.card(t, "c-sys", "System · this machine",
      !s ? loading("system") : [
        this.meter(t, "CPU", s.cpu),
        this.meter(t, "RAM", s.ram, `${s.ram_gb[0]} / ${s.ram_gb[1]} GB`),
        ...(s.vram_gb ? [this.meter(t, "VRAM", s.vram, `${s.vram_gb[0]} / ${s.vram_gb[1]} GB`)] : []),
        ...(s.battery ? [this.battery(t, s.battery)] : []),
        this.meter(t, "Disk (home)", s.disk),
        div().text_size(11).text_color(t.dim).child(`load ${s.load.toFixed(2)} · ${s.cores} cores`),
      ]);

    return v_flex().id("fleet-root").size_full().bg(t.canvas).p(16).pt(4).gap(12).overflow_y_scrollbar()
      .child(this.section(t, "01   /   Fleet overview", t.ansi6))
      .child(kpis)
      .child(h_flex().gap(12).items_start()
        .child(list)
        .child(v_flex().flex_1().gap(12).min_w(0).child(activity).child(tokens)))
      .child(this.section(t, "02   /   Missions & operations", t.ansi5))
      .child(this.missionCard(t))
      .child(board)
      .child(h_flex().gap(12).items_start().child(github)
        .child(v_flex().gap(12).w(340).flex_shrink_0().when(!noLimits(), (el) => el.child(this.card(t, "c-lim", "Plan limits", this.limitBars(t, false)))).child(system)))
      .child(this.section(t, "03   /   Session diagnostics", t.ansi3))
      .child(h_flex().gap(12).items_start().child(this.flightCard(t)).when(!noLimits(), (el) => el.child(v_flex().w(340).flex_shrink_0().child(this.runwayCard(t)))))
      .child(h_flex().gap(12).items_start().child(this.ttfcCard(t)).child(this.toolsCard(t)).child(this.cliffCard(t)))
      .child(h_flex().gap(12).items_start().child(this.roleCard(t)).child(this.cacheCard(t)))
      .child(h_flex().gap(12).items_start().child(this.strataCard(t)).child(this.quietCard(t)));
  }

  // ---- Stats-page panels from collect.py's missions, insights, strata and runway ----
  waiting(t, kind) {
    // A fixed word: collector stderr can carry paths or log text, so it never shows for the Stats kinds.
    return div().text_size(12).text_color(this.err[kind] ? t.blocked : t.dim).child(this.err[kind] ? "unavailable" : "Loading…");
  }

  empty(t, text) {
    return div().text_size(12).text_color(t.dim).child(text);
  }

  // A row of columns: [text, width or null for flex, color?].
  cells(t, id, cols, onClick, tip) {
    return h_flex().id(id).gap(8).px(6).py(3).rounded(6).items_center().text_size(12)
      .when(!!onClick, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).on_click(onClick))
      .when(!!tip, (el) => el.tooltip(tip))
      .children(cols.map(([text, w, c], i) => (w ? div().w(w).flex_shrink_0() : div().flex_1().min_w(0))
        .truncate().text_color(c ?? (i ? t.muted : t.foreground)).child(String(text))));
  }

  head(t, cols) {
    return h_flex().gap(8).px(6).py(4).rounded(4).bg(t.background).text_size(10).font_weight(600).text_color(t.muted)
      .children(cols.map(([text, w]) => (w ? div().w(w).flex_shrink_0() : div().flex_1().min_w(0)).child(text)));
  }

  // 1. Missions: one row per retained async run or workflow; expanded, a lane per worker on one clock.
  missionCard(t) {
    const M = this.extra.missions;
    const tone = { running: t.working, ok: t.done, failed: t.blocked, stale: t.ansi3 };
    const title = M ? `Mission flight recorder · ${M.missions.length} of ${M.total} missions · ${M.runs} retained runs` : "Mission flight recorder";
    if (!M) return this.card(t, "c-mis", title, this.waiting(t, "missions"));
    if (!M.missions.length) return this.card(t, "c-mis", title, this.empty(t, M.runs ? `${M.runs} retained runs, none of them a mission root yet.` : "No retained subagent runs in /tmp."));
    const rows = M.missions.map((m) => {
      const open = !!this.open[m.id];
      const a = agentIn(m.home);
      const head = h_flex().id(`mis-${m.id}`).gap(8).px(6).py(4).rounded(6).items_center().cursor_pointer().text_size(12)
        .hover((s) => s.bg(t.hover)).on_click((_e, cx) => { this.open[m.id] = !open; cx.notify(); })
        .tooltip(`${m.mode ?? "run"} ${m.id} · click to ${open ? "fold" : "show workers"}`)
        .child(svg(`mods/workspace-chrome/chevron-${open ? "down" : "right"}.svg`).size(10).text_color(t.accent))
        .child(div().w(7).h(7).rounded(4).flex_shrink_0().bg(tone[m.outcome]))
        .child(div().w(120).flex_shrink_0().text_color(t.foreground).truncate().child(m.cwd))
        .child(div().flex_1().min_w(0).truncate().text_color(t.muted).child(m.lanes.length ? `${m.lanes.length} worker${m.lanes.length === 1 ? "" : "s"} · ${[...new Set(m.lanes.map((l) => l.agent))].join(", ")}` : "no steps yet"))
        .child(div().flex_shrink_0().text_color(tone[m.outcome]).child(m.outcome))
        .child(div().w(70).flex_shrink_0().text_color(t.muted).child(fmt(m.tokens)))
        .child(div().w(60).flex_shrink_0().text_color(t.dim).child(m.start ? ago(m.start) : "–"));
      if (!open) return head;
      if (!m.lanes.length) return v_flex().gap(3).child(head)
        .child(div().pl(22).text_size(11).text_color(t.dim).child(`no steps yet · ${m.outcome}${m.start ? ` · started ${clock(m.start)}` : ""}`));
      const t0 = Math.min(...m.lanes.map((l) => l.start));
      const ends = m.lanes.map((l) => l.end ?? Date.now());
      const live = m.lanes.some((l) => l.outcome === "running");
      const t1 = Math.max(t0 + 1, ...ends, ...(live ? m.lanes.map((l) => l.deadline ?? 0) : []));
      const at = (x) => `${Math.max(0, Math.min(100, (100 * (x - t0)) / (t1 - t0)))}%`;
      const lanes = m.lanes.map((l, i) => {
        const tgt = agentIn(m.home);
        return h_flex().id(`lane-${m.id}-${i}`).gap(8).items_center().pl(22).text_size(11)
          .when(!!tgt, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).on_click(() => openAgent(tgt)))
          .tooltip([`${fmt(l.tokens)} tokens · peak context ${fmt(l.peak)}`, `folder ${l.cwd}`, `exit ${l.exit ?? "–"}`,
            tgt ? `click: open the parent agent ${tgt.address}` : "no live parent agent"].join("\n"))
          .child(div().w(220).flex_shrink_0().truncate().text_color(t.muted).child(`${l.agent} · ${dur(l.ms)} · ${l.outcome}`))
          .child(div().flex_1().h(14).relative().bg(t.raised).rounded(3)
            .child(div().absolute().top(0).h_full().left(at(l.start)).w(`${Math.max(0.5, ((l.end ?? Date.now()) - l.start) / (t1 - t0) * 100)}%`).rounded(3).bg(tone[l.outcome]))
            .when(!!l.deadline && l.deadline <= t1, (el) => el.child(div().absolute().top(0).h_full().w(2).left(`${Math.min(99.5, (100 * (l.deadline - t0)) / (t1 - t0))}%`).bg(t.ansi3))));
      });
      return v_flex().gap(3).child(head).children(lanes)
        .child(div().pl(22).text_size(10).text_color(t.dim).child(`${clock(t0)} → ${clock(t1)}${live ? " · yellow line: deadline" : ""}${a ? ` · parent ${a.address}` : ""}`));
    });
    return this.card(t, "c-mis", title, [
      v_flex().id("mis-scroll").gap(2).max_h(420).overflow_y_scrollbar().children(rows),
      this.legend(t, [["running", tone.running], ["ok", tone.ok], ["failed", tone.failed], ["stale", tone.stale]]),
    ]);
  }

  // 2. One Pi session's turns as markers on its own clock.
  flightCard(t) {
    const I = this.extra.insights;
    if (!I) return this.card(t, "c-fl", "Session flight recorder", this.waiting(t, "insights")).flex_1();
    const F = I.flights;
    const mine = I.focused?.[cwdOf(this.current()?.address)];
    if (!F.length && !mine) return this.card(t, "c-fl", "Session flight recorder", this.empty(t, "No Pi sessions today.")).flex_1();
    const all = mine && !F.some((x) => x.id === mine.id) ? [mine, ...F] : F; // the focused session, kept apart from today's
    const f = all.find((x) => x.id === this.flight) ?? mine ?? F[0];
    const tone = { user: t.foreground, tools: t.ansi6, model: t.ansi5, thinking: t.ansi4, compaction: t.ansi3, error: t.blocked, aborted: t.blocked };
    const label = { user: "your turn", tools: "tool calls", model: "model switch", thinking: "thinking change", compaction: "compaction", error: "error", aborted: "aborted" };
    const t0 = f.marks[0][0], t1 = Math.max(t0 + 1, f.marks[f.marks.length - 1][0]);
    const count = {};
    for (const [, k, n] of f.marks) count[k] = (count[k] ?? 0) + (k === "tools" ? n : 1);
    const pick = h_flex().gap(4).flex_wrap().children(all.map((x) => div().id(`fl-${x.id}`).px(8).py(2).rounded(10).text_size(11).cursor_pointer()
      .bg(x.id === f.id ? t.accent : t.raised).text_color(x.id === f.id ? t.accent_foreground : t.muted)
      .hover((s) => (x.id === f.id ? s : s.bg(t.hover))).tooltip(`${x.cwd ?? x.project} · ${x.model ?? "?"} · ${ago(x.last)} ago`)
      .on_click((_e, cx) => { this.flight = x.id; cx.notify(); }).child(x.project)));
    const track = div().h(26).w_full().relative().bg(t.raised).rounded(4)
      .children(f.marks.map(([ts, k, n], i) => div().id(`mk-${i}`).absolute().top(k === "user" ? 0 : 6).h(k === "user" ? 26 : 14).w(k === "tools" ? Math.min(10, 2 + n / 3) : 3)
        .left(`${(100 * (ts - t0)) / (t1 - t0)}%`).rounded(1).bg(tone[k] ?? t.dim)
        .tooltip(`${clock(ts)} · ${label[k] ?? k}${k === "tools" ? ` · ${n} calls` : ""}`)))
      .when(f.asks, (el) => el.child(div().absolute().right(0).top(0).h(26).w(6).rounded(2).bg(t.blocked).id("mk-ask").tooltip("ended on a question to you")));
    return this.card(t, "c-fl", `Session flight recorder · ${f.project}`, [
      pick,
      track,
      h_flex().justify_between().text_size(10).text_color(t.dim).child(clock(t0)).child(`${f.turns} turns · ${f.model ?? "?"}`).child(clock(t1)),
      this.legend(t, Object.keys(label).filter((k) => count[k]).map((k) => [`${label[k]} ${count[k]}`, tone[k]])
        .concat(f.asks ? [["unanswered question", t.blocked]] : [])),
    ]).flex_1();
  }

  // 3. Will each plan window last until it resets, at the pace since the last reset?
  runwayCard(t) {
    const R = this.extra.runway;
    if (!R) return this.card(t, "c-run", "Quota runway", this.waiting(t, "runway"));
    if (!R.length) return this.card(t, "c-run", "Quota runway", this.empty(t, "No limit readings yet; they are kept from each plan-limits read (every 30 min)."));
    return this.card(t, "c-run", "Quota runway", [
      ...R.map((r, i) => {
        const [text, c] = r.lasts === true ? ["lasts until reset", t.done] : r.lasts === false ? [`runs out ~${clock(r.outOfAt * 1000)}`, t.blocked]
          : [`no projection yet (${r.samples} reading${r.samples === 1 ? "" : "s"})`, t.dim];
        return this.cells(t, `run-${i}`, [[`${PROVIDER_NAME[r.provider] ?? r.provider} · ${r.label}${r.of > 1 ? ` (${r.n})` : ""}`, 140], [`${r.used}%`, 40, t.foreground], [text, null, c]],
          null, `resets in ${untilText(r.resetAt)} · ${r.samples} readings since the last reset`);
      }),
      div().text_size(10).text_color(t.dim).child("straight-line pace since the last reset"),
    ]);
  }

  // 4. Seconds from your message to the first visible reply.
  ttfcCard(t) {
    const I = this.extra.insights;
    const title = "Time to first content · observed delay · 7d";
    if (!I) return this.card(t, "c-ttfc", title, this.waiting(t, "insights")).flex_1();
    if (!I.ttfc.length) return this.card(t, "c-ttfc", title, this.empty(t, "No timed replies in 7 days.")).flex_1();
    const max = Math.max(1, ...I.ttfc.map((x) => x.p90));
    return this.card(t, "c-ttfc", title, [
      this.head(t, [["MODEL · THINKING", null], ["MEDIAN", 54], ["P90", 54], ["N", 40]]),
      ...I.ttfc.map((x, i) => v_flex().gap(1)
        .child(this.cells(t, `tt-${i}`, [[`${x.model} · ${x.thinking}`, null], [`${x.median}s`, 54, t.foreground], [`${x.p90}s`, 54], [x.n, 40, t.dim]]))
        .child(div().mx(6).h(3).relative().bg(t.raised).rounded(2)
          .child(div().absolute().top(0).h_full().w(`${(100 * x.p90) / max}%`).bg(alpha(t.ansi6, "55")).rounded(2))
          .child(div().absolute().top(0).h_full().w(`${(100 * x.median) / max}%`).bg(t.ansi6).rounded(2)))),
    ]).flex_1();
  }

  // 5. Tool calls and what failed: counts only.
  toolsCard(t) {
    const I = this.extra.insights;
    const title = "Tools and failures · 7d";
    if (!I) return this.card(t, "c-tools", title, this.waiting(t, "insights")).flex_1();
    const max = Math.max(1, ...I.tools.map((x) => x.calls));
    const E = I.errors;
    return this.card(t, "c-tools", title, [
      ...(I.tools.length ? I.tools.slice(0, 8).map((x, i) => v_flex().gap(1)
        .child(this.cells(t, `tl-${i}`, [[x.name, null], [`${fmt(x.calls)} calls`, 80], [x.failed ? `${x.failed} failed` : "", 70, t.blocked]]))
        .child(div().mx(6).h(3).bg(t.raised).rounded(2).child(div().h_full().w(`${(100 * x.calls) / max}%`).bg(t.ansi4).rounded(2))))
        : [this.empty(t, "No tool calls in 7 days.")]),
      div().text_size(10).font_weight(600).text_color(t.dim).child("ERRORS AND ABORTED TURNS BY MODEL"),
      ...(E.models.length ? E.models.slice(0, 5).map((x, i) => this.cells(t, `em-${i}`, [[x.model, null], [`${x.error} errors`, 70, x.error ? t.blocked : t.dim], [`${x.aborted} aborted`, 80, x.aborted ? t.ansi3 : t.dim]]))
        : [this.empty(t, "None.")]),
      div().text_size(10).font_weight(600).text_color(t.dim).child("BY PROJECT"),
      ...(E.projects.length ? E.projects.slice(0, 5).map((x, i) => this.cells(t, `ep-${i}`, [[x.project, null], [`${x.error + x.aborted} turns`, 70, t.muted], [`${x.failedTools} tools`, 80, x.failedTools ? t.blocked : t.dim]],
        null, `${x.error} errors · ${x.aborted} aborted · ${x.failedTools} failed tool results`)) : [this.empty(t, "None.")]),
    ]).flex_1();
  }

  // 6. Sessions that compact a lot or ended close to their context window.
  cliffCard(t) {
    const I = this.extra.insights;
    const title = "Context cliff · 7d";
    if (!I) return this.card(t, "c-cliff", title, this.waiting(t, "insights")).flex_1();
    if (!I.context.length) return this.card(t, "c-cliff", title, this.empty(t, "No compactions or near-full sessions in 7 days.")).flex_1();
    return this.card(t, "c-cliff", title, [
      this.head(t, [["SESSION", null], ["COMPACTIONS", 80], ["LAST CONTEXT", 100]]),
      ...I.context.map((c, i) => {
        const a = agentIn(c.cwd);
        return this.cells(t, `cl-${i}`, [[`${c.project} · ${c.id.slice(0, 8)}`, null], [c.compactions, 80, c.compactions ? t.ansi3 : t.dim],
          [c.pct != null ? `${fmt(c.context)} · ${c.pct}%` : fmt(c.context), 100, (c.pct ?? 0) >= 80 ? t.blocked : t.muted]],
          a ? () => openAgent(a) : null, `${c.model ?? "?"}${c.window ? ` · window ${fmt(c.window)}` : " · window unknown"}${a ? ` · click to open ${a.address}` : ""}`);
      }),
    ]).flex_1();
  }

  // 7. What a completed step of each subagent role takes.
  roleCard(t) {
    const M = this.extra.missions;
    const title = "Cost per role · completed steps";
    if (!M) return this.card(t, "c-role", title, this.waiting(t, "missions")).flex_1();
    if (!M.roles.length) return this.card(t, "c-role", title, this.empty(t, "No completed subagent steps retained.")).flex_1();
    return this.card(t, "c-role", title, [
      this.head(t, [["ROLE", null], ["STEPS", 50], ["MEDIAN TIME", 80], ["MEDIAN TOKENS", 96], ["PEAK CONTEXT", 90]]),
      ...M.roles.map((r, i) => this.cells(t, `rl-${i}`, [[r.agent, null], [r.steps, 50, t.dim], [dur(r.ms), 80, t.foreground], [fmt(r.tokens), 96, t.ansi3], [fmt(r.peak), 90, t.ansi6]])),
    ]).flex_1();
  }

  // 8. How much of the input came from the provider's cache.
  cacheCard(t) {
    const I = this.extra.insights;
    const title = "Cache economics · 14d";
    if (!I) return this.card(t, "c-cache", title, this.waiting(t, "insights")).flex_1();
    const { days, tokens } = I.cache;
    const kinds = [["input", t.ansi4], ["cacheRead", t.ansi6], ["cacheWrite", t.ansi5], ["output", t.ansi3]];
    const val = (d, k) => Object.values(tokens[d] ?? {}).reduce((a, g) => a + (g[k] ?? 0), 0);
    const by = {};
    for (const d of days) for (const [g, x] of Object.entries(tokens[d] ?? {})) {
      const y = (by[g] ??= { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, cost: 0 });
      for (const k in y) y[k] += x[k] ?? 0;
    }
    const groups = Object.entries(by).sort((a, b) => (b[1].input + b[1].cacheRead) - (a[1].input + a[1].cacheRead));
    const cost = groups.reduce((a, [, x]) => a + x.cost, 0);
    if (!groups.length) return this.card(t, "c-cache", title, this.empty(t, "No token usage in 14 days.")).flex_1();
    return this.card(t, "c-cache", title, [
      this.bars(t, "cache", days, kinds, val, 70),
      this.legend(t, kinds),
      this.head(t, [["PROVIDER", null], ["INPUT", 64], ["CACHE READ", 76], ["CACHE WRITE", 80], ["OUTPUT", 60], ["HIT", 44]]),
      ...groups.map(([g, x], i) => {
        const hit = x.input + x.cacheRead ? Math.round((100 * x.cacheRead) / (x.input + x.cacheRead)) : 0;
        return this.cells(t, `ch-${i}`, [[PROVIDER_LABEL[g] ?? g, null], [fmt(x.input), 64], [fmt(x.cacheRead), 76, t.ansi6], [fmt(x.cacheWrite), 80], [fmt(x.output), 60], [`${hit}%`, 44, t.foreground]],
          null, `cache hit share = cache read / (cache read + input)`);
      }),
      div().text_size(11).text_color(t.dim).child(cost > 0 ? `reported cost $${cost.toFixed(2)}` : "cost not reported"),
    ]).flex_1();
  }

  // 9. Local engine restarts and startup faults from its log; /health now.
  strataCard(t) {
    const S = this.extra.strata;
    const title = "Strata incidents";
    if (!S) return this.card(t, "c-strata", title, this.waiting(t, "strata")).flex_1();
    const h = S.health;
    if (!h && !S.starts && !S.events.length) return this.card(t, "c-strata", title, this.empty(t, "No Strata server or log found (optional).")).flex_1();
    const [now, c] = !h ? ["unreachable", t.blocked] : h.ok && h.loaded ? [`up · ${h.model ?? "model loaded"}`, t.done] : ["up · no model loaded", t.ansi3];
    return this.card(t, "c-strata", title, [
      h_flex().gap(8).items_center().child(div().w(8).h(8).rounded(4).bg(c)).child(div().text_size(12).text_color(c).child(`now: ${now}`))
        .child(div().text_size(11).text_color(t.dim).child("127.0.0.1:8090/health")),
      div().text_size(11).text_color(t.muted).child(`historical log: ${S.starts} engine starts · ${S.faults} startup faults`),
      ...(S.events.length ? S.events.slice().reverse().slice(0, 10).map((e, i) => this.cells(t, `st-${i}`,
        [[e.at ?? "?", 140, t.dim], [e.kind === "start" ? "engine started" : e.what, null, e.kind === "start" ? t.muted : t.blocked]]))
        : [this.empty(t, "No log entries.")]),
    ]).flex_1();
  }

  // 10. Open PRs nobody has touched for the longest.
  quietCard(t) {
    const gh = this.gh;
    const title = "PRs going quiet";
    if (!gh) return this.card(t, "c-quiet", title, this.waiting(t, "github")).flex_1();
    if (gh.error) return this.card(t, "c-quiet", title, this.empty(t, "GitHub unavailable, see the GitHub card.")).flex_1();
    const prs = gh.prs.filter((p) => !p.isDraft).sort((a, b) => Date.parse(a.updatedAt) - Date.parse(b.updatedAt)).slice(0, 8);
    return this.card(t, "c-quiet", title, [
      ...(prs.length ? prs.map((p, i) => this.cells(t, `qt-${i}`, [[`${p.repository}#${p.number}`, 130, t.muted], [p.title, null, t.foreground], [`quiet ${ago(Date.parse(p.updatedAt))}`, 80, t.ansi3]],
        openPr(p, this), p.url)) : [this.empty(t, "No open non-draft PRs.")]),
      div().text_size(10).text_color(t.dim).child(`oldest update first${gh.prs.length >= 100 ? " · among latest 100" : ""}`),
    ]).flex_1();
  }

  // Top bar: title, Work / Stats switch, counts, window buttons.
  renderBar() {
    const t = theme();
    const all = agents();
    // The stack's real page, else the last tab pressed.
    const page = stackActive(layout()) ?? shared(KEY_VIEW);
    const view = page === "stats" || page === "term" ? page : "work";
    const n = (st) => countOf(all, st);
    const w = appWindow();
    const lit = (id) => (id === "work" ? view !== "stats" : view === id); // a session tab shows on the Work layout
    const tab = (id, label) => div().id(`tab-${id}`).px(12).py(5).rounded(4).text_size(12).font_weight(600).cursor_pointer()
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation()) // the bar drags the window; a press here is a click
      .text_color(lit(id) ? t.background : t.muted)
      .when(lit(id), (el) => el.bg(t.ansi6)) // a gradient layer ignores rounded corners, so solid here
      .when(!lit(id), (el) => el.hover((s) => s.bg(t.hover).text_color(t.foreground)))
      .on_click(() => showView(id))
      .child(label);
    const chip = (st, label) => h_flex().gap(6).items_center().px(7).py(3).rounded(4)
      .bg(n(st) ? alpha(t[st], st === "blocked" ? "30" : "14") : t.surface)
      .child(div().text_size(11).text_color(n(st) ? t.foreground : t.muted).child(label))
      .child(div().text_size(13).font_weight(700).text_color(n(st) ? t[st] : t.muted).child(String(n(st))));
    return v_flex().size_full().bg(t.canvas)
      .child(h_flex().flex_1().items_center().justify_between().px(16).gap(12)
        .when(w?.platform === "macos" && !w.fullscreen, (el) => el.pl(84))
        .child(h_flex().flex_1().min_w(0).gap(14).items_center()
          .child(h_flex().flex_none().gap(3).items_center()
            .children([t.ansi6, t.accent, t.ansi5].map((ink, i) => div().w(3).h(9 + i * 5).rounded(1).bg(ink)))
            .child(div().ml(4).text_size(18).font_weight(800).text_color(t.foreground).child("FLEET")))
          .child(h_flex().gap(4).p(3).rounded(8).bg(t.surface).child(tab("work", "Work")).child(tab("stats", "Stats")))
          .child(this.spaceTabs(t)))
        .child(h_flex().flex_none().gap(6).items_center()
          .child(chip("blocked", "Needs you")).child(chip("working", "Working")).child(chip("done", "Done"))
          .child(this.button(t, "refresh", "Refresh limits", (cx) => this.refreshLimits(cx)))
          .child(this.button(t, "back", "Back to Herdr", () => run("layout.switch", { name: backLayout() })))
          .when(w?.buttons, (el) => el
            .child(this.button(t, "min", "−", () => run("window.minimize")))
            .child(this.button(t, "max", "□", () => run("window.maximize")))
            .child(this.button(t, "close", "×", () => run("window.close"))))))
      .child(div().h(2).w_full().relative().child(glow(t.accent, t.ansi6, 90)));
  }

  // The shown terminal's space, as tabs: click one to show it here, × closes, + starts one.
  spaceTabs(t) {
    const allPanes = panes();
    const curPane = allPanes.find((p) => p.terminal === this.current()?.address);
    const onTerminal = stackActive(layout()) === "term";
    const activeSpace = spaces().find((s) => s.active);
    const space = onTerminal ? activeSpace : spaces().find((s) => s.tabs.some((x) => x.id === curPane?.tab)) ?? activeSpace;
    if (!space) return div();
    const stop = (_e, cx) => cx.stop_propagation();
    const item = (c) => {
      const lead = allPanes.find((p) => p.tab === c.id && p.program?.agent) ?? allPanes.find((p) => p.tab === c.id && p.terminal);
      const on = onTerminal ? c.active : c.id === curPane?.tab, ink = on ? t.accent : t.muted, prog = lead?.program;
      return h_flex().id(`st-${c.id}`).gap(7).items_center().px(10).py(5).rounded(6).flex_none().text_size(12.5).cursor_pointer()
        .text_color(ink).when(on, (el) => el.bg(alpha(t.accent, "25")).font_medium()).when(!on, (el) => el.hover((s) => s.bg(t.hover).text_color(t.foreground)))
        .tooltip(`${space.name} · tab ${c.index}`)
        .on_mouse_down("left", stop)
        .on_click(() => { run("tab.select", { id: c.id }); if (lead?.program?.agent) openAgent({ address: lead.terminal }); else showView("term"); })
        .when(Boolean(prog?.icon), (el) => el.child(prog.tint ? svg(prog.icon).size(14).text_color(ink) : image(prog.icon).size(14)))
        .child(div().max_w(170).truncate().child(tabLabel(c, lead)))
        .when(c.status === "working", (el) => el.child(svg("mods/workspace-chrome/spinner.svg").size(12).text_color(t.working).spin(900)))
        .when(c.status === "blocked" || c.status === "done", (el) => el.child(div().size(6).rounded(3).bg(t[c.status])))
        .when(on, (el) => el.child(div().id(`st-close-${c.id}`).text_color(t.dim).hover((s) => s.text_color(t.foreground)).tooltip("Close tab")
          .on_mouse_down("left", stop).on_click((_e, cx) => { cx.stop_propagation(); run("tab.close", { id: c.id }); })
          .child(svg("mods/pane/close.svg").size(12))));
    };
    return h_flex().id("space-tabs").min_w(0).gap(2).items_center().overflow_x_scroll()
      .children(space.tabs.map(item))
      .child(div().id("st-new").size(24).flex_none().flex().items_center().justify_center().rounded(6).text_color(t.muted).cursor_pointer()
        .hover((s) => s.bg(t.hover).text_color(t.foreground)).tooltip("New tab").on_mouse_down("left", stop)
        .on_click((_e, cx) => { run("space.select", { id: space.id }); openOverlay({ mod: "new-menu", kind: "popup", width: 250, height: 512 }); this.showNew(cx); })
        .child(svg("mods/workspace-chrome/plus.svg").size(15)));
  }

  // Above the live session: who it is, what it runs, how full its context is.
  renderSession() {
    const t = theme();
    const a = this.current();
    const color = new Proxy({ blocked: t.blocked, working: t.working, done: t.done, idle: t.idle, error: t.blocked }, { get: (o, k) => o[k] ?? t.idle });
    const st = a ? statusOf(a) : null;
    const label = STATUSES.find((s) => s.id === st)?.label ?? "";
    const got = a && this.sessFor === a.address ? this.sess : null;
    const s = got?.error ? null : got; // no session file yet: show dashes, and the reason below
    const model = s?.model ?? "";
    const ctxMax = /\[1m\]|1m/i.test(model) ? 1e6 : /haiku/i.test(model) ? 2e5 : /^(cc\/)?claude/.test(model) ? 1e6 : /^(cx\/)?(gpt|codex)/.test(model) ? 4e5 : 131072;
    const ctxPct = s?.context ? Math.min(100, (s.context / ctxMax) * 100) : 0;
    const ink = "#ebe6ff";
    const caption = (k) => div().text_size(10).font_weight(600).text_color(t.muted).child(k);
    const stat = (k, v) => v_flex().flex_none().gap(2)
      .child(caption(k))
      .child(div().text_size(14).font_weight(600).text_color(ink).child(v));
    // A plain terminal tab has no agent: name its own space, not the last agent shown.
    const sp = spaces().find((x) => x.active), tb = sp?.tabs.find((c) => c.active);
    if (stackActive(layout()) === "term" && tb && !agents().some((x) => x.tab === tb.id))
      return v_flex().id("sess-root").size_full().bg(t.canvas).px(16).pt(12).pb(10).justify_center()
        .child(h_flex().gap(12).items_center()
          .child(div().w(12).h(12).rounded(6).bg(t.idle))
          .child(div().text_size(22).font_weight(700).text_color(t.foreground).child(sp.name))
          .child(div().text_size(13).text_color(t.muted).child(`${tb.name} · terminal`))
          .child(div().flex_1())
          .child(div().text_size(11).text_color(t.dim).child(sp.folder ?? "")));
    if (!a) return v_flex().size_full().bg(t.canvas).p(16).child(div().text_color(t.dim).child("No agents. Start one and it shows here."));
    const limits = !noLimits() ? this.headerLimits(t) : null;
    return v_flex().id("sess-root").size_full().min_w(0).bg(t.surface).px(16).pt(6).pb(6).gap(5)
      .child(h_flex().min_w(0).gap(9).items_center()
        .child(div().size(8).rounded(4).flex_shrink_0().bg(color[st]).when(st === "working", (el) => el.loop("opacity", { from: 0.35, to: 1, period: 1200 })))
        .child(div().min_w(0).truncate().tooltip(a.space_name).text_size(18).font_weight(700).text_color(ink).child(a.space_name))
        .child(div().flex_shrink_0().px(8).py(2).rounded(10).bg(alpha(color[st], "18")).text_size(11).font_weight(600).text_color(st === "idle" ? t.muted : color[st]).child(a.since ? `${label} · ${ago(a.since)}` : label))
        .child(div().min_w(0).truncate().text_size(13).text_color(t.muted).child(`Tab ${a.tab_name}${a.pane_name ? " · " + a.pane_name : ""}`))
        .child(div().flex_1())
        .child(div().min_w(0).truncate().text_size(11).text_color(t.muted).child(`${a.address} · ${cwdOf(a.address) ?? ""}`)))
      .child(h_flex().id("sess-metrics").w_full().min_w(0).overflow_x_scroll().gap(22).items_start()
        .child(stat("MODEL", model || (a.app ?? "?")))
        .child(stat("THINKING", s?.thinking ?? "–"))
        .child(v_flex().flex_1().min_w(176).gap(2)
          .child(caption("CONTEXT"))
          .child(h_flex().items_center().gap(10)
            .child(div().flex_1().h(6).bg(t.raised).rounded(3)
              .child(div().h_full().w(`${ctxPct}%`).relative().rounded(3).child(glow(t.ansi6, ctxPct > 80 ? t.blocked : t.accent, 90))))
            .child(div().flex_none().text_size(14).font_weight(600).text_color(ctxPct > 80 ? t.blocked : ink)
              .child(s?.context ? `${fmt(s.context)} · ${ctxPct.toFixed(0)}%` : "–"))))
        .child(stat("SESSION TOKENS", s ? fmt(s.tokens) : "–"))
        .child(stat("TURNS", s ? String(s.turns) : "–")))
      .when(Boolean(limits), (el) => el.child(limits))
      .child(div().id("sess-prompt").border_t(1).border_color(t.border).pt(2).text_size(12).line_height("18px").text_color(t.muted).truncate()
        .when(!!s?.prompt && a.app === "pi", (el) => el.cursor_pointer().hover((x) => x.text_color(t.foreground)).tooltip("Jump to this message").on_click(() => jumpToLast(a.address)))
        .child(s?.prompt ? `▸ ${s.prompt.replace(/\s+/g, " ")}` : got?.error ?? (SESSION_APPS.includes(a.app) ? "Loading session…" : `No session log for ${a.app ?? "this agent"}`)));
  }

  // Beside the session: every agent to switch between, plus the numbers that matter today.
  renderSide() {
    const t = theme();
    const all = agents();
    const cur = this.current();
    const color = new Proxy({ blocked: t.blocked, working: t.working, done: t.done, idle: t.idle, error: t.blocked }, { get: (o, k) => o[k] ?? t.idle });
    const u = this.usage, s = this.sys;
    const days = u?.days ?? [];
    const tokDay = (d) => sum(u?.tokens?.[d]);
    const today = days[days.length - 1];
    const mini = (k, v, c) => v_flex().flex_1().relative().p(8).rounded(6).border(1).border_color(alpha(c, "55")).bg(t.background).gap(2)
      .child(glow(alpha(c, "22"), alpha(t.background, "00"), 180))
      .child(div().text_size(10).font_weight(600).text_color(t.dim).child(k))
      .child(div().text_size(22).font_weight(700).text_color(c).child(v));
    const folded = shared(KEY_FOLDED) ?? {};
    const fold = (addr) => setShared(KEY_FOLDED, { ...folded, [addr]: !folded[addr] || undefined });
    // Tabs of one space share its name. The newest one is named and renamed by its own tab, so renaming it leaves the space (and the older session) alone.
    const later = (a) => !a.sub && all.some((x) => x.space === a.space && x.address !== a.address && (x.address.length - a.address.length || (x.address < a.address ? -1 : 1)) < 0);
    const spaceOfTab = (tab) => spaces().find((s) => s.tabs.some((c) => c.id === tab));
    const tb0 = spaces().find((s) => s.active)?.tabs.find((c) => c.active);
    const onShell = stackActive(layout()) === "term" && !!tb0 && !all.some((x) => x.tab === tb0.id); // viewing a plain terminal: no agent row is "current"
    const row = (a, kids = []) =>
      h_flex().id(`sd-${a.address}`).gap(8).items_center().px(8).py(6).rounded(6).cursor_pointer().when(a.sub || later(a), (el) => el.ml(18).py(4))
        .when(statusOf(a) === "blocked", (el) => el.bg(alpha(t.blocked, "20")))
        .when(a.address === cur?.address && !onShell, (el) => el.bg(t.selected).border(1).border_color(alpha(t.accent, "88")))
        .hover((x) => x.bg(t.hover))
        .tooltip(a.sub ? `${a.address} · show here` : `${a.address} · show here · right-click to rename`)
        .on_click(() => openAgent(a))
        .when(!a.sub, (el) => el.on_mouse_down("right", (_e, cx) => { cx.stop_propagation(); run(later(a) ? "tab.rename" : "space.rename", later(a) ? { id: a.tab } : { id: a.space }); }))
        .child(div().w(4).h(a.sub ? 10 : 15).rounded(2).flex_shrink_0().bg(color[statusOf(a)]))
        .child(harnessIcon(t, a))
        .child(div().flex_1().min_w(0).truncate().text_size(13).text_color(t.foreground).child(later(a) ? a.tab_name : a.space_name))
        .when(kids.length > 0, (el) => el.child(h_flex().id(`fold-${a.address}`).gap(3).items_center().px(5).py(1).rounded(4).flex_shrink_0()
          .bg(alpha(t.accent, "22")).hover((x) => x.bg(alpha(t.accent, "44")))
          .tooltip(folded[a.address] ? `Show ${kids.length} children` : `Hide ${kids.length} children`)
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .on_click((_e, cx) => { cx.stop_propagation(); fold(a.address); })
          .child(svg(`mods/workspace-chrome/chevron-${folded[a.address] ? "right" : "down"}.svg`).size(10).text_color(t.accent))
          .child(div().text_size(11).text_color(color[kids.some((k) => statusOf(k) === "blocked") ? "blocked" : kids.some((k) => statusOf(k) === "working") ? "working" : "idle"]).child(String(kids.length)))))
        .child(div().flex_shrink_0().text_size(11).text_color(t.dim).child(a.sub ? a.address : later(a) || a.tab_name === a.space_name ? ago(a.since) : `${a.tab_name} · ${ago(a.since)}`));
    // Plain terminals (no agent) in every space: click shows its tab on the terminal page.
    const live = new Set((frame?.rows ?? terminals()).filter((x) => x.state === "live" && !x.parent).map((x) => x.address)); // an exited shell leaves its pane behind
    const shells = panes().filter((p) => p.terminal && live.has(p.terminal) && !p.status && !p.program?.agent);
    const shellRow = (p, nested) => h_flex().id(`sh-${p.pane}`).gap(8).items_center().px(8).py(6).rounded(6).cursor_pointer().hover((x) => x.bg(t.hover))
      .when(nested, (el) => el.ml(18).py(4))
      .when(onShell && p.tab === tb0.id, (el) => el.bg(t.selected).border(1).border_color(alpha(t.accent, "88")))
      .tooltip(`${p.terminal} · show here`)
      .on_click(() => { const sp = spaces().find((s) => s.tabs.some((c) => c.id === p.tab)); if (sp && !sp.active) run("space.select", { id: sp.id }); run("tab.select", { id: p.tab }); showView("term"); }) // select the owning space first: the terminal page shows the active space's tab
      .child(div().w(7).h(7).rounded(4).flex_shrink_0().bg(t.idle))
      .child(svg("icons/shell.svg").size(13).text_color(t.muted).flex_none())
      .child(div().flex_1().min_w(0).truncate().text_size(13).text_color(t.foreground).child(p.name ?? p.program?.name ?? "Terminal"))
      .child(div().flex_shrink_0().text_size(11).text_color(t.dim).truncate().child((p.cwd ?? "").split("/").pop() || p.terminal));
    const spaceHasAgent = (p) => all.some((x) => x.space === spaceOfTab(p.tab)?.id && !later(x));
    const orphans = shells.filter((p) => !spaceHasAgent(p)); // spaces with no agent keep a Terminals list
    const shellRows = orphans.length ? [div().px(8).pt(8).pb(2).text_size(10).font_weight(600).text_color(t.dim).child(`TERMINALS · ${orphans.length}`), ...orphans.map((p) => shellRow(p))] : [];
    const rows = STATUSES.flatMap((st) => {
      const group = all.filter((a) => !later(a) && statusOf(a) === st.id).sort((a, b) => (b.since ?? 0) - (a.since ?? 0));
      if (!group.length) return [];
      const heading = this.section(t, `${st.label} · ${group.length}`, color[st.id]);
      return [heading, ...group.flatMap((a) => {
        const kids = [...subsOf(a), ...childTermsOf(a), ...all.filter((x) => later(x) && x.space === a.space)]; // worktree workers, then extra tabs of this space
        // A folded parent still shows a sub-agent that needs you.
        const own = shells.filter((p) => spaceOfTab(p.tab)?.id === a.space).map((p) => shellRow(p, true)); // its plain terminals nest under the space
        return [row(a, kids), ...kids.filter((k) => !folded[a.address] || statusOf(k) === "blocked").map((k) => row(k)), ...own];
      })];
    });
    return v_flex().id("side-root").size_full().overflow_y_scrollbar().bg(t.canvas).p(12).pl(4).gap(10)
      .child(h_flex().gap(8)
        .child(mini("NEEDS YOU", String(countOf(all, "blocked")), t.blocked))
        .child(mini("WORKING", String(countOf(all, "working")), t.working))
        .child(mini("TOKENS TODAY", u ? fmt(tokDay(today)) : "…", t.ansi3)))
      .when(everyone(all).some((a) => statusOf(a) === "blocked"), (el) => el.child(this.needsCard(t, everyone(all).filter((a) => statusOf(a) === "blocked"))))
      .child(this.card(t, "sd-agents", `Agents · ${all.length}`,
        // No height cap: the whole list shows, and the side column scrolls to reach the cards below.
        [v_flex().id("sd-scroll").gap(1).children(rows), ...shellRows],
        div().id("sd-new").w(22).h(22).flex().items_center().justify_center().rounded(6).cursor_pointer()
          .text_size(16).text_color(t.accent).hover((x) => x.bg(alpha(t.accent, "33")))
          .tooltip("New terminal in its own space")
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          // Its own space, so renaming it never renames another agent's space.
          .on_click((_e, cx) => { run("space.new", { focus: false }); this.showNew(cx); })
          .child("+")))
      .child(this.card(t, "sd-sys", "This machine",
        s ? [this.meter(t, "CPU", s.cpu), this.meter(t, "RAM", s.ram, `${s.ram_gb[0]} / ${s.ram_gb[1]} GB`),
          ...(s.battery ? [this.battery(t, s.battery)] : []),
          ...(s.vram_gb ? [this.meter(t, "VRAM", s.vram, `${s.vram_gb[0]} / ${s.vram_gb[1]} GB`)] : [])] : div().text_size(12).text_color(t.dim).child("Loading…")))
      .child(this.tokCard(t, u));
  }

  // The + menu starts terminals and agents in a tab of the main layout, out of sight here.
  // Show whatever new terminal appears in the next minute in the Work page's block.
  showNew(cx) {
    const before = new Set(terminals().map((x) => x.address));
    cx.spawn(async (cx) => {
      for (let i = 0; i < 120; i++) {
        await cx.sleep(500);
        const fresh = terminals().find((x) => !before.has(x.address) && x.state === "live" && !x.parent);
        if (fresh) {
          const tab = panes().find((p) => p.terminal === fresh.address)?.tab;
          if (fresh.status) { openAgent(fresh); return; }
          if (!tab) continue;
          const space = spaces().find((s) => s.tabs.some((c) => c.id === tab));
          if (space && !space.active) run("space.select", { id: space.id });
          run("tab.select", { id: tab });
          showView("term");
          return;
        }
      }
    });
  }

  button(t, id, label, onClick) {
    return div().id(`btn-${id}`).on_mouse_down("left", (_e, cx) => cx.stop_propagation()).px(9).py(4).rounded(4).border(1).border_color(id === "refresh" ? alpha(t.ansi6, "75") : t.border).text_size(12).text_color(id === "refresh" ? t.ansi6 : t.muted)
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).cursor_pointer()
      .on_click((_e, cx) => onClick(cx))
      .child(label);
  }
}
