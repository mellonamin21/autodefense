import json
import copy
from pathlib import Path

def load_state(path="data/senaryo-1-tedarik-verisi.json"):
    with open(Path(path), encoding="utf-8") as f:
        return json.load(f)

def clone(state):
    return copy.deepcopy(state)

def load_rules(state, path="rules/rules.json"):
    g = state["governance_rules"]
    rules = {
        "auto_limit": g["auto_approve_budget_limit"],
        "manager_limit": g["manager_approve_budget_limit"],
        "max_risk_auto": g["max_acceptable_risk_for_auto"],
        "max_risk_manager": 0.55,
        "max_overrun_pct": g["max_budget_overrun_percent_for_auto"],
        "total_budget": g["total_emergency_budget_usd"],
    }
    p = Path(path)
    if p.exists():
        with open(p, encoding="utf-8") as f:
            rules.update(json.load(f))
    return rules