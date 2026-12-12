"""engine/kpi.py - Plan çıktısı ve denetim izinden 5 ölçülebilir KPI üretir."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .audit import AuditLog
from .governance import Level, evaluate_plan_governance
from .ybs_rules import YbsRules, resolve_ybs_rules

_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class Kpi:
    name: str
    category: str
    value: float | None   # None = henüz ölçülemedi
    unit: str
    target: str
    ok: bool | None
    formula: str
    source: str


def baseline_unit_costs(state: dict[str, Any]) -> dict[str, float]:
    """Baz birim fiyat: geciken sevkiyatın tedarikçisi; yoksa en ucuz teklif."""
    out: dict[str, float] = {}
    suppliers = state.get("suppliers", [])
    for comp in state.get("components", []):
        cid = comp["id"]
        offers: dict[str, float] = {}
        for supplier in suppliers:
            caps = supplier.get("capabilities") or {}
            if cid in caps:
                offers[supplier["id"]] = float(caps[cid]["unit_cost"])
        if not offers:
            continue
        delayed = comp.get("in_transit_delayed")
        primary = delayed.get("supplier_id") if isinstance(delayed, dict) else None
        out[cid] = offers.get(primary, min(offers.values()))
    return out


def no_action_penalty_usd(state: dict[str, Any], include_transit: bool = False) -> float:
    """Hiç acil sipariş verilmezse hedef kapsama süresinde oluşacak toplam tükenme cezası."""
    total = 0.0
    for comp in state.get("components", []):
        stock = float(comp["current_stock"])
        cons = float(comp["daily_consumption"])
        horizon = int(math.ceil(float(comp["target_coverage_days"])))
        pen = float(comp["daily_stockout_penalty_usd"])
        if cons <= 0 or horizon <= 0:
            continue
        arrivals: list[tuple[float, float]] = []
        transit = comp.get("in_transit_delayed")
        if include_transit and isinstance(transit, dict):
            arrivals.append((float(transit["revised_eta_days"]), float(transit["quantity"])))
        days = 0.0
        for d in range(1, horizon + 1):
            inv = stock + sum(q for ar, q in arrivals if ar <= d) - cons * d
            if inv < 0:
                days += min(1.0, -inv / cons)
        total += days * pen
    return total


def _check(value: float | None, limit: float, lower_is_better: bool) -> bool | None:
    if value is None:
        return None
    if lower_is_better:
        return value <= limit + _EPS
    return value >= limit - _EPS


_KPI_LEGACY_ALIASES: dict[str, str] = {
    "Otonom Karar İsabeti": "Otonom Öneri Kabul Oranı",
}


def get_kpi(kpis: list[Kpi], name: str) -> Kpi:
    """KPI listesinden isimle (geriye dönük takma ad destekli) KPI döndürür."""
    canonical = _KPI_LEGACY_ALIASES.get(name, name)
    for k in kpis:
        if k.name == canonical or k.name == name:
            return k
    raise KeyError(name)


def compute_kpis(
    plan: dict[str, Any],
    state: dict[str, Any],
    log: AuditLog,
    rules: YbsRules | dict[str, Any] | None = None,
    gov_result: dict[str, Any] | None = None,
) -> list[Kpi]:
    """5 operasyonel/yönetişim KPI'ını doğrudan sistem çıktısından tutarlı biçimde hesaplar."""
    r = resolve_ybs_rules(rules, state)
    gov = gov_result if gov_result is not None else evaluate_plan_governance(plan, state, r)
    t = r.kpi_targets

    n_crit = sum(
        1
        for c in state.get("components", [])
        if str(c.get("criticality_level", "")).strip().upper() == "CRITICAL"
    )
    crit_stockouts = set(gov["critical_stockout_ids"])
    stockout_pct = (len(crit_stockouts) / n_crit * 100.0) if n_crit else None

    base_costs = baseline_unit_costs(state)
    lines = gov["lines"]
    # Bütçe kontrolü ile aynı toplam maliyet tanımı: mal bedeli + sabit nakliye toplamı
    shipping_in_lines = sum(item.get("shipping_share", 0.0) for item in lines)
    plan_total_cost = sum(item["amount"] for item in lines)
    if shipping_in_lines <= _EPS and "shipping" in plan:
        plan_total_cost += float(plan["shipping"])

    base_total = sum(
        item["qty"] * base_costs.get(item["component"], item["unit_cost"])
        for item in lines
    )
    cost_deviation = (
        (plan_total_cost - base_total) / base_total * 100.0
        if base_total > _EPS
        else None
    )

    auto_allowed = bool(gov.get("auto_total_allowed", True))
    auto_targets = {
        item["key"] for item in lines if item["level"] == Level.AUTO and auto_allowed
    }
    human_targets = {
        item["key"] for item in lines if item["level"] > Level.AUTO or not auto_allowed
    }
    require_gate = gov["plan_level"] > Level.AUTO
    minutes = log.plan_decision_minutes(
        auto_targets=auto_targets,
        human_targets=human_targets,
        require_plan_gate=require_gate,
    )
    acceptance = log.recommendation_acceptance_pct()
    auto_share = (
        len(auto_targets) / len(lines) * 100.0
        if lines
        else None
    )

    return [
        Kpi(
            name="Kritik Stok Tükenme Oranı",
            category="Operasyonel",
            value=stockout_pct,
            unit="%",
            target=f"<= %{t['critical_stockout_rate_max_pct']:g}",
            ok=_check(stockout_pct, t["critical_stockout_rate_max_pct"], lower_is_better=True),
            formula="tükenme/eksik yaşayan CRITICAL bileşen / toplam CRITICAL bileşen x 100",
            source="Bileşen sonuç tablosu",
        ),
        Kpi(
            name="Kriz Karar Süresi",
            category="Süreç",
            value=minutes,
            unit="dk",
            target=f"<= {t['decision_time_max_min']:g} dk",
            ok=_check(minutes, t["decision_time_max_min"], lower_is_better=True),
            formula="tüm zorunlu onaylar tamamlandığında (son onay zamanı - kesinti tespit zamanı)",
            source="Denetim izi (eksik onay varsa ölçülmedi)",
        ),
        Kpi(
            name="Acil Maliyet Sapması",
            category="Finansal",
            value=cost_deviation,
            unit="%",
            target=f"<= %{t['cost_deviation_max_pct']:g}",
            ok=_check(cost_deviation, t["cost_deviation_max_pct"], lower_is_better=True),
            formula="(acil plan toplam maliyeti [mal + sabit nakliye] - baz mal bedeli) / baz mal bedeli x 100",
            source="Plan karşılaştırma (bütçe toplamı ile tutarlı)",
        ),
        Kpi(
            name="Otonom Öneri Kabul Oranı",
            category="Yönetişim",
            value=acceptance,
            unit="%",
            target=f">= %{t['autonomy_accuracy_min_pct']:g}",
            ok=_check(acceptance, t["autonomy_accuracy_min_pct"], lower_is_better=False),
            formula="değiştirilmeden kabul edilen tekil öneri / toplam tekil öneri x 100 (saha doğrulaması değildir)",
            source="Denetim izi (tekilleştirilmiş)",
        ),
        Kpi(
            name="Otonom Sipariş Payı",
            category="Yönetişim (Bilgi)",
            value=auto_share,
            unit="%",
            target="bilgi",
            ok=None,
            formula="Seviye 0 sipariş satırı / toplam sipariş satırı x 100",
            source="Satır bazlı onay kuyruğu",
        ),
    ]
