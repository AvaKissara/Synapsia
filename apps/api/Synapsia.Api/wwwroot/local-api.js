// Réponses HTTP brutes : chaque écran conserve son traitement des erreurs.
const localApi = Object.freeze({
  tables: () => fetch('/api/local/target/tables'),
  checkValues: request => fetch('/api/local/target/check-values', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request)
  }),
  createRevision: request => fetch('/api/local/revisions', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request)
  }),
  revisions: () => fetch('/api/local/revisions'),
  revision: id => fetch('/api/local/revisions/' + id),
  reports: () => fetch('/api/local/reports'),
  report: id => fetch('/api/local/reports/' + id),
  observations: id => fetch('/api/local/reports/' + id + '/observations'),
  rejections: id => fetch('/api/local/reports/' + id + '/rejections'),
  checkPreconditions: id => fetch('/api/local/reports/' + id + '/check-preconditions', { method: 'POST' }),
  uploadSource: formData => fetch('/api/local/sources', { method: 'POST', body: formData }),
  source: id => fetch('/api/local/sources/' + id),
});
