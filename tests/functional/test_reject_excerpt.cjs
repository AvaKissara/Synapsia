const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../../apps/api/Synapsia.Api/wwwroot/index.html'), 'utf8');
const code = html.split('// BEGIN REJECT EXCERPT')[1].split('// END REJECT EXCERPT')[0];
const csv = vm.runInNewContext(code + '\nrejectExcerptCsv');
const fullCsv = vm.runInNewContext(code + '\nrejectDetailsCsv');
const fullJson = vm.runInNewContext(code + '\nrejectDetailsJson');

test('extrait les motifs sans valeurs et conserve les chevauchements', () => {
  const report = {
    revisionId: 'rev-1',
    values: { errors: [{ logicalNumber: 2, reasons: [{ reason: 'integer_format', source: 'id', target: 'client_id', value: 'DONNEE_PRIVEE' }] }] },
    key: { groups: [{ logicalNumbers: [2, 8], count: 100 }] },
    comparison: { examples: [{ logicalNumber: 9, status: 'conflicting', differingColumns: ['nom', 'mail'] }, { logicalNumber: 10, status: 'absent' }] },
  };
  const result = csv(report);
  assert.ok(result.startsWith('\ufeff"ligne","code_motif"'));
  assert.match(result, /"2","integer_format","id","client_id","rev-1","extrait_limite"/);
  assert.match(result, /"2","duplicate_key"/);
  assert.match(result, /"8","duplicate_key"/);
  assert.match(result, /"9","target_conflict","","nom"/);
  assert.match(result, /"9","target_conflict","","mail"/);
  assert.doesNotMatch(result, /DONNEE_PRIVEE|"10","target_conflict"/);
  assert.equal(result.split('\r\n').length - 1, 6);
});

test('protège les cellules de formule et échappe les guillemets', () => {
  const report = { revisionId: '=rev', values: { errors: [{ logicalNumber: 1, reasons: [
    { reason: 'format', source: '  =SOMME(1;1)', target: 'a"b' },
    { reason: 'format', source: '\t@commande', target: '\n+1' },
  ] }] }, key: { groups: [] }, comparison: { examples: [] } };
  const result = csv(report);
  assert.ok(result.includes('"\'  =SOMME(1;1)"'));
  assert.ok(result.includes('"a""b"'));
  assert.ok(result.includes('"\'\t@commande"'));
  assert.ok(result.includes('"\'\n+1"'));
  assert.ok(result.includes('"\'=rev"'));
});

test('accepte les anciens constats sans liste de colonnes divergentes', () => {
  const report = { revisionId: null, values: { errors: [] }, key: { groups: [] },
    comparison: { examples: [{ logicalNumber: 3, status: 'conflicting' }] } };
  assert.match(csv(report), /"3","target_conflict","","","","extrait_limite"/);
});

test('exporte tous les motifs conservés en protégeant les cellules', () => {
  const details = Array.from({ length: 120 }, (_, index) => ({ logicalNumber: index + 1, code: 'integer_format', source: '=id', target: 'id' }));
  const result = fullCsv({ revisionId: 'rev' }, details);
  assert.equal(result.split('\r\n').length - 1, 121);
  assert.match(result, /"120","integer_format","'=id","id","rev","controles_partiels"/);
});

test('export JSON structuré lié au rapport, sans valeurs brutes', () => {
  const report = { id: 'report', revisionId: 'revision', generatedAtUtc: '2026-01-01T00:00:00Z', source: { id: 'source', sha256: 'digest' },
    target: { schema: 'public', table: 'clients' }, rejectionDetails: { count: 3, rejectedRows: 2 } };
  const details = [{ logicalNumber: 1, code: 'integer_format', source: 'id', target: 'id', value: 'DONNEE_PRIVEE' },
    { logicalNumber: 1, code: 'duplicate_key', source: null, target: null },
    { logicalNumber: 3, code: 'target_conflict', source: null, target: 'name' }];
  const text = fullJson(report, details), result = JSON.parse(text);
  assert.equal(result.scope, 'controles_partiels');
  assert.equal(result.reportId, 'report');
  assert.equal(result.revisionId, 'revision');
  assert.equal(result.rejectedRows, 2);
  assert.equal(result.reasonCount, 3);
  assert.equal(result.rejections.length, 3);
  assert.doesNotMatch(text, /DONNEE_PRIVEE/);
  assert.throws(() => fullJson({ ...report, rejectionDetails: { count: 2, rejectedRows: 2 } }, details), /incohérents/);
  assert.throws(() => fullJson({ ...report, rejectionDetails: { count: 3, rejectedRows: 3 } }, details), /incohérents/);
});

test('export JSON sans rejet conserve les compteurs à zéro', () => {
  const report = { id: 'report', revisionId: null, generatedAtUtc: '2026-01-01T00:00:00Z', source: { id: 'source', sha256: 'digest' },
    target: { schema: 'public', table: 'clients' }, rejectionDetails: { count: 0, rejectedRows: 0 } };
  const result = JSON.parse(fullJson(report, []));
  assert.equal(result.revisionId, null);
  assert.deepEqual(result.rejections, []);
});
