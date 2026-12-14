import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import vm from 'node:vm';

// Run Fleet's synchronous render dispatch without a graphical host.
const source = readFileSync(process.argv[2] ?? 'mods/fleet/main.js', 'utf8');
const parents = Array.from({length: 100}, (_, i) => ({address: 'p'+i, app:'pi', status:'idle'}));
const rows = parents.map(p => ({...p, cwd:p.address, state:'live'}));
rows.push({address:'child', parent:'p0', status:'working', state:'live'},
          {address:'gone', parent:'p1', status:'working', state:'finished'});
let reads = 0;
const api = vm.runInNewContext(source.replace(/^import .*$/gm,'').replace('export default class','class') +
  '\n;({Fleet,statusOf,subsOf,countOf})', {View:class {}, terminals:()=>{reads++;return rows;},
  shared:k=>({'fleet.asks':{p2:true},'fleet.subruns':{p3:1}})[k]});
const view = new api.Fleet();
view.part = 'bar';
view.renderBar = () => {
  const counts = ['working','blocked','idle'].map(s=>parents.filter(p=>api.statusOf(p)===s).length);
  return [...counts,api.countOf(parents,'working'),api.subsOf(parents[0]).length];
};
assert.deepEqual(view.render(),[2,1,97,1,1]);
assert.equal(reads,1);
rows.pop();rows.pop();
assert.deepEqual(view.render(),[1,1,98,0,0]);
assert.equal(reads,2);
