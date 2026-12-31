"""TeklifMotoru v0.25.0 — çift taraflı AI form kartları ve istemci kodu.

AI_ENABLED=false iken kartlar gizli kalır ve manuel akış değişmez.
"""

AI_CSS = r"""<style id="tm-v025-ai">
.tm-ai-card{border:1px solid #BFDBFE;background:linear-gradient(180deg,#EFF6FF 0%,#FFFFFF 100%);border-radius:12px;padding:15px;margin:0 0 14px;}
.tm-ai-card[hidden]{display:none !important;}
.tm-ai-details{margin:0;}
.tm-ai-summary{cursor:pointer;font-weight:800;color:var(--tm-primary);font-size:13px;line-height:1.45;padding:2px 0;}
.tm-ai-body{margin-top:10px;}
.tm-ai-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-weight:800;color:var(--tm-primary);margin-bottom:4px;}
.tm-ai-badge{font-size:10px;font-weight:800;background:var(--tm-primary);color:#fff;border-radius:999px;padding:2px 8px;}
.tm-ai-card p{margin:0 0 9px;color:var(--tm-text-muted);font-size:12px;}
.tm-ai-card textarea{min-height:78px;font-size:14px;margin:0 0 8px;}
.tm-ai-row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}
.tm-ai-row input[type=file]{max-width:100%;font-size:12px;background:#fff;}
.tm-ai-status{font-size:12px;margin-top:8px;color:var(--tm-text-muted);line-height:1.45;}
.tm-ai-status.tm-ai-error{color:#991B1B;}
.tm-ai-note{font-size:11px;color:var(--tm-text-subtle);margin:6px 0 0;}
.tm-ai-audio-btn{font-size:12px;padding:8px 10px;min-height:38px;gap:6px;}
.tm-ai-audio-btn svg{width:16px;height:16px;flex:0 0 16px;}
.tm-ai-row label.tm-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid var(--tm-border,#E2E8F0);border-radius:8px;background:#fff;color:var(--tm-text,#0F172A);cursor:pointer;font-weight:700;box-sizing:border-box;}
.tm-ai-recorder{display:flex;align-items:center;gap:10px;flex-wrap:wrap;border:1px solid #FCA5A5;background:#FEF2F2;border-radius:10px;padding:9px 11px;margin:8px 0 0;}
.tm-ai-recorder[hidden]{display:none !important;}
.tm-rec-dot{width:10px;height:10px;border-radius:999px;background:#DC2626;box-shadow:0 0 0 3px rgba(220,38,38,.15);animation:tmRecPulse 1s infinite;}
@keyframes tmRecPulse{0%,100%{opacity:1}50%{opacity:.35}}
.tm-ai-rec-time{font-variant-numeric:tabular-nums;color:#991B1B;font-weight:800;font-size:15px;}
.tm-ai-audio-preview{display:flex;align-items:center;gap:8px;flex-wrap:wrap;border:1px solid var(--tm-border);background:#fff;border-radius:10px;padding:8px 10px;margin:8px 0 0;font-size:12px;}
.tm-ai-audio-preview[hidden]{display:none !important;}
.tm-ai-audio-preview .tm-audio-name{flex:1 1 auto;min-width:120px;overflow-wrap:anywhere;}
.tm-ai-audio-preview button{padding:6px 9px;min-height:32px;font-size:12px;}
.tm-unparsed-note{margin:0 0 10px;padding:8px 10px;border:1px solid #FDE68A;background:#FFFBEB;color:#92400E;border-radius:8px;font-size:12px;line-height:1.45;}
.tm-unparsed-note strong{font-weight:800;}
</style>"""

AI_RFQ_HTML = r"""<div class="tm-ai-card" id="ai-rfq-card" hidden>
  <div class="tm-ai-head">✨ AI ile 5 Saniyede Doldur <span class="tm-ai-badge">Yeni</span></div>
  <p>WhatsApp listenizi yapıştırın, fotoğrafla gönderin veya mikrofonla söyleyin; ürünleri ve miktarları form satırlarına taslak olarak dolduralım.</p>
  <textarea id="ai-rfq-text" maxlength="4000" placeholder="WhatsApp listenizi buraya yapıştırın..."></textarea>
  <div class="tm-ai-row">
    <label class="tm-btn tm-ai-audio-btn" for="ai-rfq-image"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m3 17 5-4 4 3 3-2 6 4"/></svg><span>Fotoğraf Yükle</span></label>
    <input type="file" id="ai-rfq-image" accept="image/jpeg,image/png,image/webp" hidden/>
    <button type="button" id="ai-rfq-mic" class="tm-btn tm-ai-audio-btn" aria-label="Mikrofonla ses kaydet"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5M8 22h8"/></svg><span>Mikrofonla Söyle</span></button>
    <button type="button" id="ai-rfq-audio-btn" class="tm-btn tm-ai-audio-btn"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12M7 10l5 5 5-5M4 21h16"/></svg><span>Ses Dosyası Yükle</span></button>
    <input type="file" id="ai-rfq-audio" accept=".ogg,.opus,.m4a,.mp3,.wav,.webm,audio/*" hidden/>
    <button type="button" id="ai-rfq-btn" class="tm-btn tm-btn-primary">Taslak Oluştur</button>
  </div>
  <div class="tm-ai-recorder" id="ai-rfq-recorder" hidden><span class="tm-rec-dot"></span><strong class="tm-ai-rec-time" id="ai-rfq-rec-time">00:00</strong><button type="button" id="ai-rfq-rec-stop" class="tm-btn tm-btn-outline">Durdur</button></div>
  <div class="tm-ai-audio-preview" id="ai-rfq-audio-preview" hidden></div>
  <div id="ai-rfq-status" class="tm-ai-status" role="status"></div>
  <p class="tm-ai-note">Gönderdiğiniz metin, fotoğraf veya ses yalnızca formu doldurmak için işlenir, saklanmaz; onaylamadan önce rakamları kontrol edin.</p>
</div>"""

AI_QUOTE_HTML = r"""<div class="tm-ai-card" id="ai-quote-card" hidden>
  <details class="tm-ai-details" id="ai-quote-details">
    <summary class="tm-ai-summary">Yazarak, fotoğrafla ya da sesle doldurun</summary>
    <div class="tm-ai-body">
      <div class="tm-ai-head" hidden>✨ Teklifinizi Yazın, Fotoğrafını Atın veya Sesle Gönderin — Form Otomatik Dolsun</div>
      <p>Fiyat listenizi kısa bir yazıyla, fotoğrafla veya ses kaydıyla iletin; kalem fiyatları, vade ve teslim alanları taslak olarak dolsun.</p>
      <textarea id="ai-quote-text" maxlength="4000" placeholder="Örn: domates 42 TL, un çuval 780 TL, vade 30 gün, teslim 2 gün"></textarea>
      <div class="tm-ai-row">
        <label class="tm-btn tm-ai-audio-btn" for="ai-quote-image"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m3 17 5-4 4 3 3-2 6 4"/></svg><span>Fotoğraf Yükle</span></label>
        <input type="file" id="ai-quote-image" accept="image/jpeg,image/png,image/webp" hidden/>
        <button type="button" id="ai-quote-mic" class="tm-btn tm-ai-audio-btn" aria-label="Mikrofonla ses kaydet"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5M8 22h8"/></svg><span>Mikrofonla Söyle</span></button>
        <button type="button" id="ai-quote-audio-btn" class="tm-btn tm-ai-audio-btn"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12M7 10l5 5 5-5M4 21h16"/></svg><span>Ses Dosyası Yükle</span></button>
        <input type="file" id="ai-quote-audio" accept=".ogg,.opus,.m4a,.mp3,.wav,.webm,audio/*" hidden/>
        <button type="button" id="ai-quote-btn" class="tm-btn tm-btn-primary">Taslak Oluştur</button>
      </div>
      <div class="tm-ai-recorder" id="ai-quote-recorder" hidden><span class="tm-rec-dot"></span><strong class="tm-ai-rec-time" id="ai-quote-rec-time">00:00</strong><button type="button" id="ai-quote-rec-stop" class="tm-btn tm-btn-outline">Durdur</button></div>
      <div class="tm-ai-audio-preview" id="ai-quote-audio-preview" hidden></div>
      <div id="ai-quote-status" class="tm-ai-status" role="status"></div>
      <p class="tm-ai-note">Gönderdiğiniz metin, fotoğraf veya ses yalnızca formu doldurmak için işlenir, saklanmaz; onaylamadan önce rakamları kontrol edin.</p>
    </div>
  </details>
</div>"""

AI_AUDIO_JS = r"""<script id="tm-v0253-audio">
(function(){
  "use strict";
  if(window.TMAiAudio) return;
  window.TMAiFriendlyError=function(err,status){
    var msg=String((err && err.message) || "");
    var low=msg.toLowerCase();
    var technical=/json|timeout|traceback|exception|undefined|null|failed to fetch|networkerror|load failed|stack|syntax|err_|econn|fetch/.test(low);
    if(status===429) return "Bugünkü yapay zekâ hakkınız doldu. Lütfen daha sonra tekrar deneyin.";
    if(status===401||status===403) return "Bu işlem için oturumunuzun süresi dolmuş olabilir. Lütfen sayfayı yenileyip tekrar deneyin.";
    if(status===413) return "Seçtiğiniz dosya çok büyük. Lütfen daha küçük bir dosya seçin.";
    if(!status || technical){ return "İnternet bağlantınızda bir sorun var gibi görünüyor. Lütfen bağlantınızı kontrol edip tekrar deneyin."; }
    if(status>=500 && technical) return "Yapay zekâ şu anda yanıt veremiyor. Lütfen biraz sonra tekrar deneyin.";
    if(status>=400 && msg && !technical) return msg;
    return "Yapay zekâdan anlaşılır bir yanıt alamadık. Lütfen tekrar deneyin.";
  };
  window.TMAiSetRowNote=function(row,note){
    if(!row || !row.parentNode) return;
    var old=row.nextElementSibling;
    if(old && old.classList && old.classList.contains("tm-unparsed-note")) old.remove();
    if(!note) return;
    var div=document.createElement("div");
    div.className="tm-unparsed-note";
    div.setAttribute("role","note");
    div.textContent="Şunu anlayamadım: "+String(note);
    row.parentNode.insertBefore(div,row.nextSibling);
  };
  var MAX_MS=60000;
  function pad(n){ return String(n).padStart(2,"0"); }
  function fmtMs(ms){ var s=Math.max(0,Math.floor(ms/1000)); return pad(Math.floor(s/60))+":"+pad(s%60); }
  function pickMime(){
    if(typeof MediaRecorder==="undefined") return "";
    var candidates=["audio/webm;codecs=opus","audio/webm","audio/mp4"];
    for(var i=0;i<candidates.length;i++){
      try{ if(MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(candidates[i])) return candidates[i]; }catch(e){}
    }
    return "";
  }
  function extFor(mime){ if((mime||"").indexOf("mp4")>=0) return "m4a"; if((mime||"").indexOf("ogg")>=0) return "ogg"; return "webm"; }
  function micErrorText(err){
    var name=(err && err.name) ? String(err.name) : "Error";
    var msg;
    if(name==="NotAllowedError" || name==="SecurityError"){
      msg="Mikrofon izni verilmedi veya engellendi. Adres çubuğundaki mikrofon iznini açıp tekrar deneyin.";
    } else if(name==="NotFoundError"){
      msg="Cihazda mikrofon bulunamadı. Bir mikrofon bağlayıp tekrar deneyin.";
    } else if(name==="NotReadableError"){
      msg="Mikrofon başka bir uygulama tarafından kullanılıyor. Diğer uygulamayı kapatıp tekrar deneyin.";
    } else {
      msg="Mikrofon başlatılamadı. Tarayıcı izinlerini kontrol edin veya ses dosyası yükleyin.";
    }
    return msg + " (" + name + ")";
  }
  window.TMAiAudio = {
    create: function(prefix, onStatus){
      var mic=document.getElementById(prefix+"-mic");
      var audioInput=document.getElementById(prefix+"-audio");
      var audioBtn=document.getElementById(prefix+"-audio-btn");
      var recBox=document.getElementById(prefix+"-recorder");
      var recTime=document.getElementById(prefix+"-rec-time");
      var recStop=document.getElementById(prefix+"-rec-stop");
      var preview=document.getElementById(prefix+"-audio-preview");
      var state={file:null, recorder:null, stream:null, chunks:[], timer:null, startedAt:0, elapsed:0, mime:""};
      function setStatus(msg, error){ if(onStatus) onStatus(msg,error); }
      function isRecording(){ return !!(state.recorder && state.recorder.state==="recording"); }
      function clearTimer(){ if(state.timer){ clearInterval(state.timer); state.timer=null; } }
      function stopStream(){ try{ if(state.stream){ state.stream.getTracks().forEach(function(t){ t.stop(); }); } }catch(e){} state.stream=null; }
      function resetRecUI(){
        if(recBox) recBox.hidden=true;
        if(recStop) recStop.hidden=true;
        if(mic){ mic.disabled=false; mic.setAttribute("aria-pressed","false"); }
      }
      function showPreview(name, label){
        if(!preview) return;
        preview.innerHTML="";
        preview.hidden=false;
        var span=document.createElement("span"); span.className="tm-audio-name"; span.textContent=label||name;
        var rm=document.createElement("button"); rm.type="button"; rm.className="tm-btn tm-btn-outline"; rm.textContent="Kaldır ×";
        rm.addEventListener("click", clear);
        preview.appendChild(span); preview.appendChild(rm);
      }
      function clear(){
        clearTimer();
        try{ if(state.recorder && state.recorder.state!=="inactive"){ state.recorder.onstop=null; state.recorder.stop(); } }catch(e){}
        stopStream();
        state.recorder=null; state.chunks=[]; state.file=null; state.mime=""; state.elapsed=0; state.startedAt=0;
        if(audioInput) audioInput.value="";
        resetRecUI();
        if(preview){ preview.hidden=true; preview.innerHTML=""; }
      }
      function finish(){
        clearTimer();
        var blob=null;
        try{
          var type=(state.recorder && state.recorder.mimeType) ? state.recorder.mimeType : (state.mime || "audio/webm");
          blob=new Blob(state.chunks,{type:type});
        }catch(e){}
        var durationMs=state.elapsed || (state.startedAt ? Date.now()-state.startedAt : 0);
        state.recorder=null; state.chunks=[]; state.startedAt=0;
        stopStream(); resetRecUI();
        if(blob && blob.size>0){
          var mime=blob.type || state.mime || "audio/webm";
          var name="ses-kaydi-"+extFor(mime);
          try{ state.file=new File([blob],name,{type:mime}); }catch(e){ state.file=blob; try{ state.file.name=name; }catch(e2){} }
          state.mime=mime;
          showPreview(name,"Ses kaydı · "+fmtMs(durationMs));
          setStatus("Ses kaydı hazır. Taslak oluşturabilirsiniz.");
        } else {
          setStatus("Ses kaydı alınamadı. Lütfen tekrar deneyin veya ses dosyası yükleyin.",true);
        }
      }
      function stopRecording(){
        if(!state.recorder || state.recorder.state==="inactive"){ resetRecUI(); return; }
        try{ state.recorder.stop(); }catch(e){ resetRecUI(); }
      }
      function tick(){
        if(!state.recorder) return;
        state.elapsed=Date.now()-state.startedAt;
        if(recTime) recTime.textContent=fmtMs(state.elapsed);
        if(state.elapsed>=MAX_MS){
          state.elapsed=MAX_MS;
          if(recTime) recTime.textContent=fmtMs(MAX_MS);
          stopRecording();
        }
      }
      function startRecorder(stream, mime){
        try{
          var recorder;
          try{ recorder=mime?new MediaRecorder(stream,{mimeType:mime}):new MediaRecorder(stream); }
          catch(e){ recorder=new MediaRecorder(stream); }
          state.recorder=recorder;
          state.mime=recorder.mimeType || mime || "audio/webm";
          state.chunks=[];
          state.startedAt=Date.now(); state.elapsed=0;
          recorder.addEventListener("dataavailable",function(ev){ if(ev.data && ev.data.size>0) state.chunks.push(ev.data); });
          recorder.addEventListener("stop",finish);
          recorder.addEventListener("error",function(ev){
            var nm=(ev && ev.error && ev.error.name) ? String(ev.error.name) : "MediaRecorderError";
            setStatus("Ses kaydı sırasında hata oluştu. ("+nm+")",true);
            stopStream(); resetRecUI();
          });
          recorder.start(250);
          if(recBox) recBox.hidden=false;
          if(recStop) recStop.hidden=false;
          if(mic){ mic.disabled=true; mic.setAttribute("aria-pressed","true"); }
          if(recTime) recTime.textContent="00:00";
          clearTimer(); state.timer=setInterval(tick,200);
          setStatus("Kayıt sürüyor...");
        }catch(err){
          stopStream(); state.recorder=null; resetRecUI();
          setStatus(micErrorText(err),true);
        }
      }
      function requestMic(){
        if(isRecording()) return;
        if(!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder==="undefined"){
          setStatus("Bu tarayıcı mikrofon kaydını desteklemiyor. Ses dosyası yükleyebilirsiniz.",true);
          return;
        }
        var mime=pickMime();
        var pending;
        try{
          // Kullanıcı tıklaması içinde, araya await girmeden doğrudan çağrılır.
          pending=navigator.mediaDevices.getUserMedia({audio:true});
        }catch(err){
          setStatus(micErrorText(err),true); return;
        }
        if(!pending || typeof pending.then!=="function"){
          setStatus("Mikrofon başlatılamadı. Bu tarayıcı ses iznini desteklemiyor. (NotSupportedError)",true);
          return;
        }
        pending.then(function(stream){
          clear();
          state.stream=stream;
          startRecorder(stream,mime);
        }).catch(function(err){
          stopStream(); state.recorder=null; resetRecUI();
          setStatus(micErrorText(err),true);
        });
      }
      if(mic) mic.addEventListener("click",requestMic);
      if(recStop) recStop.addEventListener("click",stopRecording);
      if(audioBtn && audioInput) audioBtn.addEventListener("click",function(){ audioInput.click(); });
      if(audioInput) audioInput.addEventListener("change",function(){
        var f=audioInput.files && audioInput.files[0] ? audioInput.files[0] : null;
        if(!f) return;
        if(f.size>5*1024*1024){
          setStatus("Ses dosyası 5 MB sınırını aşıyor. Lütfen daha kısa bir kayıt seçin.",true);
          audioInput.value=""; return;
        }
        clear(); state.file=f; state.mime=f.type||"";
        showPreview(f.name,"Ses dosyası · "+(f.name||"ses"));
        setStatus("Ses dosyası hazır. Taslak oluşturabilirsiniz.");
      });
      return { getFile:function(){ return state.file; }, isRecording:isRecording, clear:clear };
    }
  };
})();
</script>"""

KOBI_AI_JS = r"""<script id="tm-v025-kobi-ai">
(function(){
  "use strict";
  var tok=localStorage.getItem("token")||"";
  var card=document.getElementById("ai-rfq-card");
  if(!card) return;
  var btn=document.getElementById("ai-rfq-btn");
  var txt=document.getElementById("ai-rfq-text");
  var file=document.getElementById("ai-rfq-image");
  var statusEl=document.getElementById("ai-rfq-status");
  function status(msg, error){
    if(!statusEl) return;
    statusEl.textContent=msg||"";
    statusEl.className="tm-ai-status"+(error?" tm-ai-error":"");
  }
  var audioApi=window.TMAiAudio?window.TMAiAudio.create("ai-rfq",status):null;
  fetch("/api/ai/status",{cache:"no-store"}).then(function(r){return r.json();}).then(function(d){
    if(d && d.ai_enabled){ card.hidden=false; } else { card.hidden=true; }
  }).catch(function(){ card.hidden=true; });
  btn.addEventListener("click", async function(){
    var text=(txt.value||"").trim();
    var f=file.files && file.files[0] ? file.files[0] : null;
    var af=audioApi?audioApi.getFile():null;
    if(audioApi && audioApi.isRecording()){ status("Kayıt sürüyor, önce kaydı durdurun.",true); return; }
    if(!text && !f && !af){ status("Lütfen kısa bir metin yazın, fotoğraf seçin veya ses kaydı ekleyin.",true); return; }
    var fd=new FormData();
    if(text) fd.append("raw_text",text);
    if(f) fd.append("image",f);
    if(af) fd.append("audio",af,af.name||"ses-kaydi.webm");
    btn.disabled=true; status("Taslak hazırlanıyor...");
    var failStatus=0;
    try{
      var tok=localStorage.getItem("token")||"";
      var res=await fetch("/api/ai/draft-rfq",{method:"POST",headers:tok?{"Authorization":"Bearer "+tok}:{},body:fd});
      var raw=await res.text(); var data={}; try{data=JSON.parse(raw);}catch(e){data={detail:raw};}
      failStatus=res.status;
      if(!res.ok){ var msg=Array.isArray(data.detail)?data.detail.map(function(x){return x.msg||"";}).join("; "):(data.detail||"İstek tamamlanamadı"); throw new Error(msg); }
      await apply(data);
    }catch(err){ status(window.TMAiFriendlyError?window.TMAiFriendlyError(err,failStatus):"Yapay zekâ şu anda yanıt veremiyor. Lütfen biraz sonra tekrar deneyin.",true); }
    finally{ btn.disabled=false; }
  });
  function hasFormContent(){
    var title=document.getElementById("rfq_title"), desc=document.getElementById("rfq_desc");
    if((title && title.value.trim()) || (desc && desc.value.trim())) return true;
    return Array.prototype.slice.call(document.querySelectorAll("#items .item-row")).some(function(row){
      var name=row.querySelector(".i-name"), qty=row.querySelector(".i-qty");
      return !!((name && name.value.trim()) || (qty && qty.value.trim()));
    });
  }
  async function apply(data){
    var mode="replace";
    if(hasFormContent()){
      if(window.uiChoice){
        mode=await window.uiChoice("Formda zaten bilgi var. Yeni taslağı mevcut listeye eklemek mi, formu değiştirmek mi istersiniz?",{title:"Dolu form",actions:[{value:"add",label:"Listeye Ekle"},{value:"replace",label:"Değiştir",primary:true},{value:"cancel",label:"Vazgeç"}]});
      } else {
        mode=confirm("Formdaki bilgiler yeni taslakla değiştirilsin mi?")?"replace":"cancel";
      }
    }
    if(!mode || mode==="cancel"){ status("Mevcut formunuz korundu."); return; }
    var adding=mode==="add";
    var title=document.getElementById("rfq_title");
    if(title && data.title_suggestion && (!adding || !title.value.trim())) title.value=data.title_suggestion;
    if(data.category_suggestion && !(adding && document.getElementById("rfq_category") && document.getElementById("rfq_category").value)){
      var sel=document.getElementById("rfq_category");
      if(sel){
        var opts=Array.prototype.slice.call(sel.options);
        var match=opts.find(function(o){return (o.textContent||"").trim()===String(data.category_suggestion).trim() || o.value===data.category_suggestion;});
        if(match) sel.value=match.value;
      }
    }
    if(data.deadline_suggestion_iso){
      var dl=document.getElementById("rfq_deadline");
      var dtValue=window.TMTime?TMTime.toInputDateTime(data.deadline_suggestion_iso):"";
      if(dl && dtValue && (!adding || !dl.value)) dl.value=dtValue;
    }
    if(Array.isArray(data.items)){
      var wrap=document.getElementById("items");
      if(wrap){
        if(!adding) wrap.innerHTML="";
        if(!data.items.length && !adding && typeof addItemRow==="function") addItemRow();
        data.items.forEach(function(it){
          if(typeof addItemRow==="function") addItemRow();
          var rows=document.querySelectorAll("#items .item-row");
          var row=rows[rows.length-1]; if(!row) return;
          var nameEl=row.querySelector(".i-name"), qtyEl=row.querySelector(".i-qty"), unitEl=row.querySelector(".i-unit");
          if(nameEl) nameEl.value=it.product_name||"";
          if(qtyEl) qtyEl.value=(it.quantity==null?"":String(it.quantity));
          if(unitEl) unitEl.value=it.unit||"adet";
          if((it.confidence && it.confidence!=="high") || it.quantity==null) row.classList.add("tm-check");
          row.title=it.source_excerpt||"";
          if(window.TMAiSetRowNote) window.TMAiSetRowNote(row,it.unparsed_note||"");
        });
      }
    }
    var msgs=(data.warnings||[]).slice();
    if(data.remaining_daily_quota!==undefined && data.remaining_daily_quota!==null) msgs.push("Bugün kalan AI hakkınız: "+data.remaining_daily_quota+".");
    status(msgs.join(" ") || "Taslak forma dolduruldu. Lütfen rakamları kontrol edip onaylayın.");
    try{
      fetch("/api/kobi/events",{method:"POST",headers:{"Content-Type":"application/json",...(tok?{"Authorization":"Bearer "+tok}:{})},body:JSON.stringify({event_name:"ai_draft_applied",meta:{source:"rfq_ai",item_count:(data.items||[]).length}})}).catch(function(){});
    }catch(e){}
    if(title && !adding){ try{ title.scrollIntoView({behavior:"smooth",block:"center"}); title.focus(); }catch(e){} }
  }
})();
</script>"""

SUPPLIER_AI_JS = r"""<script id="tm-v025-supplier-ai">
(function(){
  "use strict";
  var card=document.getElementById("ai-quote-card");
  if(!card) return;
  var token=location.pathname.split("/").pop();
  var btn=document.getElementById("ai-quote-btn");
  var txt=document.getElementById("ai-quote-text");
  var file=document.getElementById("ai-quote-image");
  var statusEl=document.getElementById("ai-quote-status");
  function status(msg, error){
    if(!statusEl) return;
    statusEl.textContent=msg||"";
    statusEl.className="tm-ai-status"+(error?" tm-ai-error":"");
  }
  var audioApi=window.TMAiAudio?window.TMAiAudio.create("ai-quote",status):null;
  fetch("/api/ai/status",{cache:"no-store"}).then(function(r){return r.json();}).then(function(d){
    if(d && d.ai_enabled){ card.hidden=false; } else { card.hidden=true; }
  }).catch(function(){ card.hidden=true; });
  btn.addEventListener("click", async function(){
    var text=(txt.value||"").trim();
    var f=file.files && file.files[0] ? file.files[0] : null;
    var af=audioApi?audioApi.getFile():null;
    if(audioApi && audioApi.isRecording()){ status("Kayıt sürüyor, önce kaydı durdurun.",true); return; }
    if(!text && !f && !af){ status("Lütfen kısa bir açıklama yazın, fotoğraf seçin veya ses kaydı ekleyin.",true); return; }
    var fd=new FormData();
    if(text) fd.append("raw_text",text);
    if(f) fd.append("image",f);
    if(af) fd.append("audio",af,af.name||"ses-kaydi.webm");
    btn.disabled=true; status("Taslak hazırlanıyor...");
    var failStatus=0;
    try{
      var res=await fetch("/api/public/magic/"+encodeURIComponent(token)+"/ai-draft-quote",{method:"POST",body:fd});
      var raw=await res.text(); var data={}; try{data=JSON.parse(raw);}catch(e){data={detail:raw};}
      failStatus=res.status;
      if(!res.ok){ var msg=Array.isArray(data.detail)?data.detail.map(function(x){return x.msg||"";}).join("; "):(data.detail||"İstek tamamlanamadı"); throw new Error(msg); }
      await apply(data);
    }catch(err){ status(window.TMAiFriendlyError?window.TMAiFriendlyError(err,failStatus):"Yapay zekâ şu anda yanıt veremiyor. Lütfen biraz sonra tekrar deneyin.",true); }
    finally{ btn.disabled=false; }
  });
  function hasQuoteFormContent(){
    var rows=Array.prototype.slice.call(document.querySelectorAll("#item-rows .item-row"));
    if(rows.some(function(row){
      var inp=row.querySelector(".price-input"), un=row.querySelector(".unavailable-input");
      return !!((inp && inp.value.trim()!=="") || (un && un.checked));
    })) return true;
    var ids=["payment_type","delivery_days","shipping_type","notes"];
    return ids.some(function(id){ var el=document.getElementById(id); return !!(el && el.value && String(el.value).trim()!==""); });
  }
  async function apply(data){
    var mode="replace";
    if(hasQuoteFormContent()){
      if(window.uiChoice){
        mode=await window.uiChoice("Formda zaten bilgi var. Yeni taslaktaki bilgileri boş alanlara eklemek mi, formu değiştirmek mi istersiniz?",{title:"Dolu form",actions:[{value:"add",label:"Listeye Ekle"},{value:"replace",label:"Değiştir",primary:true},{value:"cancel",label:"Vazgeç"}]});
      } else {
        mode=confirm("Formdaki bilgiler yeni taslakla değiştirilsin mi?")?"replace":"cancel";
      }
    }
    if(!mode || mode==="cancel"){ status("Mevcut formunuz korundu."); return; }
    var adding=mode==="add";
    (data.items||[]).forEach(function(it){
      var row=document.querySelector('#item-rows .item-row[data-item-id="'+it.rfq_item_id+'"]');
      if(!row) return;
      var inp=row.querySelector(".price-input");
      var un=row.querySelector(".unavailable-input");
      var alreadyFilled=!!((inp && inp.value.trim()!=="") || (un && un.checked));
      if(adding && alreadyFilled){
        if(window.TMAiSetRowNote) window.TMAiSetRowNote(row,it.unparsed_note||"");
        return;
      }
      if(un){
        un.checked=!!it.is_unavailable;
        un.dispatchEvent(new Event("change",{bubbles:true}));
      }
      if(it.is_unavailable){
        if(inp){ inp.value=""; inp.disabled=true; inp.required=false; }
        row.classList.remove("tm-check");
      } else if(inp){
        inp.disabled=false; inp.required=true;
        if(it.unit_price!==null && it.unit_price!==undefined){ inp.value=String(it.unit_price); inp.dispatchEvent(new Event("input",{bubbles:true})); }
        else { row.classList.add("tm-check"); }
        if(it.confidence && it.confidence!=="high") row.classList.add("tm-check");
      }
      row.title=it.matched_excerpt||"";
      if(window.TMAiSetRowNote) window.TMAiSetRowNote(row,it.unparsed_note||"");
    });
    var paySel=document.getElementById("payment_type");
    if(!adding || !paySel || !paySel.value){
      if(window.TM026ApplyPaymentDraft){ window.TM026ApplyPaymentDraft(data); }
      else if(data.payment_terms_days!==null && data.payment_terms_days!==undefined){ var p=document.getElementById("payment_terms_days"); if(p) p.value=data.payment_terms_days; }
    }
    if(data.delivery_days!==null && data.delivery_days!==undefined){ var d=document.getElementById("delivery_days"); if(d && (!adding || !d.value)) d.value=data.delivery_days; }
    if(typeof data.shipping_included==="boolean"){
      var st=document.getElementById("shipping_type");
      if(st && (!adding || !st.value)){
        st.value=data.shipping_included?"included":"buyer_pickup";
        st.dispatchEvent(new Event("change",{bubbles:true}));
      }
    }
    if(data.notes_suggestion){ var n=document.getElementById("notes"); if(n && !n.value) n.value=data.notes_suggestion; }
    var msgs=(data.warnings||[]).slice();
    if(data.unmatched_lines && data.unmatched_lines.length) msgs.push("Eşleşmeyen satırlar: "+data.unmatched_lines.join(" | "));
    if(data.remaining_daily_quota!==undefined && data.remaining_daily_quota!==null) msgs.push("Bugün kalan AI hakkınız: "+data.remaining_daily_quota+".");
    status(msgs.join(" ") || "Taslak forma dolduruldu. Lütfen fiyatları kontrol edip teklifi gönderin.");
  }
})();
</script>"""


def _insert_before_last_body(html: str, block: str) -> str:
    idx = html.rfind("</body>")
    return html if idx == -1 else html[:idx] + block + "\n" + html[idx:]


def apply_kobi_ai(html: str) -> str:
    if "tm-v025-ai" not in html:
        html = html.replace("</head>", AI_CSS + "\n</head>", 1)
    if 'id="ai-rfq-card"' not in html:
        html = html.replace('<form id="rfq-form">', '<form id="rfq-form">\n' + AI_RFQ_HTML, 1)
    if "tm-v0253-audio" not in html:
        html = _insert_before_last_body(html, AI_AUDIO_JS)
    if "tm-v025-kobi-ai" not in html:
        html = _insert_before_last_body(html, KOBI_AI_JS)
    return html


def apply_supplier_ai(html: str) -> str:
    if "tm-v025-ai" not in html:
        html = html.replace("</head>", AI_CSS + "\n</head>", 1)
    if 'id="ai-quote-card"' not in html:
        html = html.replace('<form id="quote-form">', AI_QUOTE_HTML + '\n<form id="quote-form">', 1)
    if "tm-v0253-audio" not in html:
        html = _insert_before_last_body(html, AI_AUDIO_JS)
    if "tm-v025-supplier-ai" not in html:
        html = _insert_before_last_body(html, SUPPLIER_AI_JS)
    return html
