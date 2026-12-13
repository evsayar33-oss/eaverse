"""Map supported indicator mentions in public upstream READMEs to testable hypotheses."""

import base64
import hashlib
import itertools
import json
import re
import subprocess

from . import research
from .delivery import gh


SOURCES = ("evsayar33-oss/quant_superlab", "evsayar33-oss/early_accumulation_radar",
           "evsayar33-oss/federal-incentive-radar", "evsayar33-oss/islem_onerisi_alarmi",
           "evsayar33-oss/tier1_quant_terminal", "bukosabino/ta")


# A declared hypothesis is inspiration only. Source outcomes, fitted parameters,
# targets, holdout metrics and execution permissions never enter this adapter.
REGISTRY_REPO = "evsayar33-oss/quant_superlab"
REGISTRY_PATH = "decisions/registry.json"
MAX_REGISTRY_BYTES = 950_000
ANALOGUES = {"rsi_reversal": "rsi_recovery", "donchian_breakout": "breakout",
             "macd_cross": "macd", "ts_momentum": "momentum"}

def registry_candidates(body):
    registry = json.loads(body)
    rows = registry.get("hypotheses")
    if not isinstance(rows, dict) or len(rows) > 2000:
        raise ValueError("invalid hypothesis registry")
    windows = {**research.FEATURES, **research.EXTENDED}
    candidates = {}
    for key, row in sorted(rows.items()):
        if not isinstance(row, dict):
            continue
        spec = row.get("spec")
        if (not isinstance(spec, dict) or spec.get("id") != key
                or spec.get("status") != "active"
                or spec.get("timeframe", "1d") != "1d"
                or spec.get("side", "long") not in ("long", "both")):
            continue
        method = spec.get("rule") or spec.get("strategy")
        if not isinstance(method, str):
            continue
        name = ANALOGUES.get(method)
        if name not in windows:
            continue
        # Destination-native rule/windows, not the optimized upstream variant.
        # Only one rule and fixed destination catalogue settings per hypothesis.
        for n in windows[name]:
            candidate = {"rules": [[name, n]], "vote": 1,
                         "confirmation": 1, "sizing": "full"}
            candidates[research.digest(candidate)] = candidate
    return candidates

def refresh_registry(db):
    try:
        doc = json.loads(gh("api", f"repos/{REGISTRY_REPO}/contents/{REGISTRY_PATH}"))
        pin = doc["sha"]
        if (not isinstance(pin, str) or not re.fullmatch(r"[a-f0-9]{40}", pin)
                or doc.get("path") != REGISTRY_PATH
                or doc.get("encoding") != "base64"
                or type(doc.get("size")) is not int
                or not 0 < doc["size"] <= MAX_REGISTRY_BYTES):
            raise ValueError("registry locator")
        if db.execute("SELECT 1 FROM idea_documents WHERE repo=? AND sha=?",
                      (REGISTRY_REPO, pin)).fetchone():
            return 0
        encoded = "".join(doc["content"].split())
        if len(encoded) > 4 * ((MAX_REGISTRY_BYTES + 2) // 3):
            raise ValueError("registry capacity")
        body = base64.b64decode(encoded, validate=True)
        blob = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
        if len(body) != doc["size"] or blob != pin:
            raise ValueError("registry digest")
        candidates = registry_candidates(body)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"Structured idea source unavailable: {REGISTRY_REPO} ({type(exc).__name__})")
        return 0
    count = 0
    for identity, spec in sorted(candidates.items()):
        # Do not duplicate source_ideas across daily outcome-only registry changes.
        if db.execute("SELECT 1 FROM source_ideas WHERE repo=? AND id=?",
                      (REGISTRY_REPO, identity)).fetchone():
            continue
        count += db.execute("INSERT OR IGNORE INTO source_ideas VALUES (?,?,?,?)",
                            (REGISTRY_REPO, pin, identity, research.canonical(spec))).rowcount
    db.execute("INSERT OR IGNORE INTO idea_documents VALUES (?,?)", (REGISTRY_REPO, pin))
    print(f"Structured idea source: {REGISTRY_REPO} {pin} new_analogues={count} research_only")
    return count

def refresh(db):
    refresh_registry(db)
    windows = {**research.FEATURES, **research.EXTENDED}
    for repo in SOURCES:
        try:
            doc = json.loads(gh("api", f"repos/{repo}/readme"))
            if db.execute("SELECT 1 FROM idea_documents WHERE repo=? AND sha=?", (repo, doc["sha"])).fetchone():
                continue
            body = base64.b64decode(doc["content"]).decode().lower()
        except (subprocess.SubprocessError, OSError, ValueError, KeyError) as exc:
            print(f"Idea source unavailable: {repo} ({type(exc).__name__})")
            continue
        found = [name for name in windows if re.search(r"\b" + name.replace("_", "[ _-]") + r"\b", body)]
        if "rsi" in body:
            found = sorted(set(found + ["rsi_trend"]))
        for size in (1, 2):
            for names in itertools.combinations(found, size):
                spec = {"rules": [[name, windows[name][0]] for name in names],
                        "vote": size, "confirmation": 1, "sizing": "full"}
                db.execute("INSERT OR IGNORE INTO source_ideas VALUES (?,?,?,?)",
                           (repo, doc["sha"], research.digest(spec), research.canonical(spec)))
        db.execute("INSERT OR IGNORE INTO idea_documents VALUES (?,?)", (repo, doc["sha"]))


def pending(db, asset, limit):
    rows = db.execute("""
        SELECT i.id,min(i.spec) FROM source_ideas i
        WHERE NOT EXISTS (SELECT 1 FROM attempts a WHERE a.asset=? AND a.version=? AND a.id=i.id)
        GROUP BY i.id ORDER BY i.id LIMIT ?
    """, (asset, research.VERSION, limit))
    return [(key, json.loads(spec)) for key, spec in rows]
