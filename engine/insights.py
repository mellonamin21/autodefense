"""engine/insights.py - Senaryo PDF'inin istediği ek analizler (arayüzden bağımsız, saf Python)."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from .allocate import supplier_risk as _supplier_risk
from .governance import LEVEL_LABELS, LEVEL_OWNERS, Level, usd
from .inventory import analyze_components

_EPS = 1e-9
_DEFAULT_CRIT_WEIGHTS = {"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0.5}


# 1. Darboğaz: stok ömrü + tükenme tarihi + Stok Tükenme Riski
def stockout_risk_score(dos: float, criticality: str, rules: dict[str, Any]) -> float:
    """0-100 skor = 100 x aciliyet x kritiklik.
    aciliyet  = 1 - dos / (2 x warning_dos)
    kritiklik = 0.5 + 0.5 x w(kritiklik) / w_max
    """
    warn = float(rules.get("warning_dos", 8))
    weights = rules.get("criticality_weights") or _DEFAULT_CRIT_WEIGHTS
    w_max = max(float(v) for v in weights.values()) or 1.0
    w = float(weights.get(str(criticality).upper(), 1.0))
    if math.isinf(dos):
        return 0.0
    urgency = min(1.0, max(0.0, 1.0 - dos / (2.0 * warn))) if warn > 0 else (1.0 if dos <= 0 else 0.0)
    return round(100.0 * urgency * (0.5 + 0.5 * w / w_max), 1)


def _sim_date(state: dict[str, Any]) -> date:
    raw = state.get("simulation_date")
    try:
        return date.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return date.today()


def enrich_components(
    state: dict[str, Any],
    rules: dict[str, Any],
    base_state: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """`analyze_components` çıktısına tükenme tarihi, güvenlik stoğu ve risk skoru ekler."""
    rows = analyze_components(state, rules=rules)
    comp = {c["id"]: c for c in state["components"]}
    base_dos: dict[str, float] = {}
    if base_state is not None:
        for c in base_state["components"]:
            cons = c["daily_consumption"]
            base_dos[c["id"]] = (c["current_stock"] / cons) if cons > 0 else float("inf")
    today = _sim_date(state)

    out: list[dict[str, Any]] = []
    for row in rows:
        c = comp[row["Bileşen"]]
        cons = c["daily_consumption"]
        stock = c["current_stock"]
        dos = (stock / cons) if cons > 0 else float("inf")
        safety = c.get("safety_stock", 0)
        if math.isinf(dos):
            stockout_date, ss_days = "—", float("inf")
        else:
            stockout_date = (today + timedelta(days=math.floor(dos))).isoformat()
            ss_days = max(0.0, (stock - safety) / cons)
        transit = c.get("in_transit_delayed")
        if not transit:
            transit_txt = "Yok"
        else:
            eta = transit["revised_eta_days"]
            transit_txt = (
                f"Geç kalıyor (ETA {eta} g > stok ömrü {dos:.1f} g)" if eta > dos + _EPS
                else f"Zamanında (ETA {eta} g)"
            )
        new = dict(row)
        new["Güvenlik stoğu"] = safety
        new["Güvenlik stoğuna kalan (gün)"] = round(ss_days, 1) if not math.isinf(ss_days) else float("inf")
        new["Tükenme tarihi"] = stockout_date
        new["Yoldaki sevkiyat"] = transit_txt
        new["Tükenme riski (0-100)"] = stockout_risk_score(dos, c["criticality_level"], rules)
        if base_dos:
            b = base_dos.get(c["id"])
            new["Δ stok ömrü (gün)"] = (
                round(dos - b, 1) if b is not None and not math.isinf(dos) and not math.isinf(b) else 0.0
            )
        out.append(new)
    return out


def bottleneck_alerts(rows: list[dict[str, Any]], limit: int = 5) -> list[str]:
    """En acil darboğazlar için tek satırlık uyarı metinleri."""
    risky = [r for r in rows if r["Durum"] in ("KRİTİK", "UYARI")]
    risky.sort(key=lambda r: (r["Stok ömrü (gün)"], -r["Tükenme riski (0-100)"]))
    msgs = []
    for r in risky[:limit]:
        msgs.append(
            f"{r['Bileşen']} ({r['Kritiklik']}): stok {r['Stok ömrü (gün)']} gün sonra "
            f"({r['Tükenme tarihi']}) tükenir · güvenlik stoğuna {r['Güvenlik stoğuna kalan (gün)']} gün · "
            f"risk {r['Tükenme riski (0-100)']}/100 [{r['Durum']}]"
        )
    return msgs


# 2. Bileşen bazlı alternatif tedarikçi / rota kıyası
def component_alternatives(
    state: dict[str, Any],
    component_id: str,
    weights: tuple[float, float, float] = (0.40, 0.30, 0.30),
    use_penalty: bool = True,
    coverage_days: float | None = None,
    include_transit: bool = False,
) -> list[dict[str, Any]]:
    """Tüm tedarikçi/rota seçeneklerini skorlayıp sıralar. DISRUPTED olanlar listelenir ama skor dışıdır."""
    comp = next((c for c in state["components"] if c["id"] == component_id), None)
    if comp is None:
        raise KeyError(f"Bileşen bulunamadı: {component_id}")
    cons = comp["daily_consumption"]
    dos = comp["current_stock"] / cons if cons > 0 else float("inf")
    cov = float(coverage_days if coverage_days is not None else comp["target_coverage_days"])
    raw_need = cov * cons - comp["current_stock"]
    t = comp.get("in_transit_delayed")
    if include_transit and t and t["revised_eta_days"] <= cov:
        raw_need -= t["quantity"]
    need = max(0, math.ceil(raw_need))
    pen = comp["daily_stockout_penalty_usd"]
    wc, wt, wr = weights

    rows: list[dict[str, Any]] = []
    for s in state["suppliers"]:
        cap = s["capabilities"].get(component_id)
        if not cap or cap["max_capacity"] <= 0:
            continue
        gap = max(0.0, s["lead_time_days"] - dos) if not math.isinf(dos) else 0.0
        eff = cap["unit_cost"] + (gap * pen / max(need, 1) if use_penalty else 0.0)
        raw_risk = _supplier_risk(s)
        qty_full = min(need, cap["max_capacity"])
        rows.append({
            "supplier": s["id"],
            "name": s["name"],
            "mode": s["route_mode"],
            "status": s["status"],
            "lead_time": s["lead_time_days"],
            "unit_cost": cap["unit_cost"],
            "capacity": cap["max_capacity"],
            "route_risk": s["route_disruption_risk"],
            "reliability": s["reliability_score"],
            "risk": round(raw_risk, 3),
            "eff_cost": round(eff, 1),
            "_raw_risk": raw_risk,
            "_raw_eff": eff,
            "need": need,
            "covers_need_alone": cap["max_capacity"] >= need,
            "qty_if_chosen": qty_full,
            "cost_if_chosen": qty_full * cap["unit_cost"] + s["fixed_shipping_cost_usd"],
            "arrives_before_stockout": s["lead_time_days"] <= dos + _EPS,
            "stockout_days_gap": round(gap, 1),
            "eligible": str(s.get("status", "")).strip().upper() != "DISRUPTED",
        })

    elig = [r for r in rows if r["eligible"]]
    if elig:
        max_eff = max(r["_raw_eff"] for r in elig) or 1.0
        max_t = max(r["lead_time"] for r in elig) or 1
        max_r = max(r["_raw_risk"] for r in elig) or 1e-9
        for r in elig:
            pc = wc * r["_raw_eff"] / max_eff
            pt = wt * r["lead_time"] / max_t
            pr = wr * r["_raw_risk"] / max_r
            r["_raw_score"] = pc + pt + pr
            r["p_cost"] = round(pc, 3)
            r["p_time"] = round(pt, 3)
            r["p_risk"] = round(pr, 3)
            r["score"] = round(r["_raw_score"], 3)
        elig.sort(key=lambda r: r["_raw_score"])
        for i, r in enumerate(elig, 1):
            r["rank"] = i
    for r in rows:
        r.pop("_raw_risk", None)
        r.pop("_raw_eff", None)
        r.pop("_raw_score", None)
        if not r["eligible"]:
            r["score"], r["rank"] = None, None
            r["p_cost"] = r["p_time"] = r["p_risk"] = None
    bad = sorted((r for r in rows if not r["eligible"]), key=lambda r: r["lead_time"])
    return elig + bad


# 3. Günlük stok projeksiyonu
def stock_projection(
    state: dict[str, Any],
    plan: dict[str, Any],
    component_id: str,
    horizon: int | None = None,
    include_transit: bool = False,
) -> dict[str, Any]:
    comp = next((c for c in state["components"] if c["id"] == component_id), None)
    if comp is None:
        raise KeyError(f"Bileşen bulunamadı: {component_id}")
    h = int(horizon if horizon is not None else comp["target_coverage_days"] + 7)
    cons, stock = comp["daily_consumption"], comp["current_stock"]
    arrivals = [(int(a["arrival"]), a["qty"], a["supplier"]) for a in plan.get("lines", [])
                if a["component"] == component_id]
    transit = comp.get("in_transit_delayed")
    if include_transit and transit:
        arrivals.append((int(transit["revised_eta_days"]), transit["quantity"], "Yoldaki sevkiyat"))
    days = list(range(0, h + 1))
    no_action = [stock - cons * d for d in days]
    with_plan = [stock + sum(q for ar, q, _ in arrivals if ar <= d) - cons * d for d in days]
    first_stockout_no_action = next((d for d, v in zip(days, no_action) if v < 0), None)
    first_stockout_plan = next((d for d, v in zip(days, with_plan) if v < 0), None)
    return {
        "days": days,
        "no_action": no_action,
        "with_plan": with_plan,
        "safety_stock": comp.get("safety_stock", 0),
        "arrivals": sorted(arrivals),
        "first_stockout_no_action": first_stockout_no_action,
        "first_stockout_plan": first_stockout_plan,
    }


# 4. Yetki: etkin seviye, karar paketleri ve Otonom -> Yönetici geçişleri
def effective_lines(gov: dict[str, Any], auto_limit: float) -> list[dict[str, Any]]:
    """S-08 (toplu otonom sınırı) dahil operasyonel etkin yetkiyi ve kümülatif (S-06/S-07) alanlarını döndürür."""
    locked = not gov.get("auto_total_allowed", True)
    out = []
    for item in gov["lines"]:
        eff = item["level"]
        reasons = list(item["reasons"])
        if eff == Level.AUTO and locked:
            eff = Level.MANAGER
            reasons = [
                f"Otonom satır toplamı {usd(gov['auto_lines_total'])} > otonom limit {usd(auto_limit)} "
                "→ toplu otonom yürütme kilitli, yönetici onayı gerekir"
            ]
        cum_lvl = item.get("cumulative_level", eff)
        cum_reasons = list(item.get("cumulative_reasons", reasons))
        out.append({
            **item,
            "effective_level": eff,
            "effective_label": LEVEL_LABELS[eff],
            "effective_owner": LEVEL_OWNERS[eff],
            "effective_reasons": reasons,
            "cumulative_level": cum_lvl,
            "cumulative_reasons": cum_reasons,
        })
    return out


def decision_packages(gov: dict[str, Any], auto_limit: float) -> list[dict[str, Any]]:
    """Bileşen başına karar paketi: seviye = satırların en yüksek etkin seviyesi."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in effective_lines(gov, auto_limit):
        groups[item["component"]].append(item)
    pkgs = []
    for cid, items in sorted(groups.items()):
        lvl = max(i["effective_level"] for i in items)
        pkgs.append({
            "component": cid,
            "criticality": items[0]["criticality"],
            "lines": len(items),
            "qty": sum(i["qty"] for i in items),
            "spend": sum(i["amount"] for i in items),
            "max_route_risk": max(i["route_risk"] for i in items),
            "suppliers": ", ".join(sorted({i["supplier"] for i in items})),
            "level": lvl,
            "label": LEVEL_LABELS[lvl],
            "owner": LEVEL_OWNERS[lvl],
            "auto_lines": sum(1 for i in items if i["effective_level"] == Level.AUTO),
            "reasons": sorted({r for i in items if i["effective_level"] == lvl for r in i["effective_reasons"]}),
        })
    return pkgs


def authority_flips(
    base_gov: dict[str, Any],
    base_auto_limit: float,
    cur_gov: dict[str, Any],
    cur_auto_limit: float,
) -> dict[str, Any]:
    """Başlangıç ile güncel durum arasında satır etkin seviye geçişleri ve sayaçlar."""
    b = {i["key"]: i for i in effective_lines(base_gov, base_auto_limit)}
    c = {i["key"]: i for i in effective_lines(cur_gov, cur_auto_limit)}
    flips = []
    for key in sorted(set(b) & set(c)):
        if b[key]["effective_level"] != c[key]["effective_level"]:
            flips.append({
                "key": key,
                "from": b[key]["effective_level"],
                "to": c[key]["effective_level"],
                "amount": c[key]["amount"],
                "why": "; ".join(c[key]["effective_reasons"]),
            })
    counts_b = {lvl: sum(1 for i in b.values() if i["effective_level"] == lvl) for lvl in Level}
    counts_c = {lvl: sum(1 for i in c.values() if i["effective_level"] == lvl) for lvl in Level}
    return {"flips": flips, "base_counts": counts_b, "cur_counts": counts_c}


# 5. Rota modu değişimi
def mode_mix(plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    per: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ln in plan.get("lines", []):
        per[ln["component"]].append(ln)
    out = {}
    for cid, lines in per.items():
        tot = sum(l["qty"] for l in lines) or 1
        by_mode: dict[str, int] = defaultdict(int)
        for l in lines:
            by_mode[l["mode"]] += l["qty"]
        dominant = max(by_mode, key=lambda m: by_mode[m])
        out[cid] = {
            "air_share": 100.0 * by_mode.get("AIR", 0) / tot,
            "avg_arrival": sum(l["arrival"] * l["qty"] for l in lines) / tot,
            "dominant": dominant,
            "modes": dict(by_mode),
            "suppliers": sorted({l["supplier"] for l in lines}),
        }
    return out


def route_shifts(base_plan: dict[str, Any], plan: dict[str, Any]) -> list[str]:
    """Güncel plan başlangıca göre hangi bileşende hangi rota/tedarikçi değişimini yaptı?"""
    b, c = mode_mix(base_plan), mode_mix(plan)
    comp_unmet = {
        comp["id"]: int(comp.get("unmet", 0))
        for comp in plan.get("components", [])
        if "id" in comp
    }
    msgs = []
    for cid in sorted(set(b) | set(c)):
        pb, pc = b.get(cid), c.get(cid)
        if pb is None and pc is not None:
            msgs.append(f"{cid}: yeni sipariş açıldı ({', '.join(pc['suppliers'])}; baskın mod {pc['dominant']})")
        elif pb is not None and pc is None:
            unmet = comp_unmet.get(cid, 0)
            if unmet > 0:
                msgs.append(f"{cid}: aktif tedarikçi kapasitesi yok — {unmet} adet karşılanamıyor")
            else:
                msgs.append(f"{cid}: sipariş ihtiyacı kalmadı")
        elif pb and pc:
            parts = []
            if pb["dominant"] != pc["dominant"]:
                parts.append(f"baskın mod {pb['dominant']} → {pc['dominant']}")
            if abs(pb["air_share"] - pc["air_share"]) >= 1:
                parts.append(f"hava payı %{pb['air_share']:.0f} → %{pc['air_share']:.0f}")
            if round(pb["avg_arrival"], 1) != round(pc["avg_arrival"], 1):
                parts.append(f"ort. varış {pb['avg_arrival']:.1f} → {pc['avg_arrival']:.1f} gün")
            if pb["suppliers"] != pc["suppliers"]:
                parts.append(f"tedarikçiler {'+'.join(pb['suppliers'])} → {'+'.join(pc['suppliers'])}")
            if parts:
                msgs.append(f"{cid}: " + "; ".join(parts))
    return msgs


# 6. Süreç dönüşümü: As-Is -> To-Be karar süresi
def process_gain(rules: dict[str, Any], active_level: int) -> dict[str, Any]:
    pt = rules.get("process_times_min") or {}
    as_is = dict(pt.get("as_is", {}))
    to_be_sys = dict(pt.get("to_be_system", {}))
    sla = (rules.get("sla_minutes") or {}).get(str(int(active_level)), (rules.get("sla_minutes") or {}).get(int(active_level), 0))
    human = {0: "Otonom yürütme (insan beklenmez)",
             1: "Yönetici tek-tık onayı (SLA)",
             2: "Kriz Masası onayı (SLA)"}[int(active_level)]
    to_be = {**to_be_sys, human: float(sla)}
    total_as = float(sum(as_is.values()))
    total_to = float(sum(to_be.values()))
    gain_pct = (1 - total_to / total_as) * 100 if total_as > 0 else 0.0
    return {
        "as_is": as_is, "to_be": to_be,
        "as_is_total_min": total_as, "to_be_total_min": total_to,
        "gain_pct": gain_pct,
        "speedup": (total_as / total_to) if total_to > 0 else float("inf"),
    }


# 7. Uyarının öne çekilmesi ve hızlı rota kapasitesi
def stockout_shifts(base_state: dict[str, Any], state: dict[str, Any]) -> list[str]:
    base = {c["id"]: c for c in base_state["components"]}
    today = _sim_date(state)
    msgs = []
    for c in state["components"]:
        b = base.get(c["id"])
        if not b or c["daily_consumption"] <= 0 or b["daily_consumption"] <= 0:
            continue
        d0, d1 = b["current_stock"] / b["daily_consumption"], c["current_stock"] / c["daily_consumption"]
        if abs(d0 - d1) < 0.05:
            continue
        t0 = (today + timedelta(days=math.floor(d0))).isoformat()
        t1 = (today + timedelta(days=math.floor(d1))).isoformat()
        arrow = "öne çekildi" if d1 < d0 else "ertelendi"
        msgs.append(
            f"{c['id']}: stok tükenme uyarısı {arrow} — {d0:.1f} gün ({t0}) → {d1:.1f} gün ({t1}); "
            f"günlük tüketim {b['daily_consumption']} → {c['daily_consumption']}"
        )
    return msgs


def fast_route_status(
    state: dict[str, Any],
    plan: dict[str, Any],
    rules: dict[str, Any],
) -> list[dict[str, Any]]:
    """KRİTİK stok ömrüne sahip bileşenlerde en hızlı uygun rotanın kapasitesi yetiyor mu?"""
    crit = float(rules.get("critical_dos", 5))
    out = []
    for c in state["components"]:
        cons = c["daily_consumption"]
        if cons <= 0:
            continue
        dos = c["current_stock"] / cons
        if dos > crit + _EPS:
            continue
        cands = []
        for s in state["suppliers"]:
            cap = s["capabilities"].get(c["id"])
            if s["status"] == "DISRUPTED" or not cap or cap["max_capacity"] <= 0:
                continue
            cands.append((s["lead_time_days"], s["id"], s["route_mode"], cap["max_capacity"]))
        if not cands:
            out.append({"component": c["id"], "dos": dos, "fastest": None})
            continue
        lead, sid, mode, cap = min(cands)
        lines = [l for l in plan.get("lines", []) if l["component"] == c["id"]]
        given = sum(l["qty"] for l in lines if l["supplier"] == sid)
        late_qty = sum(l["qty"] for l in lines if l["arrival"] > dos + _EPS)
        out.append({
            "component": c["id"], "dos": dos, "fastest": sid, "mode": mode, "lead": lead,
            "capacity": cap, "allocated": given, "saturated": given >= cap,
            "late_qty": late_qty,
        })
    return out