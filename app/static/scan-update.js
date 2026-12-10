'use strict';
(() => {/* Process this scan update review and recovery callback. */
 const receiving = document.getElementById('receiving-source');
 if (receiving) {
  const update = () => {/* Process this scan update review and recovery callback. */
   const order = receiving.value === 'order';
   document.querySelectorAll('[data-order-fields],[data-standalone-fields]').forEach(section => {/* Apply this step to each matching item. */
    const visible = section.hasAttribute('data-order-fields') ? order : !order;
    section.hidden = !visible;
    section.querySelectorAll('input,select').forEach(input => {/* Apply this step to each matching item. */ input.disabled = !visible; });
   });
   const select = document.querySelector('[name=purchase_order_id]');
   select.required = order;
   document.getElementById('review-action').textContent = order ? 'Review complete order →' : 'Review receipt →';
  };
  receiving.addEventListener('change', update); update();
 }
 const form = document.querySelector('[data-scan-confirm]');
 if (!form) return;
 const button = form.querySelector('[data-confirm-button]'), check = form.querySelector('[data-check-status]'), message = form.querySelector('[data-save-status]');
 const label = button.textContent, key = 'stocksense-pending-' + form.dataset.transactionToken;
 let busy = false;
 async function requestJSON(url, options, milliseconds) {/* Send a request with a timeout and parse its JSON response. */
  const controller = new AbortController();
  const timer = setTimeout(() =>/* Compute this value for the current item. */ controller.abort(), milliseconds);
  try {
   const response = await fetch(url, {...options, signal:controller.signal});
   return {response, result:await response.json()};
  } finally { clearTimeout(timer); }
 }
 const remember = value => {/* Process this scan update review and recovery callback. */ try { if (value) sessionStorage.setItem(key,'pending'); else sessionStorage.removeItem(key); } catch (_) {} };
 const hasPending = () => {/* Process this scan update review and recovery callback. */ try { return sessionStorage.getItem(key) === 'pending'; } catch (_) { return false; } };
 async function checkStatus() {/* Recover the result of a scan update after a lost response. */
  button.disabled = true; check.disabled = true; check.hidden = false;
  message.textContent = 'Checking the recorded transaction…';
  try {
   const {response, result} = await requestJSON(form.dataset.statusUrl, {headers:{Accept:'application/json'}, cache:'no-store'}, 10000);
   if (!response.ok) throw Error('Status unavailable');
   if (result.recorded) { remember(false); location.assign(result.url); return; }
   message.textContent = 'No completed transaction found yet. You can safely retry this same confirmation; it keeps the same transaction identifier.';
   busy = false; button.disabled = false; button.textContent = label;
  } catch (_) {
   message.textContent = 'The result is still unknown. Check transaction status when the connection returns before retrying.';
  } finally { check.disabled = false; }
 }
 check.addEventListener('click', checkStatus);
 form.addEventListener('submit', async event => {/* Validate or save the submitted form. */
  event.preventDefault();
  if (busy || button.disabled) return;
  const body = new FormData(form);
  busy = true; remember(true); button.disabled = true; button.textContent = 'Saving…';
  message.textContent = 'Waiting for the server to confirm the transaction.';
  try {
   const {result} = await requestJSON(form.action, {method:'POST', body, headers:{Accept:'application/json'}}, 15000);
   if (result.url) { remember(false); location.assign(result.url); return; }
   await checkStatus();
  } catch (_) { await checkStatus(); }
 });
 window.addEventListener('pageshow', () => {/* Restore the page state after navigation. */ if (hasPending()) checkStatus(); });
})();
