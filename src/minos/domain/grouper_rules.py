"""Owner-approved executable subset of attachment 9 (decision 2026-10-07).

Executable: diagnosis/procedure presence, supported procedure counts,
`all`/`any`, completed-year age, duration and reported discharge-mode rules.
Several roots are alternatives under the owner decision. Unsupported rules
remain undetermined; unknown facts never become met or not met.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from minos.domain import jgp_conditions as c
from minos.domain.encounter import HospitalizationType
from minos.domain.grouper import GrouperError
from minos.domain.grouper_candidates import CandidateResult, Catalog
from minos.domain.wards import Ward

MAX_GROUP_NODES = 512
type Verdict = Literal["met", "not_met", "undetermined"]
type Status = Literal["valid", "invalid", "undetermined"]
# Why: ingest gives this to a list the source does not name, and no reader may take it for a name.
UNNAMED_LIST = "poniższa lista"


def reader_label(label: str) -> str:
    """A list label as a reader may see it: empty when the source names no list."""
    return "" if label == UNNAMED_LIST else label


@dataclass(frozen=True)
class SelectorCodes:
    identity: int
    codes: frozenset[str]
    # Never expanded: a fact inside a family keeps the verdict undetermined.
    families: tuple[str, ...]
    list_ids: tuple[int, ...] = ()
    source_rows: tuple[int, ...] = ()
    # Source labels aligned with `list_ids`; empty when the source gives no name.
    list_labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class GroupRules:
    catalog: Catalog
    code: str
    # Rows of the governing catalog release in force on the service date. Zero
    # means the group cannot be settled then; several are ambiguous.
    catalog_rows: int
    # The catalog's trailing `*` marker; only meaningful for exactly one row.
    procedural: bool
    roots: tuple[int, ...]
    nodes: tuple[c.Condition, ...]
    selectors: tuple[SelectorCodes, ...]
    # The single governing row and its catalog measures (points in hundredths,
    # financed stays in days); empty unless exactly one row governs the date.
    source_row: int | None = None
    base_values: tuple[tuple[str, int], ...] = ()

    def __post_init__(self) -> None:
        if len(self.nodes) > MAX_GROUP_NODES:
            raise GrouperError("group condition nodes exceed bound")
        if not 0 <= self.catalog_rows <= 8:
            raise GrouperError("invalid governing catalog row count")
        if len({node.identity for node in self.nodes}) != len(self.nodes):
            raise GrouperError("duplicate group condition node")


@dataclass(frozen=True, repr=False)
class NodeVerdict:
    node: int
    verdict: Verdict
    reason: str
    rule: c.Condition | None = None
    matched_codes: tuple[str, ...] = ()
    observed: tuple[tuple[str, int | None], ...] = ()
    selector: SelectorCodes | None = None
    # Indexes into preparation facts, never patient identities.
    consulted: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True, repr=False)
class RoutingTrace:
    outcome: Verdict
    reason: str
    procedural: bool | None
    procedure_indexes: tuple[int, ...]
    duration_days: int | None
    algorithm_paragraphs: tuple[int, ...] = (105, 106, 107, 108, 109, 110, 111)


@dataclass(frozen=True, repr=False)
class GroupEvaluation:
    catalog: Catalog
    group: str
    status: Status
    conditions: Verdict
    # Paragraphs 105-111: whether a conservative group may be settled given
    # the reported procedures. Procedural groups route through their lists.
    routing: Verdict
    reasons: tuple[str, ...]
    nodes: tuple[NodeVerdict, ...]
    roots: tuple[int, ...] = ()
    catalog_row: int | None = None
    routing_trace: RoutingTrace | None = None


@dataclass(frozen=True)
class StayFacts:
    hospitalization_type: HospitalizationType
    same_day: bool
    # Algorithm duration, known only for a complete, product-free report.
    days: int | None


@dataclass(frozen=True, repr=False)
class BasePoints:
    """Catalog base points for the settlement mode; never final points."""

    determined: bool
    reason: str
    measure: str | None = None
    base_hundredths: int | None = None
    extra_days: int = 0
    extra_hundredths: int = 0
    # Why: a short-stay value replaces the group's full value, and a reader comparing the two needs both.
    standard_hundredths: int | None = None
    kind: Literal["catalog_base_points_without_modifiers"] = (
        "catalog_base_points_without_modifiers"
    )

    @property
    def total_hundredths(self) -> int | None:
        if self.base_hundredths is None:
            return None
        return self.base_hundredths + self.extra_hundredths


@dataclass(frozen=True, repr=False)
class GroupingResult:
    candidates: CandidateResult
    # One evaluation and one base-points answer per candidate, in order.
    evaluations: tuple[GroupEvaluation, ...]
    points: tuple[BasePoints, ...]
    # Valid groups by base points, highest first (paragraph 113: the
    # provider chooses; the first is the highest value, not "the" answer).
    ranking: tuple[tuple[Catalog, str], ...]
    stay: StayFacts
    scope: Literal["base_points_without_modifiers"] = "base_points_without_modifiers"
    near_misses: tuple[NearMiss, ...] = ()
    missing_codes: tuple[MissingCodes, ...] = ()
    # Why: counts groups, not hints; only the first few are kept, so a reader can say that there are more.
    missing_codes_total: int = 0
    # Why: a ward code is no proof of the contract scope, so these only warn.
    unlisted_wards: Mapping[tuple[str, str], tuple[Ward, ...]] = field(
        default_factory=dict[tuple[str, str], tuple[Ward, ...]]
    )

    def __post_init__(self) -> None:
        order = [(c.catalog, c.group) for c in self.candidates.candidates]
        if [(e.catalog, e.group) for e in self.evaluations] != order:
            raise GrouperError("evaluations must follow the candidates")
        if len(self.points) != len(order):
            raise GrouperError("base points must follow the candidates")
        valid = {(e.catalog, e.group) for e in self.evaluations if e.status == "valid"}
        if set(self.ranking) != valid or len(self.ranking) != len(valid):
            raise GrouperError("ranking must list exactly the valid groups")


class ModifierBindingUnbound(GrouperError):
    """No reviewed MODTAR binding governs the date; final points are refused."""


@dataclass(frozen=True, repr=False)
class NearMiss:
    """A single reported scalar fact could change invalid to valid.

    Proven by reevaluating the whole group, including routing. This is a
    documentation-check explanation, never a proposed encounter edit.
    """

    catalog: Catalog
    group: str
    node: int
    fact: Literal["completed_years", "duration_days", "discharge_mode"]


type CodeKind = Literal["procedure", "diagnosis"]
type Needed = Literal["ward", "date"]


@dataclass(frozen=True, repr=False)
class ProcedurePlace:
    """Where one more procedure of this stay would count, and what to report first."""

    performed_on: date | None = None
    needs: tuple[Needed, ...] = ()


@dataclass(frozen=True, repr=False)
class MissingCodes:
    """Codes of which any single one would change the group to valid.

    Proven like `NearMiss`. They are in code order, never by points, and only a
    performed and documented one may be added.
    """

    catalog: Catalog
    group: str
    kind: CodeKind
    # Why: several unmet requirements here are alternatives, any one of them is enough.
    nodes: tuple[int, ...]
    # Why: empty when any of the unmet requirements names bare codes or an unnamed list.
    lists: tuple[str, ...]
    codes: tuple[str, ...]
    # Why: an excluded ward or a type W product leaves the code unresolved until these are reported with it.
    needs: tuple[Needed, ...] = ()


type ModifierOutcome = Literal["applied", "possible", "rejected", "undetermined"]


@dataclass(frozen=True, repr=False)
class ModifierDecision:
    symbol: str
    provenance: Literal["MODTAR", "manual_legal_overlay"]
    source_citation: str
    coefficient_millionths: int
    outcome: ModifierOutcome
    reason: str
    # For a possible modifier: what declaring it adds to the total; None when no total would follow.
    would_add_hundredths: int | None = None


@dataclass(frozen=True, repr=False)
class FinalPoints:
    catalog: Catalog
    group: str
    base: BasePoints
    decisions: tuple[ModifierDecision, ...]
    # Base x [sum of applied coefficients - (their number - 1)], rounded half-up once to 0.01 point.
    total_hundredths: int | None
    notes: tuple[str, ...]
