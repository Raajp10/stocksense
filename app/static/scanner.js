'use strict';
// Frames stay on device. The only submitted value is a decoded product code; scanning never writes stock.
(() => {/* Process this camera scanning callback. */
 const video=document.getElementById('camera'),canvas=document.getElementById('scan-canvas'),
 start=document.getElementById('start-camera'),stopButton=document.getElementById('stop-camera'),
 status=document.getElementById('camera-status'),placeholder=document.getElementById('camera-placeholder'),
 code=document.getElementById('scan-code'),form=document.getElementById('scan-form'),
 cameraSelect=document.getElementById('camera-device'),cameraLabel=document.getElementById('camera-selection');
 if(!video)return;
 const FORMATS=['qr_code','ean_13','ean_8','upc_a','upc_e','code_128','code_39','itf'];
 let stream=null,running=false,recognized=false,pending=false,generation=0,detector=null,zxing=null,last='',hits=0,tick=0;
 function zxingReader(){/* Create a ZXing decoder when browser-native scanning is unavailable. */
  const Z=window.ZXing;if(!Z)return null;
  const hints=new Map(),F=Z.BarcodeFormat;
  hints.set(Z.DecodeHintType.POSSIBLE_FORMATS,[F.EAN_13,F.EAN_8,F.UPC_A,F.UPC_E,F.CODE_128,F.CODE_39,F.ITF,F.QR_CODE]);
  hints.set(Z.DecodeHintType.TRY_HARDER,true);
  const reader=new Z.MultiFormatReader();reader.setHints(hints);
  return {read(gray,w,h){try{const result=reader.decode(new Z.BinaryBitmap(new Z.HybridBinarizer(new Z.RGBLuminanceSource(gray,w,h))));return {value:result.getText(),qr:result.getBarcodeFormat()===F.QR_CODE};}catch(_){return null;}finally{reader.reset();}}};
 }
 async function nativeDetector(){/* Use the browser barcode detector when supported. */
  if(!('BarcodeDetector' in window)||window.__forceZXing)return null;
  try{const supported=await window.BarcodeDetector.getSupportedFormats(),formats=FORMATS.filter(f=>/* Keep only matching items. */supported.includes(f));return formats.length?new window.BarcodeDetector({formats}):null;}catch(_){return null;}
 }
 function stop(){/* Stop camera tracks and reset scanning controls. */generation++;running=false;if(stream)stream.getTracks().forEach(t=>/* Apply this step to the item. */t.stop());stream=null;video.srcObject=null;start.hidden=false;start.disabled=false;stopButton.hidden=true;placeholder.hidden=false;cameraLabel.hidden=true;}
 function accept(value,isQR){/* Use a recognized scan code once. */
  if(recognized||!value)return;
  if(!isQR){if(value!==last){last=value;hits=1;return;}if(++hits<2)return;}
  recognized=true;stop();code.value=value.trim();
  status.textContent='Product code detected. Camera stopped. Finding the product…';
  if(navigator.vibrate)navigator.vibrate(60);form.requestSubmit();
 }
 async function frame(){/* Decode the next video frame while scanning is active. */
  if(!running)return;
  const current=generation;
  if(video.readyState>=2){
   try{
    if(detector){const found=await detector.detect(video);if(current!==generation||!running)return;if(found.length)accept(found[0].rawValue,found[0].format==='qr_code');}
    // Native implementations may support only QR or miss a frame: retain the installed fallback formats.
    if(!recognized&&running&&(window.jsQR||zxing)){
     const scale=Math.min(1,960/video.videoWidth);canvas.width=Math.round(video.videoWidth*scale);canvas.height=Math.round(video.videoHeight*scale);
     const ctx=canvas.getContext('2d',{willReadFrequently:true});ctx.drawImage(video,0,0,canvas.width,canvas.height);
     const pixels=ctx.getImageData(0,0,canvas.width,canvas.height);
     const qr=window.jsQR?window.jsQR(pixels.data,pixels.width,pixels.height,{inversionAttempts:'dontInvert'}):null;
     if(qr)accept(qr.data,true);
     else if(zxing&&(tick++%2===0)){
      const d=pixels.data,gray=new Uint8ClampedArray(pixels.width*pixels.height);
      for(let i=0,j=0;j<gray.length;i+=4,j++)gray[j]=(d[i]*306+d[i+1]*601+d[i+2]*117)>>10;
      const result=zxing.read(gray,pixels.width,pixels.height);if(result)accept(result.value,result.qr);
     }
    }
   }catch(_){/* Incomplete frames are retried; manual entry remains available. */}
  }
  if(running&&current===generation)setTimeout(()=>/* Compute this value for the current item. */requestAnimationFrame(frame),120);
 }
 const errors={NotAllowedError:'Camera permission was denied. Allow camera access in your browser or use manual search.',NotFoundError:'No camera was found. Connect a camera or use manual search.',NotReadableError:'The camera is in use or could not start. Close other camera apps or use manual search.',OverconstrainedError:'This camera does not support the requested settings. Choose another camera or use manual search.',SecurityError:'Camera access is blocked. Open this page using HTTPS or supported localhost, or use manual search.'};
 async function startCamera(deviceId){/* Start the selected camera and report device errors. */
  if(pending||running)return;pending=true;start.disabled=true;stopButton.hidden=false;recognized=false;last='';hits=0;
  const current=++generation;
  status.textContent='Requesting camera access…';
  try{
   if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia)throw Error('Camera unavailable. Use HTTPS or a supported localhost browser. Manual search still works.');
   detector=await nativeDetector();zxing=zxing||zxingReader();
   if(!detector&&!zxing&&!window.jsQR)throw Error('Camera scanning is unsupported in this browser. Use manual search or a scanner that types codes.');
   if(current!==generation)return;
   const capture=await navigator.mediaDevices.getUserMedia({video:{...(deviceId?{deviceId:{exact:deviceId}}:{facingMode:{ideal:'environment'}}),width:{ideal:1920},height:{ideal:1080}},audio:false});
   if(current!==generation){capture.getTracks().forEach(t=>/* Apply this step to the item. */t.stop());return;}
   stream=capture;video.srcObject=stream;await video.play();
   if(current!==generation)return;
   running=true;placeholder.hidden=true;start.hidden=true;stopButton.hidden=false;
   status.textContent='Scanning… Hold a barcode or StockSense QR label inside the frame.';
   frame();
   try{
    const devices=(await navigator.mediaDevices.enumerateDevices()).filter(d=>/* Keep only matching items. */d.kind==='videoinput');
    if(current!==generation||!running)return;
    cameraSelect.replaceChildren();devices.forEach((device,index)=>{/* Apply this step to each matching item. */const option=document.createElement('option');option.value=device.deviceId;option.textContent=device.label||'Camera '+(index+1);cameraSelect.append(option);});
    cameraSelect.value=stream.getVideoTracks()[0]?.getSettings().deviceId||deviceId||devices[0]?.deviceId||'';
    cameraLabel.hidden=devices.length<2;
   }catch(_){/* Camera selection is optional. */}
  }catch(error){if(current===generation){stop();status.textContent=errors[error.name]||error.message||'Camera could not start. Use manual search.';}}
  finally{pending=false;start.disabled=false;}
 }
 start.addEventListener('click',()=>/* Handle this control event. */startCamera());
 cameraSelect.addEventListener('change',()=>{/* Refresh controls after the selection changes. */const id=cameraSelect.value;stop();startCamera(id);});
 stopButton.addEventListener('click',()=>{/* Handle the selected action. */stop();status.textContent='Camera stopped. Manual search is available.';});
 window.addEventListener('pagehide',stop);
 document.addEventListener('visibilitychange',()=>{/* Pause scanning when the page is hidden. */if(document.hidden){stop();status.textContent='Camera paused. Choose Start camera to scan again.';}});
 form.addEventListener('submit',stop);
})();
