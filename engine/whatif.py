# Hazır stres testi, canlı jüri ve sentetik senaryo uygulayıcısı
from __future__ import annotations

import math
from typing import Any

from .ybs_rules import GOV_TO_RULE_KEY

PRESETS = {
    "TEST-1A: Tüketim +%40": {"cons": {"CMP-101": 13, "CMP-105": 10}},
    "TEST-1B: Kapasite şoku": {"cap": {("SUP-02", "CMP-101"): 20}, "lead": {"SUP-03": 7}},
    "TEST-1C: Otonomi eşiği 30.000 $": {"rule": {"auto_limit": 30000}},
    "JÜRİ: Otonomi 40.000 $ + SUP-02 +3 gün": {"rule": {"auto_limit": 40000}, "lead": {"SUP-02": 5}},
}

_GOV_TO_RULE = GOV_TO_RULE_KEY
_RULE_TO_GOV = {v: k for k, v in _GOV_TO_RULE.items()}
_POSITIVE_FIELDS = frozenset({"daily_consumption", "target_coverage_days", "lead_time_days", "unit_cost"})
_NON_NEGATIVE_FIELDS = frozenset({"current_stock", "safety_stock", "daily_stockout_penalty_usd", "max_capacity", "fixed_shipping_cost_usd", "expected_delay_days"})
_UNIT_INTERVAL_FIELDS = frozenset({"reliability_score", "route_disruption_risk"})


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
            if len(rest) != 1:
                raise ValueError(f"Geçersiz governance_rules yolu: {path!r}")
            field = rest[0]
            if field in _GOV_TO_RULE:
                state.setdefault("governance_rules", {})[field] = value
                rules[_GOV_TO_RULE[field]] = value
            elif field in _RULE_TO_GOV:
                gov_key = _RULE_TO_GOV[field]
                state.setdefault("governance_rules", {})[gov_key] = value
                rules[field] = value
            else:
                state.setdefault("governance_rules", {})[field] = value
        elif head == "disruption_event":
            if len(rest) != 1:
                raise ValueError(f"Geçersiz disruption_event yolu: {path!r}")
            field = rest[0]
            if field == "expected_delay_days":
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) < 0:
                    raise ValueError(f"disruption_event.expected_delay_days negatif olmayan sayı olmalıdır: {value!r}")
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
            leaf = rest[-1]
            if not isinstance(node, dict) or leaf not in node:
                raise KeyError(f"Bileşen alanı bulunamadı: {path}")
            _validate_leaf_value(path, leaf, value)
            node[leaf] = value
        elif head in sup_by_id:
            node = sup_by_id[head]
            for key in rest[:-1]:
                if not isinstance(node, dict) or key not in node:
                    raise KeyError(f"Tedarikçi yolu bulunamadı: {path}")
                node = node[key]
            leaf = rest[-1]
            if not isinstance(node, dict) or leaf not in node:
                raise KeyError(f"Tedarikçi alanı bulunamadı: {path}")
            _validate_leaf_value(path, leaf, value)
            node[leaf] = value
        else:
            raise KeyError(f"Bilinmeyen senaryo hedef ID'si: {head!r} (yol: {path!r})")

    # Etkilenen tedarikçi listesini güncel status alanıyla senkron tut
    if "disruption_event" in state:
        state["disruption_event"]["affected_supplier_ids"] = sorted(
            s["id"]
            for s in state.get("suppliers", [])
            if str(s.get("status", "")).strip().upper() == "DISRUPTED"
        )


def _validate_leaf_value(path: str, leaf: str, value: Any) -> None:
    if leaf in _POSITIVE_FIELDS:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) <= 0:
            raise ValueError(f"{path} pozitif bir sayı olmalıdır (bulunan: {value!r}).")
    elif leaf in _NON_NEGATIVE_FIELDS:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or float(value) < 0:
            raise ValueError(f"{path} negatif olmayan bir sayı olmalıdır (bulunan: {value!r}).")
    elif leaf in _UNIT_INTERVAL_FIELDS:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) or not 0.0 <= float(value) <= 1.0:
            raise ValueError(f"{path} 0..1 aralığında olmalıdır (bulunan: {value!r}).")
    elif leaf == "status":
        if not isinstance(value, str) or value.strip().upper() not in {"ACTIVE", "DISRUPTED"}:
            raise ValueError(f"{path} ACTIVE veya DISRUPTED olmalıdır (bulunan: {value!r}).")
