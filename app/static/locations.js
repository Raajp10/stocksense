// Stock locations page: instant location picking + search, and the dialogs (add / move / refill / count stock,
// capacity, levels & space, add or edit a location). Without JavaScript the page still works: the Show button
// filters on the server and the stock links open full forms.
'use strict';
document.addEventListener('DOMContentLoaded',()=>{/* Initialize page interactions after the DOM loads. */
const form=document.getElementById('loc-form');if(!form)return;
const data=JSON.parse(document.getElementById('loc-data').textContent);
const search=form.querySelector('input[name=q]'),boxes=[...form.querySelectorAll('input[name=loc]')];
const groups=[...document.querySelectorAll('[data-loc-group]')],count=document.getElementById('loc-count');
const nothing=document.getElementById('loc-nothing'),nomatch=document.getElementById('loc-nomatch');
form.querySelectorAll('[data-no-js]').forEach(b=>/* Apply this step to the item. */b.hidden=true);
const esc=t=>/* Compute this value for the current item. */String(t).replace(/[&<>"']/g,c=>/* Compute this value for the current item. */({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const units=(n,id)=>{/* Process this location search and stock actions callback. */const p=data.products[id];return n+' '+esc(n===1?p.one:p.many);};
const stockAt=(p,l)=>/* Compute this value for the current item. */data.stock[p+':'+l]||0, spaceAt=(p,l)=>/* Compute this value for the current item. */data.space[p+':'+l];
const place=id=>/* Compute this value for the current item. */esc(data.locations[id]||'');

// Keep the scroll position across a save (the page reloads after every action).
const SCROLL='ss-loc-scroll';
const saved=sessionStorage.getItem(SCROLL);
if(saved!==null){sessionStorage.removeItem(SCROLL);if(!location.hash)window.scrollTo(0,+saved);}

function apply(){/* Apply the current search and selection filters. */
  const picked=new Set(boxes.filter(b=>/* Keep only matching items. */b.checked).map(b=>/* Convert this item for display. */b.value)),term=search.value.trim().toLowerCase();
  let shownCards=0;
  groups.forEach(g=>{/* Apply this step to each matching item. */
    const on=picked.has(g.dataset.locGroup);g.hidden=!on;if(!on)return;
    let n=0;g.querySelectorAll('.stock-card').forEach(c=>{/* Apply this step to each matching item. */const hit=!term||c.dataset.search.includes(term);c.hidden=!hit;if(hit)n++;});
    shownCards+=n;
    g.querySelector('.loc-empty').hidden=n>0;
    // With a search, hide places with no match so the matching ones stand out.
    if(term&&!n)g.hidden=true;
  });
  boxes.forEach(b=>/* Apply this step to the item. */b.closest('.loc-chip').classList.toggle('is-picked',b.checked));
  nothing.hidden=picked.size>0;
  nomatch.hidden=!(picked.size&&term&&!shownCards);nomatch.querySelector('[data-term]').textContent=search.value.trim();
  count.textContent=picked.size?`${picked.size} of ${boxes.length} selected · ${shownCards} ${shownCards===1?'product':'products'}`:'';
  const url=new URL(location.href);url.search='';url.hash='';
  if(picked.size)picked.forEach(v=>/* Apply this step to the item. */url.searchParams.append('loc',v));else url.searchParams.set('loc','none');
  if(term)url.searchParams.set('q',search.value.trim());
  history.replaceState(null,'',url);
}
boxes.forEach(b=>/* Apply this step to the item. */b.addEventListener('change',apply));
search.addEventListener('input',apply);
form.addEventListener('submit',e=>{/* Validate or save the submitted form. */e.preventDefault();apply();});
document.querySelectorAll('[data-loc-all]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>{/* Handle the selected action. */boxes.forEach(x=>/* Apply this step to the item. */x.checked=true);apply();}));
document.querySelectorAll('[data-loc-clear]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>{/* Handle the selected action. */boxes.forEach(x=>/* Apply this step to the item. */x.checked=false);apply();}));
apply();

// Every action form returns to this page with the same selection, search and scroll position.
document.querySelectorAll('form[data-keep-selection]').forEach(f=>/* Apply this step to the item. */f.addEventListener('submit',e=>{/* Validate or save the submitted form. */
  if(e.defaultPrevented)return;
  f.querySelectorAll('input[data-keep]').forEach(i=>/* Apply this step to the item. */i.remove());
  const add=(n,v)=>{/* Validate or save the submitted form. */const i=document.createElement('input');i.type='hidden';i.name=n;i.value=v;i.dataset.keep='';f.append(i);};
  boxes.filter(b=>/* Keep only matching items. */b.checked).forEach(b=>/* Apply this step to the item. */add('loc',b.value));if(search.value.trim())add('q',search.value.trim());
  sessionStorage.setItem(SCROLL,String(window.scrollY));
}));
document.querySelectorAll('dialog [data-close]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>/* Handle this control event. */b.closest('dialog').close()));
// Close an open ⋯ / More menu when choosing from it or clicking elsewhere.
document.addEventListener('click',e=>{/* Handle the selected action. */document.querySelectorAll('details.loc-menu[open]').forEach(d=>{/* Handle the selected action. */
  if(!d.contains(e.target)||e.target.closest('.loc-menu-list button[type=button]'))d.open=false;});});
const canDialog=typeof HTMLDialogElement==='function';

// Add / Move / Refill / Count stock.
const dlg=document.getElementById('stock-dialog'),sf=dlg.querySelector('form');
const from=sf.querySelector('[data-role=from]'),to=sf.querySelector('[data-role=to]'),qty=sf.querySelector('input[name=quantity]');
const counted=sf.querySelector('input[name=counted]'),preview=sf.querySelector('[data-preview]'),over=sf.querySelector('[data-over]');
const overBox=over&&over.querySelector('input[name=allow_over]'),overWhy=sf.querySelector('[data-over-reason]');
const submit=sf.querySelector('[data-submit]'),countReason=sf.querySelector('[data-show="count"] input[name=reason]');let mode='add',pid=null;
const TEXT={
  add:['Add stock','New stock arriving, such as a delivery. The store total goes up. To shift stock you already have, use Move stock.','Add stock'],
  move:['Move stock','Shift stock you already have from one place to another. The store total does not change.','Move stock'],
  refill:['Refill','Bring stock from the backroom (or another place) up to this spot’s target. The store total does not change.','Refill'],
  count:['Count','Enter how many you can actually see here. The owner’s count updates stock straight away; a staff count waits for approval.','Save count'],
};
function room(l,after){/* Describe the remaining capacity of this location. */const cap=spaceAt(pid,l);if(cap===undefined)return {text:'capacity not set',over:false};
  const free=cap-after;return {text:free>0?`room for ${free} more`:free===0?'fills the space':`${-free} over the space of ${cap}`,over:free<0};}
function showFields(){/* Display the fields for the selected stock action. */
  // Only the fields for this action are shown AND sent (two fields share the name "reason").
  sf.querySelectorAll('[data-show]').forEach(el=>{/* Apply this step to each matching item. */const on=el.dataset.show.split(' ').includes(mode);el.hidden=!on;
    el.querySelectorAll('input,select').forEach(i=>/* Apply this step to the item. */i.disabled=!on);});
  qty.required=mode!=='count';counted.required=mode==='count';
  sf.querySelector('[data-show="add"] input[name=reason]').required=mode==='add';
  sf.querySelector('[data-from-label]').textContent=mode==='count'?'Place':'From';
}
function update(){/* Refresh the visible counts, totals or controls after an edit. */
  const n=parseInt(qty.value,10)||0;let lines=[],bad='',tooFull=false;
  sf.expected_from.value=mode==='add'?'':stockAt(pid,from.value);
  sf.expected_to.value=mode==='count'?'':stockAt(pid,to.value);
  if(mode==='count'){
    const now=stockAt(pid,from.value),c=counted.value===''?null:parseInt(counted.value,10);
    lines.push(`StockSense says <strong>${units(now,pid)}</strong> at ${place(from.value)}.`);
    if(c!==null&&c>=0)lines.push(c===now?'That matches. Nothing will change.':`Difference: <strong>${c>now?'+':''}${c-now}</strong>. Add a reason below.`);
    if(c===null||c<0)bad='Enter how many you counted (0 or more).';
    countReason.required=c!==null&&c!==now;
  }else if(mode==='add'){
    const now=stockAt(pid,to.value),after=now+n,r=room(to.value,after);tooFull=r.over;
    lines.push(`<strong>${place(to.value)}</strong>: ${units(now,pid)} → <strong>${units(after,pid)}</strong> · ${r.text}`);
    lines.push('Store total goes up by '+units(n,pid)+'.');
  }else{
    const have=stockAt(pid,from.value),there=stockAt(pid,to.value),r=room(to.value,there+n);tooFull=r.over;
    if(from.value===to.value)bad='Choose two different places.';
    else if(n>have)bad=`Only ${units(have,pid)} at ${place(from.value)}.`;
    lines.push(`<strong>${place(from.value)}</strong>: ${units(have,pid)} → ${units(Math.max(have-n,0),pid)}`);
    lines.push(`<strong>${place(to.value)}</strong>: ${units(there,pid)} → <strong>${units(there+n,pid)}</strong> · ${r.text}`);
    lines.push('Store total stays the same.');
  }
  if(mode!=='count'&&n<1)bad='Enter a quantity of at least 1.';
  if(data.status[to.value]==='unavailable'&&mode!=='count')lines.push(`${place(to.value)} is marked unavailable (no sales from there).`);
  const unfit=mode!=='count'&&(data.unsuitable||{})[pid+':'+to.value];
  if(unfit)lines.push(`<span class="loc-warn">${esc(unfit)}</span>`);
  if(over){over.hidden=!tooFull;if(!tooFull&&overBox)overBox.checked=false;}
  const ticked=overBox&&overBox.checked;
  if(overWhy){overWhy.hidden=!ticked;overWhy.querySelector('input').required=!!ticked;}
  const overOk=!tooFull||ticked;
  preview.innerHTML=(bad?`<p class="loc-warn">${bad}</p>`:'')+(tooFull?`<p class="loc-warn">Not enough room at ${place(to.value)} for this many.</p>`:'')+lines.map(l=>/* Convert this item for display. */`<p>${l}</p>`).join('');
  submit.disabled=!!bad||!overOk;
}
[from,to,qty,counted].forEach(el=>/* Apply this step to the item. */el.addEventListener('input',update));if(overBox)overBox.addEventListener('change',update);
document.querySelectorAll('[data-stock]').forEach(a=>/* Apply this step to the item. */a.addEventListener('click',e=>{/* Handle the selected action. */
  if(!canDialog)return;  // very old browser: follow the link to the full form
  e.preventDefault();mode=a.dataset.stock;pid=a.dataset.product;const loc=a.dataset.location,p=data.products[pid];
  sf.action.value=mode;sf.product_id.value=pid;
  dlg.querySelector('#stock-dialog-title').textContent=TEXT[mode][0]+' · '+p.name;
  dlg.querySelector('[data-mode-help]').textContent=TEXT[mode][1];
  dlg.querySelectorAll('[data-unit]').forEach(u=>/* Apply this step to the item. */u.textContent='('+p.many+')');
  showFields();sf.querySelectorAll('input[name=reason],input[name=override_reason]').forEach(i=>/* Apply this step to the item. */i.value='');
  qty.value=1;counted.value='';if(overBox)overBox.checked=false;
  const others=[...from.options].filter(o=>/* Keep only matching items. */o.value!==loc);
  if(mode==='add'){to.value=loc;}
  else if(mode==='count'){from.value=loc;}
  else if(mode==='refill'){  // into this spot, from wherever else has the most
    to.value=loc;const src=others.sort((x,y)=>/* Compute this value for the current item. */stockAt(pid,y.value)-stockAt(pid,x.value))[0];
    from.value=src?src.value:loc;
    // Suggest: up to the target, no more than the source has, and no more than fits here (when space is set).
    const space=spaceAt(pid,loc),fits=space===undefined?Infinity:Math.max(space-stockAt(pid,loc),0);
    qty.value=Math.max(1,Math.min(+a.dataset.amount||1,src?stockAt(pid,src.value):1,fits));}
  else if(stockAt(pid,loc)>0){from.value=loc;to.value=others[0]?others[0].value:loc;}
  else{const src=others.find(o=>/* Find a matching item. */stockAt(pid,o.value)>0);from.value=src?src.value:loc;to.value=loc;}  // empty here: move stock in
  submit.textContent=TEXT[mode][2];
  update();dlg.showModal();(mode==='count'?counted:qty).select();
}));

// Configure capacity (owner): product slots at a place.
const cap=document.getElementById('capacity-dialog');
if(cap){const cf=cap.querySelector('form');
  document.querySelectorAll('[data-capacity]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>{/* Handle the selected action. */
    cf.location_id.value=b.dataset.location;cf.slots.value=b.dataset.slots||'';
    cap.querySelector('[data-place]').textContent=data.locations[b.dataset.location]||'';
    cap.showModal();cf.slots.focus();
  }));
}

// Levels & space (owner): assign a product here with minimum, target, space and slot need.
const plan=document.getElementById('plan-dialog');
if(plan){const pf=plan.querySelector('form'),pick=plan.querySelector('[data-pick-product]');
  const fill=()=>{/* Process this location search and stock actions callback. */const l=pf.location_id.value,p=pf.product_id.value,k=p+':'+l,lv=data.plans[k]||{};
    pf.minimum.value=lv.min??'';pf.target.value=lv.target??'';pf.slots.value=lv.slots||1;pf.space.value=data.space[k]??'';
    plan.querySelectorAll('[data-unit]').forEach(u=>/* Apply this step to the item. */u.textContent=data.products[p]?'('+data.products[p].many+')':'');
    plan.querySelector('[data-remove]').hidden=!(k in data.plans);};
  pf.product_id.addEventListener('change',fill);
  document.querySelectorAll('[data-plan]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>{/* Handle the selected action. */
    pf.location_id.value=b.dataset.location;plan.querySelector('[data-place]').textContent=data.locations[b.dataset.location]||'';
    const fixed=!!b.dataset.product;pick.hidden=fixed;
    if(fixed)pf.product_id.value=b.dataset.product;
    plan.querySelector('#plan-dialog-title').textContent=fixed?'Levels & space · '+data.products[b.dataset.product].name:'Assign a product';
    fill();plan.showModal();(fixed?pf.minimum:pf.product_id).focus();
  }));
  plan.querySelector('[data-remove]').addEventListener('click',e=>{/* Handle the selected action. */
    if(!confirm('Unassign this product from here? Its levels and space settings are removed.'))e.preventDefault();});
}

// Add or edit a location (owner).
const ed=document.getElementById('loc-edit-dialog');
if(ed){const ef=ed.querySelector('form');
  document.querySelectorAll('[data-edit-loc]').forEach(b=>/* Apply this step to the item. */b.addEventListener('click',()=>{/* Handle the selected action. */
    const id=b.dataset.editLoc,m=id?data.meta[id]:null;ef.reset();ef.location_id.value=id||'';
    ed.querySelector('#loc-edit-title').textContent=m?'Edit '+m.name:'Add location';
    if(m){ef.name.value=m.name;ef.code.value=m.code;ef.place_type.value=m.type;ef.status.value=m.status;
      ef.description.value=m.description;ef.directions.value=m.directions;ef.parent_id.value=m.parent;}
    // A place can't sit inside itself.
    [...ef.parent_id.options].forEach(o=>/* Apply this step to the item. */o.disabled=!!id&&o.value===id);
    ed.querySelector('[data-remove-photo]').hidden=!(m&&m.photo);
    ef.querySelector('[data-submit]').textContent=m?'Save changes':'Add location';
    ed.showModal();ef.name.focus();
  }));
}
});
