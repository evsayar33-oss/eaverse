"""Small decision-oriented projection for the default Streamlit view."""
from __future__ import annotations
def summarize(payload):
    entries=payload.get("entries") or [];research=payload.get("research") or {};admission=research.get("paper_admission") or {};conditional=research.get("conditional_paper") or {};counts=conditional.get("counts") or {}
    forward=research.get("positive_forward") or {};fc=forward.get("counts",{})
    active=[x for x in entries if x.get("status")=="active"];verified=[x for x in entries if x.get("status")=="verified_paper"]
    active_issues=[x for x in active if x.get("data_paused")]
    archived_paused=[x for x in entries if x.get("status")=="paused_integrity"]
    revised=[x for x in entries if x.get("status")=="revised_before_start"]
    waiting=(admission.get("candidate_counts") or {}).get("waiting",0)
    capacity=research.get("capacity") or {};markets=research.get("markets") or {}
    blocked={"Aktif PAPER veri sorunu":len(active_issues),"PAPER kurtarma bekleyen":admission.get("coinbase_recovery_pending",0)+admission.get("equity_recovery_pending",0),"PAPER kabul kuyruğu":waiting,"Koşullu veri/kanıt bekleyen":sum(counts.get(k,0) for k in ("awaiting_archive","queued","waiting_source","waiting_history","waiting_calendar")),"Koşullu durdurulan":counts.get("conditional_paused",0),"Koşullu kurtarma bekleyen":counts.get("conditional_recovery_waiting",0),"Süre nedeniyle ertelenen varlık":capacity.get("deferred",0)}
    action={k:v for k,v in blocked.items() if v and k in ("Aktif PAPER veri sorunu","PAPER kurtarma bekleyen","Koşullu durdurulan","Koşullu kurtarma bekleyen")}
    return {"active":len(active),"verified":len(verified),"paused":len(active_issues),"archived_paused":len(archived_paused),"revised_before_start":len(revised),"waiting":waiting,"conditional_active":counts.get("conditional_active",0),"positive_forward_active":fc.get("forward_research_active",0),"positive_forward_waiting":sum(v for k,v in fc.items() if k in ("forward_research_queued","forward_research_awaiting_archive","forward_research_waiting_source","forward_research_waiting_history","forward_research_waiting_calendar")),"new_trials":research.get("new_trials",0)+research.get("new_event_trials",0),"tested_assets":research.get("tested_assets",0),"active_entries":active,"conditional_records":conditional.get("records") or [],"blockers":blocked,"action_required":action,"capacity":capacity,"market_rows":[{"Piyasa":name,"Planlanan":row.get("scheduled",0),"Taranan":row.get("screened",0),"Veri sorunu":row.get("unavailable",0)} for name,row in markets.items()]}
