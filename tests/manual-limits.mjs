import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
const src = readFileSync(process.argv[2] ?? 'mods/fleet/main.js','utf8');
const cache=new Map(), jobs=[],calls=[];
const ctx={spawn:f=>jobs.push(f(ctx))};
const {Fleet,planSnapshot}=vm.runInNewContext(src.replace(/^import .*$/gm,'').replace('export default class','class')+'\n;({Fleet,planSnapshot})',{View:class{},shared:k=>cache.get(k),setShared:(k,v)=>cache.set(k,v),exec:async(_,args)=>{
 calls.push(args[1]);return {code:0,stdout:JSON.stringify(args[1]==='limits'?{accounts:[{provider:'claude'}]}:{provider:'gemini',quotas:[{label:'5h',used:7},{label:'Weekly',used:2}]})};
}});
const f=new Fleet();f.loadLimits(ctx);await Promise.all(jobs);assert.deepEqual(calls,['limits']);
f.refreshLimits(ctx);await Promise.all(jobs);assert.equal(calls.filter(x=>x==='gemini').length,1);
cache.delete('fleet.limits');f.loadLimits(ctx);await Promise.all(jobs);assert.equal(calls.filter(x=>x==='gemini').length,1);
assert.equal(planSnapshot().accounts[1].quotas[0].used,7);assert.equal(planSnapshot().accounts[0].provider,'claude');
console.log('manual refresh and retention passed');
