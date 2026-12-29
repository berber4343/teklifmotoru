"""TeklifMotoru v0.25.0 — çift taraflı AI form kartları ve istemci kodu.

AI_ENABLED=false iken kartlar gizli kalır ve manuel akış değişmez.
"""

AI_CSS = r"""<style id="tm-v025-ai">
.tm-ai-card{border:1px solid #BFDBFE;background:linear-gradient(180deg,#EFF6FF 0%,#FFFFFF 100%);border-radius:12px;padding:15px;margin:0 0 14px;}
.tm-ai-card[hidden]{display:none !important;}
.tm-ai-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-weight:800;color:var(--tm-primary);margin-bottom:4px;}
.tm-ai-badge{font-size:10px;font-weight:800;background:var(--tm-primary);color:#fff;border-radius:999px;padding:2px 8px;}
.tm-ai-card p{margin:0 0 9px;color:var(--tm-text-muted);font-size:12px;}
.tm-ai-card textarea{min-height:78px;font-size:14px;margin:0 0 8px;}
.tm-ai-row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}
.tm-ai-row input[type=file]{max-width:100%;font-size:12px;background:#fff;}
.tm-ai-status{font-size:12px;margin-top:8px;color:var(--tm-text-muted);line-height:1.45;}
.tm-ai-status.tm-ai-error{color:#991B1B;}
.tm-ai-note{font-size:11px;color:var(--tm-text-subtle);margin:6px 0 0;}
</style>"""

AI_RFQ_HTML = r"""<div class="tm-ai-card" id="ai-rfq-card" hidden>
  <div class="tm-ai-head">✨ AI ile 5 Saniyede Doldur <span class="tm-ai-badge">Yeni</span></div>
  <p>WhatsApp listenizi buraya yapıştırın veya listeyi fotoğrafla gönderin; ürünleri ve miktarları form satırlarına taslak olarak dolduralım.</p>
  <textarea id="ai-rfq-text" maxlength="4000" placeholder="WhatsApp listenizi buraya yapıştırın..."></textarea>
  <div class="tm-ai-row">
    <input type="file" id="ai-rfq-image" accept="image/jpeg,image/png,image/webp"/>
    <button type="button" id="ai-rfq-btn" class="tm-btn tm-btn-primary">Taslak Oluştur</button>
  </div>
  <div id="ai-rfq-status" class="tm-ai-status" role="status"></div>
  <p class="tm-ai-note">Gönderdiğiniz metin/fotoğraf yalnızca formu doldurmak için işlenir, saklanmaz; onaylamadan önce rakamları kontrol edin.</p>
</div>"""

AI_QUOTE_HTML = r"""<div class="tm-ai-card" id="ai-quote-card" hidden>
  <div class="tm-ai-head">✨ Teklifinizi Yazın veya Fotoğrafını Atın — Form Otomatik Dolsun</div>
  <p>Fiyat listenizi kısa bir yazıyla veya fotoğrafla iletin; kalem fiyatları, vade ve teslim alanları taslak olarak dolsun.</p>
  <textarea id="ai-quote-text" maxlength="4000" placeholder="Örn: domates 42 TL, un çuval 780 TL, vade 30 gün, teslim 2 gün"></textarea>
  <div class="tm-ai-row">
    <input type="file" id="ai-quote-image" accept="image/jpeg,image/png,image/webp"/>
    <button type="button" id="ai-quote-btn" class="tm-btn tm-btn-primary">Taslak Oluştur</button>
  </div>
  <div id="ai-quote-status" class="tm-ai-status" role="status"></div>
  <p class="tm-ai-note">Gönderdiğiniz metin/fotoğraf yalnızca formu doldurmak için işlenir, saklanmaz; onaylamadan önce rakamları kontrol edin.</p>
</div>"""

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
  fetch("/api/ai/status",{cache:"no-store"}).then(function(r){return r.json();}).then(function(d){
    if(d && d.ai_enabled){ card.hidden=false; } else { card.hidden=true; }
  }).catch(function(){ card.hidden=true; });
  btn.addEventListener("click", async function(){
    var text=(txt.value||"").trim();
    var f=file.files && file.files[0] ? file.files[0] : null;
    if(!text && !f){ status("Lütfen kısa bir metin yazın veya bir fotoğraf seçin.",true); return; }
    var fd=new FormData();
    if(text) fd.append("raw_text",text);
    if(f) fd.append("image",f);
    btn.disabled=true; status("Taslak hazırlanıyor...");
    try{
      var tok=localStorage.getItem("token")||"";
      var res=await fetch("/api/ai/draft-rfq",{method:"POST",headers:tok?{"Authorization":"Bearer "+tok}:{},body:fd});
      var raw=await res.text(); var data={}; try{data=JSON.parse(raw);}catch(e){data={detail:raw};}
      if(!res.ok){ var msg=Array.isArray(data.detail)?data.detail.map(function(x){return x.msg||"";}).join("; "):(data.detail||"AI isteği başarısız"); throw new Error(msg); }
      apply(data);
    }catch(err){ status(err.message||"AI isteği başarısız",true); }
    finally{ btn.disabled=false; }
  });
  function apply(data){
    var title=document.getElementById("rfq_title");
    if(title && data.title_suggestion) title.value=data.title_suggestion;
    if(data.category_suggestion){
      var sel=document.getElementById("rfq_category");
      if(sel){
        var opts=Array.prototype.slice.call(sel.options);
        var match=opts.find(function(o){return (o.textContent||"").trim()===String(data.category_suggestion).trim() || o.value===data.category_suggestion;});
        if(match) sel.value=match.value;
      }
    }
    if(data.deadline_suggestion_iso){
      var dl=document.getElementById("rfq_deadline");
      var dt=new Date(data.deadline_suggestion_iso);
      if(dl && !isNaN(dt.getTime())){
        var pad=function(n){return String(n).padStart(2,"0");};
        dl.value=dt.getFullYear()+"-"+pad(dt.getMonth()+1)+"-"+pad(dt.getDate())+"T"+pad(dt.getHours())+":"+pad(dt.getMinutes());
      }
    }
    if(Array.isArray(data.items)){
      var wrap=document.getElementById("items");
      if(wrap){
        wrap.innerHTML="";
        if(!data.items.length && typeof addItemRow==="function") addItemRow();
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
        });
      }
    }
    var msgs=(data.warnings||[]).slice();
    if(data.remaining_daily_quota!==undefined && data.remaining_daily_quota!==null) msgs.push("Bugün kalan AI hakkınız: "+data.remaining_daily_quota+".");
    status(msgs.join(" ") || "Taslak forma dolduruldu. Lütfen rakamları kontrol edip onaylayın.");
    try{
      fetch("/api/kobi/events",{method:"POST",headers:{"Content-Type":"application/json",...(tok?{"Authorization":"Bearer "+tok}:{})},body:JSON.stringify({event_name:"ai_draft_applied",meta:{source:"rfq_ai",item_count:(data.items||[]).length}})}).catch(function(){});
    }catch(e){}
    if(title){ try{ title.scrollIntoView({behavior:"smooth",block:"center"}); title.focus(); }catch(e){} }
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
  fetch("/api/ai/status",{cache:"no-store"}).then(function(r){return r.json();}).then(function(d){
    if(d && d.ai_enabled){ card.hidden=false; } else { card.hidden=true; }
  }).catch(function(){ card.hidden=true; });
  btn.addEventListener("click", async function(){
    var text=(txt.value||"").trim();
    var f=file.files && file.files[0] ? file.files[0] : null;
    if(!text && !f){ status("Lütfen kısa bir açıklama yazın veya fiyat listenizin fotoğrafını seçin.",true); return; }
    var fd=new FormData();
    if(text) fd.append("raw_text",text);
    if(f) fd.append("image",f);
    btn.disabled=true; status("Taslak hazırlanıyor...");
    try{
      var res=await fetch("/api/public/magic/"+encodeURIComponent(token)+"/ai-draft-quote",{method:"POST",body:fd});
      var raw=await res.text(); var data={}; try{data=JSON.parse(raw);}catch(e){data={detail:raw};}
      if(!res.ok){ var msg=Array.isArray(data.detail)?data.detail.map(function(x){return x.msg||"";}).join("; "):(data.detail||"AI isteği başarısız"); throw new Error(msg); }
      apply(data);
    }catch(err){ status(err.message||"AI isteği başarısız",true); }
    finally{ btn.disabled=false; }
  });
  function apply(data){
    (data.items||[]).forEach(function(it){
      var row=document.querySelector('#item-rows .item-row[data-item-id="'+it.rfq_item_id+'"]');
      if(!row) return;
      var inp=row.querySelector(".price-input");
      if(inp){
        if(it.unit_price!==null && it.unit_price!==undefined){ inp.value=String(it.unit_price); inp.dispatchEvent(new Event("input",{bubbles:true})); }
        else { row.classList.add("tm-check"); }
      }
      if(it.confidence && it.confidence!=="high") row.classList.add("tm-check");
      row.title=it.matched_excerpt||"";
    });
    if(data.payment_terms_days!==null && data.payment_terms_days!==undefined){ var p=document.getElementById("payment_terms_days"); if(p) p.value=data.payment_terms_days; }
    if(data.delivery_days!==null && data.delivery_days!==undefined){ var d=document.getElementById("delivery_days"); if(d) d.value=data.delivery_days; }
    if(typeof data.shipping_included==="boolean"){ var s=document.getElementById("shipping_included"); if(s) s.checked=data.shipping_included; }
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
    if "tm-v025-kobi-ai" not in html:
        html = _insert_before_last_body(html, KOBI_AI_JS)
    return html


def apply_supplier_ai(html: str) -> str:
    if "tm-v025-ai" not in html:
        html = html.replace("</head>", AI_CSS + "\n</head>", 1)
    if 'id="ai-quote-card"' not in html:
        html = html.replace('<div class="card" id="form-view" hidden>', '<div class="card" id="form-view" hidden>\n' + AI_QUOTE_HTML, 1)
    if "tm-v025-supplier-ai" not in html:
        html = _insert_before_last_body(html, SUPPLIER_AI_JS)
    return html
