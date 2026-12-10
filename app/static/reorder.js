// Reorder assistant: live selection summary (products, suppliers, estimated cost) for "Review supplier drafts".
(function(){/* Handle this callback for the current control. */
  const form=document.querySelector('[data-reorder-form]'), box=document.querySelector('[data-summary]');
  const raw=document.getElementById('reorder-data');
  if(!form||!box||!raw)return;
  const data=JSON.parse(raw.textContent), money=c=>/* Compute this value for the current item. */'$'+(c/100).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});
  const update=()=>{/* Process this reorder draft selection callback. */
    const picked=[...form.querySelectorAll('input[name=product_ids]:checked')].map(i=>/* Convert this item for display. */data[i.value]).filter(Boolean);
    const suppliers=new Set(picked.map(r=>/* Convert this item for display. */r.supplier)), known=picked.filter(r=>/* Keep only matching items. */r.cost!==null), unknown=picked.length-known.length;
    box.querySelector('[data-count]').textContent=picked.length;
    box.querySelector('[data-suppliers]').textContent=picked.length?`${suppliers.size} supplier${suppliers.size===1?'':'s'}`:'';
    box.querySelector('[data-cost]').textContent=picked.length?`Estimated ${money(known.reduce((s,r)=>/* Compute this value for the current item. */s+r.cost,0))}`+(unknown?` + ${unknown} without a cost`:''):'';
    box.querySelector('[data-review]').disabled=!picked.length;
  };
  form.addEventListener('change',update);update();
})();
