"""engine/workflow.py - 8 durumlu onay yaşam döngüsü, deterministik SLA, eskalasyon ve 30 dk geri alma."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

from .audit import APPROVE, AUTO, OVERRIDE, PLAN_GATE_TARGET, REJECT, REVERT, AuditLog
from .governance import LEVEL_LABELS, Level, evaluate_plan_governance
from .ybs_rules import YbsRules, resolve_ybs_rules


class DecisionStatus(str, Enum):
    BEKLIYOR = "BEKLIYOR"
    OTONOM_AKTIF = "OTONOM_AKTIF"
    ONAYLANDI = "ONAYLANDI"
    OVERRIDE = "OVERRIDE"
    REDDEDILDI = "REDDEDILDI"
    ESKALE_EDILDI = "ESKALE_EDILDI"
    GERI_ALINDI = "GERI_ALINDI"
    SURESI_DOLDU = "SURESI_DOLDU"


_PENDING_STATUSES = frozenset(
    {DecisionStatus.BEKLIYOR, DecisionStatus.ESKALE_EDILDI, DecisionStatus.SURESI_DOLDU}
)


@dataclass(frozen=True, slots=True)
class RevertStatus:
    target_id: str
    can_revert: bool
    remaining_minutes: float
    is_expired: bool
    window_minutes: int
    message: str


@dataclass(frozen=True, slots=True)
class SlaSnapshot:
    target_id: str
    item_type: str
    status: DecisionStatus
    current_level: Level
    sla_minutes: int
    remaining_minutes: float | None
    is_breached: bool
    escalated_to: Level | None
    message: str


@dataclass(slots=True)
class WorkflowItem:
    target_id: str
    item_type: str  # "LINE" | "PLAN_GATE"
    initial_level: Level
    current_level: Level
    status: DecisionStatus
    created_at: datetime
    updated_at: datetime
    sla_minutes: int
    sla_deadline: datetime | None
    revert_deadline: datetime | None
    amount_usd: float
    component_dos: float | None = None
    escalated_from: Level | None = None
    escalation_count: int = 0
    sla_breach_logged: bool = False
    actor: str = "Sistem"
    reason: str = ""


class ApprovalWorkflow:
    """Her sipariş satırı ve plan kapısı için deterministik onay/SLA/eskalasyon yaşam döngüsü.

    SLA süresi geçti diye hiçbir sipariş otomatik onaylanmaz veya reddedilmez;
    eskalasyon yalnızca kararı yetkili üst insan merciine (Kriz Masası) taşır.
    """

    def __init__(
        self,
        plan: dict[str, Any],
        state: dict[str, Any],
        rules: YbsRules | dict[str, Any] | None = None,
        *,
        gov_result: dict[str, Any] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.rules = resolve_ybs_rules(rules, state)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.gov = (
            gov_result
            if gov_result is not None
            else evaluate_plan_governance(plan, state, self.rules)
        )
        self.items: dict[str, WorkflowItem] = {}
        self._init_items(plan, state)

    def _init_items(self, plan: dict[str, Any], state: dict[str, Any]) -> None:
        now = self._clock()
        dos_map = {
            c["id"]: (
                float(c["current_stock"]) / float(c["daily_consumption"])
                if float(c["daily_consumption"]) > 0
                else float("inf")
            )
            for c in state.get("components", [])
        }

        for line_item in self.gov["lines"]:
            key = line_item["key"]
            lvl: Level = line_item.get("cumulative_level", line_item["level"])
            dos = dos_map.get(line_item["component"])
            if lvl == Level.AUTO:
                self.items[key] = WorkflowItem(
                    target_id=key,
                    item_type="LINE",
                    initial_level=Level.AUTO,
                    current_level=Level.AUTO,
                    status=DecisionStatus.OTONOM_AKTIF,
                    created_at=now,
                    updated_at=now,
                    sla_minutes=self.rules.sla_for(Level.AUTO),
                    sla_deadline=None,
                    revert_deadline=now + timedelta(minutes=self.rules.revert_window_min),
                    amount_usd=float(line_item["amount"]),
                    component_dos=dos,
                )
            else:
                sla_min = self.rules.sla_for(lvl)
                self.items[key] = WorkflowItem(
                    target_id=key,
                    item_type="LINE",
                    initial_level=lvl,
                    current_level=lvl,
                    status=DecisionStatus.BEKLIYOR,
                    created_at=now,
                    updated_at=now,
                    sla_minutes=sla_min,
                    sla_deadline=now + timedelta(minutes=sla_min),
                    revert_deadline=None,
                    amount_usd=float(line_item["amount"]),
                    component_dos=dos,
                )

        plan_lvl: Level = self.gov["plan_level"]
        if plan_lvl > Level.AUTO:
            sla_min = self.rules.sla_for(plan_lvl)
            min_dos = min(dos_map.values()) if dos_map else None
            self.items[PLAN_GATE_TARGET] = WorkflowItem(
                target_id=PLAN_GATE_TARGET,
                item_type="PLAN_GATE",
                initial_level=plan_lvl,
                current_level=plan_lvl,
                status=DecisionStatus.BEKLIYOR,
                created_at=now,
                updated_at=now,
                sla_minutes=sla_min,
                sla_deadline=now + timedelta(minutes=sla_min),
                revert_deadline=None,
                amount_usd=float(plan.get("spend", 0.0)),
                component_dos=min_dos,
            )

    def sync_from_audit_log(self, audit_log: AuditLog) -> None:
        """Denetim izinde başka panelden kaydedilen onay/override/ret/geri alma kararlarını kuyruğa yansıtır."""
        latest = audit_log.latest_decision_by_target()
        action_to_status = {
            AUTO: DecisionStatus.OTONOM_AKTIF,
            APPROVE: DecisionStatus.ONAYLANDI,
            OVERRIDE: DecisionStatus.OVERRIDE,
            REJECT: DecisionStatus.REDDEDILDI,
            REVERT: DecisionStatus.GERI_ALINDI,
        }
        for target_id, item in self.items.items():
            entry = latest.get(target_id)
            if target_id == PLAN_GATE_TARGET:
                alt_entry = latest.get("PLAN")
                if alt_entry is not None and (entry is None or alt_entry.ts > entry.ts):
                    entry = alt_entry
            if entry is None:
                continue
            mapped = action_to_status.get(entry.action)
            if mapped is None:
                continue
            if item.status != mapped or entry.ts > item.updated_at:
                item.status = mapped
                item.actor = entry.actor
                item.reason = entry.reason
                item.updated_at = entry.ts
            if mapped == DecisionStatus.OTONOM_AKTIF:
                item.revert_deadline = entry.ts + timedelta(minutes=self.rules.revert_window_min)
                item.updated_at = entry.ts

    def sync_auto_executions(self, audit_log: AuditLog) -> None:
        """Otonom aktif satırlar için (toplam otonom limit izin veriyorsa) OTONOM kaydı oluşturur."""
        if not self.gov.get("auto_total_allowed", True):
            return
        latest = audit_log.latest_decision_by_target()
        for item in self.items.values():
            if item.status == DecisionStatus.OTONOM_AKTIF and item.target_id not in latest:
                audit_log.auto_execute(
                    item.target_id,
                    detail=f"Seviye 0 otonom yürütme ({self.rules.revert_window_min} dk geri alma penceresi)",
                    level=Level.AUTO,
                    auto_total=self.gov["auto_lines_total"],
                    auto_limit=self.rules.auto_limit,
                )

    def remaining_sla_minutes(self, target_id: str) -> float | None:
        item = self.items.get(target_id)
        if item is None or item.sla_deadline is None or item.status not in _PENDING_STATUSES:
            return None
        return round((item.sla_deadline - self._clock()).total_seconds() / 60.0, 2)

    def check_slas(self, audit_log: AuditLog | None = None) -> list[SlaSnapshot]:
        """Bekleyen tüm kararların SLA durumunu denetler; ihlalde eskalasyon yapar (otomatik onay/ret yapmaz)."""
        now = self._clock()
        snapshots: list[SlaSnapshot] = []

        for item in self.items.values():
            if item.status not in _PENDING_STATUSES or item.sla_deadline is None:
                continue
            rem = (item.sla_deadline - now).total_seconds() / 60.0
            if rem < 0.0:
                if item.status == DecisionStatus.BEKLIYOR and item.current_level == Level.MANAGER:
                    prev = item.current_level
                    item.escalated_from = prev
                    item.current_level = Level.CRISIS
                    item.status = DecisionStatus.ESKALE_EDILDI
                    item.escalation_count += 1
                    item.sla_minutes = self.rules.sla_for(Level.CRISIS)
                    item.sla_deadline = now + timedelta(minutes=item.sla_minutes)
                    item.updated_at = now
                    item.sla_breach_logged = False

                    if audit_log is not None:
                        audit_log.sla_breach(
                            item.target_id,
                            prev,
                            detail=f"{LEVEL_LABELS[prev]} SLA süresi ({self.rules.sla_for(prev)} dk) aşıldı.",
                        )
                        audit_log.escalate(
                            item.target_id,
                            "Sistem",
                            Level.CRISIS,
                            detail=(
                                f"SLA ihlali nedeniyle {LEVEL_LABELS[prev]} -> "
                                f"{LEVEL_LABELS[Level.CRISIS]} seviyesine eskale edildi "
                                "(otomatik onay/ret yapılmadı)."
                            ),
                            reason="Seviye 1 SLA süresi doldu",
                        )

                    new_rem = round((item.sla_deadline - now).total_seconds() / 60.0, 2)
                    snapshots.append(
                        SlaSnapshot(
                            item.target_id, item.item_type, item.status, item.current_level,
                            item.sla_minutes, new_rem, True, Level.CRISIS,
                            f"Seviye 1 SLA ihlali -> Kriz Masasına eskale edildi (yeni SLA {new_rem:.1f} dk).",
                        )
                    )
                    continue

                item.status = DecisionStatus.SURESI_DOLDU
                item.updated_at = now
                if audit_log is not None and not item.sla_breach_logged:
                    audit_log.sla_breach(
                        item.target_id,
                        item.current_level,
                        detail=(
                            f"{LEVEL_LABELS[item.current_level]} SLA süresi ({item.sla_minutes} dk) doldu; "
                            "insan onayı/kararı hâlâ bekleniyor."
                        ),
                    )
                    item.sla_breach_logged = True
                snapshots.append(
                    SlaSnapshot(
                        item.target_id, item.item_type, item.status, item.current_level,
                        item.sla_minutes, round(rem, 2), True, None,
                        f"SLA {abs(rem):.1f} dk aşıldı — {LEVEL_LABELS[item.current_level]} insan kararı bekleniyor.",
                    )
                )
            else:
                snapshots.append(
                    SlaSnapshot(
                        item.target_id, item.item_type, item.status, item.current_level,
                        item.sla_minutes, round(rem, 2), False, None,
                        f"SLA içinde ({rem:.1f} dk kaldı).",
                    )
                )

        return snapshots

    def approve(self, target_id: str, actor: str, audit_log: AuditLog, detail: str = "") -> WorkflowItem:
        item = self.items.get(target_id)
        if item is None:
            raise ValueError(f"Kuyrukta hedef bulunamadı: {target_id}")
        if item.status == DecisionStatus.GERI_ALINDI:
            raise ValueError(f"Geri alınmış sipariş doğrudan onaylanamaz: {target_id}")
        audit_log.approve(target_id, actor, item.current_level, detail=detail)
        item.status = DecisionStatus.ONAYLANDI
        item.actor = actor.strip()
        item.updated_at = self._clock()
        return item

    def reject(
        self, target_id: str, actor: str, reason: str, audit_log: AuditLog, detail: str = ""
    ) -> WorkflowItem:
        item = self.items.get(target_id)
        if item is None:
            raise ValueError(f"Kuyrukta hedef bulunamadı: {target_id}")
        audit_log.reject(target_id, actor, item.current_level, detail=detail, reason=reason)
        item.status = DecisionStatus.REDDEDILDI
        item.actor = actor.strip()
        item.reason = reason.strip()
        item.updated_at = self._clock()
        return item

    def revert_status(self, target_id: str) -> RevertStatus:
        item = self.items.get(target_id)
        win = self.rules.revert_window_min
        if item is None:
            return RevertStatus(target_id, False, 0.0, False, win, f"{target_id} bulunamadı.")
        if item.initial_level != Level.AUTO and item.status != DecisionStatus.OTONOM_AKTIF and item.revert_deadline is None:
            return RevertStatus(target_id, False, 0.0, False, win, "Yalnızca Seviye 0 otonom siparişler geri alınabilir.")
        if item.status == DecisionStatus.GERI_ALINDI:
            return RevertStatus(target_id, False, 0.0, False, win, "Bu otonom sipariş zaten geri alındı.")
        if item.status != DecisionStatus.OTONOM_AKTIF or item.revert_deadline is None:
            return RevertStatus(target_id, False, 0.0, False, win, f"Mevcut durum ({item.status.value}) geri alınamaz.")
        now = self._clock()
        origin_ts = item.revert_deadline - timedelta(minutes=win)
        if now < origin_ts:
            return RevertStatus(
                target_id, False, 0.0, False, win, "Saat geri gittiği için geri alma doğrulanamadı."
            )
        rem = (item.revert_deadline - now).total_seconds() / 60.0
        if rem < 0.0:
            return RevertStatus(target_id, False, 0.0, True, win, f"Geri alma penceresi ({win} dk) doldu.")
        return RevertStatus(target_id, True, round(rem, 2), False, win, f"Geri alınabilir ({rem:.1f} / {win} dk kaldı).")

    def revert_auto(self, target_id: str, actor: str, reason: str, audit_log: AuditLog) -> WorkflowItem:
        status = self.revert_status(target_id)
        if not status.can_revert:
            raise ValueError(status.message)
        audit_log.revert_auto(target_id, actor, reason)
        item = self.items[target_id]
        item.status = DecisionStatus.GERI_ALINDI
        item.actor = actor.strip()
        item.reason = reason.strip()
        item.updated_at = self._clock()
        return item

    def prioritized_queue(self) -> list[WorkflowItem]:
        """Bekleyen kararları SLA ihlali, yetki seviyesi, kalan SLA ve kalan stok ömrüne göre sıralar."""
        rank = {
            DecisionStatus.SURESI_DOLDU: 0,
            DecisionStatus.ESKALE_EDILDI: 1,
            DecisionStatus.BEKLIYOR: 2,
        }
        pending = [i for i in self.items.values() if i.status in _PENDING_STATUSES]

        def _key(item: WorkflowItem) -> tuple[int, int, float, float, float, str]:
            rem = self.remaining_sla_minutes(item.target_id)
            return (
                rank.get(item.status, 9),
                -int(item.current_level),
                rem if rem is not None else float("inf"),
                item.component_dos if item.component_dos is not None else float("inf"),
                -item.amount_usd,
                item.target_id,
            )

        return sorted(pending, key=_key)
