const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../../apps/api/Synapsia.Api/wwwroot/index.html'), 'utf8');
const code = html.split('// BEGIN REPORT COMPARISON')[1].split('// END REPORT COMPARISON')[0];
const compare = vm.runInNewContext(code + '\ncompareReportTotals');
const compareSignature = vm.runInNewContext(code + '\ncompareReportSignature');
const compareRows = vm.runInNewContext(code + '\ncompareRowStatuses');

function report() {
  return { revisionId: 'rev', source: { id: 'source', sha256: 'hash' }, target: { schema: 'public', table: 'clients' },
    comparison: { examined: 5, absent: 3, conforming: 1, conflicting: 1, excluded: 2 }, rejectionThreshold: { detectedDistinct: 3 } };
}

test('compare les totaux de deux simulations de la même révision', () => {
  const before = report(), after = report();
  after.comparison.absent = 2; after.comparison.conforming = 2; after.rejectionThreshold.detectedDistinct = 2;
  const rows = compare(before, after);
  assert.equal(rows.length, 6);
  assert.equal(rows[1].before, 3);
  assert.equal(rows[1].after, 2);
  assert.equal(rows[5].before, 3);
  assert.equal(rows[5].after, 2);
});

test('distingue les empreintes partielles modifiées et non comparables', () => {
  const before = report(), after = report();
  assert.match(compareSignature(before, after), /non comparables/);
  before.targetSignature = { version: 1, algorithm: 'sha256', sha256: 'aaa' };
  after.targetSignature = { version: 1, algorithm: 'sha256', sha256: 'aaa' };
  assert.match(compareSignature(before, after), /aucun changement/);
  after.targetSignature.sha256 = 'bbb';
  assert.match(compareSignature(before, after), /changement détecté/);
  after.targetSignature.version = 2;
  assert.match(compareSignature(before, after), /non comparables/);
});

test('refuse la comparaison si la révision, la source ou la cible diffère', () => {
  const before = report();
  for (const change of [r => r.revisionId = null, r => r.revisionId = 'autre', r => r.source.sha256 = 'autre', r => r.source.id = 'autre', r => r.target.table = 'autre', r => r.target.schema = 'autre']) {
    const after = report(); change(after);
    assert.throws(() => compare(before, after), /même révision/);
  }
});

test('repère les changements par ligne même si les totaux sont identiques', () => {
  const result = compareRows(['absent', 'conforming', 'source_rejected'], ['conforming', 'absent', 'source_rejected'], 3);
  assert.equal(result.changed, 2);
  assert.equal(result.examples[0].logicalNumber, 1);
  assert.equal(result.examples[1].logicalNumber, 2);
  assert.throws(() => compareRows(['absent'], ['absent', 'conforming'], 2), /invalides/);
  assert.throws(() => compareRows(['absent'], ['inconnu'], 1), /invalides/);
});

test('limite les exemples sans tronquer le nombre de lignes modifiées', () => {
  const result = compareRows(Array(75).fill('absent'), Array(75).fill('conforming'), 75);
  assert.equal(result.changed, 75);
  assert.equal(result.examples.length, 50);
});
