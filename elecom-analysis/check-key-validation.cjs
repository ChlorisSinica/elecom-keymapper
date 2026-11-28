// Evaluate only the key constants, map and pure validation function in isolation.
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, 'extracted/dist/main.js'), 'utf8');
const start = source.indexOf('$="KB_A"');
const end = source.indexOf(',bi=!0', start);
if (start < 0 || end < 0) throw Error('Unsupported application bundle');
const validator = source.match(/function\(e\)\{var n=e\.indexOf\(" "\).*?return i===ui\.Launch\?t\.length>0:!!vi\.has\(t\)\}/);
if (!validator) throw Error('Validator not found');
const context = vm.createContext({});
vm.runInContext('var ' + source.slice(start, end) + ';', context, {timeout: 1000});
context.validate = vm.runInContext('(' + validator[0] + ')', context);
const results = [12,13,24].map(n => ({
  key: `F${n}`,
  inputMap: vm.runInContext(`li.has("F${n}")`, context),
  configAccepted: context.validate(`Down KB_F${n}`)
}));
// Confirm the minimal proposed correction on the isolated copy only.
vm.runInContext('for (let n=13;n<=24;n++) {li.set("F"+n,"KB_F"+n);vi.add("KB_F"+n)}', context);
for (const row of results) row.afterMapCorrection = context.validate(`Down KB_${row.key}`);
fs.writeFileSync(path.join(__dirname, 'key-validation.json'), JSON.stringify(results, null, 2));
console.log(results);
