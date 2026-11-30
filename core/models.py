"""Gemeinsame Datenmodelle (ohne GUI- oder Browser-Abhängigkeiten)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class UnfollowOutcome(str, Enum):
    """Ergebnis eines einzelnen Entfolgen-Versuchs (Wert = Status im Aktionsprotokoll)."""

    UNFOLLOWED = "success"
    ALREADY_NOT_FOLLOWING = "already_unfollowed"
    NOT_FOUND = "not_found"
    FOLLOWS_BACK = "skipped_follows_back"
    UNKNOWN_STATE = "unknown_state"
    WHITELISTED = "skipped_whitelist"
    ERROR = "error"
    BLOCKED = "blocked"


STATUS_LABELS = {
    UnfollowOutcome.UNFOLLOWED.value: "Entfolgt",
    UnfollowOutcome.ALREADY_NOT_FOLLOWING.value: "Bereits nicht mehr gefolgt",
    UnfollowOutcome.NOT_FOUND.value: "Account existiert nicht mehr",
    UnfollowOutcome.FOLLOWS_BACK.value: "Übersprungen (folgt doch zurück)",
    UnfollowOutcome.UNKNOWN_STATE.value: "Übersprungen (Status unklar)",
    UnfollowOutcome.WHITELISTED.value: "Übersprungen (Ausnahmeliste)",
    UnfollowOutcome.ERROR.value: "Fehler",
    UnfollowOutcome.BLOCKED.value: "Gestoppt (Warnung von Instagram)",
}


@dataclass(frozen=True)
class CollectionResult:
    """Ergebnis beim Auslesen einer Liste im Browser."""

    usernames: list[str]
    expected: int | None   # von Instagram angezeigte Gesamtzahl (None = nicht ermittelbar)
    complete: bool


@dataclass(frozen=True)
class ComparisonResult:
    mutual: list[str]               # ich folge ihnen, sie folgen mir
    not_following_back: list[str]   # ich folge ihnen, sie mir nicht
    fans: list[str]                 # sie folgen mir, ich ihnen nicht


@dataclass(frozen=True)
class ExportData:
    followers: list[str]
    following: list[str]
    files: list[str]


@dataclass
class SyncSummary:
    source: str                     # "browser" oder "export"
    followers: int
    following: int
    followers_expected: int | None
    following_expected: int | None
    complete: bool
    note: str = ""


@dataclass
class BatchSyncResult:
    """Ergebnis der Synchronisierung eines Accounts im Batch-Lauf."""

    account_id: str
    username: str
    status: str                    # "ok" | "skipped" | "error" | "cancelled"
    detail: str = ""
    summary: SyncSummary | None = None


@dataclass
class BatchSyncReport:
    """Zusammenfassung eines Batch-Laufs über mehrere geöffnete Accounts."""

    results: list[BatchSyncResult] = field(default_factory=list)

    @staticmethod
    def category(result: BatchSyncResult) -> str:
        if result.status != "ok":
            return result.status
        if result.summary is not None and not result.summary.complete:
            return "incomplete"
        return "complete"

    def counts(self) -> dict[str, int]:
        counts = {"complete": 0, "incomplete": 0, "skipped": 0,
                  "error": 0, "cancelled": 0}
        for result in self.results:
            counts[self.category(result)] += 1
        return counts

    def summary(self) -> str:
        counts = self.counts()
        labels = (("complete", "vollständig"), ("incomplete", "unvollständig"),
                  ("skipped", "übersprungen"), ("error", "Fehler"),
                  ("cancelled", "abgebrochen"))
        parts = [f"{counts[key]} {label}" for key, label in labels if counts[key]]
        lines = ["Batch-Synchronisierung: " + (", ".join(parts) if parts else "keine Accounts")]
        if self.results:
            lines.append("")
        for result in self.results:
            name = f"@{result.username}" if result.username else "Account"
            category = self.category(result)
            if category == "complete" and result.summary is not None:
                lines.append(f"✓ {name}: {result.summary.followers} Follower, "
                             f"{result.summary.following} Following")
            elif category == "incomplete":
                note = (result.summary.note if result.summary else "") or "Listen unvollständig"
                lines.append(f"⚠ {name}: unvollständig – {note}")
            elif category == "error":
                lines.append(f"✖ {name}: {result.detail or 'Fehler'}")
            elif category == "cancelled":
                lines.append(f"⏹ {name}: abgebrochen")
            else:
                lines.append(f"– {name}: {result.detail or 'übersprungen'}")
        return "\n".join(lines)


@dataclass
class UnfollowPlan:
    candidates: list[str]           # werden entfolgt (nach Abzug der Ausnahmeliste)
    protected: list[str]            # durch die Ausnahmeliste geschützt
    quota: int                      # so viele Entfolgen-Aktionen sind jetzt laut Limits erlaubt
    source: str
    synced_at: str


@dataclass
class UnfollowReport:
    counts: dict[str, int] = field(default_factory=dict)
    stopped_reason: str | None = None
    handled: int = 0
    remaining: int = 0

    def add(self, outcome: UnfollowOutcome) -> None:
        self.counts[outcome.value] = self.counts.get(outcome.value, 0) + 1
        self.handled += 1

    def count(self, outcome: UnfollowOutcome) -> int:
        return self.counts.get(outcome.value, 0)

    def summary(self) -> str:
        lines = []
        for key, label in STATUS_LABELS.items():
            if self.counts.get(key):
                lines.append(f"{label}: {self.counts[key]}")
        if not lines:
            lines.append("Es wurde keine Aktion ausgeführt.")
        if self.remaining:
            lines.append(f"Noch offen: {self.remaining}")
        if self.stopped_reason:
            lines.append("")
            lines.append(f"Gestoppt: {self.stopped_reason}")
        return "\n".join(lines)
