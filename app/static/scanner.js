// Camera QR scanner for the Scan & record page.
// Opens the back camera, reads frames into a canvas, decodes QR codes with jsQR
// (bundled locally in static/vendor) and submits the first code found.
// Typed SKU entry always works if the camera is denied or unavailable.
'use strict';
(()=>{
const video=document.getElementById('camera'),canvas=document.getElementById('scan-canvas'),
start=document.getElementById('start-camera'),stopButton=document.getElementById('stop-camera'),
status=document.getElementById('camera-status'),placeholder=document.getElementById('camera-placeholder'),
code=document.getElementById('scan-code'),form=document.getElementById('scan-form');
if(!video)return;
let stream=null,running=false,recognized=false,pending=false,generation=0;
// Stop the camera and reset the buttons.
function stop(){generation++;running=false;if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;video.srcObject=null;start.hidden=false;start.disabled=false;stopButton.hidden=true;placeholder.hidden=false;}
// A QR code was found: stop scanning and submit it for server-side lookup (no stock changes yet).
function accept(value){if(recognized||!value)return;recognized=true;stop();code.value=value;status.textContent='Product code found. Opening review…';form.requestSubmit();}
// Grab one video frame (scaled to <=640 px), try to decode a QR code, repeat on the next animation frame.
async function frame(){
 if(!running)return;
 if(video.readyState>=2){
  const scale=Math.min(1,640/video.videoWidth);
  canvas.width=Math.round(video.videoWidth*scale);canvas.height=Math.round(video.videoHeight*scale);
  const ctx=canvas.getContext('2d',{willReadFrequently:true});ctx.drawImage(video,0,0,canvas.width,canvas.height);
  const pixels=ctx.getImageData(0,0,canvas.width,canvas.height);
  const result=window.jsQR(pixels.data,pixels.width,pixels.height,{inversionAttempts:'dontInvert'});
  if(result){accept(result.data);return;}
  // No QR code: every 4th frame, look for a package barcode (EAN-13, UPC-A, EAN-8, Code 128...).
  if(++tick%4===0){const code=await readBarcode();if(code){accept(code);return;}}
 }
 if(running)requestAnimationFrame(frame);
}
// Browser's built-in BarcodeDetector when available (Chrome on Mac/Android), else the bundled ZXing reader.
let tick=0,detector=null,zxing=null;
const FORMATS=['ean_13','ean_8','upc_a','upc_e','code_128','code_39','itf'];
async function readBarcode(){
 try{
  if('BarcodeDetector' in window){
   if(!detector){const supported=await window.BarcodeDetector.getSupportedFormats();detector=new window.BarcodeDetector({formats:FORMATS.filter(f=>supported.includes(f))});}
   const found=await detector.detect(canvas);if(found.length)return found[0].rawValue;
  }else if(window.ZXing){
   if(!zxing){zxing=new ZXing.MultiFormatReader();const hints=new Map();hints.set(ZXing.DecodeHintType.POSSIBLE_FORMATS,[ZXing.BarcodeFormat.EAN_13,ZXing.BarcodeFormat.EAN_8,ZXing.BarcodeFormat.UPC_A,ZXing.BarcodeFormat.UPC_E,ZXing.BarcodeFormat.CODE_128,ZXing.BarcodeFormat.CODE_39,ZXing.BarcodeFormat.ITF]);hints.set(ZXing.DecodeHintType.TRY_HARDER,true);zxing.setHints(hints);}
   const bitmap=new ZXing.BinaryBitmap(new ZXing.HybridBinarizer(new ZXing.HTMLCanvasElementLuminanceSource(canvas)));
   return zxing.decodeWithState(bitmap).getText();
  }
 }catch(error){/* nothing found in this frame */}
 return null;
}
// Start camera: request permission, play the stream, begin scanning. `generation` cancels stale starts.
start.addEventListener('click',async()=>{
 if(pending||running)return;pending=true;start.disabled=true;recognized=false;const current=++generation;
 try{
  if(!navigator.mediaDevices?.getUserMedia)throw Error('Camera unavailable. Use HTTPS or localhost, or enter the SKU manually.');
  const capture=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'},width:{ideal:1280}},audio:false});
  if(current!==generation){capture.getTracks().forEach(t=>t.stop());return;}
  stream=capture;video.srcObject=stream;await video.play();
  if(current!==generation){stop();return;}
  running=true;placeholder.hidden=true;start.hidden=true;stopButton.hidden=false;
  status.textContent='Point at a StockSense QR label or the product barcode. Scanning pauses after the first code.';frame();
 }catch(error){stop();status.textContent=error.name==='NotAllowedError'?'Camera permission was denied. Enter the SKU or code manually.':error.message;}
 finally{pending=false;start.disabled=false;}
});
stopButton.addEventListener('click',()=>{stop();status.textContent='Camera stopped. Manual code entry is available.';});
// Always release the camera when leaving or hiding the page, or after submitting.
window.addEventListener('pagehide',stop);document.addEventListener('visibilitychange',()=>{if(document.hidden)stop();});
form.addEventListener('submit',stop);
})();
