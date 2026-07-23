"""Central, versioned relationship semantics for Strategy Intelligence.

This module is the executable authority for graph-relevant relation names and
their behavior.  It deliberately contains no SQL and performs no traversal.
Canonical writers and graph readers consume this registry instead of inventing
direction, inverse, composition, or lifecycle rules locally.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Iterable, Mapping

from strategy_contracts import CLAIM_TYPES


RELATION_REGISTRY_VERSION: Final[str] = "5.0"

OBJECT_FAMILY: Final[str] = "object"
ONTOLOGY_FAMILY: Final[str] = "ontology"
OBJECT_ONTOLOGY_MAPPING_FAMILY: Final[str] = "object_ontology_mapping"
RELATION_FAMILIES: Final[frozenset[str]] = frozenset(
    {
        OBJECT_FAMILY,
        ONTOLOGY_FAMILY,
        OBJECT_ONTOLOGY_MAPPING_FAMILY,
    }
)

PAIR_DERIVE: Final[str] = "derive"
PAIR_PATH_ONLY: Final[str] = "path_only"
PAIR_INCOMPATIBLE: Final[str] = "incompatible"
PAIR_UNSUPPORTED: Final[str] = "unsupported"
PAIR_OUTCOMES: Final[frozenset[str]] = frozenset(
    {
        PAIR_DERIVE,
        PAIR_PATH_ONLY,
        PAIR_INCOMPATIBLE,
        PAIR_UNSUPPORTED,
    }
)

SELF_LINK_FORBIDDEN: Final[str] = "forbidden"
SELF_LINK_NOT_APPLICABLE: Final[str] = "not_applicable_cross_domain"

SAME_RELEASE_NOT_APPLICABLE: Final[str] = "not_applicable"
SAME_RELEASE_REQUIRED: Final[str] = "same_ontology_release_required"
SAME_RELEASE_TARGET_REQUIRED: Final[str] = "target_ontology_release_required"

NO_COMPOSITION: Final[str] = "no_composition"
HOMOGENEOUS_DERIVATION: Final[str] = "homogeneous_logical_derivation"
HOMOGENEOUS_PATH_ONLY: Final[str] = "homogeneous_path_only"
ONTOLOGY_EXPANSION_PATH_ONLY: Final[str] = "ontology_expansion_path_only"


@dataclass(frozen=True)
class RelationSemantics:
    """Complete behavior contract for one stored relationship name."""

    family: str
    stored_name: str
    human_definition: str
    source_domain: str
    target_domain: str
    canonical_direction: str
    inverse_view_name: str | None
    symmetric: bool
    logical_transitive: bool
    query_reachable: bool
    self_link_policy: str
    same_release_policy: str
    evidence_required: bool
    allowed_claim_types: frozenset[str]
    conflicts: tuple[str, ...]
    composition_policy: str
    retirement_version_policy: str

    @property
    def qualified_name(self) -> str:
        return qualify_relation(self.family, self.stored_name)


@dataclass(frozen=True)
class RelationPairOutcome:
    """Deterministic result for one ordered pair of registered relations."""

    outcome: str
    rule_id: str | None
    derived_relation: str | None
    issue_code: str | None
    reason: str


@dataclass(frozen=True)
class RelationAssertionViolation:
    """One executable violation of a stored relation's registry policy."""

    code: str
    field: str
    reason: str


def qualify_relation(family: str, stored_name: str) -> str:
    """Return the unambiguous public key for a relation."""

    return f"{family}.{stored_name}"


def _entry(
    *,
    family: str,
    stored_name: str,
    human_definition: str,
    source_domain: str,
    target_domain: str,
    canonical_direction: str,
    inverse_view_name: str | None,
    symmetric: bool,
    logical_transitive: bool,
    query_reachable: bool,
    self_link_policy: str,
    same_release_policy: str,
    evidence_required: bool,
    allowed_claim_types: frozenset[str],
    conflicts: tuple[str, ...],
    composition_policy: str,
    retirement_version_policy: str,
) -> RelationSemantics:
    # There are intentionally no defaults: every behavioral field is explicit
    # at every registry entry.
    return RelationSemantics(
        family=family,
        stored_name=stored_name,
        human_definition=human_definition,
        source_domain=source_domain,
        target_domain=target_domain,
        canonical_direction=canonical_direction,
        inverse_view_name=inverse_view_name,
        symmetric=symmetric,
        logical_transitive=logical_transitive,
        query_reachable=query_reachable,
        self_link_policy=self_link_policy,
        same_release_policy=same_release_policy,
        evidence_required=evidence_required,
        allowed_claim_types=allowed_claim_types,
        conflicts=conflicts,
        composition_policy=composition_policy,
        retirement_version_policy=retirement_version_policy,
    )


_ALL_CLAIM_TYPES: Final[frozenset[str]] = frozenset(CLAIM_TYPES)
_OBJECT_VERSION_POLICY: Final[str] = (
    "pinned_object_versions_exclude_retired_by_default"
)
_ONTOLOGY_VERSION_POLICY: Final[str] = (
    "pinned_term_versions_same_release_exclude_retired_by_default"
)
_MAPPING_VERSION_POLICY: Final[str] = (
    "pinned_object_and_term_versions_exclude_retired_by_default"
)

_ENTRIES: Final[tuple[RelationSemantics, ...]] = (
    _entry(
        family=OBJECT_FAMILY,
        stored_name="example_of",
        human_definition="The source object is a positive example of the target object.",
        source_domain="object_version",
        target_domain="object_version",
        canonical_direction="source_to_target",
        inverse_view_name="has_example",
        symmetric=False,
        logical_transitive=False,
        query_reachable=False,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_NOT_APPLICABLE,
        evidence_required=True,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=NO_COMPOSITION,
        retirement_version_policy=_OBJECT_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_FAMILY,
        stored_name="anti_example_of",
        human_definition="The source object is a counterexample to the target object.",
        source_domain="object_version",
        target_domain="object_version",
        canonical_direction="source_to_target",
        inverse_view_name="has_anti_example",
        symmetric=False,
        logical_transitive=False,
        query_reachable=False,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_NOT_APPLICABLE,
        evidence_required=True,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=NO_COMPOSITION,
        retirement_version_policy=_OBJECT_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_FAMILY,
        stored_name="fails_when",
        human_definition="The source object fails under the condition represented by the target.",
        source_domain="object_version",
        target_domain="object_version",
        canonical_direction="source_to_target",
        inverse_view_name="is_failure_condition_for",
        symmetric=False,
        logical_transitive=False,
        query_reachable=False,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_NOT_APPLICABLE,
        evidence_required=True,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=NO_COMPOSITION,
        retirement_version_policy=_OBJECT_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_FAMILY,
        stored_name="qualifies",
        human_definition="The source object narrows or conditions the target object's claim.",
        source_domain="object_version",
        target_domain="object_version",
        canonical_direction="source_to_target",
        inverse_view_name="qualified_by",
        symmetric=False,
        logical_transitive=False,
        query_reachable=False,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_NOT_APPLICABLE,
        evidence_required=True,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=NO_COMPOSITION,
        retirement_version_policy=_OBJECT_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_FAMILY,
        stored_name="contradicts",
        human_definition="The two objects make materially incompatible claims.",
        source_domain="object_version",
        target_domain="object_version",
        canonical_direction="symmetric",
        inverse_view_name="contradicts",
        symmetric=True,
        logical_transitive=False,
        query_reachable=False,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_NOT_APPLICABLE,
        evidence_required=True,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=NO_COMPOSITION,
        retirement_version_policy=_OBJECT_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_FAMILY,
        stored_name="supersedes",
        human_definition=(
            "The source object replaces the target object as the later preferred version."
        ),
        source_domain="object_version",
        target_domain="object_version",
        canonical_direction="source_to_target",
        inverse_view_name="superseded_by",
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_NOT_APPLICABLE,
        evidence_required=True,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=HOMOGENEOUS_PATH_ONLY,
        retirement_version_policy=_OBJECT_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_FAMILY,
        stored_name="related_to",
        human_definition=(
            "The two objects are directly associated without a stronger asserted predicate."
        ),
        source_domain="object_version",
        target_domain="object_version",
        canonical_direction="symmetric",
        inverse_view_name="related_to",
        symmetric=True,
        logical_transitive=False,
        query_reachable=False,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_NOT_APPLICABLE,
        evidence_required=True,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=NO_COMPOSITION,
        retirement_version_policy=_OBJECT_VERSION_POLICY,
    ),
    _entry(
        family=ONTOLOGY_FAMILY,
        stored_name="broader_than",
        human_definition="The source concept semantically contains the narrower target concept.",
        source_domain="ontology_term_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name="narrower_than",
        symmetric=False,
        logical_transitive=True,
        query_reachable=True,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(qualify_relation(ONTOLOGY_FAMILY, "related_to"),),
        composition_policy=HOMOGENEOUS_DERIVATION,
        retirement_version_policy=_ONTOLOGY_VERSION_POLICY,
    ),
    _entry(
        family=ONTOLOGY_FAMILY,
        stored_name="narrower_than",
        human_definition=(
            "The source concept is semantically contained by the broader target concept."
        ),
        source_domain="ontology_term_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name="broader_than",
        symmetric=False,
        logical_transitive=True,
        query_reachable=True,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(qualify_relation(ONTOLOGY_FAMILY, "related_to"),),
        composition_policy=HOMOGENEOUS_DERIVATION,
        retirement_version_policy=_ONTOLOGY_VERSION_POLICY,
    ),
    _entry(
        family=ONTOLOGY_FAMILY,
        stored_name="related_to",
        human_definition="The two concepts are associated without a hierarchy assertion.",
        source_domain="ontology_term_version",
        target_domain="ontology_term_version",
        canonical_direction="symmetric",
        inverse_view_name="related_to",
        symmetric=True,
        logical_transitive=False,
        query_reachable=False,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(
            qualify_relation(ONTOLOGY_FAMILY, "broader_than"),
            qualify_relation(ONTOLOGY_FAMILY, "narrower_than"),
        ),
        composition_policy=NO_COMPOSITION,
        retirement_version_policy=_ONTOLOGY_VERSION_POLICY,
    ),
    _entry(
        family=ONTOLOGY_FAMILY,
        stored_name="prerequisite_for",
        human_definition=(
            "The source concept is a prerequisite for applying or understanding the target."
        ),
        source_domain="ontology_term_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name="has_prerequisite",
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=HOMOGENEOUS_PATH_ONLY,
        retirement_version_policy=_ONTOLOGY_VERSION_POLICY,
    ),
    _entry(
        family=ONTOLOGY_FAMILY,
        stored_name="conflicts_with",
        human_definition="The two concepts are mutually incompatible in the asserted context.",
        source_domain="ontology_term_version",
        target_domain="ontology_term_version",
        canonical_direction="symmetric",
        inverse_view_name="conflicts_with",
        symmetric=True,
        logical_transitive=False,
        query_reachable=False,
        self_link_policy=SELF_LINK_FORBIDDEN,
        same_release_policy=SAME_RELEASE_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=NO_COMPOSITION,
        retirement_version_policy=_ONTOLOGY_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_ONTOLOGY_MAPPING_FAMILY,
        stored_name="solves",
        human_definition="The source object addresses the target problem concept.",
        source_domain="object_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name=None,
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_NOT_APPLICABLE,
        same_release_policy=SAME_RELEASE_TARGET_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=ONTOLOGY_EXPANSION_PATH_ONLY,
        retirement_version_policy=_MAPPING_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_ONTOLOGY_MAPPING_FAMILY,
        stored_name="uses_mechanism",
        human_definition="The source object operates through the target mechanism concept.",
        source_domain="object_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name=None,
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_NOT_APPLICABLE,
        same_release_policy=SAME_RELEASE_TARGET_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=ONTOLOGY_EXPANSION_PATH_ONLY,
        retirement_version_policy=_MAPPING_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_ONTOLOGY_MAPPING_FAMILY,
        stored_name="applies_in",
        human_definition="The source object is applicable in the target context concept.",
        source_domain="object_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name=None,
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_NOT_APPLICABLE,
        same_release_policy=SAME_RELEASE_TARGET_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=ONTOLOGY_EXPANSION_PATH_ONLY,
        retirement_version_policy=_MAPPING_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_ONTOLOGY_MAPPING_FAMILY,
        stored_name="produces",
        human_definition="The source object tends to produce the target outcome concept.",
        source_domain="object_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name=None,
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_NOT_APPLICABLE,
        same_release_policy=SAME_RELEASE_TARGET_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=ONTOLOGY_EXPANSION_PATH_ONLY,
        retirement_version_policy=_MAPPING_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_ONTOLOGY_MAPPING_FAMILY,
        stored_name="requires",
        human_definition=(
            "The source object requires the target constraint or prerequisite concept."
        ),
        source_domain="object_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name=None,
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_NOT_APPLICABLE,
        same_release_policy=SAME_RELEASE_TARGET_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=ONTOLOGY_EXPANSION_PATH_ONLY,
        retirement_version_policy=_MAPPING_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_ONTOLOGY_MAPPING_FAMILY,
        stored_name="fails_in",
        human_definition="The source object fails in the target context or constraint concept.",
        source_domain="object_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name=None,
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_NOT_APPLICABLE,
        same_release_policy=SAME_RELEASE_TARGET_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=ONTOLOGY_EXPANSION_PATH_ONLY,
        retirement_version_policy=_MAPPING_VERSION_POLICY,
    ),
    _entry(
        family=OBJECT_ONTOLOGY_MAPPING_FAMILY,
        stored_name="about",
        human_definition="The source object is primarily about the target concept.",
        source_domain="object_version",
        target_domain="ontology_term_version",
        canonical_direction="source_to_target",
        inverse_view_name=None,
        symmetric=False,
        logical_transitive=False,
        query_reachable=True,
        self_link_policy=SELF_LINK_NOT_APPLICABLE,
        same_release_policy=SAME_RELEASE_TARGET_REQUIRED,
        evidence_required=False,
        allowed_claim_types=_ALL_CLAIM_TYPES,
        conflicts=(),
        composition_policy=ONTOLOGY_EXPANSION_PATH_ONLY,
        retirement_version_policy=_MAPPING_VERSION_POLICY,
    ),
)


def _build_registry(
    entries: Iterable[RelationSemantics],
) -> Mapping[str, RelationSemantics]:
    registry: dict[str, RelationSemantics] = {}
    for entry in entries:
        key = entry.qualified_name
        if key in registry:
            raise RuntimeError(f"duplicate relation registry key: {key}")
        registry[key] = entry
    return MappingProxyType(dict(sorted(registry.items())))


RELATION_REGISTRY: Final[Mapping[str, RelationSemantics]] = _build_registry(_ENTRIES)


def relation_names(family: str) -> frozenset[str]:
    """Return all stored relation names belonging to ``family``."""

    if family not in RELATION_FAMILIES:
        raise KeyError(f"unknown relation family: {family}")
    return frozenset(
        entry.stored_name
        for entry in RELATION_REGISTRY.values()
        if entry.family == family
    )


OBJECT_RELATIONSHIP_TYPES: Final[frozenset[str]] = relation_names(OBJECT_FAMILY)
ONTOLOGY_RELATIONSHIP_TYPES: Final[frozenset[str]] = relation_names(ONTOLOGY_FAMILY)
ONTOLOGY_HIERARCHY_TYPES: Final[frozenset[str]] = frozenset(
    entry.stored_name
    for entry in RELATION_REGISTRY.values()
    if entry.family == ONTOLOGY_FAMILY and entry.logical_transitive
)
OBJECT_MAPPING_TYPES: Final[frozenset[str]] = relation_names(
    OBJECT_ONTOLOGY_MAPPING_FAMILY
)


def get_relation(family: str, stored_name: str) -> RelationSemantics:
    """Resolve one relation or fail closed for an unregistered name."""

    key = qualify_relation(family, stored_name)
    try:
        return RELATION_REGISTRY[key]
    except KeyError as exc:
        raise KeyError(f"unregistered relation: {key}") from exc


def normalize_relation_endpoints(
    family: str,
    stored_name: str,
    source_id: str,
    target_id: str,
) -> tuple[str, str]:
    """Return the one deterministic stored endpoint order for a relation."""

    relation = get_relation(family, stored_name)
    if relation.symmetric and target_id < source_id:
        return target_id, source_id
    return source_id, target_id


def predicates_conflict(
    first_family: str,
    first_name: str,
    second_family: str,
    second_name: str,
) -> bool:
    """Return whether predicates conflict on the same canonical endpoint pair.

    Registry conflicts describe parallel assertions about one endpoint pair.
    They do not make two consecutive edges in a traversal incompatible.
    """

    first = get_relation(first_family, first_name)
    second = get_relation(second_family, second_name)
    return (
        second.qualified_name in first.conflicts
        or first.qualified_name in second.conflicts
    )


def validate_stored_relation_assertion(
    family: str,
    stored_name: str,
    *,
    source_domain: str,
    target_domain: str,
    source_id: str,
    target_id: str,
    direction: str = "forward",
    source_release_id: str | None = None,
    target_release_id: str | None = None,
    source_retired: bool = False,
    target_retired: bool = False,
    evidence_anchor_ids: Iterable[str] = (),
) -> tuple[RelationAssertionViolation, ...]:
    """Execute the registry's write-time policy for one relation assertion."""

    relation = get_relation(family, stored_name)
    violations: list[RelationAssertionViolation] = []
    if direction not in {"forward", "reverse"} or (
        direction == "reverse" and not relation.symmetric
    ):
        violations.append(
            RelationAssertionViolation(
                "RELATION_DIRECTION_INVALID",
                "direction",
                "Stored direction must be canonical unless the relation is symmetric.",
            )
        )
    if (
        source_domain != relation.source_domain
        or target_domain != relation.target_domain
    ):
        violations.append(
            RelationAssertionViolation(
                "RELATION_ENDPOINT_DOMAIN_INVALID",
                "endpoints",
                "Endpoint domains do not match the relation registry.",
            )
        )
    if (
        relation.self_link_policy == SELF_LINK_FORBIDDEN
        and source_domain == target_domain
        and source_id == target_id
    ):
        violations.append(
            RelationAssertionViolation(
                "RELATION_SELF_LINK_FORBIDDEN",
                "target_id",
                "This relation cannot link an entity to itself.",
            )
        )
    if relation.same_release_policy == SAME_RELEASE_REQUIRED and (
        not source_release_id
        or not target_release_id
        or source_release_id != target_release_id
    ):
        violations.append(
            RelationAssertionViolation(
                "RELATION_RELEASE_INVALID",
                "release_id",
                "Ontology endpoints must belong to the same identified release.",
            )
        )
    if relation.same_release_policy == SAME_RELEASE_TARGET_REQUIRED and (
        not target_release_id
    ):
        violations.append(
            RelationAssertionViolation(
                "RELATION_RELEASE_INVALID",
                "target_release_id",
                "The ontology target must belong to an identified release.",
            )
        )
    if source_retired or target_retired:
        violations.append(
            RelationAssertionViolation(
                "RELATION_RETIRED_ENDPOINT",
                "endpoints",
                "Retired endpoint versions are excluded from canonical writes.",
            )
        )
    if relation.evidence_required and not any(
        isinstance(anchor_id, str) and anchor_id.strip()
        for anchor_id in evidence_anchor_ids
    ):
        violations.append(
            RelationAssertionViolation(
                "RELATION_EVIDENCE_REQUIRED",
                "evidence_anchor_ids",
                "This relation requires at least one evidence anchor.",
            )
        )
    return tuple(violations)


def _pair_outcome(
    left: RelationSemantics,
    right: RelationSemantics,
) -> RelationPairOutcome:
    left_key = left.qualified_name
    right_key = right.qualified_name

    if left.target_domain != right.source_domain:
        return RelationPairOutcome(
            outcome=PAIR_UNSUPPORTED,
            rule_id=None,
            derived_relation=None,
            issue_code=None,
            reason=(
                "The target domain of the first relation does not match the "
                "source domain of the second."
            ),
        )

    if left_key == right_key and left.logical_transitive:
        return RelationPairOutcome(
            outcome=PAIR_DERIVE,
            rule_id=f"{left.family}.{left.stored_name}.transitivity",
            derived_relation=left_key,
            issue_code=None,
            reason="A homogeneous logically transitive chain permits an attributable derived view.",
        )

    if (
        left_key == right_key
        and left.query_reachable
        and left.composition_policy == HOMOGENEOUS_PATH_ONLY
    ):
        return RelationPairOutcome(
            outcome=PAIR_PATH_ONLY,
            rule_id=f"{left.family}.{left.stored_name}.reachability",
            derived_relation=None,
            issue_code=None,
            reason="The homogeneous chain may be returned as a path but not as a new direct fact.",
        )

    if (
        left.family == OBJECT_ONTOLOGY_MAPPING_FAMILY
        and left.composition_policy == ONTOLOGY_EXPANSION_PATH_ONLY
        and right.family == ONTOLOGY_FAMILY
        and right.query_reachable
    ):
        return RelationPairOutcome(
            outcome=PAIR_PATH_ONLY,
            rule_id=(
                f"{left.family}.{left.stored_name}."
                f"{right.stored_name}.bounded_expansion"
            ),
            derived_relation=None,
            issue_code=None,
            reason=(
                "A mapping may retain its direct edge while a bounded ontology "
                "path expands its target."
            ),
        )

    return RelationPairOutcome(
        outcome=PAIR_UNSUPPORTED,
        rule_id=None,
        derived_relation=None,
        issue_code=None,
        reason="No registered logical composition or path policy authorizes this ordered pair.",
    )


def _build_pair_matrix() -> Mapping[tuple[str, str], RelationPairOutcome]:
    matrix: dict[tuple[str, str], RelationPairOutcome] = {}
    keys = tuple(RELATION_REGISTRY)
    for left_key in keys:
        for right_key in keys:
            matrix[(left_key, right_key)] = _pair_outcome(
                RELATION_REGISTRY[left_key],
                RELATION_REGISTRY[right_key],
            )
    expected = len(keys) ** 2
    if len(matrix) != expected:
        raise RuntimeError(
            f"ordered relation-pair matrix is incomplete: {len(matrix)} != {expected}"
        )
    return MappingProxyType(matrix)


ORDERED_RELATION_PAIR_MATRIX: Final[
    Mapping[tuple[str, str], RelationPairOutcome]
] = _build_pair_matrix()


def get_pair_outcome(
    first_family: str,
    first_name: str,
    second_family: str,
    second_name: str,
) -> RelationPairOutcome:
    """Resolve one ordered relation-pair outcome without heuristic fallback."""

    first = qualify_relation(first_family, first_name)
    second = qualify_relation(second_family, second_name)
    try:
        return ORDERED_RELATION_PAIR_MATRIX[(first, second)]
    except KeyError as exc:
        missing = first if first not in RELATION_REGISTRY else second
        raise KeyError(f"unregistered relation: {missing}") from exc


def _validate_registry() -> None:
    allowed_composition_policies = {
        NO_COMPOSITION,
        HOMOGENEOUS_DERIVATION,
        HOMOGENEOUS_PATH_ONLY,
        ONTOLOGY_EXPANSION_PATH_ONLY,
    }
    for key, entry in RELATION_REGISTRY.items():
        if entry.family not in RELATION_FAMILIES:
            raise RuntimeError(f"{key} has an unknown family")
        if not entry.human_definition.strip():
            raise RuntimeError(f"{key} has no human definition")
        if not entry.source_domain or not entry.target_domain:
            raise RuntimeError(f"{key} has incomplete endpoint domains")
        if entry.allowed_claim_types != _ALL_CLAIM_TYPES:
            raise RuntimeError(f"{key} has drifted claim types")
        if entry.composition_policy not in allowed_composition_policies:
            raise RuntimeError(f"{key} has an unknown composition policy")
        if entry.logical_transitive and entry.composition_policy != HOMOGENEOUS_DERIVATION:
            raise RuntimeError(f"{key} is transitive without a derivation policy")
        if entry.symmetric:
            if entry.canonical_direction != "symmetric":
                raise RuntimeError(f"{key} is symmetric but direction is not")
            if entry.inverse_view_name != entry.stored_name:
                raise RuntimeError(f"{key} has an invalid symmetric inverse view")
        for conflict in entry.conflicts:
            if conflict not in RELATION_REGISTRY:
                raise RuntimeError(f"{key} references unknown conflict {conflict}")
            if key not in RELATION_REGISTRY[conflict].conflicts:
                raise RuntimeError(f"{key} conflict with {conflict} is not reciprocal")

    for outcome in ORDERED_RELATION_PAIR_MATRIX.values():
        if outcome.outcome not in PAIR_OUTCOMES:
            raise RuntimeError(f"unknown ordered-pair outcome: {outcome.outcome}")
        if outcome.outcome == PAIR_DERIVE:
            if not outcome.rule_id or not outcome.derived_relation:
                raise RuntimeError("derive pair lacks rule or derived relation")
        elif outcome.derived_relation is not None:
            raise RuntimeError("non-derive pair unexpectedly names a derived relation")
        if outcome.outcome == PAIR_INCOMPATIBLE and not outcome.issue_code:
            raise RuntimeError("incompatible pair lacks a stable issue code")


_validate_registry()


__all__ = [
    "HOMOGENEOUS_DERIVATION",
    "HOMOGENEOUS_PATH_ONLY",
    "NO_COMPOSITION",
    "OBJECT_FAMILY",
    "OBJECT_MAPPING_TYPES",
    "OBJECT_ONTOLOGY_MAPPING_FAMILY",
    "OBJECT_RELATIONSHIP_TYPES",
    "ONTOLOGY_EXPANSION_PATH_ONLY",
    "ONTOLOGY_FAMILY",
    "ONTOLOGY_HIERARCHY_TYPES",
    "ONTOLOGY_RELATIONSHIP_TYPES",
    "ORDERED_RELATION_PAIR_MATRIX",
    "PAIR_DERIVE",
    "PAIR_INCOMPATIBLE",
    "PAIR_OUTCOMES",
    "PAIR_PATH_ONLY",
    "PAIR_UNSUPPORTED",
    "RELATION_FAMILIES",
    "RELATION_REGISTRY",
    "RELATION_REGISTRY_VERSION",
    "RelationAssertionViolation",
    "RelationPairOutcome",
    "RelationSemantics",
    "get_pair_outcome",
    "get_relation",
    "normalize_relation_endpoints",
    "predicates_conflict",
    "qualify_relation",
    "relation_names",
    "validate_stored_relation_assertion",
]
