"""TeklifMotoru v0.26.4 — tek Europe/Istanbul tarih/saat yardımcısı.

Bütün sayfalar aynı istemci yardımcısını kullanır. Yardımcı, API'den gelen
naive UTC ISO değerlerini UTC kabul eder ve gösterimi her tarayıcı saat
diliminden bağımsız olarak Europe/Istanbul'a çevirir.
"""

TIME_JS = r"""<script id="tm-v0264-time">
(function(){
  "use strict";
  if(window.TMTime) return;
  var TZ="Europe/Istanbul";
  var formatter=new Intl.DateTimeFormat("tr-TR",{
    timeZone:TZ,year:"numeric",month:"2-digit",day:"2-digit",
    hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"
  });
  function pad(n){ return String(n).padStart(2,"0"); }
  function parse(value){
    if(value===null || value===undefined || value==="") return null;
    if(value instanceof Date) return isNaN(value.getTime())?null:value;
    var s=String(value).trim();
    if(/^\d{4}-\d{2}-\d{2}$/.test(s)) s+="T00:00:00+03:00";
    else if(s.indexOf("T")>0 && !/[zZ]$|[+-]\d{2}:?\d{2}$/.test(s)) s+="Z";
    var d=new Date(s);
    return isNaN(d.getTime())?null:d;
  }
  function parts(value){
    var d=parse(value); if(!d) return null;
    var out={};
    formatter.formatToParts(d).forEach(function(p){ if(p.type!=="literal") out[p.type]=p.value; });
    return {year:out.year,month:out.month,day:out.day,hour:out.hour,minute:out.minute,second:out.second};
  }
  function fmtDate(value){
    var p=parts(value); return p?(pad(p.day)+"."+pad(p.month)+"."+p.year):"";
  }
  function fmtTime(value){
    var p=parts(value); return p?(pad(p.hour)+":"+pad(p.minute)):"";
  }
  function fmtDateTime(value){
    var p=parts(value); return p?(pad(p.day)+"."+pad(p.month)+"."+p.year+" "+pad(p.hour)+":"+pad(p.minute)):"";
  }
  function toInputDate(value){
    var p=parts(value); return p?(p.year+"-"+pad(p.month)+"-"+pad(p.day)):"";
  }
  function toInputDateTime(value){
    var p=parts(value); return p?(p.year+"-"+pad(p.month)+"-"+pad(p.day)+"T"+pad(p.hour)+":"+pad(p.minute)):"";
  }
  function fromInputDateTime(value){
    if(!value) return null;
    var s=String(value).trim();
    if(!/[zZ]$|[+-]\d{2}:?\d{2}$/.test(s)) s+="+03:00";
    var d=new Date(s); return isNaN(d.getTime())?null:d;
  }
  function today(){
    var p=parts(new Date()); return p?(p.year+"-"+pad(p.month)+"-"+pad(p.day)):"";
  }
  function addDays(value,days){
    var d=parse(value);
    if(!d) return null;
    return new Date(d.getTime()+Number(days||0)*86400000);
  }
  function addDateDays(dateStr,days){
    var m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(String(dateStr||""));
    if(!m) return "";
    var d=new Date(Date.UTC(Number(m[1]),Number(m[2])-1,Number(m[3])+Number(days||0)));
    return d.getUTCFullYear()+"-"+pad(d.getUTCMonth()+1)+"-"+pad(d.getUTCDate());
  }
  window.TMTime={
    TZ:TZ, parse:parse, parts:parts,
    fmtDate:fmtDate, fmtTime:fmtTime, fmtDateTime:fmtDateTime,
    toInputDate:toInputDate, toInputDateTime:toInputDateTime,
    fromInputDateTime:fromInputDateTime, today:today,
    addDays:addDays, addDateDays:addDateDays
  };
})();
</script>"""


def apply_time_ui(html: str) -> str:
    """Ortak saat yardımcısını tüm HTML sayfalarına bir kez ekler."""
    if 'id="tm-v0264-time"' in html:
        return html
    if "</head>" in html:
        return html.replace("</head>", TIME_JS + "\n</head>", 1)
    return html
