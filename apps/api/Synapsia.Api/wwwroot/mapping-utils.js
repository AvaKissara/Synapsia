function conversionLabel(code) { return ({ date_yyyy_mm_dd: 'date AAAA-MM-JJ', bool_true_false: 'booléen true/false', decimal_dot: 'décimal avec point', decimal_comma: 'décimal avec virgule', none: 'aucune' })[code || 'none'] || 'non reconnue'; }

function checkMapping(table, columns, conversions = null) {
  const problems = [], warnings = [], selected = columns.filter(Boolean), byName = new Map(table.columns.map(column => [column.name, column]));
  if (!selected.length) problems.push('Associez au moins une colonne source.');
  if (new Set(selected).size !== selected.length) problems.push('Une colonne cible ne peut être utilisée qu’une fois.');
  for (const name of selected) {
    const column = byName.get(name);
    if (!column) { problems.push(`La colonne « ${name} » n’existe pas dans la table sélectionnée.`); continue; }
    if (column.generated) problems.push(`La colonne « ${name} » est générée ou une identité ; son alimentation n’est pas prise en charge ici.`);
    const numeric = /^numeric\((\d+),(\d+)\)$/.exec(column.type);
    if (conversions) { const choice = conversions[columns.indexOf(name)]; const expected = column.type === 'date' ? 'date_yyyy_mm_dd' : column.type === 'boolean' ? 'bool_true_false' : 'none'; if (numeric ? !['decimal_dot', 'decimal_comma'].includes(choice) : choice !== expected) problems.push(numeric ? `Choisissez le séparateur décimal pour la colonne « ${name} ».` : `Choisissez la conversion « ${conversionLabel(expected)} » pour la colonne « ${name} ».`); }
    const supported = ['text', 'integer', 'bigint', 'boolean', 'date'].includes(column.type) || /^character varying\(\d+\)$/.test(column.type) || (numeric && Number(numeric[1]) >= 1 && Number(numeric[1]) <= 18 && Number(numeric[2]) <= 6 && Number(numeric[2]) <= Number(numeric[1]));
    if (!supported) problems.push(`Le type « ${column.type} » de « ${name} » n’est pas pris en charge par ce contrôle.`);
  }
  for (const column of table.columns) {
    if (selected.includes(column.name) || column.nullable) continue;
    if (column.hasDefault || column.generated) warnings.push(`La colonne obligatoire « ${column.name} » n’est pas mappée ; sa génération ou sa valeur par défaut reste à vérifier.`);
    else problems.push(`La colonne obligatoire « ${column.name} » n’est pas mappée et n’a pas de valeur par défaut.`);
  }
  return { problems, warnings };
}

function suggestMappings(headers, columns, targets) {
  const available = new Set(targets.filter(column => !column.generated && column.name === column.name.trim()).map(column => column.name));
  const used = new Set(columns.map(name => name.trim()).filter(Boolean));
  return columns.map((value, index) => {
    const name = headers[index];
    if (value.trim() || !name || name !== name.trim() || !available.has(name) || used.has(name)) return value;
    used.add(name);
    return name;
  });
}
