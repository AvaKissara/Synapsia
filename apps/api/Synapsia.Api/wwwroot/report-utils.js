function compareReportTotals(previous, current) {
  if (!previous.revisionId || previous.revisionId !== current.revisionId || previous.source.id !== current.source.id || previous.source.sha256 !== current.source.sha256 || previous.target.schema !== current.target.schema || previous.target.table !== current.target.table) throw new Error('Les rapports ne concernent pas la même révision, source et cible.');
  return [
    { label: 'Lignes comparées', before: previous.comparison.examined, after: current.comparison.examined },
    { label: 'Lignes absentes', before: previous.comparison.absent, after: current.comparison.absent },
    { label: 'Lignes conformes', before: previous.comparison.conforming, after: current.comparison.conforming },
    { label: 'Lignes divergentes', before: previous.comparison.conflicting, after: current.comparison.conflicting },
    { label: 'Lignes exclues avant comparaison', before: previous.comparison.excluded, after: current.comparison.excluded },
    { label: 'Rejets distincts constatés', before: previous.rejectionThreshold.detectedDistinct, after: current.rejectionThreshold.detectedDistinct }
  ];
}
function compareReportSignature(previous, current) {
  const before = previous.targetSignature, after = current.targetSignature;
  if (!before?.sha256 || !after?.sha256 || before.version !== after.version || before.algorithm !== after.algorithm) return 'Empreintes partielles de cible indisponibles ou non comparables.';
  return before.sha256 === after.sha256 ? 'Empreinte partielle de structure : aucun changement détecté.' : 'Empreinte partielle de structure : changement détecté.';
}
function compareRowStatuses(before, after, count) {
  const allowed = new Set(['source_rejected', 'absent', 'conforming', 'conflicting']);
  if (!Array.isArray(before) || !Array.isArray(after) || before.length !== count || after.length !== count || before.some(value => !allowed.has(value)) || after.some(value => !allowed.has(value))) throw new Error('Statuts de lignes invalides ou incomplets.');
  const examples = []; let changed = 0;
  for (let index = 0; index < count; index++) if (before[index] !== after[index]) { changed++; if (examples.length < 50) examples.push({ logicalNumber: index + 1, before: before[index], after: after[index] }); }
  return { changed, examples };
}
function compareRowReasons(beforeStatuses, afterStatuses, beforeDetails, afterDetails, count) {
  compareRowStatuses(beforeStatuses, afterStatuses, count);
  function group(details, statuses) {
    if (!Array.isArray(details)) throw new Error('Détails des motifs invalides.');
    const grouped = new Map();
    for (const item of details) {
      if (!Number.isInteger(item.logicalNumber) || item.logicalNumber < 1 || item.logicalNumber > count || typeof item.code !== 'string' || (item.source != null && typeof item.source !== 'string') || (item.target != null && typeof item.target !== 'string')) throw new Error('Détails des motifs invalides.');
      const status = statuses[item.logicalNumber - 1];
      if ((status !== 'conflicting' || item.code !== 'target_conflict') && (status !== 'source_rejected' || item.code === 'target_conflict')) throw new Error('Détails des motifs incohérents avec les statuts.');
      if (!grouped.has(item.logicalNumber)) grouped.set(item.logicalNumber, []);
      grouped.get(item.logicalNumber).push(JSON.stringify([item.code, item.source ?? null, item.target ?? null]));
    }
    for (let index = 0; index < count; index++) if ((statuses[index] === 'source_rejected' || statuses[index] === 'conflicting') && !grouped.has(index + 1)) throw new Error('Détails des motifs incomplets.');
    for (const values of grouped.values()) values.sort();
    return grouped;
  }
  const before = group(beforeDetails, beforeStatuses), after = group(afterDetails, afterStatuses), examples = []; let changed = 0;
  for (let index = 0; index < count; index++) {
    if (beforeStatuses[index] !== afterStatuses[index]) continue;
    const oldReasons = before.get(index + 1) || [], newReasons = after.get(index + 1) || [];
    if (JSON.stringify(oldReasons) !== JSON.stringify(newReasons)) { changed++; if (examples.length < 50) examples.push({ logicalNumber: index + 1, before: oldReasons.map(JSON.parse), after: newReasons.map(JSON.parse) }); }
  }
  return { changed, examples };
}

function formatRejectionCsv(rows) {
  function cell(value) {
    let text = String(value);
    if (/^\s*[=+\-@\t\r\n]/u.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  }
  return '\ufeff' + rows.map(row => row.map(cell).join(',')).join('\r\n') + '\r\n';
}
function rejectExcerptCsv(report) {
  const rows = [['ligne', 'code_motif', 'colonne_source', 'colonne_cible', 'revision', 'portee']];
  const add = (number, code, source, target) => rows.push([number, code, source || '', target || '', report.revisionId || '', 'extrait_limite']);
  for (const row of report.values.errors) for (const reason of row.reasons) add(row.logicalNumber, reason.reason, reason.source, reason.target);
  for (const group of report.key.groups) for (const number of group.logicalNumbers) add(number, 'duplicate_key', '', '');
  for (const row of report.comparison.examples) if (row.status === 'conflicting') {
    const targets = row.differingColumns?.length ? row.differingColumns : [''];
    for (const target of targets) add(row.logicalNumber, 'target_conflict', '', target);
  }
  return formatRejectionCsv(rows);
}
function rejectDetailsCsv(report, details) {
  const rows = [['ligne', 'code_motif', 'colonne_source', 'colonne_cible', 'revision', 'portee']];
  for (const item of details) rows.push([item.logicalNumber, item.code, item.source || '', item.target || '', report.revisionId || '', 'controles_partiels']);
  return formatRejectionCsv(rows);
}
function rejectDetailsJson(report, details) {
  const metadata = report.rejectionDetails;
  if (!metadata || !Array.isArray(details) || details.length !== metadata.count || new Set(details.map(item => item.logicalNumber)).size !== metadata.rejectedRows) throw new Error('Détails des rejets incohérents avec le rapport.');
  return JSON.stringify({
    version: 1, scope: 'controles_partiels', reportId: report.id, revisionId: report.revisionId || null,
    generatedAtUtc: report.generatedAtUtc, source: { id: report.source.id, sha256: report.source.sha256 },
    target: { schema: report.target.schema, table: report.target.table },
    rejectedRows: metadata.rejectedRows, reasonCount: metadata.count,
    rejections: details.map(item => ({ logicalNumber: item.logicalNumber, code: item.code, source: item.source ?? null, target: item.target ?? null }))
  }, null, 2);
}
