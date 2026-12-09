// Stock reviews: new-review selection (live row count, limit, overlap), counting helpers (Counted zero, find a row by scan).
(function(){
  const form=document.querySelector('[data-review-form]');
  if(form){
    const plan=JSON.parse(document.getElementById('review-plan').textContent);
    const items=[...form.querySelectorAll('[data-pick-item]')];
    const search=form.querySelector('[data-pick-search]'),category=form.querySelector('[data-pick-category]');
    const out=form.querySelector('[data-plan-summary]'),problem=form.querySelector('[data-plan-problem]'),submit=form.querySelector('[data-plan-submit]');
    const visible=form.querySelector('[data-visible-count]');
    const busy=new Set(plan.busy.map(p=>p[0]+':'+p[1]));
    const checked=name=>[...form.querySelectorAll(`input[name="${name}"]:checked`)].map(i=>Number(i.value));
    const plural=(n,w)=>`${n} ${w}${n===1?'':'s'}`;
    const filter=()=>{
      const term=search.value.toLowerCase().trim();let n=0;
      items.forEach(i=>{i.hidden=!(i.dataset.search.includes(term)&&(!category.value||i.dataset.category===category.value));if(!i.hidden)n++;});
      visible.textContent=`${n} matching`;
    };
    const update=()=>{
      const products=checked('product_ids'),locations=checked('location_ids');
      const scope=form.querySelector('input[name=scope]:checked').value;
      let rows=0,clash=0;
      locations.forEach(l=>{const here=new Set(plan.contents[String(l)]||[]);products.forEach(p=>{if(scope==='all'||here.has(p)){rows++;if(busy.has(p+':'+l))clash++;}});});
      form.querySelectorAll('input[name=location_ids]').forEach(i=>i.closest('label').classList.toggle('is-picked',i.checked));
      out.textContent=`${plural(products.length,'product')} · ${plural(locations.length,'location')} · ${plural(rows,'position')} to count`;
      let why='';
      if(products.length&&locations.length&&!rows)why='None of these products are assigned to or stocked at these locations. Choose “Every selected product…” to count them anyway.';
      else if(rows>plan.max)why=`One sheet holds up to ${plan.max} positions. Split this into smaller reviews.`;
      else if(clash)why=`${plural(clash,'position')} already on another open review. Finish or cancel it first.`;
      problem.textContent=why;
      submit.disabled=!rows||!!why;
    };
    search.addEventListener('input',filter);category.addEventListener('change',filter);
    form.querySelector('[data-pick-matching]').addEventListener('click',()=>{items.forEach(i=>{if(!i.hidden)i.querySelector('input').checked=true;});update();});
    form.querySelector('[data-pick-clear]').addEventListener('click',()=>{items.forEach(i=>i.querySelector('input').checked=false);update();});
    form.querySelectorAll('[data-pick-all]').forEach(b=>b.addEventListener('click',()=>{form.querySelectorAll(`input[name="${b.dataset.pickAll}"]`).forEach(i=>i.checked=true);update();}));
    form.addEventListener('change',update);filter();update();
  }
  // Counting screen.
  document.querySelectorAll('[data-zero]').forEach(b=>b.addEventListener('click',()=>{
    const input=document.getElementById(b.dataset.zero);input.value='0';input.dispatchEvent(new Event('input',{bubbles:true}));
  }));
  document.querySelectorAll('[data-count-row] input[type=number]').forEach(input=>input.addEventListener('input',()=>{
    const badge=input.closest('[data-count-row]').querySelector('[data-row-status]');
    if(badge)badge.textContent=input.value===''?'Not counted':'Counted (not saved yet)';
  }));
  const find=document.querySelector('[data-count-find]');
  if(find){
    const result=document.querySelector('[data-count-find-result]');
    find.addEventListener('keydown',e=>{
      if(e.key!=='Enter')return;
      e.preventDefault();
      const code=find.value.trim().toLowerCase();if(!code)return;
      const rows=[...document.querySelectorAll('[data-count-row]')].filter(r=>r.dataset.codes.split(' ').includes(code));
      document.querySelectorAll('.count-row.is-found').forEach(r=>r.classList.remove('is-found'));
      if(!rows.length){result.textContent=`Nothing on this sheet matches “${find.value.trim()}”. Use “Found a product that isn’t on this sheet?” below.`;return;}
      rows.forEach(r=>r.classList.add('is-found'));
      rows[0].scrollIntoView({block:'center'});rows[0].querySelector('input[type=number]').focus();
      result.textContent=rows.length>1?`Found at ${rows.length} locations on this sheet. Enter each count.`:'Found. Enter the count; scanning again won’t change it.';
      find.value='';
    });
  }
})();
