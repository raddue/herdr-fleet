const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

// Exercise the actual sidebar selectors without loading the Herdr-only module.
const source = fs.readFileSync(`${__dirname}/main.js`, 'utf8');
const selectors = source.slice(source.indexOf('let frame;'), source.indexOf('// Herdr shows a finished Pi'));

test('live plain child terminals appear under their parent without affecting agent counts', () => {
  const terminals = () => [
    { address: 'worker', parent: 'orch', state: 'live', status: 'working', name: 'worker' },
    { address: 'shell', parent: 'orch', state: 'live', name: 'build shell', agent: 'bash' },
    { address: 'unnamed', parent: 'orch', state: 'live' },
    { address: 'finished', parent: 'orch', state: 'exited' },
    { address: 'other', parent: 'other-orch', state: 'live' },
  ];
  const result = vm.runInNewContext(`${selectors}\n({ agents: subsOf({address: 'orch', space_name: 'Orch'}), terms: childTermsOf({address: 'orch', space_name: 'Orch'}) })`, { terminals });
  assert.deepEqual(Array.from(result.agents, x => x.address), ['worker']);
  assert.deepEqual(Array.from(result.terms, x => x.address), ['shell', 'unnamed']);
  assert.equal(result.terms[0].space_name, 'build shell');
  assert.equal(result.terms[1].space_name, 'unnamed');
  assert.equal(result.terms[0].status, 'idle');
  assert.equal(result.terms[0].sub, true);
  assert.equal(result.terms[0].term, true);
});
