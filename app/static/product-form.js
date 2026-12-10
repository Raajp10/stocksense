'use strict';
// Product form: "Scan" opens the camera and reads a barcode or QR code into the Barcode field,
// then "Look up" (run automatically after a scan) asks the server what the code is:
//   - already in this store  -> offer to open that product instead of creating a duplicate
//   - a retail barcode found in Open Food Facts -> fill the empty name / category / description
//   - anything else -> keep the code; the owner types the details
// Decoding uses the browser's BarcodeDetector when available, otherwise jsQR (QR) + ZXing (1-D barcodes).
// Camera frames never leave the device; only the decoded code is sent for lookup.
(()=>{/* Initialize product lookup and camera scanning. */
const form=document.querySelector('[data-product-form]');if(!form)return;
const field=form.querySelector('[data-barcode-field]'),status=form.querySelector('[data-barcode-status]');
const panel=form.querySelector('[data-scanner-panel]'),video=form.querySelector('[data-scanner-video]'),
canvas=form.querySelector('[data-scanner-canvas]'),camStatus=form.querySelector('[data-scanner-status]');
let stream=null,running=false,detector=null,zxing=null,last='',hits=0,tick=0;

function say(text){/* Show scanner feedback to the user. */status.textContent=text;}
function setIfEmpty(name,value){/* Fill a product field only when the user has not entered a value. */const el=form.querySelector('[name="'+name+'"]');if(el&&value&&!el.value.trim())el.value=value;}
function chooseCategory(value){/* Select the best matching product category. */
 if(!value)return;const select=form.querySelector('select[name="category"]');
 const existing=[...select.options].find(o=>/* Find a matching item. */o.value.toLowerCase()===value.toLowerCase());
 if(existing){select.value=existing.value;}else{select.value='__new__';const box=form.querySelector('[name="category_new"]');if(!box.value)box.value=value;}
 select.dispatchEvent(new Event('change'));
}

async function lookup(){/* Look up a scanned barcode or SKU. */
 const code=field.value.trim();if(!code){say('Scan or type a barcode first.');return;}
 say('Looking up '+code+'…');
 try{
  const response=await fetch(form.dataset.lookupUrl+'?code='+encodeURIComponent(code),{headers:{'Accept':'application/json'}});
  const data=await response.json();
  if(data.barcode)field.value=data.barcode;else if(code.startsWith('stocksense:'))field.value='';
  if(data.source==='store'){
   status.innerHTML='';const link=document.createElement('a');link.href=data.url;link.textContent='Open '+data.name+' →';
   status.append(data.message+' ',link);return;
  }
  if(data.found){setIfEmpty('name',data.name);setIfEmpty('description',data.description);chooseCategory(data.category);}
  say(data.message||'Done.');
 }catch(e){say('Could not look up the code right now. It is kept in the field; fill in the details yourself.');}
}

function zxingReader(){/* Create a ZXing decoder when browser-native scanning is unavailable. */
 const Z=window.ZXing;if(!Z)return null;const hints=new Map(),F=Z.BarcodeFormat;
 hints.set(Z.DecodeHintType.POSSIBLE_FORMATS,[F.EAN_13,F.EAN_8,F.UPC_A,F.UPC_E,F.CODE_128,F.CODE_39,F.ITF,F.QR_CODE]);
 hints.set(Z.DecodeHintType.TRY_HARDER,true);const reader=new Z.MultiFormatReader();reader.setHints(hints);
 return gray=>{/* Process this product lookup and camera scanning callback. */try{return reader.decode(new Z.BinaryBitmap(new Z.HybridBinarizer(new Z.RGBLuminanceSource(gray,canvas.width,canvas.height)))).getText();}catch(e){return null;}finally{reader.reset();}};
}
async function nativeDetector(){/* Use the browser barcode detector when supported. */
 if(!('BarcodeDetector' in window))return null;
 try{const want=['qr_code','ean_13','ean_8','upc_a','upc_e','code_128','code_39','itf'];
  const ok=(await window.BarcodeDetector.getSupportedFormats()).filter(f=>/* Keep only matching items. */want.includes(f));
  return ok.length?new window.BarcodeDetector({formats:ok}):null;}catch(e){return null;}
}
function stop(){/* Stop camera tracks and reset scanning controls. */running=false;if(stream)stream.getTracks().forEach(t=>/* Apply this step to the item. */t.stop());stream=null;video.srcObject=null;panel.hidden=true;}
function found(value,isQR){/* Place the recognized code into the product form. */
 if(!value)return;
 if(!isQR){if(value!==last){last=value;hits=1;return;}if(++hits<2)return;}  // 1-D codes: same read twice
 stop();field.value=value.trim();if(navigator.vibrate)navigator.vibrate(60);lookup();
}
async function frame(){/* Decode the next video frame while scanning is active. */
 if(!running)return;
 if(video.readyState>=2){
  try{
   if(detector){const codes=await detector.detect(video);if(codes.length)found(codes[0].rawValue,codes[0].format==='qr_code');}
   else{
    const scale=Math.min(1,960/video.videoWidth);canvas.width=Math.round(video.videoWidth*scale);canvas.height=Math.round(video.videoHeight*scale);
    const ctx=canvas.getContext('2d',{willReadFrequently:true});ctx.drawImage(video,0,0,canvas.width,canvas.height);
    const px=ctx.getImageData(0,0,canvas.width,canvas.height);
    const qr=window.jsQR?window.jsQR(px.data,px.width,px.height,{inversionAttempts:'dontInvert'}):null;
    if(qr)found(qr.data,true);
    else if(zxing&&tick++%2===0){const d=px.data,gray=new Uint8ClampedArray(px.width*px.height);
     for(let i=0,j=0;j<gray.length;i+=4,j++)gray[j]=(d[i]*306+d[i+1]*601+d[i+2]*117)>>10;
     const text=zxing(gray);if(text)found(text,text.startsWith('stocksense:'));}
   }
  }catch(e){/* skip a bad frame */}
 }
 if(running)setTimeout(()=>/* Compute this value for the current item. */requestAnimationFrame(frame),detector?120:60);
}
async function start(){/* Open the camera and begin scanning. */
 if(running)return;last='';hits=0;panel.hidden=false;camStatus.textContent='Starting camera…';
 try{
  if(!navigator.mediaDevices?.getUserMedia)throw Error('Camera unavailable here (it needs HTTPS or localhost). Type the number instead.');
  stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'},width:{ideal:1920},height:{ideal:1080}},audio:false});
  video.srcObject=stream;await video.play();
  detector=window.__forceZXing?null:await nativeDetector();zxing=zxing||zxingReader();
  running=true;camStatus.textContent='Point at the barcode or QR code. Hold barcodes flat, filling the frame width.';frame();
 }catch(error){stop();say(error.name==='NotAllowedError'?'Camera permission was denied. Type the barcode instead.':error.message);}
}
form.querySelector('[data-scan-barcode]').addEventListener('click',start);
form.querySelector('[data-scanner-stop]').addEventListener('click',stop);
form.querySelector('[data-lookup-barcode]').addEventListener('click',lookup);
field.addEventListener('keydown',e=>{/* Handle keyboard input for this control. */if(e.key==='Enter'){e.preventDefault();lookup();}});  // USB scanners end with Enter
window.addEventListener('pagehide',stop);form.addEventListener('submit',stop);
// Opened from "Add product" on the scan page with a barcode: fill the empty details straight away.
const nameField=form.querySelector('[name="name"]');
if(field.value.trim()&&nameField&&!nameField.value.trim())lookup();
})();
