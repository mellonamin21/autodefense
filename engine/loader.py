import copy
import json
import math
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ORIGINAL_DATA_PATH = REPO_ROOT / "data" / "senaryo-1-tedarik-verisi.json"
SYNTHETIC_DATA_PATH = REPO_ROOT / "data" / "synthetic" / "senaryo-1-genisletilmis.json"
SYNTHETIC_SCENARIOS_PATH = REPO_ROOT / "data" / "synthetic" / "senaryolar.json"
DEFAULT_RULES_PATH = REPO_ROOT / "rules" / "rules.json"
SYNTHETIC_NOTICE = "Sentetik veri: test amaçlıdır, gerçek dünya doğruluğunu kanıtlamaz."


def _require_number(val, field: str, *, allow_zero: bool = True) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise TypeError(f"{field} sayısal olmalıdır (bulunan: {type(val).__name__}).")
    num = float(val)
    if not math.isfinite(num):
        raise ValueError(f"{field} sonlu bir sayı olmalıdır.")
    if allow_zero and num < 0:
        raise ValueError(f"{field} negatif olamaz (bulunan: {num}).")
    if not allow_zero and num <= 0:
        raise ValueError(f"{field} pozitif olmalıdır (bulunan: {num}).")
    return num


def validate_state(state: dict) -> dict:
    """Yüklenen senaryo JSON verisinin tip, boşluk ve aralık kurallarını doğrular."""
    if not isinstance(state, dict):
        raise TypeError("Senaryo verisi bir JSON nesnesi (dict) olmalıdır.")
    for key in ("components", "suppliers", "governance_rules"):
        if key not in state:
            raise ValueError(f"Senaryo verisinde zorunlu alan eksik: '{key}'.")
    if not isinstance(state["components"], list) or not state["components"]:
        raise ValueError("components alanı boş olmayan bir liste olmalıdır.")
    if not isinstance(state["suppliers"], list):
        raise ValueError("suppliers alanı bir liste olmalıdır.")
    if not isinstance(state["governance_rules"], dict):
        raise TypeError("governance_rules alanı bir sözlük olmalıdır.")

    for c in state["components"]:
        if not isinstance(c, dict):
            raise TypeError("Her bileşen kaydı sözlük olmalıdır.")
        cid = c.get("id")
        if not isinstance(cid, str) or not cid.strip():
            raise ValueError("Bileşen 'id' alanı boş olmayan metin olmalıdır.")
        if not isinstance(c.get("name"), str) or not c["name"].strip():
            raise ValueError(f"{cid}: 'name' alanı boş olmayan metin olmalıdır.")
        _require_number(c.get("current_stock"), f"{cid}.current_stock", allow_zero=True)
        _require_number(c.get("daily_consumption"), f"{cid}.daily_consumption", allow_zero=False)
        _require_number(c.get("target_coverage_days"), f"{cid}.target_coverage_days", allow_zero=False)
        _require_number(c.get("daily_stockout_penalty_usd"), f"{cid}.daily_stockout_penalty_usd", allow_zero=True)

    for s in state["suppliers"]:
        if not isinstance(s, dict):
            raise TypeError("Her tedarikçi kaydı sözlük olmalıdır.")
        sid = s.get("id")
        if not isinstance(sid, str) or not sid.strip():
            raise ValueError("Tedarikçi 'id' alanı boş olmayan metin olmalıdır.")
        if not isinstance(s.get("name"), str) or not s["name"].strip():
            raise ValueError(f"{sid}: 'name' alanı boş olmayan metin olmalıdır.")
        _require_number(s.get("lead_time_days"), f"{sid}.lead_time_days", allow_zero=False)
        rel = _require_number(s.get("reliability_score"), f"{sid}.reliability_score", allow_zero=True)
        risk = _require_number(s.get("route_disruption_risk"), f"{sid}.route_disruption_risk", allow_zero=True)
        if rel > 1.0:
            raise ValueError(f"{sid}.reliability_score 0..1 aralığında olmalıdır (bulunan: {rel}).")
        if risk > 1.0:
            raise ValueError(f"{sid}.route_disruption_risk 0..1 aralığında olmalıdır (bulunan: {risk}).")
        _require_number(s.get("fixed_shipping_cost_usd"), f"{sid}.fixed_shipping_cost_usd", allow_zero=True)
        caps = s.get("capabilities")
        if not isinstance(caps, dict):
            raise TypeError(f"{sid}.capabilities bir sözlük olmalıdır.")
        for cid, cap in caps.items():
            if not isinstance(cap, dict):
                raise TypeError(f"{sid}.capabilities.{cid} bir sözlük olmalıdır.")
            _require_number(cap.get("unit_cost"), f"{sid}.capabilities.{cid}.unit_cost", allow_zero=False)
            _require_number(cap.get("max_capacity"), f"{sid}.capabilities.{cid}.max_capacity", allow_zero=True)

    return state


def load_state(path=ORIGINAL_DATA_PATH):
    with open(Path(path), encoding="utf-8") as f:
        data = json.load(f)
    return validate_state(data)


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
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        scenarios = data.get("scenarios", [])
        if not isinstance(scenarios, list):
            raise ValueError("Senaryo JSON dosyasında 'scenarios' alanı liste olmalıdır.")
        return scenarios
    raise ValueError("Senaryo JSON dosyası liste veya sözlük olmalıdır.")


def load_rules(state, path=DEFAULT_RULES_PATH):
    """Önce rules/rules.json tabanını yükler, ardından state['governance_rules'] üzerine yazar."""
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
