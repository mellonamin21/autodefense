"""engine/ybs_rules.py - YBS kural dosyası (rules/rules.json) ve senaryo eşiklerini birleştirir.

Tek doğruluk kaynağı ilkesi:
- Temel YBS eşikleri rules/rules.json dosyasından yüklenir.
- Senaryo JSON'undaki (What-If yamalanmış) governance_rules ve arayüzdeki canlı
  rules sözlüğü sırasıyla üzerine uygulanır.
- Kod içinde hiçbir iş eşiği sabit yazılmaz.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_RULES_PATH = Path(__file__).resolve().parent.parent / "rules" / "rules.json"

_REQUIRED_KEYS = (
    "auto_limit",
    "manager_limit",
    "max_risk_auto",
    "max_risk_manager",
    "max_overrun_pct",
    "total_budget",
    "critical_dos",
    "warning_dos",
    "override_requires_reason",
    "auto_order_revert_window_minutes",
    "criticality_weights",
    "profiles",
    "sla_minutes",
    "kpi_targets",
)

_REQUIRED_KPI_KEYS = (
    "critical_stockout_rate_max_pct",
    "decision_time_max_min",
    "cost_deviation_max_pct",
    "autonomy_accuracy_min_pct",
)

_GOV_TO_RULE_KEY = {
    "total_emergency_budget_usd": "total_budget",
    "auto_approve_budget_limit": "auto_limit",
    "manager_approve_budget_limit": "manager_limit",
    "max_budget_overrun_percent_for_auto": "max_overrun_pct",
    "max_acceptable_risk_for_auto": "max_risk_auto",
    "high_risk_threshold": "max_risk_manager",
    "critical_days_of_supply_threshold": "critical_dos",
    "warning_days_of_supply_threshold": "warning_dos",
    "override_requires_reason": "override_requires_reason",
    "auto_order_revert_window_minutes": "auto_order_revert_window_minutes",
}


@dataclass(frozen=True, slots=True)
class YbsRules:
    total_budget: float
    auto_limit: float
    manager_limit: float
    max_overrun_pct: float
    max_risk_auto: float
    max_risk_manager: float
    critical_dos: float
    warning_dos: float
    override_requires_reason: bool
    revert_window_min: int
    criticality_weights: dict[str, float]
    profiles: dict[str, dict[str, float]]
    sla_minutes: dict[int, int]
    kpi_targets: dict[str, float]
    enforce_same_supplier_cumulative: bool = True
    enforce_same_component_cumulative: bool = True
    enforce_total_auto_cumulative: bool = True
    supplier_concentration_warning_pct: float = 60.0
    component_concentration_warning_pct: float = 50.0
    budget_scenario_steps_pct: tuple[float, ...] = (0.0, 5.0, 10.0, 15.0, 20.0, 30.0)
    deadline_safety_buffer_days: float = 0.5

    def sla_for(self, level: int) -> int:
        """Verilen yetki seviyesi (0/1/2) için SLA süresini (dakika) döndürür."""
        return self.sla_minutes[int(level)]


def _check_keys(data: dict[str, Any], required: tuple[str, ...], source: str) -> None:
    missing = [k for k in required if k not in data]
    if missing:
        raise ValueError(f"{source} içinde zorunlu alanlar eksik: {', '.join(missing)}")


def resolve_ybs_rules(
    rules: dict[str, Any] | YbsRules | None = None,
    state: dict[str, Any] | None = None,
    rules_path: Path | str = DEFAULT_RULES_PATH,
) -> YbsRules:
    """rules/rules.json + state['governance_rules'] + canlı UI rules sözlüğünü birleştirir.

    Öncelik sırası (düşükten yükseğe):
    1. rules/rules.json (YBS taban konfigürasyonu)
    2. state['governance_rules'] (senaryo JSON'u / What-If yamaları)
    3. rules (Streamlit kaydırıcılarından gelen canlı sözlük)
    """
    if isinstance(rules, YbsRules):
        return rules

    path = Path(rules_path)
    if not path.is_file():
        raise FileNotFoundError(f"YBS kural dosyası bulunamadı: {path}")

    merged: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))

    if state is not None:
        gov = state.get("governance_rules")
        if isinstance(gov, dict):
            for gov_key, rule_key in _GOV_TO_RULE_KEY.items():
                if gov_key in gov:
                    merged[rule_key] = gov[gov_key]

    if rules is not None:
        if not isinstance(rules, dict):
            raise TypeError("rules parametresi dict, YbsRules veya None olmalıdır.")
        for key, value in rules.items():
            mapped = _GOV_TO_RULE_KEY.get(key, key)
            merged[mapped] = value

    _check_keys(merged, _REQUIRED_KEYS, str(path.name))
    _check_keys(merged["kpi_targets"], _REQUIRED_KPI_KEYS, f"{path.name}:kpi_targets")

    crit_weights = {
        str(k).strip().upper(): float(v) for k, v in merged["criticality_weights"].items()
    }
    _check_keys(crit_weights, ("CRITICAL", "HIGH", "MEDIUM"), f"{path.name}:criticality_weights")
    crit_weights.setdefault("LOW", 0.5)
    for k, v in crit_weights.items():
        if v <= 0:
            raise ValueError(f"Kritiklik ağırlığı pozitif olmalıdır: {k}={v}")

    sla_minutes = {int(k): int(v) for k, v in merged["sla_minutes"].items()}
    for lvl in (0, 1, 2):
        if lvl not in sla_minutes:
            raise ValueError(f"sla_minutes içinde seviye {lvl} tanımlı değil.")
        if sla_minutes[lvl] < 0:
            raise ValueError(f"SLA süresi negatif olamaz: seviye {lvl}")

    profiles: dict[str, dict[str, float]] = {}
    for name, weights in merged["profiles"].items():
        if not isinstance(weights, dict):
            raise ValueError(f"Profil '{name}' ağırlıkları sözlük olmalıdır.")
        norm = {}
        for axis in ("cost", "time", "risk"):
            if axis not in weights:
                raise ValueError(f"Profil '{name}' içinde '{axis}' ağırlığı eksik.")
            val = float(weights[axis])
            if val < 0:
                raise ValueError(f"Profil '{name}' içinde '{axis}' negatif olamaz.")
            norm[axis] = val
        total_w = sum(norm.values())
        if not math.isclose(total_w, 1.0, abs_tol=1e-6):
            raise ValueError(f"Profil '{name}' ağırlık toplamı 1.0 olmalı (bulunan: {total_w:.4f}).")
        profiles[str(name)] = norm

    cum_cfg = merged.get("cumulative_authority") or {}
    if not isinstance(cum_cfg, dict):
        raise ValueError("cumulative_authority bir sözlük olmalıdır.")
    raw_steps = merged.get("budget_scenario_overrun_steps_pct", [0, 5, 10, 15, 20, 30])
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ValueError("budget_scenario_overrun_steps_pct boş olmayan liste olmalıdır.")
    budget_steps = tuple(float(x) for x in raw_steps)
    if any(s < 0 for s in budget_steps):
        raise ValueError("Bütçe senaryo adımları negatif olamaz.")
    if not any(math.isclose(s, 0.0, abs_tol=1e-9) for s in budget_steps):
        budget_steps = (0.0, *budget_steps)
    safety_buffer = float(merged.get("deadline_safety_buffer_days", 0.5))

    resolved = YbsRules(
        total_budget=float(merged["total_budget"]),
        auto_limit=float(merged["auto_limit"]),
        manager_limit=float(merged["manager_limit"]),
        max_overrun_pct=float(merged["max_overrun_pct"]),
        max_risk_auto=float(merged["max_risk_auto"]),
        max_risk_manager=float(merged["max_risk_manager"]),
        critical_dos=float(merged["critical_dos"]),
        warning_dos=float(merged["warning_dos"]),
        override_requires_reason=bool(merged["override_requires_reason"]),
        revert_window_min=int(merged["auto_order_revert_window_minutes"]),
        criticality_weights=crit_weights,
        profiles=profiles,
        sla_minutes=sla_minutes,
        kpi_targets={str(k): float(v) for k, v in merged["kpi_targets"].items()},
        enforce_same_supplier_cumulative=bool(cum_cfg.get("enforce_same_supplier", True)),
        enforce_same_component_cumulative=bool(cum_cfg.get("enforce_same_component", True)),
        enforce_total_auto_cumulative=bool(cum_cfg.get("enforce_total_auto_commitment", True)),
        supplier_concentration_warning_pct=float(cum_cfg.get("supplier_concentration_warning_pct", 60.0)),
        component_concentration_warning_pct=float(cum_cfg.get("component_concentration_warning_pct", 50.0)),
        budget_scenario_steps_pct=budget_steps,
        deadline_safety_buffer_days=safety_buffer,
    )

    if resolved.total_budget < 0:
        raise ValueError("Toplam acil bütçe negatif olamaz.")
    if resolved.auto_limit < 0 or resolved.manager_limit < 0:
        raise ValueError("Onay bütçe limitleri negatif olamaz.")
    if resolved.auto_limit > resolved.manager_limit:
        raise ValueError("Otonom limit, yönetici limitinden büyük olamaz.")
    if resolved.max_overrun_pct < 0:
        raise ValueError("Maksimum bütçe aşım yüzdesi negatif olamaz.")
    if not 0.0 <= resolved.max_risk_auto <= resolved.max_risk_manager <= 1.0:
        raise ValueError("Risk eşikleri 0 <= otonom <= yönetici <= 1 olmalı.")
    if resolved.critical_dos <= 0 or resolved.warning_dos < resolved.critical_dos:
        raise ValueError("Stok ömrü eşikleri 0 < kritik <= uyarı şeklinde olmalı.")
    if resolved.revert_window_min < 0:
        raise ValueError("Otonom geri alma penceresi negatif olamaz.")
    if resolved.deadline_safety_buffer_days < 0:
        raise ValueError("Karar son saati güvenlik tamponu negatif olamaz.")

    return resolved
