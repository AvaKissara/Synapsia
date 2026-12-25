const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../../apps/api/Synapsia.Api/wwwroot/index.html'), 'utf8');
const code = 'async function checkValues(event)' + html.split('async function checkValues(event)')[1].split("document.getElementById('check-values').addEventListener")[0];
const api = fs.readFileSync(path.join(__dirname, '../../apps/api/Synapsia.Api/wwwroot/local-api.js'), 'utf8');

for (const action of ['check-values', 'compare-target', 'create-report']) {
  test(`${action} envoie la clé sélectionnée et affiche le résultat`, async () => {
    const key = { name: 'clients_pkey', kind: 'primary', columns: ['client_id'] };
    const result = { textContent: '', children: [], replaceChildren() { this.children = []; this.textContent = ''; }, append(child) { this.children.push(child); } };
    const elements = { 'value-check-result': result, 'target-table': { value: 'public.clients' }, 'reject-threshold': { valueAsNumber: 0 } };
    const requests = [], shown = [];
    const context = {
      activeSource: { id: 'source', inspection: { recordCount: 1 } }, activeRevision: { id: 'revision' },
      tableSelect: { value: '0' }, keySelect: { disabled: false }, discoveredTables: [{ schema: 'public', name: 'clients' }],
      mappingRows: { querySelectorAll: () => [{ value: 'client_id' }] },
      currentConversions: () => ['none'], currentTransforms: () => ['none'], currentKey: () => key,
      revisionMatches: () => true, clearReport: () => {}, showReport: report => shown.push(report), loadReports: () => {},
      history: { replaceState() {} },
      document: { getElementById: id => elements[id], createElement: () => ({ textContent: '', append() {} }) },
      fetch: async (_url, options) => {
        requests.push(JSON.parse(options.body));
        return { ok: true, json: async () => ({
          report: { id: 'rapport' }, comparison: { examined: 1, absent: 1, conforming: 0, conflicting: 0, excluded: 0, examples: [] },
          recordCount: 1, invalidRows: 0, errors: [], keyCheck: { status: 'checked', duplicateGroups: 0, duplicateRows: 0, invalidKeyRows: 0, groups: [] },
        }) };
      },
    };
    const checkValues = vm.runInNewContext(api + '\n' + code + '\ncheckValues', context);
    await checkValues({ currentTarget: { id: action } });
    assert.equal(requests.length, 1, result.textContent);
    assert.deepEqual(requests[0].key, key);
    assert.equal(requests[0].createReport, action === 'create-report');
    assert.doesNotMatch(result.textContent, /Cannot access|before initialization/);
    if (action === 'create-report') assert.equal(shown.length, 1);
    else assert.ok(result.children.length > 0);
  });
}
