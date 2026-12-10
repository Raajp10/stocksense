// Shared page behaviour for all StockSense pages (no frameworks, no CDN).
'use strict';
const reduceMotion=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
document.addEventListener('DOMContentLoaded',()=>{/* Initialize page interactions after the DOM loads. */
// Dashboard figures count up once on load, then show the exact server text.
if(!reduceMotion)document.querySelectorAll('.stats .stat h2').forEach(el=>{/* Initialize page interactions after the DOM loads. */
  const original=el.innerHTML,text=el.textContent.trim(),match=text.match(/^(\$?)([\d,]+(?:\.\d+)?)/);
  if(!match)return;const target=parseFloat(match[2].replace(/,/g,'')),decimals=(match[2].split('.')[1]||'').length;
  if(!target)return;const node=el.firstChild;if(!node||node.nodeType!==3)return;const rest=node.textContent.slice(node.textContent.indexOf(match[2])+match[2].length);
  const start=performance.now(),duration=900;
  const step=now=>{/* Process this shared forms, selections, imports and search callback. */const t=Math.min(1,(now-start)/duration),eased=1-Math.pow(1-t,3);
    node.textContent=match[1]+(target*eased).toLocaleString('en-US',{minimumFractionDigits:decimals,maximumFractionDigits:decimals})+rest;
    if(t<1)requestAnimationFrame(step);else el.innerHTML=original;};
  requestAnimationFrame(step);
});
// Print buttons (labels, count sheets).
document.querySelectorAll('[data-print]').forEach(button=>/* Apply this step to the item. */button.addEventListener('click',()=>/* Handle this control event. */window.print()));
// Ask first for forms that can't be taken back lightly (archive, delete, undo). Capture phase: runs before the guard below.
document.addEventListener('submit',event=>{/* Validate or save the submitted form. */
  const text=event.target.dataset&&event.target.dataset.confirm;
  if(text&&!window.confirm(text))event.preventDefault();
},true);
// Prevent double-submitting any form (a second click is ignored while the first is sending).
document.querySelectorAll('form').forEach(form=>/* Apply this step to the item. */form.addEventListener('submit',event=>{/* Validate or save the submitted form. */
  if(event.defaultPrevented)return;
  if(form.dataset.busy==='true'){event.preventDefault();return;}
  form.dataset.busy='true';
  const button=event.submitter;
  // Keep the submitter enabled so its action/value is included in the POST.
  // aria-disabled + the form guard prevent repeats without dropping form fields.
  setTimeout(()=>{/* Initialize shared forms, selections, imports and search. */
    if(event.defaultPrevented){delete form.dataset.busy;return;}
    if(button){button.dataset.original=button.textContent;button.setAttribute('aria-disabled','true');button.classList.add('is-busy');button.textContent=form.dataset.busyLabel || (form.method==='get'?'Loading…':'Saving…');}
  },0);
}));
window.addEventListener('pageshow',()=>{/* Restore the page state after navigation. */
 document.querySelectorAll('form').forEach(f=>/* Apply this step to the item. */delete f.dataset.busy);
 document.querySelectorAll('button[data-original]').forEach(b=>{/* Restore the page state after navigation. */b.disabled=false;b.removeAttribute('aria-disabled');b.classList.remove('is-busy');b.textContent=b.dataset.original;});
});
// Bill import review: supplier autofill, add/remove item rows, apply one delivery location to all rows.
const importLines=document.getElementById('import-lines');
if(importLines){
 let nextIndex=1000;
 const defaultLocation=document.getElementById('import-default-location');
 const supplierSelect=document.getElementById('import-supplier');
 supplierSelect?.addEventListener('change',()=>{/* Refresh controls after the selection changes. */
   const option=supplierSelect.selectedOptions[0];if(!supplierSelect.value)return;
   const name=document.querySelector('input[name=supplier_name]');name.value=option.dataset.name;
   ['email','phone','address'].forEach(key=>{/* Apply this step to each matching item. */const field=document.querySelector('input[name="'+key+'"]');if(!field.value)field.value=option.dataset[key]||'';});
 });
 const wireLine=line=>{/* Process this shared forms, selections, imports and search callback. */
   const match=line.querySelector('[data-product-match]');
   const update=()=>{/* Process this shared forms, selections, imports and search callback. */
     const isNew=!match.value;
     const details=line.querySelector('[data-new-product-details]');
     details.hidden=!isNew;if(isNew)details.open=true;
     line.querySelectorAll('[data-new-required]').forEach(input=>/* Apply this step to the item. */input.required=isNew);
   };
   match.addEventListener('change',update);update();
   line.querySelector('[data-remove-line]').addEventListener('click',()=>{/* Handle the selected action. */
     line.remove();importLines.querySelectorAll('[data-line-number]').forEach((n,i)=>/* Compute this value for the current item. */n.textContent=i+1);
   });
 };
 importLines.querySelectorAll('[data-import-line]').forEach(wireLine);
 document.getElementById('add-import-line').addEventListener('click',()=>{/* Handle the selected action. */
   const html=document.getElementById('import-line-template').innerHTML.replaceAll('__index__',String(nextIndex++));
   importLines.insertAdjacentHTML('beforeend',html);
   const line=importLines.lastElementChild;wireLine(line);
   line.querySelector('input[name$="_sku"]').value='IMP-'+crypto.randomUUID().slice(0,8).toUpperCase();
   line.querySelector('[data-line-location]').value=defaultLocation.value;
   importLines.querySelectorAll('[data-line-number]').forEach((n,i)=>/* Compute this value for the current item. */n.textContent=i+1);
   line.querySelector('input[name$="_name"]').focus();
 });
 document.getElementById('apply-import-location').addEventListener('click',()=>{/* Handle the selected action. */
   if(!defaultLocation.value){defaultLocation.focus();defaultLocation.setCustomValidity('Choose a destination first.');defaultLocation.reportValidity();return;}
   defaultLocation.setCustomValidity('');
   importLines.querySelectorAll('[data-line-location]').forEach(select=>/* Apply this step to the item. */select.value=defaultLocation.value);
 });
 defaultLocation.addEventListener('change',()=>/* Handle this control event. */defaultLocation.setCustomValidity(''));
 if(!importLines.children.length)document.getElementById('add-import-line').click();
}
// Stock review creation: search/filter products, select all/clear, live 'products x locations' row count.
document.querySelectorAll('[data-selection-form]').forEach(form=>{/* Apply this step to each matching item. */
 const items=[...form.querySelectorAll('[data-selection-item]')];
 const search=form.querySelector('[data-selection-search]'),category=form.querySelector('[data-selection-category]');
 const summary=form.querySelector('[data-selection-summary]');
 const update=()=>{/* Process this shared forms, selections, imports and search callback. */
   const products=form.querySelectorAll('input[name="product_ids"]:checked').length;
   const locations=form.querySelectorAll('input[name="location_ids"]:checked').length;
   const plural=(n,word)=>/* Compute this value for the current item. */n+' '+word+(n===1?'':'s');
   summary.textContent=plural(products,'product')+' × '+plural(locations,'location')+' = '+plural(products*locations,'count row');
 };
 const filter=()=>{/* Process this shared forms, selections, imports and search callback. */
   const term=search.value.toLowerCase().trim();
   items.forEach(item=>/* Apply this step to the item. */item.hidden=!(item.dataset.search.includes(term)&&(!category.value||item.dataset.category===category.value)));
 };
 search.addEventListener('input',filter);category.addEventListener('change',filter);
 form.querySelectorAll('[data-select-all]').forEach(button=>/* Apply this step to the item. */button.addEventListener('click',()=>{/* Handle the selected action. */
   form.querySelectorAll('input[name="'+button.dataset.selectAll+'"]').forEach(input=>{/* Handle the selected action. */if(!input.closest('[data-selection-item]')?.hidden)input.checked=true;});update();
 }));
 form.querySelectorAll('[data-clear-selection]').forEach(button=>/* Apply this step to the item. */button.addEventListener('click',()=>{/* Handle the selected action. */
   form.querySelectorAll('input[name="'+button.dataset.clearSelection+'"]').forEach(input=>/* Apply this step to the item. */input.checked=false);update();
 }));
 form.addEventListener('change',update);update();
});
// Dashboard daily sales line chart (Chart.js, data embedded in the page as JSON).
const chartElement=document.getElementById('sales-chart');
if(chartElement && window.Chart){
 const data=JSON.parse(document.getElementById('chart-data').textContent);
 new Chart(chartElement,{type:'line',data:{labels:data.labels,datasets:[{data:data.values,borderColor:'#2c6a4c',backgroundColor:'rgba(44,106,76,.10)',fill:true,tension:.35,pointRadius:0,pointHoverRadius:5,pointHoverBackgroundColor:'#2c6a4c',borderWidth:2.5,segment:{borderDash:c=>/* Compute this value for the current item. */c.p1DataIndex===data.values.length-1?[5,5]:undefined}}]},options:{maintainAspectRatio:false,interaction:{mode:'index',intersect:false},animation:reduceMotion?false:{duration:1100,easing:'easeOutQuart'},plugins:{legend:{display:false},tooltip:{backgroundColor:'#1f2d25',padding:10,displayColors:false,callbacks:{label:c=>/* Compute this value for the current item. */c.parsed.y+' units sold'+(c.dataIndex===data.values.length-1?' (today so far)':'')}}},scales:{x:{grid:{display:false},ticks:{maxTicksLimit:7,color:'#5d6a61',font:{size:12},callback:function(v){/* Handle this callback for the current control. */return this.getLabelForValue(v).slice(5);}}},y:{beginAtZero:true,ticks:{precision:0,color:'#5d6a61',font:{size:12}},grid:{color:'#edf0e7'}}}}});
}

});
// Quick bill receive: add/remove item rows and keep the submit button label in sync.
const quickItems=document.getElementById('quick-items');
if(quickItems){
 let quickIndex=1000;
 const updateQuick=()=>{/* Process this shared forms, selections, imports and search callback. */const count=quickItems.querySelectorAll('[data-quick-item]').length;const submit=document.querySelector('#quick-receive-form button[type=submit],#quick-receive-form .sticky-actions button');submit.textContent=`Add ${count} item${count===1?'':'s'} to stock`;submit.disabled=!count||!document.querySelector('select[name=destination]').value;};
 const wireQuick=row=>/* Compute this value for the current item. */row.querySelector('[data-quick-remove]').addEventListener('click',()=>{/* Handle the selected action. */row.remove();updateQuick();});
 quickItems.querySelectorAll('[data-quick-item]').forEach(wireQuick);
 document.getElementById('quick-add-item').addEventListener('click',()=>{/* Handle the selected action. */quickItems.insertAdjacentHTML('beforeend',document.getElementById('quick-item-template').innerHTML.replaceAll('__index__',String(quickIndex++)));wireQuick(quickItems.lastElementChild);quickItems.lastElementChild.querySelector('input[name$=_name]').focus();updateQuick();});
 updateQuick();
}
// Ask StockSense: clicking an example question fills and submits the form.
document.querySelectorAll('[data-ask-example]').forEach(button=>/* Apply this step to the item. */button.addEventListener('click',()=>{/* Handle the selected action. */const form=document.getElementById('ask-form');form.querySelector('[name=question]').value=button.dataset.askExample;form.requestSubmit();}));

// Product library live search: filters the products on screen as you type (name, SKU, barcode, category,
// supplier). Exact text first; if nothing contains it, allow one typo per word ("mlik" finds milk).
// "Apply filters" still searches on the server with every filter.
const liveSearch=document.querySelector('[data-live-search]');
if(liveSearch){
 const items=[...document.querySelectorAll('[data-live-item]')];
 const count=document.querySelector('[data-live-count]'),empty=document.querySelector('[data-live-empty]'),termOut=document.querySelector('[data-live-term]');
 const oneTypo=(a,b)=>{/* Process this shared forms, selections, imports and search callback. */
  if(a===b)return true;if(Math.abs(a.length-b.length)>1)return false;
  if(a.length===b.length){const d=[];for(let i=0;i<a.length;i++)if(a[i]!==b[i])d.push(i);
   return d.length===1||(d.length===2&&d[1]===d[0]+1&&a[d[0]]===b[d[1]]&&a[d[1]]===b[d[0]]);}
  const [s,l]=a.length<b.length?[a,b]:[b,a];for(let i=0;i<l.length;i++)if(l.slice(0,i)+l.slice(i+1)===s)return true;return false;
 };
 const fuzzy=(term,text)=>{/* Process this shared forms, selections, imports and search callback. */const words=text.match(/[a-z0-9]+/g)||[],typed=(term.match(/[a-z0-9]+/g)||[]).filter(w=>/* Keep only matching items. */w.length>=3);
  return typed.length>0&&typed.every(t=>/* Compute this value for the current item. */words.some(w=>/* Check whether this item matches. */oneTypo(t,w.slice(0,t.length))||oneTypo(t,w)));};
 const apply=()=>{/* Process this shared forms, selections, imports and search callback. */
  const term=liveSearch.value.toLowerCase().trim();
  let shown=items.filter(i=>/* Keep only matching items. */!term||term.split(/\s+/).every(t=>/* Compute this value for the current item. */i.dataset.search.includes(t)));
  if(term&&!shown.length)shown=items.filter(i=>/* Keep only matching items. */fuzzy(term,i.dataset.search));
  items.forEach(i=>/* Apply this step to the item. */i.hidden=!shown.includes(i));
  if(count)count.textContent=shown.length+(shown.length===1?' product':' products')+' in view';
  if(empty){empty.hidden=!(term&&!shown.length&&items.length);if(termOut)termOut.textContent=liveSearch.value.trim();}
 };
 liveSearch.addEventListener('input',apply);
}

// "+ New …" choices (product form): picking the last option reveals a box to type the new value.
document.querySelectorAll('select[data-choice-new]').forEach(select=>{/* Refresh the view as the user types. */
 const name=select.dataset.choiceNew;
 const box=select.form.querySelector('[data-new-group="'+name+'"]')||select.form.querySelector('[name="'+name+'"]');
 const sync=()=>{/* Process this shared forms, selections, imports and search callback. */const on=select.value==='__new__';box.hidden=!on;const first=box.matches('input')?box:box.querySelector('input');
  first.required=on;if(on&&document.activeElement===select)first.focus();};
 select.addEventListener('change',sync);sync();
});

// Remove product: the red button stays disabled until "Yes, remove …" is ticked.
document.querySelectorAll('[data-remove-submit]').forEach(button=>{/* Refresh controls after the selection changes. */
 const box=button.form.querySelector('input[name="confirm"]');if(!box)return;
 const sync=()=>{/* Process this shared forms, selections, imports and search callback. */button.disabled=!box.checked;};box.addEventListener('change',sync);sync();
});

// Option forms (label printing): apply a change straight away; the Update button is only a no-JS fallback.
document.querySelectorAll('form[data-autosubmit]').forEach(form=>{/* Refresh controls after the selection changes. */
 form.querySelectorAll('[data-autosubmit-fallback]').forEach(b=>/* Apply this step to the item. */b.hidden=true);
 form.addEventListener('change',()=>/* Handle this control event. */form.requestSubmit());
});

// Phone sidebar: a Menu button opens and closes the grouped navigation.
document.documentElement.classList.add('js');
document.querySelectorAll('.menu-toggle').forEach(button=>{/* Refresh controls after the selection changes. */
 const sidebar=button.closest('.sidebar');
 button.addEventListener('click',()=>{/* Handle the selected action. */const open=sidebar.classList.toggle('menu-open');button.setAttribute('aria-expanded',String(open));});
});
