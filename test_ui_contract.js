const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'Calculator_preview.html'),'utf8');
const scripts=[...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
assert.equal(scripts.length,2);
assert.equal(scripts[0].trim(),fs.readFileSync(path.join(__dirname,'tariff_engine.js'),'utf8').trim());
scripts.forEach(s=>new vm.Script(s));
console.log('PASS: standalone HTML embeds the identical engine; both scripts compile');
