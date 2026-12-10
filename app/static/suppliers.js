// suppliers.js: Add/Edit supplier - warn before leaving with unsaved changes; Cancel asks before discarding them.
document.addEventListener('DOMContentLoaded', () => {/* Initialize page interactions after the DOM loads. */
  const form = document.querySelector('form[data-unsaved-guard]');
  if (!form) return;
  const note = form.querySelector('[data-dirty-note]');
  const snapshot = () =>/* Compute this value for the current item. */ JSON.stringify([...new FormData(form)].filter(([k]) =>/* Compute this value for the current item. */ k !== 'csrf_token')
    .map(([k, v]) =>/* Compute this value for the current item. */ [k, typeof v === 'string' ? v : v.name]));
  const initial = snapshot();
  let submitting = false;
  const dirty = () =>/* Compute this value for the current item. */ !submitting && snapshot() !== initial;
  const update = () => {/* Process this supplier form changes callback. */ if (note) note.hidden = !dirty(); };
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  form.addEventListener('submit', () => {/* Validate or save the submitted form. */ submitting = true; });
  window.addEventListener('beforeunload', (event) => {/* Warn about unsaved changes before leaving. */
    if (dirty()) { event.preventDefault(); event.returnValue = ''; }
  });
  const cancel = form.querySelector('[data-cancel]');
  if (cancel) cancel.addEventListener('click', (event) => {/* Handle the selected action. */
    if (!dirty()) return;
    if (window.confirm('Discard your unsaved changes?')) { submitting = true; } else { event.preventDefault(); }
  });
});
