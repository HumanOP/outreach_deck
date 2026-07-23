"""Deterministic-first routing into the closed Strategy graph executor.

The router never executes natural-language instructions.  It converts a small
request envelope into executor-owned operations, validates the result, and
otherwise returns an explicit fallback, clarification, or abstention.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from strategy_contracts import QUERY_PLAN_CONTRACT_VERSION
from strategy_relation_semantics import RELATION_REGISTRY
from strategy_graph_query import (
    GRAPH_OPERATION_NAMES,
    GRAPH_OPERATION_SCHEMAS,
    validate_graph_plan,
)
from strategy_validation import ValidationReport


ROUTER_VERSION = "5.0"
MAX_SUBPLANS = 12
MAX_SUBJECTS = 16
MAX_HOPS = 4
MAX_OPERATIONS = 48
MAX_COMBINATION_OPERATORS = 8

INTENTS = frozenset(
    {
        "lookup_definition",
        "discovery_recommendation",
        "evidence_quotation",
        "explanation_mechanism",
        "applicability_context",
        "limitation_failure_condition",
        "example_anti_example",
        "comparison",
        "agreement_disagreement_contradiction",
        "hierarchy_concept_navigation",
        "prerequisite_dependency",
        "relationship_path",
        "temporal_version_evolution",
        "source_thinker_position",
        "cross_source_synthesis",
        "verification_review",
        "unknown",
    }
)

_INTENT_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("lookup_definition", ("what is", "define ", "definition of", "meaning of")),
    (
        "discovery_recommendation",
        ("recommend", "suggest", "discover", "find strategies", "which strategy"),
    ),
    (
        "evidence_quotation",
        ("evidence", "quote", "quotation", "citation", "exact excerpt"),
    ),
    (
        "explanation_mechanism",
        ("explain", "why does", "why is", "how does", "mechanism"),
    ),
    (
        "applicability_context",
        ("when should", "when can", "applicable", "apply this", "use case"),
    ),
    (
        "limitation_failure_condition",
        (
            "limitation",
            "failure condition",
            "fails when",
            "does not work",
            "doesn't work",
            "risk of",
        ),
    ),
    (
        "example_anti_example",
        ("example", "anti-example", "anti example", "counterexample"),
    ),
    ("comparison", ("compare", "comparison", " versus ", " vs. ", " vs ")),
    (
        "agreement_disagreement_contradiction",
        ("agree", "disagree", "contradict", "conflicting views", "difference in view"),
    ),
    (
        "hierarchy_concept_navigation",
        ("hierarchy", "taxonomy", "broader than", "narrower than", "subconcept"),
    ),
    (
        "prerequisite_dependency",
        ("prerequisite", "depends on", "dependency", "required before"),
    ),
    (
        "relationship_path",
        (
            "relationship between",
            "connection between",
            "path between",
            "linked to",
            "related to",
            "related?",
        ),
    ),
    (
        "temporal_version_evolution",
        ("evolve", "evolution", "changed over time", "as of", "earlier view", "later view"),
    ),
    (
        "source_thinker_position",
        ("thinker position", "source position", "what does", "what did", "view of"),
    ),
    (
        "cross_source_synthesis",
        ("across sources", "cross-source", "cross source", "synthesize", "synthesis"),
    ),
    (
        "verification_review",
        ("verify", "review this", "fact-check", "fact check", "validate this"),
    ),
)

_INTENT_ORDER = {intent: index for index, intent in enumerate(INTENTS)}
_INTENT_ORDER.update(
    {intent: index for index, (intent, _) in enumerate(_INTENT_PATTERNS)}
)

_OBJECT_RELATIONS = {
    "lookup_definition": (),
    "discovery_recommendation": (),
    "explanation_mechanism": (
        "object_ontology_mapping.uses_mechanism",
        "object_ontology_mapping.produces",
        "object_ontology_mapping.requires",
    ),
    "applicability_context": ("object_ontology_mapping.applies_in",),
    "limitation_failure_condition": (
        "object.fails_when",
        "object.qualifies",
        "object_ontology_mapping.fails_in",
    ),
    "example_anti_example": (
        "object.example_of",
        "object.anti_example_of",
    ),
}

_CONSTRAINT_KEYS = frozenset(
    {
        "node_families",
        "relation_families",
        "relations",
        "direction",
        "ontology_release_id",
        "object_version_policy",
        "version_ids",
        "valid_at",
        "recorded_at_or_before",
        "claim_types",
        "evidence_roles",
        "required_evidence_roles",
        "min_confidence",
        "require_direct_seed",
        "max_hops",
        "max_nodes",
        "max_edges_per_node",
        "max_paths",
        "cycle_policy",
        "duplicate_path_policy",
        "require_evidence",
        "projection",
    }
)

_FILTER_ALIASES = {
    "relation_allowlist": "relations",
    "ontology_release": "ontology_release_id",
    "as_of": "valid_at",
    "recorded_as_of": "recorded_at_or_before",
    "minimum_confidence": "min_confidence",
    "evidence_role": "evidence_roles",
    "claim_type": "claim_types",
    "thinkers": "thinker_ids",
    "sources": "source_ids",
}

_PUBLIC_RELATIONS = frozenset(
    set(RELATION_REGISTRY)
    | {
        f"{relation.family}.{relation.inverse_view_name}"
        for relation in RELATION_REGISTRY.values()
        if relation.inverse_view_name
    }
)


def _add_issue(
    report: ValidationReport,
    code: str,
    message: str,
    *,
    severity: str = "error",
    path: str = "",
    value: Any = None,
    rule_id: str,
) -> None:
    report.add(
        code,
        severity=severity,
        entity_kind="query_request",
        path=path,
        value=value,
        rule_id=rule_id,
        message=message,
    )


def _strings(value: Any, *, field: str, report: ValidationReport) -> tuple[str, ...]:
    if value is None:
        return ()
    values = (value,) if isinstance(value, str) else value
    if not isinstance(values, Sequence) or isinstance(values, (bytes, bytearray)):
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            f"{field} must be a string or sequence of strings.",
            path=field,
            value=value,
            rule_id="query.router.string_sequence",
        )
        return ()
    normalized: set[str] = set()
    for item in values:
        if not isinstance(item, str) or not item.strip():
            _add_issue(
                report,
                "CONTRACT_FIELD_TYPE_INVALID",
                f"{field} contains a non-string or empty value.",
                path=field,
                value=item,
                rule_id="query.router.string_sequence",
            )
            continue
        normalized.add(item.strip())
    return tuple(sorted(normalized))


def _lexical_intents(text: str) -> tuple[str, ...]:
    normalized = re.sub(r"\s+", " ", text.lower()).strip()
    haystack = f" {normalized} "
    detected = {
        intent
        for intent, phrases in _INTENT_PATTERNS
        if any(phrase in haystack for phrase in phrases)
    }
    return tuple(sorted(detected, key=lambda value: (_INTENT_ORDER[value], value)))


def _explicit_intents(value: Any, report: ValidationReport) -> tuple[str, ...]:
    values = _strings(value, field="intents", report=report)
    unknown = sorted(set(values) - INTENTS)
    if unknown:
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "Explicit intents must use the closed router vocabulary.",
            path="intents",
            value=unknown,
            rule_id="query.router.intent.closed",
        )
    return tuple(
        sorted(
            (item for item in values if item in INTENTS and item != "unknown"),
            key=lambda item: (_INTENT_ORDER[item], item),
        )
    )


def _classifier_intents(
    text: str,
    classifier: Callable[[Mapping[str, Any]], Mapping[str, Any]],
    report: ValidationReport,
) -> tuple[str, ...]:
    try:
        proposal = classifier(
            {
                "router_version": ROUTER_VERSION,
                "text": text,
                "allowed_intents": sorted(INTENTS - {"unknown"}),
                "instruction": "Classify only; do not generate graph operations or IDs.",
            }
        )
    except Exception as error:  # classifier is an optional untrusted boundary
        _add_issue(
            report,
            "CHECK_SKIPPED_PREREQUISITE",
            "Optional classification failed; graph expansion remains disabled.",
            severity="warning",
            path="classifier",
            value=type(error).__name__,
            rule_id="query.router.classifier.failure",
        )
        return ()
    if not isinstance(proposal, Mapping):
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            "Classifier output must be an object.",
            path="classifier",
            value=proposal,
            rule_id="query.router.classifier.untrusted",
        )
        return ()
    allowed_fields = {"intents", "confidence"}
    if set(proposal) - allowed_fields:
        _add_issue(
            report,
            "CONTRACT_FIELD_UNKNOWN",
            "Classifier attempted to supply fields outside its classification boundary.",
            path="classifier",
            value=sorted(set(proposal) - allowed_fields),
            rule_id="query.router.classifier.untrusted",
        )
        return ()
    confidence = proposal.get("confidence")
    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not 0 <= float(confidence) <= 1
        or float(confidence) < 0.85
    ):
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "Classifier confidence is absent, invalid, or below the routing threshold.",
            severity="warning",
            path="classifier.confidence",
            value=confidence,
            rule_id="query.router.classifier.confidence",
        )
        return ()
    return _explicit_intents(proposal.get("intents"), report)


def _request_mapping(request: str | Mapping[str, Any], report: ValidationReport) -> dict[str, Any]:
    if isinstance(request, str):
        return {"text": request}
    if not isinstance(request, Mapping):
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            "Query request must be a string or object.",
            path="$",
            value=request,
            rule_id="query.router.request.type",
        )
        return {}
    allowed = {
        "text",
        "query",
        "intent",
        "intents",
        "subjects",
        "node_ids",
        "object_ids",
        "ontology_term_ids",
        "thinker_ids",
        "source_ids",
        "revision_ids",
        "exclude_node_ids",
        "filters",
        "constraints",
        "evidence_policy",
        "graph_policy",
        "output",
        "combine",
    }
    unknown = sorted(set(request) - allowed)
    if unknown:
        _add_issue(
            report,
            "CONTRACT_FIELD_UNKNOWN",
            "Unknown request fields are not routed.",
            path="$",
            value=unknown,
            rule_id="query.router.request.closed",
        )
    return {key: request[key] for key in allowed if key in request}


def _normalize_subjects(
    request: Mapping[str, Any], report: ValidationReport
) -> dict[str, tuple[str, ...]]:
    explicit_subjects = request.get("subjects")
    subject_map: Mapping[str, Any] = (
        explicit_subjects if isinstance(explicit_subjects, Mapping) else {}
    )
    if explicit_subjects is not None and not isinstance(
        explicit_subjects, (Mapping, str, Sequence)
    ):
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            "subjects must be an object, string, or sequence.",
            path="subjects",
            value=explicit_subjects,
            rule_id="query.router.subjects.type",
        )
    free_subjects = (
        subject_map.get("free_text")
        if subject_map
        else explicit_subjects
    )
    result = {
        "free_text": _strings(
            free_subjects, field="subjects.free_text", report=report
        ),
        "node_ids": _strings(
            (*_strings(request.get("node_ids"), field="node_ids", report=report),
             *_strings(subject_map.get("node_ids"), field="subjects.node_ids", report=report)),
            field="node_ids",
            report=report,
        ),
        "object_ids": _strings(
            (*_strings(request.get("object_ids"), field="object_ids", report=report),
             *_strings(subject_map.get("object_ids"), field="subjects.object_ids", report=report)),
            field="object_ids",
            report=report,
        ),
        "ontology_term_ids": _strings(
            (*_strings(request.get("ontology_term_ids"), field="ontology_term_ids", report=report),
             *_strings(subject_map.get("ontology_term_ids"), field="subjects.ontology_term_ids", report=report)),
            field="ontology_term_ids",
            report=report,
        ),
        "thinker_ids": _strings(
            (*_strings(request.get("thinker_ids"), field="thinker_ids", report=report),
             *_strings(subject_map.get("thinker_ids"), field="subjects.thinker_ids", report=report)),
            field="thinker_ids",
            report=report,
        ),
        "source_ids": _strings(
            (*_strings(request.get("source_ids"), field="source_ids", report=report),
             *_strings(subject_map.get("source_ids"), field="subjects.source_ids", report=report)),
            field="source_ids",
            report=report,
        ),
        "revision_ids": _strings(
            (*_strings(request.get("revision_ids"), field="revision_ids", report=report),
             *_strings(subject_map.get("revision_ids"), field="subjects.revision_ids", report=report)),
            field="revision_ids",
            report=report,
        ),
    }
    return {key: tuple(sorted(set(values))) for key, values in result.items()}


def _normalize_filters(
    request: Mapping[str, Any],
    subjects: dict[str, tuple[str, ...]],
    report: ValidationReport,
) -> tuple[dict[str, Any], tuple[str, ...], dict[str, tuple[str, ...]]]:
    raw: dict[str, Any] = {}
    for field in ("filters", "constraints"):
        value = request.get(field)
        if value is None:
            continue
        if not isinstance(value, Mapping):
            _add_issue(
                report,
                "CONTRACT_FIELD_TYPE_INVALID",
                f"{field} must be an object.",
                path=field,
                value=value,
                rule_id="query.router.filters.type",
            )
            continue
        for key, item in value.items():
            canonical = _FILTER_ALIASES.get(key, key)
            if canonical in raw and raw[canonical] != item:
                _add_issue(
                    report,
                    "CONTRACT_VALUE_INVALID",
                    "Two explicit constraints assign conflicting values.",
                    path=f"{field}.{key}",
                    value={"existing": raw[canonical], "new": item},
                    rule_id="query.router.constraints.conflict",
                )
            raw[canonical] = item
    thinker_filters = _strings(raw.pop("thinker_ids", ()), field="filters.thinker_ids", report=report)
    source_filters = _strings(raw.pop("source_ids", ()), field="filters.source_ids", report=report)

    relation_deny = set(
        _strings(
            raw.pop("relation_denylist", ()),
            field="filters.relation_denylist",
            report=report,
        )
    )
    unknown = sorted(set(raw) - _CONSTRAINT_KEYS)
    if unknown:
        _add_issue(
            report,
            "CONTRACT_FIELD_UNKNOWN",
            "Unknown graph constraints are rejected.",
            path="constraints",
            value=unknown,
            rule_id="query.router.constraints.closed",
        )
    constraints = {key: raw[key] for key in _CONSTRAINT_KEYS if key in raw}

    allow = set(
        _strings(
            constraints.get("relations", ()),
            field="constraints.relations",
            report=report,
        )
    )
    unknown_relations = sorted((allow | relation_deny) - _PUBLIC_RELATIONS)
    if unknown_relations:
        _add_issue(
            report,
            "RELATION_TYPE_UNSUPPORTED",
            "Relation filters must resolve to canonical registry names.",
            path="constraints.relations",
            value=unknown_relations,
            rule_id="query.router.relation.registry",
        )
    allow -= set(unknown_relations)
    relation_deny -= set(unknown_relations)
    overlap = sorted(allow & relation_deny)
    if overlap:
        _add_issue(
            report,
            "RELATION_CONFLICT_INVALID",
            "The same relation cannot be both allowed and denied.",
            path="constraints.relations",
            value=overlap,
            rule_id="query.router.relation.conflict",
        )
    if relation_deny:
        allow = (allow or set(_PUBLIC_RELATIONS)) - relation_deny
    if allow or "relations" in constraints or relation_deny:
        constraints["relations"] = sorted(allow)

    list_fields = {
        "node_families",
        "relation_families",
        "version_ids",
        "claim_types",
        "evidence_roles",
        "required_evidence_roles",
        "projection",
    }
    for field in list_fields & constraints.keys():
        constraints[field] = list(
            _strings(
                constraints[field],
                field=f"constraints.{field}",
                report=report,
            )
        )
    max_hops = constraints.get("max_hops", 2)
    if (
        not isinstance(max_hops, int)
        or isinstance(max_hops, bool)
        or not 1 <= max_hops <= MAX_HOPS
    ):
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            f"max_hops must be between 1 and {MAX_HOPS}.",
            path="constraints.max_hops",
            value=max_hops,
            rule_id="query.router.complexity.hops",
        )
    constraints["max_hops"] = min(max_hops, MAX_HOPS) if isinstance(max_hops, int) and max_hops > 0 else 1
    constraints.setdefault("require_direct_seed", True)
    constraints.setdefault("max_nodes", 500)
    constraints.setdefault("max_edges_per_node", 50)
    constraints.setdefault("max_paths", 250)
    constraints.setdefault("cycle_policy", "skip")
    constraints.setdefault("duplicate_path_policy", "deduplicate")

    excluded = _strings(
        request.get("exclude_node_ids"),
        field="exclude_node_ids",
        report=report,
    )
    positive = set(subjects["node_ids"]) | set(subjects["object_ids"]) | set(
        subjects["ontology_term_ids"]
    )
    conflicts = sorted(positive & set(excluded))
    if conflicts:
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "A subject cannot also be explicitly excluded.",
            path="exclude_node_ids",
            value=conflicts,
            rule_id="query.router.subject.exclusion_conflict",
        )
    return (
        constraints,
        excluded,
        {
            "thinker_ids": thinker_filters,
            "source_ids": source_filters,
        },
    )


def _normalize_policies(
    request: Mapping[str, Any],
    constraints: dict[str, Any],
    intents: tuple[str, ...],
    report: ValidationReport,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    evidence_value = request.get("evidence_policy", {})
    if isinstance(evidence_value, str):
        evidence: dict[str, Any] = {"mode": evidence_value}
    elif isinstance(evidence_value, Mapping):
        evidence = dict(evidence_value)
    else:
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            "evidence_policy must be a string or object.",
            path="evidence_policy",
            value=evidence_value,
            rule_id="query.router.evidence_policy.type",
        )
        evidence = {}
    allowed_evidence = {
        "mode",
        "counterevidence_required",
        "qualifications_required",
        "citation_excerpt_required",
    }
    if set(evidence) - allowed_evidence:
        _add_issue(
            report,
            "CONTRACT_FIELD_UNKNOWN",
            "Unknown evidence-policy fields are rejected.",
            path="evidence_policy",
            value=sorted(set(evidence) - allowed_evidence),
            rule_id="query.router.evidence_policy.closed",
        )
    mode = evidence.get("mode", "direct_plus_synthesis")
    claim_modes = {
        "direct_source_only": ["statement"],
        "direct_plus_synthesis": ["statement", "synthesis"],
        "inference_allowed_labeled": ["statement", "synthesis", "inference"],
    }
    if mode not in claim_modes:
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "Unknown evidence-policy mode.",
            path="evidence_policy.mode",
            value=mode,
            rule_id="query.router.evidence_policy.mode",
        )
    elif "claim_types" not in constraints:
        constraints["claim_types"] = claim_modes[mode]
    allowed_roles = set(constraints.get("evidence_roles", ()))
    required_roles = set(constraints.get("required_evidence_roles", ()))
    for flag, role in (
        ("counterevidence_required", "counterevidence"),
        ("qualifications_required", "qualification"),
    ):
        value = evidence.get(flag, False)
        if not isinstance(value, bool):
            _add_issue(
                report,
                "CONTRACT_FIELD_TYPE_INVALID",
                f"{flag} must be boolean.",
                path=f"evidence_policy.{flag}",
                value=value,
                rule_id="query.router.evidence_policy.boolean",
            )
        elif value:
            required_roles.add(role)
    excerpt_required = evidence.get("citation_excerpt_required", False)
    if not isinstance(excerpt_required, bool):
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            "citation_excerpt_required must be boolean.",
            path="evidence_policy.citation_excerpt_required",
            value=excerpt_required,
            rule_id="query.router.evidence_policy.boolean",
        )
    if allowed_roles and not required_roles.issubset(allowed_roles):
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "Required evidence roles cannot be excluded by the evidence-role allowlist.",
            path="constraints.evidence_roles",
            value={
                "allowed": sorted(allowed_roles),
                "required": sorted(required_roles),
            },
            rule_id="query.router.evidence_policy.role_conflict",
        )
    constraints["evidence_roles"] = sorted(allowed_roles)
    constraints["required_evidence_roles"] = sorted(required_roles)
    if (
        excerpt_required
        or required_roles
        or mode == "direct_source_only"
        or "evidence_quotation" in intents
    ):
        constraints["require_evidence"] = True

    graph_value = request.get("graph_policy", {})
    if isinstance(graph_value, str):
        graph: dict[str, Any] = {"mode": graph_value}
    elif isinstance(graph_value, Mapping):
        graph = dict(graph_value)
    else:
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            "graph_policy must be a string or object.",
            path="graph_policy",
            value=graph_value,
            rule_id="query.router.graph_policy.type",
        )
        graph = {}
    allowed_graph = {"mode", "max_hops", "direction"}
    if set(graph) - allowed_graph:
        _add_issue(
            report,
            "CONTRACT_FIELD_UNKNOWN",
            "Unknown graph-policy fields are rejected.",
            path="graph_policy",
            value=sorted(set(graph) - allowed_graph),
            rule_id="query.router.graph_policy.closed",
        )
    graph_modes = {
        "automatic",
        "no_graph",
        "direct_edges_only",
        "inverse_symmetric_views",
        "bounded_homogeneous_path",
        "bounded_mixed_path",
        "ontology_expansion",
        "comparison_intersection",
    }
    graph_mode = graph.get("mode", "automatic")
    if graph_mode not in graph_modes:
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "Unknown graph-policy mode.",
            path="graph_policy.mode",
            value=graph_mode,
            rule_id="query.router.graph_policy.mode",
        )
    for field in ("max_hops", "direction"):
        if field in graph:
            explicit_constraint_keys: set[str] = set()
            for container_name in ("filters", "constraints"):
                container = request.get(container_name)
                if isinstance(container, Mapping):
                    explicit_constraint_keys.update(
                        _FILTER_ALIASES.get(key, key) for key in container
                    )
            if (
                field in explicit_constraint_keys
                and constraints.get(field) != graph[field]
            ):
                _add_issue(
                    report,
                    "CONTRACT_VALUE_INVALID",
                    "Graph policy conflicts with the explicit graph constraint.",
                    path=f"graph_policy.{field}",
                    value={
                        "policy": graph[field],
                        "constraint": constraints[field],
                    },
                    rule_id="query.router.graph_policy.conflict",
                )
            else:
                constraints[field] = graph[field]
    if (
        "max_hops" in graph
        and (
            not isinstance(graph["max_hops"], int)
            or isinstance(graph["max_hops"], bool)
            or not 1 <= graph["max_hops"] <= MAX_HOPS
        )
    ):
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            f"graph_policy.max_hops must be between 1 and {MAX_HOPS}.",
            path="graph_policy.max_hops",
            value=graph["max_hops"],
            rule_id="query.router.complexity.hops",
        )

    output_value = request.get("output", {})
    if isinstance(output_value, str):
        output: dict[str, Any] = {"format": output_value}
    elif isinstance(output_value, Mapping):
        output = dict(output_value)
    else:
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            "output must be a string or object.",
            path="output",
            value=output_value,
            rule_id="query.router.output.type",
        )
        output = {}
    if set(output) - {"format"}:
        _add_issue(
            report,
            "CONTRACT_FIELD_UNKNOWN",
            "Unknown output fields are rejected.",
            path="output",
            value=sorted(set(output) - {"format"}),
            rule_id="query.router.output.closed",
        )
    allowed_output = {
        "ranked_object_cards",
        "evidence_excerpts",
        "relationship_paths",
        "comparison_matrix",
        "timeline_evolution",
        "limitations_abstention",
    }
    output_format = output.get("format")
    if output_format is not None and output_format not in allowed_output:
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "Unknown output projection.",
            path="output.format",
            value=output_format,
            rule_id="query.router.output.closed",
        )
    normalized_evidence = {
        "mode": mode if isinstance(mode, str) else "",
        **{
            field: evidence[field]
            for field in (
                "counterevidence_required",
                "qualifications_required",
                "citation_excerpt_required",
            )
            if isinstance(evidence.get(field), bool)
        },
    }
    normalized_graph = {
        "mode": graph_mode if isinstance(graph_mode, str) else "",
        **{
            field: graph[field]
            for field in ("max_hops", "direction")
            if (
                isinstance(graph.get(field), str)
                or (
                    isinstance(graph.get(field), int)
                    and not isinstance(graph.get(field), bool)
                )
            )
        },
    }
    normalized_output = (
        {"format": output_format} if isinstance(output_format, str) else {}
    )
    return normalized_evidence, normalized_graph, normalized_output


def _operation(name: str, identifier: str, **fields: Any) -> dict[str, Any]:
    if name not in GRAPH_OPERATION_NAMES or name not in GRAPH_OPERATION_SCHEMAS:
        raise KeyError(name)
    schema = GRAPH_OPERATION_SCHEMAS[name]
    allowed = set(schema["required"]) | set(schema["optional"])
    operation = {"id": identifier, "op": name}
    operation.update(
        {
            key: value
            for key, value in fields.items()
            if key in allowed and value is not None
        }
    )
    missing = set(schema["required"]) - set(operation)
    if missing:
        raise ValueError(f"{name} missing required fields: {sorted(missing)}")
    return operation


def _intent_operations(
    intent: str,
    index: int,
    seed_ids: tuple[str, ...],
    subjects: Mapping[str, tuple[str, ...]],
    constraints: Mapping[str, Any],
    text: str,
    *,
    allow_expansion: bool,
    graph_mode: str,
    excluded_ids: tuple[str, ...],
) -> tuple[list[dict[str, Any]], str]:
    prefix = f"s{index:02d}"
    operations: list[dict[str, Any]] = []
    lookup_id = f"{prefix}_lookup"
    operations.append(_operation("lookup_nodes", lookup_id, node_ids=list(seed_ids)))
    current = lookup_id
    if excluded_ids:
        exclusion_id = f"{prefix}_excluded_nodes"
        filtered_id = f"{prefix}_filtered_nodes"
        operations.extend(
            [
                _operation(
                    "lookup_nodes",
                    exclusion_id,
                    node_ids=list(excluded_ids),
                ),
                _operation(
                    "exclude_results",
                    filtered_id,
                    left=current,
                    right=exclusion_id,
                ),
            ]
        )
        current = filtered_id
    node_input = current
    relations = list(_OBJECT_RELATIONS.get(intent, ())) or constraints.get("relations")
    direction = constraints.get("direction", "forward")
    hops = constraints.get("max_hops", 2)

    if intent in {
        "lookup_definition",
        "discovery_recommendation",
        "explanation_mechanism",
        "applicability_context",
        "limitation_failure_condition",
        "example_anti_example",
    }:
        edge_id = f"{prefix}_edges"
        operations.append(
            _operation(
                (
                    "get_inverse_view"
                    if graph_mode == "inverse_symmetric_views"
                    else "get_direct_edges"
                ),
                edge_id,
                input=current,
                relations=relations,
                direction=(
                    direction
                    if graph_mode != "inverse_symmetric_views"
                    else None
                ),
            )
        )
        current = edge_id
    elif intent == "evidence_quotation" or intent == "verification_review":
        evidence_id = f"{prefix}_evidence"
        operations.append(
            _operation(
                "get_evidence",
                evidence_id,
                input=current,
                evidence_roles=constraints.get("evidence_roles") or None,
            )
        )
        current = evidence_id
    elif intent in {"comparison", "agreement_disagreement_contradiction"}:
        if len(seed_ids) < 2:
            raise ValueError(f"{intent} requires at least two resolved node IDs")
        left_lookup = f"{prefix}_left"
        right_lookup = f"{prefix}_right"
        operations = [
            _operation("lookup_nodes", left_lookup, node_ids=[seed_ids[0]]),
            _operation("lookup_nodes", right_lookup, node_ids=list(seed_ids[1:])),
        ]
        if excluded_ids:
            exclusion_id = f"{prefix}_excluded_nodes"
            left_filtered = f"{prefix}_left_filtered"
            right_filtered = f"{prefix}_right_filtered"
            operations.extend(
                [
                    _operation(
                        "lookup_nodes",
                        exclusion_id,
                        node_ids=list(excluded_ids),
                    ),
                    _operation(
                        "exclude_results",
                        left_filtered,
                        left=left_lookup,
                        right=exclusion_id,
                    ),
                    _operation(
                        "exclude_results",
                        right_filtered,
                        left=right_lookup,
                        right=exclusion_id,
                    ),
                ]
            )
            left_lookup, right_lookup = left_filtered, right_filtered
        if intent == "agreement_disagreement_contradiction":
            left_position = f"{prefix}_left_positions"
            right_position = f"{prefix}_right_positions"
            operations.extend(
                [
                    _operation(
                        "get_thinker_positions",
                        left_position,
                        input=left_lookup,
                        thinker_ids=list(subjects["thinker_ids"]) or None,
                    ),
                    _operation(
                        "get_thinker_positions",
                        right_position,
                        input=right_lookup,
                        thinker_ids=list(subjects["thinker_ids"]) or None,
                    ),
                ]
            )
            left_lookup, right_lookup = left_position, right_position
        compare_id = f"{prefix}_compare"
        operations.append(
            _operation(
                "compare_subgraphs",
                compare_id,
                left=left_lookup,
                right=right_lookup,
            )
        )
        current = compare_id
    elif intent == "hierarchy_concept_navigation":
        if not allow_expansion or graph_mode == "direct_edges_only":
            raise PermissionError("ambiguous classification cannot enable expansion")
        expand_id = f"{prefix}_ontology"
        operations.append(
            _operation(
                "expand_ontology",
                expand_id,
                input=current,
                ontology_relations=(
                    [
                        relation.split(".", 1)[1]
                        for relation in constraints.get("relations", ())
                        if relation.startswith("ontology.")
                    ]
                    or ["broader_than", "narrower_than"]
                ),
                direction=direction,
                max_hops=hops,
            )
        )
        current = expand_id
        normalized_text = text.lower()
        if "map" in normalized_text or (
            "ontology" in normalized_text
            and any(word in normalized_text for word in ("object", "strategy", "framework"))
        ):
            mapping_id = f"{prefix}_mappings"
            operations.append(
                _operation(
                    "get_object_mappings",
                    mapping_id,
                    input=node_input,
                    direction=direction,
                )
            )
            combined_id = f"{prefix}_ontology_and_mappings"
            operations.append(
                _operation(
                    "union_results",
                    combined_id,
                    inputs=[expand_id, mapping_id],
                )
            )
            current = combined_id
    elif intent in {"prerequisite_dependency", "relationship_path"}:
        if graph_mode == "direct_edges_only":
            edge_id = f"{prefix}_edges"
            default_relations = (
                ["ontology.prerequisite_for", "object_ontology_mapping.requires"]
                if intent == "prerequisite_dependency"
                else None
            )
            operations.append(
                _operation(
                    "get_direct_edges",
                    edge_id,
                    input=current,
                    relations=constraints.get("relations") or default_relations,
                    direction=direction,
                )
            )
            current = edge_id
        elif not allow_expansion:
            raise PermissionError("ambiguous classification cannot enable expansion")
        else:
            path_id = f"{prefix}_path"
            default_relations = (
                ["ontology.prerequisite_for", "object_ontology_mapping.requires"]
                if intent == "prerequisite_dependency"
                else None
            )
            operations.append(
                _operation(
                    "expand_path",
                    path_id,
                    input=current,
                    relations=constraints.get("relations") or default_relations,
                    direction=direction,
                    max_hops=hops,
                )
            )
            current = path_id
    elif intent == "temporal_version_evolution":
        temporal_id = f"{prefix}_temporal"
        operations.append(
            _operation(
                "get_temporal_assertions",
                temporal_id,
                input=current,
            )
        )
        current = temporal_id
    elif intent == "source_thinker_position":
        positions_id = f"{prefix}_positions"
        operations.append(
            _operation(
                "get_thinker_positions",
                positions_id,
                input=current,
                thinker_ids=list(subjects["thinker_ids"]) or None,
            )
        )
        current = positions_id
    elif intent == "cross_source_synthesis":
        position_id = f"{prefix}_positions"
        evidence_id = f"{prefix}_evidence"
        operations.extend(
            [
                _operation(
                    "get_thinker_positions",
                    position_id,
                    input=current,
                    thinker_ids=list(subjects["thinker_ids"]) or None,
                ),
                _operation(
                    "get_evidence",
                    evidence_id,
                    input=position_id,
                    evidence_roles=constraints.get("evidence_roles") or None,
                ),
            ]
        )
        current = evidence_id
    else:
        raise ValueError(f"unsupported intent: {intent}")

    if intent == "discovery_recommendation":
        ranked_id = f"{prefix}_rank"
        operations.append(
            _operation(
                "rank_and_limit",
                ranked_id,
                input=current,
                limit=20,
                score_field="confidence",
            )
        )
        current = ranked_id
    return operations, current


def _validation_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, Mapping):
        return dict(value)
    return {
        "contract_version": "1.0",
        "valid": False,
        "summary": {"error_count": 1, "warning_count": 0, "info_count": 0},
        "issues": [],
    }


def _intent_result_kind(intent: str) -> str:
    if intent in {"evidence_quotation", "verification_review", "cross_source_synthesis"}:
        return "evidence"
    if intent in {"comparison", "agreement_disagreement_contradiction"}:
        return "comparison"
    if intent == "temporal_version_evolution":
        return "temporal_assertion"
    if intent == "source_thinker_position":
        return "thinker_position"
    return "relation"


def route_strategy_query(
    request: str | Mapping[str, Any],
    *,
    classifier: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return one validated graph plan or an explicit non-graph outcome."""

    report = ValidationReport()
    normalized = _request_mapping(request, report)
    text_value = normalized.get("text", normalized.get("query", ""))
    if not isinstance(text_value, str):
        _add_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            "text/query must be a string.",
            path="text",
            value=text_value,
            rule_id="query.router.text.type",
        )
        text = ""
    else:
        text = text_value.strip()

    explicit_value = (
        normalized.get("intents")
        if "intents" in normalized
        else normalized.get("intent")
    )
    explicit_supplied = explicit_value is not None
    explicit = _explicit_intents(explicit_value, report) if explicit_supplied else ()
    lexical = _lexical_intents(text) if not explicit_supplied else ()
    classifier_calls = 0
    classifier_routed = False
    intents = explicit or lexical
    if not intents and text and classifier is not None and not explicit_supplied:
        classifier_calls = 1
        intents = _classifier_intents(text, classifier, report)
        classifier_routed = bool(intents)
    route_kind = (
        "explicit"
        if explicit
        else "lexical"
        if lexical
        else "classifier"
        if classifier_routed
        else "unresolved"
    )

    subjects = _normalize_subjects(normalized, report)
    constraints, excluded_ids, entity_filters = _normalize_filters(
        normalized, subjects, report
    )
    evidence_policy, graph_policy, output_policy = _normalize_policies(
        normalized,
        constraints,
        intents,
        report,
    )
    seed_ids = tuple(
        sorted(
            set(subjects["node_ids"])
            | set(subjects["object_ids"])
            | set(subjects["ontology_term_ids"])
            | set(subjects["thinker_ids"])
            | set(subjects["source_ids"])
            | set(subjects["revision_ids"])
        )
    )
    subject_count = sum(len(values) for values in subjects.values())
    unresolved_subjects = list(subjects["free_text"])

    if len(intents) > MAX_SUBPLANS or subject_count > MAX_SUBJECTS:
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "The request exceeds the router complexity budget.",
            path="complexity",
            value={
                "intents": len(intents),
                "subjects": subject_count,
                "max_subplans": MAX_SUBPLANS,
                "max_subjects": MAX_SUBJECTS,
            },
            rule_id="query.router.complexity",
        )
    if seed_ids and unresolved_subjects:
        _add_issue(
            report,
            "CHECK_SKIPPED_PREREQUISITE",
            "Free-text subjects remain unresolved and cannot seed graph expansion.",
            severity="warning",
            path="subjects.free_text",
            value=unresolved_subjects,
            rule_id="query.router.subject.unresolved",
        )
    if not intents:
        status = "clarification" if report.valid else "abstained"
        return {
            "router_version": ROUTER_VERSION,
            "status": status,
            "route": route_kind,
            "classifier_calls": classifier_calls,
            "intents": ["unknown"],
            "subjects": {key: list(value) for key, value in subjects.items()},
            "unresolved_subjects": unresolved_subjects,
            "entity_filters": {
                key: list(value) for key, value in entity_filters.items()
            },
            "plan": None,
            "fallback": None,
            "clarification": "State the desired operation, such as compare, find evidence, explain, or trace a relationship.",
            "evidence_policy": evidence_policy,
            "graph_policy": graph_policy,
            "output": output_policy,
            "validation": report.to_dict(),
        }
    if not report.valid:
        return {
            "router_version": ROUTER_VERSION,
            "status": "abstained",
            "route": route_kind,
            "classifier_calls": classifier_calls,
            "intents": list(intents),
            "subjects": {key: list(value) for key, value in subjects.items()},
            "unresolved_subjects": unresolved_subjects,
            "entity_filters": {
                key: list(value) for key, value in entity_filters.items()
            },
            "plan": None,
            "fallback": None,
            "clarification": None,
            "evidence_policy": evidence_policy,
            "graph_policy": graph_policy,
            "output": output_policy,
            "validation": report.to_dict(),
        }
    unsupported_entity_filters: list[str] = []
    if entity_filters["source_ids"]:
        unsupported_entity_filters.append("source_ids")
    thinker_filter_intents = {
        "agreement_disagreement_contradiction",
        "source_thinker_position",
        "cross_source_synthesis",
    }
    if entity_filters["thinker_ids"] and not (
        set(intents) & thinker_filter_intents
    ):
        unsupported_entity_filters.append("thinker_ids")
    if unsupported_entity_filters:
        return {
            "router_version": ROUTER_VERSION,
            "status": "fallback",
            "route": route_kind,
            "classifier_calls": classifier_calls,
            "intents": list(intents),
            "subjects": {key: list(value) for key, value in subjects.items()},
            "unresolved_subjects": unresolved_subjects,
            "entity_filters": {
                key: list(value) for key, value in entity_filters.items()
            },
            "plan": None,
            "fallback": {
                "kind": "hybrid_retrieval",
                "query": text,
                "filters": {
                    key: list(entity_filters[key])
                    for key in unsupported_entity_filters
                },
                "reason": "The closed graph executor has no primitive that can enforce these entity filters for the requested intents.",
                "graph_expansion": False,
            },
            "clarification": None,
            "evidence_policy": evidence_policy,
            "graph_policy": graph_policy,
            "output": output_policy,
            "validation": report.to_dict(),
        }
    if graph_policy.get("mode") == "no_graph":
        return {
            "router_version": ROUTER_VERSION,
            "status": "fallback",
            "route": route_kind,
            "classifier_calls": classifier_calls,
            "intents": list(intents),
            "subjects": {key: list(value) for key, value in subjects.items()},
            "unresolved_subjects": unresolved_subjects,
            "entity_filters": {
                key: list(value) for key, value in entity_filters.items()
            },
            "plan": None,
            "fallback": {
                "kind": "hybrid_retrieval",
                "query": text,
                "reason": "The request explicitly disables graph execution.",
                "graph_expansion": False,
            },
            "clarification": None,
            "evidence_policy": evidence_policy,
            "graph_policy": graph_policy,
            "output": output_policy,
            "validation": report.to_dict(),
        }
    if not seed_ids:
        return {
            "router_version": ROUTER_VERSION,
            "status": "fallback",
            "route": route_kind,
            "classifier_calls": classifier_calls,
            "intents": list(intents),
            "subjects": {key: list(value) for key, value in subjects.items()},
            "unresolved_subjects": unresolved_subjects,
            "entity_filters": {
                key: list(value) for key, value in entity_filters.items()
            },
            "plan": None,
            "fallback": {
                "kind": "hybrid_retrieval",
                "query": text,
                "reason": "No resolved canonical object or ontology-term IDs were supplied.",
                "graph_expansion": False,
            },
            "clarification": None,
            "evidence_policy": evidence_policy,
            "graph_policy": graph_policy,
            "output": output_policy,
            "validation": report.to_dict(),
        }
    if not GRAPH_OPERATION_NAMES or validate_graph_plan is None:
        _add_issue(
            report,
            "CHECK_SKIPPED_PREREQUISITE",
            "The graph executor authority is unavailable; no operations were emitted.",
            severity="warning",
            path="executor",
            rule_id="query.router.executor.unavailable",
        )
        return {
            "router_version": ROUTER_VERSION,
            "status": "abstained",
            "route": route_kind,
            "classifier_calls": classifier_calls,
            "intents": list(intents),
            "subjects": {key: list(value) for key, value in subjects.items()},
            "unresolved_subjects": unresolved_subjects,
            "entity_filters": {
                key: list(value) for key, value in entity_filters.items()
            },
            "plan": None,
            "fallback": None,
            "clarification": None,
            "evidence_policy": evidence_policy,
            "graph_policy": graph_policy,
            "output": output_policy,
            "validation": report.to_dict(),
        }

    operations: list[dict[str, Any]] = []
    subplans: list[dict[str, Any]] = []
    final_refs: list[str] = []
    operation_subjects = dict(subjects)
    operation_subjects["thinker_ids"] = tuple(
        sorted(
            set(subjects["thinker_ids"])
            | set(entity_filters["thinker_ids"])
        )
    )
    for index, intent in enumerate(intents, start=1):
        try:
            sub_operations, final_ref = _intent_operations(
                intent,
                index,
                seed_ids,
                operation_subjects,
                constraints,
                text,
                allow_expansion=not classifier_routed,
                graph_mode=graph_policy.get("mode", "automatic"),
                excluded_ids=excluded_ids,
            )
        except PermissionError:
            _add_issue(
                report,
                "CHECK_SKIPPED_PREREQUISITE",
                "Classifier-routed ambiguity cannot authorize graph expansion.",
                severity="warning",
                path=f"intents.{intent}",
                value=intent,
                rule_id="query.router.ambiguity.no_expansion",
            )
            return {
                "router_version": ROUTER_VERSION,
                "status": "clarification",
                "route": route_kind,
                "classifier_calls": classifier_calls,
                "intents": list(intents),
                "subjects": {key: list(value) for key, value in subjects.items()},
                "unresolved_subjects": unresolved_subjects,
                "entity_filters": {
                    key: list(value) for key, value in entity_filters.items()
                },
                "plan": None,
                "fallback": None,
                "clarification": "Confirm that bounded graph traversal is intended.",
                "evidence_policy": evidence_policy,
                "graph_policy": graph_policy,
                "output": output_policy,
                "validation": report.to_dict(),
            }
        except (KeyError, ValueError) as error:
            _add_issue(
                report,
                "CONTRACT_VALUE_INVALID",
                "The requested intent cannot be mapped to a valid executor operation.",
                path=f"intents.{intent}",
                value=str(error),
                rule_id="query.router.intent.operation",
            )
            continue
        operations.extend(sub_operations)
        final_refs.append(final_ref)
        subplans.append(
            {
                "intent": intent,
                "operation_ids": [item["id"] for item in sub_operations],
                "final_operation_id": final_ref,
            }
        )

    combination_count = 0
    final_ref = final_refs[0] if final_refs else ""
    combination: dict[str, Any] = {
        "kind": "single",
        "operation_ids": list(final_refs),
    }
    if len(final_refs) > 1:
        requested_combine = normalized.get(
            "combine",
            (
                "intersection"
                if graph_policy.get("mode") == "comparison_intersection"
                else "union"
            ),
        )
        combine_op = {
            "union": "union_results",
            "intersection": "intersect_results",
            "intersect": "intersect_results",
        }.get(requested_combine)
        result_kinds = {_intent_result_kind(intent) for intent in intents}
        if combine_op is None:
            _add_issue(
                report,
                "CONTRACT_VALUE_INVALID",
                "combine must be union or intersection.",
                path="combine",
                value=requested_combine,
                rule_id="query.router.combine.closed",
            )
        elif len(result_kinds) == 1:
            final_ref = "combine_intents"
            operations.append(
                _operation(combine_op, final_ref, inputs=list(final_refs))
            )
            combination_count += 1
            combination = {
                "kind": combine_op,
                "operation_ids": list(final_refs),
            }
        else:
            final_ref = final_refs[-1]
            combination = {
                "kind": "ordered_presentation",
                "operation_ids": list(final_refs),
            }

    needs_combined_evidence = (
        final_ref
        and (
            "evidence_quotation" in intents
            or output_policy.get("format") == "evidence_excerpts"
        )
        and any(
            intent
            in {"comparison", "agreement_disagreement_contradiction"}
            for intent in intents
        )
    )
    if needs_combined_evidence and combination["kind"] != "ordered_presentation":
        evidence_ref = "combined_evidence"
        operations.append(
            _operation(
                "get_evidence",
                evidence_ref,
                input=final_ref,
                evidence_roles=constraints.get("evidence_roles") or None,
            )
        )
        final_ref = evidence_ref

    if (
        not operations
        or len(operations) > MAX_OPERATIONS
        or combination_count > MAX_COMBINATION_OPERATORS
    ):
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "The composed plan exceeds the operation budget or has no operations.",
            path="operations",
            value={
                "operations": len(operations),
                "combinations": combination_count,
            },
            rule_id="query.router.complexity.operations",
        )

    plan = {
        "plan_version": "5.0",
        "seed": {
            "node_ids": sorted(set(seed_ids) | set(excluded_ids)),
            "origin": "direct_lookup",
        },
        "constraints": constraints,
        "operations": operations,
    }
    executor_validation = _validation_dict(validate_graph_plan(plan))
    if not executor_validation.get("valid", False):
        _add_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            "The graph executor rejected the composed plan.",
            path="plan",
            value={
                "executor_error_count": executor_validation.get(
                    "summary", {}
                ).get("error_count")
            },
            rule_id="query.router.executor.validation",
        )

    return {
        "router_version": ROUTER_VERSION,
        "query_plan_contract_version": QUERY_PLAN_CONTRACT_VERSION,
        "status": "planned" if report.valid else "abstained",
        "route": route_kind,
        "classifier_calls": classifier_calls,
        "intents": list(intents),
        "subjects": {key: list(value) for key, value in subjects.items()},
        "unresolved_subjects": unresolved_subjects,
        "entity_filters": {
            key: list(value) for key, value in entity_filters.items()
        },
        "evidence_policy": evidence_policy,
        "graph_policy": graph_policy,
        "output": output_policy,
        "subplans": subplans,
        "combination": combination,
        "final_operation_id": final_ref or None,
        "plan": plan if report.valid else None,
        "rejected_plan": None,
        "fallback": None,
        "clarification": None,
        "executor_validation": executor_validation,
        "validation": report.to_dict(),
    }


def canonical_query_route_json(result: Mapping[str, Any]) -> str:
    """Serialize a routing result byte-stably."""

    return json.dumps(
        result,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


__all__ = [
    "INTENTS",
    "ROUTER_VERSION",
    "canonical_query_route_json",
    "route_strategy_query",
]
