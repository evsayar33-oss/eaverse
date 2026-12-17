from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st

from eaverse.panel import RELEASE_URL, read_public
from eaverse.dashboard_view import summarize


st.set_page_config(page_title="Eaverse PAPER", page_icon="📈", layout="wide")


@st.cache_data(ttl=300, show_spinner=False)
def load_panel(local_file=None):
    if local_file:
        return json.loads(Path(local_file).read_text())
    return read_public()


def pct(value, signed=False):
    if value is None:
        return "—"
    return (f"{value:+.2%}" if signed else f"{value:.2%}").replace(".", ",")


def number(value):
    return "—" if value is None else f"{value:.2f}".replace(".", ",")


def status(item):
    if item["status"]=="paused_integrity":
        recovery=(item.get("result") or {}).get("revision_recovery",{})
        if recovery.get("status")=="restarted":
            return "Eski PAPER mühürlendi; yeni dönem açıldı"
        if recovery.get("status")=="recheck_rejected":
            return "Veri revizyonu; yeni PAPER uygun bulunmadı"
        return "Veri bütünlüğü nedeniyle durduruldu"
    if item["data_paused"]:
        return "Veri kontrolü bekliyor"
    if item["status"] == "active" and not item["progress"] and not item["cursor"]:
        return "İlk açılışı bekliyor"
    return {
        "active": "PAPER izleniyor",
        "verified_paper": "PAPER doğrulandı",
        "revised_before_start": "Başlangıç öncesi fiyat geçmişi değişti",
        "paused_integrity": "Veri bütünlüğü nedeniyle durduruldu",
        "paper_gate_failed": "PAPER eşiği geçilemedi",
    }.get(item["status"], item["status"])


def history_table(origin):
    rows = []
    for key, label in (("discovery", "Keşif"), ("validation", "Yakın dönem kontrolü")):
        block = origin.get(key) or {}
        if block:
            rows.append({
                "Dönem": label,
                "Başlangıç": block.get("start") or "Kayıt yok",
                "Bitiş": block.get("end") or "Kayıt yok",
                "Süre": duration(block.get("start"), block.get("end")),
                "Net getiri": pct(block.get("net"), signed=True),
                "Al-tut": pct(block.get("benchmark_net"), signed=True),
                "Maks. düşüş": pct(block.get("drawdown")),
                "Kapanan işlem": block.get("trades"),
                "Kârlı bölüm": block.get("profitable_folds"),
            })
    return rows


def duration(start, end):
    if not start or not end:
        return "Kayıt yok"
    days = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
    if days < 0:
        return "Henüz başlamadı"
    return f"{days} takvim günü (≈ {days / 30.4375:.1f} ay / {days / 365.25:.2f} yıl)"


def render_model(item):
    model = item.get("execution_model")
    if not model:
        st.caption("Bu kayıtta doğrulanmış kaldıraç modeli bilgisi yok.")
        return
    st.info("Kaldıraç: en fazla 1× (borçlanma yok). Yalnızca alış yönü; sermayenin %0–100'ü kullanılır. "
            "Mum aralığı: günlük. Bu model hem backtest hem PAPER için geçerlidir.")
    sizing = item["spec"].get("sizing")
    st.caption("Pozisyon büyüklüğü: " + ("oynaklığa göre %0–100 arasında ayarlanır."
               if sizing == "vol_target" else "sinyal varsa %100, yoksa nakit."))


def history_details(origin):
    for key, label in (("discovery", "Keşif alt dönemleri"),
                       ("validation", "Yakın dönem alt dönemleri")):
        folds = (origin.get(key) or {}).get("folds", [])
        if not folds:
            continue
        with st.expander(label):
            st.dataframe([{
                "Bölüm": i,
                "Başlangıç": row.get("start") or "—",
                "Bitiş": row.get("end") or "—",
                "Süre": duration(row.get("start"), row.get("end")),
                "Sonuç": "Kârlı" if row.get("net", 0) > 0 else "Kârlı değil",
                "Net getiri": pct(row.get("net"), signed=True),
                "Al-tut": pct(row.get("benchmark_net"), signed=True),
                "Maks. düşüş": pct(row.get("drawdown")),
                "İşlem": row.get("trades"),
                "Sharpe": number(row.get("sharpe")),
                "Sortino": number(row.get("sortino")),
                "Kâr faktörü": number(row.get("profit_factor")),
                "Kazanma oranı": pct(row.get("trade_win_rate")),
            } for i, row in enumerate(folds, 1)], hide_index=True)


def render_paper(item):
    progress = item.get("progress") or {}
    paper = progress.get("stats") or item.get("result") or {}
    target = item["policy"].get("paper_bars")
    count = progress.get("bars")
    cols = st.columns(4)
    cols[0].metric("Net getiri", pct(paper.get("net"), signed=True))
    cols[1].metric("Al-tut", pct(paper.get("benchmark_net"), signed=True))
    cols[2].metric("Maksimum düşüş", pct(paper.get("drawdown")))
    cols[3].metric("Kapanan işlem", paper.get("trades") if paper.get("trades") is not None else "—")
    asof = progress.get("latest_open") or item["cursor"]
    st.caption(f"Sanal başlangıç {item['start']} · Son ölçüm {asof or '—'} · Bar {count if count is not None else '—'}/{target or '—'}")
    st.caption(f"Ölçülen PAPER süresi: {duration(item['start'], asof)}")
    if count is not None and target is not None:
        st.caption(f"Hedefe kalan: {max(0, target - count)} getiri barı. "
                   "Hisselerde seans günleri, kriptoda takvim günleri sayılır; eksik veri süreyi uzatabilir.")
    if item["data_paused"]:
        st.warning("Veri veya PAPER sürekliliği doğrulanamadı. Son doğrulanmış ölçüm gösteriliyor.")
        if item.get("data_error"):
            st.caption(item["data_error"])
        recovery=(item.get("result") or {}).get("revision_recovery",{})
        if recovery:
            st.caption(f"Kaynakta değişen mum: {recovery.get('changed_candles','—')} · Sonuç: {status(item)}")
            if recovery.get("reason"):
                st.caption(recovery["reason"])
            if recovery.get("replacement_sequence"):
                st.caption(f"Yeni PAPER: #{recovery['replacement_sequence']}")
    if progress.get("curve"):
        series = pd.DataFrame(progress["curve"]).rename(columns={"strategy": "Strateji", "benchmark": "Al-tut"})
        series["date"] = pd.to_datetime(series["date"])
        series[["Strateji", "Al-tut"]] *= 100
        series["Nakit"] = 0.0
        st.line_chart(series, x="date", y=["Strateji", "Al-tut", "Nakit"], x_label="Tarih", y_label="Net getiri (%)")
    if not paper:
        st.info("İlk tamamlanmış sanal getiri barı beklendiği için ölçümler henüz oluşmadı.")
    else:
        st.dataframe([{
            "Sharpe": number(paper.get("sharpe")),
            "Sortino": number(paper.get("sortino")),
            "Yıllık oynaklık": pct(paper.get("volatility")),
            "Ortalama pozisyon payı": pct(paper.get("exposure")),
            "Kazanma oranı": pct(paper.get("trade_win_rate")),
            "Ortalama net işlem": pct(paper.get("trade_expectancy"), signed=True),
            "Kâr faktörü": number(paper.get("profit_factor")),
            "En kötü bar": pct(paper.get("worst_bar"), signed=True),
        }], hide_index=True)
        st.caption("Net değerler modeldeki varsayılan kapatma maliyetini içerir. Sharpe ve Sortino en az 20 getiri barıyla hesaplanır.")
        if progress.get("median_quote_volume_30") is not None:
            currency = "TRY" if item["asset"].startswith("BIST:") else "USD"
            st.caption(f"Son en çok 30 mumun medyan hacim tahmini: {progress['median_quote_volume_30']:,.0f} {currency}.")


MONITOR_LABELS={
    "conditional_active":"Aktif koşullu PAPER","conditional_paused":"Veri bütünlüğü durdu",
    "conditional_recovery_waiting":"Kurtarma için gerçek veri bekliyor",
    "conditional_completed_positive":"Pozitif tamamlandı","conditional_completed_failed":"Olumsuz tamamlandı",
    "qualified_waiting_capacity":"Eski kabul kuyruğu",
    "forward_research_active":"İleri test aktif","forward_research_integrity_hold":"Veri bütünlüğü bekliyor",
    "forward_research_queued":"Kayıt sırası","forward_research_awaiting_archive":"Özgün arşiv kanıtı bekliyor",
    "forward_research_waiting_history":"Geçerli geçmiş / ısınma bekliyor",
    "forward_research_waiting_source":"Veri kaynağı bekliyor",
    "forward_research_waiting_calendar":"Olay takvimi bekliyor",
    "forward_research_positive":"Pozitif tamamlandı · koşullu kontrol",
    "forward_research_positive_recheck_failed":"Pozitif ileri test · kontrol geçilemedi",
    "forward_research_failed":"Olumsuz ileri test","forward_research_insufficient":"İşlem kanıtı yetersiz",
    "forward_research_excluded":"İleri test ön kontrolü geçilemedi","conditional_handoff":"Koşullu PAPER'a aktarıldı",
    "observing":"İleri test aktif","integrity_hold":"Veri bütünlüğü bekliyor",
    "prospective_positive_research":"Pozitif ileri araştırma","prospective_failed":"Olumsuz ileri araştırma",
    "prospective_insufficient_evidence":"İşlem kanıtı yetersiz",
}
REASON_LABELS={"insufficient_trade_evidence":"Geçmiş işlem sayısı yetersiz",
    "insufficient defined signals":"Tanımlı geçmiş sinyal sayısı yetersiz",
    "insufficient original macro occurrences":"Geçmiş olay sayısı yetersiz",
    "recovery_time_exceeded":"Toparlanma süresi aşıldı",
    "capital_ruin":"Sermaye kaybı / sıfırlanma",
    "nonpositive_history":"Yeniden tarihsel kontrol pozitif değil"}


def monitor_label(value):
    return MONITOR_LABELS.get(value,value or "—")


def reason_label(value):
    return REASON_LABELS.get(value,value or "—")


def monitor_rows(rows):
    """One concise line per genuine identity; no implicit 50-record limit."""
    output=[]
    for row in rows:
        observed=row.get("observed_bars")
        target=row.get("target_bars")
        progress=f"{observed} / {target}" if observed is not None and target is not None else "Henüz kayıt yok"
        count=row.get("forward_entries",row.get("entries"))
        need=row.get("required_entries")
        output.append({
            "Varlık":row["asset"],"Strateji":row.get("id","")[:12] or row.get("method","—"),
            "Motor / yöntem":row.get("engine") or row.get("method","—"),
            "Periyot":{"1d":"Günlük","1w":"Haftalık"}.get(row.get("frame"),row.get("frame") or "—"),
            "Yön":{"long":"Alış","short":"Açığa satış","long_short":"Çift yön"}.get(row.get("direction"),row.get("direction") or "—"),
            "Durum":monitor_label(row.get("status")),"Geçmiş keşif":pct(row.get("historical_discovery_net"),signed=True),
            "Geçmiş doğrulama":pct(row.get("historical_net"),signed=True),
            "Başlangıç":row.get("registered") or "—","İleri bar":progress,
            "İleri net":pct(row.get("forward_net",row.get("net")),signed=True),
            "İleri işlem":f"{count} / {need}" if count is not None and need is not None else count if count is not None else "—",
            "Toparlanma (gün)":row.get("forward_recovery_days"),
            "Son gözlem":row.get("observed_through") or "—",
            "Neden":reason_label(row.get("reason") or row.get("original_reason")),
        })
    return output


def render_monitor_table(rows,key,*,active_statuses=(),default_active=False):
    markets=sorted({r["asset"].split(":",1)[0] for r in rows})
    filters=st.columns([1,1,2])
    market=filters[0].selectbox("Piyasa",["Tümü",*markets],key=key+"_market")
    available=sorted({r.get("status") for r in rows if r.get("status")})
    options=(["Aktif"] if active_statuses else [])+["Tümü"]+available
    selected=filters[1].selectbox("Durum",options,index=0 if default_active or not active_statuses else 1,
                                  format_func=monitor_label,key=key+"_status")
    query=filters[2].text_input("Varlık, motor veya strateji kimliği ara",key=key+"_search").strip().lower()
    chosen=[r for r in rows if (market=="Tümü" or r["asset"].startswith(market+":"))
            and (selected=="Tümü" or selected=="Aktif" and r.get("status") in active_statuses or r.get("status")==selected)
            and (not query or query in (r["asset"]+" "+str(r.get("engine",""))+" "+str(r.get("id",""))+" "+str(r.get("method",""))).lower())]
    st.caption(f"{len(chosen):,} kayıt gösteriliyor · yayımlanan toplam {len(rows):,} kayıt")
    if not chosen:
        st.info("Bu filtreye uyan kayıt yok.")
        return
    st.dataframe(monitor_rows(chosen),hide_index=True,width="stretch")
    item=st.selectbox("Strateji ayrıntısı",list(range(len(chosen))),key=key+"_detail",
                      format_func=lambda i:f"{chosen[i]['asset']} · {chosen[i].get('engine') or chosen[i].get('method','')} · {(chosen[i].get('id') or '')[:12]}")
    r=chosen[item];st.markdown(f"**{r['asset']} — {monitor_label(r.get('status'))}**")
    cols=st.columns(4)
    cols[0].metric("Geçmiş doğrulama",pct(r.get("historical_net"),signed=True))
    cols[1].metric("İleri net",pct(r.get("forward_net",r.get("net")),signed=True))
    cols[2].metric("İleri işlem",r.get("forward_entries",r.get("entries")) if r.get("forward_entries",r.get("entries")) is not None else "—")
    cols[3].metric("Maksimum düşüş",pct(r.get("forward_drawdown")))
    st.caption(f"Kaynak: {r.get('source') or '—'} · Kayıt: {r.get('registered') or 'henüz başlamadı'} · Son gözlem: {r.get('observed_through') or '—'} · Son kontrol: {r.get('last_checked') or '—'}")
    observed=r.get("observed_bars");target=r.get("target_bars")
    if observed is not None and target:
        st.progress(min(1.,max(0.,observed/target)),text=f"{observed} / {target} tamamlanmış strateji barı")
    if r.get("historical_from") and r.get("historical_asof"):
        st.caption(f"Geçmiş kontrolü: {r['historical_from']} – {r['historical_asof']} · {r.get('historical_bars') or '—'} bar")
    if r.get("registered") and not observed:
        st.info("İlk gelecekteki tamamlanmış bardan önce performans sonucu yok.")
    if r.get("original_reason") or r.get("reason"):
        st.caption("Başlangıç nedeni: "+reason_label(r.get("original_reason"))+" · Son durum nedeni: "+reason_label(r.get("reason")))
    if r.get("strategy"):
        with st.expander("Özgün strateji ve tüm ayarlar"):st.json(r["strategy"],expanded=False)
    with st.expander("Kanıt kaydı"):st.json({k:v for k,v in r.items() if k!="strategy"},expanded=False)


def render_conditional_monitor(research):
    report=research.get("conditional_paper") or {}
    counts=report.get("counts") or {}
    st.subheader("Koşullu PAPER — tüm aktif adaylar")
    cols=st.columns(4)
    for i,(label,k) in enumerate((("Aktif","conditional_active"),("Pozitif tamamlandı","conditional_completed_positive"),
                                  ("Olumsuz tamamlandı","conditional_completed_failed"),("Bütünlük duruşu","conditional_paused"))):
        cols[i].metric(label,counts.get(k,0))
    st.caption(f"Kurtarma bekleyen: {counts.get('conditional_recovery_waiting',0)}. Eski kayıtlar mühürlüdür; güncel kaynakla yeniden doğrulama sonucu ayrı izlenir.")
    if report.get("recovery_status_counts"):st.json(report["recovery_status_counts"],expanded=False)
    st.caption("Normal PAPER ve canlı işlem onayı değildir. Her satır ayrı varlık ve sabit strateji; ileri bar sayısı gelecekteki gerçek kapanışlardan gelir.")
    rows=report.get("records") or []
    active=sum(r.get("status")=="conditional_active" for r in rows)
    if active!=counts.get("conditional_active",0):st.warning("Yayımlanan aktif kayıt ve sayaç uyuşmuyor; yeni doğrulanmış panel kaydı bekleniyor.")
    if rows:render_monitor_table(rows,"conditional",active_statuses=("conditional_active",),default_active=True)
    else:st.info("Henüz koşullu PAPER kaydı yok.")


def render_forward_monitor(research):
    st.subheader("İleri testler — PAPER için kanıt toplama")
    tab_a,tab_b=st.tabs(["Pozitif, kanıtı yetersiz","Kısa geçmişli varlıklar"])
    with tab_a:
        report=research.get("positive_forward")
        if report is None:
            st.info("Bu panel kaydı yeni ileri araştırma motorundan önce yayımlandı. İlk yeni üretim raporu bekleniyor.")
        else:
            c=report.get("counts") or {};cols=st.columns(5)
            cols[0].metric("Toplam aday",report.get("total",0))
            cols[1].metric("İleri test aktif",c.get("forward_research_active",0))
            cols[2].metric("Kanıt / veri bekleyen",sum(c.get(k,0) for k in ("forward_research_queued","forward_research_awaiting_archive","forward_research_waiting_source","forward_research_waiting_history","forward_research_waiting_calendar","forward_research_integrity_hold")))
            cols[3].metric("Pozitif ileri sonuç",c.get("forward_research_positive",0)+c.get("forward_research_positive_recheck_failed",0))
            cols[4].metric("Koşullu aşamaya aktarıldı",c.get("conditional_handoff",0))
            st.caption("Geçmiş keşif ve doğrulama neti pozitif; ancak işlem/örneklem kanıtı yetersiz. İlk 90 gerçek ileri barın işlem sayısı yetersizse 270 bara kadar uzatılır. Kasa sıfırlanması ve uzun toparlanma kabul edilmez. Yalnızca koşullu PAPER için yeni bağımsız kanıt oluşturabilir.")
            rows=report.get("records") or []
            if rows:render_monitor_table(rows,"positive_forward",active_statuses=("forward_research_active",))
            else:st.info("Henüz ileri araştırma adayı kaydedilmedi.")
    with tab_b:
        report=research.get("short_history") or {};c=report.get("counts") or {};cols=st.columns(3)
        cols[0].metric("Varlık",report.get("assets",0))
        cols[1].metric("İleri deney",report.get("trials",0))
        cols[2].metric("Aktif",c.get("observing",0))
        st.caption("Kısa geçmişte başlangıç verileri yalnızca gösterge ısınmasıdır; geçmiş kâr gibi sayılmaz.")
        rows=report.get("records") or []
        if len(rows)<report.get("trials",0):st.caption(f"Son yayımlanan {len(rows):,} kayıt; toplam sayaç tüm deneyleri içerir.")
        if rows:render_monitor_table(rows,"short_forward",active_statuses=("observing",))
        else:st.info("Henüz kısa geçmiş ileri deney kaydı yok.")


def render_overview(payload):
    view=summarize(payload)
    st.subheader("Bugün ne oldu?")
    cap=view["capacity"]
    cols=st.columns(4)
    cols[0].metric("Yeni gerçek test",view["new_trials"]);cols[1].metric("Taranan varlık",cap.get("screened","—"))
    cols[2].metric("Ertelenen varlık",cap.get("deferred","—"));cols[3].metric("Tur süresi",f"{cap.get('elapsed_seconds',0)/60:.1f} dk" if cap else "—")
    if view["action_required"]:st.error("Müdahale gerekiyor: "+", ".join(f"{k} ({v})" for k,v in view["action_required"].items()))
    elif view["new_trials"]:st.success("Yeni araştırmalar kaydedildi; müdahale gerektiren bir PAPER sorunu yok.")
    else:st.info("Yeni test tamamlanmadı; bekleme nedenleri aşağıda gösteriliyor.")
    st.subheader("Karar durumu")
    cols=st.columns(5)
    cols[0].metric("Aktif PAPER",view["active"]);cols[1].metric("Doğrulanan PAPER",view["verified"])
    cols[2].metric("Kabul sırasında",view["waiting"]);cols[3].metric("Koşullu PAPER",view["conditional_active"])
    cols[4].metric("Pozitif ileri test",view["positive_forward_active"])
    if view["market_rows"]:st.dataframe(view["market_rows"],hide_index=True)
    if view["active_entries"]:
        st.subheader("İzlenen stratejiler")
        st.dataframe([{"Varlık":x["asset"],"PAPER":x["sequence"],"Durum":status(x),"Başlangıç":x["start"],
          "Son ölçüm":x.get("cursor") or "—","Net":pct(((x.get("progress") or {}).get("stats") or x.get("result") or {}).get("net"),signed=True)}
          for x in view["active_entries"]],hide_index=True)
        st.caption("Grafik, backtest ve sabit strateji kuralları Ayrıntılı araştırma görünümündedir.")
    else: st.info("Şu anda aktif PAPER kaydı yok.")
    st.caption("Tüm koşullu stratejiler için Koşullu PAPER; geçmiş kanıtı az olan adaylar ve kısa geçmiş için İleri testler sekmesini açın.")
    st.subheader("Neden bekliyor?")
    st.dataframe([{"Neden":k,"Adet":v} for k,v in view["blockers"].items() if v],hide_index=True)
    if view["archived_paused"] or view["revised_before_start"]:
        st.caption(f"Geçmiş denetim kaydı: {view['archived_paused']} bütünlük duruşu, "
                   f"{view['revised_before_start']} başlangıç öncesi revizyon. Bunlar aktif arıza değildir; "
                   "kanıt zincirini korumak için arşivlenmiştir.")


def render_panel(payload):
    entries = payload["entries"]
    published = datetime.fromisoformat(payload["published_at"])
    st.caption(f"Son araştırma kaydı {published.astimezone(UTC):%d.%m.%Y %H:%M} UTC")
    if datetime.now(UTC) - published > timedelta(hours=12):
        st.warning("Son araştırma kaydı 12 saatten eski.")
    source = st.columns(2)
    source[0].link_button("Araştırma çalışması", payload["run_url"])
    source[1].link_button("Kayıt kaynağı", RELEASE_URL)

    mode=st.radio("Görünüm",["Özet","Koşullu PAPER","İleri testler","Ayrıntılı araştırma"],horizontal=True,
                  help="Özet günlük karar ekranıdır; teknik sayaçlar ayrıntılı görünümde kalır.")
    if mode=="Özet":
        render_overview(payload)
        return

    research = payload.get("research")
    if mode=="Koşullu PAPER":
        render_conditional_monitor(research or {})
        return
    if mode=="İleri testler":
        render_forward_monitor(research or {})
        return
    st.subheader("Araştırma sayacı")
    if research is None:
        st.info("Bu eski kayıtta araştırma sayaçları yok. Yeni araştırma yayını bekleniyor.")
    else:
        cols = st.columns(4)
        cols[0].metric("Teknik strateji denemesi", research["total_trials"],
                       delta=f"Son tur: +{research['new_trials']}")
        cols[1].metric("Farklı strateji ayarı", research["unique_strategies"])
        cols[2].metric("Olay denemesi", research["total_event_trials"],
                       delta=f"Son tur: +{research['new_event_trials']}")
        cols[3].metric("Test edilen varlık", research["tested_assets"])
        st.caption("Teknik deneme sayısı varlık × strateji × araştırma sürümü kayıtlarını sayar. "
                   "Aynı stratejinin farklı varlıklardaki testleri ayrı denemedir. Farklı strateji ayarı "
                   "tekrarsız kural ve parametre birleşimlerini sayar. Arşivlenen denemeler toplama dahildir.")
        if research["new_trials"] + research["new_event_trials"] == 0:
            st.warning("Son yayımlanan turda yeni ana teknik veya olay denemesi kaydedilmedi.")
        else:
            st.success(f"Son yayımlanan turda {research['new_trials']} teknik ve "
                       f"{research['new_event_trials']} olay denemesi kaydedildi.")
        objective=research.get("return_objective")
        if objective:
            with st.expander("Yıllık net USD %25 araştırma hedefi"):
                st.caption("Gözlenen bileşik getiri; kabul veya işlem izni değildir. 365 günden kısa testler yıllıklaştırılmaz.")
                st.dataframe([{"Pencere":k,"Durum":s,"Kayıt":n} for k,counts in objective.get("status_counts",{}).items() for s,n in counts.items()],hide_index=True)
        admission=research.get("paper_admission")
        if admission:
            with st.expander("PAPER aday kuyruğu ve kabul nedenleri",expanded=True):
                counts=admission.get("candidate_counts",{})
                c=st.columns(4)
                c[0].metric("PAPER adayları",admission.get("total_candidates",0))
                c[1].metric("Sırada",counts.get("waiting",0))
                c[2].metric("İzlemeye kabul",counts.get("admitted",0))
                c[3].metric("Veri nedeniyle durdurulan",admission.get("paused_integrity",0))
                st.caption("Pozitif tarihsel adaylar gelecekteki PAPER başlangıcından önce yeniden doğrulanır. "
                           "Durdurulmuş kayıtlar silinmez; geçmiş performans geriye doğru doldurulmaz.")
                st.dataframe([{"Piyasa":name,"Aktif":admission.get("active_by_market",{}).get(name,0),"Kapasite":cap}
                              for name,cap in admission.get("capacity_by_market",{}).items()],hide_index=True)
                if admission.get("candidates"):
                    st.dataframe(admission["candidates"],hide_index=True)
                if admission.get("historical_positive_by_engine"):
                    st.caption("Diğer motorlar: keşif ve tarihsel doğrulama neti pozitif olan denemeler. PAPER onayı değildir.")
                    st.dataframe(admission["historical_positive_by_engine"],hide_index=True)
        native=research.get("conditional_paper")
        if native and native.get("total"):
            st.subheader("Koşullu PAPER · Genişletilmiş stratejiler")
            nc=native.get("counts",{})
            cols=st.columns(4)
            cols[0].metric("Tarihsel aday kaydı",native["total"])
            cols[1].metric("Koşullu PAPER aktif",nc.get("conditional_active",0))
            cols[2].metric("Tarihsel elemede / yeniden kontrolde kaldı",
                           nc.get("screen_rejected",0)+nc.get("recheck_rejected",0))
            cols[3].metric("En çok toparlanma (gün)",native.get("max_recovery_days",180))
            if native.get("risk_policy"):
                st.caption("Sabit maksimum düşüş sınırı yok. Kasa sıfırlanması veya uzun toparlanma elenir. Koşullu izleme için aday/varlık/piyasa kotası yok.")
            st.caption("Bu izleme gerçek emir veya kesin PAPER/ACCEPT onayı değildir. "
                       "Her stratejinin özgün motoru ve maliyetleri korunur. 90 gelecekte oluşan strateji barı; "
                       "haftalık strateji için 90 tamamlanmış hafta. Short işlemleri varsayımsal ödünç maliyetlidir.")
            pending=sum(nc.get(k,0) for k in ("awaiting_archive","queued","waiting_source","waiting_history","waiting_calendar"))
            st.caption(f"Kanıt, veri veya yeniden doğrulama bekleyen: {pending:,} · Durdurulan: {nc.get('conditional_paused',0)} · "
                       f"90 bar pozitif: {nc.get('conditional_completed_positive',0)} · 90 bar olumsuz: {nc.get('conditional_completed_failed',0)}")
            if native.get("records"):
                table=pd.DataFrame(native["records"])
                table["historical_net_pct"]=pd.to_numeric(table["historical_net"],errors="coerce")*100
                table["forward_net_pct"]=pd.to_numeric(table["forward_net"],errors="coerce")*100
                columns=["asset","engine","frame","direction","status","historical_net_pct","registered",
                         "observed_bars","target_bars","forward_net_pct","historical_recovery_days","forward_recovery_days","provisional","reason"]
                for col in columns:
                    if col not in table.columns:
                        table[col]=None
                st.dataframe(table[columns].rename(columns={"asset":"Varlık","engine":"Motor","frame":"Zaman dilimi",
                    "direction":"Yön","status":"Durum","historical_net_pct":"Tarihsel net %","registered":"Kayıt tarihi",
                    "observed_bars":"İleri bar","target_bars":"Hedef bar","forward_net_pct":"Koşullu net %",
                    "historical_recovery_days":"Tarihsel toparlanma (gün)","forward_recovery_days":"İleri toparlanma (gün)","provisional":"Geçici ölçüm","reason":"Neden"}),
                    hide_index=True)
                selected_native=st.selectbox("Koşullu strateji kanıtı",native["records"],format_func=lambda x:
                    f"{x['asset']} · {x['engine']} · {x['frame']} · {x['id'][:12]}")
                if selected_native:
                    st.json(selected_native)
            with st.expander("Tüm adayların karar dağılımı"):
                st.dataframe(native.get("by_engine",[]),hide_index=True)
                st.dataframe(native.get("reasons",[]),hide_index=True)
                st.caption("Arşiv ve veri nedeniyle bekleme, başarısız strateji veya açılmış işlem olarak sayılmaz.")
                if native.get("decisions_omitted_for_size"):
                    st.caption("Panel boyut sınırında eski ayrıntılı karar listesi çıkarıldı; tüm izleme kayıtları korundu.")
                if native.get("decisions"):
                    st.dataframe(native["decisions"],hide_index=True)
                    if len(native["decisions"])<native["total"]:
                        st.caption(f"İlk {len(native['decisions']):,} karar gösteriliyor; tüm kesin kimlikler kalıcı araştırma kaydında korunur.")
        if research.get("markets"):
            with st.expander("Varlık evreni ve doğrulanan geçmiş", expanded=True):
                coverage=research.get("history_summary",{})
                st.dataframe([{"Piyasa":name,"Aday":row["universe"],"Son tur uzun geçmiş":row["screened"],"Kısa geçmiş ileri araştırma":row.get("short_history",0),
                               "Doğrulanmış geçmiş (varlık)":coverage.get(name,{}).get("validated_assets",0),
                               "6 yıldan uzun":coverage.get(name,{}).get("over_six_years",0),
                               "En eski doğrulanmış gün":coverage.get(name,{}).get("oldest_verified_bar"),
                               "En uzun günlük seri":coverage.get(name,{}).get("largest_validated_series",0)}
                              for name,row in research["markets"].items()],hide_index=True)
                st.caption("Aday listesi fiyat doğrulaması değildir. Kripto borsa/parite kimlikleri ayrıdır. "
                           "Geçmiş kapsamı, her varlık için son başarılı doğrulamanın kaydıdır; delist edilmiş tüm varlıkları kapsamaz.")
                sources=[{"Piyasa":name,**source} for name,row in research["markets"].items() for source in row.get("sources",[])]
                if sources:
                    st.dataframe(sources,hide_index=True)
        if "all_technical_trials" in research:
            extra = st.columns(3)
            extra[0].metric("Tüm teknik denemeler", research["all_technical_trials"])
            extra[1].metric("Coverage denemeleri", research["coverage_debt_trials"],
                            delta=None if research.get("new_coverage_debt_trials") is None else f"+{research['new_coverage_debt_trials']} son tur")
            extra[2].metric("Foundry denemeleri", research["foundry_trials"],
                            delta=None if research.get("new_foundry_trials") is None else f"+{research['new_foundry_trials']} son tur")
            st.caption("Coverage, Foundry, genişletilmiş indikatörler ve ortak kombinasyonlar ana teknik sayacına dahil değildir. Tüm teknik denemeler sayacı bunları da içerir. "
                       "Bağımsız araştırma iş akışlarının kanıtları ayrı GitHub Actions raporlarındadır; planlanan testler sayılmaz.")
        if research.get("mechanism_research"):
            mr=research["mechanism_research"]
            st.subheader("Uyarlanabilir piyasa davranışı araştırması")
            cols=st.columns(3)
            cols[0].metric("Gerçek mekanizma testi",mr["tests"],delta=research.get("new_mechanism_trials"))
            cols[1].metric("Hesaplama ailesi",len(mr["families"]))
            cols[2].metric("Veri gerektiren hipotez",mr["pending"])
            st.caption("Başarısız veya olumlu keşif sonuçlarından yeni kurallar türetilir. Doğrulama sonuçları mutasyon seçimine girmez.")
            st.dataframe(mr["by_market_frame"],hide_index=True)
            with st.expander("Yeni hipotez nedenleri"):
                st.write(mr["families"])
                st.dataframe(mr["adaptive_mutations"],hide_index=True)
        if research.get("short_history"):
            sh=research["short_history"]
            st.subheader("Kısa geçmiş · gerçek ileri araştırma")
            cols=st.columns(3)
            cols[0].metric("Takip edilen varlık",sh["assets"])
            cols[1].metric("Önceden kaydedilmiş deney",sh["trials"])
            cols[2].metric("Pozitif ileri araştırma",sh["counts"].get("prospective_positive_research",0))
            st.caption("En az 30 geçerli günlük bar ile ön kayıt; 60 bardan itibaren yeni kural çiftleri. Yalnızca kayıt sonrasındaki yeni kapanmış barlar sayılır; 90 bar hedefi, az işlemde 270 bara kadar önceden tanımlı uzatma. Normal PAPER veya canlı işlem onayı değildir.")
            st.write(sh["counts"])
            st.dataframe(sh["by_market"],hide_index=True)
            with st.expander("İleri deney kayıtları"):
                st.dataframe(sh["records"],hide_index=True)
        if research.get("role_confluence"):
            rc=research["role_confluence"]
            st.subheader("EMA ve gösterge sentezi · Giriş/çıkış rolleri")
            cols=st.columns(3)
            cols[0].metric("Gerçek sentez testleri",rc["trials"],delta=None if research.get("new_role_confluence_trials") is None else f"+{research['new_role_confluence_trials']} son tur")
            cols[1].metric("Denenen varlık",rc["assets"])
            cols[2].metric("Geçmiş/indikatör verisi gerekli",rc["pending"])
            st.caption("EMA 9/21/50/100 ile diğer sıralamalar ve EMA gerektirmeyen trend/tetikleyici sentezleri, kesişim, geri çekilme, hacim ve gösterge teyitleri; açık yön ve ayrı çıkış kuralı. Sadece tamamlanmış 1G/1Hf barlar.")
            st.dataframe(rc["by_market_frame"],hide_index=True)
            with st.expander("Sentez kataloğu"):
                st.dataframe(rc.get("by_lane",[]),hide_index=True)
                st.json(rc["catalog_per_frame"])
                st.caption("Katalog büyüklüğü tamamlanmış test sayısı değildir. Parametre üretimi ayrıca sürer.")
        if "indicator_trials" in research:
            st.metric("Genişletilmiş indikatör denemeleri", research["indicator_trials"],
                      delta=None if research.get("new_indicator_trials") is None else f"+{research['new_indicator_trials']} son tur")
            st.caption("Bu denemeler yalnızca tarihsel araştırmadır; birleşik kurallar ayrı sayılır. "
                       "Veri yetersizliği veya yinelenen denemeler sayaçlara eklenmez.")
            with st.expander("İndikatör bazında tamamlanan denemeler"):
                st.dataframe(pd.DataFrame(research["indicator_counts"]).rename(columns={
                    "indicator":"İndikatör", "daily":"Günlük", "weekly":"Haftalık", "total":"Toplam"
                }), hide_index=True)
        if "combination_trials" in research:
            st.metric("Ortak kombinasyon denemeleri", research["combination_trials"],
                      delta=None if research.get("new_combination_trials") is None else f"+{research['new_combination_trials']} son tur")
            focus = research.get("combination_focus",{})
            if focus:
                last = research.get("combination_focus_slice",{})
                st.info(f"Odak varlık: {focus.get('active_asset') or last.get('asset') or 'Sıradaki seçim bekleniyor'}")
                if "stop_reason" in last:
                    stops={"slot_budget":"Slot bütçesi","time_budget":"Ayrılmış süre",
                           "storage_headroom":"Depolama koruması","foundation_or_available_data_exhausted":"Uygulanabilir temel tasarımlar tarandı",
                           "available_lanes_exhausted":"Uygulanabilir kuyruklar tarandı","evaluation_error":"Değerlendirme hatası"}
                    st.caption(f"Son odak turu: {last['slots']:,}/{last['slot_budget']:,} slot · "
                               f"{last['extension_slots']:,} ek slot · {last['elapsed_seconds']:.1f} saniye · "
                               f"Durma nedeni: {stops.get(last['stop_reason'],last['stop_reason'])}. "
                               "Slotlar yeni deneme, mevcut kimlik kontrolü veya veri borcu içerebilir.")
                stamp = last.get("foundation_total",{})
                if stamp:
                    fc = st.columns(3)
                    fc[0].metric("Temel denenen", stamp["evaluated"])
                    fc[1].metric("Temel bekleyen", stamp["blocked"])
                    fc[2].metric("Temel henüz ziyaret edilmeyen", stamp["unvisited"])
                    st.caption("Temel tasarım taraması ile tüm astronomik kombinasyonların tamamlanması farklıdır. "
                               "Veri borcu kalıcıdır; büyük kombinasyon ve ayar araştırması da devam eder.")
            with st.expander("Varlık bazında kombinasyon kapsamı ve bekleyen borç"):
                st.caption("Kayıtlı tasarımlar tamamlanan backtest değildir. Teorik katalog çok büyüktür; "
                           "parametre keşfi ayrıca sürer. Veri/olay eksikliği olan tasarımlar tamamlanmış sayılmaz.")
                rows=research.get("combination_coverage",[])
                if rows:
                    st.dataframe(pd.DataFrame([{k:v for k,v in row.items() if k!="exact_setting_lanes"} for row in rows]).rename(columns={
                        "asset":"Varlık","frame":"Zaman dilimi","covered_templates":"Kapsanan tasarım",
                        "registered_templates":"Kayıtlı tasarım","not_covered":"Henüz kapsanmayan",
                        "unvisited_templates":"Henüz denenmeyen","coverage_complete":"Katalog tamamlandı",
                        "blocked":"Veri/örneklem bekleyen","settings_attempted":"Ek ayar tasarımı kapsanan",
                        "settings_blocked":"Ayar bekleyen","core_covered":"Temel kapsanan",
                        "core_registered":"Temel kayıtlı","core_not_covered":"Temel kalan",
                        "core_blocked":"Temel bekleyen","core_unvisited":"Temel henüz denenmeyen"}),hide_index=True)
                    exact=[r for r in rows if r.get("exact_setting_lanes")]
                    if exact:
                        labels=[r["asset"]+" / "+r["frame"] for r in exact]
                        chosen=st.selectbox("Sonlu ayar kataloğu — varlık ve zaman dilimi",labels,
                                            key="exact_combination_catalog_asset")
                        selection=exact[labels.index(chosen)]["exact_setting_lanes"]
                        st.dataframe(pd.DataFrame([{"Katalog":lane,"Kayıtlı":item["registered"],
                            "Ziyaret":item["visited"],"Veri bekleyen":item["blocked"],
                            "Kapsanan":str(int(item["visited"])-int(item["blocked"])),
                            "Ziyaret edilmemiş":str(int(item["registered"])-int(item["visited"]))}
                            for lane,item in selection.items()]),hide_index=True)
                        st.caption("Bu sayılar matematiksel katalog sıralarıdır. Aynı ekonomik kural veya işlem kanıtı değildir; "
                                   "henüz denenmeyen sıralar tamamlanmış sayılmaz.")
                    if len(rows)<research.get("combination_coverage_rows",0):
                        st.caption("Panel ilk 2.000 satırla sınırlıdır. Tam özet araştırma Actions raporundadır.")
                else:
                    st.info("Henüz ortak kombinasyon kuyruğu çalışmadı.")
                external=research.get("combination_external_sources",[])
                if external:
                    st.caption("Aşağıdaki kaynaklar ayrı iş akışındadır; ortak OHLCV kuyruğunda tamamlanmış kombinasyon sayılmaz.")
                    st.dataframe(pd.DataFrame(external),hide_index=True)
        if "archived_outcomes" in research:
            outcomes = research["archived_outcomes"]
            with st.expander("Arşivlenen denemeler ve başarısızlık hafızası"):
                summary_cols = st.columns(3)
                summary_cols[0].metric("Arşivlenen", outcomes["archived"])
                summary_cols[1].metric("Olumsuz tarihsel sonuç", outcomes["negative"])
                summary_cols[2].metric("İşlem kanıtı yok", outcomes["no_trade_evidence"])
                st.caption("Aynı varlık, araştırma sürümü ve strateji kimliği tekrar çalıştırılmaz. "
                           "Negatif etiketi yalnızca gözlenen tarihsel sonucu belirtir; "
                           "başka ayarlara veya varlıklara aktarılmaz. Eski arşivlerin sonucu bilinmiyorsa negatif sayılmaz.")
                if outcomes["assets"]:
                    st.dataframe(pd.DataFrame(outcomes["assets"]).rename(columns={
                        "asset":"Varlık","archived":"Arşivlenen","negative":"Olumsuz",
                        "no_trade_evidence":"İşlem kanıtı yok","other":"Diğer",
                        "unknown":"Eski/belirsiz/geçersiz kanıt"}), hide_index=True)
                if len(outcomes["assets"]) < outcomes["asset_rows"]:
                    st.caption("Varlık tablosu ilk 2.000 satırla sınırlıdır; üst sayaçlar tüm kayıtları içerir.")
        st.caption("Sayaçlar tamamlanan araştırma kayıtlarından gelir; açık sayfa 5 dakikada bir yenilenir. "
                   "Deneme sayısı kârlı veya PAPER izlemeye uygun strateji sayısı değildir.")
        with st.expander("Varlık bazında denemeler"):
            st.dataframe(pd.DataFrame(research["assets"], columns=["asset", "total_trials", "new_trials"])
                         .rename(columns={"asset": "Varlık", "total_trials": "Toplam teknik deneme",
                                          "new_trials": "Son turda yeni"}), hide_index=True)

    if research and research.get("comparisons"):
        with st.expander(f"Üç yönlü karşılaştırmalar · {research['direction_count']} varlık-strateji çifti"):
            st.caption("Son 40 karşılaştırmanın doğrulama dönemi net getirileri (%). Short için yıllık %5 "
                       "ödünç maliyeti varsayılır. Ödünç bulunabilirliği ve fiili fonlama doğrulanmamıştır.")
            st.dataframe(research["comparisons"], hide_index=True)
    if not entries:
        st.info("Henüz PAPER izlemeye alınmış strateji yok.")
        return
    filter_value = st.radio("Göster", ["Aktif", "Tümü", "Tamamlanan", "Veri nedeniyle durdurulan"], horizontal=True)
    subset = [item for item in entries if filter_value=="Tümü" or
              (filter_value=="Aktif" and item["status"]=="active") or
              (filter_value=="Tamamlanan" and item["status"] in ("verified_paper","paper_gate_failed")) or
              (filter_value=="Veri nedeniyle durdurulan" and item["status"]=="paused_integrity")]
    if not subset:
        st.info("Bu görünümde strateji yok.")
        return
    st.dataframe([{
        "Varlık": item["asset"], "PAPER": item["sequence"], "Durum": status(item),
        "Başlangıç": item["start"], "Son ölçüm": item["cursor"] or "—",
        "PAPER net": pct(((item.get("progress") or {}).get("stats") or item.get("result") or {}).get("net"), signed=True),
        "Keşif net": pct((item["origin"].get("discovery") or {}).get("net"), signed=True),
        "Yakın dönem net": pct((item["origin"].get("validation") or {}).get("net"), signed=True),
    } for item in subset], hide_index=True)
    focus = st.selectbox("Strateji ayrıntısı", list(range(len(subset))),
                         format_func=lambda i: f"{subset[i]['asset']} · PAPER #{subset[i]['sequence']}")
    item = subset[focus]
    st.subheader(f"{item['asset']} · {status(item)}")
    render_model(item)
    paper, backtest = st.tabs(["Güncel PAPER", "İzleme öncesi backtest"])
    with paper:
        render_paper(item)
    with backtest:
        origin = item["origin"]
        if item.get("extended"):
            longer = item["extended"]
            st.caption(f"Ek uzun dönem backtesti · {longer['start']} – {longer['end']} · "
                       f"{duration(longer['start'], longer['end'])} · Net {pct(longer['net'], signed=True)}")
        audit = origin.get("validation", {}).get("execution_audit", {})
        if audit.get("status") == "matched":
            st.caption(f"Bağımsız işlem kontrolü: {audit['round_trips']} giriş ve çıkış doğrulandı.")
        elif audit.get("status") == "unsupported_fractional_sizing":
            st.caption("Bağımsız işlem kontrolü kademeli pozisyon büyüklüğünü kapsamıyor.")
        rows = history_table(origin)
        if rows:
            st.dataframe(rows, hide_index=True)
            st.caption("Getiriler maliyet sonrasıdır. Keşif ve yakın dönem pencereleri ayrı ölçümlerdir. "
                       "Getiriler yıllık getiri değil, belirtilen test bölümlerinin bileşik sonucudur. "
                       "Süre başlangıç ile bitiş arasındaki takvim farkıdır; ay ve yıl yaklaşık değerlerdir. "
                       "Alt dönemler ayrı test edilir; toplam kesintisiz bir portföy eğrisi değildir. "
                       "Düşüş, en zayıf alt dönemdeki maksimum düşüştür.")
            history_details(origin)
        else:
            st.info("Bu PAPER kaydında izleme öncesi backtest sonucu bulunamadı.")
        st.caption(f"Kaynak {origin.get('source', '—')} · Veri kapanışı {item['cutoff']} · "
                   f"Model maliyeti {origin.get('history_cost_bps', 2 * item['cost'])} baz puan/işlem yönü")
    with st.expander("Sabit strateji kuralları"):
        st.json(item["spec"], expanded=False)


@st.fragment(run_every="5m")
def live_view():
    if st.button("Veriyi yenile"):
        load_panel.clear()
    try:
        snapshot = load_panel(os.getenv("EAVERSE_DASHBOARD_FILE"))
        st.session_state["last_snapshot"] = snapshot
    except (OSError, ValueError, KeyError):
        snapshot = st.session_state.get("last_snapshot")
        st.warning("Güncel GitHub kaydı alınamadı. " +
                   ("Son açılan kayıt gösteriliyor." if snapshot else
                    "Bir sonraki başarılı araştırma turundan sonra tekrar yükleyin."))
    if snapshot:
        render_panel(snapshot)


st.title("Eaverse PAPER izlemesi")
live_view()

