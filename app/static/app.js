// Shared page behaviour for all StockSense pages (no frameworks, no CDN).
'use strict';
document.addEventListener('DOMContentLoaded',()=>{
// Print buttons (labels, count sheets).
document.querySelectorAll('[data-print]').forEach(button=>button.addEventListener('click',()=>window.print()));
// Prevent double-submitting any form (a second click is ignored while the first is sending).
document.querySelectorAll('form').forEach(form=>form.addEventListener('submit',event=>{
  if(event.defaultPrevented)return;
  if(form.dataset.busy==='true'){event.preventDefault();return;}
  form.dataset.busy='true';
  const button=event.submitter;
  // Keep the submitter enabled so its action/value is included in the POST.
  // aria-disabled + the form guard prevent repeats without dropping form fields.
  setTimeout(()=>{
    if(event.defaultPrevented){delete form.dataset.busy;return;}
    if(button){button.dataset.original=button.textContent;button.setAttribute('aria-disabled','true');button.classList.add('is-busy');button.textContent=form.dataset.busyLabel || (form.method==='get'?'Loading…':'Saving…');}
  },0);
}));
window.addEventListener('pageshow',()=>{
 document.querySelectorAll('form').forEach(f=>delete f.dataset.busy);
 document.querySelectorAll('button[data-original]').forEach(b=>{b.disabled=false;b.removeAttribute('aria-disabled');b.classList.remove('is-busy');b.textContent=b.dataset.original;});
});
// Bill import review: supplier autofill, add/remove item rows, apply one delivery location to all rows.
const importLines=document.getElementById('import-lines');
if(importLines){
 let nextIndex=1000;
 const defaultLocation=document.getElementById('import-default-location');
 const supplierSelect=document.getElementById('import-supplier');
 supplierSelect?.addEventListener('change',()=>{
   const option=supplierSelect.selectedOptions[0];if(!supplierSelect.value)return;
   const name=document.querySelector('input[name=supplier_name]');name.value=option.dataset.name;
   ['email','phone','address'].forEach(key=>{const field=document.querySelector('input[name="'+key+'"]');if(!field.value)field.value=option.dataset[key]||'';});
 });
 const wireLine=line=>{
   const match=line.querySelector('[data-product-match]');
   const update=()=>{
     const isNew=!match.value;
     const details=line.querySelector('[data-new-product-details]');
     details.hidden=!isNew;if(isNew)details.open=true;
     line.querySelectorAll('[data-new-required]').forEach(input=>input.required=isNew);
   };
   match.addEventListener('change',update);update();
   line.querySelector('[data-remove-line]').addEventListener('click',()=>{
     line.remove();importLines.querySelectorAll('[data-line-number]').forEach((n,i)=>n.textContent=i+1);
   });
 };
 importLines.querySelectorAll('[data-import-line]').forEach(wireLine);
 document.getElementById('add-import-line').addEventListener('click',()=>{
   const html=document.getElementById('import-line-template').innerHTML.replaceAll('__index__',String(nextIndex++));
   importLines.insertAdjacentHTML('beforeend',html);
   const line=importLines.lastElementChild;wireLine(line);
   line.querySelector('input[name$="_sku"]').value='IMP-'+crypto.randomUUID().slice(0,8).toUpperCase();
   line.querySelector('[data-line-location]').value=defaultLocation.value;
   importLines.querySelectorAll('[data-line-number]').forEach((n,i)=>n.textContent=i+1);
   line.querySelector('input[name$="_name"]').focus();
 });
 document.getElementById('apply-import-location').addEventListener('click',()=>{
   if(!defaultLocation.value){defaultLocation.focus();defaultLocation.setCustomValidity('Choose a destination first.');defaultLocation.reportValidity();return;}
   defaultLocation.setCustomValidity('');
   importLines.querySelectorAll('[data-line-location]').forEach(select=>select.value=defaultLocation.value);
 });
 defaultLocation.addEventListener('change',()=>defaultLocation.setCustomValidity(''));
 if(!importLines.children.length)document.getElementById('add-import-line').click();
}
// Stock review creation: search/filter products, select all/clear, live 'products x locations' row count.
document.querySelectorAll('[data-selection-form]').forEach(form=>{
 const items=[...form.querySelectorAll('[data-selection-item]')];
 const search=form.querySelector('[data-selection-search]'),category=form.querySelector('[data-selection-category]');
 const summary=form.querySelector('[data-selection-summary]');
 const update=()=>{
   const products=form.querySelectorAll('input[name="product_ids"]:checked').length;
   const locations=form.querySelectorAll('input[name="location_ids"]:checked').length;
   const plural=(n,word)=>n+' '+word+(n===1?'':'s');
   summary.textContent=plural(products,'product')+' × '+plural(locations,'location')+' = '+plural(products*locations,'count row');
 };
 const filter=()=>{
   const term=search.value.toLowerCase().trim();
   items.forEach(item=>item.hidden=!(item.dataset.search.includes(term)&&(!category.value||item.dataset.category===category.value)));
 };
 search.addEventListener('input',filter);category.addEventListener('change',filter);
 form.querySelectorAll('[data-select-all]').forEach(button=>button.addEventListener('click',()=>{
   form.querySelectorAll('input[name="'+button.dataset.selectAll+'"]').forEach(input=>{if(!input.closest('[data-selection-item]')?.hidden)input.checked=true;});update();
 }));
 form.querySelectorAll('[data-clear-selection]').forEach(button=>button.addEventListener('click',()=>{
   form.querySelectorAll('input[name="'+button.dataset.clearSelection+'"]').forEach(input=>input.checked=false);update();
 }));
 form.addEventListener('change',update);update();
});
// Dashboard daily sales line chart (Chart.js, data embedded in the page as JSON).
const chartElement=document.getElementById('sales-chart');
if(chartElement && window.Chart){
 const data=JSON.parse(document.getElementById('chart-data').textContent);
 new Chart(chartElement,{type:'line',data:{labels:data.labels,datasets:[{data:data.values,borderColor:'#718b51',backgroundColor:'#edf1e0',fill:true,tension:.3,pointRadius:2,borderWidth:2}]},options:{maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{maxTicksLimit:7,color:'#a0a795',font:{size:9},callback:function(v){return this.getLabelForValue(v).slice(5);}}},y:{beginAtZero:true,ticks:{precision:0,color:'#a0a795',font:{size:9}},grid:{color:'#f0f2ea'}}}}});
}

});
// Quick bill receive: add/remove item rows and keep the submit button label in sync.
const quickItems=document.getElementById('quick-items');
if(quickItems){
 let quickIndex=1000;
 const updateQuick=()=>{const count=quickItems.querySelectorAll('[data-quick-item]').length;const submit=document.querySelector('#quick-receive-form button[type=submit],#quick-receive-form .sticky-actions button');submit.textContent=`Add ${count} item${count===1?'':'s'} to stock`;submit.disabled=!count||!document.querySelector('select[name=destination]').value;};
 const wireQuick=row=>row.querySelector('[data-quick-remove]').addEventListener('click',()=>{row.remove();updateQuick();});
 quickItems.querySelectorAll('[data-quick-item]').forEach(wireQuick);
 document.getElementById('quick-add-item').addEventListener('click',()=>{quickItems.insertAdjacentHTML('beforeend',document.getElementById('quick-item-template').innerHTML.replaceAll('__index__',String(quickIndex++)));wireQuick(quickItems.lastElementChild);quickItems.lastElementChild.querySelector('input[name$=_name]').focus();updateQuick();});
 updateQuick();
}
// Ask StockSense: clicking an example question fills and submits the form.
document.querySelectorAll('[data-ask-example]').forEach(button=>button.addEventListener('click',()=>{const form=document.getElementById('ask-form');form.querySelector('[name=question]').value=button.dataset.askExample;form.requestSubmit();}));

// Product library live search: filters the products on screen as you type (name, SKU, barcode, category,
// supplier). Exact text first; if nothing contains it, allow one typo per word ("mlik" finds milk).
// "Apply filters" still searches on the server with every filter.
const liveSearch=document.querySelector('[data-live-search]');
if(liveSearch){
 const items=[...document.querySelectorAll('[data-live-item]')];
 const count=document.querySelector('[data-live-count]'),empty=document.querySelector('[data-live-empty]'),termOut=document.querySelector('[data-live-term]');
 const oneTypo=(a,b)=>{
  if(a===b)return true;if(Math.abs(a.length-b.length)>1)return false;
  if(a.length===b.length){const d=[];for(let i=0;i<a.length;i++)if(a[i]!==b[i])d.push(i);
   return d.length===1||(d.length===2&&d[1]===d[0]+1&&a[d[0]]===b[d[1]]&&a[d[1]]===b[d[0]]);}
  const [s,l]=a.length<b.length?[a,b]:[b,a];for(let i=0;i<l.length;i++)if(l.slice(0,i)+l.slice(i+1)===s)return true;return false;
 };
 const fuzzy=(term,text)=>{const words=text.match(/[a-z0-9]+/g)||[],typed=(term.match(/[a-z0-9]+/g)||[]).filter(w=>w.length>=3);
  return typed.length>0&&typed.every(t=>words.some(w=>oneTypo(t,w.slice(0,t.length))||oneTypo(t,w)));};
 const apply=()=>{
  const term=liveSearch.value.toLowerCase().trim();
  let shown=items.filter(i=>!term||term.split(/\s+/).every(t=>i.dataset.search.includes(t)));
  if(term&&!shown.length)shown=items.filter(i=>fuzzy(term,i.dataset.search));
  items.forEach(i=>i.hidden=!shown.includes(i));
  if(count)count.textContent=shown.length+(shown.length===1?' product':' products')+' in view';
  if(empty){empty.hidden=!(term&&!shown.length&&items.length);if(termOut)termOut.textContent=liveSearch.value.trim();}
 };
 liveSearch.addEventListener('input',apply);
}

// "+ New …" choices (product form): picking the last option reveals a box to type the new value.
document.querySelectorAll('select[data-choice-new]').forEach(select=>{
 const name=select.dataset.choiceNew;
 const box=select.form.querySelector('[data-new-group="'+name+'"]')||select.form.querySelector('[name="'+name+'"]');
 const sync=()=>{const on=select.value==='__new__';box.hidden=!on;const first=box.matches('input')?box:box.querySelector('input');
  first.required=on;if(on&&document.activeElement===select)first.focus();};
 select.addEventListener('change',sync);sync();
});
