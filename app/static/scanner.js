'use strict';
// Camera scanner: StockSense QR labels plus manufacturer barcodes (EAN-13/8, UPC-A/E, Code 128/39, ITF).
// Order of decoders: native BarcodeDetector (fast, Chrome/Android/Safari 17+) -> jsQR -> ZXing (offline fallback).
// Frames never leave the browser; only the decoded text is submitted.
(()=>{
const video=document.getElementById('camera'),canvas=document.getElementById('scan-canvas'),
start=document.getElementById('start-camera'),stopButton=document.getElementById('stop-camera'),
status=document.getElementById('camera-status'),placeholder=document.getElementById('camera-placeholder'),
code=document.getElementById('scan-code'),form=document.getElementById('scan-form');
if(!video)return;
const FORMATS=['qr_code','ean_13','ean_8','upc_a','upc_e','code_128','code_39','itf'];
let stream=null,running=false,recognized=false,pending=false,generation=0,detector=null,zxing=null,last='',hits=0,tick=0;

function zxingReader(){
 const Z=window.ZXing;if(!Z)return null;
 const hints=new Map(),F=Z.BarcodeFormat;
 hints.set(Z.DecodeHintType.POSSIBLE_FORMATS,[F.EAN_13,F.EAN_8,F.UPC_A,F.UPC_E,F.CODE_128,F.CODE_39,F.ITF,F.QR_CODE]);
 hints.set(Z.DecodeHintType.TRY_HARDER,true);
 const reader=new Z.MultiFormatReader();reader.setHints(hints);
 return {read(gray,w,h){
  try{return reader.decode(new Z.BinaryBitmap(new Z.HybridBinarizer(new Z.RGBLuminanceSource(gray,w,h)))).getText();}
  catch(e){return null;}finally{reader.reset();}
 }};
}
async function nativeDetector(){
 if(!('BarcodeDetector' in window))return null;
 try{const supported=await window.BarcodeDetector.getSupportedFormats();
  const formats=FORMATS.filter(f=>supported.includes(f));
  return formats.length?new window.BarcodeDetector({formats}):null;}catch(e){return null;}
}
function stop(){generation++;running=false;if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;video.srcObject=null;start.hidden=false;start.disabled=false;stopButton.hidden=true;placeholder.hidden=false;}
function accept(value,isQR){
 if(recognized||!value)return;
 // 1-D barcodes: require the same number twice in a row so a partial read never opens the wrong product.
 if(!isQR){if(value!==last){last=value;hits=1;return;}if(++hits<2)return;}
 recognized=true;stop();code.value=value.trim();
 status.textContent=(isQR?'Label':'Barcode '+value)+' found. Opening review…';
 if(navigator.vibrate)navigator.vibrate(60);form.requestSubmit();
}
async function frame(){
 if(!running)return;
 if(video.readyState>=2){
  try{
   if(detector){
    const found=await detector.detect(video);
    if(found.length){accept(found[0].rawValue,found[0].format==='qr_code');}
   }else{
    // Barcodes need more horizontal pixels than QR codes.
    const scale=Math.min(1,960/video.videoWidth);
    canvas.width=Math.round(video.videoWidth*scale);canvas.height=Math.round(video.videoHeight*scale);
    const ctx=canvas.getContext('2d',{willReadFrequently:true});ctx.drawImage(video,0,0,canvas.width,canvas.height);
    const pixels=ctx.getImageData(0,0,canvas.width,canvas.height);
    const qr=window.jsQR?window.jsQR(pixels.data,pixels.width,pixels.height,{inversionAttempts:'dontInvert'}):null;
    if(qr){accept(qr.data,true);}
    else if(zxing&&(tick++%2===0)){
     const d=pixels.data,gray=new Uint8ClampedArray(pixels.width*pixels.height);
     for(let i=0,j=0;j<gray.length;i+=4,j++)gray[j]=(d[i]*306+d[i+1]*601+d[i+2]*117)>>10;
     const text=zxing.read(gray,pixels.width,pixels.height);
     if(text)accept(text,text.startsWith('stocksense:'));
    }
   }
  }catch(e){/* a dropped frame is fine; keep scanning */}
 }
 if(running)setTimeout(()=>requestAnimationFrame(frame),detector?120:60);
}
start.addEventListener('click',async()=>{
 if(pending||running)return;pending=true;start.disabled=true;recognized=false;last='';hits=0;const current=++generation;
 try{
  if(!navigator.mediaDevices?.getUserMedia)throw Error('Camera unavailable. Use HTTPS or localhost, or enter the SKU/barcode manually.');
  const capture=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'},width:{ideal:1920},height:{ideal:1080},focusMode:'continuous'},audio:false});
  if(current!==generation){capture.getTracks().forEach(t=>t.stop());return;}
  stream=capture;video.srcObject=stream;await video.play();
  if(current!==generation){stop();return;}
  detector=window.__forceZXing?null:await nativeDetector();
  zxing=zxing||zxingReader();
  running=true;placeholder.hidden=true;start.hidden=true;stopButton.hidden=false;
  status.textContent='Point at a StockSense QR label or a product barcode. Hold barcodes flat and fill the frame width.';frame();
 }catch(error){stop();status.textContent=error.name==='NotAllowedError'?'Camera permission was denied. Enter the SKU, barcode or code manually.':error.message;}
 finally{pending=false;start.disabled=false;}
});
stopButton.addEventListener('click',()=>{stop();status.textContent='Camera stopped. Manual code entry is available.';});
window.addEventListener('pagehide',stop);document.addEventListener('visibilitychange',()=>{if(document.hidden)stop();});
form.addEventListener('submit',stop);
})();
