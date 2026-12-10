"""RAG facts must be current, store-scoped, source-checked and read-only."""
import json
import pytest
from sqlalchemy import select,func
from app.extensions import db
from app.models import Product,Supplier,StockMovement,User
from app.services.ask import answer
from app.services.rag import collect,rank,verify_selection
from app.services.ask_provider import ProviderError,grounded_selection


def test_fresh_store_scoped_facts_without_inventory_writes(app,owner):
    """Verify fresh store scoped facts without inventory writes."""
    other=db.session.get(Supplier,2);other.name='Private rival supplier';db.session.commit()
    before=db.session.scalar(select(func.count()).select_from(StockMovement))
    facts,_,_=collect(owner,'Who supplies Oat milk?')
    assert 'Private rival supplier' not in json.dumps(facts)
    supplier=db.session.get(Supplier,1);supplier.phone='312-555-0199';db.session.commit()
    fresh,_,_=collect(owner,'Supplier phone')
    assert '312-555-0199' in json.dumps(fresh)
    assert rank('Who supplies Oat milk?',facts)
    assert db.session.scalar(select(func.count()).select_from(StockMovement))==before


def test_open_wording_has_real_citations(app,owner,monkeypatch):
    """Verify open wording has real citations."""
    def model(q,previous,evidence):
        """Return a controlled model selection using the supplied evidence."""
        key=next(k for k,v in evidence.items() if 'configured lead time' in v)
        return {'supported':True,'fact_ids':[key],'gap':'none'},'RAG'
    monkeypatch.setattr('app.services.rag.grounded_selection',model)
    result=answer(owner,'Tell me about my supplier lead times')
    assert 'configured lead time 3 days' in result['claims'][0]['text']
    assert result['claims'][0]['url']=='/suppliers/1'
    assert result['context']['rag_question']=='Tell me about my supplier lead times'


@pytest.mark.parametrize('bad',[{'supported':True,'fact_ids':['fake'],'gap':'none'},
 {'supported':True,'fact_ids':[],'gap':'none'},
 {'supported':True,'fact_ids':['P1.stock'],'gap':'none','answer':'Supplier fraud caused losses.'},
 {'supported':False,'fact_ids':['P1.stock'],'gap':'not_recorded'},
 {'supported':'true','fact_ids':['P1.stock'],'gap':'none'}])
def test_invented_or_uncited_response_never_displayed(app,owner,monkeypatch,bad):
    """Verify invented or uncited response never displayed."""
    monkeypatch.setattr('app.services.rag.grounded_selection',lambda *a:(bad,'AI'))
    result=answer(owner,'Compare product costs')
    assert not result['claims'] and result['title']=='Related records' and result['fallback']
    assert 'fraud' not in json.dumps(result)


def test_missing_evidence_and_causation_are_not_invented(app,owner,monkeypatch):
    """Verify missing evidence and causation are not invented."""
    def forbidden(*a):
        """Reject unexpected model access when no evidence exists."""
        raise AssertionError('No relevant sources should reach the model')
    monkeypatch.setattr('app.services.rag.grounded_selection',forbidden)
    result=answer(owner,'Who won Wimbledon?')
    assert not result['sources'] and 'evidence' in result['title']
    monkeypatch.setattr('app.services.rag.grounded_selection',lambda *a:({'supported':False,'fact_ids':[],'gap':'cause_unknown'},'AI'))
    result=answer(owner,'Why did Oat milk sales fall last month?')
    assert not result['claims'] and 'cause' in result['summary']
    assert any('recorded revenue' in f['text'] for f in result['sources'])


def test_multifield_comparison_uses_original_facts(app,owner,monkeypatch):
    """Verify multifield comparison uses original facts."""
    def model(q,previous,evidence):
        """Return a controlled model selection using the supplied evidence."""
        key=next(k for k,v in evidence.items() if 'price minus cost' in v)
        return {'supported':True,'fact_ids':[key],'gap':'none'},'AI'
    monkeypatch.setattr('app.services.rag.grounded_selection',model)
    result=answer(owner,'Help me understand the difference between Oat milk cost and price')
    assert '$2.00' in result['claims'][0]['text'] and 'not net profit' in result['claims'][0]['text']


def test_sources_escaped_and_staff_denied(app,owner,signed_in,monkeypatch):
    """Verify sources escaped and staff denied."""
    p=db.session.get(Product,1);p.name='<script>alert(1)</script>';db.session.commit()
    monkeypatch.setattr('app.services.rag.grounded_selection',lambda q,p,e:({'supported':True,'fact_ids':[next(iter(e))],'gap':'none'},'AI'))
    response=signed_in.post('/ask',data={'question':'Compare product cost and price'})
    assert response.status_code==200 and b'Retrieved evidence' in response.data
    assert b'<script>alert(1)</script>' not in response.data
    signed_in.post('/logout');signed_in.post('/login',data={'email':'staff@test.test','password':'test-password'})
    assert signed_in.post('/ask',data={'question':'Compare suppliers'}).status_code==403


def test_grounded_provider_sends_no_freeform_answer_schema(app,monkeypatch):
    """Verify grounded provider sends no freeform answer schema."""
    app.config.update(ASK_PROVIDER='ollama')
    seen={}
    def fake(url,payload,headers=None):
        """Return a controlled external-service response for this test."""
        seen.update(payload)
        return {'response':json.dumps({'supported':True,'fact_ids':['P1'],'gap':'none'})}
    monkeypatch.setattr('app.services.ask_provider.post_json',fake)
    raw,_=grounded_selection('Compare products','',{'P1':'A recorded fact.'})
    assert raw['fact_ids']==['P1']
    assert seen['options']['num_ctx']==2048 and seen['format']['additionalProperties'] is False
    assert seen['format']['properties']['fact_ids']['items']['enum']==['P1']


def test_validated_cache_reuses_same_evidence_but_refreshes_changed_record(app,owner,monkeypatch):
    """Verify validated cache reuses same evidence but refreshes changed record."""
    calls=[]
    def model(q,previous,evidence):
        """Return a controlled model selection using the supplied evidence."""
        calls.append(evidence)
        key=next(k for k,v in evidence.items() if 'configured lead time' in v)
        return {'supported':True,'fact_ids':[key],'gap':'none'},'AI'
    monkeypatch.setattr('app.services.rag.grounded_selection',model)
    first=answer(owner,'Tell me about supplier lead times')
    again=answer(owner,'Tell me about supplier lead times')
    assert len(calls)==1 and first['claims']==again['claims']
    supplier=db.session.get(Supplier,1);supplier.lead_time_days=7;db.session.commit()
    changed=answer(owner,'Tell me about supplier lead times')
    assert len(calls)==2 and '7 days' in changed['claims'][0]['text']


def test_invalid_answer_is_not_cached(app,owner,monkeypatch):
    """Verify invalid answer is not cached."""
    calls=[]
    def bad(*a):
        """Return an unsupported answer to test evidence validation."""
        calls.append(1)
        return {'supported':True,'fact_ids':['fabricated'],'gap':'none'},'AI'
    monkeypatch.setattr('app.services.rag.grounded_selection',bad)
    answer(owner,'Compare supplier lead times');answer(owner,'Compare supplier lead times')
    assert len(calls)==2


def test_general_business_overview_retrieves_calculated_figures(app,owner,monkeypatch):
    """Verify general business overview retrieves calculated figures."""
    def model(q,previous,evidence):
        """Return a controlled model selection using the supplied evidence."""
        key=next(k for k in evidence if k=='T.overview')
        return {'supported':True,'fact_ids':[key],'gap':'none'},'AI'
    monkeypatch.setattr('app.services.rag.grounded_selection',model)
    result=answer(owner,'Explain my business overview')
    assert '$28.00' in result['claims'][0]['text'] and 'Revenue is not profit' in result['claims'][0]['text']


def test_named_product_question_does_not_include_other_products(app,owner,monkeypatch):
    """Verify named product question does not include other products."""
    db.session.add(Product(store_id=1,supplier_id=1,name='Almond milk',sku='ALM',cost_cents=200,price_cents=400));db.session.commit()
    seen={}
    def model(q,p,evidence):
        """Return a controlled model selection using the supplied evidence."""
        seen.update(evidence)
        return {'supported':True,'fact_ids':['P1.price'],'gap':'none'},'AI'
    monkeypatch.setattr('app.services.rag.grounded_selection',model)
    result=answer(owner,'Compare Oat milk cost and price')
    assert result['claims'] and 'Almond milk' not in json.dumps(seen)


def test_new_question_with_and_does_not_inherit_old_report_period(app,owner,monkeypatch):
    """Verify new question with and does not inherit old report period."""
    from app.services.ask import validate_plan
    calls=[]
    def model(q,previous,evidence):
        """Return a controlled model selection using the supplied evidence."""
        calls.append(evidence)
        return {'supported':True,'fact_ids':['P1.price'],'gap':'none'},'AI'
    monkeypatch.setattr('app.services.rag.grounded_selection',model)
    answer(owner,'Compare Oat milk cost and price')
    old=validate_plan({'tool':'slow_sellers','period':'last_month'})
    result=answer(owner,'Compare Oat milk cost and price',old)
    assert result['context']['period']=='last_30_days'
    assert len(calls)==1  # identical current evidence can safely reuse the interpretation


def test_rag_reads_recorded_waste_and_estimated_profit(app,owner,monkeypatch):
    """Verify rag reads recorded waste and estimated profit."""
    from uuid import uuid4
    from app.services.inventory import execute
    execute(owner,'sale',{'product_id':1,'quantity':2,'location_id':1},uuid4().hex)
    execute(owner,'waste',{'product_id':1,'quantity':1,'location_id':2,'reason':'Expired'},uuid4().hex)
    def select_fact(q,previous,evidence):
        """Choose a specific evidence fact for this test."""
        key='P1.waste' if 'waste' in q else 'T.money'
        assert key in evidence
        return {'supported':True,'fact_ids':[key],'gap':'none'},'AI'
    monkeypatch.setattr('app.services.rag.grounded_selection',select_fact)
    waste=answer(owner,'Explain Oat milk waste')
    assert '1 units recorded as waste' in waste['claims'][0]['text'] and '$3.50' in waste['claims'][0]['text']
    profit=answer(owner,'How much gross profit did I record today?')
    assert 'estimated gross profit $4.00' in profit['claims'][0]['text']
    assert 'not net profit' in profit['claims'][0]['text']


def test_highest_waste_is_not_misrouted_to_best_sellers(app,owner,monkeypatch):
    """Verify highest waste is not misrouted to best sellers."""
    from uuid import uuid4
    from app.services.inventory import execute
    execute(owner,'waste',{'product_id':1,'quantity':1,'location_id':1,'reason':'Expired'},uuid4().hex)
    def model(q,previous,evidence):
        """Return a controlled model selection using the supplied evidence."""
        assert 'T.rank' in evidence
        return {'supported':True,'fact_ids':['T.rank'],'gap':'none'},'AI'
    monkeypatch.setattr('app.services.rag.grounded_selection',model)
    result=answer(owner,'Which products have the highest waste?')
    assert result['title']=='Answer from your records'
    assert 'Recorded waste units, highest first' in result['claims'][0]['text']
    assert 'Oat milk: 1' in result['claims'][0]['text']
