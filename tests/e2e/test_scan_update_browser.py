"""Real browser + isolated DB scanner checks. Synthetic camera streams do not validate physical hardware."""
import base64
from io import BytesIO
import threading
import pytest
from playwright.sync_api import expect
from werkzeug.serving import make_server
from sqlalchemy import select,func
from app.extensions import db
from app.models import Product, Sale, Operation
from app.services.inventory import quantity,reconciliation
from tests.barcode_image import ean13_image

pytestmark=pytest.mark.e2e

@pytest.fixture
def scan_url(app):
    """Return the isolated scan server URL."""
    with app.app_context():
        p=db.session.get(Product,1);p.unit='carton';p.barcode='012345678905';db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True)
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    yield f'http://127.0.0.1:{server.server_port}'
    server.shutdown();worker.join(timeout=5)


def login(page,url):
    """Authenticate the browser or test client as the chosen user."""
    page.goto(url+'/login');page.get_by_label('Email address').fill('owner@test.test')
    page.get_by_label('Password',exact=True).fill('test-password');page.get_by_role('button',name='Sign in',exact=False).click()
    page.wait_for_url(url+'/');page.goto(url+'/scan')


def test_keyboard_scanner_sale_refresh_and_mobile(page,scan_url,app):
    """Verify keyboard scanner sale refresh and mobile."""
    errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
    login(page,scan_url)
    expect(page.locator('.mode-tabs')).to_have_count(0)
    field=page.get_by_label('Search product name, SKU, or barcode.')
    field.fill('012345678905');field.press('Enter')
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible()
    expect(page.locator('.su-stock-list')).to_contain_text('3 cartons')
    page.get_by_role('link',name='Sell',exact=True).click()
    page.get_by_label('Source location',exact=True).select_option('1');page.get_by_label('Quantity').fill('2')
    page.get_by_role('button',name='Review sale').click()
    expect(page.locator('.su-changes')).to_contain_text('1 carton')
    page.get_by_role('button',name='Confirm sale',exact=True).click()
    expect(page.get_by_role('heading',name='Update recorded')).to_be_visible()
    expect(page.locator('.su-stock-list')).to_contain_text('1 carton')
    page.reload();expect(page.locator('.su-stock-list')).to_contain_text('1 carton')
    with app.app_context():
        assert quantity(1,1,1)==1 and quantity(1,1,2)==5
        assert db.session.scalar(select(func.count(Sale.id)).where(Sale.store_id==1))==1
        assert reconciliation(1)==[]
    for width in [1440,1024,768,390,320]:
        page.set_viewport_size({'width':width,'height':844})
        for path in ['/scan','/scan?product_id=1','/scan?product_id=1&action=transfer']:
            page.goto(scan_url+path)
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(width,path)
    assert not [e for e in errors if 'Transition was aborted' not in e]


@pytest.mark.parametrize('name,message',[('NotAllowedError','permission was denied'),('NotFoundError','No camera was found'),('NotReadableError','camera is in use')])
def test_camera_errors_keep_manual_search(page,scan_url,name,message):
    """Verify camera errors keep manual search."""
    page.add_init_script("Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:()=>Promise.reject(new DOMException('failed',%r))});" % name)
    login(page,scan_url);page.get_by_role('button',name='Start camera').click()
    expect(page.locator('#camera-status')).to_contain_text(message)
    field=page.get_by_label('Search product name, SKU, or barcode.');field.fill('Oat milk');field.press('Enter')
    expect(page.get_by_role('heading',name='Choose the correct product')).to_be_visible()
    page.locator('.su-result').click();expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible()


def test_actual_qr_decoder_recognizes_once_and_releases_camera(page,scan_url,app):
    """Verify actual qr decoder recognizes once and releases camera."""
    page.add_init_script("""window.cameraStarts=0;window.cameraStops=0;
    Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
      window.cameraStarts++;const image=new Image();image.src='/products/1/qr.png';await image.decode();
      const canvas=document.createElement('canvas');canvas.width=640;canvas.height=480;
      const c=canvas.getContext('2d');c.fillStyle='white';c.fillRect(0,0,640,480);c.drawImage(image,120,40,400,400);
      const stream=canvas.captureStream(20);stream.getTracks().forEach(t=>{const stop=t.stop.bind(t);t.stop=()=>{window.cameraStops++;stop();};});
      return stream;
    }});""")
    submitted=[];page.on('request',lambda r:submitted.append(r.url) if r.method=='POST' and r.url.endswith('/scan') else None)
    login(page,scan_url)
    assert page.evaluate('window.cameraStarts')==0
    page.get_by_role('button',name='Start camera').click()
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible(timeout=15000)
    assert len(submitted)==1
    with app.app_context(): assert quantity(1,1)==8 and db.session.scalar(select(func.count(Sale.id)))==0
    page.get_by_role('link',name='Scan another product').click()
    expect(page.get_by_role('button',name='Start camera')).to_be_visible()
    assert page.evaluate('window.cameraStarts')==0  # new document; no automatic restart


def test_real_zxing_ean_video_decoder(page,scan_url,app):
    """Verify real zxing ean video decoder."""
    with app.app_context(): db.session.get(Product,1).barcode='4006381333931';db.session.commit()
    image=BytesIO();ean13_image('4006381333931').save(image,'PNG')
    url='data:image/png;base64,'+base64.b64encode(image.getvalue()).decode()
    page.add_init_script("""window.__forceZXing=true;Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
       const image=new Image();image.src='%s';await image.decode();
       const canvas=document.createElement('canvas');canvas.width=1280;canvas.height=720;
       const c=canvas.getContext('2d');c.fillStyle='#bbb';c.fillRect(0,0,1280,720);c.save();c.translate(640,360);c.rotate(0.05);
       c.drawImage(image,-image.width*.85,-image.height*.85,image.width*1.7,image.height*1.7);c.restore();
       return canvas.captureStream(20);
    }});""" % url)
    login(page,scan_url);page.get_by_role('button',name='Start camera').click()
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible(timeout=20000)
    with app.app_context(): assert quantity(1,1)==8


def test_camera_selection_stop_and_late_detection(page,scan_url):
    """Verify camera selection stop and late detection."""
    page.add_init_script("""window.requests=[];window.stopped=0;
      class FakeDetector {static async getSupportedFormats(){return ['qr_code'];} async detect(){return [];}}
      window.BarcodeDetector=FakeDetector;
      Object.defineProperty(navigator.mediaDevices,'enumerateDevices',{value:async()=>[{kind:'videoinput',deviceId:'rear',label:'Rear camera'},{kind:'videoinput',deviceId:'front',label:'Front camera'}]});
      Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async options=>{
        window.requests.push(options);const canvas=document.createElement('canvas');canvas.width=640;canvas.height=480;
        canvas.getContext('2d').fillRect(0,0,640,480);const stream=canvas.captureStream(20);const t=stream.getVideoTracks()[0];const stop=t.stop.bind(t);t.stop=()=>{window.stopped++;stop();};return stream;
      }});""")
    login(page,scan_url);page.get_by_role('button',name='Start camera').click()
    expect(page.locator('#camera-selection')).to_be_visible()
    assert page.evaluate('window.requests[0].video.facingMode.ideal')=='environment'
    page.locator('#camera-device').select_option('front')
    page.wait_for_function('window.requests.length===2')
    assert page.evaluate('window.requests[1].video.deviceId.exact')=='front'
    page.get_by_role('button',name='Stop camera',exact=True).click()
    expect(page.locator('#camera-status')).to_contain_text('Camera stopped')
    assert page.evaluate('window.stopped')==2


def test_confirm_lost_response_checks_status_instead_of_duplicate_sale(page,scan_url,app):
    """Verify confirm lost response checks status instead of duplicate sale."""
    login(page,scan_url);page.goto(scan_url+'/scan?product_id=1&action=sale')
    page.get_by_label('Source location').select_option('1');page.get_by_label('Quantity').fill('2');page.get_by_role('button',name='Review sale').click()
    checks=[]
    page.on('request',lambda r:checks.append(r.url) if '/scan/status/' in r.url else None)
    # Commit the real server request, then simulate losing its response.
    def lose_response(route):
        """Simulate a network response lost after a successful write."""
        route.fetch();route.abort('failed')
    page.route('**/scan/confirm',lose_response)
    page.get_by_role('button',name='Confirm sale',exact=True).click()
    expect(page.get_by_role('heading',name='Update recorded')).to_be_visible(timeout=15000)
    assert checks
    with app.app_context():
        assert quantity(1,1)==6 and db.session.scalar(select(func.count(Sale.id)).where(Sale.store_id==1))==1


@pytest.mark.parametrize('kind,qty,source,dest,expected',[
    ('receipt','4','2',None,(3,9)),('transfer','2','2','1',(5,3)),('waste','1','1',None,(2,5))])
def test_receive_move_waste_full_browser_flow(page,scan_url,app,kind,qty,source,dest,expected):
    """Verify receive move waste full browser flow."""
    login(page,scan_url);page.goto(scan_url+'/scan?product_id=1&action='+kind)
    page.locator('select[name=location_id]').select_option(source)
    page.get_by_label('Quantity').fill(qty)
    if dest: page.locator('select[name=destination_id]').select_option(dest)
    if kind=='receipt': page.get_by_label('Supplier / delivery reference').fill('Browser delivery 123')
    if kind=='waste': page.locator('select[name=waste_reason]').select_option('Spoiled')
    page.locator('#review-action').click()
    expect(page.locator('.su-changes')).to_be_visible()
    with app.app_context(): assert (quantity(1,1,1),quantity(1,1,2))==(3,5)
    page.locator('[data-confirm-button]').click()
    expect(page.get_by_role('heading',name='Update recorded')).to_be_visible()
    with app.app_context():
        assert (quantity(1,1,1),quantity(1,1,2))==expected
        assert db.session.scalar(select(func.count(Sale.id)).where(Sale.store_id==1))==0
        assert reconciliation(1)==[]


def test_switch_action_clears_values_and_cancel_keeps_stock(page,scan_url,app):
    """Verify switch action clears values and cancel keeps stock."""
    login(page,scan_url);page.goto(scan_url+'/scan?product_id=1&action=transfer')
    page.locator('select[name=location_id]').select_option('2');page.locator('select[name=destination_id]').select_option('1')
    page.get_by_label('Quantity').fill('2');page.get_by_label('Note (optional)').fill('Move note')
    page.get_by_role('link',name='Waste',exact=True).click()
    expect(page.locator('[name=destination_id]')).to_have_count(0)
    expect(page.get_by_label('Quantity')).to_have_value('1');expect(page.get_by_label('Note (optional)')).to_have_value('')
    page.locator('select[name=location_id]').select_option('1');page.get_by_label('Waste reason').select_option('Expired')
    page.locator('#review-action').click();page.get_by_role('link',name='Cancel',exact=True).click()
    expect(page.get_by_role('heading',name='Oat milk',exact=True)).to_be_visible()
    with app.app_context(): assert quantity(1,1)==8


def test_purchase_order_receive_routes_and_persists_once(page,scan_url,app):
    """Verify purchase order receive routes and persists once."""
    from app.models import PurchaseOrder,PurchaseOrderItem,StockMovement
    with app.app_context():
        order=PurchaseOrder(store_id=1,supplier_id=1,created_by=1,status='approved')
        db.session.add(order);db.session.flush()
        db.session.add(PurchaseOrderItem(store_id=1,order_id=order.id,product_id=1,destination_id=2,quantity=4,cost_cents=350));db.session.commit();ident=order.id
    login(page,scan_url);page.goto(scan_url+'/scan?product_id=1&action=receipt')
    page.locator('#receiving-source').select_option('order')
    expect(page.locator('[data-standalone-fields]')).to_be_hidden()
    page.locator('[name=purchase_order_id]').select_option(str(ident));page.get_by_role('button',name='Review complete order').click()
    expect(page).to_have_url(scan_url+'/orders/'+str(ident))
    page.get_by_label('Accepted now: Oat milk').fill('4');page.get_by_label('I checked the accepted quantities').check();page.get_by_role('button',name='Receive delivery').click()
    expect(page.get_by_role('alert')).to_contain_text('Order complete')
    page.reload();expect(page.get_by_role('button',name='Receive delivery')).to_have_count(0)
    with app.app_context():
        assert quantity(1,1,2)==9 and db.session.get(PurchaseOrder,ident).status=='received'
        assert db.session.scalar(select(func.count(StockMovement.id)).where(StockMovement.store_id==1,StockMovement.kind=='order_receipt'))==1
