// Refill shelves: the review dialog (one confirmation, with before/after for both places) and the rules drawer.
// Without JavaScript, "Review refill" opens the regular Move stock form instead.
'use strict';
document.addEventListener('DOMContentLoaded',()=>{/* Initialize page interactions after the DOM loads. */
const el=document.getElementById('refill-data');if(!el)return;
const data=JSON.parse(el.textContent);
const esc=t=>/* Compute this value for the current item. */String(t).replace(/[&<>"']/g,c=>/* Compute this value for the current item. */({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const canDialog=typeof HTMLDialogElement==='function';
// One-time flags (reopen a review / the rules drawer) are read once, then dropped from the address.
{const u=new URL(location.href);if(u.searchParams.has('review')||u.searchParams.has('rules')){
  u.searchParams.delete('review');u.searchParams.delete('rules');history.replaceState(null,'',u);}}
document.querySelectorAll('dialog [data-close]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>/* Handle this control event. */b.closest('dialog').close()));
document.addEventListener('click',e=>{/* Handle the selected action. */document.querySelectorAll('details.loc-menu[open]').forEach(d=>{/* Handle the selected action. */
  if(!d.contains(e.target)||e.target.closest('.loc-menu-list button[type=button]'))d.open=false;});});

// Review refill.
const dlg=document.getElementById('review-dialog'),f=dlg.querySelector('form');
const src=f.querySelector('[data-source]'),qty=f.querySelector('input[name=quantity]'),preview=f.querySelector('[data-preview]');
const submit=f.querySelector('[data-submit]');let row=null;
const units=(n)=>/* Compute this value for the current item. */n+' '+esc(n===1?row.one:row.many);
function update(){/* Refresh the visible counts, totals or controls after an edit. */
  const s=row.sources.find(x=>/* Find a matching item. */String(x.id)===src.value)||{qty:0,code:'?'},n=parseInt(qty.value,10)||0;
  f.expected_from.value=s.qty;f.expected_to.value=row.current;
  const after=row.current+n,left=Math.max(row.target-after,0);let lines=[],bad='';
  if(n<1)bad='Enter a quantity of at least 1.';
  else if(n>s.qty)bad=`Only ${units(s.qty)} at ${esc(s.code)}.`;
  lines.push(`<strong>${esc(s.code)}</strong>: ${units(s.qty)} → <strong>${units(Math.max(s.qty-n,0))}</strong>`);
  lines.push(`<strong>${esc(row.dest)}</strong>: ${units(row.current)} → <strong>${units(after)}</strong>`);
  if(row.capacity===null)lines.push('Capacity not configured—check shelf space.');
  else{const room=row.capacity-row.current;
    if(n>room)bad=`Only room for ${units(Math.max(room,0))} at ${esc(row.dest)} (space for ${row.capacity}).`;
    else lines.push(`Space at ${esc(row.dest)}: ${after} of ${row.capacity} used.`);}
  lines.push(left?`Still ${units(left)} below the target of ${row.target}.`:'Target reached after this move.');
  lines.push('Store total stays the same.');
  preview.innerHTML=(bad?`<p class="loc-warn">${bad}</p>`:'')+lines.map(l=>/* Convert this item for display. */`<p>${l}</p>`).join('');
  submit.disabled=!!bad;
}
[src,qty].forEach(x=>/* Apply this step to the item. */x.addEventListener('input',update));
function openReview(id){/* Open the refill review dialog for the chosen row. */
  row=data.rows[id];if(!row||!canDialog)return false;
  f.rule_id.value=id;
  dlg.querySelector('#review-title').textContent='Refill '+row.name;
  dlg.querySelector('[data-photo]').src=row.photo;
  dlg.querySelector('[data-unit-note]').textContent='Counted in '+row.many;
  dlg.querySelector('[data-unit]').textContent='('+row.many+')';
  src.innerHTML=row.sources.map(s=>/* Convert this item for display. */`<option value="${s.id}">${esc(s.code)} · ${units(s.qty)} available</option>`).join('');
  src.value=String(row.source);qty.value=row.suggested||1;
  dlg.querySelector('[data-why]').textContent=row.suggested
    ?`Suggested: ${row.suggested}, to bring ${row.dest} from ${row.current} toward its target of ${row.target}`+(row.short?` (${row.short})`:'')+'.'
    :'Stock or space changed. Check the numbers below.';
  update();dlg.showModal();qty.select();return true;
}
document.querySelectorAll('[data-review]').forEach(a=>/* Apply this step to the item. */a.addEventListener('click',e=>{/* Handle the selected action. */if(openReview(a.dataset.review))e.preventDefault();}));
// After a refused save (stock changed meanwhile) the page reloads with fresh numbers: reopen the same review.
if(data.review&&data.rows[data.review])openReview(data.review);

// Rules drawer (owner).
const rd=document.getElementById('rules-dialog');
if(rd){const list=rd.querySelector('[data-rules-list]'),rf=rd.querySelector('[data-rule-form]');
  const pick=rf.product_id,filter=rf.querySelector('[data-product-filter]'),photo=rf.querySelector('[data-rule-photo]');
  const show=form=>{/* Process this refill review and rule editing callback. */list.hidden=form;rf.hidden=!form;};
  function sentence(){/* Describe the configured refill rule. */
    const o=pick.selectedOptions[0];if(!o)return;const unit=o.dataset.unit;
    photo.src=o.dataset.photo;rf.querySelectorAll('[data-rule-unit]').forEach(u=>/* Apply this step to the item. */u.textContent='('+unit+')');
    const t=parseInt(rf.target.value,10),a=parseInt(rf.refill_at.value,10),name=o.textContent.split(' · ')[0];
    const shelf=rf.shelf_id.selectedOptions[0].textContent.split(' · ')[0],from=rf.source_id.selectedOptions[0].textContent.split(' · ')[0];
    let msg=(Number.isFinite(t)&&Number.isFinite(a))?`When ${name.toLowerCase()} on ${shelf} reaches ${a} ${unit} or fewer, suggest refilling to ${t} ${unit} from ${from}.`:'';
    if(Number.isFinite(t)&&Number.isFinite(a)&&a>=t)msg='The refill point must be lower than the target.';
    if(rf.shelf_id.value===rf.source_id.value)msg='The shelf and the source must be different places.';
    rf.querySelector('[data-rule-sentence]').textContent=msg;
  }
  rf.addEventListener('input',sentence);
  filter.addEventListener('input',()=>{/* Refresh the view as the user types. */const t=filter.value.trim().toLowerCase();let first=null;
    [...pick.options].forEach(o=>{/* Refresh the view as the user types. */const hit=!t||o.textContent.toLowerCase().includes(t);o.hidden=!hit;if(hit&&!first)first=o;});
    if(first&&pick.selectedOptions[0]&&pick.selectedOptions[0].hidden)pick.value=first.value;sentence();});
  function editRule(id){/* Fill the rule editor with saved values. */
    rf.reset();[...pick.options].forEach(o=>/* Apply this step to the item. */o.hidden=false);
    const r=id?data.rules[id]:null;rf.rule_id.value=id||'';
    rf.querySelector('[data-rule-title]').textContent=r?'Edit rule':'Add rule';
    if(r){pick.value=r.product;rf.shelf_id.value=r.shelf;rf.source_id.value=r.source;rf.target.value=r.target;rf.refill_at.value=r.refillAt;}
    pick.disabled=false;sentence();show(true);if(!rd.open)rd.showModal();(r?rf.refill_at:filter).focus();
  }
  document.querySelectorAll('[data-open-rules]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>{/* Handle the selected action. */show(false);rd.showModal();}));
  document.querySelectorAll('[data-add-rule]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>/* Handle this control event. */editRule(null)));
  document.querySelectorAll('[data-edit-rule]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>/* Handle this control event. */editRule(b.dataset.editRule)));
  rf.querySelector('[data-back-to-rules]').addEventListener('click',()=>/* Handle this control event. */show(false));
  if(data.openRules){show(false);rd.showModal();}
}
});
