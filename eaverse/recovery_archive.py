"""Strict bounded restoration of archived strategy definitions into recovery only."""
import gzip
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from .checkpoint import file_digest

MAX_RECORDS=30000
MAX_BYTES=64*1024*1024

def extract(path,sha,expected,key):
    if file_digest(path)!=sha:raise ValueError("archive checksum mismatch")
    if not 0<expected<=MAX_RECORDS:raise ValueError("archive record count outside bound")
    seen=set();size=0;found=None
    with gzip.open(path,"rb") as stream:
        while True:
            line=stream.readline(MAX_BYTES+1)
            if not line:break
            size+=len(line)
            if size>MAX_BYTES or len(seen)>=expected:raise ValueError("archive exceeds bound")
            item=json.loads(line);r=item["row"];kind=item["type"]
            if kind not in ("technical","event"):raise ValueError("unknown archive kind")
            identity=(kind,r["version"],r["asset"],r["id"])
            if identity in seen:raise ValueError("duplicate archive identity")
            seen.add(identity)
            if identity==("technical",*key):found=r
    if len(seen)!=expected or found is None:raise ValueError("archive count or original identity mismatch")
    return found

def restore(db,sha,key):
    row=db.execute("SELECT url,records FROM history_archives WHERE sha=?",(sha,)).fetchone()
    if row is None or not re.fullmatch(r"[a-f0-9]{64}",sha):raise ValueError("missing archive index")
    repo=os.environ["GITHUB_REPOSITORY"]
    name=f"research-{sha}.jsonl.gz"
    m=re.fullmatch(r"https://github\.com/"+re.escape(repo)+r"/releases/download/(research-history-[0-9]{4}-[0-9]{2})/"+re.escape(name),row[0])
    if not m:raise ValueError("unapproved archive location")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["gh","release","download",m[1],"-R",repo,"--pattern",name,"--dir",tmp],check=True,capture_output=True,timeout=12)
        return extract(Path(tmp)/name,sha,row[1],key)
