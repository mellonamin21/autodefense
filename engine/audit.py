"""engine/audit.py - Denetim izi (Audit Log), rol/tekrar kontrolü, gerekçeli override ve 30 dk geri alma."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .governance import LEVEL_LABELS, Level

DETECT = "TESPIT"
AUTO = "OTONOM"
APPROVE = "ONAY"
OVERRIDE = "OVERRIDE"
REVERT = "GERI_ALMA"
REJECT = "RET"
ESCALATE = "ESKALASYON"
SLA_BREACH = "SLA_IHLALI"
HOLD = "BEKLEME"

_DECISION_ACTIONS = frozenset({AUTO, APPROVE, OVERRIDE, REVERT, REJECT})
_HUMAN_TERMINAL_ACTIONS = frozenset({APPROVE, OVERRIDE, REJECT})
_AUTO_TERMINAL_ACTIONS = frozenset({AUTO, APPROVE, OVERRIDE, REJECT})
PLAN_GATE_TARGET = "PLAN_KAPISI"
_PLAN_GATE_ALIASES = frozenset({PLAN_GATE_TARGET, "PLAN"})

# Yetki seviyesine göre izinli karar verici roller (Karar 4)
ALLOWED_ROLES: dict[Level, frozenset[str]] = {
    Level.AUTO: frozenset({"Sistem"}),
    Level.MANAGER: frozenset(
        {
            "Tedarik Yöneticisi",
            "Operasyon Yöneticisi",
            "Kriz Masası",
            "Üst Komuta",
        }
    ),
    Level.CRISIS: frozenset(
        {
            "Kriz Masası",
            "Üst Komuta",
        }
    ),
}

UI_HUMAN_ROLES: tuple[str, ...] = (
    "Tedarik Yöneticisi",
    "Operasyon Yöneticisi",
    "Kriz Masası",
    "Üst Komuta",
)


@dataclass(frozen=True, slots=True)
class AuditEntry:
    ts: datetime
    action: str
    actor: str
    target: str
    level: int
    detail: str = ""
    reason: str = ""


class AuditLog:
    """Kesinti tespitinden son onaya kadar tüm otonom ve insan kararlarını kaydeder."""

    def __init__(
        self,
        requires_reason: bool = True,
        revert_window_min: int = 30,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if revert_window_min < 0:
            raise ValueError("Geri alma penceresi negatif olamaz.")
        self.entries: list[AuditEntry] = []
        self.requires_reason = requires_reason
        self.revert_window = timedelta(minutes=revert_window_min)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.epoch_idx: int = 0

    def _effective_epoch_idx(self, epoch_idx: int | None = None) -> int:
        idx = self.epoch_idx if epoch_idx is None else int(epoch_idx)
        return max(0, min(idx, len(self.entries)))

    def _validate_role(self, actor: str, level: int | Level) -> str:
        clean_actor = actor.strip()
        if not clean_actor:
            raise ValueError("Aktör alanı boş olamaz.")
        lvl = Level(int(level))
        allowed = ALLOWED_ROLES[lvl]
        if clean_actor not in allowed:
            raise ValueError(
                f"'{clean_actor}' rolü {LEVEL_LABELS[lvl]} için yetkili değil. "
                f"İzinli roller: {', '.join(sorted(allowed))}"
            )
        return clean_actor

    def _last_decision_event(
        self, target: str, *, epoch_idx: int | None = None
    ) -> AuditEntry | None:
        clean_target = target.strip()
        start = self._effective_epoch_idx(epoch_idx)
        return next(
            (
                e
                for e in reversed(self.entries[start:])
                if e.target == clean_target and e.action in _DECISION_ACTIONS
            ),
            None,
        )

    def _add(
        self,
        action: str,
        actor: str,
        target: str,
        level: int | Level,
        detail: str = "",
        reason: str = "",
    ) -> AuditEntry:
        clean_actor = actor.strip()
        clean_target = target.strip()
        if not clean_actor:
            raise ValueError("Aktör alanı boş olamaz.")
        if not clean_target:
            raise ValueError("Hedef alanı boş olamaz.")
        valid_lvl = Level(int(level))
        entry = AuditEntry(
            ts=self._clock(),
            action=action,
            actor=clean_actor,
            target=clean_target,
            level=int(valid_lvl),
            detail=detail.strip(),
            reason=reason.strip(),
        )
        self.entries.append(entry)
        return entry

    def detect(self, detail: str) -> AuditEntry:
        return self._add(DETECT, "Sistem", "KRIZ", Level.AUTO, detail)

    def auto_execute(
        self,
        target: str,
        detail: str = "",
        level: int | Level = Level.AUTO,
        auto_total: float | None = None,
        auto_limit: float | None = None,
        *,
        epoch_idx: int | None = None,
    ) -> AuditEntry:
        """Yalnızca Seviye 0 ve plandaki otonom satır toplamı otonom limiti aşmıyorsa yürütür."""
        if int(level) != int(Level.AUTO):
            raise ValueError(
                f"{target} için yetki seviyesi Seviye {int(level)}; "
                "Seviye 1 ve Seviye 2 siparişler otonom yürütülemez, insan onayı zorunludur."
            )
        if auto_total is not None and auto_limit is not None and float(auto_total) > float(auto_limit) + 1e-9:
            raise ValueError(
                f"Plandaki otonom satırların toplamı ({auto_total:,.0f} $) otonom limiti "
                f"({auto_limit:,.0f} $) aşıyor; insan onayı zorunludur."
            )
        last = self._last_decision_event(target, epoch_idx=epoch_idx)
        if last is not None:
            if last.action == REVERT:
                raise ValueError(
                    f"{target} daha önce geri alındı; tekrar otonom yürütülemez, insan onayı gerekir."
                )
            raise ValueError(
                f"{target} için aktif karar zaten mevcut ({last.action}); tekrar otonom yürütülemez."
            )
        return self._add(AUTO, "Sistem", target, Level.AUTO, detail)

    def approve(
        self,
        target: str,
        actor: str,
        level: int | Level,
        detail: str = "",
        *,
        epoch_idx: int | None = None,
    ) -> AuditEntry:
        """Yetkili rol tarafından tek seferlik onay kaydı ekler (geri alınmış sipariş yeniden onaylanabilir)."""
        required_lvl = Level.MANAGER if int(level) == int(Level.AUTO) else Level(int(level))
        clean_actor = self._validate_role(actor, required_lvl)
        last = self._last_decision_event(target, epoch_idx=epoch_idx)
        if last is not None and last.action in (AUTO, APPROVE, OVERRIDE):
            raise ValueError(
                f"{target} için aktif karar zaten mevcut ({last.action}); tekrar onaylanamaz."
            )
        return self._add(APPROVE, clean_actor, target, level, detail)

    def override(
        self,
        target: str,
        actor: str,
        level: int | Level,
        detail: str,
        reason: str,
    ) -> AuditEntry:
        """Yetkili rol tarafından gerekçeli manuel override kaydeder."""
        if self.requires_reason and not reason.strip():
            raise ValueError("Override için gerekçe zorunludur.")
        required_lvl = Level.MANAGER if int(level) == int(Level.AUTO) else Level(int(level))
        clean_actor = self._validate_role(actor, required_lvl)
        return self._add(OVERRIDE, clean_actor, target, level, detail, reason)

    def revert_auto(
        self,
        target: str,
        actor: str,
        reason: str,
        *,
        epoch_idx: int | None = None,
    ) -> AuditEntry:
        """Otonom siparişi geri alma penceresi içinde yetkili rol ve gerekçeyle iptal eder."""
        if not reason.strip():
            raise ValueError("Geri alma için gerekçe zorunludur.")
        clean_actor = self._validate_role(actor, Level.MANAGER)

        clean_target = target.strip()
        last_event = self._last_decision_event(clean_target, epoch_idx=epoch_idx)
        if last_event is None:
            raise ValueError(f"{clean_target} için otonom sipariş kaydı yok.")
        if last_event.action == REVERT:
            raise ValueError(f"{clean_target} için otonom sipariş zaten geri alındı.")
        if last_event.action != AUTO:
            raise ValueError(
                f"{clean_target} için son karar {last_event.action} olduğundan otonom geri alma uygulanamaz."
            )

        elapsed = self._clock() - last_event.ts
        if elapsed < timedelta(0):
            raise ValueError("Saat geri gittiği için geri alma doğrulanamadı.")
        if elapsed > self.revert_window:
            raise ValueError("Geri alma penceresi doldu.")

        return self._add(
            REVERT, clean_actor, clean_target, Level.MANAGER, "Otonom sipariş geri alındı", reason
        )

    def reject(
        self,
        target: str,
        actor: str,
        level: int | Level,
        detail: str = "",
        reason: str = "",
    ) -> AuditEntry:
        """Yetkili rol tarafından gerekçeli sipariş/plan reddini kaydeder."""
        if self.requires_reason and not reason.strip():
            raise ValueError("Ret işlemi için gerekçe zorunludur.")
        required_lvl = Level.MANAGER if int(level) == int(Level.AUTO) else Level(int(level))
        clean_actor = self._validate_role(actor, required_lvl)
        return self._add(REJECT, clean_actor, target, level, detail, reason)

    def hold(
        self,
        target: str,
        actor: str,
        level: int | Level,
        detail: str = "",
        reason: str = "",
    ) -> AuditEntry:
        """Sipariş satırının beklemeye alınmasını kaydeder."""
        required_lvl = Level.MANAGER if int(level) == int(Level.AUTO) else Level(int(level))
        clean_actor = self._validate_role(actor, required_lvl)
        return self._add(HOLD, clean_actor, target, level, detail, reason)

    def escalate(
        self,
        target: str,
        actor: str,
        to_level: int | Level,
        detail: str = "",
        reason: str = "",
    ) -> AuditEntry:
        """SLA ihlali veya yetki aşımı nedeniyle üst seviyeye eskalasyonu kaydeder."""
        return self._add(ESCALATE, actor, target, to_level, detail, reason)

    def sla_breach(self, target: str, level: int | Level, detail: str = "") -> AuditEntry:
        """SLA süre ihlalini denetim izine yazar."""
        return self._add(SLA_BREACH, "Sistem", target, level, detail)

    def revert_window_status(
        self, target: str, *, epoch_idx: int | None = None
    ) -> tuple[bool, float, bool, str]:
        """Otonom siparişin geri alma penceresi durumunu döndürür."""
        clean_target = target.strip()
        last_event = self._last_decision_event(clean_target, epoch_idx=epoch_idx)
        if last_event is None:
            return False, 0.0, False, f"{clean_target} için otonom sipariş kaydı yok."
        if last_event.action == REVERT:
            return False, 0.0, False, f"{clean_target} için otonom sipariş zaten geri alındı."
        if last_event.action != AUTO:
            return (
                False,
                0.0,
                False,
                f"{clean_target} için son karar {last_event.action} olduğundan geri alma uygulanamaz.",
            )
        elapsed = self._clock() - last_event.ts
        if elapsed < timedelta(0):
            return False, 0.0, False, "Saat geri gittiği için geri alma doğrulanamadı."
        rem = (self.revert_window - elapsed).total_seconds() / 60.0
        if rem < 0.0:
            return False, 0.0, True, "Geri alma penceresi doldu."
        return True, round(rem, 2), False, f"Geri alınabilir ({rem:.1f} dk kaldı)."

    def latest_decision_by_target(self, *, epoch_idx: int | None = None) -> dict[str, AuditEntry]:
        """Aktif epoch içindeki her hedef için son etkili kararı döndürür."""
        start = self._effective_epoch_idx(epoch_idx)
        latest: dict[str, AuditEntry] = {}
        for entry in self.entries[start:]:
            if entry.action not in _DECISION_ACTIONS:
                continue
            prev = latest.get(entry.target)
            if prev is not None and prev.action == entry.action and entry.action in (AUTO, APPROVE):
                continue
            latest[entry.target] = entry
        return latest

    def _detect_timestamp(self, *, epoch_idx: int | None = None) -> datetime | None:
        start = self._effective_epoch_idx(epoch_idx)
        ts = next((e.ts for e in self.entries[start:] if e.action == DETECT), None)
        if ts is not None:
            return ts
        return next((e.ts for e in self.entries if e.action == DETECT), None)

    def decision_minutes(self, *, epoch_idx: int | None = None) -> float | None:
        """Son karar zamanı - kesinti tespit zamanı (dakika)."""
        start = self._detect_timestamp(epoch_idx=epoch_idx)
        latest = self.latest_decision_by_target(epoch_idx=epoch_idx)
        decisions = [e.ts for e in latest.values() if e.action in _AUTO_TERMINAL_ACTIONS]
        if start is None or not decisions:
            return None
        return max(0.0, (max(decisions) - start).total_seconds() / 60.0)

    def plan_decision_minutes(
        self,
        auto_targets: set[str],
        human_targets: set[str],
        require_plan_gate: bool = False,
        *,
        epoch_idx: int | None = None,
    ) -> float | None:
        """Tüm zorunlu onaylar tamamlandığında kriz karar süresini (dk) döndürür; eksikse None."""
        start = self._detect_timestamp(epoch_idx=epoch_idx)
        if start is None:
            return None
        if not auto_targets and not human_targets and not require_plan_gate:
            return None

        latest = self.latest_decision_by_target(epoch_idx=epoch_idx)
        resolved_times: list[datetime] = []

        for target in auto_targets:
            entry = latest.get(target)
            if entry is None or entry.action not in _AUTO_TERMINAL_ACTIONS:
                return None
            resolved_times.append(entry.ts)

        for target in human_targets:
            entry = latest.get(target)
            if entry is None or entry.action not in _HUMAN_TERMINAL_ACTIONS:
                return None
            resolved_times.append(entry.ts)

        if require_plan_gate:
            gate_entries = [
                latest[alias]
                for alias in _PLAN_GATE_ALIASES
                if alias in latest and latest[alias].action in _HUMAN_TERMINAL_ACTIONS
            ]
            if not gate_entries:
                return None
            resolved_times.append(max(e.ts for e in gate_entries))

        if not resolved_times:
            return None
        return max(0.0, (max(resolved_times) - start).total_seconds() / 60.0)

    def recommendation_acceptance_pct(self, *, epoch_idx: int | None = None) -> float | None:
        """Değiştirilmeden kabul edilen tekil öneri / toplam tekil öneri x 100.

        Not: Gerçekleşen saha doğruluğu değil, sistem önerisinin insan tarafından
        override/iptal/ret edilmeden kabul edilme oranıdır.
        """
        raw_latest = self.latest_decision_by_target(epoch_idx=epoch_idx)
        if not raw_latest:
            return None
        # PLAN ve PLAN_KAPISI takma adlarını tek hedef olarak birleştir
        latest: dict[str, AuditEntry] = {}
        for target, entry in raw_latest.items():
            canonical = PLAN_GATE_TARGET if target in _PLAN_GATE_ALIASES else target
            prev = latest.get(canonical)
            if prev is None or entry.ts >= prev.ts:
                latest[canonical] = entry
        accepted = sum(1 for e in latest.values() if e.action in (AUTO, APPROVE))
        return accepted / len(latest) * 100.0

    def accuracy_pct(self) -> float | None:
        """Geriye dönük uyumluluk takma adı -> recommendation_acceptance_pct()."""
        return self.recommendation_acceptance_pct()

    def to_records(self) -> list[dict[str, str]]:
        """Streamlit tablo gösterimi için düz sözlük listesi."""
        return [
            {
                "Zaman (UTC)": e.ts.strftime("%Y-%m-%d %H:%M:%S"),
                "İşlem": e.action,
                "Aktör": e.actor,
                "Hedef": e.target,
                "Seviye": LEVEL_LABELS.get(Level(e.level), str(e.level)),
                "Detay": e.detail,
                "Gerekçe": e.reason,
            }
            for e in self.entries
        ]

    def to_csv(self, notice: str | None = None) -> str:
        """Denetim izini CSV metni olarak dışa aktarır (sentetik modda uyarı satırı ekler)."""
        records = self.to_records()
        fieldnames = ["Zaman (UTC)", "İşlem", "Aktör", "Hedef", "Seviye", "Detay", "Gerekçe"]
        buf = io.StringIO()
        if notice:
            buf.write(f"# {notice}\n")
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)
        return buf.getvalue()
