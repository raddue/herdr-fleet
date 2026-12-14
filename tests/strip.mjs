import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const src = readFileSync(process.argv[2] ?? 'mods/fleet/main.js', 'utf8');

// Supported GPUI builder methods observed in mods/fleet/main.js.
const ALLOWED_METHODS = new Set([
  'absolute', 'bg', 'border', 'border_color', 'border_t', 'child', 'children',
  'cursor_pointer', 'flex', 'flex_1', 'flex_none', 'flex_shrink_0', 'flex_wrap',
  'font_medium', 'font_weight', 'gap', 'h', 'h_full', 'hover', 'id',
  'items_center', 'items_end', 'items_start', 'justify_between', 'justify_center',
  'justify_end', 'left', 'line_height', 'loop', 'max_h', 'max_w', 'min_w',
  'ml', 'mr', 'mx', 'on_click', 'on_mouse_down', 'opacity', 'overflow_x_scroll',
  'overflow_y_scrollbar', 'p', 'pb', 'pl', 'pt', 'px', 'py', 'relative',
  'right', 'rounded', 'size', 'size_full', 'spin', 'text_color', 'text_size',
  'tooltip', 'top', 'truncate', 'w', 'w_full', 'when',
]);

function makeNode(tag) {
  const node = { _tag: tag, _id: null, _tooltip: null, _calls: [], _children: [] };
  const proxy = new Proxy(node, {
    get(target, prop) {
      if (prop in target) return target[prop];
      if (typeof prop === 'symbol') return undefined;
      assert.ok(ALLOWED_METHODS.has(prop), `Unsupported GPUI method called: .${String(prop)}()`);
      return (...args) => {
        if (prop === 'child') {
          if (args[0] !== undefined && args[0] !== null) target._children.push(args[0]);
          return proxy;
        }
        if (prop === 'children') {
          for (const c of args[0] ?? []) if (c !== undefined && c !== null) target._children.push(c);
          return proxy;
        }
        if (prop === 'when') {
          if (args[0]) args[1](proxy);
          return proxy;
        }
        if (prop === 'hover') {
          // Validate callback only calls supported GPUI methods.
          args[0](makeNode('hover-style'));
          return proxy;
        }
        if (prop === 'id') target._id = args[0];
        if (prop === 'tooltip') target._tooltip = args[0];
        target._calls.push([prop, args]);
        return proxy;
      };
    },
  });
  return proxy;
}

const textOf = (n) => {
  if (typeof n === 'string') return [n];
  if (!n || typeof n !== 'object') return [];
  return (n._children ?? []).flatMap(textOf);
};

const findAll = (n, pred, out = []) => {
  if (!n || typeof n !== 'object') return out;
  if (pred(n)) out.push(n);
  for (const c of n._children ?? []) findAll(c, pred, out);
  return out;
};

const hasCall = (n, name, arg) =>
  (n._calls ?? []).some(([k, a]) => k === name && (arg === undefined || a[0] === arg));

const makePath = () => {
  const p = {
    move_to: () => p,
    line_to: () => p,
    close: () => p,
    build: () => ({ kind: 'path' }),
  };
  return p;
};

function createHarness() {
  const cache = new Map();
  const calls = [];
  const theme = new Proxy({}, { get: (_t, k) => `#${String(k)}` });
  const agent = {
    address: 'a1',
    status: 'working',
    app: 'pi',
    space_name: 'herdr-fleet',
    tab_name: 'main',
    pane_name: null,
    since: Date.now() - 120_000,
  };
  const rows = [{ address: 'a1', cwd: '/tmp/herdr-fleet', state: 'live', status: 'working' }];
  const sandbox = {
    View: class {},
    div: () => makeNode('div'),
    h_flex: () => makeNode('h_flex'),
    v_flex: () => makeNode('v_flex'),
    svg: () => makeNode('svg'),
    image: () => makeNode('image'),
    PathBuilder: { fill: makePath },
    Background: { linear_gradient: () => ({ kind: 'grad' }) },
    window: { paint_path: () => makeNode('paint_path') },
    agents: () => [agent],
    terminals: () => rows,
    spaces: () => [],
    panes: () => [],
    theme: () => theme,
    run: () => {},
    exec: async (_bin, args) => {
      calls.push(args[1]);
      if (args[1] === 'limits') {
        return {
          code: 0,
          stdout: JSON.stringify({
            accounts: [
              {
                provider: 'claude',
                quotas: [
                  { label: '5h', used: 42, resetAt: new Date(Date.now() + 2 * 3600_000 + 15 * 60_000).toISOString() },
                  { label: 'Weekly', used: 18, resetAt: new Date(Date.now() + 4 * 86400_000 + 3 * 3600_000).toISOString() },
                  { label: 'Weekly sonnet', used: 12, resetAt: new Date(Date.now() + 4 * 86400_000).toISOString() },
                ],
                error: null,
              },
              {
                provider: 'codex',
                quotas: [
                  { label: 'Weekly', used: 31, resetAt: new Date(Date.now() + 3 * 86400_000 + 12 * 3600_000).toISOString() },
                ],
                error: null,
              },
            ],
            error: null,
          }),
        };
      }
      if (args[1] === 'gemini') {
        return {
          code: 0,
          stdout: JSON.stringify({
            provider: 'gemini',
            quotas: [
              { label: '5h', used: 7, resetAt: new Date(Date.now() + 4 * 3600_000 + 55 * 60_000).toISOString() },
              { label: 'Weekly', used: 2, resetAt: new Date(Date.now() + 6 * 86400_000 + 12 * 3600_000).toISOString() },
            ],
          }),
        };
      }
      return { code: 0, stdout: '{}' };
    },
    appHome: () => '/tmp/app',
    appWindow: () => ({ visible: true }),
    checking: () => false,
    layout: () => null,
    layouts: () => ['main', 'fleet'],
    shared: (k) => cache.get(k),
    setShared: (k, v) => cache.set(k, v),
    focused: () => ({ agent: 'a1' }),
    props: () => ({ part: 'session' }),
    openOverlay: () => {},
    Date,
    Math,
    Map,
    Set,
    Proxy,
    Object,
    Array,
    Number,
    String,
    Boolean,
    JSON,
    Error,
  };
  const api = vm.runInNewContext(
    src.replace(/^import .*$/gm, '').replace('export default class', 'class') + '\n;({ Fleet, planSnapshot })',
    sandbox,
  );
  return { ...api, cache, calls, theme, agent };
}

const future = (ms) => new Date(Date.now() + ms).toISOString();
const past = (ms) => new Date(Date.now() - ms).toISOString();

// 1. Dedicated compact strip grouped by provider (5h + Weekly together),
//    Gemini Weekly visible, reset times on hover + Stats (not inline), narrow-width GPUI layout.
{
  const { Fleet, cache, theme } = createHarness();
  cache.set('fleet.limits', {
    at: Date.now() - 5 * 60_000,
    error: null,
    accounts: [
      {
        provider: 'claude',
        quotas: [
          { label: '5h', used: 42, resetAt: future(2 * 3600_000 + 15 * 60_000) },
          { label: 'Weekly', used: 18, resetAt: future(4 * 86400_000 + 3 * 3600_000) },
          { label: 'Weekly sonnet', used: 12, resetAt: future(4 * 86400_000) },
        ],
        error: null,
      },
      {
        provider: 'codex',
        quotas: [
          { label: 'Weekly', used: 31, resetAt: future(3 * 86400_000 + 12 * 3600_000) },
        ],
        error: null,
      },
    ],
  });
  cache.set('fleet.manualGemini', {
    provider: 'gemini',
    at: Date.now() - 2 * 60_000,
    quotas: [
      { label: '5h', used: 7, resetAt: future(4 * 3600_000 + 55 * 60_000) },
      { label: 'Weekly', used: 2, resetAt: future(6 * 86400_000 + 12 * 3600_000) },
    ],
  });

  const view = new Fleet();
  view.part = 'session';
  const root = view.render();

  assert.equal(root._id, 'sess-root');
  // Title row must NOT contain hdr-limits; hdr-limits must be a direct dedicated child row of sess-root.
  const metrics = root._children.find(c => c?._id === 'sess-metrics');
  assert.ok(hasCall(metrics, 'w_full') && hasCall(metrics, 'items_start'));
  assert.ok(hasCall(metrics, 'overflow_x_scroll'));
  assert.deepEqual(metrics._children.map(c => textOf(c)[0]),
    ['MODEL', 'THINKING', 'CONTEXT', 'SESSION TOKENS', 'TURNS']);
  assert.ok(hasCall(metrics._children[2], 'flex_1'), 'context expands into spare width');
  const titleRow = root._children[0];
  assert.equal(findAll(titleRow, (n) => n._id === 'hdr-limits').length, 0, 'quotas must not sit inside the session title row');
  const strip = root._children.find((c) => c?._id === 'hdr-limits');
  assert.ok(strip, 'sess-root must have a dedicated hdr-limits strip row');

  // Narrow-width supported GPUI layout on the strip.
  assert.ok(hasCall(strip, 'w_full'), 'hdr-limits should span full width');
  assert.ok(hasCall(strip, 'min_w', 0), 'hdr-limits must allow shrinking via min_w(0)');
  assert.ok(hasCall(strip, 'overflow_x_scroll'), 'hdr-limits must support narrow widths via overflow_x_scroll()');

  // One grouped element per provider (Claude, Codex, Gemini) with 5h and Weekly together.
  assert.equal(strip._children.length, 3, 'strip should have one compact group per provider');
  const groupIds = new Set(strip._children.map((g) => g._id));
  assert.equal(groupIds.size, 3, 'each provider group must have a unique id');

  for (const g of strip._children) {
    assert.ok(hasCall(g, 'flex_none') || hasCall(g, 'flex_shrink_0'), 'provider groups must not crush on narrow widths');
  }

  const [claude, codex, gemini] = strip._children;
  const claudeTxt = textOf(claude);
  const codexTxt = textOf(codex);
  const geminiTxt = textOf(gemini);

  // Provider names appear once per group alongside both 5h and Weekly.
  assert.deepEqual(claudeTxt, ['Claude', '5h', '42%', 'Weekly', '18%']);
  assert.deepEqual(codexTxt, ['Codex', '5h', 'n/a', 'Weekly', '31%']);
  assert.deepEqual(geminiTxt, ['Gemini', '5h', '7%', 'Weekly', '2%']);

  // Available windows render progress fills; unavailable windows never render fake bars.
  assert.equal(findAll(claude, (n) => n._tag === 'paint_path').length, 2, 'Claude has 2 available window bars');
  assert.equal(findAll(codex, (n) => n._tag === 'paint_path').length, 1, 'Codex must not draw a bar for unavailable 5h');
  assert.equal(findAll(gemini, (n) => n._tag === 'paint_path').length, 2, 'Gemini has 2 available window bars');

  // Reset times are NOT shown inline in the compact strip.
  const stripInline = textOf(strip).join(' ');
  assert.ok(!stripInline.includes('↻') && !stripInline.includes('resets'), `reset times must not appear inline: ${stripInline}`);

  // Reset times ARE kept on hover tooltips, along with unavailable & manual notes.
  assert.match(claude._tooltip ?? '', /Claude/);
  assert.match(claude._tooltip ?? '', /5h: 42%.*resets 2h 15m/);
  assert.match(claude._tooltip ?? '', /Weekly: 18%.*resets 4d 3h/);

  assert.match(codex._tooltip ?? '', /Codex/);
  assert.match(codex._tooltip ?? '', /5h: unavailable/);
  assert.match(codex._tooltip ?? '', /Weekly: 31%.*resets 3d 12h/);

  assert.match(gemini._tooltip ?? '', /Gemini.*manual/);
  assert.match(gemini._tooltip ?? '', /5h: 7%.*resets 4h 55m/);
  assert.match(gemini._tooltip ?? '', /Weekly: 2%.*resets 6d 12h/);

  // Stats page keeps full reset times (including model-specific windows like Weekly sonnet).
  const statsRows = view.limitBars(theme, false);
  const statsText = statsRows.flatMap(textOf).join(' | ');
  assert.match(statsText, /Claude · 5h.*42%.*resets 2h 15m/);
  assert.match(statsText, /Claude · Weekly sonnet.*12%.*resets/);
  assert.match(statsText, /Codex · Weekly.*31%.*resets 3d 12h/);
  assert.match(statsText, /Gemini · Weekly · manual.*2%.*resets 6d 12h/);
}

// 2. Honest unavailable windows: partial expiry, full expiry, account error, invalid used, real 0%, top-level error.
{
  const { Fleet, cache, theme } = createHarness();
  cache.set('fleet.limits', {
    at: Date.now() - 60_000,
    error: null,
    accounts: [
      {
        provider: 'claude',
        quotas: [
          { label: '5h', used: 0, resetAt: future(3 * 3600_000) },
          { label: 'Weekly', used: null, resetAt: future(5 * 86400_000) },
        ],
        error: null,
      },
      {
        provider: 'codex',
        quotas: [],
        error: 'HTTP 401',
      },
    ],
  });
  // Gemini with expired 5h and valid Weekly.
  cache.set('fleet.manualGemini', {
    provider: 'gemini',
    at: Date.now() - 6 * 3600_000,
    quotas: [
      { label: '5h', used: 99, resetAt: past(60_000) },
      { label: 'Weekly', used: 14, resetAt: future(5 * 86400_000) },
    ],
  });

  const view = new Fleet();
  view.part = 'session';
  const strip = view.headerLimits(theme);
  const [claude, codex, gemini] = strip._children;

  // Real 0% stays 0% (with its bar); invalid null used becomes n/a (no bar, not 0% or NaN%).
  assert.deepEqual(textOf(claude), ['Claude', '5h', '0%', 'Weekly', 'n/a']);
  assert.equal(findAll(claude, (n) => n._tag === 'paint_path').length, 1, 'real 0% draws a bar while invalid null used does not');
  assert.match(claude._tooltip ?? '', /5h: 0%.*resets/);
  assert.match(claude._tooltip ?? '', /Weekly: unavailable/);

  // Errored provider is NOT silently dropped; both windows show n/a (no bars) and tooltip carries error.
  assert.deepEqual(textOf(codex), ['Codex', '5h', 'n/a', 'Weekly', 'n/a']);
  assert.equal(findAll(codex, (n) => n._tag === 'paint_path').length, 0, 'errored provider draws no quota bars');
  assert.match(codex._tooltip ?? '', /HTTP 401/);

  // Stats limitBars also handles invalid null used and manual-only snapshots honestly.
  const statsEdge = view.limitBars(theme, false).flatMap(textOf).join(' | ');
  assert.match(statsEdge, /Claude · Weekly.*unavailable/);
  assert.match(statsEdge, /Codex: HTTP 401/);
  assert.ok(!statsEdge.includes('NaN%'), 'Stats must never render NaN%');

  // Partially expired manual Gemini shows expired 5h as n/a (never stale 99%) and keeps valid Weekly.
  assert.deepEqual(textOf(gemini), ['Gemini', '5h', 'n/a', 'Weekly', '14%']);
  assert.ok(!textOf(gemini).includes('99%'), 'expired 5h must not display stale percentage');
  assert.match(gemini._tooltip ?? '', /5h: unavailable/);
  assert.match(gemini._tooltip ?? '', /Weekly: 14%.*resets/);

  // Fully expired manual Gemini stays visible honestly with refresh hint in tooltip.
  cache.set('fleet.manualGemini', {
    provider: 'gemini',
    at: Date.now() - 10 * 86400_000,
    quotas: [
      { label: '5h', used: 50, resetAt: past(9 * 86400_000) },
      { label: 'Weekly', used: 80, resetAt: past(2 * 86400_000) },
    ],
  });
  const stripExpired = view.headerLimits(theme);
  const geminiExpired = stripExpired._children[2];
  assert.deepEqual(textOf(geminiExpired), ['Gemini', '5h', 'n/a', 'Weekly', 'n/a']);
  assert.match(geminiExpired._tooltip ?? '', /Refresh limits for current usage/);

  // Top-level limits error without accounts shows honest unavailable pill.
  cache.delete('fleet.manualGemini');
  cache.set('fleet.limits', { at: Date.now(), accounts: [], error: 'connection refused' });
  const stripErr = view.headerLimits(theme);
  assert.ok(stripErr, 'top-level error should render an honest unavailable strip');
  assert.match(textOf(stripErr).join(' '), /unavailable/i);
  assert.match(stripErr._children[0]._tooltip ?? '', /connection refused/);
}

// 3. Manual-only Gemini preserved (offline control): bar init + timer ticks + loadLimits never call gemini.
{
  const { Fleet, cache, calls, theme } = createHarness();
  const jobs = [];
  const timers = [];
  const cx = {
    spawn: (fn) => jobs.push(fn(cx)),
    timer: { every: (_ms, fn) => timers.push(fn) },
  };
  const bar = new Fleet();
  bar.init({ part: 'bar' }, cx);
  await Promise.all(jobs.splice(0));
  // Simulate 30m expiry and periodic bar timer ticks.
  cache.set('fleet.limits', { ...cache.get('fleet.limits'), at: 0 });
  for (const tick of timers) tick(cx);
  await Promise.all(jobs.splice(0));
  assert.equal(calls.filter((x) => x === 'gemini').length, 0, 'init and timer ticks must never auto-call gemini');
  assert.equal(calls.filter((x) => x === 'limits').length, 2, 'bar init and expired timer tick both refresh 9router limits');

  const f = new Fleet();
  f.part = 'session';
  const stripBefore = f.headerLimits(theme);
  assert.equal(stripBefore._children.length, 2, 'only 9router providers appear before manual Gemini refresh');

  bar.refreshLimits(cx);
  await Promise.all(jobs.splice(0));
  assert.equal(calls.filter((x) => x === 'gemini').length, 1, 'refreshLimits triggers manual gemini fetch');

  const stripAfter = f.headerLimits(theme);
  assert.equal(stripAfter._children.length, 3, 'manual Gemini appears after refreshLimits');
  assert.deepEqual(textOf(stripAfter._children[2]), ['Gemini', '5h', '7%', 'Weekly', '2%']);

  // Reloading 9router limits (even if 9router also reports gemini-cli) retains single manual Gemini.
  cache.set('fleet.limits', {
    at: Date.now(),
    error: null,
    accounts: [
      { provider: 'claude', quotas: [{ label: '5h', used: 42, resetAt: future(3600_000) }], error: null },
      { provider: 'gemini-cli', quotas: [{ label: '5h', used: 99, resetAt: future(3600_000) }], error: null },
    ],
  });
  const stripDedup = f.headerLimits(theme);
  assert.equal(stripDedup._children.length, 2, 'manual Gemini replaces 9router gemini-cli without duplication');
  assert.deepEqual(textOf(stripDedup._children[1]), ['Gemini', '5h', '7%', 'Weekly', '2%']);

  cache.delete('fleet.limits');
  f.loadLimits(cx);
  await Promise.all(jobs.splice(0));
  assert.equal(calls.filter((x) => x === 'gemini').length, 1, 'loadLimits reload must not re-call gemini');
  assert.deepEqual(textOf(f.headerLimits(theme)._children[2]), ['Gemini', '5h', '7%', 'Weekly', '2%']);

  // Manual-only Stats footer does not print broken "read  ago" when L.at is absent.
  cache.delete('fleet.limits');
  const manualOnlyStats = f.limitBars(theme, false).flatMap(textOf).join(' | ');
  assert.ok(!manualOnlyStats.includes('read  ago'), `unexpected empty read age: ${manualOnlyStats}`);

  cache.set('fleet.limits', { accounts: [], absent: true });
  assert.ok(findAll(f.render(), n => n._id === 'hdr-limits').length, 'manual Gemini survives absent router');
  cache.set('fleet.limits', { accounts: [{provider: 'codex', quotas: [{label: 'Monthly', used: 38}]}] });
  assert.deepEqual(textOf(f.headerLimits(theme)._children[0]), ['Codex', 'Monthly', '38%']);
  // Without any source the strip stays hidden.
  cache.delete('fleet.manualGemini');
  cache.set('fleet.limits', { accounts: [], error: null, absent: true });
  const rootAbsent = f.render();
  assert.equal(findAll(rootAbsent, (n) => n._id === 'hdr-limits').length, 0, 'absent limits hides strip');
}

// 4. Multiple accounts for the same provider get distinct labels and unique ids.
{
  const { Fleet, cache, theme } = createHarness();
  cache.set('fleet.limits', {
    at: Date.now(),
    error: null,
    accounts: [
      { provider: 'claude', quotas: [{ label: '5h', used: 10, resetAt: future(3600_000) }], error: null },
      { provider: 'claude', quotas: [{ label: '5h', used: 60, resetAt: future(3600_000) }], error: null },
    ],
  });
  const f = new Fleet();
  const strip = f.headerLimits(theme);
  assert.equal(strip._children.length, 2);
  assert.notEqual(strip._children[0]._id, strip._children[1]._id);
  assert.deepEqual(textOf(strip._children[0]), ['Claude (1)', '5h', '10%', 'Weekly', 'n/a']);
  assert.deepEqual(textOf(strip._children[1]), ['Claude (2)', '5h', '60%', 'Weekly', 'n/a']);
}

console.log('strip regression tests passed');
