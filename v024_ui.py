"""TeklifOfisi v0.24.0 — tasarım sistemi ve KOBİ kabuk/arayüz katmanı.

Bu modül yalnızca görsel katman ve okuma amaçlı yardımcı bileşenler üretir;
veritabanı şemasına ve mevcut iş mantığına dokunmaz.
"""

DESIGN_TOKENS_CSS = r"""<style id="tm-design-tokens">
:root{
  --tm-primary:#1E3A8A;
  --tm-primary-hover:#1E40AF;
  --tm-primary-soft:#EFF6FF;
  --tm-bg:#F8FAFC;
  --tm-surface:#FFFFFF;
  --tm-border:#E2E8F0;
  --tm-sidebar-bg:#0F172A;
  --tm-text:#0F172A;
  --tm-text-muted:#64748B;
  --tm-text-subtle:#94A3B8;
  --tm-success:#059669;
  --tm-success-bg:#ECFDF5;
  --tm-success-border:#A7F3D0;
  --tm-warn:#D97706;
  --tm-warn-bg:#FFFBEB;
  --tm-warn-border:#FDE68A;
  --tm-danger:#DC2626;
  --tm-danger-bg:#FEF2F2;
  --tm-whatsapp:#16A34A;
  --tm-whatsapp-hover:#15803D;
  /* Mevcut sayfaların eski değişkenlerini tek palete bağla */
  --brand:var(--tm-primary);
  --brand-dark:var(--tm-primary);
  --accent:var(--tm-success);
  --bg:var(--tm-bg);
  --ink:var(--tm-text);
  --muted:var(--tm-text-muted);
  --card:var(--tm-surface);
  --line:var(--tm-border);
  --soft:var(--tm-bg);
  --danger:var(--tm-danger);
  --radius:12px;
  --shadow:0 10px 28px rgba(15,23,42,.07);
}
html,body{font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;}
body{background:var(--tm-bg);color:var(--tm-text);}
.tm-num,td.num,.metric strong,.result-card strong,.result-card .metric strong,.tm-duration,.tm-price,.tm-total,.badge,.tm-kpi-value,.tm-matrix-cell,.tm-matrix-label,.tm-rfq-row,.tm-rfq-progress-text,.tm-tabular{font-variant-numeric:tabular-nums;}
button,input,select,textarea{border-radius:8px;}
:where(a,button,input,select,textarea,[tabindex]):focus-visible{outline:3px solid #93C5FD;outline-offset:2px;}
.tm-hide{display:none !important;}
@media (max-width:1023px){
  button,a.cta,a.btn,.tm-nav-item,.tm-bottom-item{min-height:44px;}
}
/* Tedarikçi magic link: güven bandı, mobil satır kartları, satır toplamı ve sabit gönderim çubuğu */
.tm-trust-band{border:1px solid var(--tm-success-border);background:var(--tm-success-bg);color:#065F46;border-radius:10px;padding:11px 13px;font-size:13px;font-weight:700;margin:0 0 14px;line-height:1.45;}
.tm-trust-band[hidden]{display:none !important;}
#item-rows .item-row{display:flex;flex-direction:column;align-items:stretch;gap:6px;border:1px solid var(--tm-border);border-radius:12px;padding:12px;margin-bottom:10px;background:var(--tm-surface);}
#item-rows .item-row > span:first-child{font-weight:700;color:var(--tm-text);font-size:14px;}
#item-rows .item-row .price-input{width:100%;font-size:16px;font-variant-numeric:tabular-nums;margin:0;padding:11px 12px;}
#item-rows .tm-line-total{font-size:12px;color:var(--tm-text-muted);text-align:right;min-height:18px;font-variant-numeric:tabular-nums;}
.tm-sticky-summary{position:sticky;bottom:12px;z-index:50;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;background:var(--tm-surface);border:1px solid var(--tm-border);border-radius:12px;padding:12px 14px;margin-top:14px;box-shadow:0 10px 28px rgba(15,23,42,.14);}
.tm-sticky-label{font-size:11px;color:var(--tm-text-muted);text-transform:uppercase;letter-spacing:.03em;}
.tm-sticky-summary strong{font-size:20px;font-variant-numeric:tabular-nums;color:var(--tm-primary);}
.tm-sticky-summary button{background:var(--tm-primary);box-shadow:none;margin:0;padding:11px 18px;}
@media (max-width:1023px){.tm-sticky-summary{bottom:calc(8px + env(safe-area-inset-bottom));}}
</style>"""


KOBI_CSS = r"""<style id="tm-v024-kobi">
body.tm-v024{background:var(--tm-bg);color:var(--tm-text);}
.tm-shell-only{display:none !important;}
body.tm-app-ready .tm-topbar-title,
body.tm-app-ready .tm-topbar-search,
body.tm-app-ready .tm-new-btn{display:flex !important;}
body.tm-app-ready .topbar .brand{display:none !important;}
body.tm-app-ready .topbar{
  margin-left:240px;background:var(--tm-surface);color:var(--tm-text);
  min-height:64px;padding:10px 24px;border-bottom:1px solid var(--tm-border);
  box-shadow:none;position:sticky;top:0;z-index:1050;flex-wrap:nowrap;
}
#tm-page-title{font-size:18px;font-weight:700;color:var(--tm-text);white-space:nowrap;margin-right:auto;}
.tm-topbar-search{align-items:center;flex:0 1 280px;}
.tm-topbar-search input{width:100%;margin:0;background:var(--tm-bg);border:1px solid var(--tm-border);padding:9px 12px;font-size:13px;}
.tm-new-btn{align-items:center;justify-content:center;background:var(--tm-primary);color:#fff;border:0;box-shadow:none;font-weight:700;padding:10px 14px;font-size:13px;white-space:nowrap;}
.tm-new-btn:hover{background:var(--tm-primary-hover);}
body.tm-app-ready .topbar button.tm-new-btn{background:var(--tm-primary) !important;color:#fff !important;border:0 !important;box-shadow:none !important;}
body.tm-app-ready .topbar button.tm-new-btn:hover{background:var(--tm-primary-hover) !important;}
.tm-new-short{display:none;}
body.tm-app-ready .topbar .userbar{gap:8px;flex-wrap:nowrap;}
body.tm-app-ready .topbar .userbar .chip{background:var(--tm-primary-soft);color:var(--tm-primary);}
body.tm-app-ready .topbar .userbar .company{color:var(--tm-text);}
body.tm-app-ready .topbar .userbar button{background:transparent;color:var(--tm-text-muted);box-shadow:none;padding:7px 9px;font-size:13px;border:1px solid var(--tm-border);}
body.tm-app-ready .topbar .userbar button:hover{background:var(--tm-bg);}
.tm-sidebar{
  display:none;position:fixed;left:0;top:0;bottom:0;width:240px;z-index:1200;
  background:var(--tm-sidebar-bg);color:#CBD5E1;padding:18px 12px;
  flex-direction:column;gap:4px;overflow-y:auto;
}
body.tm-app-ready .tm-sidebar{display:flex;}
.tm-sidebar-brand{display:flex;align-items:center;gap:10px;color:#fff;font-weight:800;font-size:18px;text-decoration:none;padding:4px 8px 20px;}
.tm-sidebar-brand img{width:34px;height:34px;border-radius:9px;object-fit:cover;background:#fff;}
.tm-side-nav{display:flex;flex-direction:column;gap:3px;}
.tm-nav-item{
  display:flex;align-items:center;gap:10px;width:100%;text-align:left;
  background:transparent;color:#CBD5E1;border:0;box-shadow:none;border-radius:8px;
  padding:11px 12px;font-size:14px;font-weight:600;margin:0;text-decoration:none;cursor:pointer;
}
.tm-nav-item:hover{background:rgba(255,255,255,.08);color:#fff;transform:none;}
.tm-nav-item.active{background:var(--tm-primary);color:#fff;}
.tm-nav-ico{width:20px;display:inline-flex;justify-content:center;opacity:.9;}
.tm-nav-badge{margin-left:auto;background:rgba(255,255,255,.16);color:#fff;border-radius:999px;padding:1px 8px;font-size:11px;font-variant-numeric:tabular-nums;}
.tm-sidebar-foot{margin-top:auto;padding:14px 8px 4px;font-size:11px;color:#64748B;line-height:1.4;}
body.tm-app-ready main{margin-left:240px;max-width:none;padding:24px 24px 60px;}
.tm-v024 .card{border-radius:12px;border:1px solid var(--tm-border);box-shadow:0 1px 2px rgba(15,23,42,.04);}
.tm-v024 #app-view > .tabs{display:none !important;}
.tm-v024 .topbar{background:var(--tm-primary);}
.tm-bottom-nav{
  display:none;position:fixed;left:0;right:0;bottom:0;z-index:1300;
  min-height:60px;padding:6px 8px calc(6px + env(safe-area-inset-bottom));
  background:rgba(255,255,255,.98);border-top:1px solid var(--tm-border);
  box-shadow:0 -8px 24px rgba(15,23,42,.08);
  align-items:center;justify-content:space-around;gap:4px;
}
.tm-bottom-item{
  display:flex;align-items:center;justify-content:center;flex:1 1 0;min-width:0;
  background:transparent;color:var(--tm-text-muted);border:0;box-shadow:none;
  padding:8px 4px;border-radius:8px;font-size:12px;font-weight:700;text-decoration:none;cursor:pointer;
}
.tm-bottom-item.active{color:var(--tm-primary);background:var(--tm-primary-soft);}

/* Genel Bakış */
.tm-page-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:14px;}
.tm-page-head h2{margin:0 0 4px;font-size:22px;font-weight:700;}
.tm-page-head p{margin:0;color:var(--tm-text-muted);font-size:13px;}
.tm-kpi-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px;}
.tm-kpi-card{background:var(--tm-surface);border:1px solid var(--tm-border);border-radius:12px;padding:15px;box-shadow:0 1px 2px rgba(15,23,42,.04);}
.tm-kpi-label{font-size:12px;font-weight:600;color:var(--tm-text-muted);text-transform:uppercase;letter-spacing:.03em;}
.tm-kpi-value{font-size:28px;font-weight:700;line-height:1.2;margin-top:6px;color:var(--tm-text);font-variant-numeric:tabular-nums;}
.tm-kpi-sub{font-size:12px;color:var(--tm-text-muted);margin-top:3px;font-variant-numeric:tabular-nums;}
.tm-recent-card{background:var(--tm-surface);}
.tm-recent-item{display:flex;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid var(--tm-border);}
.tm-recent-item:last-child{border-bottom:0;}
.tm-recent-item strong{font-size:13px;}
.tm-recent-item .muted{font-size:12px;margin-top:2px;}

/* Filtreler ve talep listesi */
.tm-filter-chips{display:flex;gap:8px;flex-wrap:wrap;margin:4px 0 12px;}
.tm-filter-chip{border:1px solid var(--tm-border);background:var(--tm-surface);color:var(--tm-text-muted);box-shadow:none;border-radius:999px;padding:7px 13px;font-size:12px;font-weight:700;min-height:36px;}
.tm-filter-chip.active{background:var(--tm-primary-soft);border-color:#BFDBFE;color:var(--tm-primary);}
.tm-v024 #rfq-list .row{display:flex;justify-content:space-between;gap:16px;align-items:center;padding:14px;border:1px solid var(--tm-border);border-radius:12px;margin-bottom:10px;background:var(--tm-surface);}
.tm-v024 #rfq-list .row:hover{background:var(--tm-surface);border-color:#CBD5E1;}
.tm-rfq-title{font-size:15px;font-weight:700;color:var(--tm-text);}
.tm-rfq-meta{font-size:12px;color:var(--tm-text-muted);margin-top:3px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;}
.tm-rfq-progress{width:min(260px,100%);margin-top:8px;}
.tm-rfq-progress-track{height:6px;border-radius:999px;background:#E2E8F0;overflow:hidden;}
.tm-rfq-progress-bar{height:100%;border-radius:999px;background:var(--tm-primary);}
.tm-rfq-progress-text{font-size:11px;color:var(--tm-text-muted);margin-top:4px;}
.tm-rfq-right{display:flex;flex-direction:column;align-items:flex-end;gap:6px;flex-shrink:0;}
.tm-rfq-deadline{font-size:11px;color:var(--tm-text-muted);font-variant-numeric:tabular-nums;}
.tm-rfq-status{font-size:11px;border-radius:999px;padding:3px 9px;font-weight:700;background:var(--tm-primary-soft);color:var(--tm-primary);}
.tm-rfq-status.awarded{background:var(--tm-success-bg);color:#166534;}
.tm-rfq-status.decision{background:var(--tm-warn-bg);color:#92400E;}
.tm-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:0;border-radius:8px;padding:9px 13px;font-size:13px;font-weight:700;cursor:pointer;text-decoration:none;box-shadow:none;min-height:40px;}
.tm-btn-primary{background:var(--tm-primary);color:#fff;}
.tm-btn-primary:hover{background:var(--tm-primary-hover);}
.tm-btn-outline{background:var(--tm-surface);color:var(--tm-text);border:1px solid var(--tm-border);}
.tm-btn-outline:hover{background:var(--tm-bg);}
.tm-btn-wa{background:var(--tm-whatsapp);color:#fff;}
.tm-btn-wa:hover{background:var(--tm-whatsapp-hover);}
.tm-empty-onboarding{border:1px dashed #CBD5E1;background:var(--tm-bg);border-radius:12px;padding:20px;text-align:center;}
.tm-empty-onboarding h3{font-size:17px;margin:0 0 8px;}
.tm-empty-steps{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:14px 0;text-align:left;}
.tm-empty-step{background:var(--tm-surface);border:1px solid var(--tm-border);border-radius:10px;padding:10px;font-size:12px;color:var(--tm-text-muted);}
.tm-empty-step strong{display:block;color:var(--tm-text);font-size:13px;margin-bottom:3px;}

/* Detay sekmeleri ve iç görünüm seçici */
.tm-v024 .tm-detail-tabs{border-bottom:1px solid var(--tm-border);gap:4px;margin-bottom:12px;}
.tm-v024 .tm-detail-tabs .tab{background:transparent;border-radius:8px 8px 0 0;border-bottom:2px solid transparent;color:var(--tm-text-muted);padding:10px 12px;box-shadow:none;}
.tm-v024 .tm-detail-tabs .tab.active{background:transparent;color:var(--tm-primary);border-bottom-color:var(--tm-primary);}
body.tm-v024 .tm-segmented{display:inline-flex;align-items:center;background:#F1F5F9;border:1px solid var(--tm-border);border-radius:10px;padding:3px;gap:3px;margin:2px 0 12px;}
body.tm-v024 .tm-segmented .tm-segment{background:transparent !important;color:var(--tm-text-muted) !important;border:0;box-shadow:none;border-radius:8px;padding:8px 12px;font-size:13px;font-weight:700;margin:0;min-height:38px;}
body.tm-v024 .tm-segmented .tm-segment.active{background:var(--tm-surface) !important;color:var(--tm-primary) !important;box-shadow:0 1px 3px rgba(15,23,42,.12);}
.tm-decision-band{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;background:var(--tm-success-bg);border:1px solid var(--tm-success-border);color:#065F46;border-radius:12px;padding:11px 14px;margin:0 0 12px;font-size:13px;font-weight:600;}
.tm-decision-band strong{font-weight:800;}
.tm-decision-band .tm-btn{flex-shrink:0;}
.tm-v024 .tm-matrix-wrap{display:block;}
.tm-compare-matrix{display:grid;gap:1px;background:var(--tm-border);border:1px solid var(--tm-border);border-radius:12px;overflow:hidden;margin:0 0 12px;}
.tm-matrix-row{display:contents;}
.tm-matrix-label,.tm-matrix-cell{padding:10px 12px;background:var(--tm-surface);font-size:12px;line-height:1.35;}
.tm-matrix-head .tm-matrix-label,.tm-matrix-head .tm-matrix-cell{background:#F1F5F9;font-weight:700;color:var(--tm-text);}
.tm-matrix-label{font-weight:600;color:var(--tm-text-muted);}
.tm-matrix-cell{text-align:right;font-variant-numeric:tabular-nums;}
.tm-matrix-cell.tm-best{background:var(--tm-success-bg);color:#065F46;font-weight:800;}
.tm-matrix-cell .tm-btn{padding:7px 9px;min-height:34px;font-size:12px;margin:2px 3px 2px 0;}
.tm-mobile-cards{display:none;}
.tm-mobile-card{border:1px solid var(--tm-border);border-radius:12px;padding:13px;margin-bottom:10px;background:var(--tm-surface);}
.tm-mobile-card.winner{border-color:var(--tm-success-border);background:var(--tm-success-bg);}
.tm-mobile-head{display:flex;justify-content:space-between;gap:10px;align-items:flex-start;margin-bottom:8px;}
.tm-mobile-head strong{font-size:14px;}
.tm-mobile-total{font-size:18px;font-weight:800;color:var(--tm-primary);text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums;}
.tm-mobile-badge{display:inline-flex;align-items:center;gap:5px;border-radius:999px;padding:3px 9px;font-size:11px;font-weight:800;background:var(--tm-success-bg);color:#166534;margin-top:4px;}
.tm-metric-row{display:flex;justify-content:space-between;gap:12px;font-size:12px;padding:4px 0;border-bottom:1px dashed var(--tm-border);}
.tm-metric-row:last-child{border-bottom:0;}
.tm-metric-row span:first-child{color:var(--tm-text-muted);}
.tm-metric-row strong{font-variant-numeric:tabular-nums;white-space:nowrap;}
.tm-excluded-section{margin-top:14px;}
.tm-excluded-item{border:1px dashed #CBD5E1;border-radius:12px;padding:11px;margin-bottom:8px;background:var(--tm-bg);}
.tm-excluded-label{font-size:12px;color:#92400E;margin-top:4px;}
.tm-warn-box{border:1px solid var(--tm-warn-border);background:var(--tm-warn-bg);color:#92400E;border-radius:10px;padding:10px 12px;font-size:12px;}
.tm-v024 .tm-v023-card{border-radius:12px !important;}
/* v0.25 AI kartları bu sayfada da aynı dilde görünür */
.tm-ai-card{border:1px solid #BFDBFE;background:linear-gradient(180deg,#EFF6FF 0%,#FFFFFF 100%);border-radius:12px;padding:15px;margin:0 0 14px;}
.tm-ai-card[hidden]{display:none !important;}
.tm-ai-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-weight:800;color:var(--tm-primary);margin-bottom:4px;}
.tm-ai-badge{font-size:10px;font-weight:800;background:var(--tm-primary);color:#fff;border-radius:999px;padding:2px 8px;}
.tm-ai-card p{margin:0 0 9px;color:var(--tm-text-muted);font-size:12px;}
.tm-ai-card textarea{min-height:78px;font-size:14px;margin:0 0 8px;}
.tm-ai-row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}
.tm-ai-row input[type=file]{max-width:100%;font-size:12px;background:#fff;}
.tm-ai-status{font-size:12px;margin-top:8px;color:var(--tm-text-muted);}
.tm-ai-note{font-size:11px;color:var(--tm-text-subtle);margin:6px 0 0;}
.tm-v024 .item-row.tm-check{border:1px solid var(--tm-warn-border);background:var(--tm-warn-bg);border-radius:8px;padding:6px;}

@media (max-width:1023px){
  body.tm-v024.tm-app-ready .topbar{margin-left:0;padding:8px 12px;min-height:56px;gap:8px;}
  body.tm-v024.tm-app-ready main{margin-left:0;padding:16px 12px calc(84px + env(safe-area-inset-bottom));max-width:none;}
  body.tm-v024.tm-app-ready .tm-sidebar{display:none !important;}
  body.tm-v024.tm-app-ready .tm-bottom-nav{display:flex;}
  #tm-page-title{font-size:16px;}
  .tm-topbar-search{display:none !important;}
  .tm-new-long{display:none;}
  .tm-new-short{display:inline;}
  .tm-new-btn{padding:8px 10px;font-size:12px;}
  body.tm-app-ready .topbar .userbar .chip,body.tm-app-ready .topbar .userbar .company{display:none;}
  body.tm-app-ready .topbar .userbar button{padding:6px 7px;font-size:12px;}
  .tm-kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr));}
  .tm-kpi-value{font-size:24px;}
  .tm-compare-matrix{display:none;}
  .tm-mobile-cards{display:block;}
  .tm-empty-steps{grid-template-columns:1fr;}
  .tm-v024 #rfq-list .row{flex-direction:column;align-items:stretch;}
  .tm-rfq-right{flex-direction:row;align-items:center;justify-content:space-between;flex-wrap:wrap;}
  .tm-rfq-progress{width:100%;}
}
@media (max-width:520px){
  .tm-kpi-grid{grid-template-columns:1fr 1fr;}
  .tm-kpi-value{font-size:22px;}
  body.tm-app-ready .topbar .userbar .notif-bell{padding:6px 5px;}
}
</style>"""


KOBI_JS = r"""<script id="tm-v024-script">
(function(){
  "use strict";
  if (window.__TMV024_READY) return;
  window.__TMV024_READY = true;
  document.body.classList.add("tm-v024");

  var state = {view:"overview", bound:false, initialized:false, offerId:null};
  function q(sel, root){ return (root || document).querySelector(sel); }
  function mk(tag, cls, text){ var n=document.createElement(tag); if(cls) n.className=cls; if(text!==undefined) n.textContent=text; return n; }
  function txt(id, value){ var n=document.getElementById(id); if(n) n.textContent=value; }
  function fmtInt(v){ var n=Number(v)||0; return n.toLocaleString("tr-TR"); }
  function fmtMoney(v){ var s=String(v==null?"0":v), neg=s.charAt(0)==="-"; if(neg)s=s.slice(1); var p=s.split("."); var w=(p[0]||"0").replace(/\B(?=(\d{3})+(?!\d))/g,"."); var f=((p[1]||"")+"00").slice(0,2); return (neg?"-":"")+w+","+f; }
  function fmtDate(v){ return window.TMTime?TMTime.fmtDateTime(v):""; }
  function isRfqExpired(r){ if(!r || !r.deadline) return false; var s=String(r.deadline); if(s.indexOf("T")>0 && !/[zZ]$|[+-]\d{2}:?\d{2}$/.test(s)) s+="Z"; var d=new Date(s); return !isNaN(d.getTime()) && d.getTime() < Date.now(); }
  function daysLeft(deadline){
    if(!deadline) return "-";
    var d=new Date(deadline); if(isNaN(d.getTime())) return "-";
    var ms=d.getTime()-Date.now();
    if(ms<0) return "Süresi doldu";
    var days=Math.ceil(ms/86400000);
    if(days<=0) return "Bugün son gün";
    return days+" gün kaldı";
  }
  function toast(msg){ if(window.TMUI && TMUI.toast) TMUI.toast(msg); else alert(msg); }

  function buildShell(){
    if(document.getElementById("tm-sidebar")) return;
    var side = mk("aside","tm-sidebar");
    side.id = "tm-sidebar"; side.hidden = true; side.setAttribute("aria-label","Ana menü");
    side.innerHTML =
      '<a class="tm-sidebar-brand" href="/"><svg class="tm-brand-icon" width="32" height="32" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="9" fill="#FFFFFF"/><path d="M8 16.5l5 5L24 10.5" fill="none" stroke="#1E3A8A" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg><span>TeklifOfisi</span></a>'+
      '<nav class="tm-side-nav">'+
        '<button type="button" class="tm-nav-item active" data-tm-nav="overview"><span class="tm-nav-ico">▦</span>Genel Bakış</button>'+
        '<button type="button" class="tm-nav-item" data-tm-nav="rfqs"><span class="tm-nav-ico">▤</span>Taleplerim (RFQ)<span class="tm-nav-badge" id="tm-nav-rfq-badge" hidden>0</span></button>'+
        '<button type="button" class="tm-nav-item" data-tm-nav="suppliers"><span class="tm-nav-ico">▥</span>Tedarikçilerim</button>'+
        '<a class="tm-nav-item" href="/hesapla" target="_blank" rel="noopener"><span class="tm-nav-ico"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h8M8 11h.01M12 11h.01M16 11h.01M8 15h.01M12 15h.01M16 15h.01"/></svg></span>Vade Hesaplayıcı</a>'+
        '<button type="button" class="tm-nav-item" data-tm-nav="settings"><span class="tm-nav-ico">⚙</span>Hesap &amp; Ayarlar</button>'+
      '</nav>'+
      '<div class="tm-sidebar-foot">Küçük KOBİ için sade, hızlı ve tedarikçi dostu satın alma.</div>';
    document.body.insertBefore(side, document.body.firstChild);

    var bottom = mk("nav","tm-bottom-nav");
    bottom.id="tm-bottom-nav"; bottom.hidden=true; bottom.setAttribute("aria-label","Alt gezinme");
    bottom.innerHTML =
      '<button type="button" class="tm-bottom-item active" data-tm-nav="overview">Genel Bakış</button>'+
      '<button type="button" class="tm-bottom-item" data-tm-nav="rfqs">Talepler</button>'+
      '<button type="button" class="tm-bottom-item" data-tm-nav="suppliers">Tedarikçiler</button>'+
      '<a class="tm-bottom-item" href="/hesapla">Hesapla</a>'+
      '<button type="button" class="tm-bottom-item" data-tm-nav="settings">Ayarlar</button>';
    document.body.appendChild(bottom);

    var header = q("header.topbar");
    if(header && !document.getElementById("tm-page-title")){
      var title = mk("div","tm-topbar-title tm-shell-only","Genel Bakış"); title.id="tm-page-title";
      var newBtn = mk("button","tm-new-btn tm-shell-only"); newBtn.type="button"; newBtn.id="tm-new-rfq-btn";
      newBtn.innerHTML='<span class="tm-new-long">+ Yeni Talep</span><span class="tm-new-short">+ Yeni</span>';
      var ub = document.getElementById("userbar");
      header.insertBefore(title, ub || null);
      header.insertBefore(newBtn, ub || null);
    }

    var appView = document.getElementById("app-view");
    if(appView && !document.getElementById("overview-view")){
      var overview = mk("div"); overview.id="overview-view"; overview.hidden=true;
      overview.innerHTML =
        '<div class="tm-page-head"><div><h2>Genel Bakış</h2><p>Alımlarınızın kısa durumu ve son hareketler.</p></div></div>'+
        '<div class="tm-kpi-grid">'+
          '<div class="tm-kpi-card"><div class="tm-kpi-label">Aktif Talepler</div><div class="tm-kpi-value" id="tm-kpi-active">0</div><div class="tm-kpi-sub">açık RFQ</div></div>'+
          '<div class="tm-kpi-card"><div class="tm-kpi-label">Gelen Teklifler</div><div class="tm-kpi-value" id="tm-kpi-quotes">0</div><div class="tm-kpi-sub" id="tm-kpi-quotes-sub">son 30 gün: 0</div></div>'+
          '<div class="tm-kpi-card"><div class="tm-kpi-label">Onaylanan Alımlar</div><div class="tm-kpi-value" id="tm-kpi-awards">0</div><div class="tm-kpi-sub">seçilen kazanan</div></div>'+
          '<div class="tm-kpi-card"><div class="tm-kpi-label">Teklif Yanıt Oranı</div><div class="tm-kpi-value" id="tm-kpi-response">%0</div><div class="tm-kpi-sub" id="tm-kpi-response-sub">0 / 0 davet</div></div>'+
        '</div>'+
        '<div class="card tm-recent-card"><h3>Son Hareketler</h3><div id="tm-recent-list"><p class="muted">Yükleniyor…</p></div></div>';
      appView.insertBefore(overview, document.getElementById("rfqs-view"));
    }
    if(appView && !document.getElementById("settings-view")){
      var settings = mk("div"); settings.id="settings-view"; settings.hidden=true;
      var head = mk("div"); head.className="card";
      head.innerHTML='<h2>Hesap &amp; Ayarlar</h2><p class="muted">Giriş bilgilerinizi, şifrenizi ve hesap ayarlarınızı buradan yönetin.</p>';
      settings.appendChild(head);
      var account = document.getElementById("account-card");
      if(account){ if(account.parentNode) account.parentNode.removeChild(account); account.hidden=false; account.style.display=""; settings.appendChild(account); }
      var logoutCard = mk("div"); logoutCard.className="card";
      logoutCard.innerHTML='<h3>Oturum</h3><p class="muted">Bu cihazdaki oturumunuzu kapatabilirsiniz.</p>';
      var logoutBtn = mk("button","tm-btn tm-btn-outline","Çıkış Yap"); logoutBtn.type="button"; logoutBtn.id="tm-settings-logout";
      logoutBtn.addEventListener("click", function(){ if(typeof logout === "function") logout(); });
      logoutCard.appendChild(logoutBtn); settings.appendChild(logoutCard);
      appView.appendChild(settings);
    }
    // Tedarikçi dizini erişimi (masaüstü solda 5 kalem olduğu için küçük ikincil bağlantı)
    var suppliersView = document.getElementById("suppliers-view");
    if(suppliersView && !document.getElementById("tm-open-directory")){
      var dirBtn = mk("button","tm-btn tm-btn-outline","Tedarikçi Dizini"); dirBtn.type="button"; dirBtn.id="tm-open-directory";
      dirBtn.style.margin="0 0 12px";
      dirBtn.addEventListener("click", function(){ navigate("directory"); });
      suppliersView.insertBefore(dirBtn, suppliersView.firstChild);
    }
    var directoryView = document.getElementById("directory-view");
    if(directoryView && !document.getElementById("tm-back-suppliers")){
      var back = mk("button","tm-btn tm-btn-outline","← Tedarikçilerime dön"); back.type="button"; back.id="tm-back-suppliers"; back.style.margin="0 0 12px";
      back.addEventListener("click", function(){ navigate("suppliers"); });
      directoryView.insertBefore(back, directoryView.firstChild);
    }
    // Durum filtresi: karar bekleyen seçeneği
    var statusSel = document.getElementById("rfq-status-filter");
    if(statusSel && !statusSel.querySelector('option[value="decision"]')){
      var opt=document.createElement("option"); opt.value="decision"; opt.textContent="Karar bekleyen"; statusSel.appendChild(opt);
    }
    var listCard = document.getElementById("rfq-list-card");
    if(listCard && !document.getElementById("tm-filter-chips")){
      var chips = mk("div","tm-filter-chips"); chips.id="tm-filter-chips";
      [["","Tümü"],["open","Aktif"],["decision","Karar Bekleyen"],["awarded","Onaylanan"]].forEach(function(pair){
        var b=mk("button","tm-filter-chip"+(pair[0]===""?" active":""),pair[1]); b.type="button"; b.dataset.tmFilter=pair[0];
        b.addEventListener("click", function(){
          if(!statusSel) return;
          statusSel.value=pair[0];
          statusSel.dispatchEvent(new Event("input",{bubbles:true}));
          syncChips();
        });
        chips.appendChild(b);
      });
      var h2 = listCard.querySelector("h2");
      if(h2 && h2.nextSibling) listCard.insertBefore(chips,h2.nextSibling); else listCard.insertBefore(chips,listCard.firstChild);
      if(statusSel) statusSel.addEventListener("input", syncChips);
    }
    var gs = document.getElementById("tm-global-search");
    if(gs) gs.addEventListener("input", function(){
      var local=document.getElementById("rfq-search"); if(local) local.value=this.value;
      if(state.view!=="rfqs") navigate("rfqs");
      if(typeof renderRfqList==="function") renderRfqList();
    });
    var newBtnEl = document.getElementById("tm-new-rfq-btn");
    if(newBtnEl) newBtnEl.addEventListener("click", function(){
      navigate("rfqs");
      setTimeout(function(){ var t=document.getElementById("rfq_title"); if(t){ try{t.scrollIntoView({behavior:"smooth",block:"center"});}catch(e){} t.focus(); } }, 80);
    });
    document.querySelectorAll("[data-tm-nav]").forEach(function(b){ b.addEventListener("click", function(e){ e.preventDefault(); navigate(b.dataset.tmNav); }); });
  }

  function syncChips(){
    var sel=document.getElementById("rfq-status-filter"); var v=sel?sel.value:"";
    document.querySelectorAll(".tm-filter-chip").forEach(function(c){ c.classList.toggle("active", (c.dataset.tmFilter||"")===v); });
  }
  function setActive(view){
    var navKey = view==="directory" ? "suppliers" : view;
    document.querySelectorAll("#tm-sidebar [data-tm-nav], #tm-bottom-nav [data-tm-nav]").forEach(function(b){
      b.classList.toggle("active", b.dataset.tmNav===navKey);
    });
  }
  function navigate(view){
    var map={overview:"overview-view",rfqs:"rfqs-view",suppliers:"suppliers-view",directory:"directory-view",settings:"settings-view"};
    if(!map[view]) view="overview";
    state.view=view;
    Object.keys(map).forEach(function(k){ var n=document.getElementById(map[k]); if(n) n.hidden = (k!==view); });
    setActive(view);
    var titles={overview:"Genel Bakış",rfqs:"Taleplerim (RFQ)",suppliers:"Tedarikçilerim",directory:"Tedarikçi Dizini",settings:"Hesap & Ayarlar"};
    txt("tm-page-title", titles[view]||"TeklifOfisi");
    try{ window.scrollTo({top:0,behavior:"smooth"}); }catch(e){ window.scrollTo(0,0); }
    if(view==="overview") loadOverview();
    if(view==="directory" && typeof loadDirectory==="function") loadDirectory();
    if(view==="rfqs" && typeof loadRfqs==="function") loadRfqs().catch(function(){});
    if(view==="suppliers" && typeof loadSuppliers==="function") loadSuppliers().catch(function(){});
  }
  async function loadOverview(){
    try{
      var d=await api("/kobi/overview-stats");
      txt("tm-kpi-active", fmtInt(d.active_rfqs));
      txt("tm-kpi-quotes", fmtInt(d.quotes_total));
      txt("tm-kpi-quotes-sub", "son 30 gün: "+fmtInt(d.quotes_last_30_days)+" · toplam: "+fmtInt(d.quotes_total));
      txt("tm-kpi-awards", fmtInt(d.awards));
      txt("tm-kpi-response", "%"+(Number(d.response_rate)||0).toLocaleString("tr-TR"));
      txt("tm-kpi-response-sub", fmtInt(d.respondents)+" / "+fmtInt(d.invitations)+" davet");
      var list=document.getElementById("tm-recent-list"); if(!list) return;
      list.innerHTML="";
      var acts=d.recent_activity||[];
      if(!acts.length){ list.appendChild(mk("p","muted","Henüz bir hareket yok. İlk talebinizi oluşturduğunuzda burada görünecek.")); return; }
      acts.slice(0,8).forEach(function(a){
        var row=mk("div","tm-recent-item"); var left=mk("div");
        left.appendChild(mk("strong","",a.title||""));
        left.appendChild(mk("div","muted",a.body||""));
        row.appendChild(left); row.appendChild(mk("div","muted",fmtDate(a.created_at)));
        list.appendChild(row);
      });
    }catch(err){
      var list2=document.getElementById("tm-recent-list"); if(list2){ list2.innerHTML=""; list2.appendChild(mk("p","muted",err.message||"Genel bakış yüklenemedi.")); }
    }
  }
  function syncBadge(){
    var badge=document.getElementById("tm-nav-rfq-badge");
    try{
      var arr = (typeof allRfqs !== "undefined" && allRfqs) ? allRfqs : [];
      var active=arr.filter(function(r){return r.status==="open" && !isRfqExpired(r);}).length;
      if(badge){ badge.textContent=String(active); badge.hidden=active===0; }
    }catch(e){}
  }
  function initShell(){
    buildShell();
    var side=document.getElementById("tm-sidebar"), bottom=document.getElementById("tm-bottom-nav");
    var appView=document.getElementById("app-view");
    var logged=appView && !appView.hidden;
    document.body.classList.toggle("tm-app-ready", !!logged);
    if(side) side.hidden=!logged; if(bottom) bottom.hidden=!logged;
    if(logged){
      if(!state.initialized){
        if(location.hash && location.hash.indexOf("#rfq-")===0) navigate("rfqs"); else navigate("overview");
        state.initialized=true;
      }
      syncBadge();
    } else { state.initialized=false; }
  }
  window.TMV024AfterLoad = function(){ syncBadge(); if(state.view==="overview") loadOverview(); };
  window.TMV024Navigate = navigate;

  // v0.23 nakit görünümünün etiketlerini v0.24 diline yaklaştır
  function polishV023(section){
    var cashBtn=q("#tmv023-cash-tab",section), weightedBtn=q("#tmv023-weighted-tab",section);
    if(weightedBtn){ weightedBtn.classList.add("tm-segment"); weightedBtn.addEventListener("click",function(){ weightedBtn.classList.add("active"); if(cashBtn) cashBtn.classList.remove("active"); }); }
    if(cashBtn){ cashBtn.classList.add("tm-segment"); cashBtn.addEventListener("click",function(){ cashBtn.classList.add("active"); if(weightedBtn) weightedBtn.classList.remove("active"); }); }
    var oldPatron=q("#tmv023-patron-btn",section); if(oldPatron) oldPatron.style.display="none";
    var oldResults=q("#tmv023-cash-results",section); if(oldResults) oldResults.style.display="none";
  }

  function findMatrixBody(section){
    var pane=q("#tmv023-cash-pane",section); if(!pane) return null;
    var body=document.getElementById("tmv024-cash-body");
    if(!body){ body=mk("div"); body.id="tmv024-cash-body"; var res=q("#tmv023-cash-results",pane); if(res && res.parentNode===pane) pane.insertBefore(body,res); else pane.appendChild(body); }
    return body;
  }
  function currentRate(){
    var s=document.getElementById("tmv023-rate-slider");
    var v=s?parseFloat(s.value):4; if(!isFinite(v)) v=4; return v;
  }
  function renderBand(id, section, cash){
    var old=document.getElementById("tmv024-decision-band"); if(old) old.remove();
    if(!cash || !cash.ranked_quotes || !cash.ranked_quotes.length) return;
    var best=cash.ranked_quotes[0];
    var band=mk("div","tm-decision-band"); band.id="tmv024-decision-band";
    var text=mk("span"); text.appendChild(document.createTextNode("Vade dahil en avantajlı: "));
    var name=mk("strong","",best.supplier_name); text.appendChild(name);
    text.appendChild(document.createTextNode(" — "+fmtMoney(best.effective_cost_try)+" TL ("+(best.payment_label||paymentText(best))+", aylık %"+String(cash.monthly_cost_pct).replace(".",",")+" varsayımıyla)"));
    band.appendChild(text);
    var b=mk("button","tm-btn tm-btn-wa","Patron Özeti"); b.type="button"; b.setAttribute("aria-label","Patron Özeti (WhatsApp)");
    b.addEventListener("click",function(){ if(window.TMV023OpenPatron) window.TMV023OpenPatron(id); });
    band.appendChild(b);
    var switchBar=q("#tmv023-view-switch",section);
    if(switchBar && switchBar.parentNode===section) section.insertBefore(band,switchBar); else section.insertBefore(band,section.firstChild);
  }

  function metricRow(label, value){ var row=mk("div","tm-metric-row"); row.appendChild(mk("span","",label)); row.appendChild(mk("strong","",value)); return row; }
  function paymentText(r){
    if(r && r.payment_label) return r.payment_label;
    if(!r) return "";
    if(r.payment_type==="installment" && r.payment_schedule) return "Parçalı: "+r.payment_schedule.map(function(x){return x.days;}).join("/")+" gün";
    return (Number(r.payment_terms_days)||0)===0?"Peşin":(r.payment_terms_days+" gün");
  }
  function shippingText(r){
    if(!r) return "";
    if(r.shipping_label) return r.shipping_label;
    if(r.shipping_type==="excluded_priced") return "Nakliye hariç + "+fmtMoney(r.shipping_cost_try)+" TL (peşin sayıldı)";
    if(r.shipping_type==="buyer_pickup") return "Alıcı teslim alır";
    if(r.shipping_type==="included") return "Nakliye dahil";
    return "Nakliye bilgisi eksik";
  }
  function supplierCell(r, withWinner){
    var wrap=mk("div","tm-supplier-cell");
    wrap.appendChild(document.createTextNode((r.supplier_name||"Tedarikçi")+(withWinner && r.is_awarded ? " · Kazanan" : "")));
    if(r.entered_by_sme){
      var b=mk("span","tm-manual-badge", r.entry_label || "Manuel Girildi");
      b.title="KOBİ tarafından telefon/WhatsApp/e-posta/PDF üzerinden girildi";
      wrap.appendChild(b);
    }
    return wrap;
  }
  function actionButtons(id, qobj, awardedId){
    var wrap=mk("div");
    if(currentRfq && currentRfq.award){
      if(String(awardedId)===String(qobj.quote_id)) wrap.appendChild(mk("span","tm-rfq-status awarded","Onaylandı"));
      else { var fb=mk("button","tm-btn tm-btn-outline","Sonuç Bildir"); fb.type="button"; fb.addEventListener("click",function(){ if(window.TMV023OpenFeedback) window.TMV023OpenFeedback(id,qobj.quote_id); }); wrap.appendChild(fb); }
    } else {
      var ok=mk("button","tm-btn tm-btn-primary","Onayla"); ok.type="button";
      ok.addEventListener("click", async function(){
        if(typeof uiConfirm==="function" && !(await uiConfirm(qobj.supplier_name+" teklifi onaylansın mı? Bu seçimle talep kapanır.",{title:"Teklifi onayla",confirmText:"Onayla"}))) return;
        try{ await api("/rfqs/"+id+"/award",{method:"POST",body:JSON.stringify({quote_id:qobj.quote_id})}); toast("Teklif onaylandı."); if(typeof openRfq==="function") await openRfq(id); }
        catch(err){ alert(err.message||"Onaylanamadı"); }
      });
      var inspect=mk("button","tm-btn tm-btn-outline","İncele"); inspect.type="button";
      inspect.addEventListener("click", function(){
        var wt=q("#tmv023-weighted-tab"); if(wt) wt.click();
        var card=q('#offer-section [data-quote-id="'+qobj.quote_id+'"]'); if(card){ try{card.scrollIntoView({behavior:"smooth",block:"center"});}catch(e){} }
      });
      wrap.appendChild(ok); wrap.appendChild(inspect);
    }
    return wrap;
  }
  function renderCashBody(id, body, cash, quotesRes, scoreRes){
    body.innerHTML="";
    var ranked=cash.ranked_quotes||[], excluded=cash.excluded_quotes||[];
    if(!ranked.length && !excluded.length){ body.appendChild(mk("p","muted","Bu talep için henüz teklif yok.")); return; }
    var quotes={}; (quotesRes.quotes||[]).forEach(function(x){quotes[x.id]=x;});
    var scores={}; (scoreRes.scores||[]).forEach(function(x){scores[x.quote_id]=x.final_score;});
    var awardedId=(currentRfq && currentRfq.award) ? currentRfq.award.quote_id : null;
    if(ranked.length){
      var n=ranked.length;
      var matrix=mk("div","tm-compare-matrix");
      matrix.style.gridTemplateColumns="190px repeat("+n+",minmax(150px,1fr))";
      function mrow(label, cells, isHead, bestIndex){
        var row=mk("div","tm-matrix-row"+(isHead?" tm-matrix-head":""));
        row.appendChild(mk("div","tm-matrix-label",label));
        cells.forEach(function(c,i){
          var cell=mk("div","tm-matrix-cell"+(bestIndex===i?" tm-best":"")); cell.style.textAlign=isHead?"center":"right";
          if(isHead){ cell.style.textAlign="left"; } 
          if(c instanceof Node) cell.appendChild(c); else cell.textContent=c==null?"—":String(c);
          row.appendChild(cell);
        });
        matrix.appendChild(row);
      }
      mrow("Karşılaştırma", ranked.map(function(r){ return supplierCell(r, true); }), true);
      (currentRfq && currentRfq.items ? currentRfq.items : []).forEach(function(it){
        var cells=[], vals=[];
        ranked.forEach(function(r){ var qo=quotes[r.quote_id]; var qi=qo?(qo.items||[]).find(function(x){return x.rfq_item_id===it.id;}):null; cells.push(qi?fmtMoney(qi.unit_price)+" TL":"—"); vals.push(qi?parseFloat(qi.unit_price):Infinity); });
        var best=-1, bv=Infinity; vals.forEach(function(v,i){ if(v<bv){bv=v;best=i;} });
        mrow(it.product_name+" ("+it.quantity+" "+it.unit+")", cells, false, best);
      });
      var bestNom=Math.min.apply(null, ranked.map(function(r){return parseFloat(r.nominal_try);}));
      mrow("Kağıt Üstü Toplam", ranked.map(function(r){return fmtMoney(r.nominal_try)+" TL";}), false, ranked.findIndex(function(r){return parseFloat(r.nominal_try)===bestNom;}));
      var bestPay=Math.max.apply(null, ranked.map(function(r){return Number(r.payment_terms_days)||0;}));
      mrow("Vade", ranked.map(function(r){return paymentText(r);}), false, ranked.findIndex(function(r){return (Number(r.payment_terms_days)||0)===bestPay;}));
      mrow("Nakliye", ranked.map(function(r){return shippingText(r);}), false, -1);
      var bestDel=Math.min.apply(null, ranked.map(function(r){return Number(r.delivery_days)||0;}));
      mrow("Teslim Süresi", ranked.map(function(r){return r.delivery_days+" gün";}), false, ranked.findIndex(function(r){return (Number(r.delivery_days)||0)===bestDel;}));
      var bestEff=Math.min.apply(null, ranked.map(function(r){return parseFloat(r.effective_cost_try);}));
      mrow("Vade Düzeltmeli Nakit Maliyeti", ranked.map(function(r){return fmtMoney(r.effective_cost_try)+" TL";}), false, ranked.findIndex(function(r){return parseFloat(r.effective_cost_try)===bestEff;}));
      var bestAdv=Math.max.apply(null, ranked.map(function(r){return parseFloat(r.cash_advantage_try);}));
      mrow("Vade Avantajı", ranked.map(function(r){return fmtMoney(r.cash_advantage_try)+" TL";}), false, ranked.findIndex(function(r){return parseFloat(r.cash_advantage_try)===bestAdv;}));
      var bestScore=Math.max.apply(null, ranked.map(function(r){var s=scores[r.quote_id]; return s==null?-1:Number(s);}));
      mrow("Sistem Puanı", ranked.map(function(r){var s=scores[r.quote_id]; return s==null?"—":Number(s).toFixed(1);}), false, ranked.findIndex(function(r){var s=scores[r.quote_id]; return s!=null && Number(s)===bestScore;}));
      var actionCells=ranked.map(function(r){ return actionButtons(id,r,awardedId); });
      mrow("Aksiyon", actionCells, false, -1);
      var wrap=mk("div","tm-matrix-wrap"); wrap.appendChild(matrix); body.appendChild(wrap);

      var cards=mk("div","tm-mobile-cards");
      ranked.forEach(function(r){
        var card=mk("div","tm-mobile-card"+(r.is_awarded?" winner":""));
        var head=mk("div","tm-mobile-head"); var left=mk("div");
        left.appendChild(mk("strong","",r.supplier_name));
        if(r.entered_by_sme) left.appendChild(mk("div","tm-manual-badge", r.entry_label || "Manuel Girildi"));
        if(r.is_awarded) left.appendChild(mk("div","tm-mobile-badge","Kazanan"));
        head.appendChild(left); head.appendChild(mk("div","tm-mobile-total",fmtMoney(r.effective_cost_try)+" TL"));
        card.appendChild(head);
        card.appendChild(mk("div","tm-mobile-badge","Vade avantajı: +"+fmtMoney(r.cash_advantage_try)+" TL"));
        card.appendChild(metricRow("Kağıt üstündeki fiyat",fmtMoney(r.nominal_try)+" TL"));
        card.appendChild(metricRow("Vade",paymentText(r)));
        card.appendChild(metricRow("Teslim",r.delivery_days+" gün"));
        card.appendChild(metricRow("Nakliye",shippingText(r)));
        var acts=actionButtons(id,r,awardedId); acts.style.marginTop="8px"; card.appendChild(acts);
        cards.appendChild(card);
      });
      body.appendChild(cards);
    } else {
      body.appendChild(mk("p","muted","Sıralamaya uygun (tam, güncel, nakliye dahil) teklif bulunamadı."));
    }
    var hintBand = null;
    for (var hi = 0; hi < ranked.length; hi++) {
      var hint = ranked[hi] && ranked[hi].negotiation_hint;
      if (hint && hint.text) { hintBand = hint; break; }
    }
    if (hintBand) {
      var band = mk("div", "tm-negotiation-hint");
      band.id = "tmv024-negotiation-hint";
      band.style.cssText = "margin:10px 0 4px;padding:9px 11px;border:1px solid #BFDBFE;border-radius:10px;background:#EFF6FF;color:#1E3A8A;font-size:12px;line-height:1.5;display:flex;gap:7px;align-items:flex-start;flex-wrap:wrap;";
      band.appendChild(mk("strong", "", "Pazarlık İpucu"));
      var hintText = mk("span", "", hintBand.text);
      hintText.style.cssText = "flex:1 1 220px;";
      band.appendChild(hintText);
      body.appendChild(band);
    }
    if(excluded.length){
      var exWrap=mk("div","tm-excluded-section");
      exWrap.appendChild(mk("h4","", "Sıralamaya Dahil Edilmeyen Teklifler ("+excluded.length+")"));
      excluded.forEach(function(x){
        var item=mk("div","tm-excluded-item");
        var exHead=mk("div"); exHead.appendChild(mk("strong","",x.supplier_name));
        if(x.entered_by_sme) exHead.appendChild(mk("span","tm-manual-badge", x.entry_label || "Manuel Girildi"));
        item.appendChild(exHead);
        item.appendChild(mk("div","tm-excluded-label",x.exclusion_label||"Uygun değil"));
        if(currentRfq && currentRfq.award && !x.rejected){ var fb=actionButtons(id,x,awardedId); fb.style.marginTop="8px"; item.appendChild(fb); }
        exWrap.appendChild(item);
      });
      body.appendChild(exWrap);
    }
  }
  function tmLoadCash(id){
    var section=document.getElementById("offer-section"); var body=findMatrixBody(section);
    if(!body) return;
    body.innerHTML="";
    var load=mk("p","muted","Hesaplanıyor..."); body.appendChild(load);
    var rate=currentRate();
    Promise.all([
      api("/rfqs/"+id+"/cash-comparison?monthly_cost_pct="+encodeURIComponent(rate.toFixed(2))),
      api("/rfqs/"+id+"/quotes"),
      api("/rfqs/"+id+"/score")
    ]).then(function(res){ renderCashBody(id,body,res[0],res[1],res[2]); }).catch(function(err){ body.innerHTML=""; body.appendChild(mk("p","muted",err.message||"Hesaplama alınamadı.")); });
  }
  function tmLoadBand(id){
    var section=document.getElementById("offer-section"); if(!section) return;
    var rate=currentRate();
    api("/rfqs/"+id+"/cash-comparison?monthly_cost_pct="+encodeURIComponent(rate.toFixed(2))+"&silent=1").then(function(cash){ renderBand(id,section,cash); }).catch(function(){});
  }
  function initOfferBindings(id){
    var section=document.getElementById("offer-section"); if(!section) return;
    polishV023(section);
    findMatrixBody(section);
    var cashTab=q("#tmv023-cash-tab",section);
    if(cashTab) cashTab.addEventListener("click",function(){ tmLoadCash(id); });
    var slider=q("#tmv023-rate-slider",section);
    if(slider) slider.addEventListener("change",function(){ tmLoadBand(id); if(cashTab && cashTab.classList.contains("active")) tmLoadCash(id); });
    tmLoadBand(id);
    if(cashTab && cashTab.classList.contains("active")) tmLoadCash(id);
  }

  function wrapOfferEnhancer(){
    var orig=window.TMV023EnhanceOffer;
    if(typeof orig!=="function" || orig.__tmv024) return;
    var wrapped=function(id){
      var r=orig.apply(this,arguments);
      try{ initOfferBindings(id); }catch(e){ if(window.console) console.error("v024",e); }
      return r;
    };
    wrapped.__tmv024=true; window.TMV023EnhanceOffer=wrapped;
  }

  // app-view görünürlüğünü izle (showApp / logout)
  function boot(){
    buildShell();
    var appView=document.getElementById("app-view");
    if(appView){
      var mo=new MutationObserver(function(){ initShell(); });
      mo.observe(appView,{attributes:true,attributeFilter:["hidden"]});
    }
    initShell();
    wrapOfferEnhancer();
    // Geçici olarak v0.23 tanımı henüz oluşmadıysa kısa bir deneme yap
    setTimeout(wrapOfferEnhancer, 300);
    setTimeout(function(){ if(!state.bound){ state.bound=true; var app=document.getElementById("app-view"); if(app && !app.hidden) navigate(state.initialized?state.view:"overview"); } }, 50);
  }
  if(document.readyState==="loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
</script>"""


def apply_theme(html: str) -> str:
    """Tasarım token'larını sayfanın </head> kapanışından hemen önce ekler."""
    if "tm-design-tokens" in html or "</head>" not in html:
        return html
    return html.replace("</head>", DESIGN_TOKENS_CSS + "\n</head>", 1)


def apply_kobi_ui(html: str) -> str:
    html = apply_theme(html)
    if "tm-v024-kobi" not in html:
        html = html.replace("</head>", KOBI_CSS + "\n</head>", 1)
    if "tm-v024-script" not in html:
        # Inline rapor şablonlarının içinde de </body> geçebilir; gerçek sayfa
        # kapanışı son </body> olmalıdır.
        idx = html.rfind("</body>")
        if idx != -1:
            html = html[:idx] + KOBI_JS + "\n" + html[idx:]
    return html
