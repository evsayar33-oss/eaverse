"""Small decision-oriented projection for the default Streamlit view."""
from __future__ import annotations
def summarize(payload):
    entries=payload.get("entries") or [];research=payload.get("research") or {};admission=research.get("paper_admission") or {};conditional=research.get("conditional_paper") or {};counts=conditional.get("counts") or {}
    active=[x for x in entries if x.get("status")=="active"];verified=[x for x in entries if x.get("status")=="verified_paper"];paused=[x for x in entries if x.get("status")=="paused_integrity" or x.get("data_paused")];waiting=(admission.get("candidate_counts") or {}).get("waiting",0)
    blocked={"PAPER veri sorunu":len(paused),"PAPER kabul kuyruğu":waiting,"Koşullu veri/kanıt bekleyen":sum(counts.get(k,0) for k in ("awaiting_archive","queued","waiting_source","waiting_history","waiting_calendar")),"Koşullu durdurulan":counts.get("conditional_paused",0)}
    return {"active":len(active),"verified":len(verified),"paused":len(paused),"waiting":waiting,"conditional_active":counts.get("conditional_active",0),"new_trials":research.get("new_trials",0)+research.get("new_event_trials",0),"tested_assets":research.get("tested_assets",0),"active_entries":active,"conditional_records":conditional.get("records") or [],"blockers":blocked}
