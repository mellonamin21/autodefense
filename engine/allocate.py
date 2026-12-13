import math

CRIT_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
MIN_COVER_DAYS = 7
_EPS = 1e-9


def supplier_risk(s):
    # rota kesinti riski ile güvenilirlik eksikliğinin ortalaması
    return 0.5 * s["route_disruption_risk"] + 0.5 * (1 - s["reliability_score"])


def _component_need(c, cov, include_transit):
    need = cov * c["daily_consumption"] - c["current_stock"]
    t = c.get("in_transit_delayed")
    if include_transit and t and t["revised_eta_days"] <= cov:
        need -= t["quantity"]
    return max(0, math.ceil(need))


def compute_needs(state, coverage, include_transit):
    return {c["id"]: _component_need(c, coverage[c["id"]], include_transit) for c in state["components"]}


def allocate_component(c, need, suppliers, weights, use_penalty=True):
    """Skora göre sırala, kapasite dolana kadar böl. Dönüş: (tahsisler, karşılanamayan)."""
    if need <= 0:
        return [], 0
    cons = float(c["daily_consumption"])
    dos = (float(c["current_stock"]) / cons) if cons > _EPS else float("inf")
    pen = c["daily_stockout_penalty_usd"]
    wc, wt, wr = weights
    cands = []
    for s in suppliers:
        if str(s.get("status", "")).strip().upper() == "DISRUPTED":
            continue
        if s.get("lead_time_days") is None:
            continue
        cap = s["capabilities"].get(c["id"])
        if not cap or cap["max_capacity"] <= 0:
            continue
        gap = 0.0 if math.isinf(dos) else max(0.0, s["lead_time_days"] - dos)
        eff = cap["unit_cost"]
        if use_penalty:
            eff += gap * pen / max(need, 1)  # gecikme cezası dahil birim maliyet
        cands.append({"s": s, "cap": cap, "eff": eff, "risk": supplier_risk(s)})
    if not cands:
        return [], need
    max_eff = max(x["eff"] for x in cands) or 1.0
    max_t = max(x["s"]["lead_time_days"] for x in cands) or 1
    max_r = max(x["risk"] for x in cands) or 1e-9
    for x in cands:
        x["p_cost"] = wc * x["eff"] / max_eff
        x["p_time"] = wt * x["s"]["lead_time_days"] / max_t
        x["p_risk"] = wr * x["risk"] / max_r
        x["score"] = x["p_cost"] + x["p_time"] + x["p_risk"]
    cands.sort(key=lambda x: x["score"])
    remaining, allocs = need, []
    for x in cands:
        if remaining <= 0:
            break
        q = min(remaining, x["cap"]["max_capacity"])
        allocs.append({
            "supplier": x["s"]["id"],
            "status": x["s"]["status"],
            "mode": x["s"]["route_mode"],
            "qty": q,
            "unit_cost": x["cap"]["unit_cost"],
            "arrival": x["s"]["lead_time_days"],
            "score": round(x["score"], 3),
            "p_cost": round(x["p_cost"], 3),
            "p_time": round(x["p_time"], 3),
            "p_risk": round(x["p_risk"], 3),
        })
        remaining -= q
    return allocs, remaining


def stockout_days(c, allocs, horizon, include_transit):
    """Günlük stok simülasyonu: tükenmiş gün sayısı."""
    stock, cons = float(c["current_stock"]), float(c["daily_consumption"])
    if cons <= _EPS or horizon <= 0:
        return 0.0
    arrivals = [(a["arrival"], a["qty"]) for a in allocs]
    t = c.get("in_transit_delayed")
    if include_transit and t:
        arrivals.append((t["revised_eta_days"], t["quantity"]))
    days = 0.0
    for d in range(1, int(math.ceil(horizon)) + 1):
        inv = stock + sum(q for ar, q in arrivals if ar <= d) - cons * d
        if inv < 0:
            days += min(1.0, -inv / cons)
    return days


def pre_transit_stockout_days(c, allocs, horizon, include_transit):
    """Yoldaki geciken sevkiyat gelmeden önce oluşan stok boşluğu (gün)."""
    if not include_transit:
        return 0.0
    t = c.get("in_transit_delayed")
    if not t:
        return 0.0
    eta = int(math.ceil(t["revised_eta_days"]))
    pre_horizon = min(int(math.ceil(horizon)), eta - 1)
    if pre_horizon < 1:
        return 0.0
    return stockout_days(c, allocs, pre_horizon, include_transit=False)


def evaluate(state, weights, coverage, include_transit, use_penalty=True):
    needs = compute_needs(state, coverage, include_transit)
    sup = {s["id"]: s for s in state["suppliers"]}
    lines, comps, goods = [], [], {}
    critical_issue = False
    for c in state["components"]:
        cid = c["id"]
        full_cov = c["target_coverage_days"]
        allocs, _ = allocate_component(c, needs[cid], state["suppliers"], weights, use_penalty)
        alloc_qty = sum(a["qty"] for a in allocs)

        # Kısıtlanmamış 14 günlük hedefe göre gerçek açık, stok tükenmesi ve ceza
        full_need = max(0, math.ceil(full_cov * c["daily_consumption"] - c["current_stock"]))
        t = c.get("in_transit_delayed")
        transit_in_horizon = t["quantity"] if (include_transit and t and t["revised_eta_days"] <= full_cov) else 0
        unmet_14d = max(0, full_need - alloc_qty - transit_in_horizon)

        sod_cov = stockout_days(c, allocs, coverage[cid], include_transit)
        sod_14d = stockout_days(c, allocs, full_cov, include_transit)
        pre_transit_sod = pre_transit_stockout_days(c, allocs, full_cov, include_transit)
        pen_14d = sod_14d * c["daily_stockout_penalty_usd"]
        if str(c["criticality_level"]).strip().upper() == "CRITICAL" and (sod_14d > _EPS or unmet_14d > 0):
            critical_issue = True

        for a in allocs:
            goods[a["supplier"]] = goods.get(a["supplier"], 0) + a["qty"] * a["unit_cost"]
            lines.append({"component": cid, **a})
        comps.append({
            "id": cid,
            "criticality": c["criticality_level"],
            "target_days": full_cov,
            "coverage": coverage[cid],
            "need_14d": full_need,
            "need": needs[cid],
            "allocated": alloc_qty,
            "unmet": unmet_14d,
            "stockout_days": round(sod_14d, 2),
            "coverage_stockout_days": round(sod_cov, 2),
            "pre_transit_stockout_days": round(pre_transit_sod, 2),
            "penalty": pen_14d,
        })
    ship = {sid: sup[sid]["fixed_shipping_cost_usd"] for sid in goods}  # tedarikçi başına bir kez
    sup_spend = {sid: goods[sid] + ship[sid] for sid in goods}
    spend = sum(sup_spend.values())
    risk = (sum(sup_spend[sid] * sup[sid]["route_disruption_risk"] for sid in sup_spend) / spend) if spend > _EPS else 0.0

    # sipariş = tedarikçi x bileşen satırı; sabit nakliye mal bedeli oranında dağıtılır
    orders = []
    for l in lines:
        sid = l["supplier"]
        g = l["qty"] * l["unit_cost"]
        share = ship[sid] * g / goods[sid] if goods[sid] else 0
        orders.append({
            "supplier": sid, "component": l["component"],
            "spend": g + share,
            "risk": sup[sid]["route_disruption_risk"],
            "status": sup[sid]["status"],
            "components": [l["component"]],
        })
    return {
        "lines": lines, "components": comps, "orders": orders,
        "goods": sum(goods.values()), "shipping": sum(ship.values()), "spend": spend,
        "penalty_total": sum(x["penalty"] for x in comps),
        "pre_transit_stockout_total": round(sum(x["pre_transit_stockout_days"] for x in comps), 2),
        "risk": risk,
        "max_arrival": max((a["arrival"] for a in lines), default=0),
        "unmet_total": sum(x["unmet"] for x in comps),
        "critical_issue": critical_issue,
        "total_coverage_days": sum(coverage.values()),
        "total_target_days": sum(c["target_coverage_days"] for c in state["components"]),
    }


def fit_budget(state, weights, budget, include_transit=False, use_penalty=True, *, precomputed_full_plan=None):
    """Bütçe aşılırsa önce düşük kritiklikteki bileşenin kapsama gününü kıs."""
    coverage = {c["id"]: c["target_coverage_days"] for c in state["components"]}
    rank = {c["id"]: CRIT_RANK.get(c["criticality_level"], 1) for c in state["components"]}
    pen_of = {c["id"]: c["daily_stockout_penalty_usd"] for c in state["components"]}
    full_plan = (
        precomputed_full_plan
        if precomputed_full_plan is not None
        else evaluate(state, weights, coverage, include_transit, use_penalty)
    )
    plan = dict(full_plan) if precomputed_full_plan is not None else full_plan

    if plan["spend"] > budget + _EPS:
        comp_by_id = {c["id"]: c for c in state["components"]}
        sup_fixed = {s["id"]: s["fixed_shipping_cost_usd"] for s in state["suppliers"]}
        needs = compute_needs(state, coverage, include_transit)

        # Her iterasyonda yalnızca kapsaması eksilen tek bileşeni yeniden tahsis et (birebir aynı sonuç, ~30x hızlı)
        comp_sup_goods = {cid: {} for cid in coverage}
        sup_goods = {}
        sup_counts = {}
        for ln in full_plan["lines"]:
            cid, sid = ln["component"], ln["supplier"]
            val = ln["qty"] * ln["unit_cost"]
            comp_sup_goods[cid][sid] = comp_sup_goods[cid].get(sid, 0) + val
            sup_goods[sid] = sup_goods.get(sid, 0) + val
            sup_counts[sid] = sup_counts.get(sid, 0) + 1

        spend = full_plan["spend"]
        trimmed = False
        unreducible: set[str] = set()
        while spend > budget + _EPS:
            cand = [
                k for k in coverage
                if k not in unreducible and coverage[k] > MIN_COVER_DAYS and needs[k] > 0
            ]
            if not cand:
                break
            k = min(cand, key=lambda x: (rank[x], pen_of[x]))
            next_cov = coverage[k] - 1
            new_need = _component_need(comp_by_id[k], next_cov, include_transit)
            # include_transit=True iken yoldaki sevkiyat ufkun dışına düşerse ihtiyaç artabilir;
            # kapsama kısmanın ihtiyacı büyütmesine izin verme
            if new_need > needs[k]:
                unreducible.add(k)
                continue

            old_map = comp_sup_goods[k]
            allocs_k, _ = allocate_component(comp_by_id[k], new_need, state["suppliers"], weights, use_penalty)
            new_map = {}
            for a in allocs_k:
                sid = a["supplier"]
                val = a["qty"] * a["unit_cost"]
                new_map[sid] = new_map.get(sid, 0) + val

            for sid, old_val in old_map.items():
                sup_goods[sid] -= old_val
                sup_counts[sid] -= 1
                if sup_counts[sid] <= 0:
                    del sup_goods[sid]
                    del sup_counts[sid]
            for sid, val in new_map.items():
                sup_goods[sid] = sup_goods.get(sid, 0) + val
                sup_counts[sid] = sup_counts.get(sid, 0) + 1
            coverage[k] = next_cov
            needs[k] = new_need
            comp_sup_goods[k] = new_map
            spend = sum(sup_goods.values()) + sum(sup_fixed[sid] for sid in sup_counts)
            trimmed = True

        if trimmed:
            plan = evaluate(state, weights, coverage, include_transit, use_penalty)

    plan["budget_exceeded"] = plan["spend"] > budget + _EPS
    plan["unconstrained_spend"] = full_plan["spend"]
    plan["unconstrained_penalty"] = full_plan["penalty_total"]
    plan["coverage"] = coverage
    plan["reductions"] = [
        f'{c["id"]}: {c["target_coverage_days"]} → {coverage[c["id"]]} gün'
        for c in state["components"] if coverage[c["id"]] < c["target_coverage_days"]
    ]
    return plan