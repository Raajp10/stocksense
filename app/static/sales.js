// sales.js: Sales history filters - Source applies at once; each date echoes as "Dec 8, 2026" so dd/mm vs mm/dd is never ambiguous.
(()=>{/* Initialize sales history filters. */const form=document.querySelector('[data-sales-filters]');if(!form)return;
const months=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
form.querySelectorAll('[data-autosubmit]').forEach(el=>/* Apply this step to the item. */el.addEventListener('change',()=>/* Handle this control event. */form.requestSubmit()));
form.querySelectorAll('[data-date-echo]').forEach(input=>{/* Refresh controls after the selection changes. */const echo=document.getElementById(input.getAttribute('aria-describedby'));
const show=()=>{/* Refresh controls after the selection changes. */const m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(input.value);if(echo)echo.textContent=m?`${months[+m[2]-1]} ${+m[3]}, ${m[1]}`:''};
input.addEventListener('input',show);input.addEventListener('change',show)});})();
