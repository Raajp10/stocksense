// suppliers.js: Add/Edit supplier - warn before leaving with unsaved changes; Cancel asks before discarding them.
document.addEventListener('DOMContentLoaded', () => {
  const form = document.querySelector('form[data-unsaved-guard]');
  if (!form) return;
  const note = form.querySelector('[data-dirty-note]');
  const snapshot = () => JSON.stringify([...new FormData(form)].filter(([k]) => k !== 'csrf_token')
    .map(([k, v]) => [k, typeof v === 'string' ? v : v.name]));
  const initial = snapshot();
  let submitting = false;
  const dirty = () => !submitting && snapshot() !== initial;
  const update = () => { if (note) note.hidden = !dirty(); };
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  form.addEventListener('submit', () => { submitting = true; });
  window.addEventListener('beforeunload', (event) => {
    if (dirty()) { event.preventDefault(); event.returnValue = ''; }
  });
  const cancel = form.querySelector('[data-cancel]');
  if (cancel) cancel.addEventListener('click', (event) => {
    if (!dirty()) return;
    if (window.confirm('Discard your unsaved changes?')) { submitting = true; } else { event.preventDefault(); }
  });
});
