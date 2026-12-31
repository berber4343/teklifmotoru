"""TeklifOfisi v0.25.1 — final UI/UX cila + P0 ürün kazanımları katmanı.

Bu modül yalnızca HTML/CSS/JS katmanıdır; iş mantığı main.py içindedir.
v0.25 AI kartlarını korur ve v0.24 kabuğunu bozmadan genişletir.
"""
from __future__ import annotations

import re

BRAND_SVG = (
    '<svg class="tm-brand-icon" width="32" height="32" viewBox="0 0 32 32" '
    'aria-hidden="true" focusable="false"><rect width="32" height="32" rx="9" '
    'fill="#FFFFFF"/><path d="M8 16.5l5 5L24 10.5" fill="none" stroke="#1E3A8A" '
    'stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)
BRAND_HTML = ('<a class="brand tm-brand" href="/" aria-label="TeklifOfisi ana sayfa">'
              + BRAND_SVG + '<span class="tm-brand-word">TeklifOfisi</span></a>')

SHARED_FOOTER = (
    '<footer class="tm-shared-footer">'
    '<span>&copy; 2026 TeklifOfisi</span>'
    '<span><a href="/hesapla">Vade Hesaplayıcı</a> &middot; '
    '<a href="/kobi">KOBİ Girişi</a> &middot; '
    '<a href="/tedarikci">Tedarikçi Girişi</a></span>'
    '<span><a href="/kvkk">KVKK</a> &middot; <a href="/gizlilik">Gizlilik</a> '
    '&middot; <a href="/kullanim-sartlari">Kullanım Şartları</a></span>'
    '</footer>'
)

PUBLIC_CSS = r"""<style id="tm-public-polish">
.tm-brand{display:inline-flex;align-items:center;gap:10px;text-decoration:none;font-weight:800;letter-spacing:-.01em;}
.tm-brand:hover{text-decoration:none;}
.tm-brand-icon{width:32px;height:32px;flex:0 0 32px;display:block;}
.tm-brand-word{line-height:1.1;}
.tm-public-nav{display:flex;align-items:center;gap:16px;flex-wrap:wrap;font-size:14px;font-weight:600;}
.topbar .tm-public-nav a{color:#DBEAFE;text-decoration:none;}
.topbar .tm-public-nav a:hover{text-decoration:underline;color:#fff;}
body.tm-app-ready .tm-public-nav{display:none !important;}
.btn-link{display:block;width:auto;margin:10px auto 0;padding:8px 10px;background:transparent !important;
  color:var(--tm-text-muted,#64748B) !important;border:0 !important;box-shadow:none !important;
  font-size:13px !important;font-weight:600 !important;text-decoration:underline;cursor:pointer;min-height:0 !important;}
.btn-link:hover{color:var(--tm-primary,#1E3A8A) !important;transform:none !important;}
.tm-shared-footer{text-align:center;color:#64748B;font-size:12px;margin-top:28px;padding:14px 12px;
  display:flex;justify-content:center;gap:8px 18px;flex-wrap:wrap;line-height:1.6;}
.tm-shared-footer a{color:#64748B;text-decoration:none;}
.tm-shared-footer a:hover{text-decoration:underline;}
.tm-status-card{border:1px solid var(--tm-border,#E2E8F0);border-radius:14px;padding:18px;margin:14px 0;background:#fff;}
.tm-status-card.pending{border-color:#BFDBFE;background:#EFF6FF;}
.tm-status-card.winner{border-color:#A7F3D0;background:#ECFDF5;}
.tm-status-card.closed{border-color:#E2E8F0;background:#F8FAFC;}
.tm-status-icon{width:40px;height:40px;border-radius:999px;display:grid;place-items:center;margin-bottom:8px;font-weight:900;}
.tm-status-card.pending .tm-status-icon{background:#DBEAFE;color:#1E3A8A;}
.tm-status-card.winner .tm-status-icon{background:#D1FAE5;color:#065F46;}
.tm-status-card.closed .tm-status-icon{background:#E2E8F0;color:#475569;}
.tm-status-card h2{margin:4px 0 8px;}
.tm-status-meta{display:grid;gap:6px;margin:10px 0 0;}
.tm-status-row{display:flex;justify-content:space-between;gap:12px;font-size:14px;border-bottom:1px dashed #E2E8F0;padding:4px 0;}
.tm-status-row span:first-child{color:#64748B;}
.tm-status-row strong{font-variant-numeric:tabular-nums;text-align:right;}
.tm-status-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px;}
.tm-status-note{font-size:12px;color:#64748B;margin:10px 0 0;line-height:1.5;}
/* Landing gerçek ürün önizleme vitrini */
.tm-hero-preview{display:grid;grid-template-columns:1.15fr .85fr;gap:22px;align-items:center;max-width:1080px;margin:8px auto 34px;padding:22px;border:1px solid #E2E8F0;border-radius:18px;background:#FFFFFF;color:#0F172A;box-shadow:0 10px 28px rgba(15,23,42,.07);}
.tm-preview-kicker{display:inline-block;font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:.08em;color:#1E3A8A;margin-bottom:6px;}
.tm-preview-copy h2{font-size:22px;line-height:1.25;margin:0 0 8px;color:#0F172A;}
.tm-preview-copy p{font-size:14px;line-height:1.6;color:#475569;margin:0 0 14px;}
.tm-preview-actions{display:flex;gap:10px;flex-wrap:wrap;}
.tm-hero-preview .cta.primary{background:#1E3A8A;color:#fff;}
.tm-hero-preview .cta.secondary{background:#fff;color:#1E3A8A;border:1px solid #CBD5E1;}
.cta #tm-hesapla-cta{margin-left:auto !important;margin-right:auto !important;}
.tm-preview-card{background:#F8FAFC;color:#0F172A;border-radius:14px;padding:16px;box-shadow:0 18px 44px rgba(2,6,23,.28);}
.tm-preview-badges{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;}
.tm-preview-badges span{font-size:11px;font-weight:800;border-radius:999px;padding:3px 9px;background:#E0F2FE;color:#075985;}
.tm-preview-badges span+span{background:#DCFCE7;color:#166534;}
.tm-preview-rows{display:grid;gap:8px;margin-bottom:12px;}
.tm-preview-rows>div{display:flex;justify-content:space-between;gap:12px;align-items:center;font-size:13px;padding:8px 10px;border:1px solid #E2E8F0;border-radius:9px;background:#fff;}
.tm-preview-rows span{color:#475569;}
.tm-preview-rows strong{font-variant-numeric:tabular-nums;white-space:nowrap;}
.tm-preview-result{border-radius:11px;background:#ECFDF5;border:1px solid #A7F3D0;padding:12px;display:grid;gap:2px;}
.tm-preview-result small{font-size:11px;color:#047857;font-weight:700;text-transform:uppercase;letter-spacing:.03em;}
.tm-preview-result strong{font-size:26px;color:#065F46;font-variant-numeric:tabular-nums;}
.tm-preview-result span{font-size:12px;color:#166534;font-weight:700;}
@media (max-width:860px){.tm-hero-preview{grid-template-columns:1fr;padding:16px;margin:8px auto 24px;}}
#auth-view h1{margin:0 0 6px;font-size:26px;text-align:center;line-height:1.2;}
@media (max-width:640px){.tm-public-nav{gap:10px;font-size:13px;}}
.tm-pay-chips{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 10px;}
.tm-pay-chip{padding:6px 10px;border:1px solid #cbd5e1;border-radius:999px;background:#fff;color:#334155;font-size:12px;font-weight:700;box-shadow:none;cursor:pointer;min-height:32px;}
.tm-pay-chip.active{background:#1E3A8A;color:#fff;border-color:#1E3A8A;}
.tm-ship-note{display:block;color:#166534;font-weight:700;font-size:12px;margin-top:4px;}
[hidden]{display:none !important;}
</style>"""

PAYMENT_HELPER_JS = r"""<script id="tm-payment-helper">
(function(){
  "use strict";
  if(window.TMPayment) return;
  function parseNumber(value){
    var s=String(value==null?"":value).replace(/\s/g,"");
    if(!s) throw new Error("Tutar veya yüzde boş olamaz.");
    if(s.indexOf(",")>=0 && s.indexOf(".")>=0) s=s.replace(/\./g,"").replace(",",".");
    else if(s.indexOf(",")>=0) s=s.replace(",",".");
    var n=Number(s); if(!isFinite(n)) throw new Error("Sayısal değer okunamadı: "+value);
    return n;
  }
  function parseScheduleText(text){
    var lines=String(text||"").replace(/\r/g,"").split("\n").map(function(x){return x.trim();}).filter(Boolean);
    if(lines.length<2) throw new Error("Parçalı ödeme için en az iki satır girin.");
    var rows=[]; var mode=null;
    lines.forEach(function(line, idx){
      var parts=line.split("|").map(function(x){return x.trim();});
      if(parts.length>2) throw new Error("Satır "+(idx+1)+": gün | tutar veya gün | % biçiminde girin.");
      if(!/^\d+$/.test(parts[0])) throw new Error("Satır "+(idx+1)+": gün tam sayı olmalıdır.");
      var d=parseInt(parts[0],10);
      if(d<0 || d>365) throw new Error("Satır "+(idx+1)+": gün 0-365 arasında olmalıdır.");
      if(parts.length===1){
        if(mode && mode!=="days") throw new Error("Tüm satırlarda tutar/yüzde girin veya yalnızca gün yazın.");
        mode="days"; rows.push({days:d}); return;
      }
      var val=parts[1]; if(!val) throw new Error("Satır "+(idx+1)+": tutar veya yüzde girin.");
      var isPct=val.charAt(0)==="%" || val.charAt(val.length-1)==="%";
      var n=parseNumber(val.replace(/%/g,""));
      if(isPct){
        if(mode && mode!=="percent") throw new Error("Tutar ve yüzde aynı planda karıştırılamaz.");
        mode="percent"; rows.push({days:d, percent:String(n)});
      } else {
        if(mode && mode!=="amount") throw new Error("Tutar ve yüzde aynı planda karıştırılamaz.");
        mode="amount"; rows.push({days:d, amount_try:String(n)});
      }
    });
    return rows;
  }
  function formatSchedule(schedule){
    if(!Array.isArray(schedule)) return "";
    return schedule.map(function(row){
      var d=row && row.days!=null ? String(row.days) : "";
      if(row && row.amount_try!=null && row.amount_try!=="") return d+" | "+row.amount_try;
      if(row && row.percent!=null && row.percent!=="") return d+" | %"+row.percent;
      return d;
    }).join("\n");
  }
  function syncPayment(typeId, daysWrapId, daysId, scheduleWrapId){
    var typeEl=document.getElementById(typeId);
    var type=typeEl?typeEl.value:"single_term";
    var dw=document.getElementById(daysWrapId); if(dw) dw.hidden=(type!=="single_term");
    var de=document.getElementById(daysId); if(de) de.disabled=(type!=="single_term");
    var sw=document.getElementById(scheduleWrapId); if(sw) sw.hidden=(type!=="installment");
  }
  function readPayment(typeId, daysId, scheduleId){
    var typeEl=document.getElementById(typeId);
    var type=typeEl?typeEl.value:"single_term";
    if(!type || (type!=="cash" && type!=="single_term" && type!=="installment")) throw new Error("Ödeme şeklini seçin.");
    if(type==="cash") return {payment_type:"cash", payment_terms_days:0, payment_schedule:null};
    if(type==="single_term"){
      var de=document.getElementById(daysId);
      var days=parseInt(de?de.value:"",10);
      if(!isFinite(days) || days<0 || days>365) throw new Error("Vade 0-365 gün arasında tam sayı olmalıdır.");
      return {payment_type:"single_term", payment_terms_days:days, payment_schedule:null};
    }
    var se=document.getElementById(scheduleId);
    return {payment_type:"installment", payment_terms_days:null,
      payment_schedule:parseScheduleText(se?se.value:"")};
  }
  function splitHint(scheduleId){
    var el=document.getElementById(scheduleId); if(!el) return "";
    var lines=String(el.value||"").replace(/\r/g,"").split("\n").map(function(x){return x.trim();}).filter(Boolean);
    if(lines.length>=2 && lines.every(function(l){return l.indexOf("|")<0;})) return "Eşit bölündü (kuruş farkı son parçaya eklenir).";
    return "";
  }
  function bindScheduleHint(scheduleId, noteId){
    var el=document.getElementById(scheduleId); if(!el) return;
    function upd(){ var n=document.getElementById(noteId); if(n) n.textContent=splitHint(scheduleId); }
    el.addEventListener("input",upd); upd();
  }
  function applyDraft(typeId, daysWrapId, daysId, scheduleWrapId, scheduleId, draft){
    var typeEl=document.getElementById(typeId);
    var daysEl=document.getElementById(daysId);
    var schedEl=document.getElementById(scheduleId);
    var type=draft && draft.payment_type ? String(draft.payment_type) : null;
    if(!type){
      if(draft && Array.isArray(draft.payment_schedule) && draft.payment_schedule.length>=2) type="installment";
      else if(draft && draft.payment_terms_days===0) type="cash";
      else type="single_term";
    }
    if(typeEl) typeEl.value=type;
    if(daysEl && draft && draft.payment_terms_days!==null && draft.payment_terms_days!==undefined) daysEl.value=String(draft.payment_terms_days);
    if(schedEl && draft && draft.payment_schedule) schedEl.value=formatSchedule(draft.payment_schedule);
    syncPayment(typeId, daysWrapId, daysId, scheduleWrapId);
    bindScheduleHint(scheduleId, scheduleId+"-note");
  }
  window.TMPayment={parseNumber:parseNumber, parseScheduleText:parseScheduleText,
    formatSchedule:formatSchedule, syncPayment:syncPayment, readPayment:readPayment,
    splitHint:splitHint, bindScheduleHint:bindScheduleHint, applyDraft:applyDraft};
})();
</script>"""

KOBI_V2_CSS = r"""<style id="tm-v0251-kobi">
/* TeklifOfisi v0.25.1 — KOBİ panel cila katmanı */
body.tm-v024 [hidden]{display:none !important;}
body.tm-v024.tm-app-ready #rfq-new-card[hidden]{display:none !important;}
body.tm-v024.tm-app-ready #tm-new-rfq-btn[hidden]{display:none !important;}
#rfq-new-card .tm-form-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:6px;}
#rfq-new-card .tm-form-head h2{margin:0 0 4px;}
.tm-form-sub{color:var(--tm-text-muted);font-size:13px;margin:0 0 10px;}
.tm-hesapla-band{border:1px solid #BFDBFE;background:#EFF6FF;color:#1E3A8A;border-radius:10px;padding:10px 12px;font-size:13px;font-weight:600;margin:0 0 12px;line-height:1.45;}
.tm-hesapla-band[hidden]{display:none !important;}
#app-view .tm-btn{box-shadow:none !important;}
body.tm-v024.tm-app-ready #app-view button:not(.tab):not(.tm-filter-chip):not(.tm-segment):not(.tm-btn-wa):not([data-tm-filled="1"]):not(#rfq-form button[type=submit]):not(#supplier-form button[type=submit]){
  background:#FFFFFF !important;color:var(--tm-text) !important;border:1px solid var(--tm-border) !important;
  box-shadow:none !important;transform:none !important;
}
body.tm-v024.tm-app-ready #app-view button:not(.tab):not(.tm-filter-chip):not(.tm-segment):not(.tm-btn-wa):not([data-tm-filled="1"]):not(#rfq-form button[type=submit]):not(#supplier-form button[type=submit]):hover{
  background:var(--tm-bg) !important;border-color:#CBD5E1 !important;
}
body.tm-v024.tm-app-ready #app-view button[data-tm-filled="1"],
body.tm-v024.tm-app-ready #app-view #rfq-form button[type=submit],
body.tm-v024.tm-app-ready #app-view #supplier-form button[type=submit]{
  background:var(--tm-primary) !important;color:#fff !important;border:0 !important;box-shadow:none !important;
}
body.tm-v024.tm-app-ready #app-view button[data-tm-filled="1"]:hover,
body.tm-v024.tm-app-ready #app-view #rfq-form button[type=submit]:hover,
body.tm-v024.tm-app-ready #app-view #supplier-form button[type=submit]:hover{background:var(--tm-primary-hover) !important;}
body.tm-v024.tm-app-ready #app-view button.tm-btn-wa{background:var(--tm-whatsapp) !important;color:#fff !important;border:0 !important;}
body.tm-v024.tm-app-ready #app-view button.tm-btn-wa:hover{background:var(--tm-whatsapp-hover) !important;}
body.tm-v024.tm-app-ready #app-view .tm-btn-primary{background:#FFFFFF !important;color:var(--tm-text) !important;border:1px solid var(--tm-border) !important;}
/* Silme ikonları: nötr gri, hover'da kırmızı */
.tm-del{background:transparent !important;color:var(--tm-text-muted) !important;border:1px solid transparent !important;box-shadow:none !important;padding:6px 9px !important;min-height:34px !important;line-height:1;}
.tm-del:hover{background:var(--tm-danger-bg) !important;color:var(--tm-danger) !important;border-color:#FECACA !important;}
/* Talep listesi */
.tm-v024 #rfq-list-card h2{font-size:18px;}
.tm-v024 #rfq-list .row.tm-rfq-row{align-items:flex-start;gap:18px;}
.tm-rfq-title-line{display:flex;gap:8px;align-items:center;flex-wrap:wrap;}
.tm-rfq-id{font-size:11px;color:var(--tm-text-muted);font-variant-numeric:tabular-nums;white-space:nowrap;}
.tm-rfq-right{min-width:132px;}
.tm-rfq-right .tm-rfq-status{margin-bottom:2px;}
.tm-rfq-status.open{background:var(--tm-primary-soft);color:var(--tm-primary);}
.tm-rfq-status.expired{background:var(--tm-warn-bg);color:#92400E;}
.tm-rfq-status.closed{background:#F1F5F9;color:#475569;}
.tm-rfq-right .tm-btn{margin-top:2px;}
/* Onboarding boş durum */
.tm-v024 .tm-empty-onboarding .tm-btn{background:#FFFFFF !important;color:var(--tm-text) !important;border:1px solid var(--tm-border) !important;}
/* Tedarikçi tablosu */
.tm-sup-table{display:grid;gap:0;border:1px solid var(--tm-border);border-radius:12px;overflow:hidden;background:var(--tm-surface);}
.tm-sup-row{display:grid;grid-template-columns:minmax(180px,1.8fr) minmax(140px,1.2fr) minmax(220px,1.6fr) minmax(170px,1fr);gap:0;border-bottom:1px solid var(--tm-border);align-items:center;}
.tm-sup-row:last-child{border-bottom:0;}
.tm-sup-cell{padding:11px 12px;font-size:13px;min-width:0;word-break:normal;overflow-wrap:break-word;white-space:normal;}
.tm-sup-head{background:#F1F5F9;font-weight:700;color:var(--tm-text-muted);font-size:12px;}
.tm-sup-head .tm-sup-cell:last-child{text-align:right;}
.tm-sup-cell strong{font-weight:700;color:var(--tm-text);}
.tm-sup-actions{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end;}
.tm-sup-table .tm-del{padding:6px 8px !important;}
.tm-sup-dir{display:inline-block;font-size:10px;font-weight:700;border:1px solid var(--tm-border);border-radius:999px;padding:1px 7px;color:var(--tm-text-muted);margin-left:6px;vertical-align:middle;}
/* Davet edilen tedarikçiler */
.tm-invitations-card{border:1px solid var(--tm-border);border-radius:12px;background:var(--tm-surface);padding:12px;margin:10px 0 14px;}
.tm-invitations-card h4{margin:0 0 8px;font-size:14px;}
.tm-quick-invite-card{border:1px solid #BFDBFE;background:#EFF6FF;border-radius:12px;padding:11px 12px;margin:0 0 12px;}
.tm-quick-invite-title{font-size:13px;font-weight:800;color:var(--tm-primary);margin:0 0 8px;}
.tm-quick-invite-fields{display:flex;gap:8px;align-items:flex-end;flex-wrap:wrap;}
.tm-quick-invite-fields label{display:flex;flex-direction:column;gap:4px;font-size:11px;font-weight:700;color:#334155;margin:0;min-width:180px;flex:1 1 210px;}
.tm-quick-invite-fields input{width:100%;font-size:13px;padding:8px 10px;margin:0;background:#fff;border:1px solid #CBD5E1;border-radius:8px;color:var(--tm-text);}
.tm-quick-invite-fields button{flex:0 0 auto;white-space:nowrap;min-height:38px;padding:8px 13px;}
.tm-quick-invite-result{display:flex;gap:8px;align-items:center;flex-wrap:wrap;border:1px solid var(--tm-border);background:#fff;border-radius:9px;padding:8px 10px;margin:9px 0 0;font-size:12px;}
.tm-quick-invite-result[hidden]{display:none !important;}
.tm-quick-invite-result .tm-quick-msg{flex:1 1 auto;min-width:140px;overflow-wrap:anywhere;}
.tm-quick-invite-result.tm-quick-error{border-color:#FECACA;background:#FEF2F2;color:#991B1B;}
.tm-quick-invite-result button{padding:6px 9px;min-height:34px;font-size:12px;}
.tm-settings-iphone{font-size:12px !important;color:var(--tm-text-muted);margin:8px 0 0 !important;line-height:1.45;}
.tm-inv-table{display:grid;border:1px solid var(--tm-border);border-radius:10px;overflow:hidden;}
.tm-inv-row{display:grid;grid-template-columns:minmax(150px,1.2fr) minmax(100px,.8fr) minmax(150px,1fr) minmax(360px,2.3fr);align-items:center;border-bottom:1px solid var(--tm-border);}
.tm-inv-row:last-child{border-bottom:0;}
.tm-inv-head{background:#F1F5F9;font-size:11px;font-weight:700;color:var(--tm-text-muted);}
.tm-inv-cell{padding:9px 10px;font-size:12px;min-width:0;overflow-wrap:anywhere;}
.tm-inv-actions{display:flex;gap:6px;flex-wrap:wrap;align-items:center;justify-content:flex-start;}
.tm-inv-actions .tm-btn{padding:6px 8px;min-height:34px;font-size:12px;white-space:nowrap;}
.tm-inv-status{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;background:#F1F5F9;color:#475569;}
.tm-inv-status.quoted{background:var(--tm-primary-soft);color:var(--tm-primary);}
.tm-inv-status.won{background:var(--tm-success-bg);color:#166534;}
.tm-inv-status.lost,.tm-inv-status.rejected{background:#F1F5F9;color:#475569;}
.tm-inv-status.expired{background:var(--tm-warn-bg);color:#92400E;}
.tm-inv-status.pending{background:#F1F5F9;color:#475569;}
.tm-reminder-note{font-size:11px;color:var(--tm-text-muted);margin-top:3px;display:block;}
.tm-manual-badge{display:inline-block;font-size:10px;font-weight:700;border:1px solid var(--tm-border);background:#F8FAFC;color:#475569;border-radius:999px;padding:1px 7px;margin-left:6px;vertical-align:middle;white-space:nowrap;}
.tm-supplier-cell{display:inline-flex;align-items:center;gap:4px;flex-wrap:wrap;}
.tm-sup-section-title{margin:14px 0 6px;font-size:14px;color:var(--tm-primary);}
.tm-sup-section-title:first-child{margin-top:2px;}
/* Yapıştırma kutusu */
.tm-paste-box{border:1px solid #BFDBFE;background:#EFF6FF;border-radius:12px;padding:13px;margin:10px 0 12px;}
.tm-paste-box[hidden]{display:none !important;}
.tm-paste-box h4{margin:0 0 6px;font-size:14px;color:var(--tm-primary);}
.tm-paste-box p{margin:0 0 8px;font-size:12px;color:var(--tm-text-muted);line-height:1.45;}
.tm-paste-box textarea{width:100%;min-height:110px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px;background:#fff;margin:0 0 8px;}
.tm-paste-preview{margin-top:10px;}
.tm-paste-table{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;font-size:12px;}
.tm-paste-table th,.tm-paste-table td{border-bottom:1px solid var(--tm-border);padding:7px 9px;text-align:left;vertical-align:top;}
.tm-paste-table th{background:#F1F5F9;font-weight:700;color:var(--tm-text-muted);}
.tm-paste-table tr.tm-review td{background:#FFFBEB;}
.tm-paste-review{color:#92400E;font-size:11px;font-weight:700;}
.tm-paste-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;align-items:center;}
/* Manuel teklif modalı */
.tm-modal-overlay{position:fixed;inset:0;z-index:4000;background:rgba(15,23,42,.55);display:flex;align-items:flex-start;justify-content:center;padding:22px 12px;overflow-y:auto;}
.tm-modal{width:min(760px,100%);background:#fff;border-radius:16px;box-shadow:0 24px 70px rgba(15,23,42,.35);padding:18px;margin:auto;}
.tm-modal-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:8px;}
.tm-modal-head h3{margin:0;font-size:18px;}
.tm-modal-close{background:#fff !important;border:1px solid var(--tm-border) !important;color:var(--tm-text-muted) !important;min-height:34px !important;padding:6px 10px !important;font-size:18px !important;line-height:1;}
.tm-modal p.tm-modal-note{font-size:12px;color:var(--tm-text-muted);margin:0 0 12px;line-height:1.45;}
.tm-modal .tm-grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px;}
.tm-modal label{font-size:12px;font-weight:700;color:#334155;display:block;margin-bottom:9px;}
.tm-modal input,.tm-modal select,.tm-modal textarea{width:100%;margin-top:4px;font-size:14px;padding:9px 10px;border:1px solid #CBD5E1;border-radius:8px;background:#fff;color:var(--tm-text);}
.tm-modal .tm-check{display:flex;align-items:center;gap:8px;font-weight:600;}
.tm-modal .tm-check input{width:auto;margin:0;}
.tm-modal .tm-manual-items{border:1px solid var(--tm-border);border-radius:10px;padding:10px;margin:4px 0 12px;background:var(--tm-bg);}
.tm-modal .tm-manual-item{display:grid;grid-template-columns:1fr 150px;gap:10px;align-items:end;padding:5px 0;}
.tm-modal .tm-manual-item label{margin:0;}
.tm-modal .tm-modal-actions{display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap;margin-top:10px;}
.tm-modal .tm-grid2 > label{margin-bottom:4px;}
/* Ayarlar */
.tm-settings-card h3{margin:0 0 8px;font-size:16px;}
.tm-settings-card p{font-size:13px;color:var(--tm-text-muted);line-height:1.5;}
.tm-settings-row{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-bottom:1px dashed var(--tm-border);font-size:13px;}
.tm-settings-row:last-child{border-bottom:0;}
.tm-settings-row span:first-child{color:var(--tm-text-muted);}
.tm-settings-rate{display:flex;gap:8px;align-items:end;flex-wrap:wrap;margin-top:10px;}
.tm-settings-rate label{margin:0;font-size:12px;font-weight:700;color:#334155;display:flex;flex-direction:column;gap:12px;}
.tm-settings-rate input{width:110px;margin-top:0;}
.tm-card-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:8px;}
.tm-card-head h2{margin:0;}
.tm-settings-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;}
#settings-view #account-card{box-shadow:none;border:0;padding:0;margin:0;background:transparent;}
#settings-view #account-card summary{font-size:13px;color:var(--tm-text-muted);}
/* v0.26.0 manşet kazanç vitrini */
.tm-savings-hero{background:linear-gradient(135deg,#EFF6FF 0%,#FFFFFF 70%);border:1px solid #BFDBFE;border-radius:14px;padding:16px;margin:0 0 16px;box-shadow:0 2px 8px rgba(30,58,138,.05);}
.tm-savings-top{display:flex;justify-content:space-between;gap:10px;align-items:flex-start;flex-wrap:wrap;margin-bottom:10px;}
.tm-savings-title{margin:0;font-size:19px;line-height:1.3;color:#0F172A;max-width:760px;}
.tm-savings-periods{display:flex;gap:4px;flex-wrap:wrap;background:#fff;border:1px solid #E2E8F0;border-radius:10px;padding:3px;}
.tm-savings-period{padding:6px 10px !important;min-height:34px !important;font-size:12px !important;border:0 !important;border-radius:8px !important;background:transparent !important;color:#475569 !important;box-shadow:none !important;font-weight:700;}
.tm-savings-period.active{background:#1E3A8A !important;color:#fff !important;}
.tm-savings-breakdown{display:flex;gap:8px 18px;flex-wrap:wrap;font-size:12px;color:#475569;}
.tm-savings-breakdown strong{color:#0F172A;font-variant-numeric:tabular-nums;}
.tm-savings-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;align-items:center;}
.tm-savings-actions button{min-height:36px;padding:7px 11px;font-size:12px;}
.tm-savings-note{font-size:11px;color:#92400E;background:#FFFBEB;border:1px solid #FDE68A;border-radius:8px;padding:6px 8px;margin-top:8px;line-height:1.45;}
.tm-savings-note[hidden]{display:none !important;}
@media (max-width:640px){.tm-savings-hero{padding:13px;}.tm-savings-title{font-size:16px;}.tm-savings-top{flex-direction:column;}.tm-savings-periods{width:100%;}.tm-savings-period{flex:1 1 auto;}}
/* Küçük ekran */
@media (max-width:1023px){
  .tm-sup-row{grid-template-columns:1fr;gap:0;}
  .tm-sup-head{display:none;}
  .tm-sup-cell{padding:6px 11px;}
  .tm-sup-row{padding:7px 0;}
  .tm-inv-row{grid-template-columns:1fr;}
  .tm-inv-head{display:none;}
  .tm-inv-cell{padding:6px 10px;}
  .tm-inv-row{padding:6px 0;}
  .tm-modal .tm-grid2{grid-template-columns:1fr;}
  .tm-modal .tm-manual-item{grid-template-columns:1fr;}
}
</style>"""

KOBI_V2_JS = r"""<script id="tm-v0251-script">
(function(){
  "use strict";
  if (window.__TMV0251_READY) return;
  window.__TMV0251_READY = true;
  var RATE_KEY = "tmCashRate";
  var BRIDGE_KEY = "tm_hesapla_bridge";
  var state = { currentRfqId: null, pasteUsed: false, fromHesapla: false, ready: false, busy: false,
    savingsPeriod: "month", savingsSeq: 0, savingsData: null };
  var ICONS = {
    overview: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    rfqs: '<path d="M8 6h13M8 12h13M8 18h13"/><path d="M3 6h.01M3 12h.01M3 18h.01"/>',
    suppliers: '<path d="M3 7h11v9H3zM14 10h4l3 3v3h-7z"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
    calc: '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h8M8 11h.01M12 11h.01M16 11h.01M8 15h.01M12 15h.01M16 15h.01"/>',
    settings: '<path d="M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06A1.65 1.65 0 0 0 15 19.4a1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.6 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.6a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    wa: '<path d="M21 11.5a8.5 8.5 0 0 1-12.4 7.6L3 21l1.9-5.6A8.5 8.5 0 1 1 21 11.5z"/><path d="M9 9.5c.4 2.6 2 4.2 4.6 4.6l1.1-1.1 1.8.6-.3 1.4c-3.4.6-6.6-2.6-7.2-6l1.4-.3.6 1.8-1.1 1.1"/>',
    trash: '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    clipboard: '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1M9 10h6M9 14h6"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    download: '<path d="M12 3v12M7 10l5 5 5-5M4 21h16"/>',
    shield: '<path d="M12 3 4 6v6c0 5 4 8 8 9 4-1 8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>',
    arrowLeft: '<path d="M19 12H5M12 19l-7-7 7-7"/>',
    link: '<path d="M10 13a5 5 0 0 0 7.1 0l2.1-2.1a5 5 0 0 0-7.1-7.1L11 5"/><path d="M14 11a5 5 0 0 0-7.1 0L4.8 13.1a5 5 0 0 0 7.1 7.1L13 19"/>'
  };
  function q(sel, root){ return (root || document).querySelector(sel); }
  function qa(sel, root){ return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function mk(tag, cls, text){ var n=document.createElement(tag); if(cls) n.className=cls; if(text!==undefined) n.textContent=text; return n; }
  function ico(name){ var p=ICONS[name]||""; return '<svg class="tm-ico" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+p+'</svg>'; }
  function iconBtn(cls, name, text, onClick){
    var b=document.createElement("button"); b.type="button"; b.className=cls;
    b.innerHTML = ico(name) + '<span></span>';
    b.querySelector("span").textContent = text;
    if(onClick) b.addEventListener("click", onClick);
    return b;
  }

  function ensureQuickInviteCard(id){
    var sec=document.getElementById("invite-section"); if(!sec) return;
    var old=document.getElementById("tm-quick-invite-card"); if(old) old.remove();
    var card=mk("div","tm-quick-invite-card"); card.id="tm-quick-invite-card";
    card.appendChild(mk("div","tm-quick-invite-title","Rehber Dışı Tedarikçiye Hızlı Link Üret"));
    var fields=mk("div","tm-quick-invite-fields");
    var nameLabel=mk("label","","Tedarikçi / Firma Adı *");
    var nameInput=document.createElement("input");
    nameInput.type="text"; nameInput.id="tm-quick-name"; nameInput.maxLength=120;
    nameInput.placeholder="Örn. Ege Ambalaj Ltd"; nameInput.required=true;
    nameLabel.appendChild(nameInput); fields.appendChild(nameLabel);
    var phoneLabel=mk("label","","WhatsApp Telefonu (opsiyonel)");
    var phoneInput=document.createElement("input");
    phoneInput.type="tel"; phoneInput.id="tm-quick-phone"; phoneInput.maxLength=50;
    phoneInput.placeholder="05xx xxx xx xx"; phoneInput.inputMode="tel";
    phoneLabel.appendChild(phoneInput); fields.appendChild(phoneLabel);
    var submit=iconBtn("tm-btn tm-btn-outline","link","Link Üret",null);
    submit.id="tm-quick-submit"; submit.type="button"; submit.setAttribute("data-tm-filled","1");
    fields.appendChild(submit); card.appendChild(fields);
    var result=mk("div","tm-quick-invite-result"); result.id="tm-quick-result"; result.hidden=true;
    card.appendChild(result);
    var inv=document.getElementById("tm-invitations-card");
    if(inv && inv.parentNode===sec) sec.insertBefore(card,inv); else sec.insertBefore(card,sec.firstChild);
    submit.addEventListener("click", async function(){
      var name=(nameInput.value||"").trim();
      var phone=(phoneInput.value||"").trim();
      result.hidden=false; result.className="tm-quick-invite-result"; result.innerHTML="";
      if(name.length<2){
        result.className="tm-quick-invite-result tm-quick-error";
        result.appendChild(mk("span","tm-quick-msg","Tedarikçi / Firma Adı en az 2 karakter olmalıdır."));
        return;
      }
      submit.disabled=true;
      var label=submit.querySelector("span"); if(label) label.textContent="Link Üretiliyor...";
      try{
        var res=await api("/rfqs/"+id+"/quick-invite",{method:"POST",body:JSON.stringify({supplier_name:name,phone:phone||null,email:null})});
        result.innerHTML="";
        var msg=mk("span","tm-quick-msg","Link hazır: "+(res.supplier_name||"")+(res.already_invited?" (mevcut davet)":"")+(res.created_new_supplier?" · yeni tedarikçi":""));
        result.appendChild(msg);
        var copy=iconBtn("tm-btn tm-btn-outline","copy","Linki Kopyala",async function(){
          await copyText(res.magic_url||""); toast("Link kopyalandı.");
        });
        result.appendChild(copy);
        if(res.whatsapp_share_url){
          var wa=iconBtn("tm-btn tm-btn-wa","wa","WhatsApp'tan Gönder",function(){
            window.open(res.whatsapp_share_url,"_blank","noopener");
          });
          result.appendChild(wa);
        }
        nameInput.value=""; phoneInput.value="";
        await loadInvitations(id);
      }catch(err){
        result.className="tm-quick-invite-result tm-quick-error"; result.innerHTML="";
        result.appendChild(mk("span","tm-quick-msg",err.message||"Hızlı link oluşturulamadı."));
      }finally{
        submit.disabled=false;
        var sp=submit.querySelector("span"); if(sp) sp.textContent="Link Üret";
      }
    });
    nameInput.addEventListener("keydown",function(ev){ if(ev.key==="Enter"){ ev.preventDefault(); submit.click(); } });
    phoneInput.addEventListener("keydown",function(ev){ if(ev.key==="Enter"){ ev.preventDefault(); submit.click(); } });
  }
  function toast(msg){ if(window.TMUI && TMUI.toast) TMUI.toast(msg); else alert(msg); }
  function pad2(n){ return String(n).padStart(2,"0"); }
  function parseDateUTC(v){
    if(!v) return null;
    var s=String(v);
    if(s.indexOf("T")>0 && !/[zZ]$|[+-]\d{2}:?\d{2}$/.test(s)) s+="Z";
    var d=new Date(s); return isNaN(d.getTime())?null:d;
  }
  function fmtDateTR(v){ /* GG.AA.YYYY · tek Europe/Istanbul yardımcısı */ return window.TMTime?TMTime.fmtDate(v):""; }
  function fmtDateTimeTR(v){ return window.TMTime?TMTime.fmtDateTime(v):""; }
  function fmtMoney(v){ var s=String(v==null?"0":v), neg=s.charAt(0)==="-"; if(neg) s=s.slice(1); var p=s.split("."); var w=(p[0]||"0").replace(/\B(?=(\d{3})+(?!\d))/g,"."); var f=((p[1]||"")+"00").slice(0,2); return (neg?"-":"")+w+","+f; }
  function fmtInt(v){ return (Number(v)||0).toLocaleString("tr-TR"); }
  function getStoredRate(){
    var raw=localStorage.getItem(RATE_KEY) || localStorage.getItem("tm_monthly_cost_pct") || "4";
    var v=parseFloat(raw); if(!isFinite(v)) v=4; return Math.min(10, Math.max(1, v));
  }
  function setStoredRate(v){
    var n=parseFloat(v); if(!isFinite(n)) return;
    n=Math.min(10, Math.max(1, n));
    try{ localStorage.setItem(RATE_KEY, String(n)); localStorage.setItem("tm_monthly_cost_pct", String(n)); }catch(e){}
  }
  function rateText(v){ return "%" + Number(v).toLocaleString("tr-TR",{minimumFractionDigits:0,maximumFractionDigits:1}); }
  function copyText(text){
    if(navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise(function(resolve){
      var ta=document.createElement("textarea"); ta.value=text; ta.style.position="fixed"; ta.style.opacity="0";
      document.body.appendChild(ta); ta.select();
      try{ document.execCommand("copy"); }catch(e){}
      ta.remove(); resolve();
    });
  }
  function savingsSigned(v){
    var n=parseFloat(v); if(!isFinite(n)) n=0;
    if(n>0) return "+"+fmtMoney(n);
    if(n<0) return "-"+fmtMoney(Math.abs(n));
    return "+0,00";
  }
  function updateSavingsPeriodButtons(){
    qa(".tm-savings-period").forEach(function(b){ b.classList.toggle("active",(b.dataset.tmPeriod||"")===state.savingsPeriod); });
  }
  function ensureSavingsCard(){
    var ov=document.getElementById("overview-view"); if(!ov) return null;
    var old=document.getElementById("tm-savings-hero"); if(old) return old;
    var card=mk("div","tm-savings-hero"); card.id="tm-savings-hero";
    var top=mk("div","tm-savings-top");
    var h=mk("h2","tm-savings-title","İlk alımınızı onaylayın, kazancınız burada biriksin");
    h.id="tm-savings-title"; top.appendChild(h);
    var periods=mk("div","tm-savings-periods"); periods.id="tm-savings-periods";
    [["month","Bu Ay"],["3m","Son 3 Ay"],["all","Tümü"]].forEach(function(pair){
      var b=mk("button","tm-segment tm-savings-period"+(state.savingsPeriod===pair[0]?" active":""),pair[1]);
      b.type="button"; b.dataset.tmPeriod=pair[0];
      b.addEventListener("click",function(){
        state.savingsPeriod=pair[0]; updateSavingsPeriodButtons(); loadSavingsSummary();
      });
      periods.appendChild(b);
    });
    top.appendChild(periods); card.appendChild(top);
    var br=mk("div","tm-savings-breakdown");
    var termWrap=mk("span","");
    termWrap.appendChild(document.createTextNode("Vade avantajı: "));
    var termVal=mk("strong","","+0,00 TL"); termVal.id="tm-savings-term";
    termWrap.appendChild(termVal); br.appendChild(termWrap);
    var vsWrap=mk("span","");
    vsWrap.appendChild(document.createTextNode("Alternatife göre net fark: "));
    var vsVal=mk("strong","","+0,00 TL"); vsVal.id="tm-savings-vs";
    vsWrap.appendChild(vsVal); br.appendChild(vsWrap);
    card.appendChild(br);
    var note=mk("div","tm-savings-note"); note.id="tm-savings-note"; note.hidden=true;
    card.appendChild(note);
    var actions=mk("div","tm-savings-actions");
    var copy=iconBtn("tm-btn tm-btn-outline","copy","Özeti Kopyala",async function(){
      var d=state.savingsData; if(!d) return;
      await copyText(d.share_text||""); toast("Kazanç özeti kopyalandı.");
    });
    copy.id="tm-savings-copy"; actions.appendChild(copy);
    var wa=iconBtn("tm-btn tm-btn-wa","wa","WhatsApp'ta Paylaş",function(){
      var d=state.savingsData;
      if(d && d.whatsapp_share_url) window.open(d.whatsapp_share_url,"_blank","noopener");
    });
    wa.id="tm-savings-share"; actions.appendChild(wa);
    card.appendChild(actions);
    var grid=q(".tm-kpi-grid",ov);
    if(grid && grid.parentNode) grid.parentNode.insertBefore(card,grid); else ov.appendChild(card);
    return card;
  }
  async function loadSavingsSummary(){
    var card=ensureSavingsCard(); if(!card) return;
    var seq=(state.savingsSeq||0)+1; state.savingsSeq=seq;
    updateSavingsPeriodButtons();
    var title=document.getElementById("tm-savings-title");
    if(title) title.textContent="Kazanç özeti yükleniyor...";
    var note=document.getElementById("tm-savings-note");
    if(note){ note.hidden=true; note.textContent=""; }
    try{
      var rate=getStoredRate().toFixed(2);
      var d=await api("/kobi/savings-summary?period="+encodeURIComponent(state.savingsPeriod)+"&monthly_cost_pct="+encodeURIComponent(rate));
      if(seq!==state.savingsSeq) return;
      state.savingsData=d;
      if(title){
        if(d.award_count===0) title.textContent="İlk alımınızı onaylayın, kazancınız burada biriksin";
        else if(parseFloat(d.net_advantage_try)>0) title.textContent="TeklifOfisi "+d.period_label+" size "+fmtMoney(d.net_advantage_try)+" TL kazandırdı";
        else title.textContent=d.period_label+" "+d.award_count+" alım onayladınız · Vade avantajı: +"+fmtMoney(d.term_advantage_try)+" TL";
      }
      var tv=document.getElementById("tm-savings-term");
      if(tv) tv.textContent="+"+fmtMoney(d.term_advantage_try)+" TL";
      var vv=document.getElementById("tm-savings-vs");
      if(vv) vv.textContent=savingsSigned(d.vs_runner_up_try)+" TL";
      if(note && Number(d.excluded_non_comparable_count)>0){
        note.hidden=false;
        note.textContent=d.excluded_non_comparable_count+" onaylı alım uygun teklif kriterlerini karşılamadığı için hesaba katılmadı.";
      }
    }catch(err){
      if(seq!==state.savingsSeq) return;
      if(title) title.textContent="Kazanç özeti yüklenemedi";
      if(note){ note.hidden=false; note.textContent=err.message||"Kazanç özeti alınamadı."; }
      toast(err.message||"Kazanç özeti alınamadı.");
    }
  }
  window.TMV026RefreshSavings = function(){
    var ov=document.getElementById("overview-view");
    if(ov && !ov.hidden) loadSavingsSummary();
  };
  function isExpired(r){ if(!r || !r.deadline) return false; var d=parseDateUTC(r.deadline); return !!d && d.getTime() < Date.now(); }
  /* Genel Bakış ile aynı kural: reddedilen teklif de gelmiş tekliftir. */
  function activeCount(r){ return r.quote_count||0; }
  function primaryStatus(r){
    if(r.status==="awarded") return {text:"Onaylandı", cls:"awarded"};
    if(isExpired(r)) return {text:"Süresi Doldu", cls:"expired"};
    if(r.status && r.status!=="open") return {text:"Kapalı", cls:"closed"};
    return {text:"Açık", cls:"open"};
  }
  function scrollTop(){ try{ window.scrollTo({top:0,behavior:"instant"}); }catch(e){ window.scrollTo(0,0); } }

  /* ---------- Shell ikonları ve mükerrer arama temizliği ---------- */
  function enhanceShell(){
    var side=document.getElementById("tm-sidebar");
    if(side){
      var brand=q(".tm-sidebar-brand", side);
      if(brand && !brand.dataset.tmBrand){
        var bsvg = '<svg class="tm-brand-icon" width="32" height="32" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="9" fill="#FFFFFF"/><path d="M8 16.5l5 5L24 10.5" fill="none" stroke="#1E3A8A" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        brand.innerHTML = bsvg + '<span>TeklifOfisi</span>';
        brand.dataset.tmBrand = "1";
      }
      qa("[data-tm-nav]", side).forEach(function(b){
        var ic=q(".tm-nav-ico", b);
        if(ic){ ic.innerHTML=ico(b.dataset.tmNav); ic.removeAttribute("aria-hidden"); }
      });
    }
    var bottom=document.getElementById("tm-bottom-nav");
    if(bottom){
      var map={overview:["overview","Genel Bakış"],rfqs:["rfqs","Talepler"],suppliers:["suppliers","Tedarikçiler"],settings:["settings","Ayarlar"]};
      qa("[data-tm-nav]", bottom).forEach(function(b){
        var m=map[b.dataset.tmNav];
        if(m && !b.dataset.tmIco){ b.innerHTML=ico(m[0])+'<span>'+m[1]+'</span>'; b.dataset.tmIco="1"; }
      });
    }
    var newBtn=document.getElementById("tm-new-rfq-btn");
    if(newBtn && !newBtn.dataset.tmIco){ newBtn.innerHTML=ico("plus")+'<span class="tm-new-long">Yeni Talep</span><span class="tm-new-short">Yeni</span>'; newBtn.dataset.tmIco="1"; }
    // K4: topbar aramasını kaldır; tek bağlamsal arama Taleplerim listesinde kalır.
    var gs=document.getElementById("tm-global-search");
    if(gs && gs.parentNode && gs.parentNode.classList.contains("tm-topbar-search")) gs.parentNode.remove();
    var cf=document.getElementById("rfq-category-filter"); if(cf && cf.closest("label")) cf.closest("label").hidden=true;
    var df=document.getElementById("rfq-date-filter"); if(df && df.closest("label")) df.closest("label").hidden=true;
    var sf=document.getElementById("rfq-status-filter");
    if(sf && sf.closest("label")) sf.closest("label").hidden=true;
    if(sf && !sf.querySelector('option[value="expired"]')){
      var opt=document.createElement("option"); opt.value="expired"; opt.textContent="Süresi Doldu"; sf.appendChild(opt);
    }
    buildChips();
    alignDirectoryButton();
  }
  function alignDirectoryButton(){
    var btn=document.getElementById("tm-open-directory");
    if(!btn || btn.dataset.tmAligned) return;
    var sv=document.getElementById("suppliers-view"); if(!sv) return;
    var target=null;
    qa("#suppliers-view > .card").forEach(function(c){
      var h2=c.querySelector("h2");
      if(h2 && /Tedarikçilerim ve Dizin/.test(h2.textContent||"")) target=c;
    });
    if(!target) return;
    var h2=target.querySelector("h2"); if(!h2 || !h2.parentNode) return;
    var head=mk("div","tm-card-head");
    h2.parentNode.insertBefore(head,h2);
    head.appendChild(h2); btn.style.margin="0"; head.appendChild(btn);
    btn.dataset.tmAligned="1";
  }
  function buildChips(){
    var chips=document.getElementById("tm-filter-chips"); if(!chips) return;
    var sel=document.getElementById("rfq-status-filter");
    var defs=[["","Tümü"],["open","Aktif"],["decision","Karar Bekleyen"],["expired","Süresi Doldu"],["awarded","Onaylanan"]];
    chips.innerHTML="";
    defs.forEach(function(pair){
      var b=mk("button","tm-filter-chip"+(pair[0]===""?" active":""),pair[1]); b.type="button"; b.dataset.tmFilter=pair[0];
      b.addEventListener("click",function(){ if(sel){ sel.value=pair[0]; } syncChips(); if(window.renderRfqList) window.renderRfqList(); });
      chips.appendChild(b);
    });
    syncChips();
  }
  function syncChips(){
    var sel=document.getElementById("rfq-status-filter"); var v=sel?sel.value:"";
    qa(".tm-filter-chip").forEach(function(c){ c.classList.toggle("active",(c.dataset.tmFilter||"")===v); });
  }

  /* ---------- Rotalar ---------- */
  function parseRoute(){
    var h=String(location.hash||"");
    if(!h || h==="#") return {view:"overview"};
    if(h.indexOf("#/")===0) h=h.slice(2);
    var parts=h.split("/");
    if(parts[0]==="rfqs"){
      if(parts[1]==="new") return {view:"rfqs", mode:"new"};
      if(parts[1]) return {view:"rfqs", mode:"detail", id:parseInt(parts[1],10)};
      return {view:"rfqs", mode:"list"};
    }
    if(parts[0]==="suppliers") return {view:"suppliers"};
    if(parts[0]==="settings") return {view:"settings"};
    if(parts[0]==="overview") return {view:"overview"};
    var legacy=h.match(/^rfq-(\d+)/);
    if(legacy) return {view:"rfqs", mode:"detail", id:parseInt(legacy[1],10), legacy:true};
    return {view:"overview"};
  }
  function setTopbarTitle(t){ var el=document.getElementById("tm-page-title"); if(el) el.textContent=t; }
  function showOnly(viewId){
    ["overview-view","rfqs-view","suppliers-view","directory-view","settings-view"].forEach(function(id){
      var n=document.getElementById(id); if(n) n.hidden = (id!==viewId);
    });
  }
  function ensureNewCard(){
    var listCard=document.getElementById("rfq-list-card");
    var formCard=document.getElementById("rfq-new-card");
    if(!formCard && listCard){
      // v0.24 HTML'de form kartı liste kartının hemen öncesindedir.
      formCard=listCard.previousElementSibling;
      if(formCard && formCard.querySelector && formCard.querySelector("#rfq-form")) formCard.id="rfq-new-card";
    }
    return formCard;
  }
  function setActiveNav(key){
    qa("#tm-sidebar [data-tm-nav], #tm-bottom-nav [data-tm-nav]").forEach(function(b){
      var k=b.dataset.tmNav; if(key==="directory") key="suppliers";
      b.classList.toggle("active", k===key);
    });
  }
  function go(view){
    if(view==="overview") location.hash="#/overview";
    else if(view==="rfqs") location.hash="#/rfqs";
    else if(view==="suppliers") location.hash="#/suppliers";
    else if(view==="settings") location.hash="#/settings";
    else if(view==="new") location.hash="#/rfqs/new";
    else if(view==="directory"){ if(window.TMV024Navigate) window.TMV024Navigate("directory"); setActiveNav("suppliers"); setTopbarTitle("Tedarikçi Dizini"); scrollTop(); }
  }
  window.TMV0251Go = go;
  window.TMV0251OpenRfq = function(id){ location.hash="#/rfqs/"+id; };
  function applyRoute(){
    var app=document.getElementById("app-view");
    if(!app || app.hidden) return;
    var route=parseRoute();
    var formCard=ensureNewCard();
    var listCard=document.getElementById("rfq-list-card");
    var detail=document.getElementById("rfq-detail");
    var newBtn=document.getElementById("tm-new-rfq-btn");
    if(newBtn) newBtn.hidden = (route.view==="rfqs" && route.mode==="new");
    buildChips();
    if(route.view==="overview"){
      showOnly("overview-view"); setTopbarTitle("Genel Bakış"); setActiveNav("overview");
      if(window.TMV024Navigate) window.TMV024Navigate("overview");
      var h2=q("#overview-view h2"); if(h2) h2.textContent="Özet";
      ensureSavingsCard();
      loadSavingsSummary();
    } else if(route.view==="rfqs"){
      showOnly("rfqs-view"); setActiveNav("rfqs");
      if(window.TMV024Navigate) window.TMV024Navigate("rfqs");
      if(route.mode==="new"){
        if(formCard){ formCard.hidden=false; }
        if(listCard) listCard.hidden=true;
        if(detail){ detail.hidden=true; detail.innerHTML=""; }
        setTopbarTitle("Yeni Talep");
        var fh=q("#rfq-new-card h2"); if(fh) fh.textContent="Talep Oluştur";
      } else if(route.mode==="detail" && route.id){
        if(formCard) formCard.hidden=true;
        if(listCard) listCard.hidden=true;
        if(detail) detail.hidden=false;
        setTopbarTitle("Talep Detayı");
        if(route.legacy && window.openKobiDeepLink){
          window.openKobiDeepLink("/kobi"+location.hash).then(function(){ state.currentRfqId=route.id; enhanceDetail(route.id); }).catch(function(){});
          try{ history.replaceState(null,"","#/rfqs/"+route.id); }catch(e){}
        } else if(window.TMV0251RenderRouteRfq){
          window.TMV0251RenderRouteRfq(route.id);
        }
      } else {
        if(formCard) formCard.hidden=true;
        if(listCard) listCard.hidden=false;
        if(detail){ detail.hidden=true; detail.innerHTML=""; }
        setTopbarTitle("Taleplerim");
        var lh=q("#rfq-list-card h2"); if(lh) lh.textContent="Aktif Liste";
        if(window.loadRfqs) window.loadRfqs().catch(function(){});
      }
    } else if(route.view==="suppliers"){
      showOnly("suppliers-view"); setTopbarTitle("Tedarikçilerim"); setActiveNav("suppliers");
      if(window.TMV024Navigate) window.TMV024Navigate("suppliers");
    } else if(route.view==="settings"){
      showOnly("settings-view"); setTopbarTitle("Hesap & Ayarlar"); setActiveNav("settings");
      if(window.TMV024Navigate) window.TMV024Navigate("settings");
      buildSettings();
    } else if(route.view==="directory"){
      showOnly("directory-view"); setTopbarTitle("Tedarikçi Dizini"); setActiveNav("suppliers");
      if(window.TMV024Navigate) window.TMV024Navigate("directory");
    }
    scrollTop();
  }
  window.TMV0251ApplyRoute = applyRoute;

  /* ---------- RFQ listesi (K3, K8, K9) ---------- */
  window.renderRfqList = function(){
    var list=document.getElementById("rfq-list"); if(!list) return;
    var rfqs=(typeof allRfqs!=="undefined" && allRfqs) ? allRfqs : [];
    var searchVal=(document.getElementById("rfq-search") || {}).value || "";
    var search=String(searchVal).toLowerCase().trim();
    var status=(document.getElementById("rfq-status-filter") || {}).value || "";
    var filtered=rfqs.filter(function(r){
      var hay=((r.title||"")+" "+(r.description||"")+" #rfq-"+r.id).toLowerCase();
      if(search && hay.indexOf(search)<0) return false;
      if(status==="awarded") return r.status==="awarded";
      if(status==="expired") return r.status==="open" && isExpired(r);
      if(status==="open") return r.status==="open" && !isExpired(r);
      if(status==="decision") return r.status==="open" && !isExpired(r) && activeCount(r)>0;
      return true;
    });
    list.innerHTML="";
    if(!rfqs.length){
      var box=mk("div","tm-empty-onboarding");
      box.appendChild(mk("h3","","İlk talebinizi 3 adımda oluşturun"));
      var steps=mk("div","tm-empty-steps");
      [["1. Listeni gir","Ürünleri, miktarları ve son teklif tarihini yaz."],["2. WhatsApp linki at","Tedarikçilerine özel bağlantıyı gönder."],["3. Vade dahil kıyasla","Gelen teklifleri vade düzeltmeli nakit maliyetiyle karşılaştır."]].forEach(function(pair){
        var st=mk("div","tm-empty-step"); st.appendChild(mk("strong","",pair[0])); st.appendChild(document.createTextNode(pair[1])); steps.appendChild(st);
      });
      box.appendChild(steps);
      var firstBtn=iconBtn("tm-btn tm-btn-outline", "plus", "İlk Talebini Oluştur", function(){ go("new"); });
      firstBtn.setAttribute("data-tm-filled","1"); box.appendChild(firstBtn);
      list.appendChild(box); return;
    }
    if(!filtered.length){ list.appendChild(mk("p","muted","Filtrelere uygun talep bulunamadı.")); return; }
    filtered.forEach(function(r){
      var active=activeCount(r);
      var invited=new Set((r.magic_links||[]).map(function(l){ return l.supplier_id; })).size;
      var pct=invited?Math.min(100,Math.round(active/invited*100)):0;
      var row=mk("div","row tm-rfq-row"); row.dataset.rfqId=r.id;
      var left=mk("div","");
      var titleLine=mk("div","tm-rfq-title-line");
      titleLine.appendChild(mk("strong","tm-rfq-title",r.title));
      titleLine.appendChild(mk("span","badge quoted",r.category_label||r.category||"Kategori"));
      left.appendChild(titleLine);
      var meta=mk("div","tm-rfq-meta");
      var idSpan=mk("span","tm-rfq-id","#RFQ-"+r.id+" · "+fmtDateTR(r.created_at));
      idSpan.title="Talep kimliği · Oluşturulma tarihi (GG.AA.YYYY)";
      meta.appendChild(idSpan);
      meta.appendChild(mk("span","","·"));
      meta.appendChild(mk("span","",(r.items?r.items.length:0)+" kalem"));
      meta.appendChild(mk("span","","·"));
      meta.appendChild(mk("span","",active+" teklif"));
      if(r.unread_messages) meta.appendChild(mk("span","badge pending",r.unread_messages+" yeni mesaj"));
      if(r.rejected_quote_count) meta.appendChild(mk("span","badge lost",r.rejected_quote_count+" reddedildi"));
      left.appendChild(meta);
      var prog=mk("div","tm-rfq-progress");
      var track=mk("div","tm-rfq-progress-track"); var bar=mk("div","tm-rfq-progress-bar"); bar.style.width=pct+"%"; track.appendChild(bar);
      prog.appendChild(track); prog.appendChild(mk("div","tm-rfq-progress-text",active+"/"+invited+" teklif geldi"));
      left.appendChild(prog); row.appendChild(left);
      var right=mk("div","tm-rfq-right");
      var st=primaryStatus(r); right.appendChild(mk("span","tm-rfq-status "+st.cls, st.text));
      var deadlineText="";
      if(r.deadline){
        var t=parseDateUTC(r.deadline);
        if(t && !isExpired(r)){
          var dl=Math.ceil((t.getTime()-Date.now())/86400000);
          deadlineText=dl<=0?"Bugün son gün":dl+" gün kaldı";
        }
      }
      if(deadlineText) right.appendChild(mk("span","tm-rfq-deadline",deadlineText));
      var inspect=iconBtn("tm-btn tm-btn-outline","eye","İncele",function(){ window.TMV0251OpenRfq(r.id); });
      inspect.setAttribute("aria-label","Talebin detayını aç: "+r.title);
      right.appendChild(inspect);
      row.appendChild(right); list.appendChild(row);
    });
  };

  /* ---------- Tedarikçi tablosu + arşivleme (K8, K11) ---------- */
  window.renderSupplierList = function(){
    var list=document.getElementById("supplier-list"); if(!list) return;
    var rows=(typeof allSuppliers!=="undefined" && allSuppliers) ? allSuppliers : [];
    var qv=String(((document.getElementById("supplier-search")||{}).value)||"").toLowerCase().trim();
    var cats=typeof CATEGORIES!=="undefined" ? CATEGORIES : [];
    function catLabels(s){ return String(s.categories||"").split(",").filter(Boolean).map(function(c){ var x=cats.find(function(y){return y.key===c;}); return x?x.label:c; }).join(", ") || "Kategori belirtilmedi"; }
    rows=rows.filter(function(s){
      if(!qv) return true;
      return ((s.name||"")+" "+(s.email||"")+" "+(s.phone||"")+" "+(s.city||"")+" "+(s.categories||"")+" "+(s.about||"")).toLowerCase().indexOf(qv)>=0;
    });
    list.innerHTML="";
    if(!rows.length){ list.appendChild(mk("p","muted",qv?"Aramanıza uygun tedarikçi yok.":"Henüz tedarikçi eklemediniz.")); return; }
    function makeTable(items){
      var table=mk("div","tm-sup-table");
      var hd=mk("div","tm-sup-row tm-sup-head");
      ["Firma","Kategori","İletişim","Aksiyonlar"].forEach(function(t){ hd.appendChild(mk("div","tm-sup-cell",t)); });
      table.appendChild(hd);
      items.forEach(function(s){
        var row=mk("div","tm-sup-row");
        var c1=mk("div","tm-sup-cell"); c1.appendChild(mk("strong","",s.name||""));
        if(s.directory) c1.appendChild(mk("span","tm-sup-dir","Dizin"));
        row.appendChild(c1);
        row.appendChild(mk("div","tm-sup-cell",catLabels(s)));
        var contact=[s.phone,s.email].filter(Boolean).join(" · ");
        if(!contact) contact=s.directory?"İletişim onaylı alıma kadar gizli":"—";
        row.appendChild(mk("div","tm-sup-cell",contact));
        var c4=mk("div","tm-sup-cell tm-sup-actions");
        if(!s.directory){
          var del=iconBtn("tm-del","trash","",async function(){
            var ok=false;
            try{ if(typeof uiConfirm==="function") ok=await uiConfirm('"'+s.name+'" tedarikçisi arşivlensin mi? Geçmiş talepler korunur.',{title:"Tedarikçiyi arşivle",confirmText:"Arşivle"}); else ok=confirm('"'+s.name+'" arşivlensin mi?'); }catch(e){ ok=false; }
            if(!ok) return;
            try{ await api("/suppliers/"+s.id,{method:"DELETE"}); toast("Tedarikçi arşivlendi."); if(window.loadSuppliers) await window.loadSuppliers(); }catch(err){ toast(err.message||"Arşivlenemedi"); }
          });
          del.setAttribute("aria-label", (s.name||"Tedarikçi")+" firmasını arşivle");
          del.title="Arşivle";
          c4.appendChild(del);
        } else if(window.TMV026OpenDirectoryInvite){
          var inv=iconBtn("tm-btn tm-btn-outline","link","Talebe Davet Et",function(){ window.TMV026OpenDirectoryInvite(s); });
          c4.appendChild(inv);
        } else { c4.appendChild(mk("span","muted","Dizin kaydı")); }
        row.appendChild(c4); table.appendChild(row);
      });
      return table;
    }
    var own=rows.filter(function(s){ return !s.directory; });
    var directory=rows.filter(function(s){ return !!s.directory; });
    list.appendChild(mk("h3","tm-sup-section-title","Tedarikçilerim"));
    if(own.length) list.appendChild(makeTable(own));
    else list.appendChild(mk("p","muted",qv?"Aramanıza uygun kendi tedarikçiniz yok.":"Henüz kendi tedarikçinizi eklemediniz."));
    list.appendChild(mk("h3","tm-sup-section-title","Dizin"));
    if(directory.length) list.appendChild(makeTable(directory));
    else list.appendChild(mk("p","muted",qv?"Aramanıza uygun dizin tedarikçisi yok.":"Dizin kaydı yok."));
  };

  /* ---------- Ayarlar (K11) ---------- */
  function buildSettings(){
    var sv=document.getElementById("settings-view"); if(!sv) return;
    var account=document.getElementById("account-card");
    var sme={}; try{ sme=JSON.parse(localStorage.getItem("sme")||"{}"); }catch(e){}
    sv.innerHTML="";
    var firm=mk("div","card tm-settings-card");
    firm.appendChild(mk("h3","","Firma Özeti"));
    var r1=mk("div","tm-settings-row"); r1.appendChild(mk("span","","Firma")); r1.appendChild(mk("strong","",sme.company_name||"-")); firm.appendChild(r1);
    var r2=mk("div","tm-settings-row"); r2.appendChild(mk("span","","Giriş e-postası")); r2.appendChild(mk("strong","",sme.email||"-")); firm.appendChild(r2);
    var rateWrap=mk("div","tm-settings-rate");
    var rl=mk("label","","Varsayılan aylık finansman oranı (%)"); rl.setAttribute("for","tm-default-rate");
    var ri=mk("input"); ri.type="number"; ri.id="tm-default-rate"; ri.min="1"; ri.max="10"; ri.step="0.1"; ri.value=String(getStoredRate());
    rl.appendChild(ri); rateWrap.appendChild(rl);
    var saveRate=iconBtn("tm-btn tm-btn-outline","check","Oranı Kaydet",function(){
      var v=parseFloat(ri.value); if(!isFinite(v) || v<1 || v>10){ toast("Oran %1 ile %10 arasında olmalıdır."); return; }
      setStoredRate(v);
      var sl=document.getElementById("tmv023-rate-slider"); if(sl) sl.value=String(v);
      if(window.TMV026RefreshSavings) window.TMV026RefreshSavings();
      toast("Varsayılan oran %"+String(v).replace(".",",")+" olarak kaydedildi.");
    });
    rateWrap.appendChild(saveRate); firm.appendChild(rateWrap);
    var rnote=mk("p","","Vade hesaplayıcı ve nakit maliyeti karşılaştırmalarında bu oran kullanılır. Örnek: %4.");
    firm.appendChild(rnote); sv.appendChild(firm);

    var pw=mk("div","card tm-settings-card"); pw.appendChild(mk("h3","","Şifre Değiştirme"));
    if(account){
      var sum=q("summary", account); if(sum) sum.textContent="Şifre Değiştirme Formu";
      account.hidden=false; account.style.display=""; pw.appendChild(account);
    } else { pw.appendChild(mk("p","muted","Şifre değiştirme formu yüklenemedi.")); }
    sv.appendChild(pw);

    var prefs=mk("div","card tm-settings-card"); prefs.appendChild(mk("h3","","Uygulama Tercihleri"));
    prefs.appendChild(mk("p","","TeklifOfisi'ni telefonda ana ekrana ekleyerek uygulama gibi tam ekran kullanabilirsiniz."));
    var actions=mk("div","tm-settings-actions");
    var install=iconBtn("tm-btn tm-btn-outline","download","Uygulamayı Yükle",function(){
      if(window.TMShowInstall){ window.TMShowInstall(); }
      else { alert("Tarayıcı menüsünden 'Uygulamayı yükle' veya 'Ana ekrana ekle' seçeneğini kullanabilirsiniz."); }
    });
    actions.appendChild(install);
    var logoutBtn=iconBtn("tm-btn tm-btn-outline","arrowLeft","Çıkış Yap",function(){ if(typeof logout==="function") logout(); });
    logoutBtn.id="tm-settings-logout"; actions.appendChild(logoutBtn);
    prefs.appendChild(actions);
    prefs.appendChild(mk("p","tm-settings-iphone","iPhone (Safari): Alt çubuktaki Paylaş simgesi → Ana Ekrana Ekle."));
    prefs.appendChild(mk("p","","Çıkış yaptığınızda bu cihazdaki oturumunuz kapanır."));
    sv.appendChild(prefs);
  }

  /* ---------- RFQ detayını zenginleştir (K6, C1, C2) ---------- */
  function statusLabel(s){
    var map={pending:"Bekliyor",quoted:"Teklif Geldi",won:"Kazandı",lost:"Sonuçlandı",rejected:"Reddedildi",expired:"Süresi Doldu"};
    return map[s]||s;
  }
  async function loadInvitations(id){
    var sec=document.getElementById("invite-section"); if(!sec) return;
    var seq=(state.invSeq||0)+1; state.invSeq=seq;
    var box=document.getElementById("tm-invitations-card");
    if(!box){ box=mk("div","tm-invitations-card"); box.id="tm-invitations-card"; sec.insertBefore(box, sec.firstChild); }
    box.innerHTML="";
    try{
      var data=await api("/rfqs/"+id+"/invitations");
      if(seq!==state.invSeq) return;
      box=document.getElementById("tm-invitations-card"); if(!box) return;
      box.innerHTML="";
      box.appendChild(mk("h4","","Davet Edilen Tedarikçiler"));
      var note=mk("p","muted","Bu talebe özel link gönderdiğiniz tüm tedarikçiler. Teklif vermeyenlere WhatsApp'tan hatırlatma gönderebilir veya adına teklif girebilirsiniz.");
      note.style.fontSize="12px"; box.appendChild(note);
      var rows=(data && data.invitations) || [];
      if(!rows.length){ box.appendChild(mk("p","muted","Henüz davet edilmiş tedarikçi yok.")); return; }
      var table=mk("div","tm-inv-table");
      var hd=mk("div","tm-inv-row tm-inv-head");
      ["Tedarikçi","Durum","Son Hatırlatma","Aksiyonlar"].forEach(function(t){ hd.appendChild(mk("div","tm-inv-cell",t)); });
      table.appendChild(hd);
      rows.forEach(function(l){
        var row=mk("div","tm-inv-row");
        var c1=mk("div","tm-inv-cell"); c1.appendChild(mk("strong","",l.supplier_name||"Tedarikçi"));
        if(l.supplier_phone) c1.appendChild(mk("div","muted",l.supplier_phone));
        row.appendChild(c1);
        var c2=mk("div","tm-inv-cell"); c2.appendChild(mk("span","tm-inv-status "+l.status,statusLabel(l.status))); row.appendChild(c2);
        var c3=mk("div","tm-inv-cell");
        if(l.last_reminded_at && l.reminder_count){
          c3.appendChild(mk("span","tm-reminder-note","Son hatırlatma: "+fmtDateTimeTR(l.last_reminded_at)+" ("+l.reminder_count+")"));
        } else { c3.appendChild(mk("span","muted","Henüz hatırlatılmadı")); }
        row.appendChild(c3);
        var c4=mk("div","tm-inv-cell tm-inv-actions");
        if(l.can_remind){
          var hasPhone=!!String(l.supplier_phone||"").replace(/\D/g,"");
          var remind=iconBtn("tm-btn tm-btn-wa","wa",hasPhone?"WhatsApp'tan Hatırlat":"Hatırlatma Metnini Kopyala",async function(){
            try{
              var res=await api("/rfqs/"+id+"/magic-links/"+l.link_id+"/remind",{method:"POST"});
              if(res && res.whatsapp_share_url){ window.open(res.whatsapp_share_url,"_blank","noopener"); toast("WhatsApp hatırlatma penceresi açıldı."); }
              else if(res && res.message_text){ await copyText(res.message_text); toast("Telefon yok; hatırlatma metni kopyalandı."); }
              await loadInvitations(id);
            }catch(err){ toast(err.message||"Hatırlatma hazırlanamadı"); }
          });
          c4.appendChild(remind);
        }
        if(l.can_manual){
          c4.appendChild(iconBtn("tm-btn tm-btn-outline","edit","Adına Teklif Gir",function(){ openManualModal(id,l); }));
        }
        var copyLink=iconBtn("tm-btn tm-btn-outline","copy","Linki Kopyala",async function(){
          var url=location.origin+(l.url||("/teklif/"+l.token));
          await copyText(url); toast("Teklif linki kopyalandı.");
        });
        copyLink.setAttribute("aria-label",(l.supplier_name||"Tedarikçi")+" teklif linkini kopyala");
        c4.appendChild(copyLink);
        row.appendChild(c4); table.appendChild(row);
      });
      box.appendChild(table);
    }catch(err){ if(seq===state.invSeq && box){ box.innerHTML=""; box.appendChild(mk("p","muted",err.message||"Davetler yüklenemedi.")); } }
  }
  function enhanceDetail(id){
    state.currentRfqId=id;
    var sec=document.getElementById("invite-section");
    if(sec){
      // Liste dışı tedarikçi için genel kaçış kapısı
      var oldTop=document.getElementById("tm-manual-top"); if(oldTop) oldTop.remove();
      var top=iconBtn("tm-btn tm-btn-outline","edit","Liste Dışı Tedarikçi Adına Gir",function(){ openManualModal(id,null); });
      top.id="tm-manual-top"; top.style.margin="0 0 10px";
      sec.insertBefore(top, sec.firstChild);
      loadInvitations(id);
      ensureQuickInviteCard(id);
    }
    // Varsayılan finansman oranı localStorage senkronu
    var slider=document.getElementById("tmv023-rate-slider");
    if(slider){ slider.value=String(getStoredRate()); }
    // Başlık tekrarını azalt
    var dTitle=document.querySelector("#rfq-detail > h2");
    if(dTitle){ dTitle.style.fontSize="20px"; }
  }

  /* ---------- Manuel teklif modalı (C2) ---------- */
  async function openManualModal(id, link){
    if(state.busy) return; state.busy=true;
    try{
      var rfq=typeof currentRfq!=="undefined" ? currentRfq : null;
      if(!rfq || rfq.id!==id) rfq=await api("/rfqs/"+id);
      var suppliers=await api("/suppliers");
      var overlay=mk("div","tm-modal-overlay"); overlay.id="tm-manual-modal"; overlay.setAttribute("role","dialog"); overlay.setAttribute("aria-modal","true");
      var card=mk("div","tm-modal");
      var head=mk("div","tm-modal-head");
      var title=mk("h3","","Adına Teklif Gir");
      var close=iconBtn("tm-modal-close","","×",function(){ overlay.remove(); state.busy=false; });
      close.setAttribute("aria-label","Kapat");
      head.appendChild(title); head.appendChild(close); card.appendChild(head);
      card.appendChild(mk("p","tm-modal-note","Telefon, WhatsApp, e-posta veya PDF ile aldığınız teklifi buraya girin. Bu teklif, diğer tekliflerle birebir aynı vade ve nakit maliyeti karşılaştırmasına girer."));
      var form=document.createElement("form");
      var grid=mk("div","tm-grid2");
      // Tedarikçi seçimi
      var sWrap=mk("label","","Tedarikçi (listemden)"); var sSel=document.createElement("select"); sSel.id="tm-manual-supplier";
      var optNew=document.createElement("option"); optNew.value=""; optNew.textContent="— Yeni firma adı gireceğim —"; sSel.appendChild(optNew);
      (suppliers||[]).forEach(function(s){ if(s.directory) return; var o=document.createElement("option"); o.value=String(s.id); o.textContent=s.name; sSel.appendChild(o); });
      sWrap.appendChild(sSel); grid.appendChild(sWrap);
      var nWrap=mk("label","","Tedarikçi adı (yeni firma ise)"); var nInput=document.createElement("input"); nInput.type="text"; nInput.id="tm-manual-name"; nInput.maxLength=120; nInput.placeholder="Örn. Ege Ambalaj Ltd"; nWrap.appendChild(nInput); grid.appendChild(nWrap);
      var phWrap=mk("label","","Telefon (isteğe bağlı)"); var phInput=document.createElement("input"); phInput.type="text"; phInput.id="tm-manual-phone"; phInput.maxLength=50; phWrap.appendChild(phInput); grid.appendChild(phWrap);
      var chWrap=mk("label","","Teklif nasıl geldi?"); var chSel=document.createElement("select"); chSel.id="tm-manual-channel";
      [["sme_manual_phone","Telefon"],["sme_manual_whatsapp","WhatsApp"],["sme_manual_email","E-posta"],["sme_manual_pdf","PDF"]].forEach(function(p){ var o=document.createElement("option"); o.value=p[0]; o.textContent=p[1]; chSel.appendChild(o); });
      chWrap.appendChild(chSel); grid.appendChild(chWrap);
      var payWrap=mk("label","","Ödeme şekli"); var paySel=document.createElement("select"); paySel.id="tm-manual-paytype";
      [["cash","Peşin (0 gün)"],["single_term","Tek vade"],["installment","Parçalı (çek/senet/taksit)"]].forEach(function(p){ var o=document.createElement("option"); o.value=p[0]; o.textContent=p[1]; paySel.appendChild(o); });
      paySel.value="single_term"; payWrap.appendChild(paySel); grid.appendChild(payWrap);
      var termWrap=mk("label","","Ödeme vadesi (gün)"); termWrap.id="tm-manual-terms-wrap"; var termInput=document.createElement("input"); termInput.type="number"; termInput.id="tm-manual-terms"; termInput.min="0"; termInput.max="365"; termInput.value="0"; termInput.required=true; termWrap.appendChild(termInput); grid.appendChild(termWrap);
      var delWrap=mk("label","","Teslim süresi (gün)"); var delInput=document.createElement("input"); delInput.type="number"; delInput.id="tm-manual-delivery"; delInput.min="0"; delInput.max="365"; delInput.value="3"; delInput.required=true; delWrap.appendChild(delInput); grid.appendChild(delWrap);
      var shipTypeWrap=mk("label","","Nakliye seçeneği *"); var shipTypeSel=document.createElement("select"); shipTypeSel.id="tm-manual-shipping-type";
      [["","Nakliye seçeneği seçin"],["included","Nakliye dahil"],["excluded_priced","Nakliye hariç (tutar girin)"],["buyer_pickup","Alıcı teslim alır"]].forEach(function(p){ var o=document.createElement("option"); o.value=p[0]; o.textContent=p[1]; if(p[0]===""){o.disabled=true;o.selected=true;} shipTypeSel.appendChild(o); });
      shipTypeSel.value=""; shipTypeWrap.appendChild(shipTypeSel); grid.appendChild(shipTypeWrap);
      var shipWrap=mk("label","","Nakliye tutarı (TL, zorunlu)"); shipWrap.id="tm-manual-shipping-cost-wrap"; shipWrap.hidden=true; var shipInput=document.createElement("input"); shipInput.type="number"; shipInput.id="tm-manual-ship-cost"; shipInput.min="0.01"; shipInput.step="0.01"; shipInput.placeholder="Örn. 3500"; var shipNote=mk("span","tm-ship-note","Nakliye peşin sayıldı."); shipWrap.appendChild(shipInput); shipWrap.appendChild(shipNote); grid.appendChild(shipWrap);
      var noteWrap=mk("label","","Açıklama (isteğe bağlı, en fazla 300 karakter)"); var noteInput=document.createElement("input"); noteInput.type="text"; noteInput.id="tm-manual-note"; noteInput.maxLength=300; noteInput.placeholder="Örn. WhatsApp PDF teklifinden girildi"; noteWrap.appendChild(noteInput); grid.appendChild(noteWrap);
      form.appendChild(grid);
      var schedWrap=mk("div",""); schedWrap.id="tm-manual-schedule-wrap"; schedWrap.hidden=true;
      var schedLabel=mk("label","","Parçalı ödeme planı"); var schedInput=document.createElement("textarea"); schedInput.id="tm-manual-schedule"; schedInput.rows=4; schedInput.placeholder="30\n60\n90\n\nveya: 30 | 35333.33\n60 | 35333.33\n90 | 35333.34"; schedLabel.appendChild(schedInput); schedWrap.appendChild(schedLabel);
      var schedNote=mk("div","muted",""); schedNote.id="tm-manual-schedule-note"; schedWrap.appendChild(schedNote); form.appendChild(schedWrap);
      var itemsBox=mk("div","tm-manual-items"); itemsBox.appendChild(mk("strong","","Kalem Fiyatları (KDV hariç, birim fiyat)"));
      var itemInputs=[];
      (rfq.items||[]).forEach(function(it){
        var row=mk("div","tm-manual-item");
        var cell=mk("div","");
        var lab=mk("label","",it.product_name+" — "+it.quantity+" "+it.unit);
        var inp=document.createElement("input"); inp.type="number"; inp.min="0"; inp.step="0.01"; inp.placeholder="Birim fiyat"; inp.required=true; inp.dataset.itemId=String(it.id);
        lab.appendChild(inp); cell.appendChild(lab);
        var unLab=mk("label","tm-check"); unLab.style.cssText="margin:4px 0 0;font-size:12px;";
        var unCb=document.createElement("input"); unCb.type="checkbox"; unCb.className="tm-manual-unavailable-input"; unCb.style.cssText="width:auto;margin:0;";
        unCb.addEventListener("change",function(){ inp.disabled=unCb.checked; inp.required=!unCb.checked; if(unCb.checked) inp.value=""; });
        unLab.appendChild(unCb); unLab.appendChild(document.createTextNode(" Bu ürün bende yok")); cell.appendChild(unLab);
        row.appendChild(cell); itemsBox.appendChild(row);
        itemInputs.push({input:inp, checkbox:unCb, itemId:it.id});
      });
      form.appendChild(itemsBox);
      var actions=mk("div","tm-modal-actions");
      var cancel=iconBtn("tm-btn tm-btn-outline","","Vazgeç",function(){ overlay.remove(); state.busy=false; });
      var submit=iconBtn("tm-btn tm-btn-outline","check","Teklifi Kaydet",null); submit.setAttribute("data-tm-filled","1"); submit.type="submit";
      actions.appendChild(cancel); actions.appendChild(submit); form.appendChild(actions);
      card.appendChild(form);
      overlay.appendChild(card); document.body.appendChild(overlay);
      // Ön doldurma
      if(link){
        if(link.supplier_id){ sSel.value=String(link.supplier_id); if(sSel.value!==String(link.supplier_id)){ var o=document.createElement("option"); o.value=String(link.supplier_id); o.textContent=link.supplier_name||"Tedarikçi"; sSel.appendChild(o); sSel.value=String(link.supplier_id); } }
        else { nInput.value=link.supplier_name||""; }
        phInput.value=link.supplier_phone||"";
      }
      sSel.addEventListener("change",function(){ var isNew=!sSel.value; nInput.disabled=!isNew; if(!isNew) nInput.value=""; });
      if(sSel.value){ nInput.disabled=true; }
      function syncManualShipping(){
        var excluded=shipTypeSel.value==="excluded_priced";
        shipWrap.hidden=!excluded; shipInput.disabled=!excluded; shipInput.required=excluded;
        if(!excluded) shipInput.value="";
      }
      shipTypeSel.addEventListener("change",syncManualShipping);
      syncManualShipping();
      paySel.addEventListener("change",function(){ if(window.TMPayment) window.TMPayment.syncPayment("tm-manual-paytype","tm-manual-terms-wrap","tm-manual-terms","tm-manual-schedule-wrap"); });
      if(window.TMPayment){
        window.TMPayment.syncPayment("tm-manual-paytype","tm-manual-terms-wrap","tm-manual-terms","tm-manual-schedule-wrap");
        window.TMPayment.bindScheduleHint("tm-manual-schedule","tm-manual-schedule-note");
      }
      form.addEventListener("submit",async function(ev){
        ev.preventDefault();
        var items=itemInputs.map(function(x){ var un=x.checkbox.checked; return {rfq_item_id:x.itemId,is_unavailable:un,unit_price:un?null:x.input.value}; });
        if(!items.some(function(x){ return !x.is_unavailable && x.unit_price!=="" && parseFloat(x.unit_price)>0; })){ toast("En az bir ürün için fiyat girin."); return; }
        if(items.some(function(x){ return !x.is_unavailable && (x.unit_price==="" || !(parseFloat(x.unit_price)>0)); })){ toast("Fiyatı olmayan ürün için 'Bu ürün bende yok' seçin veya fiyat girin."); return; }
        if(!shipTypeSel.value){ toast("Nakliye seçeneğini seçin."); return; }
        if(shipTypeSel.value==="excluded_priced" && !(parseFloat(shipInput.value)>0)){ toast("Nakliye tutarı sıfırdan büyük olmalıdır."); return; }
        var pay;
        try{
          pay=window.TMPayment?window.TMPayment.readPayment("tm-manual-paytype","tm-manual-terms","tm-manual-schedule"):{payment_type:"single_term",payment_terms_days:parseInt(termInput.value,10),payment_schedule:null};
        }catch(err){ toast(err.message); return; }
        var body=Object.assign({entry_channel:chSel.value,entry_note:noteInput.value||null,shipping_type:shipTypeSel.value,shipping_included:shipTypeSel.value==="included",shipping_cost_try:shipTypeSel.value==="excluded_priced"?shipInput.value:"0",shipping_cost:shipTypeSel.value==="excluded_priced"?shipInput.value:"0",delivery_days:parseInt(delInput.value,10),items:items},pay);
        if(sSel.value){ body.supplier_id=parseInt(sSel.value,10); }
        else { if(!nInput.value.trim() || nInput.value.trim().length<2){ toast("Tedarikçi adı en az 2 karakter olmalıdır."); return; } body.supplier_name=nInput.value.trim(); body.supplier_phone=phInput.value||null; }
        submit.disabled=true;
        try{
          var res=await api("/rfqs/"+id+"/quotes/manual",{method:"POST",body:JSON.stringify(body)});
          overlay.remove(); state.busy=false;
          toast("Manuel teklif kaydedildi: "+(res.supplier_name||"")+" — "+fmtMoney(res.total)+" TL");
          await refreshRfq(id);
        }catch(err){ submit.disabled=false; toast(err.message||"Teklif kaydedilemedi"); }
      });
      overlay.addEventListener("mousedown",function(e){ if(e.target===overlay){ overlay.remove(); state.busy=false; } });
      document.addEventListener("keydown",function onKey(e){ if(e.key==="Escape"){ overlay.remove(); state.busy=false; document.removeEventListener("keydown",onKey); } });
    }catch(err){ state.busy=false; toast(err.message||"Form açılamadı"); }
  }

  /* ---------- Yapıştırma arayüzü (C3) ---------- */
  function setupPasteUI(){
    var form=document.getElementById("rfq-form"); if(!form) return;
    if(document.getElementById("tm-paste-box")) return;
    var h3=q("#rfq-new-card h3, #rfq-form h3");
    if(!h3) return;
    var pasteBtn=iconBtn("tm-btn tm-btn-outline","clipboard","Excel / Liste Yapıştır",function(){ box.hidden=!box.hidden; if(!box.hidden) txt.focus(); });
    pasteBtn.id="tm-paste-open"; pasteBtn.style.marginLeft="8px";
    h3.appendChild(document.createTextNode(" ")); h3.appendChild(pasteBtn);
    var box=mk("div","tm-paste-box"); box.id="tm-paste-box"; box.hidden=true;
    box.appendChild(mk("h4","","Excel, Google Sheets veya WhatsApp listesini yapıştırın"));
    box.appendChild(mk("p","","Listeniz yalnızca satırları doldurmak için ayrıştırılır."));
    var txt=document.createElement("textarea"); txt.id="tm-paste-text"; txt.placeholder="Ürün\tMiktar\tBirim\nKoli 40x30x20\t500\tadet"; box.appendChild(txt);
    var actions=mk("div","tm-paste-actions");
    var parseBtn=iconBtn("tm-btn tm-btn-outline","clipboard","Satırları Ayrıştır",async function(){
      var raw=txt.value||"";
      if(!raw.trim()){ toast("Önce listeyi yapıştırın."); return; }
      parseBtn.disabled=true;
      try{
        var res=await api("/rfqs/parse-paste",{method:"POST",body:JSON.stringify({raw_text:raw})});
        renderPastePreview(res);
      }catch(err){ toast(err.message||"Liste ayrıştırılamadı"); }
      finally{ parseBtn.disabled=false; }
    });
    var closeBtn=mk("button","tm-btn tm-btn-outline","Kapat (×)"); closeBtn.type="button";
    closeBtn.addEventListener("click",function(){ box.hidden=true; pasteBtn.focus(); });
    actions.appendChild(parseBtn); actions.appendChild(closeBtn); box.appendChild(actions);
    var preview=mk("div","tm-paste-preview"); preview.id="tm-paste-preview"; box.appendChild(preview);
    h3.parentNode.insertBefore(box, h3.nextSibling); // "Ürünler" başlığının hemen altında
    var pasteData=null;
    function renderPastePreview(res){
      preview.innerHTML=""; pasteData=res;
      var items=res.items||[];
      var info=mk("p","muted","Toplam "+items.length+" kalem"+(res.truncated_count?(" · "+res.truncated_count+" satır 50 satır sınırı nedeniyle kesildi"):"")+(res.skipped_header?" · Başlık satırı atlandı":""));
      info.style.fontSize="12px"; preview.appendChild(info);
      var table=document.createElement("table"); table.className="tm-paste-table";
      var thead=document.createElement("thead"); var tr=document.createElement("tr");
      ["Ürün","Miktar","Birim","İnceleme"].forEach(function(t){ var th=document.createElement("th"); th.textContent=t; tr.appendChild(th); });
      thead.appendChild(tr); table.appendChild(thead);
      var tbody=document.createElement("tbody");
      items.forEach(function(it){
        var r=document.createElement("tr"); if(it.needs_review) r.className="tm-review";
        [it.product_name||"",String(it.quantity==null?"":it.quantity),it.unit||"",it.needs_review?"Kontrol edin":"Hazır"].forEach(function(v,idx){
          var td=document.createElement("td"); if(idx===3 && it.needs_review) td.className="tm-paste-review"; td.textContent=v; r.appendChild(td);
        });
        tbody.appendChild(r);
      });
      table.appendChild(tbody); preview.appendChild(table);
      var applyWrap=mk("div","tm-paste-actions");
      var apply=iconBtn("tm-btn tm-btn-outline","plus",items.length+" Kalemi Listeye Ekle",function(){
        if(!pasteData || !pasteData.items) return;
        var rows=q("#items");
        // Mevcut boş satırları temizle
        if(rows){ qa(".item-row", rows).forEach(function(r){ var name=r.querySelector(".i-name"); if(!name || !name.value.trim()) r.remove(); }); }
        pasteData.items.forEach(function(it){
          addItemRow();
          var all=qa("#items .item-row"); var r=all[all.length-1];
          r.querySelector(".i-name").value=it.product_name||"";
          r.querySelector(".i-qty").value=(it.quantity==null?1:it.quantity);
          r.querySelector(".i-unit").value=it.unit||"adet";
          if(it.needs_review) r.classList.add("tm-check");
        });
        state.pasteUsed=true;
        try{ api("/kobi/events",{method:"POST",body:JSON.stringify({event_name:"ai_draft_applied",meta:{source:"paste_parser",item_count:items.length}})}).catch(function(){}); }catch(e){}
        box.hidden=true; preview.innerHTML=""; txt.value=""; pasteBtn.focus();
        toast(items.length+" kalem listeye eklendi. Gerekirse düzenleyip talebi oluşturun.");
      });
      applyWrap.appendChild(apply); preview.appendChild(applyWrap);
    }
  }

  /* ---------- Yeni talep formu (K1, C3, C4) ---------- */
  function setupNewForm(){
    var form=document.getElementById("rfq-form"); if(!form) return;
    // Vazgeç butonu
    if(!document.getElementById("tm-new-cancel")){
      var cancel=iconBtn("tm-btn tm-btn-outline","arrowLeft","Vazgeç",function(){ go("rfqs"); });
      cancel.id="tm-new-cancel"; cancel.style.marginLeft="8px";
      var submit=form.querySelector('button[type="submit"]'); if(submit && submit.parentNode) submit.parentNode.insertBefore(cancel, submit.nextSibling);
    }
    // Hesap bandı
    if(!document.getElementById("tm-hesapla-band")){
      var band=mk("div","tm-hesapla-band"); band.id="tm-hesapla-band"; band.hidden=true;
      var head=q("#rfq-new-card .tm-form-head") || q("#rfq-new-card h2");
      if(head && head.tagName==="H2" && head.parentNode) head.parentNode.insertBefore(band, head.nextSibling);
      else if(head) head.parentNode.insertBefore(band, head.nextSibling);
    }
    form.onsubmit=async function(e){
      e.preventDefault();
      var items=qa("#items .item-row").map(function(r){
        return {product_name:(r.querySelector(".i-name").value||"").trim(),quantity:parseFloat(r.querySelector(".i-qty").value),unit:(r.querySelector(".i-unit").value||"adet").trim()};
      }).filter(function(i){ return i.product_name && i.quantity>0; });
      if(!items.length){ alert("En az bir ürün adı ve geçerli miktar girin."); return; }
      var submitBtn=form.querySelector('button[type="submit"]');
      if(window.TMUI && TMUI.busy) TMUI.busy(submitBtn,true);
      var body={
        title:document.getElementById("rfq_title").value,
        description:document.getElementById("rfq_desc").value||null,
        category:document.getElementById("rfq_category").value,
        deadline:document.getElementById("rfq_deadline").value?new Date(document.getElementById("rfq_deadline").value).toISOString():null,
        weight_price:parseFloat(document.getElementById("w_price").value),
        weight_payment:parseFloat(document.getElementById("w_payment").value),
        weight_delivery:parseFloat(document.getElementById("w_delivery").value),
        weight_shipping:parseFloat(document.getElementById("w_shipping").value),
        items:items, used_paste:!!state.pasteUsed, from_hesapla:!!state.fromHesapla
      };
      try{
        var created=await api("/rfqs",{method:"POST",body:JSON.stringify(body)});
        form.reset(); document.getElementById("items").innerHTML=""; addItemRow(); state.pasteUsed=false; state.fromHesapla=false;
        var band=document.getElementById("tm-hesapla-band"); if(band) band.hidden=true;
        if(window.TMUI && TMUI.busy) TMUI.busy(submitBtn,false);
        toast("Talep oluşturuldu. Şimdi tedarikçilerinizi davet edebilirsiniz.");
        if(window.loadRfqs) await window.loadRfqs();
        if(created && created.id) location.hash="#/rfqs/"+created.id;
        else location.hash="#/rfqs";
      }catch(err){ if(window.TMUI && TMUI.busy) TMUI.busy(submitBtn,false); alert(err.message||"Talep oluşturulamadı"); }
    };
  }

  /* ---------- Hesapla → RFQ köprüsü (C4) ---------- */
  function readBridgeParam(){
    var params=new URLSearchParams(location.search);
    if(params.get("from")!=="hesapla") return null;
    var rate=parseFloat(params.get("monthly_cost_pct")||"4");
    if(!isFinite(rate)) rate=4; rate=Math.min(10,Math.max(1,rate));
    return {rate:rate};
  }
  function storeBridge(force){
    var p=readBridgeParam();
    if(!p) return;
    try{ sessionStorage.setItem(BRIDGE_KEY, JSON.stringify(p)); }catch(e){}
    if(force){ consumeBridge(); }
  }
  function consumeBridge(){
    var bridge=null;
    try{ bridge=JSON.parse(sessionStorage.getItem(BRIDGE_KEY)||"null"); }catch(e){}
    if(!bridge || !isFinite(bridge.rate)) return false;
    setStoredRate(bridge.rate);
    try{ sessionStorage.removeItem(BRIDGE_KEY); }catch(e){}
    state.fromHesapla=true;
    setTimeout(function(){
      var band=document.getElementById("tm-hesapla-band");
      if(band){ band.hidden=false; band.textContent="Vade hesaplayıcıdan geldiniz — varsayılan finansman oranınız "+rateText(bridge.rate)+" olarak ayarlandı. Bu oran nakit maliyeti karşılaştırmasında kullanılacak."; }
      go("new");
    },0);
    return true;
  }

  /* ---------- Kayıt/giriş sonrası ---------- */
  function afterShowApp(){
    enhanceShell();
    storeBridge(false);
    if(consumeBridge()) return;
    var h=location.hash||"";
    if(!h || h==="#" || h.indexOf("#/")!==0 && h.indexOf("#rfq-")!==0){
      try{ history.replaceState(null,"","#/overview"); }catch(e){ location.hash="#/overview"; }
    }
    if(!h || h==="#" ){ h="#/overview"; }
    applyRoute();
  }
  function wrapGlobals(){
    if(window.showApp && !window.showApp.__tmv0251){
      var origShow=window.showApp;
      var wrappedShow=function(){ var r=origShow.apply(this,arguments); setTimeout(afterShowApp,0); return r; };
      wrappedShow.__tmv0251=true; window.showApp=wrappedShow;
    }
    if(window.renderRfqList && !window.renderRfqList.__tmv0251){ window.renderRfqList.__tmv0251=true; }
    if(window.renderSupplierList && !window.renderSupplierList.__tmv0251){ window.renderSupplierList.__tmv0251=true; }
    if(window.openRfq && !window.openRfq.__tmv0251){
      var origOpen=window.openRfq;
      var wrappedOpen=async function(id){
        var h=String(location.hash||"");
        if(h.indexOf("#/rfqs/")!==0 && h.indexOf("#rfq-")!==0){
          try{ history.pushState(null,"","#/rfqs/"+id); }catch(e){ location.hash="#/rfqs/"+id; }
        }
        var r=await origOpen.apply(this,arguments);
        try{ enhanceDetail(id); }catch(e){}
        return r;
      };
      wrappedOpen.__tmv0251=true; window.openRfq=wrappedOpen;
    }
  }
  window.TMV0251RefreshRfq = async function(id){ await refreshRfq(id); };
  async function refreshRfq(id){
    if(window.openRfq && window.TMV024Navigate) await window.openRfq(id);
    showOnly("rfqs-view"); ensureNewCard();
    var listCard=document.getElementById("rfq-list-card"); if(listCard) listCard.hidden=true;
    var formCard=ensureNewCard(); if(formCard) formCard.hidden=true;
    var detail=document.getElementById("rfq-detail"); if(detail) detail.hidden=false;
    scrollTop();
  }
  window.TMV0251RenderRouteRfq = refreshRfq;

  /* ---------- Olay dinleyicileri ---------- */
  function bindEvents(){
    // v0.24 nav tıklamalarını yakala (capture) ve hash rotasına yönlendir.
    document.addEventListener("click",function(e){
      var t=e.target;
      if(!t || !t.closest) return;
      var nav=t.closest("[data-tm-nav]");
      if(nav){ e.preventDefault(); e.stopPropagation(); if(e.stopImmediatePropagation) e.stopImmediatePropagation(); go(nav.dataset.tmNav); return; }
      var nb=t.closest("#tm-new-rfq-btn");
      if(nb){ e.preventDefault(); e.stopPropagation(); if(e.stopImmediatePropagation) e.stopImmediatePropagation(); go("new"); return; }
    },true);
    window.addEventListener("hashchange",function(){ if(state.ready) applyRoute(); });
    window.addEventListener("popstate",function(){ if(state.ready) applyRoute(); });
    var search=document.getElementById("rfq-search");
    if(search && !search.dataset.tmBound){
      search.addEventListener("input",function(){ if(window.renderRfqList) window.renderRfqList(); });
      search.dataset.tmBound="1";
    }
    var sel=document.getElementById("rfq-status-filter");
    if(sel && !sel.dataset.tmBound){
      sel.addEventListener("change",function(){ syncChips(); if(window.renderRfqList) window.renderRfqList(); });
      sel.dataset.tmBound="1";
    }
    var supSearch=document.getElementById("supplier-search");
    if(supSearch && !supSearch.dataset.tmBound){
      supSearch.addEventListener("input",function(){ if(window.renderSupplierList) window.renderSupplierList(); });
      supSearch.dataset.tmBound="1";
    }
    var app=document.getElementById("app-view");
    if(app && !app.dataset.tmObs){
      var mo=new MutationObserver(function(){ if(!app.hidden){ if(!state.ready){ setTimeout(afterShowApp,0); } } });
      mo.observe(app,{attributes:true,attributeFilter:["hidden"]}); app.dataset.tmObs="1";
    }
  }

  function init(){
    enhanceShell();
    wrapGlobals();
    setupPasteUI();
    setupNewForm();
    bindEvents();
    // Yapıştırma butonu form kopyalanınca tekrar oluşabilir; kısa tekrar.
    setTimeout(function(){ enhanceShell(); setupPasteUI(); setupNewForm(); }, 300);
    state.ready=true;
    storeBridge(false);
    var app=document.getElementById("app-view");
    if(app && !app.hidden){
      if(consumeBridge()) return;
      var h=location.hash||"";
      if(!h || h==="#" || (h.indexOf("#/")!==0 && h.indexOf("#rfq-")!==0)){ try{ history.replaceState(null,"","#/overview"); }catch(e){ location.hash="#/overview"; } h="#/overview"; }
      applyRoute();
      setTimeout(function(){ if(state.ready) applyRoute(); }, 140);
      setTimeout(function(){ if(state.ready) applyRoute(); }, 520);
    }
  }
  window.TMV0251Init = init;
  if(document.readyState==="loading") document.addEventListener("DOMContentLoaded",init); else init();
})();
</script>"""

_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2B00-\u2BFF\u25B6-\u25C0\u2705\u2699\uFE0F]")
_BRAND_ANCHOR_RE = re.compile(r'<a class="brand" href="/"[^>]*>.*?</a>', re.S)


def _strip_emojis(html: str) -> str:
    return _EMOJI_RE.sub("", html)


def apply_public_polish(html: str) -> str:
    """Ortak inline SVG logo + tutarlı marka CSS'i ekler."""
    if "tm-public-polish" not in html:
        if "</head>" in html:
            html = html.replace("</head>", PUBLIC_CSS + "\n</head>", 1)
    if "tm-payment-helper" not in html and "</head>" in html:
        html = html.replace("</head>", PAYMENT_HELPER_JS + "\n</head>", 1)
    html = _BRAND_ANCHOR_RE.sub(BRAND_HTML, html)
    return html


def apply_kobi_v2(html: str) -> str:
    """KOBİ paneline v0.25.1 CSS/JS katmanını ve ortak public cila ekler."""
    html = apply_public_polish(html)
    if 'class="tm-public-nav"' not in html and "</header>" in html:
        html = html.replace(
            "</header>",
            '<nav class="tm-public-nav" aria-label="Üst menü">'
            '<a href="/hesapla">Vade Hesaplayıcı</a> <a href="/kobi">KOBİ Girişi</a></nav>\n</header>',
            1)
    html = _strip_emojis(html)
    # Tek ana marka mavisi: eski çakışan ikinci maviyi kaldır.
    html = html.replace("#2563eb", "#1E3A8A").replace("#1d4ed8", "#1E3A8A")
    if "tm-v0251-kobi" not in html and "</head>" in html:
        html = html.replace("</head>", KOBI_V2_CSS + "\n</head>", 1)
    if "tm-v0251-script" not in html:
        idx = html.rfind("</body>")
        if idx != -1:
            html = html[:idx] + KOBI_V2_JS + "\n" + html[idx:]
    return html


def apply_supplier_v2(html: str) -> str:
    """Magic link / tedarikçi sayfalarına ortak marka katmanı ekler."""
    return apply_public_polish(html)
