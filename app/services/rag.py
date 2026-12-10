"""Live store retrieval and citation-checked, extractive RAG.

Database facts are recomputed for each request. The model selects relevant fact
IDs; only their original text is displayed, never unsupported generated prose.
"""
from collections import Counter,OrderedDict
from datetime import datetime,timedelta
import math
import hashlib
import json
import re
from zoneinfo import ZoneInfo
from sqlalchemy import select,func
from flask import current_app
from ..extensions import db
from ..models import Store,Product,Supplier,Location,StockBalance,PurchaseOrder,DocumentImport,CountSession,StockMovement,User
from .common import DomainError
from .reorder import recommendations,utc_bounds
from .ask_provider import grounded_selection,ProviderError

STOP=set('a an the is are was were i my me we our you your what which how why can could should would do does did please tell about for of in on to and or with from this that it have has much many'.split())
EXPAND={'inventory':{'stock','product'},'restock':{'reorder','supplier'},'buy':{'reorder','supplier'},
        'selling':{'sales','sold'},'seller':{'sales','sold'},'profit':{'cost','price','revenue'},
        'margin':{'cost','price'},'waste':{'stock','count','expiry'},'contact':{'supplier','email','phone'},
        'cheapest':{'cost','price'},'bill':{'invoice','receipt'},'counting':{'count','stock'},
        'unsold':{'sales','sold'},'vendor':{'supplier','contact'},'call':{'phone','contact'},'shipping':{'supplier','lead'},'supplie':{'supplier'}}
GUIDES=[('Receiving a bill','/imports',[
 'To receive a delivery, upload a bill in Purchasing > Receive deliveries, check item names, quantities and unit costs, confirm its location and add the items.',
 'Uploading or re-reading a bill does not change stock until the delivery is confirmed.',
 'Goods that have not arrived belong in a purchase-order draft, not a received delivery.',
 'Purchase orders can be downloaded as PDF or opened as a supplier email draft. The email draft opens your mail application; StockSense does not send it automatically.',
 'Import till-sales CSV or Excel files through Sales > Import sales, map products, review quantities and confirm once. Confirmed imports record sales and deduct available stock, including historical-dated rows; do not import sales already recorded.',
 'To sell a new item, an owner must first set a positive selling price; receiving stock does not require setting that price.']),
 ('Stock review and shelf refill','/counts',[
 'Owners can request counts across products and locations; workers record physical counts and owners review differences before approval.',
 'Shelf refills move available units between locations without increasing total stock.',
 'Record expired, damaged or spoiled stock through Waste in Scan & record. Waste reduces inventory separately from sales; expiry dates and future batch expiry are not tracked.']),
 ('Limits of these business records','/reorder',[
 'Reorder suggestions use recorded sales, supplier lead time, safety days, stock and approved incoming orders; they are estimates.',
 'Recorded revenue is not net profit. Operating expenses, customer preferences and supplier reliability are not recorded.',
 'The records alone cannot establish why demand changed or prove that a supplier caused a stock problem.',
 'Configured supplier lead times are settings, not measured delivery performance.'])]


def tokens(text):
    """Small plural normalization keeps lexical retrieval lightweight and offline."""
    words=[w for w in re.findall(r'[\w-]+',text.casefold()) if w not in STOP and len(w)>1 and not w.isdigit()]
    return [w[:-1] if len(w)>3 and w.endswith('s') and w not in ('sales','status','business') else w for w in words]


def rank(question,documents,limit=12):
    """BM25-style ranking of individual, source-labeled facts."""
    words=set(tokens(question))
    for w in list(words): words.update(EXPAND.get(w,set()))
    counts=[Counter(tokens(d['title']+' '+d['text'])) for d in documents]
    average=sum(sum(c.values()) for c in counts)/max(1,len(counts))
    frequency=Counter(w for c in counts for w in c)
    ranked=[]
    for document,count in zip(documents,counts):
        score=0;size=sum(count.values())
        for w in words:
            tf=count[w]
            if tf: score+=math.log(1+(len(counts)-frequency[w]+.5)/(frequency[w]+.5))*tf*2.2/(tf+1.2*(.25+.75*size/max(1,average)))
        if score>0: ranked.append((score,document))
    ranked.sort(key=lambda pair:(-pair[0],pair[1]['id']))
    return [d for _,d in ranked[:limit]]


def collect(actor,question,context=None,prepared=None):
    """Build bounded, current evidence from this owner's store, plus app guidance."""
    from .ask import local_plan,date_range,money
    store=db.session.get(Store,actor.store_id)
    today=datetime.now(ZoneInfo(store.timezone)).date()
    plan=prepared if prepared is not None else local_plan(question,context,today)
    start,end=date_range(plan,today);lo,hi=utc_bounds(start,end+timedelta(days=1),store.timezone)
    facts=[]
    def add(ident,title,url,text):
        """Add this piece of content to the retrieval index."""
        facts.append({'id':ident,'title':title,'url':url,'text':text})
    products=db.session.scalars(select(Product).where(Product.store_id==actor.store_id,Product.archived.is_(False)).order_by(Product.id).limit(200)).all()
    pids=[p.id for p in products]
    suppliers=db.session.scalars(select(Supplier).where(Supplier.store_id==actor.store_id,Supplier.archived.is_(False)).order_by(Supplier.id).limit(100)).all()
    supplier_map={s.id:s for s in suppliers}
    balances=db.session.execute(select(StockBalance.product_id,StockBalance.quantity,Location.code,Location.name).join(Location,(Location.id==StockBalance.location_id)&(Location.store_id==StockBalance.store_id)).where(StockBalance.store_id==actor.store_id,StockBalance.product_id.in_(pids))).all()
    by_product={}
    for pid,qty,code,name in balances: by_product.setdefault(pid,[]).append((qty,code,name))
    from .revenue import by_product as takings
    sales={pid:(t['units'],t['net']) for pid,t in takings(actor.store_id,lo,hi).items()}  # net of discounts and refunds
    recs={r['product'].id:r for r in recommendations(actor.store_id,today)}
    wasted={pid:int(qty) for pid,qty in db.session.execute(select(StockMovement.product_id,func.sum(-StockMovement.delta)).where(StockMovement.store_id==actor.store_id,StockMovement.kind=='waste',StockMovement.created_at>=lo,StockMovement.created_at<hi).group_by(StockMovement.product_id)).all()}
    stock_value=sum(sum(row[0] for row in by_product.get(p.id,[]))*p.cost_cents for p in products)
    sold_total=sum(qty for pid,(qty,revenue) in sales.items() if pid in pids)
    revenue_total=sum(revenue for pid,(qty,revenue) in sales.items() if pid in pids)
    add('T.overview','store business overview summary performance focus','/',f'For {len(products)} retrieved active products: current stock value at catalog cost {money(stock_value)}; recorded sales {sold_total} units and {money(revenue_total)} revenue from {start} through {end} ({store.timezone}). Revenue is not profit.')
    low=[recs[p.id] for p in products if recs[p.id]['low']]
    low.sort(key=lambda r:(r['stock']-r['threshold'],r['product'].name))
    names='; '.join(f"{r['product'].name}: {r['stock']} on hand, threshold {r['threshold']}" for r in low[:5])
    add('T.attention','store business focus stock attention low shortage','/reorder',f'Among retrieved active products, {len(low)} are at or below their reorder threshold.'+(f' Up to five: {names}.' if names else ''))
    if re.search(r'profit|margin|money|cash|loss|earning',question,re.I):
        from .reporting import report
        financial=report(actor.store_id,start.isoformat(),end.isoformat())['money']
        url=f'/?start={start.isoformat()}&end={end.isoformat()}'
        add('T.money','business gross profit margin money earnings',url,f'From {start} through {end}: recorded revenue {money(financial["revenue"])}, estimated cost of goods {money(financial["cogs"])}, estimated gross profit {money(financial["gross_profit"])} using current catalog costs. Operating expenses are excluded; this is not net profit.')
        add('T.cash','business cash tied up slow stock money',url,f'Estimated cash tied up in stock beyond 30 days of recent recorded demand: {money(financial["tied_cents"])}. This uses recent recorded sales, not a guarantee of future demand.')
        add('T.risk','business sales revenue at risk possible loss money',url,f'Estimated selling value of potential stock shortages before supplier lead time: {money(financial["at_risk_cents"])}. This is an estimate, not an observed or guaranteed loss.')
    from .ask import ranking_direction
    direction=ranking_direction(question)
    if direction:
        metric=None
        if re.search(r'waste|discard|throw',question,re.I):
            metric=('recorded waste units',lambda p:wasted.get(p.id,0),str)
        elif re.search(r'profit|contribution',question,re.I):
            metric=('estimated gross contribution at current costs',lambda p:sales.get(p.id,(0,0))[1]-sales.get(p.id,(0,0))[0]*p.cost_cents,money)
        elif re.search(r'revenue',question,re.I):
            metric=('recorded sales revenue',lambda p:sales.get(p.id,(0,0))[1],money)
        elif re.search(r'stock value|inventory value',question,re.I):
            metric=('current stock value at catalog cost',lambda p:sum(row[0] for row in by_product.get(p.id,[]))*p.cost_cents,money)
        elif re.search(r'stock|quantity|on hand',question,re.I):
            metric=('current stock units',lambda p:sum(row[0] for row in by_product.get(p.id,[])),str)
        if metric:
            label,value,format_value=metric
            low_first=direction=='slow_sellers'
            ordered=sorted(products,key=lambda p:((value(p) if low_first else -value(p)),p.name))[:plan['limit']]
            listing='; '.join(f'{p.name}: {format_value(value(p))}' for p in ordered)
            add('T.rank',label+' ranking highest lowest products','/',f'{label.capitalize()}, {"lowest" if low_first else "highest"} first, among {len(products)} retrieved active products from {start} through {end}: {listing}.')
    for p in products:
        stock=sum(row[0] for row in by_product.get(p.id,[]));sold,revenue=sales.get(p.id,(0,0));r=recs[p.id]
        title=p.name+' '+p.sku;url=f'/products/{p.id}'
        add(f'P{p.id}.stock',title,url,f'{p.name} ({p.sku}), category {p.category}: {stock} {p.unit} on hand.')
        add(f'P{p.id}.barcode',title+' barcode package code',url,f'{p.name} ({p.sku}): manufacturer barcode {p.barcode or "not linked"}.')
        add(f'P{p.id}.price',title+' cost price margin',url,f'{p.name}: catalog unit cost {money(p.cost_cents)}, selling price {money(p.price_cents)}, price minus cost {money(p.price_cents-p.cost_cents)} per unit before other expenses. This is not net profit.')
        add(f'P{p.id}.sales',title+' sales revenue',url,f'{p.name}: {sold} units sold and {money(revenue)} recorded revenue from {start} through {end} ({store.timezone}).')
        add(f'P{p.id}.reorder',title+' reorder',url,f'{p.name}: suggested reorder {r["suggested"]} units, threshold {r["threshold"]}, approved incoming {r["incoming"]}; calculated from recorded sales, not a guaranteed forecast.')
        waste=wasted.get(p.id,0)
        add(f'P{p.id}.waste',title+' waste expired damaged spoiled writeoff',url,f'{p.name}: {waste} units recorded as waste from {start} through {end}; write-off value {money(waste*p.cost_cents)} at current catalog cost. Waste is not a sale.')
        add(f'P{p.id}.gross',title+' gross profit margin contribution',url,f'{p.name}: estimated gross contribution {money(revenue-sold*p.cost_cents)} from {start} through {end}, using recorded sale prices and current catalog costs. This excludes operating expenses and is not net profit.')
        supplier=supplier_map.get(p.supplier_id)
        if supplier: add(f'P{p.id}.supplier',title+' supplier',url,f'{p.name} is supplied by {supplier.name}.')
        locations='; '.join(f'{code} ({name}): {qty} {p.unit}' for qty,code,name in by_product.get(p.id,[])[:10] if qty)
        if locations: add(f'P{p.id}.locations',title+' location',url,f'{p.name} stock locations (up to 10 shown): {locations}.')
    for s in suppliers:
        add(f'S{s.id}.lead',s.name+' supplier lead time',f'/suppliers/{s.id}',f'Supplier {s.name}: configured lead time {s.lead_time_days} days and safety allowance {s.safety_days} days.')
        add(f'S{s.id}.contact',s.name+' supplier contact email phone',f'/suppliers/{s.id}',f'Supplier {s.name}: email {s.email or "not recorded"}; phone {s.phone or "not recorded"}; address {s.address or "not recorded"}.')
    if suppliers:
        best=min(suppliers,key=lambda s:(s.lead_time_days,s.name))
        add('S.compare','supplier shortest fastest lead time comparison','/suppliers',f'Among {len(suppliers)} retrieved active suppliers, {best.name} has the smallest configured lead time: {best.lead_time_days} days. This is a setting, not measured delivery performance.')
    for order in db.session.scalars(select(PurchaseOrder).where(PurchaseOrder.store_id==actor.store_id).order_by(PurchaseOrder.id.desc()).limit(50)):
        supplier=supplier_map.get(order.supplier_id)
        add(f'O{order.id}',f'purchase order {order.id}',f'/orders/{order.id}',f'Purchase order #{order.id}: status {order.status}, supplier {supplier.name if supplier else "outside retrieval window or archived"}, created {order.created_at} UTC; approved {order.approved_at or "not recorded"} UTC; received {order.received_at or "not recorded"} UTC; {len(order.items)} product lines; recorded line cost {money(sum(line.quantity*line.cost_cents for line in order.items))}.')
    for d in db.session.scalars(select(DocumentImport).where(DocumentImport.store_id==actor.store_id).order_by(DocumentImport.id.desc()).limit(50)):
        m=d.data.get('metadata',{})
        add(f'D{d.id}','bill invoice '+m.get('reference','')+' '+m.get('supplier_name',''),f'/imports/{d.id}',f'Bill #{d.id} saved metadata: supplier {m.get("supplier_name") or "not recorded"}, reference {m.get("reference") or "not recorded"}, status {d.status}, {len(d.data.get("lines",[]))} item rows, total {m.get("total") or "not recorded"} {m.get("currency","USD")}. Check extracted values against the original bill.')
    for sheet in db.session.scalars(select(CountSession).where(CountSession.store_id==actor.store_id).order_by(CountSession.id.desc()).limit(50)):
        add(f'C{sheet.id}','stock count review '+sheet.title,f'/stocktakes/{sheet.id}',f'Stock review #{sheet.id} ({sheet.title}): status {sheet.status}; due {sheet.due_date or "not set"}.')
    movements=db.session.execute(select(StockMovement,Product.name,Location.code,User.name).join(Product,(Product.id==StockMovement.product_id)&(Product.store_id==StockMovement.store_id)).join(Location,(Location.id==StockMovement.location_id)&(Location.store_id==StockMovement.store_id)).join(User,(User.id==StockMovement.actor_id)&(User.store_id==StockMovement.store_id)).where(StockMovement.store_id==actor.store_id).order_by(StockMovement.id.desc()).limit(50)).all()
    for m,name,code,person in movements:
        add(f'M{m.id}',name+' movement history activity',f'/products/{m.product_id}',f'Stock movement #{m.id}: {name}, location {code}, quantity change {m.delta:+d}, action {m.kind}, recorded by {person} at {m.created_at} UTC. Recorded reason: {m.reason}.')
    for i,(title,url,texts) in enumerate(GUIDES):
        for j,text in enumerate(texts): add(f'G{i}.{j}',title,url,text)
    return [f for f in facts if visible(actor,f)],plan,store


def visible(actor,fact):
    """Staff only get evidence they may see on the pages themselves (Settings → Staff permissions); owners get all."""
    from .access import can
    ident,text=fact['id'],fact['text']
    if not can(actor,'see_money') and '$' in text: return False
    if not can(actor,'sales') and (ident.endswith('.sales') or ident in ('T.overview','T.rank') or re.search(r'\b(sold|revenue)\b',text)): return False
    if not can(actor,'suppliers') and ident.endswith('.contact'): return False
    if not can(actor,'purchasing') and (re.fullmatch(r'O\d+',ident) or ident.endswith('.reorder')): return False
    if not can(actor,'receive') and re.fullmatch(r'D\d+',ident): return False
    return True


def verify_selection(raw,evidence):
    """Fail closed on invented citations, prose, missing support or extra fields."""
    if not isinstance(raw,dict) or set(raw)!={'supported','fact_ids','gap'} or type(raw['supported']) is not bool: raise ProviderError('Invalid grounded response.')
    if raw['gap'] not in ('none','not_recorded','cause_unknown','out_of_scope','needs_detail'): raise ProviderError('Invalid evidence status.')
    ids=raw['fact_ids']
    if not isinstance(ids,list) or len(ids)>5 or any(not isinstance(i,str) or i not in evidence for i in ids) or len(set(ids))!=len(ids): raise ProviderError('Unverifiable citation.')
    if raw['supported'] and (not ids or raw['gap']!='none'): raise ProviderError('Missing support.')
    if not raw['supported'] and ids: raise ProviderError('Unsupported response has assertions.')
    return ids


def answer_from_records(actor,question,context=None,prepared=None,select_model=True):
    """Retrieve, select evidence, verify citations, then render the original fact text."""
    from .ask import validate_plan
    from .access import can
    if not actor.active or not can(actor,'ask'): raise DomainError('Your account does not include Ask StockSense. Ask the store owner.')
    if not isinstance(question,str) or not 1<=len(question.strip())<=500: raise DomainError('Ask a question using 1–500 characters.')
    hidden=None  # say plainly when the answer needs something this account can't see
    if not can(actor,'suppliers') and re.search(r'\b(e-?mail|phone|contact|address|call)\b',question,re.I) and re.search(r'supplier|dairy|supplies|pantry|vendor',question,re.I):
        hidden='Supplier contact details are not included in your account'
    elif not can(actor,'see_money') and re.search(r'\b(cost|costs|profit|margin|revenue|money|worth|value|spend|spent|takings|earn\w*)\b',question,re.I):
        hidden='Costs and money figures are not included in your account'
    if hidden:
        store=db.session.get(Store,actor.store_id)
        return dict(title=hidden,summary='Ask the store owner to turn this on for you in Staff permissions.'+(' Selling prices are shown on each product.' if can(actor,'see_prices') else ''),
                    headers=[],rows=[],notes=[],links=[],sources=[],claims=[],engine='StockSense',fallback='',total=0,context={},
                    checked=datetime.now(ZoneInfo(store.timezone)).strftime('%Y-%m-%d %H:%M'),timezone=store.timezone)
    previous=context.get('rag_question','') if context else ''
    followup=bool(re.search(r'^(and|what about|how about)|\b(it|that|those|them)\b',question,re.I))
    search=(prepared.get('retrieval_query') or question) if prepared is not None else (question+' '+previous if followup else question)
    facts,plan,store=collect(actor,search,context if followup else None,prepared=prepared)
    # Do not let an answer about a named item drift to other retrieved products.
    products=db.session.scalars(select(Product).where(Product.store_id==actor.store_id,Product.archived.is_(False))).all()
    named=[p for p in products if p.name.casefold() in search.casefold() or re.search(r'(?<!\w)'+re.escape(p.sku)+r'(?!\w)',search,re.I)]
    if named:
        urls={f'/products/{p.id}' for p in named}
        facts=[f for f in facts if (not f['url'].startswith('/products/') or f['url'] in urls) and not f['id'].startswith('T.')]
        if not re.search(r'other|alternative|all.+supplier|compare.+supplier|supplier.+compare',search,re.I):
            supplier_prefixes=tuple(f'S{p.supplier_id}.' for p in named)
            facts=[f for f in facts if not f['id'].startswith('S') or f['id'].startswith(supplier_prefixes)]
    ranked=rank(search,facts)
    selected=[];budget=2800
    for fact in ranked:
        if len(fact['text'])<=budget:
            selected.append(fact);budget-=len(fact['text'])
    evidence={f['id']:f for f in selected}
    result=dict(title='Answer from your records',summary='',headers=[],rows=[],notes=[],links=[],sources=selected,claims=[],
        engine='Evidence retrieval',fallback='',checked=datetime.now(ZoneInfo(store.timezone)).strftime('%Y-%m-%d %H:%M'),timezone=store.timezone,total=0,
        context={**validate_plan(plan),'rag_question':question})
    if not evidence:
        result.update(title='I do not have evidence for that',summary='No relevant store records or StockSense guidance matched. Ask about your business records or provide more detail.')
        return result
    if not select_model:
        result.update(title='Related records',summary='Retrieved evidence only; the AI did not interpret this request.',notes=[f'Retrieved {len(selected)} relevant facts. No generated answer or numerical query is being shown.'])
        return result
    try:
        # Cache only validated answers against the exact current evidence. Any stock,
        # price, date, source or provider change produces a different key.
        c=current_app.config
        fingerprint=json.dumps([actor.store_id,actor.id,question,previous if followup else '',
            c['ASK_PROVIDER'],c['ASK_GEMINI_MODEL'],c['ASK_OLLAMA_MODEL'],c.get('ASK_GEMINI_ANSWER','on'),
            {key:f['text'] for key,f in evidence.items()}],sort_keys=True)
        key=hashlib.sha256(fingerprint.encode()).hexdigest()
        cache=current_app.extensions.setdefault('rag_verified_cache',OrderedDict())
        if key in cache:
            raw,engine=cache[key];cache.move_to_end(key)
            engine+=' · cached selection, records rechecked'
        else:
            raw,engine=grounded_selection(question,previous if followup else '',{key:f['text'] for key,f in evidence.items()})
            verify_selection(raw,evidence)
            if raw['supported']:
                cache[key]=(raw,engine)
                while len(cache)>64: cache.popitem(last=False)
        ids=verify_selection(raw,evidence);result['engine']=engine
        if ids:
            result['summary']='The retrieved records support these facts:'
            result['claims']=[evidence[i] for i in ids]
        else:
            result['title']='I cannot establish that from the records'
            result['summary']={'cause_unknown':'These records do not establish the cause.','not_recorded':'I could not find enough supporting information in the retrieved records.','out_of_scope':'This needs information outside StockSense.','needs_detail':'Please specify the product, supplier, date range or comparison you mean.','none':'The evidence is insufficient to answer.'}[raw['gap']]
    except ProviderError:
        result.update(title='Related records',summary='I could not verify an AI answer. You can inspect the retrieved evidence below.',fallback='Evidence-only fallback: no generated answer is being shown.')
    result['notes']=[f'Retrieved {len(selected)} relevant facts from {len(facts)} candidate facts. This is not an exhaustive audit.',
      'Retrieval covers up to 200 active products, 100 active suppliers and the latest 50 orders, bills, count sheets and movements of each type. Each sales fact shows its date range.']
    return result
