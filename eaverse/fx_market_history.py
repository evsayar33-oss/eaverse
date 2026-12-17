"""Read-only, source-specific FX/metals data intake; not a trade executor.

Historical BID bars are not executable bid/ask round trips. Public rolling
MID bars are a distinct diagnostic source; never splice them into BID history.
"""
from datetime import UTC,datetime,timedelta,time
from zoneinfo import ZoneInfo
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.parse import urlencode
import hashlib,json,math,os
from .fx_metals_preflight import SCOPE,DIVISOR

NY=ZoneInfo("America/New_York")
BASE="https://getmarkethistory.com"
MAX_BODY=4*1024*1024
PAGE=1000
MAX_PAGES=3
MONTHLY_RUN_LIMIT=30000
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        raise ValueError("provider redirect refused")
def request(url,key=None):
    if not (url.startswith(BASE+"/") or url.startswith("https://biquote.io/api/")):
        raise ValueError("unapproved source")
    headers={"User-Agent":"eaverse-fx-research/1.0"}
    if key:
        if not url.startswith(BASE+"/query/v1/"):raise ValueError("credential destination")
        headers["Authorization"]="Bearer "+key
    with build_opener(NoRedirect()).open(Request(url,headers=headers),timeout=35) as f:
        raw=f.read(MAX_BODY+1)
        if not raw or len(raw)>MAX_BODY:raise ValueError("provider body bound")
        return raw,dict((k.lower(),v) for k,v in f.headers.items())

def session(stamp):
    """Provider D1: 17:00 New York open, next-date session, including DST."""
    dt=datetime.fromisoformat(stamp.replace("Z","+00:00"))
    if dt.tzinfo is None:raise ValueError("naive timestamp")
    local=dt.astimezone(NY)
    if local.time()!=time(17) or local.weekday() not in (6,0,1,2,3):
        raise ValueError("not a documented FX session open")
    day=local.date()+timedelta(days=1)
    end=datetime.combine(day,time(17),NY).astimezone(UTC)
    return day,end
def finite(v):return type(v) in (float,int) and math.isfinite(v)
def ohlc(row):
    o,h,l,c=(row[k] for k in ("open","high","low","close"))
    if not all(map(finite,(o,h,l,c))) or not 0<l<=min(o,c)<=max(o,c)<=h:
        raise ValueError("invalid OHLC")
def latest_expected(now):
    if now.tzinfo is None:raise ValueError("aware clock required")
    t=now.astimezone(NY)-timedelta(minutes=90)
    day=t.date() if t.time()>=time(17) else t.date()-timedelta(days=1)
    while day.weekday()>=5:day-=timedelta(days=1)
    return day
def validate_bid(rows,symbol,now):
    days=[];open_count=0;gap_count=0
    for row in rows:
        if row.get("symbol")!=symbol:raise ValueError("instrument mismatch")
        day,end=session(row["timestamp"])
        if end>now.astimezone(UTC)-timedelta(minutes=90):open_count+=1;continue
        if days and day<=days[-1]:raise ValueError("duplicate or unordered session")
        ohlc(row)
        if not finite(row.get("volume")) or row["volume"]<0:raise ValueError("invalid volume")
        if row.get("is_gap") is not False or row.get("gap_fill_method")!=0:gap_count+=1
        days.append(day)
    if not days:raise ValueError("no completed sessions")
    gaps=[];d=days[0];known=set(days)
    while d<=days[-1]:
        if d.weekday()<5 and d not in known:gaps.append(d.isoformat())
        d+=timedelta(days=1)
    return {"rows":len(days),"first":days[0].isoformat(),"last":days[-1].isoformat(),
        "expected_completed_session":latest_expected(now).isoformat(),"latest_present":days[-1]==latest_expected(now),
        "weekday_gaps_requires_calendar_review":gaps,"provider_gap_rows":gap_count,"open_rows_excluded":open_count,
        "price_side":"BID","volume_semantics":"source-specific quote/volume field; not centralized turnover",
        "execution_ready":False,"production_ready":False}
def cost_estimate(symbol,now,fetch=request):
    start=(now.date()-timedelta(days=1096)).isoformat();end=now.date().isoformat()
    query=urlencode({"timeframe":"1d","start":start,"end":end,"limit":PAGE,"tz":"exchange"})
    raw,_=fetch(f"{BASE}/api/v1/fx/history/{symbol}/cost?{query}")
    d=json.loads(raw)
    if type(d.get("rows")) is not int or type(d.get("bars_charged")) is not int or not 0<d["rows"]<=1097 or not 0<d["bars_charged"]<=2000:
        raise ValueError("invalid cost estimate")
    return {"start":start,"end":end,"advertised_rows":d["rows"],"advertised_bars_charged":d["bars_charged"],"status":"CATALOG_ONLY","production_ready":False}
LOCAL_MONTH_CAP=250000

def free_balance(key,fetch=request):
    """Provider cap is optional. Bound the observed key's monthly consumption
    locally when absent, and never permit purchased credits or payment flows."""
    raw,_=fetch(BASE+"/query/v1/balance",key);d=json.loads(raw)
    if type(d.get("paid_bars")) is not int or d["paid_bars"]!=0 or type(d.get("free_bars")) is not int or d["free_bars"]<0 or "1h" not in d.get("free_timeframes",[]):
        raise ValueError("free-only balance not proven")
    k=d.get("key") or {};cap=k.get("monthly_cap");used=k.get("month_bars")
    if "monthly_cap" not in k or type(used) is not int or used<0 or (cap is not None and (type(cap) is not int or cap<=0)):
        raise ValueError("bounded monthly key cap not proven")
    effective=min(LOCAL_MONTH_CAP,cap) if cap is not None else LOCAL_MONTH_CAP
    return max(0,min(d["free_bars"],effective-used))

def history(symbol,now,key,fetch=request):
    if symbol not in DIVISOR or not key:raise ValueError("symbol or key missing")
    quote=cost_estimate(symbol,now,fetch)
    if free_balance(key,fetch)<quote["advertised_bars_charged"]+PAGE:raise ValueError("free balance insufficient")
    params={"start":quote["start"],"end":quote["end"],"limit":PAGE,"tz":"exchange","format":"jsonl"}
    rows=[];receipts=[];cursor=None;seen=set();charged=0
    for _ in range(MAX_PAGES):
        q={**params,**({"cursor":cursor} if cursor else {})}
        if free_balance(key,fetch)<PAGE:raise ValueError("free balance insufficient")
        raw,h=fetch(f"{BASE}/query/v1/bars/fx/history/{symbol}/1d?"+urlencode(q),key)
        page=[json.loads(line) for line in raw.splitlines() if line.strip()]
        n=int(h["x-row-count"]);cost=int(h["x-bars-charged"])
        if n!=len(page) or not 0<=n<=PAGE or not 0<=cost<=PAGE or int(h["x-bars-paid-remaining"])!=0 or "x-limit-clamped" in h:
            raise ValueError("provider receipt mismatch")
        if not h.get("x-session","").endswith("America/New_York 17:00"):
            raise ValueError("provider session header mismatch")
        charged+=cost
        if charged>3000:raise ValueError("per-instrument free quota bound")
        rows+=page
        receipts.append({"sha256":hashlib.sha256(raw).hexdigest(),"rows":n,"bars_charged":cost,"session":h["x-session"],"data_through":h.get("x-data-through")})
        cursor=h.get("x-next-cursor")
        if not cursor:break
        if cursor in seen:raise ValueError("cursor repeated")
        seen.add(cursor)
    else:raise ValueError("bounded pagination incomplete")
    if len(rows)!=quote["advertised_rows"]:raise ValueError("catalog/data count changed")
    result=validate_bid(rows,symbol,now)
    result.update(status="HISTORICAL_BID_OBSERVED",receipts=receipts,bars_charged=charged,
                  full_history_sample=result["rows"]>=600,independent_source=False)
    return result
def mid_preview(symbol,now,fetch=request):
    raw,_=fetch(f"https://biquote.io/api/{symbol}/ohlc?interval=1d&limit=500")
    d=json.loads(raw)
    if d.get("symbol")!=symbol or d.get("interval")!="1d" or not 0<len(d.get("bars",[]))<=501:
        raise ValueError("mid preview identity or length")
    dates=[]
    for row in d["bars"]:
        if row.get("isOpen") is not False:continue
        stamp=datetime.fromisoformat(row["openTime"].replace("Z","+00:00"))
        if stamp.tzinfo is None or stamp+timedelta(days=1)>now.astimezone(UTC):continue
        ohlc(row);dates.append(stamp)
    if not dates or len(dates)!=len(set(dates)):raise ValueError("invalid mid preview times")
    return {"status":"ROLLING_MID_ONLY","rows":len(dates),"first":min(dates).isoformat(),"last":max(dates).isoformat(),
        "source_sha256":hashlib.sha256(raw).hexdigest(),"price_side":"MID","upstream_mixed":True,"production_ready":False}
SAFE_ERRORS=["unapproved source","credential destination","provider body bound","provider redirect refused","naive timestamp","not a documented FX session open","aware clock required","instrument mismatch","duplicate or unordered session","invalid OHLC","invalid volume","no completed sessions","invalid cost estimate","free-only balance not proven","bounded monthly key cap not proven","symbol or key missing","free balance insufficient","provider receipt mismatch","provider session header mismatch","per-instrument free quota bound","cursor repeated","bounded pagination incomplete","catalog/data count changed"]
def failure_status(exc):
    # Only static, locally authored messages may appear in public logs.
    from urllib.error import HTTPError
    out={"status":"UNVERIFIED","error_type":type(exc).__name__}
    if type(exc) is ValueError and str(exc) in SAFE_ERRORS:out["reason"]=str(exc)
    if isinstance(exc,HTTPError):out["http_status"]=exc.code
    return out

def balance_diagnostic(key,fetch=request):
    raw,_=fetch(BASE+"/query/v1/balance",key);d=json.loads(raw);k=d.get("key") or {}
    # Emit booleans only, never raw provider response, key identifier or account data.
    free=d.get("free_bars");paid=d.get("paid_bars");cap=k.get("monthly_cap");used=k.get("month_bars")
    return {"paid_zero":type(paid) is int and paid==0,"free_at_least_2000":type(free) is int and free>=2000,
            "free_hour_supported":"1h" in (d.get("free_timeframes") or []),
            "cap_configured":type(cap) is int,"cap_at_most_250000":type(cap) is int and 0<cap<=250000,
            "cap_remaining_at_least_2000":type(cap) is int and type(used) is int and cap-used>=2000,
            "provider_cap_optional_local_bound": "monthly_cap" in k and (cap is None or type(cap) is int and cap>0),
            "effective_cap_remaining_at_least_2000":type(used) is int and used>=0 and "monthly_cap" in k and (cap is None or type(cap) is int and cap>0) and min(LOCAL_MONTH_CAP,cap if cap is not None else LOCAL_MONTH_CAP)-used>=2000}

def main():
    now=datetime.now(UTC);key=os.getenv("MARKET_HISTORY_API_KEY");results={};charged=0
    balance=None
    if key:
        try:balance=balance_diagnostic(key)
        except Exception as e:balance=failure_status(e)
    print("FX_BALANCE_DIAGNOSTIC "+json.dumps({"key_configured":bool(key),"checks":balance},sort_keys=True),flush=True)
    ready=bool(key) and isinstance(balance,dict) and all(balance.get(k) is True for k in ("paid_zero","free_at_least_2000","free_hour_supported","provider_cap_optional_local_bound","effective_cap_remaining_at_least_2000"))
    for group in SCOPE.values():
        for symbol in group:
            item={}
            try:item["catalog"]=cost_estimate(symbol,now)
            except Exception as e:item["catalog"]={"status":"UNAVAILABLE","error_type":type(e).__name__}
            try:item["mid_preview"]=mid_preview(symbol,now)
            except Exception as e:item["mid_preview"]={"status":"UNAVAILABLE","error_type":type(e).__name__}
            if not key:item["history"]={"status":"FREE_ACCOUNT_KEY_REQUIRED"}
            elif not ready:item["history"]={"status":"FREE_BALANCE_OR_CAP_UNVERIFIED"}
            elif charged+3000>MONTHLY_RUN_LIMIT:item["history"]={"status":"RUN_QUOTA_BOUND"}
            else:
                try:
                    if charged:
                        # Free-plan billed requests are intentionally serial and paced.
                        import time
                        time.sleep(25)
                    item["history"]=history(symbol,now,key)
                    charged+=item["history"]["bars_charged"]
                except Exception as e:
                    # Never expose credentials, raw response, or request objects.
                    item["history"]=failure_status(e)
                    charged+=3000
                    # Stop after the first keyed failure: no repeated uncertain billing or access retry.
                    ready=False
            results[symbol]=item
    print("FX_SOURCE_CONTRACT "+json.dumps({"time":now.isoformat(),"results":results,"run_quota_upper_bound_used":charged,
            "production_ready":False,"scope_changed":False,"paid_purchase_allowed":False},sort_keys=True),flush=True)
if __name__=="__main__":main()
