from __future__ import annotations

import csv
import io
import math
from typing import Any

from .allocate import fit_budget
from .authority import decide
from .governance import budget_overrun_pct, usd
from .ybs_rules import YbsRules

_EPS = 1e-9
_LOSS_EPS = 1e-6
BALANCED_PROFILE_KEY = "Dengeli (önerilen)"
_STATIC_REC_SUFFIX = " (önerilen)"

# Varsayılan yedek profiller (rules["profiles"] verilmezse kullanılır)
PROFILES = {
    "En Hızlı": ((0.15, 0.70, 0.15), True),
    "En Ekonomik": ((0.70, 0.10, 0.20), False),
    BALANCED_PROFILE_KEY: ((0.40, 0.30, 0.30), True),
}


def plan_display_name(name: str) -> str:
    """Profil anahtarını değiştirmeden arayüz gösterimi için statik '(önerilen)' ekini temizler."""
    if name.endswith(_STATIC_REC_SUFFIX):
        return name[: -len(_STATIC_REC_SUFFIX)]
    return name


def compute_plan_total_loss(plan: dict[str, Any]) -> float:
    """14 günlük model tahmini toplam kayıp: bütçe içi harcama + 14G tükenme cezası."""
    return float(plan.get("spend", 0.0)) + float(plan.get("penalty_total", 0.0))


def _append_clause(sentence: str, clause: str) -> str:
    base = sentence.rstrip()
    if base.endswith("."):
        base = base[:-1]
    return f"{base}{clause}."


def apply_plan_recommendations(plans: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Her plana total_loss, display_name ve kural (a) öneri alanlarını ekler; önerilen planı döndürür."""
    for p in plans:
        p["total_loss"] = compute_plan_total_loss(p)
        p["display_name"] = plan_display_name(str(p.get("name", "")))
        p["is_recommended"] = False
        p["recommendation_reason"] = ""

    if not plans:
        return None

    in_budget = [p for p in plans if not p.get("budget_exceeded", False)]
    all_over_budget = not in_budget
    pool = in_budget if in_budget else list(plans)

    min_loss = min(p["total_loss"] for p in pool)
    over_budget_plans = [p for p in plans if p.get("budget_exceeded", False)]
    excluded_lower_loss_over_budget = (
        not all_over_budget
        and any(p["total_loss"] < min_loss - _LOSS_EPS for p in over_budget_plans)
    )

    loss_tied = [p for p in pool if p["total_loss"] <= min_loss + _LOSS_EPS]
    min_risk = min(float(p.get("risk", 0.0)) for p in loss_tied)
    risk_tied = [p for p in loss_tied if float(p.get("risk", 0.0)) <= min_risk + _EPS]
    min_pen = min(float(p.get("penalty_total", 0.0)) for p in risk_tied)
    pen_tied = [p for p in risk_tied if float(p.get("penalty_total", 0.0)) <= min_pen + _LOSS_EPS]
    min_unmet = min(int(p.get("unmet_total", 0)) for p in pen_tied)
    unmet_tied = [p for p in pen_tied if int(p.get("unmet_total", 0)) <= min_unmet]
    min_spend = min(float(p.get("spend", 0.0)) for p in unmet_tied)
    final_pool = [p for p in unmet_tied if float(p.get("spend", 0.0)) <= min_spend + _LOSS_EPS]

    winner = next((p for p in final_pool if p.get("name") == BALANCED_PROFILE_KEY), final_pool[0])

    no_orders_anywhere = all(not p.get("lines") and float(p.get("spend", 0.0)) <= _LOSS_EPS for p in pool)
    if no_orders_anywhere:
        if winner["total_loss"] <= _LOSS_EPS:
            reason = "Acil sipariş gerekmiyor; tüm planlarda 14G tahmini toplam kayıp 0 $."
        else:
            reason = (
                f"Aktif sipariş oluşturulamadı (harcama 0 $); tüm planlar aynı 14G tahmini "
                f"toplam kaybı ({usd(winner['total_loss'])}) üretiyor."
            )
    elif len(final_pool) == len(pool) and len(pool) > 1:
        reason = (
            f"Tüm planlar aynı 14G tahmini toplam kaybı ({usd(winner['total_loss'])}) "
            f"ve rota riskini ({float(winner.get('risk', 0.0)):.2f}) üretiyor."
        )
    elif len(loss_tied) > 1 and len(risk_tied) < len(loss_tied):
        reason = (
            f"14G tahmini toplam kayıp eşit ({usd(winner['total_loss'])}); "
            f"daha düşük rota riski ({float(winner.get('risk', 0.0)):.2f}) nedeniyle önerildi."
        )
    elif len(loss_tied) > 1:
        reason = (
            f"14G tahmini toplam kayıp ({usd(winner['total_loss'])}) ve rota riski "
            f"({float(winner.get('risk', 0.0)):.2f}) eşit; daha düşük duruş cezası/açık nedeniyle önerildi."
        )
    else:
        others = [p for p in pool if p is not winner]
        if not others:
            if all_over_budget:
                reason = (
                    f"Değerlendirilen tek plan; 14G tahmini toplam kayıp "
                    f"{usd(winner['total_loss'])}."
                )
            else:
                reason = (
                    f"Acil bütçe içinde kalan tek plan; 14G tahmini toplam kayıp "
                    f"{usd(winner['total_loss'])}."
                )
        else:
            savings = min(p["total_loss"] for p in others) - winner["total_loss"]
            if float(winner.get("penalty_total", 0.0)) <= _LOSS_EPS:
                reason = (
                    f"14G stok tükenme cezası 0 $; en düşük 14G tahmini toplam kayıp "
                    f"({usd(winner['total_loss'])}, en yakın plandan {usd(savings)} daha düşük)."
                )
            else:
                peer_label = "en yakın plandan" if all_over_budget else "en yakın bütçe içi plandan"
                reason = (
                    f"En düşük 14G tahmini toplam kayıp ({usd(winner['total_loss'])}; harcama + 14G ceza), "
                    f"{peer_label} {usd(savings)} daha düşük."
                )

    if excluded_lower_loss_over_budget:
        reason = _append_clause(reason, "; daha düşük kayıplı ancak bütçeyi aşan planlar elendi")
    elif all_over_budget:
        overrun = float(winner.get("overrun_pct", 0.0))
        if math.isinf(overrun):
            reason = _append_clause(reason, " — uyarı: hiçbir plan bütçeye sığmıyor (bütçe tavanı 0 $)")
        else:
            reason = _append_clause(reason, f" — uyarı: hiçbir plan bütçeye sığmıyor (bütçe aşımı +%{overrun:.1f})")

    winner["is_recommended"] = True
    winner["recommendation_reason"] = reason
    return winner


def _resolve_profiles(rules):
    if isinstance(rules, YbsRules):
        resolved = {}
        for name, cfg in rules.profiles.items():
            w = (float(cfg["cost"]), float(cfg["time"]), float(cfg["risk"]))
            default_pen = PROFILES.get(name, (w, name != "En Ekonomik"))[1]
            use_pen = bool(rules.profile_use_penalty.get(name, default_pen))
            resolved[name] = (w, use_pen)
        return resolved or PROFILES
    raw = rules.get("profiles") if isinstance(rules, dict) else None
    if not isinstance(raw, dict) or not raw:
        return PROFILES
    resolved = {}
    for name, cfg in raw.items():
        if isinstance(cfg, dict):
            w = (float(cfg["cost"]), float(cfg["time"]), float(cfg["risk"]))
            default_pen = PROFILES.get(name, (w, name != "En Ekonomik"))[1]
            use_pen = bool(cfg.get("use_penalty", default_pen))
            resolved[name] = (w, use_pen)
        else:
            resolved[name] = cfg
    return resolved


def build_all_plans(state, rules, include_transit=False):
    total_budget = rules.total_budget if isinstance(rules, YbsRules) else rules["total_budget"]
    decide_rules = rules.to_decide_rules() if isinstance(rules, YbsRules) else rules
    plans = []
    for name, (w, use_pen) in _resolve_profiles(rules).items():
        p = fit_budget(state, w, total_budget, include_transit, use_pen)
        p["name"], p["weights"] = name, w
        p["overrun_pct"] = budget_overrun_pct(p["spend"], total_budget)
        p["authority"] = decide(p, decide_rules)
        plans.append(p)
    apply_plan_recommendations(plans)
    return plans


def plan_report_csv(plan: dict[str, Any], notice: str | None = None) -> str:
    """Seçili planın özetini (harcama, 14G ceza, 14G tahmini toplam kayıp) ve bileşen tablosunu CSV olarak üretir."""
    buf = io.StringIO()
    if notice:
        buf.write(f"# {notice}\n")
    disp = plan.get("display_name", plan_display_name(str(plan.get("name", ""))))
    spend = float(plan.get("spend", 0.0))
    penalty = float(plan.get("penalty_total", 0.0))
    total_loss = float(plan.get("total_loss", spend + penalty))
    buf.write(f"# Plan: {disp}\n")
    buf.write(f"# Bütçe İçi Harcama ($): {round(spend, 2)}\n")
    buf.write(f"# 14G Tükenme Cezası ($): {round(penalty, 2)}\n")
    buf.write(f"# 14G Tahmini Toplam Kayıp ($): {round(total_loss, 2)}\n")
    if plan.get("is_recommended") and plan.get("recommendation_reason"):
        buf.write(f"# Öneri Durumu: Önerilen — {plan['recommendation_reason']}\n")
    fieldnames = [
        "Bileşen",
        "Kritiklik",
        "Hedef (gün)",
        "Bütçe kapsaması (gün)",
        "14G ihtiyaç",
        "Kısıtlı ihtiyaç",
        "Sipariş edilen",
        "14G karşılanamayan",
        "14G tükenme (gün)",
        "Teslimat tükenmesi (gün)",
        "Sevkiyat öncesi boşluk (gün)",
        "14G ceza ($)",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for c in plan.get("components", []):
        writer.writerow(
            {
                "Bileşen": c["id"],
                "Kritiklik": c["criticality"],
                "Hedef (gün)": c.get("target_days", 14),
                "Bütçe kapsaması (gün)": c["coverage"],
                "14G ihtiyaç": c.get("need_14d", c["need"]),
                "Kısıtlı ihtiyaç": c["need"],
                "Sipariş edilen": c.get("allocated", 0),
                "14G karşılanamayan": c["unmet"],
                "14G tükenme (gün)": c["stockout_days"],
                "Teslimat tükenmesi (gün)": c.get("coverage_stockout_days", 0.0),
                "Sevkiyat öncesi boşluk (gün)": c.get("pre_transit_stockout_days", 0.0),
                "14G ceza ($)": round(c["penalty"], 2),
            }
        )
    return buf.getvalue()
