// Stock locations page: instant location picking + search, and the Add stock / Move stock / Set capacity dialogs.
// Without JavaScript the page still works: the Show button filters on the server and the stock links open full forms.
'use strict';
document.addEventListener('DOMContentLoaded',()=>{
const form=document.getElementById('loc-form');if(!form)return;
const data=JSON.parse(document.getElementById('loc-data').textContent);
const search=form.querySelector('input[name=q]'),boxes=[...form.querySelectorAll('input[name=loc]')];
const groups=[...document.querySelectorAll('[data-loc-group]')],count=document.getElementById('loc-count');
const nothing=document.getElementById('loc-nothing'),nomatch=document.getElementById('loc-nomatch');
form.querySelectorAll('[data-no-js]').forEach(b=>b.hidden=true);
const esc=t=>String(t).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const units=(n,id)=>{const p=data.products[id];return n+' '+esc(n===1?p.one:p.many);};
const stockAt=(p,l)=>data.stock[p+':'+l]||0, spaceAt=(p,l)=>data.space[p+':'+l];

function apply(){
  const picked=new Set(boxes.filter(b=>b.checked).map(b=>b.value)),term=search.value.trim().toLowerCase();
  let shownCards=0;
  groups.forEach(g=>{
    const on=picked.has(g.dataset.locGroup);g.hidden=!on;if(!on)return;
    let n=0;g.querySelectorAll('.stock-card').forEach(c=>{const hit=!term||c.dataset.search.includes(term);c.hidden=!hit;if(hit)n++;});
    shownCards+=n;
    g.querySelector('.loc-empty').hidden=n>0;
    // With a search, hide places with no match so the matching ones stand out.
    if(term&&!n)g.hidden=true;
  });
  boxes.forEach(b=>b.closest('.loc-chip').classList.toggle('is-picked',b.checked));
  nothing.hidden=picked.size>0;
  nomatch.hidden=!(picked.size&&term&&!shownCards);nomatch.querySelector('[data-term]').textContent=search.value.trim();
  count.textContent=picked.size?`${picked.size} of ${boxes.length} selected · ${shownCards} ${shownCards===1?'product':'products'}`:'';
  const url=new URL(location.href);url.search='';
  if(picked.size)picked.forEach(v=>url.searchParams.append('loc',v));else url.searchParams.set('loc','none');
  if(term)url.searchParams.set('q',search.value.trim());
  history.replaceState(null,'',url);
}
boxes.forEach(b=>b.addEventListener('change',apply));
search.addEventListener('input',apply);
form.addEventListener('submit',e=>{e.preventDefault();apply();});
document.querySelectorAll('[data-loc-all]').forEach(b=>b.addEventListener('click',()=>{boxes.forEach(x=>x.checked=true);apply();}));
document.querySelectorAll('[data-loc-clear]').forEach(b=>b.addEventListener('click',()=>{boxes.forEach(x=>x.checked=false);apply();}));
apply();

// Dialog forms return to this page with the same selection and search.
document.querySelectorAll('form[data-keep-selection]').forEach(f=>f.addEventListener('submit',()=>{
  f.querySelectorAll('input[data-keep]').forEach(i=>i.remove());
  const add=(n,v)=>{const i=document.createElement('input');i.type='hidden';i.name=n;i.value=v;i.dataset.keep='';f.append(i);};
  boxes.filter(b=>b.checked).forEach(b=>add('loc',b.value));if(search.value.trim())add('q',search.value.trim());
}));
document.querySelectorAll('dialog [data-close]').forEach(b=>b.addEventListener('click',()=>b.closest('dialog').close()));

// Add stock / Move stock.
const dlg=document.getElementById('stock-dialog'),sf=dlg.querySelector('form');
const from=sf.querySelector('[data-role=from]'),to=sf.querySelector('[data-role=to]'),qty=sf.querySelector('input[name=quantity]');
const reason=sf.querySelector('input[name=reason]'),preview=sf.querySelector('[data-preview]'),over=sf.querySelector('[data-over]');
const submit=sf.querySelector('[data-submit]');let mode='add',pid=null;
function room(l,after){const cap=spaceAt(pid,l);if(cap===undefined)return {text:'capacity not set',over:false};
  const free=cap-after;return {text:free>0?`room for ${free} more`:free===0?'fills the space':`${-free} over the space of ${cap}`,over:free<0};}
function update(){
  const n=parseInt(qty.value,10)||0,place=id=>esc(data.locations[id]||'');let lines=[],bad='',tooFull=false;
  if(mode==='add'){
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
  if(n<1)bad='Enter a quantity of at least 1.';
  over.hidden=!tooFull;if(!tooFull)over.querySelector('input').checked=false;
  const overOk=!tooFull||over.querySelector('input').checked;
  preview.innerHTML=(bad?`<p class="loc-warn">${bad}</p>`:'')+(tooFull?`<p class="loc-warn">Not enough room at ${place(to.value)} for this many.</p>`:'')+lines.map(l=>`<p>${l}</p>`).join('');
  submit.disabled=!!bad||!overOk;
}
[from,to,qty].forEach(el=>el.addEventListener('input',update));over.querySelector('input').addEventListener('change',update);
document.querySelectorAll('[data-stock]').forEach(a=>a.addEventListener('click',e=>{
  if(typeof dlg.showModal!=='function')return;  // very old browser: follow the link to the full form
  e.preventDefault();mode=a.dataset.stock;pid=a.dataset.product;const loc=a.dataset.location,p=data.products[pid];
  sf.action.value=mode==='add'?'add':'move';sf.product_id.value=pid;
  dlg.querySelector('#stock-dialog-title').textContent=(mode==='add'?'Add stock · ':'Move stock · ')+p.name;
  dlg.querySelector('[data-mode-help]').textContent=mode==='add'
    ?'New stock arriving, such as a delivery. The store total goes up. To shift stock you already have, use Move stock.'
    :'Shift stock you already have from one place to another. The store total does not change.';
  dlg.querySelector('[data-unit]').textContent='('+p.many+')';
  sf.querySelectorAll('[data-add-only]').forEach(x=>x.hidden=mode!=='add');sf.querySelectorAll('[data-move-only]').forEach(x=>x.hidden=mode==='add');
  reason.required=mode==='add';reason.value='';qty.value=1;
  if(mode==='add'){to.value=loc;}
  else if(stockAt(pid,loc)>0){from.value=loc;const other=[...to.options].find(o=>o.value!==loc);to.value=other?other.value:loc;}
  else{const src=[...from.options].find(o=>stockAt(pid,o.value)>0);from.value=src?src.value:loc;to.value=loc;}  // empty here: move stock in
  submit.textContent=mode==='add'?'Add stock':'Move stock';
  update();dlg.showModal();qty.select();
}));

// Set capacity (owner).
const cap=document.getElementById('capacity-dialog');
if(cap){const cf=cap.querySelector('form');
  document.querySelectorAll('[data-capacity]').forEach(b=>b.addEventListener('click',()=>{
    cf.location_id.value=b.dataset.location;cf.slots.value=b.dataset.slots||'';
    cap.querySelector('[data-place]').textContent=data.locations[b.dataset.location]||'';
    const withProduct=!!b.dataset.product,box=cap.querySelector('[data-product-only]');box.hidden=!withProduct;
    cf.product_id.value=withProduct?b.dataset.product:'';cf.space.disabled=!withProduct;cf.product_id.disabled=!withProduct;
    if(withProduct){const p=data.products[b.dataset.product];cf.space.value=b.dataset.space||'';
      cap.querySelector('[data-product-name]').textContent=p.name;cap.querySelector('[data-unit]').textContent=p.many;}
    cap.showModal();(withProduct?cf.space:cf.slots).focus();
  }));
}
});
