import copy
import json
from pathlib import Path

ORIGINAL_DATA_PATH = "data/senaryo-1-tedarik-verisi.json"
SYNTHETIC_DATA_PATH = "data/synthetic/senaryo-1-genisletilmis.json"
SYNTHETIC_SCENARIOS_PATH = "data/synthetic/senaryolar.json"
SYNTHETIC_NOTICE = "Sentetik veri: test amaçlıdır, gerçek dünya doğruluğunu kanıtlamaz."


def load_state(path=ORIGINAL_DATA_PATH):
    with open(Path(path), encoding="utf-8") as f:
        return json.load(f)


def clone(state):
    return copy.deepcopy(state)


def is_synthetic_dataset(state) -> bool:
    meta = state.get("metadata")
    if isinstance(meta, dict) and meta.get("is_synthetic"):
        return True
    return any(c.get("is_synthetic") for c in state.get("components", []))


def load_scenarios(path=SYNTHETIC_SCENARIOS_PATH):
    p = Path(path)
    if not p.exists():
        return []
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("scenarios", data if isinstance(data, list) else [])


def load_rules(state, path="rules/rules.json"):
    """Önce rules/rules.json tabanını yükler, ardından state['governance_rules'] üzerine yazar.

    Böylece orijinal veriyle sonuç birebir aynı kalırken, sentetik veri ve bütçe/eşik
    senaryolarındaki özel eşikler sabit rules.json değerleriyle ezilmez.
    """
    rules = {"max_risk_manager": 0.55}
    p = Path(path)
    if p.exists():
        with open(p, encoding="utf-8") as f:
            rules.update(json.load(f))

    g = state.get("governance_rules", {})
    mapping = {
        "auto_approve_budget_limit": "auto_limit",
        "manager_approve_budget_limit": "manager_limit",
        "max_acceptable_risk_for_auto": "max_risk_auto",
        "high_risk_threshold": "max_risk_manager",
        "max_budget_overrun_percent_for_auto": "max_overrun_pct",
        "total_emergency_budget_usd": "total_budget",
        "critical_days_of_supply_threshold": "critical_dos",
        "warning_days_of_supply_threshold": "warning_dos",
        "override_requires_reason": "override_requires_reason",
    }
    for gov_key, rule_key in mapping.items():
        if gov_key in g:
            rules[rule_key] = g[gov_key]
    return rules
