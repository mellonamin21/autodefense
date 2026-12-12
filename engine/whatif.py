# Hazır stres testi, canlı jüri ve sentetik senaryo uygulayıcısı
from __future__ import annotations

from typing import Any

PRESETS = {
    "TEST-1A: Tüketim +%40": {"cons": {"CMP-101": 13, "CMP-105": 10}},
    "TEST-1B: Kapasite şoku": {"cap": {("SUP-02", "CMP-101"): 20}, "lead": {"SUP-03": 7}},
    "TEST-1C: Otonomi eşiği 30.000 $": {"rule": {"auto_limit": 30000}},
    "JÜRİ: Otonomi 40.000 $ + SUP-02 +3 gün": {"rule": {"auto_limit": 40000}, "lead": {"SUP-02": 5}},
}

_GOV_TO_RULE = {
    "total_emergency_budget_usd": "total_budget",
    "auto_approve_budget_limit": "auto_limit",
    "manager_approve_budget_limit": "manager_limit",
    "max_budget_overrun_percent_for_auto": "max_overrun_pct",
    "max_acceptable_risk_for_auto": "max_risk_auto",
    "high_risk_threshold": "max_risk_manager",
    "critical_days_of_supply_threshold": "critical_dos",
    "warning_days_of_supply_threshold": "warning_dos",
    "override_requires_reason": "override_requires_reason",
}


_RULE_TO_GOV = {v: k for k, v in _GOV_TO_RULE.items()}


def preset_to_changes(preset: dict[str, Any]) -> dict[str, Any]:
    """Kısa anahtarlı PRESETS sözlüğünü apply_scenario_changes() uyumlu nokta-yollu (dot-path) formata çevirir."""
    changes: dict[str, Any] = {}
    for cid, val in preset.get("cons", {}).items():
        changes[f"{cid}.daily_consumption"] = val
    for cid, val in preset.get("stock", {}).items():
        changes[f"{cid}.current_stock"] = val
    for sid, val in preset.get("lead", {}).items():
        changes[f"{sid}.lead_time_days"] = val
    for (sid, cid), val in preset.get("cap", {}).items():
        changes[f"{sid}.capabilities.{cid}.max_capacity"] = val
    for rkey, val in preset.get("rule", {}).items():
        gov_key = _RULE_TO_GOV.get(rkey, rkey)
        changes[f"governance_rules.{gov_key}"] = val
    return changes


def apply_scenario_changes(
    state: dict[str, Any],
    rules: dict[str, Any],
    changes: dict[str, Any],
) -> None:
    """Nokta yollu senaryo değişikliklerini (changes) state ve rules üzerine uygular.

    Bilinmeyen bileşen/tedarikçi/yetkinlik ID'leri veya geçersiz yollar sessizce atlanmaz,
    KeyError veya ValueError fırlatır.
    """
    comp_by_id = {c["id"]: c for c in state.get("components", [])}
    sup_by_id = {s["id"]: s for s in state.get("suppliers", [])}

    for path, value in changes.items():
        if not isinstance(path, str) or "." not in path:
            raise ValueError(f"Geçersiz değişiklik yolu (nokta ayracı gerekli): {path!r}")
        head, *rest = path.split(".")
        if not head or any(not part for part in rest):
            raise ValueError(f"Geçersiz değişiklik yolu: {path!r}")

        if head == "governance_rules":
            field = rest[-1]
            state.setdefault("governance_rules", {})[field] = value
            if field in _GOV_TO_RULE:
                rules[_GOV_TO_RULE[field]] = value
        elif head == "disruption_event":
            field = rest[-1]
            state.setdefault("disruption_event", {})[field] = value
            if field == "expected_delay_days":
                delay = int(value)
                for c in state.get("components", []):
                    t = c.get("in_transit_delayed")
                    if t:
                        t["revised_eta_days"] = int(t["original_eta_days"]) + delay
        elif head in comp_by_id:
            node: Any = comp_by_id[head]
            for key in rest[:-1]:
                if not isinstance(node, dict) or key not in node:
                    raise KeyError(f"Bileşen yolu bulunamadı: {path}")
                node = node[key]
            node[rest[-1]] = value
        elif head in sup_by_id:
            node = sup_by_id[head]
            for key in rest[:-1]:
                if not isinstance(node, dict) or key not in node:
                    raise KeyError(f"Tedarikçi yolu bulunamadı: {path}")
                node = node[key]
            node[rest[-1]] = value
        else:
            raise KeyError(f"Bilinmeyen senaryo hedef ID'si: {head!r} (yol: {path!r})")

    # Etkilenen tedarikçi listesini güncel status alanıyla senkron tut
    if "disruption_event" in state:
        state["disruption_event"]["affected_supplier_ids"] = sorted(
            s["id"] for s in state.get("suppliers", []) if s.get("status") == "DISRUPTED"
        )
