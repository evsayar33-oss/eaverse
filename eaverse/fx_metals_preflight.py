"""Research-only FX/metals data preflight; never a live execution feed.

Dukascopy's annual UTC BID/ASK daily files. Volume is venue-specific,
not centralized FX turnover. No synthesized bars or proxy substitutions.
Production activation requires the equity handoff and a separate verified
calendar, USD accounting, financing/spread and engine compatibility review.
"""
from datetime import UTC,datetime,timedelta
import hashlib,json,lzma,math,struct
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError

SCOPE={"FOREX":("EURUSD","GBPUSD","USDJPY","USDCHF","USDCAD","AUDUSD","NZDUSD"),
       "METALS":("XAUUSD","XAGUSD")}
ACTIVE_TARGET=("CRYPTO","FOREX","METALS")
RETIRING=("US","BIST")
DIVISOR={**{s:100000 for s in SCOPE["FOREX"]},"USDJPY":1000,"XAUUSD":1000,"XAGUSD":1000}
BASE="https://datafeed.dukascopy.com/datafeed"
LIMIT=2*1024*1024
FMT=struct.Struct(">IIIIIf")
def url(symbol,year,side):
    if symbol not in DIVISOR or side not in ("BID","ASK") or not 2000<=year<=2100:raise ValueError("unapproved instrument/year/side")
    return f"{BASE}/{symbol}/{year}/{side}_candles_day_1.bi5"
def read(address):
    with urlopen(Request(address,headers={"User-Agent":"eaverse-research-preflight/1.0"}),timeout=15) as f:
        b=f.read(LIMIT+1)
    if not 0<len(b)<=LIMIT:raise ValueError("empty or oversized provider file")
    return b
def decode(blob,symbol,year,now):
    if now.tzinfo is None:raise ValueError("UTC clock required")
    dec=lzma.LZMADecompressor()
    raw=dec.decompress(blob,max_length=LIMIT+1)
    if not dec.eof or dec.unused_data or len(raw)>LIMIT or not raw or len(raw)%FMT.size:
        raise ValueError("invalid bounded daily candle file")
    origin=datetime(year,1,1,tzinfo=UTC);end=datetime(year+1,1,1,tzinfo=UTC)
    out={};inactive=[];previous=-1
    completed=(now.astimezone(UTC)-timedelta(minutes=90)).replace(hour=0,minute=0,second=0,microsecond=0)
    for offset,op,close,low,high,vol in FMT.iter_unpack(raw):
        stamp=origin+timedelta(seconds=offset)
        if offset<=previous or offset%86400 or stamp>=end:raise ValueError("unordered, duplicate or invalid UTC date")
        previous=offset
        if stamp>=completed:continue
        if not math.isfinite(vol) or vol<0:raise ValueError("invalid venue volume")
        if not 0<low<=min(op,close)<=max(op,close)<=high:raise ValueError("invalid OHLC")
        if vol==0:
            if not op==close==low==high:raise ValueError("zero-volume moving bar")
            inactive.append(stamp.date().isoformat());continue
        div=DIVISOR[symbol]
        out[stamp.date().isoformat()]=(op/div,high/div,low/div,close/div,vol)
    return out,inactive
def inspect(symbol,now,reader=read,years=3):
    all_bars={};files=[]
    for side in ("BID","ASK"):
        bars={};inactive=[]
        for year in range(now.year-years+1,now.year+1):
            address=url(symbol,year,side);raw=reader(address)
            rows,closed=decode(raw,symbol,year,now)
            if set(bars)&set(rows):raise ValueError("duplicate year history")
            bars.update(rows);inactive+=closed
            files.append({"side":side,"year":year,"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw),"url":address})
        all_bars[side]=bars
    bid,ask=all_bars["BID"],all_bars["ASK"]
    if not bid or set(bid)!=set(ask):raise ValueError("bid/ask daily session mismatch")
    days=sorted(bid)
    if any(ask[d][3]<bid[d][3] for d in days):raise ValueError("negative observed closing spread")
    start=datetime.fromisoformat(days[0]);last=datetime.fromisoformat(days[-1])
    missing=[]
    day=start
    while day<=last:
        if day.weekday()<5 and day.date().isoformat() not in bid:missing.append(day.date().isoformat())
        day+=timedelta(days=1)
    latest=(now.astimezone(UTC)-timedelta(minutes=90)).date()-timedelta(days=1)
    while latest.weekday()>=5:latest-=timedelta(days=1)
    return {"symbol":symbol,"daily_rows":len(days),"first":days[0],"last":days[-1],
            "latest_weekday":latest.isoformat(),"latest_weekday_present":latest.isoformat() in bid,
            "missing_weekdays_requires_calendar_review":missing,
            "closing_spread_bps_latest":10000*(ask[days[-1]][3]-bid[days[-1]][3])/bid[days[-1]][3],
            "price_side":"BID/ASK separate","volume":"Dukascopy venue volume only","files":files,
            "status":"SOURCE_OBSERVED_RESEARCH_ONLY","production_ready":False}
def market_history_preview(symbol,now,reader=read):
    """Documented free 100-bar sample, not a full source or an execution feed.

    No pagination or paid endpoint. No use of preview bars as substitutes
    for missing Dukascopy rows. Provider lineage is not independently proven.
    """
    if symbol not in DIVISOR:raise ValueError("unapproved symbol")
    address=f"https://getmarkethistory.com/api/v1/bars/fx/history/{symbol}/1d"
    payload=reader(address)
    rows=[json.loads(line) for line in payload.decode("utf-8").splitlines() if line.strip()]
    if not 0<len(rows)<=100:raise ValueError("invalid documented preview length")
    dates=[];gaps=0
    for row in rows:
        if row.get("symbol")!=symbol:raise ValueError("wrong instrument")
        stamp=datetime.fromisoformat(row["timestamp"].replace("Z","+00:00"))
        if stamp.tzinfo is None or stamp+timedelta(days=1)>now:continue
        if dates and stamp<=dates[-1]:raise ValueError("unordered or duplicate provider timestamp")
        o,h,l,c,v=(row[k] for k in ("open","high","low","close","volume"))
        if any(type(x) not in (int,float) or not math.isfinite(x) for x in (o,h,l,c,v)) or not 0<l<=min(o,c)<=max(o,c)<=h or v<0:
            raise ValueError("invalid provider OHLCV")
        if row.get("is_gap") is not False or row.get("gap_fill_method")!=0:gaps+=1
        dates.append(stamp)
    if not dates:raise ValueError("no completed preview")
    return {"status":"PREVIEW_ONLY","rows":len(dates),"first":dates[0].isoformat(),"last":dates[-1].isoformat(),
        "provider_gap_rows":gaps,"price_side":"BID","source_sha256":hashlib.sha256(payload).hexdigest(),
        "source_url":address,"production_ready":False,"independent_upstream_proven":False}


def bounded_transport_probe(symbol,now):
    # Previous direct endpoint failed with timeout/reset, not access denial.
    # This alternative public provider hostname is tried once for a closed year.
    # Never imitate browser credentials, evade a challenge, or retry a denial.
    address=url(symbol,now.year-1,"BID").replace("https://datafeed.dukascopy.com/","https://www.dukascopy.com/")
    raw=read(address)
    rows,_=decode(raw,symbol,now.year-1,now)
    if not rows:raise ValueError("no closed-year data")
    return {"status":"TRANSPORT_SAMPLE_ONLY","rows":len(rows),"first":min(rows),"last":max(rows),
        "source_sha256":hashlib.sha256(raw).hexdigest(),"source_url":address,"production_ready":False}


def main():
    now=datetime.now(UTC);results={}
    transport={}
    try:transport=bounded_transport_probe("EURUSD",now)
    except (OSError,ValueError,lzma.LZMAError) as exc:transport={"status":"UNAVAILABLE","error":str(exc)[:180]}
    previews={}
    for symbols in SCOPE.values():
        for symbol in symbols:
            try:previews[symbol]=market_history_preview(symbol,now)
            except (OSError,ValueError,TypeError,KeyError) as exc:previews[symbol]={"status":"UNAVAILABLE","error":str(exc)[:180]}
    print("FX_METALS_ALTERNATIVE_PROOF "+json.dumps({"time":now.isoformat(),"transport":transport,"previews":previews,
          "production_ready":False,"full_history_verified":False},sort_keys=True),flush=True)
    for symbols in SCOPE.values():
        for symbol in symbols:
            try:results[symbol]=inspect(symbol,now)
            except (OSError,ValueError,lzma.LZMAError,URLError,HTTPError) as exc:
                results[symbol]={"status":"SOURCE_UNAVAILABLE_OR_INVALID","error":f"{type(exc).__name__}: {exc}"[:300],"production_ready":False}
    print("FX_METALS_PREFLIGHT "+json.dumps({"time":now.isoformat(),"requested_scope":ACTIVE_TARGET,"retiring":RETIRING,"results":results,"production_changed":False},sort_keys=True),flush=True)
    if not all(r.get("daily_rows",0)>=600 and r.get("latest_weekday_present") for r in results.values()):
        raise SystemExit("source coverage incomplete: keep production unchanged")
if __name__=="__main__":main()
