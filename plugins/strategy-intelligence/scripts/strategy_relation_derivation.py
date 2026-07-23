"""Pure, bounded read-time relationship derivation for Strategy Intelligence.

The module accepts an already-read, version-pinned edge snapshot.  It never
opens a database and never mutates canonical state.  All semantic decisions
come from ``strategy_relation_semantics``.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, MutableSet, Sequence

from strategy_relation_semantics import (
    OBJECT_ONTOLOGY_MAPPING_FAMILY,
    ONTOLOGY_FAMILY,
    ORDERED_RELATION_PAIR_MATRIX,
    PAIR_DERIVE,
    PAIR_INCOMPATIBLE,
    PAIR_PATH_ONLY,
    RELATION_REGISTRY,
    RELATION_REGISTRY_VERSION,
    RelationSemantics,
    qualify_relation,
    validate_stored_relation_assertion,
)
from strategy_validation import ValidationReport


DERIVATION_CONTRACT_VERSION = "5.0"
DEFAULT_MAX_HOPS = 4
DEFAULT_MAX_NODES = 500
DEFAULT_MAX_NEIGHBORS = 50
DEFAULT_MAX_PATHS = 250
_DIRECTIONS = frozenset({"forward", "reverse"})
_RESULT_ORDER = {"direct": 0, "derived": 1, "path_only": 2}
_PUBLIC_VIEW_RELATIONS = frozenset(RELATION_REGISTRY) | frozenset(
    qualify_relation(entry.family, entry.inverse_view_name)
    for entry in RELATION_REGISTRY.values()
    if entry.inverse_view_name
)


@dataclass(frozen=True)
class _Edge:
    relationship_id: str
    relation: RelationSemantics
    source_id: str
    target_id: str
    source_domain: str
    target_domain: str
    source_release_id: str | None
    target_release_id: str | None
    source_retired: bool
    target_retired: bool
    retired: bool
    evidence_ids: tuple[str, ...]
    system_source_ids: tuple[str, ...]
    confidence: float


@dataclass(frozen=True)
class _ViewEdge:
    relationship_id: str
    qualified_relation: str
    semantic_relation: str
    relation_name: str
    source_id: str
    target_id: str
    confidence: float
    evidence_ids: tuple[str, ...]
    system_source_ids: tuple[str, ...]
    view_kind: str
    rule_id: str


def _add_issue(
    report: ValidationReport,
    seen: MutableSet[str],
    code: str,
    message: str,
    *,
    severity: str = "error",
    entity_kind: str = "relation_derivation",
    entity_id: str = "",
    path: str = "",
    value: Any = None,
    rule_id: str = "",
    evidence_anchor_ids: Sequence[str] = (),
) -> None:
    item = {
        "code": code,
        "severity": severity,
        "entity_kind": entity_kind,
        "entity_id": entity_id,
        "path": path,
        "value": value,
        "rule_id": rule_id,
        "message": message,
        "evidence_anchor_ids": sorted(set(evidence_anchor_ids)),
    }
    fingerprint = json.dumps(
        item,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    if fingerprint in seen:
        return
    seen.add(fingerprint)
    report.add(
        code,
        severity=severity,
        entity_kind=entity_kind,
        entity_id=entity_id,
        path=path,
        value=value,
        rule_id=rule_id,
        message=message,
        evidence_anchor_ids=evidence_anchor_ids,
    )


def _nonempty(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _string_tuple(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str) or not isinstance(value, Iterable):
        raise ValueError(f"{field} must be an array of non-empty strings")
    result = []
    for item in value:
        result.append(_nonempty(item, field))
    return tuple(sorted(set(result)))


def _edge_from_mapping(
    value: Mapping[str, Any],
    report: ValidationReport,
    seen_issues: MutableSet[str],
    *,
    include_retired: bool,
    release_id: str | None,
    version_allowlist: frozenset[str] | None,
) -> _Edge | None:
    relationship_id = str(value.get("relationship_id") or "").strip()
    try:
        relationship_id = _nonempty(relationship_id, "relationship_id")
        family = _nonempty(value.get("family"), "family")
        stored_name = _nonempty(value.get("stored_name"), "stored_name")
        relation = RELATION_REGISTRY[qualify_relation(family, stored_name)]
        source_id = _nonempty(value.get("source_id"), "source_id")
        target_id = _nonempty(value.get("target_id"), "target_id")
        source_domain = _nonempty(value.get("source_domain"), "source_domain")
        target_domain = _nonempty(value.get("target_domain"), "target_domain")
        source_release_id = str(value.get("source_release_id") or "").strip() or None
        target_release_id = str(value.get("target_release_id") or "").strip() or None
        shared_release_id = str(value.get("release_id") or "").strip() or None
        if shared_release_id:
            source_release_id = source_release_id or shared_release_id
            target_release_id = target_release_id or shared_release_id
        evidence_ids = _string_tuple(
            value.get("evidence_ids", value.get("evidence_anchor_ids")),
            "evidence_ids",
        )
        system_source_ids = _string_tuple(
            value.get("system_derived_source_ids"),
            "system_derived_source_ids",
        )
        confidence_value = value.get("confidence")
        if isinstance(confidence_value, bool) or not isinstance(
            confidence_value, (int, float)
        ):
            raise ValueError("confidence must be a number between 0 and 1")
        confidence = float(confidence_value)
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence must be a number between 0 and 1")
    except (KeyError, ValueError) as error:
        _add_issue(
            report,
            seen_issues,
            "CONTRACT_VALUE_INVALID",
            str(error),
            entity_kind="relationship",
            entity_id=relationship_id,
            path="edge_snapshot",
            value=dict(value),
            rule_id="relation.derivation.edge",
        )
        return None

    source_retired = bool(value.get("source_retired", False))
    target_retired = bool(value.get("target_retired", False))
    retired = bool(value.get("retired", False) or value.get("retired_at"))
    if retired or source_retired or target_retired:
        if not include_retired:
            _add_issue(
                report,
                seen_issues,
                "RELATION_RETIRED_ENDPOINT",
                "The edge or one of its pinned endpoint versions is retired.",
                severity="warning",
                entity_kind="relationship",
                entity_id=relationship_id,
                path="endpoints",
                rule_id="relation.derivation.retirement",
                evidence_anchor_ids=evidence_ids,
            )
            return None

    if version_allowlist is not None and (
        source_id not in version_allowlist or target_id not in version_allowlist
    ):
        _add_issue(
            report,
            seen_issues,
            "CONTRACT_VALUE_INVALID",
            "An endpoint is outside the requested version allowlist.",
            severity="warning",
            entity_kind="relationship",
            entity_id=relationship_id,
            path="version_allowlist",
            value={"source_id": source_id, "target_id": target_id},
            rule_id="relation.derivation.version_boundary",
            evidence_anchor_ids=evidence_ids,
        )
        return None

    if release_id:
        endpoint_releases = (
            (source_release_id, target_release_id)
            if family == ONTOLOGY_FAMILY
            else (target_release_id,)
            if family == OBJECT_ONTOLOGY_MAPPING_FAMILY
            else ()
        )
        if any(candidate != release_id for candidate in endpoint_releases):
            _add_issue(
                report,
                seen_issues,
                "RELATION_RELEASE_INVALID",
                "The edge crosses the requested ontology release boundary.",
                severity="warning",
                entity_kind="relationship",
                entity_id=relationship_id,
                path="release_id",
                value={
                    "requested": release_id,
                    "source": source_release_id,
                    "target": target_release_id,
                },
                rule_id="relation.derivation.release_boundary",
                evidence_anchor_ids=evidence_ids,
            )
            return None

    violations = validate_stored_relation_assertion(
        family,
        stored_name,
        source_domain=source_domain,
        target_domain=target_domain,
        source_id=source_id,
        target_id=target_id,
        source_release_id=source_release_id,
        target_release_id=target_release_id,
        source_retired=False,
        target_retired=False,
        evidence_anchor_ids=evidence_ids,
    )
    if violations:
        for violation in violations:
            _add_issue(
                report,
                seen_issues,
                violation.code,
                violation.reason,
                entity_kind="relationship",
                entity_id=relationship_id,
                path=violation.field,
                value=stored_name,
                rule_id=f"{family}.{stored_name}.read",
                evidence_anchor_ids=evidence_ids,
            )
        return None
    if not evidence_ids and not system_source_ids:
        _add_issue(
            report,
            seen_issues,
            "RELATION_EVIDENCE_INVALID",
            (
                "A derivation-supporting edge must resolve to canonical evidence "
                "or an explicitly permitted system-derived source."
            ),
            entity_kind="relationship",
            entity_id=relationship_id,
            path="support",
            value={
                "evidence_ids": evidence_ids,
                "system_derived_source_ids": system_source_ids,
            },
            rule_id="relation.derivation.support",
        )
        return None
    return _Edge(
        relationship_id=relationship_id,
        relation=relation,
        source_id=source_id,
        target_id=target_id,
        source_domain=source_domain,
        target_domain=target_domain,
        source_release_id=source_release_id,
        target_release_id=target_release_id,
        source_retired=source_retired,
        target_retired=target_retired,
        retired=retired,
        evidence_ids=evidence_ids,
        system_source_ids=system_source_ids,
        confidence=confidence,
    )


def _result(
    *,
    result_kind: str,
    derivation_kind: str,
    relation_family: str | None,
    relation_name: str | None,
    source_id: str,
    target_id: str,
    rule_id: str,
    supporting_edges: Sequence[_ViewEdge],
    path_node_ids: Sequence[str],
    composition_rule_ids: Sequence[str] = (),
) -> dict[str, Any]:
    confidence = min(edge.confidence for edge in supporting_edges)
    evidence_ids = sorted(
        {
            evidence_id
            for edge in supporting_edges
            for evidence_id in edge.evidence_ids
        }
    )
    system_source_ids = sorted(
        {
            source_id
            for edge in supporting_edges
            for source_id in edge.system_source_ids
        }
    )
    system_derived = result_kind != "direct"
    return {
        "result_kind": result_kind,
        "derivation_kind": derivation_kind,
        "relation_family": relation_family,
        "relation": relation_name,
        "derived_relation": relation_name if system_derived else None,
        "source_id": source_id,
        "target_id": target_id,
        "rule_id": rule_id,
        "composition_rule_ids": list(dict.fromkeys(composition_rule_ids)),
        "supporting_relationship_ids": [
            edge.relationship_id for edge in supporting_edges
        ],
        "supporting_evidence_ids": evidence_ids,
        "supporting_system_derived_source_ids": system_source_ids,
        "path_node_ids": list(path_node_ids),
        "path_relationship_ids": [
            edge.relationship_id for edge in supporting_edges
        ],
        "path_length": len(supporting_edges),
        "claim_status": "system-derived" if system_derived else "direct-sourced",
        "system_derived": system_derived,
        "confidence_policy": "minimum_supporting_edge",
        "confidence": confidence,
    }


def _view_edges(
    edges: Sequence[_Edge],
    *,
    directions: frozenset[str],
    relation_allowlist: frozenset[str] | None,
    source_ids: frozenset[str] | None,
) -> tuple[list[dict[str, Any]], list[_ViewEdge]]:
    results: list[dict[str, Any]] = []
    traversal: list[_ViewEdge] = []
    for edge in edges:
        qualified = edge.relation.qualified_name
        if "forward" in directions and (
            relation_allowlist is None or qualified in relation_allowlist
        ):
            view = _ViewEdge(
                edge.relationship_id,
                qualified,
                qualified,
                edge.relation.stored_name,
                edge.source_id,
                edge.target_id,
                edge.confidence,
                edge.evidence_ids,
                edge.system_source_ids,
                "direct",
                "canonical.direct",
            )
            if source_ids is None or edge.source_id in source_ids:
                results.append(
                    _result(
                        result_kind="direct",
                        derivation_kind="direct",
                        relation_family=edge.relation.family,
                        relation_name=edge.relation.stored_name,
                        source_id=edge.source_id,
                        target_id=edge.target_id,
                        rule_id=view.rule_id,
                        supporting_edges=(view,),
                        path_node_ids=(edge.source_id, edge.target_id),
                    )
                )
            traversal.append(view)

        inverse_name = edge.relation.inverse_view_name
        inverse_qualified = (
            qualify_relation(edge.relation.family, inverse_name)
            if inverse_name
            else None
        )
        if (
            "reverse" in directions
            and inverse_name
            and (
                relation_allowlist is None
                or inverse_qualified in relation_allowlist
            )
        ):
            view_kind = "symmetric" if edge.relation.symmetric else "inverse"
            view = _ViewEdge(
                edge.relationship_id,
                inverse_qualified,
                (
                    inverse_qualified
                    if inverse_qualified in RELATION_REGISTRY
                    else qualified
                ),
                inverse_name,
                edge.target_id,
                edge.source_id,
                edge.confidence,
                edge.evidence_ids,
                edge.system_source_ids,
                view_kind,
                f"{qualified}.{view_kind}",
            )
            if source_ids is None or edge.target_id in source_ids:
                results.append(
                    _result(
                        result_kind="derived",
                        derivation_kind=view_kind,
                        relation_family=edge.relation.family,
                        relation_name=inverse_name,
                        source_id=edge.target_id,
                        target_id=edge.source_id,
                        rule_id=view.rule_id,
                        supporting_edges=(view,),
                        path_node_ids=(edge.target_id, edge.source_id),
                    )
                )
            traversal.append(view)
    return results, traversal


def _diagnose_adjacent_pairs(
    view_edges: Sequence[_ViewEdge],
    *,
    report: ValidationReport,
    seen_issues: MutableSet[str],
) -> None:
    """Report unsupported adjacent semantics without making them traversable."""

    adjacency: dict[str, list[_ViewEdge]] = {}
    for edge in view_edges:
        if edge.semantic_relation in RELATION_REGISTRY:
            adjacency.setdefault(edge.source_id, []).append(edge)
    for node_id in adjacency:
        adjacency[node_id].sort(
            key=lambda edge: (
                edge.semantic_relation,
                edge.qualified_relation,
                edge.target_id,
                edge.relationship_id,
            )
        )
    for left in sorted(
        (
            edge
            for edge in view_edges
            if (
                edge.semantic_relation in RELATION_REGISTRY
                and RELATION_REGISTRY[edge.semantic_relation].query_reachable
            )
        ),
        key=lambda edge: (
            edge.source_id,
            edge.target_id,
            edge.qualified_relation,
            edge.relationship_id,
        ),
    ):
        for right in adjacency.get(left.target_id, ()):
            pair = ORDERED_RELATION_PAIR_MATRIX[
                (left.semantic_relation, right.semantic_relation)
            ]
            if pair.outcome not in {PAIR_DERIVE, PAIR_PATH_ONLY}:
                _add_issue(
                    report,
                    seen_issues,
                    (
                        pair.issue_code
                        if pair.outcome == PAIR_INCOMPATIBLE
                        else "RELATION_TYPE_UNSUPPORTED"
                    )
                    or "RELATION_PAIR_INCOMPATIBLE",
                    pair.reason,
                    severity=(
                        "error" if pair.outcome == PAIR_INCOMPATIBLE else "info"
                    ),
                    entity_kind="relation_pair",
                    entity_id=f"{left.relationship_id}:{right.relationship_id}",
                    path="ordered_pair",
                    value=[
                        left.qualified_relation,
                        right.qualified_relation,
                    ],
                    rule_id=pair.rule_id or "relation.pair.unsupported",
                    evidence_anchor_ids=(
                        *left.evidence_ids,
                        *right.evidence_ids,
                    ),
                )


def _path_results(
    traversal_edges: Sequence[_ViewEdge],
    *,
    source_ids: frozenset[str] | None,
    max_hops: int,
    max_nodes: int,
    max_neighbors: int,
    max_paths: int,
    report: ValidationReport,
    seen_issues: MutableSet[str],
) -> list[dict[str, Any]]:
    adjacency: dict[str, list[_ViewEdge]] = {}
    for edge in traversal_edges:
        adjacency.setdefault(edge.source_id, []).append(edge)
    for node_id in adjacency:
        adjacency[node_id].sort(
            key=lambda edge: (
                edge.semantic_relation,
                edge.qualified_relation,
                edge.target_id,
                edge.relationship_id,
                edge.view_kind,
            )
        )

    roots = sorted(source_ids if source_ids is not None else adjacency)
    if len(roots) > max_nodes:
        _add_issue(
            report,
            seen_issues,
            "CHECK_SKIPPED_PREREQUISITE",
            "Root nodes exceeded max_nodes and were deterministically truncated.",
            severity="warning",
            path="max_nodes",
            value={"limit": max_nodes, "observed": len(roots)},
            rule_id="relation.derivation.node_cap",
        )
        roots = roots[:max_nodes]
    discovered = set(roots)
    path_results: list[dict[str, Any]] = []
    path_limit_hit = False

    for root in roots:
        queue: deque[
            tuple[tuple[str, ...], tuple[_ViewEdge, ...], tuple[str, ...]]
        ] = deque([((root,), (), ())])
        while queue and not path_limit_hit:
            nodes, path_edges, pair_rule_ids = queue.popleft()
            if len(path_edges) >= max_hops:
                continue
            neighbors = adjacency.get(nodes[-1], [])
            if len(neighbors) > max_neighbors:
                _add_issue(
                    report,
                    seen_issues,
                    "CHECK_SKIPPED_PREREQUISITE",
                    "A node's outgoing relations were deterministically truncated.",
                    severity="warning",
                    entity_kind="relation_path",
                    entity_id=nodes[-1],
                    path="max_neighbors",
                    value={"limit": max_neighbors, "observed": len(neighbors)},
                    rule_id="relation.derivation.neighbor_cap",
                )
                neighbors = neighbors[:max_neighbors]
            for neighbor in neighbors:
                if neighbor.target_id in nodes:
                    _add_issue(
                        report,
                        seen_issues,
                        "RELATION_HIERARCHY_CYCLE",
                        "A repeated node was skipped to prevent cyclic traversal.",
                        severity="warning",
                        entity_kind="relation_path",
                        entity_id=root,
                        path="path_node_ids",
                        value=list((*nodes, neighbor.target_id)),
                        rule_id="relation.derivation.visited",
                    )
                    continue
                if neighbor.target_id not in discovered:
                    if len(discovered) >= max_nodes:
                        _add_issue(
                            report,
                            seen_issues,
                            "CHECK_SKIPPED_PREREQUISITE",
                            "Traversal stopped discovering nodes at max_nodes.",
                            severity="warning",
                            entity_kind="relation_path",
                            entity_id=root,
                            path="max_nodes",
                            value={
                                "limit": max_nodes,
                                "candidate_path": list(
                                    (*nodes, neighbor.target_id)
                                ),
                            },
                            rule_id="relation.derivation.node_cap",
                        )
                        continue
                    discovered.add(neighbor.target_id)

                next_edges = (*path_edges, neighbor)
                next_nodes = (*nodes, neighbor.target_id)
                next_rule_ids = pair_rule_ids
                if path_edges:
                    pair = ORDERED_RELATION_PAIR_MATRIX[
                        (
                            path_edges[-1].semantic_relation,
                            neighbor.semantic_relation,
                        )
                    ]
                    if pair.outcome in {PAIR_INCOMPATIBLE}:
                        _add_issue(
                            report,
                            seen_issues,
                            pair.issue_code or "RELATION_PAIR_INCOMPATIBLE",
                            pair.reason,
                            entity_kind="relation_pair",
                            path="ordered_pair",
                            value=[
                                path_edges[-1].qualified_relation,
                                neighbor.qualified_relation,
                            ],
                            rule_id=pair.rule_id or "",
                        )
                        continue
                    if pair.outcome not in {PAIR_DERIVE, PAIR_PATH_ONLY}:
                        _add_issue(
                            report,
                            seen_issues,
                            "RELATION_TYPE_UNSUPPORTED",
                            pair.reason,
                            severity="info",
                            entity_kind="relation_pair",
                            path="ordered_pair",
                            value=[
                                path_edges[-1].qualified_relation,
                                neighbor.qualified_relation,
                            ],
                            rule_id="relation.pair.unsupported",
                        )
                        continue
                    assert pair.rule_id is not None
                    next_rule_ids = (*pair_rule_ids, pair.rule_id)

                    outcomes = [
                        ORDERED_RELATION_PAIR_MATRIX[
                            (
                                next_edges[index].semantic_relation,
                                next_edges[index + 1].semantic_relation,
                            )
                        ]
                        for index in range(len(next_edges) - 1)
                    ]
                    is_derived = all(item.outcome == PAIR_DERIVE for item in outcomes)
                    derived_relations = {
                        item.derived_relation
                        for item in outcomes
                        if item.derived_relation is not None
                    }
                    qualified_relation = (
                        next(iter(derived_relations))
                        if is_derived and len(derived_relations) == 1
                        else None
                    )
                    family, relation_name = (
                        qualified_relation.split(".", 1)
                        if qualified_relation
                        else (None, None)
                    )
                    rule_id = next(
                        (
                            item.rule_id
                            for item in outcomes
                            if item.outcome == PAIR_PATH_ONLY
                        ),
                        outcomes[0].rule_id,
                    )
                    assert rule_id is not None
                    if len(path_results) >= max_paths:
                        _add_issue(
                            report,
                            seen_issues,
                            "CHECK_SKIPPED_PREREQUISITE",
                            "Traversal stopped after emitting max_paths paths.",
                            severity="warning",
                            path="max_paths",
                            value={"limit": max_paths},
                            rule_id="relation.derivation.path_cap",
                        )
                        path_limit_hit = True
                        break
                    path_results.append(
                        _result(
                            result_kind="derived" if is_derived else "path_only",
                            derivation_kind=(
                                "hierarchy_path"
                                if is_derived and family == ONTOLOGY_FAMILY
                                else "reachability"
                            ),
                            relation_family=family,
                            relation_name=relation_name,
                            source_id=root,
                            target_id=neighbor.target_id,
                            rule_id=rule_id,
                            supporting_edges=next_edges,
                            path_node_ids=next_nodes,
                            composition_rule_ids=next_rule_ids,
                        )
                    )
                queue.append((next_nodes, next_edges, next_rule_ids))
        if path_limit_hit:
            break
    return path_results


def _result_sort_key(result: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        _RESULT_ORDER[result["result_kind"]],
        result["source_id"],
        result["target_id"],
        result.get("relation_family") or "",
        result.get("relation") or "",
        result["path_length"],
        tuple(result["path_relationship_ids"]),
        result["rule_id"],
    )


def derive_relation_views(
    edge_snapshot: Sequence[Mapping[str, Any]],
    *,
    source_ids: Iterable[str] | None = None,
    relation_allowlist: Iterable[str] | None = None,
    directions: Iterable[str] = ("forward", "reverse"),
    release_id: str | None = None,
    version_allowlist: Iterable[str] | None = None,
    include_retired: bool = False,
    max_hops: int = DEFAULT_MAX_HOPS,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_neighbors: int = DEFAULT_MAX_NEIGHBORS,
    max_paths: int = DEFAULT_MAX_PATHS,
) -> dict[str, Any]:
    """Return deterministic direct, derived, and path-only relation views."""

    report = ValidationReport()
    seen_issues: set[str] = set()
    try:
        if isinstance(edge_snapshot, (str, bytes)) or not isinstance(
            edge_snapshot, Sequence
        ):
            raise ValueError("edge_snapshot must be an array of edge objects")
        normalized_directions = frozenset(
            _nonempty(item, "directions") for item in directions
        )
        if not normalized_directions or not normalized_directions <= _DIRECTIONS:
            raise ValueError("directions must contain only forward and/or reverse")
        normalized_allowlist = (
            frozenset(
                _nonempty(item, "relation_allowlist")
                for item in relation_allowlist
            )
            if relation_allowlist is not None
            else None
        )
        if normalized_allowlist is not None:
            unknown = normalized_allowlist - _PUBLIC_VIEW_RELATIONS
            if unknown:
                raise ValueError(
                    "relation_allowlist contains unregistered relations: "
                    + ", ".join(sorted(unknown))
                )
        normalized_sources = (
            frozenset(_nonempty(item, "source_ids") for item in source_ids)
            if source_ids is not None
            else None
        )
        normalized_versions = (
            frozenset(
                _nonempty(item, "version_allowlist")
                for item in version_allowlist
            )
            if version_allowlist is not None
            else None
        )
        normalized_release = (
            _nonempty(release_id, "release_id") if release_id is not None else None
        )
        if not isinstance(include_retired, bool):
            raise ValueError("include_retired must be a boolean")
        limits = {
            "max_hops": max_hops,
            "max_nodes": max_nodes,
            "max_neighbors": max_neighbors,
            "max_paths": max_paths,
        }
        maximums = {
            "max_hops": 32,
            "max_nodes": 100_000,
            "max_neighbors": 10_000,
            "max_paths": 100_000,
        }
        for name, value in limits.items():
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
            if not 1 <= value <= maximums[name]:
                raise ValueError(
                    f"{name} must be between 1 and {maximums[name]}"
                )
    except (TypeError, ValueError) as error:
        _add_issue(
            report,
            seen_issues,
            "CONTRACT_VALUE_INVALID",
            str(error),
            entity_kind="relation_derivation_plan",
            path="constraints",
            rule_id="relation.derivation.constraints",
        )
        return {
            "contract_version": DERIVATION_CONTRACT_VERSION,
            "relation_registry_version": RELATION_REGISTRY_VERSION,
            "status": "abstained",
            "results": [],
            "validation": report.to_dict(),
        }

    by_id: dict[str, _Edge] = {}
    fingerprints: dict[str, str] = {}
    for raw in edge_snapshot:
        if not isinstance(raw, Mapping):
            _add_issue(
                report,
                seen_issues,
                "CONTRACT_FIELD_TYPE_INVALID",
                "Every edge must be an object.",
                entity_kind="relationship",
                path="edge_snapshot",
                value=raw,
                rule_id="relation.derivation.edge",
            )
            continue
        edge = _edge_from_mapping(
            raw,
            report,
            seen_issues,
            include_retired=include_retired,
            release_id=normalized_release,
            version_allowlist=normalized_versions,
        )
        if edge is None:
            continue
        fingerprint = json.dumps(
            {
                "relationship_id": edge.relationship_id,
                "qualified_relation": edge.relation.qualified_name,
                "source_id": edge.source_id,
                "target_id": edge.target_id,
                "source_release_id": edge.source_release_id,
                "target_release_id": edge.target_release_id,
                "evidence_ids": edge.evidence_ids,
                "system_source_ids": edge.system_source_ids,
                "confidence": edge.confidence,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        existing = fingerprints.get(edge.relationship_id)
        if existing is not None:
            if existing != fingerprint:
                _add_issue(
                    report,
                    seen_issues,
                    "CONTRACT_VALUE_INVALID",
                    "Duplicate relationship_id values have different payloads.",
                    entity_kind="relationship",
                    entity_id=edge.relationship_id,
                    path="relationship_id",
                    value=edge.relationship_id,
                    rule_id="relation.derivation.identity",
                )
                by_id.pop(edge.relationship_id, None)
            continue
        fingerprints[edge.relationship_id] = fingerprint
        by_id[edge.relationship_id] = edge

    edges = sorted(
        by_id.values(),
        key=lambda edge: (
            edge.relation.qualified_name,
            edge.source_id,
            edge.target_id,
            edge.relationship_id,
        ),
    )
    direct_and_one_hop, all_views = _view_edges(
        edges,
        directions=normalized_directions,
        relation_allowlist=normalized_allowlist,
        source_ids=normalized_sources,
    )
    _diagnose_adjacent_pairs(
        all_views,
        report=report,
        seen_issues=seen_issues,
    )
    traversal = [
        edge
        for edge in all_views
        if (
            edge.semantic_relation in RELATION_REGISTRY
            and RELATION_REGISTRY[edge.semantic_relation].query_reachable
        )
    ]
    paths = _path_results(
        traversal,
        source_ids=normalized_sources,
        max_hops=max_hops,
        max_nodes=max_nodes,
        max_neighbors=max_neighbors,
        max_paths=max_paths,
        report=report,
        seen_issues=seen_issues,
    )
    results = sorted(direct_and_one_hop + paths, key=_result_sort_key)
    validation = report.to_dict()
    issue_values = validation["issues"]
    has_problem = any(
        issue["severity"] in {"error", "warning"} for issue in issue_values
    )
    status = (
        "abstained"
        if not results and any(issue["severity"] == "error" for issue in issue_values)
        else "partial"
        if has_problem
        else "ok"
    )
    return {
        "contract_version": DERIVATION_CONTRACT_VERSION,
        "relation_registry_version": RELATION_REGISTRY_VERSION,
        "status": status,
        "constraints": {
            "directions": sorted(normalized_directions),
            "relation_allowlist": (
                sorted(normalized_allowlist)
                if normalized_allowlist is not None
                else None
            ),
            "source_ids": (
                sorted(normalized_sources)
                if normalized_sources is not None
                else None
            ),
            "release_id": normalized_release,
            "version_allowlist": (
                sorted(normalized_versions)
                if normalized_versions is not None
                else None
            ),
            "include_retired": include_retired,
            "max_hops": max_hops,
            "max_nodes": max_nodes,
            "max_neighbors": max_neighbors,
            "max_paths": max_paths,
        },
        "input_edge_count": len(edge_snapshot),
        "eligible_edge_count": len(edges),
        "results": results,
        "validation": validation,
    }


def canonical_derivation_json(result: Mapping[str, Any]) -> str:
    """Serialize a derivation response byte-stably."""

    return json.dumps(
        result,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


__all__ = [
    "DEFAULT_MAX_HOPS",
    "DEFAULT_MAX_NEIGHBORS",
    "DEFAULT_MAX_NODES",
    "DEFAULT_MAX_PATHS",
    "DERIVATION_CONTRACT_VERSION",
    "canonical_derivation_json",
    "derive_relation_views",
]
