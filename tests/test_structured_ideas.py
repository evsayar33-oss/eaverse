"""Structured upstream hypotheses never import upstream validation outcomes."""
import base64
import hashlib
import json
import unittest
from unittest.mock import patch
from eaverse import engine, ideas, research

def fixture(verdict="ACCEPT", lookback=999):
    body = json.dumps({"hypotheses":{
        "H007":{"spec":{"id":"H007","strategy":"ts_momentum","status":"active"},
                "verdict":verdict,"params":{"lookback":lookback},"oos":{"sharpe":999}},
        "H008":{"spec":{"id":"H008","rule":"rsi_reversal","status":"active","side":"long"}},
        "H009":{"spec":{"id":"H009","rule":"donchian_breakout","status":"retired"}},
        "H010":{"spec":{"id":"H010","rule":"macd_cross","status":"active","timeframe":"4h"}},
        "H011":{"spec":{"id":"H011","strategy":"xs_momentum","status":"active"}},
    }}).encode()
    return {"path":ideas.REGISTRY_PATH,"encoding":"base64","size":len(body),
            "sha":hashlib.sha1(f"blob {len(body)}\0".encode()+body).hexdigest(),
            "content":base64.b64encode(body).decode()}

class StructuredIdeas(unittest.TestCase):
    def test_import_only_native_analogues_and_deduplicate_revisions(self):
        with engine.connect(":memory:") as db:
            first, second = fixture(), fixture("REJECT", 2)
            with patch.object(ideas,"gh",side_effect=[json.dumps(first),json.dumps(second)]):
                count=ideas.refresh_registry(db)
                self.assertEqual(count,len(research.FEATURES["momentum"])+len(research.FEATURES["rsi_recovery"]))
                self.assertEqual(ideas.refresh_registry(db),0)
            rows=db.execute("SELECT sha,id,spec FROM source_ideas").fetchall()
            self.assertEqual(len(rows),count)
            for pin,identity,raw in rows:
                spec=json.loads(raw)
                self.assertEqual(pin,first["sha"])
                self.assertEqual(identity,research.digest(spec))
                name,n=spec["rules"][0]
                self.assertIn(name,("momentum","rsi_recovery"))
                self.assertIn(n,research.FEATURES[name])
            self.assertEqual(len(ideas.pending(db,"CRYPTO:BTC-USD",100)),count)
    def test_corrupt_blob_is_not_consumed(self):
        row=fixture();row["sha"]="0"*40
        with engine.connect(":memory:") as db,patch.object(ideas,"gh",return_value=json.dumps(row)):
            self.assertEqual(ideas.refresh_registry(db),0)
            self.assertEqual(db.execute("SELECT count(*) FROM source_ideas").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM idea_documents").fetchone()[0],0)
    def test_source_results_do_not_change_candidate_identity(self):
        a,b=fixture(),fixture("REJECT",1)
        self.assertEqual(ideas.registry_candidates(base64.b64decode(a["content"])),
                         ideas.registry_candidates(base64.b64decode(b["content"])))

if __name__=="__main__":unittest.main()
