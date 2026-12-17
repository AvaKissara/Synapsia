const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const html = fs.readFileSync(path.join(__dirname, '../../apps/api/Synapsia.Api/wwwroot/index.html'), 'utf8');
const code = html.split('// BEGIN MAPPING CHECK')[1].split('// END MAPPING CHECK')[0];
const check = vm.runInNewContext(code + '\ncheckMapping', { conversionLabel: value => value });
const table = { columns: [
  { name: 'client_id', type: 'bigint', nullable: false, generated: false, hasDefault: false },
  { name: 'name', type: 'text', nullable: false, generated: false, hasDefault: false },
] };

test('mapping valide sur les colonnes connues', () => {
  const result = check(table, ['client_id', 'name', '']);
  assert.equal(result.problems.length, 0);
  assert.equal(result.warnings.length, 0);
});

test('colonnes absentes, obligatoires et répétées', () => {
  const result = check(table, ['client_id', 'client_id', 'unknown']);
  assert.equal(result.problems.length, 3);
  assert.match(result.problems.join(' '), /obligatoire/);
  assert.match(result.problems.join(' '), /n’existe pas/);
});

test('types et défauts nécessitant une vérification', () => {
  const extra = { columns: [...table.columns,
    { name: 'value', type: 'numeric(19,2)', nullable: true, generated: false, hasDefault: false },
    { name: 'created', type: 'date', nullable: false, generated: false, hasDefault: true },
  ] };
  const result = check(extra, ['client_id', 'name', 'value']);
  assert.match(result.problems.join(' '), /pas pris en charge/);
  assert.match(result.warnings.join(' '), /valeur par défaut/);
});

test('date et booléen exigent une conversion explicite compatible', () => {
  const typed = { columns: [...table.columns,
    { name: 'day', type: 'date', nullable: false, generated: false, hasDefault: false },
    { name: 'active', type: 'boolean', nullable: false, generated: false, hasDefault: false },
  ] };
  const columns = ['client_id', 'name', 'day', 'active'];
  assert.equal(check(typed, columns, ['none', 'none', 'none', 'none']).problems.length, 2);
  assert.equal(check(typed, columns, ['none', 'none', 'date_yyyy_mm_dd', 'bool_true_false']).problems.length, 0);
  assert.equal(check(typed, columns, ['date_yyyy_mm_dd', 'none', 'date_yyyy_mm_dd', 'bool_true_false']).problems.length, 1);
});

test('décimal exige un séparateur explicite et des bornes compatibles', () => {
  const typed = { columns: [...table.columns, { name: 'price', type: 'numeric(5,2)', nullable: false, generated: false, hasDefault: false }] };
  const columns = ['client_id', 'name', 'price'];
  assert.equal(check(typed, columns, ['none', 'none', 'none']).problems.length, 1);
  assert.equal(check(typed, columns, ['none', 'none', 'decimal_dot']).problems.length, 0);
  assert.equal(check(typed, columns, ['none', 'none', 'decimal_comma']).problems.length, 0);
});
