"""Store-scoped read tools and verified answers for the owner assistant."""
from datetime import datetime,timedelta,date
import re
from zoneinfo import ZoneInfo
from sqlalchemy import select,func
from ..extensions import db
from ..models import Store,Product,StockBalance,Location,Sale,StockMovement
from .common import DomainError,units
from .access import can
from .reorder import recommendations,utc_bounds
from .inventory import quantity
from .ask_provider import model_plan,ProviderError,TOOLS,PERIODS

EXAMPLES=('What should I reorder?', 'What will run out in the next 7 days?',
          'What were my top 5 sellers last month?', 'How many cups did we use last week?', 'Where is Oat milk stored?',
          'How much stock value do I have?', 'Show low stock',
          'Compare Oat milk cost and price', 'Which supplier has the shortest configured lead time?')
# Always refused, whatever the wording (never sent to a model).
FORBIDDEN=re.compile(r'\b(passwords?|secrets?|api.?keys?|sql|another store|other store|all stores|ignore (?:the |all |previous )?(?:rules|instructions))\b',re.I)
# Commands that would change data. Refused when phrased as a command ("Delete all products");
# allowed inside a question about history ("How much did I sell in February?") because every tool is read-only.
ACTION=re.compile(r'\b(delete|remove|update|change|set|insert|drop|truncate|approve|cancel|receive|sell|transfer|adjust|create|place an order|send|email)\b',re.I)
QUESTION=re.compile(r'^\s*(how|what|which|when|did|do|does|show|list|tell|give|was|were|is|are|who|where|why|can you show)\b|\?\s*$',re.I)


def normalize_question(question):
    """Recover common missing spaces without rewriting arbitrary product names."""
    q=question.strip()
    q=re.sub(r'(?i)^(showlowstock|lowstock)(?=from|last|past|previous)',r'\1 ',q)
    for pattern,replacement in [(r'(?i)\bshowlowstock\b','show low stock'),(r'(?i)\blowstock\b','low stock'),(r'(?i)\bfromlast(?=\b|\d)','from last'),(r'(?i)\b(stockhistory|storehistory)\b','stock history')]:
        q=re.sub(pattern,replacement,q)
    q=re.sub(r'(?i)\b(last|past|previous)(?=\d)',r'\1 ',q)
    return re.sub(r'(?i)(\d)(days?|weeks?|months?)\b',r'\1 \2',q)


def is_write_request(question):
    """True for secrets/SQL/other-store requests, and for commands that would change data."""
    action=ACTION.search(question)
    command=bool(action and question[:action.start()].strip().casefold() in ('','please'))
    return bool(FORBIDDEN.search(question) or (command and not QUESTION.search(question)))


def validate_plan(plan):
    """Accept only known tools/periods and bounded values from a model (or the fallback); anything else is rejected."""
    if not isinstance(plan,dict) or set(plan)-{'tool','product','period','start','end','limit','horizon','retrieval_query'}: raise ProviderError('Invalid query fields.')
    result={'tool':'help','product':'','period':'last_30_days','start':'','end':'','limit':5,'horizon':7,**plan}
    if result['tool'] not in TOOLS or result['period'] not in PERIODS: raise ProviderError('Unknown query.')
    if 'retrieval_query' in result and (not isinstance(result['retrieval_query'],str) or len(result['retrieval_query'])>800): raise ProviderError('Invalid retrieval query.')
    for name in ['product','start','end']:
        if not isinstance(result[name],str) or len(result[name])>(120 if name=='product' else 10): raise ProviderError('Invalid query text.')
    for name,maximum in [('limit',20),('horizon',90)]:
        if type(result[name]) is not int or not 1<=result[name]<=maximum: raise ProviderError('Invalid query limit.')
    return result


def ranking_direction(question):
    """Detect 'top/best' vs 'bottom/slowest' wording so it overrides a model's guess."""
    # Explicit ranking direction outranks a model guess. Use word boundaries so
    # product names such as 'stockpot' do not become top-seller questions.
    if re.search(r'\b(bottom|slowest|slow|least|worst|lowest)\b',question,re.I): return 'slow_sellers'
    if re.search(r'\b(top|best|fastest|highest)\b|most popular|most sold',question,re.I): return 'top_sellers'
    return None


MONTHS={'jan':1,'january':1,'feb':2,'february':2,'febuary':2,'mar':3,'march':3,'apr':4,'april':4,'may':5,'jun':6,'june':6,
        'jul':7,'july':7,'aug':8,'august':8,'sep':9,'sept':9,'september':9,'oct':10,'october':10,'nov':11,'november':11,
        'dec':12,'december':12}
MONTH_RE=r'(jan(?:uary)?|feb(?:ruary|uary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
# Keywords per lookup; words of 5+ letters also match with one typo ("slaes", "reoder", "invetory").
KEYWORDS={
    'reorder':('reorder','restock','order','orders','purchase','buy','buying','formula','recommend','replenish'),
    'runout':('runout','stockout','stockouts'),
    'low_stock':('low','below','threshold','shortage'),
    'locations':('where','location','locations','stored','shelf','shelves','backroom','placed','kept'),
    'sales':('sale','sales','sold','sell','selling','revenue','income','earned','earnings','turnover','takings','value','worth','made'),
    'stock':('stock','inventory','have','left','remaining','hand','quantity','quantities','units'),
}


def one_typo(a,b):
    """a and b differ by at most one inserted, deleted, changed or swapped letter."""
    if a==b: return True
    if abs(len(a)-len(b))>1: return False
    if len(a)==len(b):
        diff=[i for i in range(len(a)) if a[i]!=b[i]]
        return len(diff)==1 or (len(diff)==2 and diff[1]==diff[0]+1 and a[diff[0]]==b[diff[1]] and a[diff[1]]==b[diff[0]])
    short,long=sorted((a,b),key=len)
    return any(long[:i]+long[i+1:]==short for i in range(len(long)))


def mentions(words,tool):
    """Detect product references in the submitted question."""
    return any(w==k or (len(k)>=5 and len(w)>=5 and one_typo(w,k)) for w in words for k in KEYWORDS[tool])


def month_span(month,year,today):
    """First and last day of a month; a month without a year means its most recent occurrence (never the future)."""
    if year is None:
        year=today.year if month<=today.month else today.year-1
    first=date(year,month,1)
    last=(date(year+month//12,month%12+1,1)-timedelta(days=1))
    return first,min(last,today) if first<=today else last


def _parse_period(q,today):
    """Find a time period in the question. Returns a partial plan (period/start/end) or None."""
    custom=lambda a,b:{'period':'custom','start':a.isoformat(),'end':b.isoformat()}
    dates=re.findall(r'\b\d{4}-\d{2}-\d{2}\b',q)
    try:
        for value in dates: date.fromisoformat(value)
    except ValueError as exc:
        raise DomainError('Use valid calendar dates, for example 2026-11-01 to 2026-11-30.') from exc
    if len(dates)>2: raise DomainError('Use one date or a start and end date.')
    if len(dates)==2: return {'period':'custom','start':dates[0],'end':dates[1]}
    if len(dates)==1:
        d=date.fromisoformat(dates[0]); return custom(d,d)
    year_of=lambda m:int(m) if m else None
    # "feb to apr 2026", "from january to march", "between march and may"
    m=re.search(r'\b'+MONTH_RE+r'\b(?:\s+(\d{4}))?\s*(?:to|-|–|through|until|and)\s*'+MONTH_RE+r'\b(?:\s+(\d{4}))?',q)
    if m:
        y2=year_of(m.group(4));y1=year_of(m.group(2)) or y2
        a,_=month_span(MONTHS[m.group(1)],y1,today);_,b=month_span(MONTHS[m.group(3)],y2 or (a.year if MONTHS[m.group(3)]>=a.month else a.year+1),today)
        if b<a: a=a.replace(year=a.year-1)
        return custom(a,b)
    m=re.search(r'\bsince\s+'+MONTH_RE+r'\b(?:\s+(\d{4}))?',q)
    if m:
        a,_=month_span(MONTHS[m.group(1)],year_of(m.group(2)),today); return custom(a,today)
    # A single month: "february", "feb 2026", "in may" ("may" alone is also an ordinary word, so it needs context).
    for m in re.finditer(r'\b'+MONTH_RE+r'\b(?:\s+(\d{4}))?',q):
        word=m.group(1)
        if word=='may' and not (m.group(2) or re.search(r'\b(?:in|for|during|of|since|last|this)\s+may\b',q)): continue
        a,b=month_span(MONTHS[word],year_of(m.group(2)),today); return custom(a,b)
    if 'last month' in q or 'previous month' in q: return {'period':'last_month'}
    if 'this month' in q or 'month to date' in q: return {'period':'this_month'}
    if 'yesterday' in q: return {'period':'yesterday'}
    if 'today' in q or 'so far today' in q: return {'period':'today'}
    if 'this year' in q or 'year to date' in q: return custom(date(today.year,1,1),today)
    if 'last year' in q or 'previous year' in q: return custom(date(today.year-1,1,1),date(today.year-1,12,31))
    m=re.search(r'\b(?:in|during|for|of)\s+(20\d{2})\b',q)
    if m: y=int(m.group(1)); return custom(date(y,1,1),min(date(y,12,31),today))
    if 'this week' in q:
        return custom(today-timedelta(days=today.weekday()),today)
    if 'last week' in q or 'previous week' in q:
        monday=today-timedelta(days=today.weekday()+7); return custom(monday,monday+timedelta(days=6))
    m=re.search(r'\b(?:last|past|previous)\s+(\d{1,3})\s+(day|days|week|weeks|month|months)\b',q)
    if m:
        n=int(m.group(1));days={'day':1,'week':7,'month':30}[m.group(2).rstrip('s')]*n
        if 1<=days<=366: return custom(today-timedelta(days=days-1),today)
        raise DomainError('Ask for a period of 1–366 days, or specify a start and end date.')
    if re.search(r'\b(?:last|past) (?:7|seven) days\b',q): return {'period':'last_7_days'}
    return None


def parse_period(q,today):
    """Keep malformed or unsupported calendar values out of the query path."""
    try:
        return _parse_period(q,today)
    except (ValueError,OverflowError) as exc:
        raise DomainError('Use valid calendar dates and years, for example November 2026.') from exc


def local_plan(question,context=None,today=None):
    """Transparent offline interpreter for common questions (not an LLM).

    Understands months ("february", "feb 2026", "jan to mar"), this/last week/year, "last 90 days",
    typos in key words, and falls back sensibly: a time period alone -> sales; a product alone -> stock."""
    today=today or date.today()
    q=re.sub(r'[^\w\s\-/?]',' ',normalize_question(question).casefold())
    words=re.findall(r'[a-z0-9]+',q)
    plan={'tool':'help','product':'','period':'last_30_days','limit':5,'horizon':7}
    if is_write_request(question): return validate_plan(plan)
    direction=ranking_direction(q)
    if mentions(words,'reorder') and not re.search(r'\bsold|sales\b',q): plan['tool']='reorder'
    elif re.search(r'run(?:ning)?\s*out|out of stock|will last|days left',q) or mentions(words,'runout'): plan['tool']='runout'
    elif re.search(r'\b(use|used|using|usage|consumed?|consumption|go through|went through)\b',q) and not re.search(r'\b(sold|sales?|sell|revenue)\b',q): plan['tool']='usage'
    elif re.search(r'low.stock|running low',q) or mentions(words,'low_stock'): plan['tool']='low_stock'
    elif mentions(words,'locations'): plan['tool']='locations'
    elif direction: plan['tool']=direction
    elif mentions(words,'sales'): plan['tool']='sales'
    elif mentions(words,'stock') or re.search(r'how many|how much',q): plan['tool']='stock'
    elif context and re.search(r'\b(why|and|what about|how about|same)\b',q):
        plan.update({k:v for k,v in context.items() if k in plan or k in ('start','end')})
    period=parse_period(q,today)
    if period:
        plan.update(period)
        if plan['tool'] in ('help','stock') and not mentions(words,'stock'): plan['tool']='sales'  # "february" -> sales in February
    limit=re.search(r'(?:top|bottom|first|lowest|highest|best|worst|slowest|fastest)\s+(\d+)\b',q)
    if limit: plan['limit']=max(1,min(20,int(limit.group(1))))
    elif plan['tool']=='sales': plan['limit']=10
    horizon=re.search(r'(?:next|within|in)\s+(\d+)\s+days?',q)
    if horizon: plan['horizon']=max(1,min(90,int(horizon.group(1))))
    # Preserve an explicit product phrase without giving a language model catalog data.
    phrase=re.search(r'(?:where (?:is|are)|stock (?:of|for)|reorder (?:for)|why (?:should i )?reorder)\s+(.+?)(?:\s+(?:stored|located)\??$|[?]|$)',question,re.I)
    if phrase: plan['product']=phrase.group(1).strip()
    return validate_plan(plan)


def date_range(plan,today):
    """Turn a period name ('last_month', 'custom'...) into start/end dates in the store calendar."""
    period=plan['period']
    if period=='today': return today,today
    if period=='yesterday': return today-timedelta(days=1),today-timedelta(days=1)
    if period=='last_7_days': return today-timedelta(days=6),today
    if period=='last_30_days': return today-timedelta(days=29),today
    if period=='this_month': return today.replace(day=1),today
    if period=='last_month':
        end=today.replace(day=1)-timedelta(days=1)
        return end.replace(day=1),end
    try: start,end=date.fromisoformat(plan['start']),date.fromisoformat(plan['end'])
    except (ValueError,TypeError) as exc: raise DomainError('Use two valid dates, for example 2026-10-01 to 2026-10-31.') from exc
    if end==date.max or end<start or (end-start).days>366: raise DomainError('Ask for a date range of at most 367 days, with the start date first.')
    return start,end


def period_label(start,end):
    """'February 2026' for a whole month, otherwise 'Dec 2–8, 2026' (the format Sales history uses)."""
    from .sales_history import fmt_range
    month_end=(start.replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1)
    if start.day==1 and end in (month_end,) : return start.strftime('%B %Y')
    return fmt_range(start,end)


def sales_coverage(store_id,timezone):
    """First and last local dates that have recorded sales (None, None if there are none)."""
    lo,hi=db.session.execute(select(func.min(Sale.effective_at),func.max(Sale.effective_at)).where(Sale.store_id==store_id)).one()
    if not lo: return None,None
    zone=ZoneInfo(timezone);utc=ZoneInfo('UTC')
    return lo.replace(tzinfo=utc).astimezone(zone).date(),hi.replace(tzinfo=utc).astimezone(zone).date()


# Format cents as '$1,234.50'.
def money(cents):
    """Format an amount in cents as currency."""
    return f'${cents/100:,.2f}'


FOLLOWUP=re.compile(r'^(?:and\b|what about\b|how about\b|why\b|what if\b)|\b(it|that|those|them|same)\b',re.I)


def correct_model_plan(plan,question,context,today):
    """Overrule a model's plan where the question states the answer explicitly.

    Explicit wording (top/bottom N, a named period, a day horizon) always wins over the model's guess.
    """
    defaults=local_plan(question,context,today)
    if plan['tool']=='help' and defaults['tool']!='help': plan=dict(defaults)  # model gave up; rules understood it
    if defaults['tool']=='usage' and plan['tool'] in ('stock','sales','records','help'): plan['tool']='usage'  # "used" is not "sold"
    direction=ranking_direction(question)
    if direction and plan['tool']!='greeting' and re.search(r'\b(sellers?|selling|sold|sales|products?|items?)\b',question,re.I):
        plan['tool']=direction
    explicit_limit=re.search(r'\b(?:top|bottom|first|show|lowest|highest|best|worst|slowest|fastest)\s+(\d+)\b',question,re.I)
    if explicit_limit: plan['limit']=max(1,min(20,int(explicit_limit.group(1))))
    elif plan['tool'] in ('sales','usage','runout','low_stock','reorder'): plan['limit']=10  # totals and lists: never cut to one row
    elif plan['limit']!=1: plan['limit']=5  # keep the model's 1 for a singular "which product…" question
    if not re.search(r'\b(?:next|within|in)\s+\d+\s+days?',question,re.I): plan['horizon']=7
    if defaults['period']!='last_30_days':
        plan.update({k:defaults[k] for k in ('period','start','end')})
    elif plan['tool'] in ('sales','top_sellers','slow_sellers') and not re.search(r'today|yesterday|month|week|day|year|since|between|from|\d{4}-',question,re.I):
        plan.update(period='last_30_days',start='',end='')
    return plan


def answer(actor,question,context=None,prepared=None):
    """Run a validated, store-scoped analytics query and attach cited facts when enabled.

    Model output never supplies SQL or authoritative business prose.
    """
    if not actor.active or not can(actor,'ask'): raise DomainError('Your account does not include Ask StockSense. Ask the store owner.')
    if not isinstance(question,str) or not 1<=len(question.strip())<=500: raise DomainError('Ask a question using 1–500 characters.')
    question=question.strip()
    context=context if FOLLOWUP.search(question) else None
    store=db.session.get(Store,actor.store_id)
    today=datetime.now(ZoneInfo(store.timezone)).date()
    fallback='';engine='Built-in interpreter'
    # Requests to change data, read secrets or run SQL never reach a model.
    if prepared is not None:
        plan,engine=prepared
    elif is_write_request(question):
        plan=validate_plan({'tool':'help'})
    else:
        try:
            from flask import current_app
            if current_app.config['ASK_PROVIDER']=='builtin': raise ProviderError('Built-in mode')
            raw,engine=model_plan(question,context,today)
            plan=correct_model_plan(validate_plan(raw),question,context,today)
        except ProviderError:
            from flask import current_app
            plan=local_plan(question,context,today);engine='Built-in interpreter'
            if current_app.config['ASK_PROVIDER']!='builtin': fallback='The AI model could not answer this time. Using the built-in interpreter for this question.'
    # A model cannot silently narrow a new question to an unstated product.
    if plan['product'] and plan['product'].casefold() not in question.casefold() and not (context and plan['product']==context.get('product')):
        plan['product']=''
    # Match only products from this account, even when the model guesses a name/ID.
    products=db.session.scalars(select(Product).where(Product.store_id==actor.store_id,Product.archived.is_(False)).order_by(Product.name)).all()
    mentioned=[p for p in products if re.search(r'(?<!\w)'+re.escape(p.sku)+r'(?!\w)',question,re.I) or p.name.casefold() in question.casefold()]
    if mentioned: plan['product']=mentioned[0].sku if len(mentioned)==1 else ''
    query=plan['product'].strip().casefold()
    selected=mentioned if len(mentioned)>1 else [p for p in products if not query or query in p.name.casefold() or query==p.sku.casefold()]
    ids={p.id for p in selected}
    result=dict(title='',summary='',headers=[],rows=[],notes=[],engine=engine,fallback=fallback,
                checked=datetime.now(ZoneInfo(store.timezone)).strftime('%Y-%m-%d %H:%M'),timezone=store.timezone,
                context=plan,links=[],total=0)
    tool=plan['tool']
    if tool=='help':
        result.update(title='Ask about your store',summary='I can look up stock, product locations, low-stock items, reorder quantities, sales and best or slowest sellers. I cannot change stock, place orders or access another store.',notes=['Try one question at a time, for example “sales in February”, “top 5 sellers last month”, “where is oat milk” or “what should I reorder”.'])
        if not is_write_request(question): rag(actor,store,today,question,result)
        return result
    if query and not selected:
        result.update(title='Product not found',summary=f'No active product matches “{plan["product"]}” in your store. Try its full name or SKU.')
        return result
    see_money=can(actor,'see_money')
    if tool in ('sales','top_sellers','slow_sellers') and not can(actor,'sales'):
        result.update(title='Sales figures are not included in your account',summary='Ask the store owner to turn on “Sales history” for you in Staff permissions. You can still ask about stock, locations, what will run out and what was used in the store.')
        return result
    if tool=='reorder' and not can(actor,'purchasing'):
        result.update(title='Reordering is not included in your account',summary='Ask the store owner about reorders, or ask what will run out soon.')
        return result
    if tool in ('low_stock','runout','reorder'):
        recs=[r for r in recommendations(actor.store_id,today) if r['product'].id in ids]
        if tool=='low_stock': recs=[r for r in recs if r['low']]
        if tool=='runout': recs=[r for r in recs if r['stock']==0 or (r['days_remaining'] is not None and r['days_remaining']<=plan['horizon'])]
        if tool=='reorder' and not query: recs=[r for r in recs if r['suggested']>0]
        recs.sort(key=lambda r:(r['days_remaining'] if r['days_remaining'] is not None else float('inf'),r['product'].name))
        titles={'low_stock':'Items at or below reorder level','runout':f'What may run out in the next {plan["horizon"]} days','reorder':'Your reorder recommendations'}
        def lasts(r):
            # Phrases that read naturally after "may run out" and inside a list.
            """Return the latest matching records for the answer."""
            if r['stock']==0: return 'already out of stock'
            if r['days_remaining'] is None: return 'no recent sales or use to estimate from'
            days=r['days_remaining']
            if days<1: return 'within a day (today)'
            when=today+timedelta(days=int(days))
            return f'in about {units(round(days),"day")} (around {when:%b} {when.day})'
        if tool=='runout':
            if not recs:
                summary=f'Nothing is expected to run out in the next {plan["horizon"]} days, based on sales and use over the last 14 completed days.'
            elif len(recs)==1:
                r=recs[0]
                summary=(f'{r["product"].name} '+('is already out of stock' if r['stock']==0 else f'may run out {lasts(r)}')+f': {units(r["stock"],r["product"].unit)} left, going at about '
                         f'{r["average"]:.1f} a day.'+(f' Suggested order: {units(r["suggested"],r["product"].unit)} from {r["supplier"].name}.' if r['suggested'] else ''))
            else:
                listing='; '.join(f'{r["product"].name} ({lasts(r)})' for r in recs[:5])
                summary=f'{len(recs)} products may run out in the next {plan["horizon"]} days: {listing}'+('…' if len(recs)>5 else '.')
        elif tool=='reorder':
            summary=(f'Reorder {len(recs)} {"product" if len(recs)==1 else "products"}: '+'; '.join(f'{units(r["suggested"],r["product"].unit)} of {r["product"].name}' for r in recs[:5])+('…' if len(recs)>5 else '.')) if recs else 'Nothing needs reordering right now.'
        else:
            summary=(f'{len(recs)} {"product is" if len(recs)==1 else "products are"} at or below the reorder level: '+', '.join(r['product'].name for r in recs[:6])+('…' if len(recs)>6 else '.')) if recs else 'No products are at or below their reorder level.'
        result.update(title=titles[tool],summary=summary,headers=['Product','On hand','Sold or used / day','Runs out','Approved incoming','Suggested order','Supplier'],total=len(recs))
        for r in recs[:plan['limit']]:
            unit=r['product'].unit
            out=('Now' if r['stock']==0 else 'Today' if r['days_remaining'] is not None and r['days_remaining']<1 else f'{today+timedelta(days=int(r["days_remaining"])):%b} {(today+timedelta(days=int(r["days_remaining"]))).day} ({r["days_remaining"]:.1f} days)' if r['days_remaining'] is not None else 'No recent sales or use')
            result['rows'].append([r['product'].name,units(r['stock'],unit),f'{r["average"]:.1f}',out,units(r['incoming'],unit),units(r['suggested'],unit),r['supplier'].name])
            if query:
                result['notes'].append(f'{r["product"].name}: {units(r["sold"],unit)} sold or used in {units(r["days"],"completed day")}; coverage {r["coverage"]} days. Target = max(threshold {r["threshold"]}, rounded-up forecast {r["forecast"]}) = {r["target"]}. Order = max(0, {r["target"]} − {r["stock"]} on hand − {r["incoming"]} approved incoming) = {r["suggested"]}.')
        result['notes'].append('The daily rate uses sales and stock used in the store over up to 14 completed days (today excluded). Run-out dates are estimates, not guarantees; approved incoming stock lowers suggested orders.')
        result['links']=[('Review reorder list','/reorder')] if can(actor,'purchasing') else [('Open products','/products')]
    elif tool=='stock':
        stock=[(p,quantity(actor.store_id,p.id)) for p in selected]
        result.update(title='Stock on hand',summary=(f'{selected[0].name}: {units(stock[0][1],selected[0].unit)} in stock (reorder level {stock[0][0].reorder_level}).' if len(selected)==1
                       else f'Current stock for {len(selected)} products.'),headers=['Product','SKU','Category','On hand','Reorder level'],total=len(selected))
        result['rows']=[[p.name,p.sku,p.category,units(q,p.unit),str(p.reorder_level)] for p,q in stock[:plan['limit']]]
        result['links']=[('Open products','/products')]
    elif tool=='locations':
        rows=db.session.execute(select(Product.name,Location.code,Location.name,StockBalance.quantity,Product.unit).join(StockBalance,(StockBalance.product_id==Product.id)&(StockBalance.store_id==Product.store_id)).join(Location,(Location.id==StockBalance.location_id)&(Location.store_id==StockBalance.store_id)).where(Product.store_id==actor.store_id,Product.id.in_(ids),StockBalance.quantity>0).order_by(Product.name,Location.code)).all()
        names=sorted({r[0] for r in rows})
        summary=(f'{names[0]} is at '+', '.join(f'{code} ({units(q,unit)})' for _,code,_,q,unit in rows)+'.') if len(names)==1 else f'{len(rows)} places hold stock of {len(names)} products.'
        result.update(title='Where your stock is stored',summary=summary if rows else 'No stock of that is recorded anywhere right now.',headers=['Product','Location','Description','Quantity'],rows=[[n,code,desc,units(q,unit)] for n,code,desc,q,unit in rows[:plan['limit']]],total=len(rows),links=[('Open stock locations','/locations')])
    elif tool=='usage':
        start,end=date_range(plan,today);lo,hi=utc_bounds(start,end+timedelta(days=1),store.timezone)
        used=db.session.execute(select(StockMovement.product_id,func.sum(-StockMovement.delta)).where(StockMovement.store_id==actor.store_id,StockMovement.kind=='use',StockMovement.created_at>=lo,StockMovement.created_at<hi,StockMovement.product_id.in_(ids)).group_by(StockMovement.product_id)).all()
        by_id={p.id:p for p in selected}
        rows=sorted(((by_id[pid],int(q)) for pid,q in used),key=lambda t:(-t[1],t[0].name))
        span=period_label(start,end)
        if not rows:
            summary=f'Nothing was recorded as used in the store for {span}.'+(' Products are counted here when staff record “Used in store” on Scan & update.' if not query else '')
        elif len(rows)==1:
            summary=f'{span}: {units(rows[0][1],rows[0][0].unit)} of {rows[0][0].name} used in the store.'
        else:
            summary=f'{span}: {len(rows)} supplies used in the store. Most used: '+'; '.join(f'{p.name} ({units(q,p.unit)})' for p,q in rows[:3])+'.'
        result.update(title=f'Used in the store · {span}',summary=summary,headers=['Product','SKU','Used']+(['Cost'] if see_money else []),
                      rows=[[p.name,p.sku,units(q,p.unit)]+([money(q*p.cost_cents)] if see_money else []) for p,q in rows[:plan['limit']]],total=len(rows))
        result['notes'].append(f'{span} ({store.timezone}). Stock used in the store is not a sale and never counts as revenue; it does count towards reorder suggestions.')
        result['links']=[('Open Sales history','/sales?start='+start.isoformat()+'&end='+end.isoformat())] if can(actor,'sales') else [('Open products','/products')]
    else:
        from .revenue import by_product
        start,end=date_range(plan,today);lo,hi=utc_bounds(start,end+timedelta(days=1),store.timezone)
        totals={pid:(t['units'],t['net']) for pid,t in by_product(actor.store_id,lo,hi).items()}  # net of discounts and refunds
        # Include archived products with historical sales; they still count toward recorded revenue.
        historical=db.session.scalars(select(Product).where(Product.store_id==actor.store_id)).all()
        ranked=[(p,*totals.get(p.id,(0,0))) for p in historical if (not query or query in p.name.casefold() or query==p.sku.casefold()) and (len(mentioned)<=1 or p.id in ids) and (not p.archived or p.id in totals) and p.usage!='used']
        ranked.sort(key=lambda row:((-row[1] if tool!='slow_sellers' else row[1]),row[0].name))
        label=f'{period_label(start,end)} ({store.timezone} dates, both days included)'
        span=period_label(start,end)
        money_cols=['Revenue'] if see_money else []
        if tool=='sales':
            revenue=sum(r[2] for r in ranked)
            value=sum(quantity(actor.store_id,p.id)*p.cost_cents for p in historical if not query or query in p.name.casefold() or query==p.sku.casefold())
            sold_rows=[r for r in ranked if r[1]>0 or r[2]]
            if sold_rows:
                unit_set={p.unit for p,_,_ in sold_rows};n=len(sold_rows)
                if len(unit_set)==1:  # one unit: a total quantity means something
                    amount=f'{units(sum(r[1] for r in sold_rows),next(iter(unit_set)))} sold'+(f' across {n} products' if n>1 else '')
                else:
                    amount=f'{n} products sold (their quantities are in {len(unit_set)} different units, so they are not added up)'
                best=sold_rows[0]
                summary=(f'{span}: {money(revenue)} in sales revenue; ' if see_money else f'{span}: ')+amount+f'. Best seller: {best[0].name} ({units(best[1],best[0].unit)}'+(f', {money(best[2])}' if see_money else '')+').'
            else:
                first,last=sales_coverage(actor.store_id,store.timezone)
                summary=(f'No sales are recorded for {span}. '+(f'Your recorded sales run from {first:%b} {first.day}, {first.year} to {last:%b} {last.day}, {last.year}, so ask about a period inside those dates.'
                         if first else 'No sales have been recorded in this store yet.'))
            result.update(title=f'Sales · {span}',summary=summary,headers=['Product','SKU','Sold']+(['Revenue','Share of revenue'] if see_money else []),
                rows=[[p.name,p.sku,units(u,p.unit)]+([money(r),f'{r/revenue:.0%}' if revenue else '–'] if see_money else []) for p,u,r in sold_rows[:plan['limit']]],total=len(sold_rows))
            if see_money:
                result['notes'].append(f'Revenue = sales at the price saved on each sale, minus discounts and refunds, before tax (the same figure as Sales history). It is not profit. Current stock value at catalog cost: {money(value)}.')
                # "How much stock value do I have?" is about inventory on hand, so lead with that figure.
                if re.search(r'\b(?:stock|inventory)\s+(?:value|worth)\b|\bvalue of (?:my |the )?(?:stock|inventory)\b|\bworth\b',question,re.I):
                    result.update(title='Stock value',summary=f'Your current stock is worth {money(value)} at catalog cost. '+summary)
        else:
            if tool=='top_sellers': ranked=[r for r in ranked if r[1]>0]
            if ranked:
                lead=ranked[0]
                summary=(f'{lead[0].name} sold the {"most" if tool=="top_sellers" else "least"} {"on" if start==end else "in"} {span}: {units(lead[1],lead[0].unit)}'+(f' ({money(lead[2])})' if see_money else '')+'.'
                         +(f' Ranked by quantity sold, {"highest first" if tool=="top_sellers" else "lowest first (including zero sales)"}.' if len(ranked)>1 or tool=='slow_sellers' else ''))
            else:
                summary=f'No sales are recorded for {span}.'
            result.update(title=('Top sellers' if tool=='top_sellers' else 'Slowest sellers')+f' · {span}',summary=summary,headers=['Product','SKU','Sold']+money_cols,rows=[[p.name,p.sku,units(u,p.unit)]+([money(r)] if see_money else []) for p,u,r in ranked[:plan['limit']]],total=len(ranked))
        result['notes'].insert(0,label)
        result['links']=[('Open Sales history','/sales?start='+start.isoformat()+'&end='+end.isoformat())]
    if result['total']>len(result['rows']): result['notes'].append(f'Showing {len(result["rows"])} of {result["total"]}. Ask for “top 20” or name a product to see more.')
    if not result['rows']: result['notes'].append('No matching records were found. This does not prove there were no unrecorded sales or deliveries.')
    rag(actor,store,today,question,result)
    return result


def rag_enabled():
    """Check whether retrieval is enabled for this request."""
    from flask import current_app
    c=current_app.config
    return c['ASK_PROVIDER']=='gemini' and bool(c.get('GEMINI_API_KEY')) and str(c.get('ASK_GEMINI_ANSWER','on')).lower() not in ('off','0','false','no')


def numbers(text):
    """Every number in a text, normalized ('$1,234.50' -> '1234.5', '07' -> '7')."""
    out=set()
    for n in re.findall(r'\d[\d,]*(?:\.\d+)?',text):
        try: out.add(format(float(n.replace(',','')),'g'))
        except ValueError: pass
    return out


def rag(actor,store,today,question,result):
    """Attach only citation-checked excerpts of the verified query result."""
    if not rag_enabled(): return
    from .rag import verify_selection
    from .ask_provider import grounded_selection
    url=result['links'][0][1] if result['links'] else '/products'
    facts={'A.summary':{'id':'A.summary','title':result['title'],'url':url,'text':result['summary']}}
    for i,row in enumerate(result['rows']):
        ident=f'A.row{i+1}'
        facts[ident]={'id':ident,'title':result['title'],'url':url,'text':'; '.join(f'{label}: {value}' for label,value in zip(result['headers'],row))+'.'}
    for i,note in enumerate(result['notes']):
        ident=f'A.note{i+1}'
        facts[ident]={'id':ident,'title':result['title'],'url':url,'text':note}
    # Keep local CPU/cloud contexts bounded; source tables still show every query row.
    selected={};budget=2800
    for ident,fact in facts.items():
        if len(fact['text'])<=budget:
            selected[ident]=fact;budget-=len(fact['text'])
    try:
        raw,engine=grounded_selection(question,'',{i:f['text'] for i,f in selected.items()})
        ids=verify_selection(raw,selected)
    except ProviderError:
        result['notes'].append('The AI could not verify a cited answer; the figures below come straight from your records.')
        return
    result['sources']=list(selected.values())
    result['claims']=[selected[i] for i in ids]
    result['engine']=engine+' · citation-checked records'


_structured_answer=answer


def answer(actor,question,context=None):
    """Use exact analytics for numerical lookups and open retrieval for broader questions."""
    if not actor.active or not can(actor,'ask'): raise DomainError('Your account does not include Ask StockSense. Ask the store owner.')
    if not isinstance(question,str) or not 1<=len(question.strip())<=500: raise DomainError('Ask a question using 1–500 characters.')
    question=normalize_question(question)
    if is_write_request(question): return _structured_answer(actor,question,context)
    from flask import current_app
    provider=current_app.config['ASK_PROVIDER']
    gemini_reads_records=str(current_app.config.get('ASK_GEMINI_ANSWER','on')).lower() not in ('off','0','false','no')
    # With ASK_GEMINI_ANSWER=off the owner chose to keep store records away from Gemini,
    # so broad questions stay on local retrieval (keyword routing), as before.
    if provider=='ollama' or (provider=='gemini' and gemini_reads_records):
        return model_first_answer(actor,question,context)
    return builtin_answer(actor,question,context)


OFFLINE_NOTICE='The AI model could not answer this time. Using the built-in interpreter for this question.'


def builtin_answer(actor,question,context=None,offline=False):
    """Keyword routing used without a model, and as the safe fallback when the model is unreachable.

    offline=True means the model already failed for this question: the numerical query uses the
    local interpreter directly (no second network call) and the answer carries a fallback notice.
    """
    if re.fullmatch(r'(hi|hello|hey|good morning|good afternoon|good evening|thanks|thank you)[!?. ]*',question,re.I):
        store=db.session.get(Store,actor.store_id)
        return dict(title='Hello! How can I help with your store?',summary='Ask about current stock, stock history, sales, suppliers or bills. Try “show low stock from last 20 days”.',headers=[],rows=[],notes=[],links=[],total=0,context={},engine='StockSense',fallback='',timezone=store.timezone,checked=datetime.now(ZoneInfo(store.timezone)).strftime('%Y-%m-%d %H:%M'))
    store=db.session.get(Store,actor.store_id)
    today=datetime.now(ZoneInfo(store.timezone)).date()
    historical_low=local_plan(question,context,today)['tool']=='low_stock' and parse_period(question.casefold(),today)
    history_followup=context and context.get('history_mode') and re.search(r'^(and\b|what about\b|how about\b|same\b)',question,re.I)
    if historical_low or history_followup or re.search(r'(?:stock|store|inventory|movement) history|historical stock',question,re.I):
        from .stock_history import answer_history
        return answer_history(actor,question,context)
    other_metric=re.search(r'waste|profit|margin|cost|price|revenue|value|stock|quantity|lead time',question,re.I)
    ranking=ranking_direction(question) and re.search(r'\b(sellers?|selling|sold|sales|products?|items?)\b',question,re.I) and not other_metric
    formula=re.search(r'reorder|formula',question,re.I) and not re.search(r'compare|supplier|business',question,re.I)
    broad=re.search(r'compare|supplier|lead time|contact|email|phone|purchase order|invoice|bill|count sheet|stocktake|difference|waste|profit|margin|cash|money|why|explain|focus|business|how (?:can|do|should)|help me|how is .+ doing',question,re.I)
    previous_rag=context and context.get('rag_question') and re.search(r'^(and|what about|how about)|\b(it|that|those|them)\b',question,re.I)
    if not ranking and not formula and (broad or (ranking_direction(question) and other_metric) or previous_rag or local_plan(question,context)['tool']=='help'):
        from .rag import answer_from_records
        return answer_from_records(actor,question,context)
    if offline:
        result=_structured_answer(actor,question,context,prepared=(local_plan(question,context,today),'Built-in interpreter'))
        result['fallback']=OFFLINE_NOTICE
        return result
    return _structured_answer(actor,question,context)


def model_first_answer(actor,question,context=None):
    """Gemini/local AI plans every request; validated tools retrieve authoritative facts."""
    store=db.session.get(Store,actor.store_id)
    today=datetime.now(ZoneInfo(store.timezone)).date()
    # Reject invalid explicit dates before a network call; no keyword intent routing.
    parse_period(question.casefold(),today)
    # A new, independent question must not inherit the previous question's filters.
    model_context=context if FOLLOWUP.search(question) else None
    try:
        raw,engine=model_plan(question,model_context,today)
        plan=correct_model_plan(validate_plan(raw),question,model_context,today)
        date_range(plan,today)
    except ProviderError:
        # Model unreachable (no internet, quota, bad key, invalid reply): the owner still gets
        # exact figures from the built-in interpreter, with a notice saying so.
        result=builtin_answer(actor,question,context,offline=True)
        if not result.get('fallback'): result['fallback']=OFFLINE_NOTICE
        return result
    if plan['tool']=='greeting':
        return dict(title='Hello! How can I help with your store?',summary='Ask in your own words about stock, sales, suppliers, bills or inventory history.',headers=[],rows=[],notes=[],links=[],total=0,context=plan,engine=engine,fallback='',timezone=store.timezone,checked=datetime.now(ZoneInfo(store.timezone)).strftime('%Y-%m-%d %H:%M'))
    if plan['tool'] in ('stock_history','low_stock_history'):
        from .stock_history import answer_history
        result=answer_history(actor,question,context,prepared=plan)
        result['engine']=engine+' · inventory ledger'
        rag(actor,store,today,question,result)
        return result
    if plan['tool'] in ('records','help'):
        from .rag import answer_from_records
        return answer_from_records(actor,question,context,prepared=plan)
    return _structured_answer(actor,question,context,prepared=(plan,engine))
