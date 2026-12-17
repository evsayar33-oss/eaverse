"""Independent reference/sample probes. No price substitution or raw redistribution."""
from datetime import UTC,date,datetime,timedelta,timezone
from decimal import Decimal
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError
import csv,gzip,hashlib,io,json,math,re,xml.etree.ElementTree as ET
from pathlib import Path
from .fx_metals_preflight import SCOPE

ECB="https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
FXCM="https://candledata.fxcorporate.com/D1/"
FXCM_SYMBOLS=("EURUSD","GBPUSD","USDJPY","USDCHF","USDCAD","NZDUSD")
SYMBOLS=tuple(s for group in SCOPE.values() for s in group)
FIXED_EST=timezone(timedelta(hours=-5))
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError("redirect refused")
def read(url,max_bytes=2*1024*1024):
    if url!=ECB and not re.fullmatch(re.escape(FXCM)+r"(EURUSD|GBPUSD|USDJPY|USDCHF|USDCAD|NZDUSD)/2020\.csv\.gz",url):
        raise ValueError("unapproved public source")
    with build_opener(NoRedirect()).open(Request(url,headers={"User-Agent":"eaverse-source-proof/1.0"}),timeout=15) as f:
        raw=f.read(max_bytes+1)
    if not 0<len(raw)<=max_bytes:raise ValueError("response size")
    return raw
def reference_rows(raw,now):
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():raise ValueError("XML declaration refused")
    if now.tzinfo is None:raise ValueError("aware clock required")
    root=ET.fromstring(raw);out={}
    needed={"USD","GBP","JPY","CHF","CAD","AUD","NZD"}
    for node in root.iter():
        if "time" not in node.attrib:continue
        day=date.fromisoformat(node.attrib["time"])
        # Previous calendar dates only: this is not a vintage publication clock.
        if day>=now.astimezone(UTC).date():continue
        if day in out:raise ValueError("duplicate reference date")
        rates={}
        for child in node:
            cur=child.attrib.get("currency")
            if cur in needed:
                if cur in rates:raise ValueError("duplicate currency")
                val=Decimal(child.attrib["rate"])
                if not val.is_finite() or val<=0:raise ValueError("invalid reference")
                rates[cur]=val
        if set(rates)!=needed:raise ValueError("incomplete reference date")
        rates["EUR"]=Decimal(1)
        out[day]={s:str(rates[s[3:]]/rates[s[:3]]) for s in SCOPE["FOREX"]}
    if not out:raise ValueError("no completed reference dates")
    return out
def reference_probe(now,fetch=read):
    raw=fetch(ECB);rows=reference_rows(raw,now);days=sorted(rows)
    return {"source":"ECB","price_side":"REFERENCE_NOT_EXECUTABLE","rows_per_fx_symbol":len(days),
            "symbols":list(SCOPE["FOREX"]),"first":days[0].isoformat(),"last":days[-1].isoformat(),
            "source_sha256":hashlib.sha256(raw).hexdigest(),"not_ny_close":True,
            "metals_available":False,"production_ready":False}
def sample_probe(symbol,fetch=read):
    if symbol not in FXCM_SYMBOLS:raise ValueError("not in documented sample")
    url=f"{FXCM}{symbol}/2020.csv.gz";raw=fetch(url)
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
        body=gz.read(8*1024*1024+1)
    if len(body)>8*1024*1024:raise ValueError("unpacked sample bound")
    reader=csv.DictReader(io.StringIO(body.decode("utf-8-sig")));header=reader.fieldnames or []
    cols={re.sub(r"[^a-z]","",k.lower()):k for k in header}
    required={"datetime","bidopen","bidhigh","bidlow","bidclose","askopen","askhigh","asklow","askclose"}
    if not required<=cols.keys():raise ValueError("unverified FXCM sample schema")
    days=[];spreads=[]
    for row in reader:
        ts=datetime.fromisoformat(row[cols["datetime"]].strip().replace("Z","+00:00"))
        if ts.tzinfo is None:ts=ts.replace(tzinfo=UTC) # source documents UTC
        ts=ts.astimezone(UTC)
        if ts.year!=2020 or (days and ts<=days[-1]):raise ValueError("sample time")
        for side in ("bid","ask"):
            o,h,l,c=(float(row[cols[side+k]]) for k in ("open","high","low","close"))
            if not all(map(math.isfinite,(o,h,l,c))) or not 0<l<=min(o,c)<=max(o,c)<=h:raise ValueError("sample OHLC")
        bid=float(row[cols["bidclose"]]);ask=float(row[cols["askclose"]])
        if ask<bid:raise ValueError("negative sample spread")
        spreads.append((ask/bid-1)*10000);days.append(ts)
    if not 0<len(days)<=370:raise ValueError("sample count")
    return {"source":"FXCM","status":"HISTORICAL_INDICATIVE_SAMPLE_ONLY","rows":len(days),
            "first":days[0].isoformat(),"last":days[-1].isoformat(),"price_side":"BID_ASK",
            "mean_close_spread_bps":sum(spreads)/len(spreads),"source_sha256":hashlib.sha256(raw).hexdigest(),
            "production_ready":False}
def histdata_rows(path,now):
    """Local authorized Generic ASCII M1 or tick CSV, no FTP/login automation.

    Returns exact UTC observations. Source filename and timezone are enforced;
    gaps are not filled. No public raw data upload.
    """
    if now.tzinfo is None:raise ValueError("aware clock")
    p=Path(path);m=re.fullmatch(r"DAT_ASCII_([A-Z]{6})_(M1|T)_([0-9]{6})\.csv",p.name)
    if not m or m[1] not in SYMBOLS or not 0<p.stat().st_size<=512*1024*1024:raise ValueError("file identity/size")
    symbol,kind,month=m.groups();previous=None
    with p.open(encoding="ascii",newline="") as src:
        for i,row in enumerate(csv.reader(src,delimiter=";" if kind=="M1" else ",")):
            if i>=10000000:raise ValueError("row cap")
            if len(row)!=(6 if kind=="M1" else 4) or row[0][:6]!=month:raise ValueError("record shape/month")
            pattern="%Y%m%d %H%M%S" if kind=="M1" else "%Y%m%d %H%M%S%f"
            t=datetime.strptime(row[0],pattern).replace(tzinfo=FIXED_EST).astimezone(UTC)
            if previous is not None and (t<previous or (kind=="M1" and t==previous)):raise ValueError("time order")
            if t>=now.astimezone(UTC) or (kind=="M1" and (t.second or t.microsecond or t+timedelta(minutes=1)>now)):raise ValueError("incomplete time")
            v=tuple(float(x) for x in row[1:])
            if not all(map(math.isfinite,v)) or v[-1]<0:raise ValueError("bad value")
            if kind=="M1":
                o,h,l,c,_=v
                if not 0<l<=min(o,c)<=max(o,c)<=h:raise ValueError("bad OHLC")
            elif not 0<v[0]<=v[1]:raise ValueError("crossed quote")
            previous=t
            yield t,v
def status(exc):
    return {"status":"UNAVAILABLE","error_type":type(exc).__name__,**({"http_status":exc.code} if isinstance(exc,HTTPError) else {})}
def main():
    now=datetime.now(UTC)
    try:ecb=reference_probe(now)
    except (OSError,ValueError,ET.ParseError,ArithmeticError) as e:ecb=status(e)
    fxcm={}
    for s in FXCM_SYMBOLS:
        try:fxcm[s]=sample_probe(s)
        except (OSError,ValueError,KeyError,EOFError) as e:fxcm[s]=status(e)
    print("FX_ADDITIONAL_SOURCE_PROOF "+json.dumps({"time":now.isoformat(),"ecb":ecb,"fxcm":fxcm,
          "histdata":"LOCAL_AUTHORIZED_FILE_ONLY","truefx":"INDIVIDUAL_ACCESS_NOT_ELIGIBLE",
          "production_ready":False,"raw_data_published":False},sort_keys=True),flush=True)
if __name__=="__main__":main()
