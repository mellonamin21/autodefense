import copy
import json
import math
from pathlib import Path

from .ybs_rules import GOV_TO_RULE_KEY, load_base_rules_dict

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

    seen_comp_ids: set[str] = set()
    for c in state["components"]:
        if not isinstance(c, dict):
            raise TypeError("Her bileşen kaydı sözlük olmalıdır.")
        cid = c.get("id")
        if not isinstance(cid, str) or not cid.strip():
            raise ValueError("Bileşen 'id' alanı boş olmayan metin olmalıdır.")
        if cid in seen_comp_ids:
            raise ValueError(f"Yinelenen bileşen ID'si: '{cid}'.")
        seen_comp_ids.add(cid)
        if not isinstance(c.get("name"), str) or not c["name"].strip():
            raise ValueError(f"{cid}: 'name' alanı boş olmayan metin olmalıdır.")
        crit = c.get("criticality_level")
        if not isinstance(crit, str) or crit.strip().upper() not in {"CRITICAL", "HIGH", "MEDIUM", "LOW"}:
            raise ValueError(
                f"{cid}.criticality_level CRITICAL/HIGH/MEDIUM/LOW değerlerinden biri olmalıdır (bulunan: {crit!r})."
            )
        _require_number(c.get("current_stock"), f"{cid}.current_stock", allow_zero=True)
        _require_number(c.get("daily_consumption"), f"{cid}.daily_consumption", allow_zero=False)
        if "safety_stock" in c and c["safety_stock"] is not None:
            _require_number(c.get("safety_stock"), f"{cid}.safety_stock", allow_zero=True)
        _require_number(c.get("target_coverage_days"), f"{cid}.target_coverage_days", allow_zero=False)
        _require_number(c.get("daily_stockout_penalty_usd"), f"{cid}.daily_stockout_penalty_usd", allow_zero=True)
        transit = c.get("in_transit_delayed")
        if transit is not None:
            if not isinstance(transit, dict):
                raise TypeError(f"{cid}.in_transit_delayed bir sözlük veya null olmalıdır.")
            _require_number(transit.get("quantity"), f"{cid}.in_transit_delayed.quantity", allow_zero=False)
            _require_number(transit.get("original_eta_days"), f"{cid}.in_transit_delayed.original_eta_days", allow_zero=True)
            _require_number(transit.get("revised_eta_days"), f"{cid}.in_transit_delayed.revised_eta_days", allow_zero=True)

    seen_sup_ids: set[str] = set()
    for s in state["suppliers"]:
        if not isinstance(s, dict):
            raise TypeError("Her tedarikçi kaydı sözlük olmalıdır.")
        sid = s.get("id")
        if not isinstance(sid, str) or not sid.strip():
            raise ValueError("Tedarikçi 'id' alanı boş olmayan metin olmalıdır.")
        if sid in seen_sup_ids:
            raise ValueError(f"Yinelenen tedarikçi ID'si: '{sid}'.")
        seen_sup_ids.add(sid)
        if not isinstance(s.get("name"), str) or not s["name"].strip():
            raise ValueError(f"{sid}: 'name' alanı boş olmayan metin olmalıdır.")
        if "status" in s and s["status"] is not None:
            st_val = str(s["status"]).strip().upper()
            if st_val not in {"ACTIVE", "DISRUPTED"}:
                raise ValueError(f"{sid}.status ACTIVE veya DISRUPTED olmalıdır (bulunan: {s['status']!r}).")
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

    gov = state["governance_rules"]
    for gov_key in (
        "total_emergency_budget_usd",
        "auto_approve_budget_limit",
        "manager_approve_budget_limit",
        "max_budget_overrun_percent_for_auto",
        "auto_order_revert_window_minutes",
    ):
        if gov_key in gov:
            _require_number(gov[gov_key], f"governance_rules.{gov_key}", allow_zero=True)
    for gov_key in ("critical_days_of_supply_threshold", "warning_days_of_supply_threshold"):
        if gov_key in gov:
            _require_number(gov[gov_key], f"governance_rules.{gov_key}", allow_zero=False)
    for gov_key in ("max_acceptable_risk_for_auto", "high_risk_threshold"):
        if gov_key in gov:
            rval = _require_number(gov[gov_key], f"governance_rules.{gov_key}", allow_zero=True)
            if rval > 1.0:
                raise ValueError(f"governance_rules.{gov_key} 0..1 aralığında olmalıdır (bulunan: {rval}).")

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
    p = Path(path)
    rules = load_base_rules_dict(p) if p.is_file() else {}

    g = state.get("governance_rules", {})
    for gov_key, rule_key in GOV_TO_RULE_KEY.items():
        if gov_key in g:
            rules[rule_key] = g[gov_key]
    return rules
