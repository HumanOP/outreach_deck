#!/usr/bin/env python3
"""Small, dependency-free validators for Company Outreach Studio contracts."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit


STRATEGY_CONTRACT = "5.0"
STRATEGY_CLAIM_TYPES = {"statement", "synthesis", "inference"}
STRATEGY_EVIDENCE_ROLES = {
    "support",
    "counterevidence",
    "qualification",
    "context",
}
STRATEGY_RELATIONSHIP_TYPES = {
    "example_of",
    "anti_example_of",
    "fails_when",
    "qualifies",
    "contradicts",
    "supersedes",
    "related_to",
}
STRATEGY_RESPONSE_STATUSES = {
    "ok",
    "partial",
    "fallback",
    "abstained",
    "clarification",
}
STRATEGY_EXECUTION_KINDS = {"hybrid_retrieval", "graph_plan", "none"}
FORBIDDEN_STRATEGY_SOURCE_FIELDS = {
    "canonical_document",
    "canonical_text",
    "document_html",
    "full_text",
    "raw_html",
    "source_payload",
    "source_text",
    "stored_path",
}
ID_PATTERNS = {
    "library": re.compile(r"^lib_[a-f0-9]+$"),
    "object": re.compile(r"^obj_[a-f0-9]+$"),
    "version": re.compile(r"^ver_[a-f0-9]+$"),
    "evidence": re.compile(r"^evi_[a-f0-9]+$"),
    "anchor": re.compile(r"^anc_[a-f0-9]+$"),
    "revision": re.compile(r"^rev_[a-f0-9]+$"),
    "source": re.compile(r"^src_[a-f0-9]+$"),
    "relationship": re.compile(r"^rel_[a-f0-9]+$"),
    "position": re.compile(r"^pos_[a-f0-9]+$"),
    "thinker": re.compile(r"^thk_[a-f0-9]+$"),
}
LANES = {
    "company-founder",
    "market-competition",
    "product-user",
    "growth-gtm",
    "operations",
    "synthesis",
}
CLAIM_KINDS = {"fact", "assumption", "hypothesis", "unknown"}
CONFIDENCE = {"high", "medium", "low", "unrated"}
GATE_ORDER = ("opportunity_cards", "story_spine", "rendered_montage")
GATE_STATUSES = {"presented", "approved", "revision_requested"}
GATE_EVENT_TYPES = {"presentation", "revision_request", "decision"}
GATE_DECISIONS = {"approved", "rejected"}
CASE_STAGES = (
    "research",
    "synthesis",
    "snapshot",
    "case_init",
    "strategy_retrieval",
    "opportunity_generation",
    "opportunity_presentation",
    "operator_plan",
    "story_spine",
    "artifact_composition",
    "qa_review",
    "final_approval",
)
CASE_STAGE_SET = set(CASE_STAGES)
OPPORTUNITY_DISPOSITIONS = {"candidate", "rejected", "finalist", "selected"}
OPPORTUNITY_CATEGORIES = {
    "growth", "retention", "monetization", "efficiency",
    "positioning", "product", "operational", "strategic",
}
PLAN_STATUSES = {"draft", "active", "superseded"}
STRATEGY_APPLICATION_DISPOSITIONS = {"used", "rejected"}
STATEMENT_CLASSIFICATIONS = {"supported_synthesis", "inference", "hypothesis"}
ARTIFACT_TYPES = {"deck", "two-pager", "montage"}
SEVERITY_LEVELS = {"error", "warning", "info"}


class ContractError(ValueError):
    """Raised when a JSON payload violates a local contract."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stable_id(prefix: str, value: Any, length: int = 20) -> str:
    digest = hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:length]}"


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def load_json(path: str | Path) -> Any:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"cannot read JSON from {path}: {exc}") from exc


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractError(f"{label} must be an object")
    return value


def _exact_keys(
    value: dict[str, Any], required: set[str], optional: set[str], label: str
) -> None:
    missing = sorted(required - value.keys())
    extra = sorted(value.keys() - required - optional)
    if missing:
        raise ContractError(f"{label} is missing: {', '.join(missing)}")
    if extra:
        raise ContractError(f"{label} has unsupported fields: {', '.join(extra)}")


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"{label} must be a non-empty string")
    return value.strip()


def _string_list(
    value: Any,
    label: str,
    *,
    min_items: int = 0,
    max_items: int | None = None,
    unique: bool = False,
) -> list[str]:
    if not isinstance(value, list):
        raise ContractError(f"{label} must be an array")
    result = [_text(item, f"{label} item") for item in value]
    if len(result) < min_items:
        raise ContractError(f"{label} must contain at least {min_items} item(s)")
    if max_items is not None and len(result) > max_items:
        raise ContractError(f"{label} must contain at most {max_items} item(s)")
    if unique and len(result) != len(set(result)):
        raise ContractError(f"{label} must not contain duplicates")
    return result


def _timestamp(value: Any, label: str) -> str:
    text = _text(value, label)
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ContractError(f"{label} must be an ISO-8601 date-time") from exc
    return text


def validate_claim_record(payload: Any) -> dict[str, Any]:
    claim = _object(payload, "claim")
    required = {
        "claim_id",
        "lane",
        "kind",
        "statement",
        "confidence",
        "evidence_ids",
    }
    optional = {
        "company_id",
        "case_id",
        "validation_plan",
        "falsifier",
        "resolution_path",
    }
    _exact_keys(claim, required, optional, "claim")
    _text(claim["claim_id"], "claim.claim_id")
    scope_keys = [key for key in ("company_id", "case_id") if key in claim]
    if len(scope_keys) != 1:
        raise ContractError("claim requires exactly one of company_id or legacy case_id")
    _text(claim[scope_keys[0]], f"claim.{scope_keys[0]}")
    if claim["lane"] not in LANES:
        raise ContractError(f"claim.lane must be one of {sorted(LANES)}")
    if claim["kind"] not in CLAIM_KINDS:
        raise ContractError(f"claim.kind must be one of {sorted(CLAIM_KINDS)}")
    _text(claim["statement"], "claim.statement")
    if claim["confidence"] not in CONFIDENCE:
        raise ContractError(f"claim.confidence must be one of {sorted(CONFIDENCE)}")
    evidence_ids = _string_list(
        claim["evidence_ids"], "claim.evidence_ids", unique=True
    )
    if claim["kind"] == "fact" and not evidence_ids:
        raise ContractError("fact claims require at least one evidence_id")
    required_field = {
        "assumption": "validation_plan",
        "hypothesis": "falsifier",
        "unknown": "resolution_path",
    }.get(claim["kind"])
    if required_field:
        _text(claim.get(required_field), f"claim.{required_field}")
    return claim


def _confidence_number(value: Any, label: str) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError(f"{label} must be a number")
    if not 0 <= value <= 1:
        raise ContractError(f"{label} must be between 0 and 1")
    return value


def _identifier(value: Any, label: str, kind: str) -> str:
    text = _text(value, label)
    if not ID_PATTERNS[kind].fullmatch(text):
        raise ContractError(f"{label} has an invalid {kind} identifier")
    return text


def _integer(value: Any, label: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ContractError(f"{label} must be an integer of at least {minimum}")
    return value


def _plain_string(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ContractError(f"{label} must be a string")
    return value


def _digest(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ContractError(f"{label} must be 64 lowercase hex characters")
    return value


def _boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ContractError(f"{label} must be a boolean")
    return value


def _nullable_plain_string(value: Any, label: str) -> str | None:
    if value is None:
        return None
    return _plain_string(value, label)


def _object_list(value: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ContractError(f"{label} must be an array of objects")
    return value


def _validate_portable_href(
    value: Any,
    unavailable_reason: Any,
    label: str,
    *,
    expected_fragment: str | None = None,
) -> None:
    if value is None:
        _text(unavailable_reason, f"{label}_unavailable_reason")
        return
    href = _text(value, label)
    if unavailable_reason is not None:
        raise ContractError(
            f"{label}_unavailable_reason must be null when {label} is available"
        )
    parsed = urlsplit(href)
    decoded_path = unquote(parsed.path)
    decoded_fragment = unquote(parsed.fragment)
    path = PurePosixPath(decoded_path)
    unsafe = (
        parsed.scheme != ""
        or parsed.netloc != ""
        or parsed.query != ""
        or not decoded_path
        or decoded_path.startswith("/")
        or "\\" in decoded_path
        or ":" in decoded_path
        or "//" in decoded_path
        or any(part in {"", ".", ".."} for part in path.parts)
        or path.suffix.lower() != ".html"
        or not decoded_fragment
    )
    if unsafe:
        raise ContractError(f"{label} must be a safe relative semantic-HTML fragment")
    if expected_fragment is not None and decoded_fragment != expected_fragment:
        raise ContractError(f"{label} fragment must match the evidence start element")


def _reject_forbidden_strategy_payload_fields(value: Any, label: str) -> None:
    if isinstance(value, dict):
        forbidden = sorted(FORBIDDEN_STRATEGY_SOURCE_FIELDS.intersection(value))
        if forbidden:
            raise ContractError(
                f"{label} exposes forbidden source payload fields: {', '.join(forbidden)}"
            )
        if "portable_href" in value:
            expected_fragment = None
            locator = value.get("element_locator")
            if isinstance(locator, dict):
                candidate = locator.get("start_element_id")
                if isinstance(candidate, str) and candidate:
                    expected_fragment = candidate
            elif isinstance(value.get("start_element_id"), str):
                expected_fragment = value["start_element_id"]
            _validate_portable_href(
                value["portable_href"],
                value.get("portable_href_unavailable_reason"),
                f"{label}.portable_href",
                expected_fragment=expected_fragment,
            )
        for key, item in value.items():
            _reject_forbidden_strategy_payload_fields(item, f"{label}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_forbidden_strategy_payload_fields(item, f"{label}[{index}]")


def _validate_validation_report(value: Any, label: str) -> dict[str, Any]:
    report = _object(value, label)
    _exact_keys(
        report,
        {"contract_version", "valid", "summary", "issues"},
        set(),
        label,
    )
    if report["contract_version"] != "1.0":
        raise ContractError(f"{label}.contract_version must be '1.0'")
    _boolean(report["valid"], f"{label}.valid")
    summary = _object(report["summary"], f"{label}.summary")
    _exact_keys(
        summary,
        {"error_count", "warning_count", "info_count"},
        set(),
        f"{label}.summary",
    )
    for field in ("error_count", "warning_count", "info_count"):
        _integer(summary[field], f"{label}.summary.{field}", minimum=0)
    _object_list(report["issues"], f"{label}.issues")
    return report


def _validate_abstention(value: Any, label: str) -> dict[str, Any]:
    abstention = _object(value, label)
    _exact_keys(abstention, {"code", "reason"}, set(), label)
    _text(abstention["code"], f"{label}.code")
    _text(abstention["reason"], f"{label}.reason")
    return abstention


def _validate_graph_constraints(value: Any, label: str) -> dict[str, Any]:
    constraints = _object(value, label)
    string_sets = {
        "node_families",
        "relation_families",
        "relations",
        "relation_allowlist",
        "relation_denylist",
        "version_ids",
        "projection",
        "thinker_ids",
        "thinkers",
        "source_ids",
        "sources",
    }
    claim_sets = {"claim_types", "claim_type"}
    timestamp_fields = {
        "valid_at",
        "as_of",
        "recorded_at_or_before",
        "recorded_as_of",
    }
    confidence_fields = {"min_confidence", "minimum_confidence"}
    integer_fields = {"max_hops", "max_nodes", "max_edges_per_node", "max_paths"}
    boolean_fields = {"require_direct_seed", "require_evidence"}
    allowed = (
        string_sets
        | claim_sets
        | timestamp_fields
        | confidence_fields
        | integer_fields
        | boolean_fields
        | {
            "direction",
            "ontology_release_id",
            "ontology_release",
            "object_version_policy",
            "evidence_roles",
            "evidence_role",
            "required_evidence_roles",
            "cycle_policy",
            "duplicate_path_policy",
        }
    )
    _exact_keys(constraints, set(), allowed, label)
    for field in string_sets:
        if field in constraints:
            _string_list(constraints[field], f"{label}.{field}", unique=True)
    for field in claim_sets:
        if field in constraints:
            values = _string_list(constraints[field], f"{label}.{field}", unique=True)
            if any(item not in STRATEGY_CLAIM_TYPES for item in values):
                raise ContractError(f"{label}.{field} contains an invalid claim type")
    for field in ("evidence_roles", "evidence_role", "required_evidence_roles"):
        if field in constraints:
            values = _string_list(constraints[field], f"{label}.{field}", unique=True)
            if any(item not in STRATEGY_EVIDENCE_ROLES for item in values):
                raise ContractError(f"{label}.{field} contains an invalid evidence role")
    for field in timestamp_fields:
        if field in constraints:
            _timestamp(constraints[field], f"{label}.{field}")
    for field in confidence_fields:
        if field in constraints:
            _confidence_number(constraints[field], f"{label}.{field}")
    for field in integer_fields:
        if field in constraints:
            minimum = 1
            value_number = _integer(constraints[field], f"{label}.{field}", minimum=minimum)
            if field == "max_hops" and value_number > 4:
                raise ContractError(f"{label}.max_hops must be at most 4")
    for field in boolean_fields:
        if field in constraints:
            _boolean(constraints[field], f"{label}.{field}")
    enums = {
        "direction": {"forward", "reverse", "both"},
        "object_version_policy": {"current", "pinned", "all_active"},
        "cycle_policy": {"skip", "abstain"},
        "duplicate_path_policy": {"deduplicate", "preserve"},
    }
    for field, choices in enums.items():
        if field in constraints and constraints[field] not in choices:
            raise ContractError(f"{label}.{field} is invalid")
    for field in ("ontology_release_id", "ontology_release"):
        if field in constraints:
            _text(constraints[field], f"{label}.{field}")
    return constraints


def _validate_graph_query(value: Any, label: str) -> dict[str, Any]:
    graph = _object(value, label)
    subject_fields = {
        "node_ids",
        "object_ids",
        "ontology_term_ids",
        "thinker_ids",
        "source_ids",
        "revision_ids",
    }
    _exact_keys(
        graph,
        set(),
        {
            "intent",
            "intents",
            "subjects",
            *subject_fields,
            "exclude_node_ids",
            "filters",
            "constraints",
            "evidence_policy",
            "graph_policy",
            "output",
            "combine",
        },
        label,
    )
    if "intent" in graph:
        _text(graph["intent"], f"{label}.intent")
    if "intents" in graph:
        _string_list(graph["intents"], f"{label}.intents", unique=True)
    for field in subject_fields | {"exclude_node_ids"}:
        if field in graph:
            _string_list(graph[field], f"{label}.{field}", unique=True)
    if "subjects" in graph:
        subjects = graph["subjects"]
        if isinstance(subjects, dict):
            _exact_keys(
                subjects,
                set(),
                {"free_text", *subject_fields},
                f"{label}.subjects",
            )
            for field, item in subjects.items():
                _string_list(item, f"{label}.subjects.{field}", unique=True)
        elif isinstance(subjects, str):
            _text(subjects, f"{label}.subjects")
        else:
            _string_list(subjects, f"{label}.subjects", unique=True)
    for field in ("filters", "constraints"):
        if field in graph:
            _validate_graph_constraints(graph[field], f"{label}.{field}")
    if "evidence_policy" in graph:
        policy = graph["evidence_policy"]
        if isinstance(policy, str):
            _text(policy, f"{label}.evidence_policy")
        else:
            policy = _object(policy, f"{label}.evidence_policy")
            _exact_keys(
                policy,
                set(),
                {
                    "mode",
                    "counterevidence_required",
                    "qualifications_required",
                    "citation_excerpt_required",
                },
                f"{label}.evidence_policy",
            )
            if "mode" in policy:
                _text(policy["mode"], f"{label}.evidence_policy.mode")
            for field in (
                "counterevidence_required",
                "qualifications_required",
                "citation_excerpt_required",
            ):
                if field in policy:
                    _boolean(policy[field], f"{label}.evidence_policy.{field}")
    if "graph_policy" in graph:
        policy = graph["graph_policy"]
        if isinstance(policy, str):
            _text(policy, f"{label}.graph_policy")
        else:
            policy = _object(policy, f"{label}.graph_policy")
            _exact_keys(policy, set(), {"mode", "max_hops"}, f"{label}.graph_policy")
            if "mode" in policy:
                _text(policy["mode"], f"{label}.graph_policy.mode")
            if "max_hops" in policy:
                hops = _integer(
                    policy["max_hops"], f"{label}.graph_policy.max_hops", minimum=1
                )
                if hops > 4:
                    raise ContractError(f"{label}.graph_policy.max_hops must be at most 4")
    if "output" in graph:
        output = graph["output"]
        if isinstance(output, str):
            _text(output, f"{label}.output")
        else:
            output = _object(output, f"{label}.output")
            _exact_keys(output, set(), {"format", "limit"}, f"{label}.output")
            if "format" in output:
                _text(output["format"], f"{label}.output.format")
            if "limit" in output:
                _integer(output["limit"], f"{label}.output.limit", minimum=1)
    if "combine" in graph and graph["combine"] not in {
        "union",
        "intersection",
        "intersect",
    }:
        raise ContractError(f"{label}.combine is invalid")
    return graph


def _validate_query_route(value: Any, label: str) -> dict[str, Any]:
    route = _object(value, label)
    _exact_keys(
        route,
        {
            "router_version",
            "status",
            "route",
            "classifier_calls",
            "intents",
            "subjects",
            "unresolved_subjects",
            "entity_filters",
            "evidence_policy",
            "graph_policy",
            "output",
            "plan",
            "fallback",
            "clarification",
            "validation",
        },
        {
            "query_plan_contract_version",
            "subplans",
            "combination",
            "final_operation_id",
            "rejected_plan",
            "executor_validation",
        },
        label,
    )
    if route["router_version"] != "5.0":
        raise ContractError(f"{label}.router_version must be '5.0'")
    if "query_plan_contract_version" in route:
        _plain_string(
            route["query_plan_contract_version"],
            f"{label}.query_plan_contract_version",
        )
    if route["status"] not in {
        "planned",
        "fallback",
        "abstained",
        "clarification",
    }:
        raise ContractError(f"{label}.status is invalid")
    if route["route"] not in {"explicit", "lexical", "classifier", "unresolved"}:
        raise ContractError(f"{label}.route is invalid")
    calls = _integer(route["classifier_calls"], f"{label}.classifier_calls", minimum=0)
    if calls > 1:
        raise ContractError(f"{label}.classifier_calls must be at most 1")
    _string_list(route["intents"], f"{label}.intents", unique=True)
    _object(route["subjects"], f"{label}.subjects")
    _string_list(
        route["unresolved_subjects"], f"{label}.unresolved_subjects", unique=True
    )
    for field in ("entity_filters", "evidence_policy", "graph_policy", "output"):
        _object(route[field], f"{label}.{field}")
    for field in ("plan", "fallback"):
        if route[field] is not None:
            _object(route[field], f"{label}.{field}")
    if route["clarification"] is not None:
        _plain_string(route["clarification"], f"{label}.clarification")
    for field in ("rejected_plan",):
        if field in route and route[field] is not None:
            _object(route[field], f"{label}.{field}")
    if "subplans" in route:
        _object_list(route["subplans"], f"{label}.subplans")
    if "combination" in route:
        _object(route["combination"], f"{label}.combination")
    if "final_operation_id" in route and route["final_operation_id"] is not None:
        _plain_string(route["final_operation_id"], f"{label}.final_operation_id")
    if "executor_validation" in route and route["executor_validation"] is not None:
        _validate_validation_report(
            route["executor_validation"], f"{label}.executor_validation"
        )
    _validate_validation_report(route["validation"], f"{label}.validation")
    return route


def _validate_retrieval_candidate(value: Any, label: str) -> None:
    candidate = _object(value, label)
    _exact_keys(
        candidate,
        {"version_id", "final_rank", "final_score", "selected", "exclusion_reason"},
        set(),
        label,
    )
    _text(candidate["version_id"], f"{label}.version_id")
    _integer(candidate["final_rank"], f"{label}.final_rank", minimum=1)
    if isinstance(candidate["final_score"], bool) or not isinstance(
        candidate["final_score"], (int, float)
    ):
        raise ContractError(f"{label}.final_score must be a number")
    _boolean(candidate["selected"], f"{label}.selected")
    _plain_string(candidate["exclusion_reason"], f"{label}.exclusion_reason")


def _validate_retrieval_signal(value: Any, label: str) -> None:
    signal = _object(value, label)
    _exact_keys(
        signal,
        {
            "version_id",
            "signal_type",
            "raw_score",
            "rank",
            "normalized_contribution",
            "details",
        },
        set(),
        label,
    )
    _text(signal["version_id"], f"{label}.version_id")
    _text(signal["signal_type"], f"{label}.signal_type")
    if signal["raw_score"] is not None and (
        isinstance(signal["raw_score"], bool)
        or not isinstance(signal["raw_score"], (int, float))
    ):
        raise ContractError(f"{label}.raw_score must be a number or null")
    if signal["rank"] is not None:
        _integer(signal["rank"], f"{label}.rank", minimum=1)
    if isinstance(signal["normalized_contribution"], bool) or not isinstance(
        signal["normalized_contribution"], (int, float)
    ):
        raise ContractError(f"{label}.normalized_contribution must be a number")
    _object(signal["details"], f"{label}.details")


def _validate_retrieval_path(value: Any, label: str) -> None:
    path = _object(value, label)
    _exact_keys(
        path,
        {
            "object_version_id",
            "path",
            "relationships",
            "hops",
            "contribution",
            "hub_penalty",
        },
        set(),
        label,
    )
    _text(path["object_version_id"], f"{label}.object_version_id")
    _string_list(path["path"], f"{label}.path", unique=True)
    _string_list(path["relationships"], f"{label}.relationships", unique=True)
    _integer(path["hops"], f"{label}.hops", minimum=1)
    for field in ("contribution", "hub_penalty"):
        value_number = path[field]
        if isinstance(value_number, bool) or not isinstance(value_number, (int, float)):
            raise ContractError(f"{label}.{field} must be a number")
        if field == "hub_penalty" and value_number < 0:
            raise ContractError(f"{label}.hub_penalty must be non-negative")


def _validate_graph_operation_result(value: Any, label: str) -> None:
    result = _object(value, label)
    _exact_keys(
        result,
        {"operation_id", "operation", "item_count", "truncated", "items"},
        set(),
        label,
    )
    _text(result["operation_id"], f"{label}.operation_id")
    _text(result["operation"], f"{label}.operation")
    count = _integer(result["item_count"], f"{label}.item_count", minimum=0)
    _boolean(result["truncated"], f"{label}.truncated")
    items = _object_list(result["items"], f"{label}.items")
    if count != len(items):
        raise ContractError(f"{label}.item_count must equal the items length")


def validate_strategy_query(payload: Any) -> dict[str, Any]:
    """Validate the public Strategy Intelligence request contract."""
    request = _object(payload, "strategy query")
    _exact_keys(
        request,
        {"contract_version", "operation", "query"},
        {
            "request_id",
            "context",
            "limit",
            "candidate_limit",
            "trace_mode",
            "as_of",
            "filters",
            "graph_query",
        },
        "strategy query",
    )
    if request["contract_version"] != STRATEGY_CONTRACT:
        raise ContractError("strategy query contract_version must be '5.0'")
    if request["operation"] != "query":
        raise ContractError("strategy query operation must be 'query'")
    _text(request["query"], "strategy query.query")
    if "request_id" in request:
        _text(request["request_id"], "strategy query.request_id")
    if "context" in request:
        _object(request["context"], "strategy query.context")
    for field, maximum in (("limit", 20), ("candidate_limit", 500)):
        if field in request:
            value = request[field]
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
                raise ContractError(
                    f"strategy query.{field} must be an integer from 1 to {maximum}"
                )
    if "trace_mode" in request and request["trace_mode"] not in {
        "ephemeral",
        "debug",
        "bookmark",
    }:
        raise ContractError("strategy query.trace_mode is invalid")
    if "as_of" in request:
        as_of = _object(request["as_of"], "strategy query.as_of")
        _exact_keys(as_of, {"valid_at"}, {"recorded_at"}, "strategy query.as_of")
        _timestamp(as_of["valid_at"], "strategy query.as_of.valid_at")
        if "recorded_at" in as_of:
            _timestamp(as_of["recorded_at"], "strategy query.as_of.recorded_at")
    if "filters" in request:
        filters = _object(request["filters"], "strategy query.filters")
        _exact_keys(
            filters,
            set(),
            {
                "object_types",
                "claim_types",
                "thinker_ids",
                "ontology_term_version_ids",
                "min_confidence",
            },
            "strategy query.filters",
        )
        for field in (
            "object_types",
            "thinker_ids",
            "ontology_term_version_ids",
        ):
            if field in filters:
                _string_list(
                    filters[field],
                    f"strategy query.filters.{field}",
                    unique=True,
                )
        if "claim_types" in filters:
            claim_types = _string_list(
                filters["claim_types"],
                "strategy query.filters.claim_types",
                unique=True,
            )
            if any(value not in STRATEGY_CLAIM_TYPES for value in claim_types):
                raise ContractError(
                    "strategy query.filters.claim_types contains an invalid type"
                )
        if "min_confidence" in filters:
            _confidence_number(
                filters["min_confidence"],
                "strategy query.filters.min_confidence",
            )
    if "graph_query" in request:
        _validate_graph_query(
            request["graph_query"], "strategy query.graph_query"
        )
    return request


def _validate_strategy_card(payload: Any, label: str) -> tuple[str, str]:
    card = _object(payload, label)
    _exact_keys(
        card,
        {
            "version_id",
            "object_id",
            "version_number",
            "object_type",
            "canonical_key",
            "claim_type",
            "title",
            "principle",
            "mechanism",
            "applicability",
            "contraindications",
            "summary",
            "confidence",
            "recorded_at",
            "evidence",
        },
        set(),
        label,
    )
    version_id = _identifier(card["version_id"], f"{label}.version_id", "version")
    object_id = _identifier(card["object_id"], f"{label}.object_id", "object")
    _integer(card["version_number"], f"{label}.version_number", minimum=1)
    for field in ("object_type", "canonical_key", "title", "principle"):
        _text(card[field], f"{label}.{field}")
    if card["claim_type"] not in STRATEGY_CLAIM_TYPES:
        raise ContractError(f"{label}.claim_type is invalid")
    for field in (
        "mechanism",
        "applicability",
        "contraindications",
        "summary",
    ):
        _plain_string(card[field], f"{label}.{field}")
    _confidence_number(card["confidence"], f"{label}.confidence")
    _plain_string(card["recorded_at"], f"{label}.recorded_at")
    evidence = card["evidence"]
    if not isinstance(evidence, list):
        raise ContractError(f"{label}.evidence must be an array")
    anchor_ids: list[str] = []
    for index, raw_evidence in enumerate(evidence):
        evidence_label = f"{label}.evidence[{index}]"
        item = _object(raw_evidence, evidence_label)
        _exact_keys(
            item,
            {
                "evidence_id",
                "anchor_id",
                "source_revision_id",
                "source_id",
                "source_title",
                "structural_node_id",
                "start_char",
                "end_char",
                "element_locator",
                "portable_href",
                "portable_href_unavailable_reason",
                "speaker",
                "timestamp_start",
                "timestamp_end",
                "published_at",
                "source_event_at",
                "evidence_role",
                "exact_excerpt",
                "confidence",
                "note",
            },
            set(),
            evidence_label,
        )
        _identifier(
            item["evidence_id"], f"{evidence_label}.evidence_id", "evidence"
        )
        anchor_ids.append(
            _identifier(item["anchor_id"], f"{evidence_label}.anchor_id", "anchor")
        )
        _identifier(
            item["source_revision_id"],
            f"{evidence_label}.source_revision_id",
            "revision",
        )
        _identifier(item["source_id"], f"{evidence_label}.source_id", "source")
        _text(item["source_title"], f"{evidence_label}.source_title")
        _text(item["structural_node_id"], f"{evidence_label}.structural_node_id")
        start_char = _integer(
            item["start_char"], f"{evidence_label}.start_char", minimum=0
        )
        end_char = _integer(
            item["end_char"], f"{evidence_label}.end_char", minimum=1
        )
        if end_char <= start_char:
            raise ContractError(
                f"{evidence_label}.end_char must be greater than start_char"
            )
        locator = _object(
            item["element_locator"], f"{evidence_label}.element_locator"
        )
        _exact_keys(
            locator,
            {
                "start_element_id",
                "start_element_offset",
                "end_element_id",
                "end_element_offset",
            },
            set(),
            f"{evidence_label}.element_locator",
        )
        for field in ("start_element_id", "end_element_id"):
            _text(locator[field], f"{evidence_label}.element_locator.{field}")
        for field in ("start_element_offset", "end_element_offset"):
            _integer(
                locator[field],
                f"{evidence_label}.element_locator.{field}",
                minimum=0,
            )
        _validate_portable_href(
            item["portable_href"],
            item["portable_href_unavailable_reason"],
            f"{evidence_label}.portable_href",
            expected_fragment=locator["start_element_id"],
        )
        _nullable_plain_string(item["speaker"], f"{evidence_label}.speaker")
        for field in ("timestamp_start", "timestamp_end"):
            value = item[field]
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ContractError(f"{evidence_label}.{field} must be a number or null")
                if value < 0:
                    raise ContractError(f"{evidence_label}.{field} must be non-negative")
        if (
            item["timestamp_start"] is not None
            and item["timestamp_end"] is not None
            and item["timestamp_end"] < item["timestamp_start"]
        ):
            raise ContractError(
                f"{evidence_label}.timestamp_end must not precede timestamp_start"
            )
        for field in ("published_at", "source_event_at"):
            if item[field] is not None:
                _plain_string(item[field], f"{evidence_label}.{field}")
        if item["evidence_role"] not in STRATEGY_EVIDENCE_ROLES:
            raise ContractError(f"{evidence_label}.evidence_role is invalid")
        _text(item["exact_excerpt"], f"{evidence_label}.exact_excerpt")
        _confidence_number(item["confidence"], f"{evidence_label}.confidence")
        _plain_string(item["note"], f"{evidence_label}.note")
    if len(anchor_ids) != len(set(anchor_ids)):
        raise ContractError(f"{label}.evidence anchor_id values must be unique")
    return object_id, version_id


def validate_strategy_response(payload: Any) -> dict[str, Any]:
    """Validate a Strategy Intelligence retrieval response."""
    response = _object(payload, "strategy response")
    _exact_keys(
        response,
        {
            "contract_version",
            "operation",
            "status",
            "execution_kind",
            "hybrid_retrieval_used",
            "query",
            "result_count",
            "results",
            "ranking",
            "library_snapshot",
            "retrieval_trace",
            "query_route",
            "graph_result",
            "validation",
            "abstention",
            "limitations",
        },
        {"request_id"},
        "strategy response",
    )
    if response["contract_version"] != STRATEGY_CONTRACT:
        raise ContractError("strategy response contract_version must be '5.0'")
    if response["operation"] != "query":
        raise ContractError("strategy response operation must be 'query'")
    if response["status"] not in STRATEGY_RESPONSE_STATUSES:
        raise ContractError("strategy response.status is invalid")
    if response["execution_kind"] not in STRATEGY_EXECUTION_KINDS:
        raise ContractError("strategy response.execution_kind is invalid")
    _boolean(
        response["hybrid_retrieval_used"],
        "strategy response.hybrid_retrieval_used",
    )
    if "request_id" in response:
        _text(response["request_id"], "strategy response.request_id")
    _text(response["query"], "strategy response.query")
    count = response["result_count"]
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ContractError(
            "strategy response.result_count must be a non-negative integer"
        )
    results = response["results"]
    if not isinstance(results, list) or len(results) != count:
        raise ContractError(
            "strategy response.result_count must equal the results length"
        )
    object_records = [
        _validate_strategy_card(item, f"strategy response.results[{index}]")
        for index, item in enumerate(results)
    ]
    object_ids = [record[0] for record in object_records]
    version_ids = [record[1] for record in object_records]
    if len(object_ids) != len(set(object_ids)):
        raise ContractError("strategy response object_id values must be unique")
    if len(version_ids) != len(set(version_ids)):
        raise ContractError("strategy response version_id values must be unique")

    ranking = response["ranking"]
    if not isinstance(ranking, list):
        raise ContractError("strategy response.ranking must be an array")
    ranked_version_ids: list[str] = []
    for index, raw_entry in enumerate(ranking):
        label = f"strategy response.ranking[{index}]"
        entry = _object(raw_entry, label)
        _exact_keys(
            entry,
            {"version_id", "mmr_score", "relevance_score", "max_similarity"},
            set(),
            label,
        )
        ranked_version_ids.append(
            _identifier(entry["version_id"], f"{label}.version_id", "version")
        )
        for field in ("mmr_score", "relevance_score"):
            value = entry[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ContractError(f"{label}.{field} must be a number")
        _confidence_number(entry["max_similarity"], f"{label}.max_similarity")
    if len(ranked_version_ids) != len(set(ranked_version_ids)):
        raise ContractError(
            "strategy response ranking version_id values must be unique"
        )
    returned_ranking = [
        version_id for version_id in ranked_version_ids if version_id in set(version_ids)
    ]
    if returned_ranking != version_ids:
        raise ContractError(
            "strategy response ranking must contain returned versions in order"
        )

    snapshot = _object(
        response["library_snapshot"], "strategy response.library_snapshot"
    )
    _exact_keys(
        snapshot,
        {
            "library_id",
            "storage_schema_version",
            "ontology_release_id",
            "snapshot_sha256",
            "generated_at",
        },
        set(),
        "strategy response.library_snapshot",
    )
    _identifier(
        snapshot["library_id"],
        "strategy response.library_snapshot.library_id",
        "library",
    )
    if snapshot["storage_schema_version"] != 5:
        raise ContractError(
            "strategy response storage_schema_version must be 5"
        )
    if snapshot["ontology_release_id"] is not None:
        _text(
            snapshot["ontology_release_id"],
            "strategy response.library_snapshot.ontology_release_id",
        )
    _digest(
        snapshot["snapshot_sha256"],
        "strategy response.library_snapshot.snapshot_sha256",
    )
    _timestamp(
        snapshot["generated_at"],
        "strategy response.library_snapshot.generated_at",
    )

    trace = _object(
        response["retrieval_trace"], "strategy response.retrieval_trace"
    )
    _exact_keys(
        trace,
        {"retrieval_run_id", "persisted", "candidates", "signals", "paths"},
        set(),
        "strategy response.retrieval_trace",
    )
    if trace["retrieval_run_id"] is not None:
        _text(
            trace["retrieval_run_id"],
            "strategy response.retrieval_trace.retrieval_run_id",
        )
    if not isinstance(trace["persisted"], bool):
        raise ContractError(
            "strategy response.retrieval_trace.persisted must be a boolean"
        )
    for field, validator in (
        ("candidates", _validate_retrieval_candidate),
        ("signals", _validate_retrieval_signal),
        ("paths", _validate_retrieval_path),
    ):
        values = _object_list(
            trace[field], f"strategy response.retrieval_trace.{field}"
        )
        for index, item in enumerate(values):
            validator(
                item, f"strategy response.retrieval_trace.{field}[{index}]"
            )
    if response["query_route"] is not None:
        _validate_query_route(
            response["query_route"], "strategy response.query_route"
        )
    if response["graph_result"] is not None:
        graph_result = _object(
            response["graph_result"], "strategy response.graph_result"
        )
        _exact_keys(
            graph_result,
            {
                "contract_version",
                "status",
                "execution_kind",
                "hybrid_retrieval_used",
                "ontology_release_id",
                "operation_results",
                "final_result",
                "budgets",
                "diagnostics",
                "abstention",
                "validation",
            },
            set(),
            "strategy response.graph_result",
        )
        if graph_result["contract_version"] != "5.0":
            raise ContractError(
                "strategy response.graph_result.contract_version must be '5.0'"
            )
        if graph_result["status"] not in {"ok", "partial", "abstained"}:
            raise ContractError("strategy response.graph_result.status is invalid")
        if graph_result["execution_kind"] != "graph_plan":
            raise ContractError(
                "strategy response.graph_result.execution_kind must be 'graph_plan'"
            )
        if graph_result["hybrid_retrieval_used"] is not False:
            raise ContractError(
                "strategy response.graph_result.hybrid_retrieval_used must be false"
            )
        if graph_result["ontology_release_id"] is not None:
            _plain_string(
                graph_result["ontology_release_id"],
                "strategy response.graph_result.ontology_release_id",
            )
        operation_results = _object_list(
            graph_result["operation_results"],
            "strategy response.graph_result.operation_results",
        )
        for index, item in enumerate(operation_results):
            _validate_graph_operation_result(
                item,
                f"strategy response.graph_result.operation_results[{index}]",
            )
        _object_list(
            graph_result["final_result"],
            "strategy response.graph_result.final_result",
        )
        _object(graph_result["budgets"], "strategy response.graph_result.budgets")
        _object_list(
            graph_result["diagnostics"],
            "strategy response.graph_result.diagnostics",
        )
        if graph_result["abstention"] is not None:
            _validate_abstention(
                graph_result["abstention"],
                "strategy response.graph_result.abstention",
            )
        _validate_validation_report(
            graph_result["validation"],
            "strategy response.graph_result.validation",
        )
    if response["validation"] is not None:
        _validate_validation_report(
            response["validation"], "strategy response.validation"
        )
    if response["abstention"] is not None:
        _validate_abstention(
            response["abstention"], "strategy response.abstention"
        )
    _string_list(
        response["limitations"],
        "strategy response.limitations",
        unique=True,
    )
    _reject_forbidden_strategy_payload_fields(
        response, "strategy response"
    )
    return response


def validate_gate_payload(payload: Any) -> dict[str, Any]:
    gate = _object(payload, "gate")
    gate_type = gate.get("gate_type")
    if gate_type not in GATE_ORDER:
        raise ContractError(f"gate.gate_type must be one of {list(GATE_ORDER)}")
    if gate_type == "opportunity_cards":
        _exact_keys(
            gate,
            {"gate_type", "case_id", "cards", "recommended_opportunity_id"},
            set(),
            "opportunity gate",
        )
        _text(gate["case_id"], "opportunity gate.case_id")
        cards = gate["cards"]
        if not isinstance(cards, list) or len(cards) != 3:
            raise ContractError("opportunity gate must contain exactly three cards")
        card_ids: list[str] = []
        for index, raw_card in enumerate(cards):
            label = f"opportunity gate.cards[{index}]"
            card = _object(raw_card, label)
            _exact_keys(
                card,
                {
                    "opportunity_id",
                    "title",
                    "leverage_mechanism",
                    "evidence_strength",
                    "strongest_evidence",
                    "biggest_uncertainty",
                },
                set(),
                label,
            )
            for field in (
                "opportunity_id",
                "title",
                "leverage_mechanism",
                "strongest_evidence",
                "biggest_uncertainty",
            ):
                _text(card[field], f"{label}.{field}")
            if card["evidence_strength"] not in {"strong", "mixed", "thin"}:
                raise ContractError(f"{label}.evidence_strength is invalid")
            card_ids.append(card["opportunity_id"])
        if len(card_ids) != len(set(card_ids)):
            raise ContractError("opportunity card IDs must be unique")
        recommendation = _text(
            gate["recommended_opportunity_id"],
            "opportunity gate.recommended_opportunity_id",
        )
        if recommendation not in card_ids:
            raise ContractError("recommended opportunity must identify one of the three cards")
    elif gate_type == "story_spine":
        _exact_keys(
            gate,
            {"gate_type", "case_id", "format", "titles", "evidence_gaps"},
            set(),
            "story-spine gate",
        )
        _text(gate["case_id"], "story-spine gate.case_id")
        if gate["format"] not in {"deck", "two-pager"}:
            raise ContractError("story-spine gate.format must be deck or two-pager")
        _string_list(
            gate["titles"], "story-spine gate.titles", min_items=2, max_items=15
        )
        _string_list(gate["evidence_gaps"], "story-spine gate.evidence_gaps")
    else:
        _exact_keys(
            gate,
            {
                "gate_type",
                "case_id",
                "artifact_path",
                "montage_path",
                "rendered_pages",
                "blocking_findings",
            },
            set(),
            "rendered-montage gate",
        )
        _text(gate["case_id"], "rendered-montage gate.case_id")
        _text(gate["artifact_path"], "rendered-montage gate.artifact_path")
        _text(gate["montage_path"], "rendered-montage gate.montage_path")
        pages = gate["rendered_pages"]
        findings = gate["blocking_findings"]
        if isinstance(pages, bool) or not isinstance(pages, int) or not 1 <= pages <= 30:
            raise ContractError(
                "rendered-montage gate.rendered_pages must be an integer from 1 to 30"
            )
        if isinstance(findings, bool) or not isinstance(findings, int) or findings < 0:
            raise ContractError(
                "rendered-montage gate.blocking_findings must be a non-negative integer"
            )
    return gate


# ---------------------------------------------------------------------------
# Structured validation report
# ---------------------------------------------------------------------------


class ValidationIssue:
    __slots__ = ("code", "severity", "path", "message", "related_id")

    def __init__(
        self,
        code: str,
        severity: str,
        path: str,
        message: str,
        related_id: str | None = None,
    ):
        self.code = code
        self.severity = severity
        self.path = path
        self.message = message
        self.related_id = related_id

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "path": self.path,
            "message": self.message,
        }
        if self.related_id is not None:
            result["related_id"] = self.related_id
        return result


class ValidationReport:
    """Collects issues in one pass and produces a structured report."""

    def __init__(self) -> None:
        self.issues: list[ValidationIssue] = []

    def error(
        self, code: str, path: str, message: str, related_id: str | None = None
    ) -> None:
        self.issues.append(ValidationIssue(code, "error", path, message, related_id))

    def warning(
        self, code: str, path: str, message: str, related_id: str | None = None
    ) -> None:
        self.issues.append(ValidationIssue(code, "warning", path, message, related_id))

    def info(
        self, code: str, path: str, message: str, related_id: str | None = None
    ) -> None:
        self.issues.append(ValidationIssue(code, "info", path, message, related_id))

    @property
    def valid(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def to_dict(self) -> dict[str, Any]:
        errors = sum(1 for i in self.issues if i.severity == "error")
        warnings = sum(1 for i in self.issues if i.severity == "warning")
        infos = sum(1 for i in self.issues if i.severity == "info")
        return {
            "contract_version": "1.0",
            "valid": self.valid,
            "summary": {
                "error_count": errors,
                "warning_count": warnings,
                "info_count": infos,
            },
            "issues": [issue.to_dict() for issue in self.issues],
        }

    def raise_on_error(self) -> None:
        if not self.valid:
            messages = [
                f"[{i.code}] {i.path}: {i.message}"
                for i in self.issues
                if i.severity == "error"
            ]
            raise ContractError("; ".join(messages))


# ---------------------------------------------------------------------------
# Lane batch validator 
# ---------------------------------------------------------------------------

LANE_BATCH_REQUIRED = {
    "schema_version",
    "company_id",
    "lane",
    "lane_status",
    "sources",
    "revisions",
    "evidence",
    "claims",
    "claim_evidence_links",
}
LANE_BATCH_OPTIONAL = {
    "summary",
    "freshness_records",
    "verification_records",
    "blocked_reason",
}


def validate_lane_batch(payload: Any) -> dict[str, Any]:
    """Validate a complete research-lane submission batch."""
    batch = _object(payload, "lane_batch")
    _exact_keys(batch, LANE_BATCH_REQUIRED, LANE_BATCH_OPTIONAL, "lane_batch")
    if batch["schema_version"] != "lane-batch":
        raise ContractError("lane_batch.schema_version must be 'lane-batch'")
    _text(batch["company_id"], "lane_batch.company_id")
    if batch["lane"] not in LANES:
        raise ContractError(f"lane_batch.lane must be one of {sorted(LANES)}")
    if batch["lane_status"] not in {"complete", "blocked"}:
        raise ContractError("lane_batch.lane_status must be 'complete' or 'blocked'")
    if batch["lane_status"] == "blocked":
        _text(batch.get("blocked_reason"), "lane_batch.blocked_reason")
    if "summary" in batch:
        _text(batch["summary"], "lane_batch.summary")

    # Sources
    sources = batch["sources"]
    if not isinstance(sources, list):
        raise ContractError("lane_batch.sources must be an array")
    source_ids: set[str] = set()
    source_locators: set[str] = set()
    for idx, raw in enumerate(sources):
        label = f"lane_batch.sources[{idx}]"
        src = _object(raw, label)
        _exact_keys(
            src,
            {"source_id", "title", "source_type", "locator"},
            {"publisher", "published_at"},
            label,
        )
        sid = _text(src["source_id"], f"{label}.source_id")
        if sid in source_ids:
            raise ContractError(f"{label}.source_id is a duplicate")
        source_ids.add(sid)
        loc = _text(src["locator"], f"{label}.locator")
        if loc in source_locators:
            raise ContractError(f"{label}.locator is a duplicate")
        source_locators.add(loc)
        _text(src["title"], f"{label}.title")
        _text(src["source_type"], f"{label}.source_type")

    # Revisions
    revisions = batch["revisions"]
    if not isinstance(revisions, list):
        raise ContractError("lane_batch.revisions must be an array")
    revision_ids: set[str] = set()
    for idx, raw in enumerate(revisions):
        label = f"lane_batch.revisions[{idx}]"
        rev = _object(raw, label)
        _exact_keys(
            rev,
            {"revision_id", "source_id", "accessed_at"},
            {"content_sha256", "snapshot_path", "note"},
            label,
        )
        rid = _text(rev["revision_id"], f"{label}.revision_id")
        if rid in revision_ids:
            raise ContractError(f"{label}.revision_id is a duplicate")
        revision_ids.add(rid)
        if rev["source_id"] not in source_ids:
            raise ContractError(f"{label}.source_id references an unknown source")
        _text(rev["accessed_at"], f"{label}.accessed_at")

    # Evidence
    evidence = batch["evidence"]
    if not isinstance(evidence, list):
        raise ContractError("lane_batch.evidence must be an array")
    evidence_ids: set[str] = set()
    for idx, raw in enumerate(evidence):
        label = f"lane_batch.evidence[{idx}]"
        evi = _object(raw, label)
        _exact_keys(
            evi,
            {"evidence_id", "revision_id", "locator", "excerpt", "observation", "observed_at"},
            set(),
            label,
        )
        eid = _text(evi["evidence_id"], f"{label}.evidence_id")
        if eid in evidence_ids:
            raise ContractError(f"{label}.evidence_id is a duplicate")
        evidence_ids.add(eid)
        if evi["revision_id"] not in revision_ids:
            raise ContractError(f"{label}.revision_id references an unknown revision")
        _text(evi["locator"], f"{label}.locator")
        _text(evi["excerpt"], f"{label}.excerpt")
        _text(evi["observation"], f"{label}.observation")
        _text(evi["observed_at"], f"{label}.observed_at")

    # Claims
    claims = batch["claims"]
    if not isinstance(claims, list):
        raise ContractError("lane_batch.claims must be an array")
    claim_ids: set[str] = set()
    for idx, raw in enumerate(claims):
        label = f"lane_batch.claims[{idx}]"
        claim = _object(raw, label)
        _exact_keys(
            claim,
            {"claim_id", "kind", "statement", "confidence"},
            {"validation_plan", "falsifier", "resolution_path"},
            label,
        )
        cid = _text(claim["claim_id"], f"{label}.claim_id")
        if cid in claim_ids:
            raise ContractError(f"{label}.claim_id is a duplicate")
        claim_ids.add(cid)
        if claim["kind"] not in CLAIM_KINDS:
            raise ContractError(f"{label}.kind must be one of {sorted(CLAIM_KINDS)}")
        _text(claim["statement"], f"{label}.statement")
        if claim["confidence"] not in CONFIDENCE:
            raise ContractError(f"{label}.confidence must be one of {sorted(CONFIDENCE)}")
        required_field = {
            "assumption": "validation_plan",
            "hypothesis": "falsifier",
            "unknown": "resolution_path",
        }.get(claim["kind"])
        if required_field:
            _text(claim.get(required_field), f"{label}.{required_field}")

    # Claim-evidence links
    links = batch["claim_evidence_links"]
    if not isinstance(links, list):
        raise ContractError("lane_batch.claim_evidence_links must be an array")
    linked_claims: set[str] = set()
    for idx, raw in enumerate(links):
        label = f"lane_batch.claim_evidence_links[{idx}]"
        link = _object(raw, label)
        _exact_keys(link, {"claim_id", "evidence_id"}, set(), label)
        if link["claim_id"] not in claim_ids:
            raise ContractError(f"{label}.claim_id references an unknown claim")
        if link["evidence_id"] not in evidence_ids:
            raise ContractError(f"{label}.evidence_id references an unknown evidence")
        linked_claims.add(link["claim_id"])

    # Fact claims must have evidence
    for idx, raw in enumerate(claims):
        claim = raw
        if claim["kind"] == "fact" and claim["claim_id"] not in linked_claims:
            raise ContractError(
                f"lane_batch.claims[{idx}] is a fact without supporting evidence"
            )

    # Freshness records
    if "freshness_records" in batch:
        for idx, raw in enumerate(batch["freshness_records"]):
            label = f"lane_batch.freshness_records[{idx}]"
            rec = _object(raw, label)
            _exact_keys(
                rec,
                {"freshness_id", "subject_type", "subject_id", "status", "checked_at"},
                {"expires_at", "note"},
                label,
            )
            _text(rec["freshness_id"], f"{label}.freshness_id")
            _text(rec["subject_type"], f"{label}.subject_type")
            _text(rec["subject_id"], f"{label}.subject_id")
            if rec["status"] not in {"fresh", "stale", "unknown"}:
                raise ContractError(f"{label}.status is invalid")
            _text(rec["checked_at"], f"{label}.checked_at")

    # Verification records
    if "verification_records" in batch:
        for idx, raw in enumerate(batch["verification_records"]):
            label = f"lane_batch.verification_records[{idx}]"
            rec = _object(raw, label)
            _exact_keys(
                rec,
                {"verification_id", "subject_type", "subject_id", "status", "method", "verified_at"},
                {"note"},
                label,
            )
            _text(rec["verification_id"], f"{label}.verification_id")
            _text(rec["subject_type"], f"{label}.subject_type")
            _text(rec["subject_id"], f"{label}.subject_id")
            if rec["status"] not in {"verified", "disputed", "unverified"}:
                raise ContractError(f"{label}.status is invalid")
            _text(rec["method"], f"{label}.method")
            _text(rec["verified_at"], f"{label}.verified_at")

    return batch


# ---------------------------------------------------------------------------
# Opportunity validator 
# ---------------------------------------------------------------------------

OPPORTUNITY_REQUIRED = {
    "schema_version",
    "opportunity_id",
    "case_id",
    "title",
    "category",
    "tension",
    "leverage_mechanism",
    "why_now",
    "expected_impact",
    "difficulty",
    "founder_alignment",
    "novelty",
    "demonstrability",
    "trade_off",
    "evidence_strength",
    "biggest_uncertainty",
    "specificity_reasoning",
    "nearest_alternative",
    "kill_test_result",
    "kill_test_rationale",
    "disposition",
    "evidence_ids",
}
OPPORTUNITY_OPTIONAL = {
    "rejection_reason",
    "strongest_evidence_id",
    "created_at",
    "version",
}


def validate_opportunity(payload: Any) -> dict[str, Any]:
    """Validate a complete opportunity record."""
    opp = _object(payload, "opportunity")
    _exact_keys(opp, OPPORTUNITY_REQUIRED, OPPORTUNITY_OPTIONAL, "opportunity")
    if opp["schema_version"] != "opportunity":
        raise ContractError("opportunity.schema_version must be 'opportunity'")
    _text(opp["opportunity_id"], "opportunity.opportunity_id")
    _text(opp["case_id"], "opportunity.case_id")
    _text(opp["title"], "opportunity.title")
    if opp["category"] not in OPPORTUNITY_CATEGORIES:
        raise ContractError(f"opportunity.category must be one of {sorted(OPPORTUNITY_CATEGORIES)}")
    _text(opp["tension"], "opportunity.tension")
    _text(opp["leverage_mechanism"], "opportunity.leverage_mechanism")
    _text(opp["why_now"], "opportunity.why_now")
    _text(opp["expected_impact"], "opportunity.expected_impact")
    if opp["difficulty"] not in {"low", "medium", "high", "very_high"}:
        raise ContractError("opportunity.difficulty must be low, medium, high, or very_high")
    _text(opp["founder_alignment"], "opportunity.founder_alignment")
    _text(opp["novelty"], "opportunity.novelty")
    _text(opp["demonstrability"], "opportunity.demonstrability")
    _text(opp["trade_off"], "opportunity.trade_off")
    if opp["evidence_strength"] not in {"strong", "mixed", "thin"}:
        raise ContractError("opportunity.evidence_strength must be strong, mixed, or thin")
    _text(opp["biggest_uncertainty"], "opportunity.biggest_uncertainty")
    _text(opp["specificity_reasoning"], "opportunity.specificity_reasoning")
    _text(opp["nearest_alternative"], "opportunity.nearest_alternative")
    _text(opp["kill_test_result"], "opportunity.kill_test_result")
    _text(opp["kill_test_rationale"], "opportunity.kill_test_rationale")
    if opp["disposition"] not in OPPORTUNITY_DISPOSITIONS:
        raise ContractError(f"opportunity.disposition must be one of {sorted(OPPORTUNITY_DISPOSITIONS)}")
    if opp["disposition"] == "rejected":
        _text(opp.get("rejection_reason"), "opportunity.rejection_reason")
    evidence_ids = _string_list(opp["evidence_ids"], "opportunity.evidence_ids", min_items=1, unique=True)
    if "strongest_evidence_id" in opp:
        strongest = _text(opp["strongest_evidence_id"], "opportunity.strongest_evidence_id")
        if strongest not in evidence_ids:
            raise ContractError("opportunity.strongest_evidence_id must be in evidence_ids")
    if "created_at" in opp:
        _text(opp["created_at"], "opportunity.created_at")
    if "version" in opp:
        _integer(opp["version"], "opportunity.version", minimum=1)
    return opp


# ---------------------------------------------------------------------------
# Operator plan validator 
# ---------------------------------------------------------------------------

OPERATOR_PLAN_REQUIRED = {
    "schema_version",
    "plan_id",
    "case_id",
    "opportunity_id",
    "snapshot_id",
    "intended_outcome",
    "leading_indicators",
    "lagging_indicators",
    "decisions",
    "phases",
    "experiments",
    "success_criteria",
    "stop_conditions",
    "risks",
    "status",
}
OPERATOR_PLAN_OPTIONAL = {
    "dependencies",
    "ownership",
    "evidence_links",
    "strategy_application_links",
    "inference_labels",
    "version",
    "created_at",
    "superseded_by",
}


def validate_operator_plan(payload: Any) -> dict[str, Any]:
    """Validate a structured operator-plan record."""
    plan = _object(payload, "operator_plan")
    _exact_keys(plan, OPERATOR_PLAN_REQUIRED, OPERATOR_PLAN_OPTIONAL, "operator_plan")
    if plan["schema_version"] != "operator-plan":
        raise ContractError("operator_plan.schema_version must be 'operator-plan'")
    _text(plan["plan_id"], "operator_plan.plan_id")
    _text(plan["case_id"], "operator_plan.case_id")
    _text(plan["opportunity_id"], "operator_plan.opportunity_id")
    _text(plan["snapshot_id"], "operator_plan.snapshot_id")
    _text(plan["intended_outcome"], "operator_plan.intended_outcome")
    _string_list(plan["leading_indicators"], "operator_plan.leading_indicators", min_items=1)
    _string_list(plan["lagging_indicators"], "operator_plan.lagging_indicators", min_items=1)
    # Decisions
    decisions = plan["decisions"]
    if not isinstance(decisions, list) or not decisions:
        raise ContractError("operator_plan.decisions must be a non-empty array")
    for idx, dec in enumerate(decisions):
        label = f"operator_plan.decisions[{idx}]"
        item = _object(dec, label)
        _exact_keys(item, {"decision_id", "description"}, {"rationale", "reversible"}, label)
        _text(item["decision_id"], f"{label}.decision_id")
        _text(item["description"], f"{label}.description")
    # Phases
    phases = plan["phases"]
    if not isinstance(phases, list) or not phases:
        raise ContractError("operator_plan.phases must be a non-empty array")
    for idx, phase in enumerate(phases):
        label = f"operator_plan.phases[{idx}]"
        item = _object(phase, label)
        _exact_keys(item, {"phase_id", "name", "objectives"}, {"timeline"}, label)
        _text(item["phase_id"], f"{label}.phase_id")
        _text(item["name"], f"{label}.name")
        _string_list(item["objectives"], f"{label}.objectives", min_items=1)
    # Experiments
    experiments = plan["experiments"]
    if not isinstance(experiments, list):
        raise ContractError("operator_plan.experiments must be an array")
    for idx, exp in enumerate(experiments):
        label = f"operator_plan.experiments[{idx}]"
        item = _object(exp, label)
        _exact_keys(
            item,
            {"experiment_id", "hypothesis", "method", "success_metric"},
            {"stop_metric"},
            label,
        )
        _text(item["experiment_id"], f"{label}.experiment_id")
        _text(item["hypothesis"], f"{label}.hypothesis")
        _text(item["method"], f"{label}.method")
        _text(item["success_metric"], f"{label}.success_metric")
    _string_list(plan["success_criteria"], "operator_plan.success_criteria", min_items=1)
    _string_list(plan["stop_conditions"], "operator_plan.stop_conditions", min_items=1)
    # Risks
    risks = plan["risks"]
    if not isinstance(risks, list):
        raise ContractError("operator_plan.risks must be an array")
    for idx, risk in enumerate(risks):
        label = f"operator_plan.risks[{idx}]"
        item = _object(risk, label)
        _exact_keys(item, {"risk_id", "description", "mitigation"}, {"severity"}, label)
        _text(item["risk_id"], f"{label}.risk_id")
        _text(item["description"], f"{label}.description")
        _text(item["mitigation"], f"{label}.mitigation")
    if plan["status"] not in PLAN_STATUSES:
        raise ContractError(f"operator_plan.status must be one of {sorted(PLAN_STATUSES)}")
    # Optional fields
    if "dependencies" in plan:
        _string_list(plan["dependencies"], "operator_plan.dependencies")
    if "ownership" in plan:
        _object(plan["ownership"], "operator_plan.ownership")
    if "evidence_links" in plan:
        _string_list(plan["evidence_links"], "operator_plan.evidence_links", unique=True)
    if "strategy_application_links" in plan:
        _string_list(plan["strategy_application_links"], "operator_plan.strategy_application_links", unique=True)
    if "inference_labels" in plan:
        _string_list(plan["inference_labels"], "operator_plan.inference_labels")
    if "version" in plan:
        _integer(plan["version"], "operator_plan.version", minimum=1)
    if "created_at" in plan:
        _text(plan["created_at"], "operator_plan.created_at")
    if "superseded_by" in plan:
        _text(plan["superseded_by"], "operator_plan.superseded_by")
    return plan


# ---------------------------------------------------------------------------
# Gate event validator 
# ---------------------------------------------------------------------------

GATE_EVENT_REQUIRED = {
    "schema_version",
    "event_id",
    "event_type",
    "gate_type",
    "case_id",
    "timestamp",
}
GATE_EVENT_OPTIONAL = {
    "payload_json",
    "payload_sha256",
    "referenced_ids",
    "decision",
    "presentation_event_id",
    "reason",
}


def validate_gate_event(payload: Any) -> dict[str, Any]:
    """Validate an immutable gate event record."""
    event = _object(payload, "gate_event")
    _exact_keys(event, GATE_EVENT_REQUIRED, GATE_EVENT_OPTIONAL, "gate_event")
    if event["schema_version"] != "gate-event":
        raise ContractError("gate_event.schema_version must be 'gate-event'")
    _text(event["event_id"], "gate_event.event_id")
    if event["event_type"] not in GATE_EVENT_TYPES:
        raise ContractError(f"gate_event.event_type must be one of {sorted(GATE_EVENT_TYPES)}")
    if event["gate_type"] not in set(GATE_ORDER):
        raise ContractError(f"gate_event.gate_type must be one of {list(GATE_ORDER)}")
    _text(event["case_id"], "gate_event.case_id")
    _text(event["timestamp"], "gate_event.timestamp")

    if event["event_type"] == "presentation":
        _text(event.get("payload_json"), "gate_event.payload_json")
        _digest(event.get("payload_sha256"), "gate_event.payload_sha256")
        if "referenced_ids" in event:
            _string_list(event["referenced_ids"], "gate_event.referenced_ids", unique=True)
    elif event["event_type"] == "decision":
        _text(event.get("presentation_event_id"), "gate_event.presentation_event_id")
        if event.get("decision") not in GATE_DECISIONS:
            raise ContractError(f"gate_event.decision must be one of {sorted(GATE_DECISIONS)}")
    elif event["event_type"] == "revision_request":
        _text(event.get("presentation_event_id"), "gate_event.presentation_event_id")
        _text(event.get("reason"), "gate_event.reason")
    return event


# ---------------------------------------------------------------------------
# Strategy application validator 
# ---------------------------------------------------------------------------

STRATEGY_APPLICATION_REQUIRED = {
    "schema_version",
    "application_id",
    "case_id",
    "request_id",
    "object_id",
    "version_id",
    "rank",
    "confidence",
    "disposition",
    "rationale",
    "statement_classification",
}
STRATEGY_APPLICATION_OPTIONAL = {
    "applicability_assessment",
    "contraindication_assessment",
    "relationship_assessment",
    "linked_opportunity_ids",
    "linked_plan_ids",
    "created_at",
}


def validate_strategy_application(payload: Any) -> dict[str, Any]:
    """Validate a strategy application record."""
    app = _object(payload, "strategy_application")
    _exact_keys(app, STRATEGY_APPLICATION_REQUIRED, STRATEGY_APPLICATION_OPTIONAL, "strategy_application")
    if app["schema_version"] != "strategy-application":
        raise ContractError("strategy_application.schema_version must be 'strategy-application'")
    _text(app["application_id"], "strategy_application.application_id")
    _text(app["case_id"], "strategy_application.case_id")
    _text(app["request_id"], "strategy_application.request_id")
    _text(app["object_id"], "strategy_application.object_id")
    _text(app["version_id"], "strategy_application.version_id")
    _integer(app["rank"], "strategy_application.rank", minimum=1)
    _confidence_number(app["confidence"], "strategy_application.confidence")
    if app["disposition"] not in STRATEGY_APPLICATION_DISPOSITIONS:
        raise ContractError(
            f"strategy_application.disposition must be one of {sorted(STRATEGY_APPLICATION_DISPOSITIONS)}"
        )
    _text(app["rationale"], "strategy_application.rationale")
    if app["statement_classification"] not in STATEMENT_CLASSIFICATIONS:
        raise ContractError(
            f"strategy_application.statement_classification must be one of {sorted(STATEMENT_CLASSIFICATIONS)}"
        )
    if "applicability_assessment" in app:
        _text(app["applicability_assessment"], "strategy_application.applicability_assessment")
    if "contraindication_assessment" in app:
        _text(app["contraindication_assessment"], "strategy_application.contraindication_assessment")
    if "relationship_assessment" in app:
        _text(app["relationship_assessment"], "strategy_application.relationship_assessment")
    if "linked_opportunity_ids" in app:
        _string_list(app["linked_opportunity_ids"], "strategy_application.linked_opportunity_ids", unique=True)
    if "linked_plan_ids" in app:
        _string_list(app["linked_plan_ids"], "strategy_application.linked_plan_ids", unique=True)
    if "created_at" in app:
        _text(app["created_at"], "strategy_application.created_at")
    return app


# ---------------------------------------------------------------------------
# Artifact registration validator 
# ---------------------------------------------------------------------------

ARTIFACT_REGISTRATION_REQUIRED = {
    "schema_version",
    "artifact_id",
    "case_id",
    "artifact_type",
    "path",
    "sha256",
    "size_bytes",
}
ARTIFACT_REGISTRATION_OPTIONAL = {
    "media_type",
    "page_count",
    "operator_plan_id",
    "story_spine_version",
    "created_at",
}


def validate_artifact_registration(payload: Any) -> dict[str, Any]:
    """Validate an artifact registration record."""
    reg = _object(payload, "artifact_registration")
    _exact_keys(reg, ARTIFACT_REGISTRATION_REQUIRED, ARTIFACT_REGISTRATION_OPTIONAL, "artifact_registration")
    if reg["schema_version"] != "artifact-registration":
        raise ContractError("artifact_registration.schema_version must be 'artifact-registration'")
    _text(reg["artifact_id"], "artifact_registration.artifact_id")
    _text(reg["case_id"], "artifact_registration.case_id")
    if reg["artifact_type"] not in ARTIFACT_TYPES:
        raise ContractError(f"artifact_registration.artifact_type must be one of {sorted(ARTIFACT_TYPES)}")
    _text(reg["path"], "artifact_registration.path")
    _digest(reg["sha256"], "artifact_registration.sha256")
    _integer(reg["size_bytes"], "artifact_registration.size_bytes", minimum=1)
    if "media_type" in reg:
        _text(reg["media_type"], "artifact_registration.media_type")
    if "page_count" in reg:
        _integer(reg["page_count"], "artifact_registration.page_count", minimum=1)
    if "operator_plan_id" in reg:
        _text(reg["operator_plan_id"], "artifact_registration.operator_plan_id")
    if "story_spine_version" in reg:
        _text(reg["story_spine_version"], "artifact_registration.story_spine_version")
    if "created_at" in reg:
        _text(reg["created_at"], "artifact_registration.created_at")
    return reg
