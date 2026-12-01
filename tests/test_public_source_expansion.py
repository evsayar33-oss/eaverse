import unittest
from datetime import datetime, UTC, timedelta
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from eaverse import data, history_sources as hs, universe

NOW=datetime(2026,12,1,18,tzinfo=UTC)

class PublicSources(unittest.TestCase):
    def test_strict_native_listings(self):
        base=dict(symbol="ABCUSDT",baseCoin="ABC",quoteCoin="USDT",category="SPOT",status="online",symbolType="crypto",instrumentType="crypto")
        self.assertEqual(hs.venue_symbols("BITGET_SPOT",{"code":"00000","data":[base,{**base,"symbolType":"stock"},{**base,"symbol":"WRONG"}]}),{"BITGET_SPOT:ABCUSDT"})
        g=dict(id="ABC_USDT",base="ABC",quote="USDT",trade_status="tradable",type="normal",st_tag=False)
        self.assertEqual(hs.venue_symbols("GATE_SPOT",[g,{**g,"type":"pre_market"},{**g,"st_tag":True}]),{"GATE_SPOT:ABC_USDT"})
        k=dict(wsname="XBT/USD",status="online",aclass_base="currency",aclass_quote="currency",execution_venue="international")
        self.assertEqual(hs.venue_symbols("KRAKEN_SPOT",{"error":[],"result":{"XXBTZUSD":k,"XBTUSD.d":k,"BAD":{**k,"execution_venue":"other"}}}),{"KRAKEN_SPOT:XXBTZUSD"})
        for venue in ("BITGET_SPOT","GATE_SPOT","KRAKEN_SPOT"):
            self.assertIn(hs.LIST_ENDPOINTS[venue],[r[0] for r in universe.source_definitions("CRYPTO")])

    def test_native_candle_mapping(self):
        end=int(hs.closed_end(NOW).timestamp()*1000)
        with patch.object(hs,"get_json",return_value={"code":"00000","data":[[end-86400000,"10","12","9","11","3","33"],[end,"1","2","1","2","1","2"]]}):
            self.assertEqual(hs.venue_page("BITGET_SPOT","ABCUSDT",end),[[end-86400000,"10","12","9","11","3","33"]])
        row=[str(end//1000-86400),"33","11","12","9","10","3","true"]
        with patch.object(hs,"get_json",return_value=[row]):
            self.assertEqual(hs.venue_page("GATE_SPOT","ABC_USDT",end),[[end-86400000,"10","12","9","11","3"]])
        with patch.object(hs,"get_json",return_value=[[ *row[:-1],"false"]]):
            with self.assertRaisesRegex(ValueError,"unconfirmed"):
                hs.venue_page("GATE_SPOT","ABC_USDT",end)
        rows=[[str(end//1000-86400*i),"10","12","9","11","10","3",1] for i in range(720,-1,-1)]
        with patch.object(hs,"get_json",return_value={"error":[],"result":{"XXBTZUSD":rows,"last":123}}) as get:
            result=hs.venue_history("KRAKEN_SPOT","XXBTZUSD",NOW)
            self.assertEqual(len(result),720)
            self.assertEqual(result.attrs["history_status"],"provider_720_completed_bar_limit")
            get.assert_called_once()
        with patch.object(hs,"get_json",return_value={"error":[],"result":{"OTHER":rows,"last":123}}):
            with self.assertRaisesRegex(ValueError,"wrong instrument"):
                hs.venue_page("KRAKEN_SPOT","XXBTZUSD",end)

    def test_bounded_transport_retry(self):
        with patch.object(hs,"urlopen",side_effect=[URLError("temporary"),URLError("temporary")]) as opened,patch.object(hs.time,"sleep"):
            with self.assertRaises(URLError):hs.get_json("https://example.invalid")
            self.assertEqual(opened.call_count,2)
        with patch.object(hs,"urlopen",side_effect=HTTPError("url",403,"forbidden",{},None)) as opened:
            with self.assertRaises(HTTPError):hs.get_json("https://example.invalid")
            opened.assert_called_once()

    def test_no_fallback_to_other_venues(self):
        for venue,pair in (("BITGET_SPOT","ABCUSDT"),("GATE_SPOT","ABC_USDT"),("KRAKEN_SPOT","XXBTZUSD")):
            with patch.object(hs,"venue_history",side_effect=ValueError("native unavailable")),patch.object(data,"load") as legacy:
                with self.assertRaisesRegex(ValueError,"native unavailable"):
                    hs.load(data.MARKETS[0],venue+":"+pair,NOW)
                legacy.assert_not_called()

if __name__=="__main__":unittest.main()
