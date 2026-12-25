const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const code = fs.readFileSync(path.join(__dirname, '../../apps/api/Synapsia.Api/wwwroot/local-api.js'), 'utf8');

test('les requêtes locales conservent leurs chemins, méthodes et corps', async () => {
  const calls = [], response = { ok: false, status: 409 };
  const api = vm.runInNewContext(code + '\nlocalApi', { fetch: async (url, options) => { calls.push({ url, options }); return response; } });
  const form = { synthetic: true }, payload = { sourceId: 'source', columns: ['id'] };
  assert.equal(await api.tables(), response);
  await api.checkValues(payload);
  await api.createRevision(payload);
  await api.revisions(); await api.revision('revision'); await api.reports(); await api.report('report');
  await api.observations('report'); await api.rejections('report'); await api.checkPreconditions('report');
  await api.uploadSource(form); await api.source('source');
  assert.deepEqual(calls.map(call => call.url), [
    '/api/local/target/tables', '/api/local/target/check-values', '/api/local/revisions', '/api/local/revisions',
    '/api/local/revisions/revision', '/api/local/reports', '/api/local/reports/report',
    '/api/local/reports/report/observations', '/api/local/reports/report/rejections',
    '/api/local/reports/report/check-preconditions', '/api/local/sources', '/api/local/sources/source',
  ]);
  for (const index of [1, 2]) {
    assert.equal(calls[index].options.method, 'POST');
    assert.equal(calls[index].options.headers['Content-Type'], 'application/json');
    assert.deepEqual(JSON.parse(calls[index].options.body), payload);
  }
  assert.equal(calls[9].options.method, 'POST');
  assert.equal(calls[10].options.method, 'POST');
  assert.equal(calls[10].options.body, form);
  assert.equal(calls[10].options.headers, undefined);
});

test('une erreur réseau reste disponible pour le code appelant', async () => {
  const api = vm.runInNewContext(code + '\nlocalApi', { fetch: async () => { throw new Error('network'); } });
  await assert.rejects(api.tables(), /network/);
});
