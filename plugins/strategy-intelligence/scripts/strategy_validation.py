"""Deterministic validation reports and proposal-envelope validation."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, MutableSequence, Sequence

from strategy_contracts import (
    ASSESSMENT_STATES,
    CLAIM_TYPES,
    PROPOSAL_KINDS,
    PROPOSAL_SCHEMA_FILENAMES,
    PROPOSAL_SCHEMA_VERSION,
    VALIDATION_ISSUE_CODES,
    VALIDATION_REPORT_VERSION,
    VALIDATION_SEVERITIES,
    proposal_payload_schema,
)
from strategy_relation_semantics import (
    RELATION_FAMILIES,
    get_relation,
    validate_stored_relation_assertion,
)


_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
_SENSITIVE_PATH_PARTS = {
    "api_key",
    "authorization",
    "credential",
    "password",
    "secret",
    "token",
}
_MAX_ISSUE_VALUE_LENGTH = 240


def _canonical_json_value(value: Any) -> Any:
    """Return a deterministic, strict-JSON representation of any Python value."""

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, Mapping):
        items = [
            (_canonical_fingerprint(key), str(key), _canonical_json_value(item))
            for key, item in value.items()
        ]
        items.sort(key=lambda row: (row[0], row[1]))
        result: dict[str, Any] = {}
        for _fingerprint, rendered_key, item in items:
            unique_key = rendered_key
            suffix = 2
            while unique_key in result:
                unique_key = f"{rendered_key}#{suffix}"
                suffix += 1
            result[unique_key] = item
        return result
    if isinstance(value, (list, tuple)):
        return [_canonical_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [_canonical_json_value(item) for item in value]
        return sorted(items, key=_canonical_fingerprint)
    return f"<{type(value).__module__}.{type(value).__qualname__}>"


def _canonical_fingerprint(value: Any) -> str:
    return json.dumps(
        _canonical_json_value(value),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def _is_strict_json_value(value: Any) -> bool:
    if value is None or isinstance(value, (str, bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(_is_strict_json_value(item) for item in value)
    if isinstance(value, Mapping):
        return all(
            isinstance(key, str) and _is_strict_json_value(item)
            for key, item in value.items()
        )
    return False


def _safe_value(value: Any, path: str) -> Any:
    parts = {
        part.lower().replace("-", "_")
        for part in path.replace("[", ".").replace("]", "").split(".")
        if part
    }
    if any(
        part in _SENSITIVE_PATH_PARTS
        or any(
            part.endswith(f"_{sensitive}")
            for sensitive in _SENSITIVE_PATH_PARTS
        )
        for part in parts
    ):
        return "[REDACTED]"
    try:
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        json_native = True
    except (TypeError, ValueError):
        json_native = False
    safe_value = _canonical_json_value(value)
    rendered = json.dumps(
        safe_value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    if len(rendered) <= _MAX_ISSUE_VALUE_LENGTH:
        return safe_value if json_native else rendered
    return rendered[: _MAX_ISSUE_VALUE_LENGTH - 1] + "…"


@dataclass(frozen=True)
class ValidationIssue:
    """One stable, machine-readable validation finding."""

    code: str
    severity: str = "error"
    entity_kind: str = ""
    entity_id: str = ""
    path: str = ""
    value: Any = None
    rule_id: str = ""
    message: str = ""
    evidence_anchor_ids: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.code not in VALIDATION_ISSUE_CODES:
            raise ValueError(f"unregistered validation issue code: {self.code}")
        if self.severity not in VALIDATION_SEVERITIES:
            raise ValueError(f"unsupported validation severity: {self.severity}")
        object.__setattr__(
            self,
            "evidence_anchor_ids",
            tuple(sorted(set(self.evidence_anchor_ids))),
        )
        object.__setattr__(self, "value", _safe_value(self.value, self.path))

    def sort_key(self) -> tuple[Any, ...]:
        return (
            _SEVERITY_ORDER[self.severity],
            self.entity_kind,
            self.entity_id,
            self.path,
            self.code,
            self.rule_id,
            self.message,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "entity_kind": self.entity_kind,
            "entity_id": self.entity_id,
            "path": self.path,
            "value": self.value,
            "rule_id": self.rule_id,
            "message": self.message,
            "evidence_anchor_ids": list(self.evidence_anchor_ids),
        }


class ValidationReport:
    """Mutable accumulator with a deterministic immutable output view."""

    def __init__(self, issues: Iterable[ValidationIssue] = ()) -> None:
        self._issues: list[ValidationIssue] = list(issues)

    def add(
        self,
        code: str,
        *,
        severity: str = "error",
        entity_kind: str = "",
        entity_id: str = "",
        path: str = "",
        value: Any = None,
        rule_id: str = "",
        message: str = "",
        evidence_anchor_ids: Sequence[str] = (),
    ) -> ValidationIssue:
        issue = ValidationIssue(
            code=code,
            severity=severity,
            entity_kind=entity_kind,
            entity_id=entity_id,
            path=path,
            value=value,
            rule_id=rule_id,
            message=message,
            evidence_anchor_ids=tuple(evidence_anchor_ids),
        )
        self._issues.append(issue)
        return issue

    def extend(self, issues: Iterable[ValidationIssue]) -> None:
        self._issues.extend(issues)

    @property
    def issues(self) -> tuple[ValidationIssue, ...]:
        return tuple(sorted(self._issues, key=ValidationIssue.sort_key))

    @property
    def valid(self) -> bool:
        return not any(issue.severity == "error" for issue in self._issues)

    def to_dict(self) -> dict[str, Any]:
        ordered = self.issues
        return {
            "contract_version": VALIDATION_REPORT_VERSION,
            "valid": self.valid,
            "summary": {
                "error_count": sum(i.severity == "error" for i in ordered),
                "warning_count": sum(i.severity == "warning" for i in ordered),
                "info_count": sum(i.severity == "info" for i in ordered),
            },
            "issues": [issue.to_dict() for issue in ordered],
        }

    def raise_for_errors(self) -> None:
        if not self.valid:
            raise StrategyValidationError(self)


class StrategyValidationError(ValueError):
    """Mutation-boundary adapter retaining the complete validation report."""

    def __init__(self, report: ValidationReport) -> None:
        self.report = report
        super().__init__(
            json.dumps(
                report.to_dict(),
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )


def validate_canonical_relation(
    *,
    family: str,
    relation_name: str,
    source_domain: str,
    target_domain: str,
    source_id: str,
    target_id: str,
    claim_type: str,
    direction: str = "forward",
    source_release_id: str | None = None,
    target_release_id: str | None = None,
    source_retired: bool = False,
    target_retired: bool = False,
    evidence_anchor_ids: Sequence[str] = (),
    missing_evidence_anchor_ids: Sequence[str] = (),
    conflict_rule_ids: Sequence[str] = (),
    hierarchy_cycle: bool = False,
    entity_kind: str = "relationship",
    entity_id: str = "",
) -> ValidationReport:
    """Validate one canonical write through the central relation registry.

    This function is deliberately storage-agnostic. Canonical writers resolve
    endpoint lifecycle/release state and evidence existence, then provide those
    facts here so every surface emits the same deterministic report.
    """

    report = ValidationReport()
    if claim_type not in CLAIM_TYPES:
        report.add(
            "RELATION_CLAIM_TYPE_INVALID",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path="claim_type",
            value=claim_type,
            rule_id="relation.registry.claim_type",
            message="Claim type is not registered.",
            evidence_anchor_ids=evidence_anchor_ids,
        )
    if family not in RELATION_FAMILIES:
        report.add(
            "RELATION_TYPE_UNSUPPORTED",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path="family",
            value=family,
            rule_id="relation.registry.family",
            message="Relation family is not registered.",
        )
        return report
    try:
        relation = get_relation(family, relation_name)
    except KeyError:
        report.add(
            "RELATION_TYPE_UNSUPPORTED",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path="relationship_type",
            value=relation_name,
            rule_id="relation.registry.name",
            message="Relation name is not registered for this family.",
        )
        return report

    for violation in validate_stored_relation_assertion(
        family,
        relation_name,
        source_domain=source_domain,
        target_domain=target_domain,
        source_id=source_id,
        target_id=target_id,
        direction=direction,
        source_release_id=source_release_id,
        target_release_id=target_release_id,
        source_retired=source_retired,
        target_retired=target_retired,
        evidence_anchor_ids=evidence_anchor_ids,
    ):
        report.add(
            violation.code,
            entity_kind=entity_kind,
            entity_id=entity_id,
            path=violation.field,
            value=relation_name,
            rule_id=f"{family}.{relation_name}.write",
            message=violation.reason,
            evidence_anchor_ids=evidence_anchor_ids,
        )
    if claim_type in CLAIM_TYPES and claim_type not in relation.allowed_claim_types:
        report.add(
            "RELATION_CLAIM_TYPE_INVALID",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path="claim_type",
            value=claim_type,
            rule_id=f"{family}.{relation_name}.claim_type",
            message="Claim type is not allowed by the relation registry.",
            evidence_anchor_ids=evidence_anchor_ids,
        )
    for anchor_id in sorted(set(missing_evidence_anchor_ids)):
        report.add(
            "RELATION_EVIDENCE_INVALID",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path="evidence_anchor_ids",
            value=anchor_id,
            rule_id=f"{family}.{relation_name}.evidence",
            message="Evidence anchor does not exist.",
            evidence_anchor_ids=(anchor_id,),
        )
    for rule_id in sorted(set(conflict_rule_ids)):
        report.add(
            "RELATION_CONFLICT_INVALID",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path="relationship_type",
            value=relation_name,
            rule_id=rule_id,
            message="The asserted relation conflicts with an existing canonical relation.",
            evidence_anchor_ids=evidence_anchor_ids,
        )
    if hierarchy_cycle:
        report.add(
            "RELATION_HIERARCHY_CYCLE",
            entity_kind=entity_kind,
            entity_id=entity_id,
            path="endpoints",
            value={"source_id": source_id, "target_id": target_id},
            rule_id=f"{family}.{relation_name}.acyclic",
            message="The asserted hierarchy relation would create a cycle.",
            evidence_anchor_ids=evidence_anchor_ids,
        )
    return report


def _is_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return False


def _expected_types(schema: Mapping[str, Any]) -> tuple[str, ...]:
    expected = schema.get("type")
    if isinstance(expected, str):
        return (expected,)
    if isinstance(expected, list) and all(isinstance(item, str) for item in expected):
        return tuple(expected)
    return ()


def _field_issue(
    report: ValidationReport,
    code: str,
    *,
    path: str,
    value: Any,
    message: str,
    entity_id: str = "",
    rule_id: str = "proposal.contract",
) -> None:
    report.add(
        code,
        entity_kind="proposal_batch",
        entity_id=entity_id,
        path=path,
        value=value,
        rule_id=rule_id,
        message=message,
    )


def _resolve_ref(
    ref: str, schemas: Mapping[str, Mapping[str, Any]]
) -> Mapping[str, Any]:
    try:
        return schemas[ref]
    except KeyError as exc:
        raise ValueError(f"unresolved schema reference: {ref}") from exc


def _validate_schema(
    value: Any,
    schema: Mapping[str, Any],
    *,
    path: str,
    report: ValidationReport,
    schemas: Mapping[str, Mapping[str, Any]],
    entity_id: str,
) -> None:
    if "$ref" in schema:
        _validate_schema(
            value,
            _resolve_ref(str(schema["$ref"]), schemas),
            path=path,
            report=report,
            schemas=schemas,
            entity_id=entity_id,
        )
        return

    expected_types = _expected_types(schema)
    if expected_types and not any(_is_type(value, kind) for kind in expected_types):
        _field_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            path=path,
            value=value,
            message=f"Expected {' or '.join(expected_types)}.",
            entity_id=entity_id,
        )
        return

    if "const" in schema and value != schema["const"]:
        _field_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            path=path,
            value=value,
            message="Value does not match the contract constant.",
            entity_id=entity_id,
        )
    if "enum" in schema and value not in schema["enum"]:
        _field_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            path=path,
            value=value,
            message="Value is outside the contract enumeration.",
            entity_id=entity_id,
        )

    if isinstance(value, str) and len(value) < int(schema.get("minLength", 0)):
        _field_issue(
            report,
            "CONTRACT_VALUE_INVALID",
            path=path,
            value=value,
            message="String is shorter than the contract minimum.",
            entity_id=entity_id,
        )
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            _field_issue(
                report,
                "CONTRACT_VALUE_INVALID",
                path=path,
                value=value,
                message="Number must be finite.",
                entity_id=entity_id,
            )
            return
        if "minimum" in schema and value < schema["minimum"]:
            _field_issue(
                report,
                "CONTRACT_VALUE_INVALID",
                path=path,
                value=value,
                message="Number is below the contract minimum.",
                entity_id=entity_id,
            )
        if "maximum" in schema and value > schema["maximum"]:
            _field_issue(
                report,
                "CONTRACT_VALUE_INVALID",
                path=path,
                value=value,
                message="Number is above the contract maximum.",
                entity_id=entity_id,
            )

    if isinstance(value, Mapping):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        for name in required:
            if name not in value:
                child_path = f"{path}.{name}" if path else name
                _field_issue(
                    report,
                    "CONTRACT_FIELD_REQUIRED",
                    path=child_path,
                    value=None,
                    message="Required field is missing.",
                    entity_id=entity_id,
                )
        if schema.get("additionalProperties") is False:
            for name in sorted(
                set(value) - set(properties), key=_canonical_fingerprint
            ):
                child_path = f"{path}.{name}" if path else str(name)
                _field_issue(
                    report,
                    "CONTRACT_FIELD_UNKNOWN",
                    path=child_path,
                    value=value[name],
                    message="Unknown field is not permitted.",
                    entity_id=entity_id,
                )
        for name in sorted(set(value) & set(properties)):
            child_path = f"{path}.{name}" if path else str(name)
            _validate_schema(
                value[name],
                properties[name],
                path=child_path,
                report=report,
                schemas=schemas,
                entity_id=entity_id,
            )

    if isinstance(value, list):
        minimum = int(schema.get("minItems", 0))
        if len(value) < minimum:
            _field_issue(
                report,
                "CONTRACT_VALUE_INVALID",
                path=path,
                value=value,
                message="Array is shorter than the contract minimum.",
                entity_id=entity_id,
            )
        if schema.get("uniqueItems"):
            seen: set[str] = set()
            for index, item in enumerate(value):
                fingerprint = _canonical_fingerprint(item)
                if fingerprint in seen:
                    _field_issue(
                        report,
                        "CONTRACT_VALUE_INVALID",
                        path=f"{path}[{index}]",
                        value=item,
                        message="Array items must be unique.",
                        entity_id=entity_id,
                    )
                seen.add(fingerprint)
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(value):
                _validate_schema(
                    item,
                    item_schema,
                    path=f"{path}[{index}]",
                    report=report,
                    schemas=schemas,
                    entity_id=entity_id,
                )

    for condition in schema.get("allOf", []):
        if "oneOf" not in condition:
            _validate_schema(
                value,
                condition,
                path=path,
                report=report,
                schemas=schemas,
                entity_id=entity_id,
            )
            continue
        matches = 0
        for option in condition["oneOf"]:
            required = option.get("required", [])
            if isinstance(value, Mapping) and all(name in value for name in required):
                matches += 1
        if matches != 1:
            _field_issue(
                report,
                "CONTRACT_ONE_OF_INVALID",
                path=path,
                value=value,
                message="Exactly one reference form must be supplied.",
                entity_id=entity_id,
            )


def validate_proposal_batch(
    batch: Any,
    *,
    schemas: Mapping[str, Mapping[str, Any]],
    expected_processing_unit_id: str | None = None,
) -> ValidationReport:
    """Validate one complete proposal batch without I/O or model calls."""

    report = ValidationReport()
    if not isinstance(batch, Mapping):
        _field_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            path="",
            value=batch,
            message="Proposal batch must be an object.",
        )
        return report

    allowed_batch_fields = {
        "proposal_schema_version",
        "processing_unit_id",
        "section_assessment",
        "proposals",
    }
    for name in sorted(set(batch) - allowed_batch_fields, key=_canonical_fingerprint):
        _field_issue(
            report,
            "CONTRACT_FIELD_UNKNOWN",
            path=name,
            value=batch[name],
            message="Unknown batch field is not permitted.",
        )
    for name in sorted(allowed_batch_fields - set(batch)):
        _field_issue(
            report,
            "CONTRACT_FIELD_REQUIRED",
            path=name,
            value=None,
            message="Required batch field is missing.",
        )

    version = batch.get("proposal_schema_version")
    if version != PROPOSAL_SCHEMA_VERSION:
        _field_issue(
            report,
            "PROPOSAL_SCHEMA_VERSION_UNSUPPORTED",
            path="proposal_schema_version",
            value=version,
            message=f"Only proposal contract {PROPOSAL_SCHEMA_VERSION} is supported.",
        )

    processing_unit_id = batch.get("processing_unit_id")
    if not isinstance(processing_unit_id, str) or not processing_unit_id.strip():
        _field_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            path="processing_unit_id",
            value=processing_unit_id,
            message="Processing unit ID must be a non-empty string.",
        )
    elif (
        expected_processing_unit_id is not None
        and processing_unit_id != expected_processing_unit_id
    ):
        _field_issue(
            report,
            "PROPOSAL_PROCESSING_UNIT_MISMATCH",
            path="processing_unit_id",
            value=processing_unit_id,
            message="Batch processing unit does not match the leased unit.",
            entity_id=processing_unit_id,
        )

    assessment = batch.get("section_assessment")
    assessment_status: Any = None
    assessment_schema = schemas["proposal-batch.schema.json"]["properties"][
        "section_assessment"
    ]
    if "section_assessment" in batch:
        _validate_schema(
            assessment,
            assessment_schema,
            path="section_assessment",
            report=report,
            schemas=schemas,
            entity_id=str(processing_unit_id or ""),
        )
        if isinstance(assessment, Mapping):
            assessment_status = assessment.get("status")

    proposals = batch.get("proposals")
    if not isinstance(proposals, list):
        _field_issue(
            report,
            "CONTRACT_FIELD_TYPE_INVALID",
            path="proposals",
            value=proposals,
            message="Proposals must be an array.",
            entity_id=str(processing_unit_id or ""),
        )
        return report

    if assessment_status == "objects_found" and not proposals:
        _field_issue(
            report,
            "PROPOSAL_ASSESSMENT_INCONSISTENT",
            path="section_assessment.status",
            value=assessment_status,
            message="objects_found requires at least one proposal.",
            entity_id=str(processing_unit_id or ""),
        )
    if assessment_status in {
        "no_relevant_object",
        "failed",
        "skipped_by_policy",
    } and proposals:
        _field_issue(
            report,
            "PROPOSAL_ASSESSMENT_INCONSISTENT",
            path="section_assessment.status",
            value=assessment_status,
            message=f"{assessment_status} requires an empty proposal list.",
            entity_id=str(processing_unit_id or ""),
        )
    if assessment_status not in ASSESSMENT_STATES and assessment_status is not None:
        # The schema validator already emits the precise enumeration issue.
        pass

    content_fingerprints: set[str] = set()
    object_identities: set[tuple[str, str]] = set()
    for index, proposal in enumerate(proposals):
        path = f"proposals[{index}]"
        if not isinstance(proposal, Mapping):
            _field_issue(
                report,
                "CONTRACT_FIELD_TYPE_INVALID",
                path=path,
                value=proposal,
                message="Proposal must be an object.",
                entity_id=str(processing_unit_id or ""),
            )
            continue
        for name in sorted(
            set(proposal) - {"kind", "payload"}, key=_canonical_fingerprint
        ):
            _field_issue(
                report,
                "CONTRACT_FIELD_UNKNOWN",
                path=f"{path}.{name}",
                value=proposal[name],
                message="Unknown proposal-envelope field is not permitted.",
                entity_id=str(processing_unit_id or ""),
            )
        for name in sorted({"kind", "payload"} - set(proposal)):
            _field_issue(
                report,
                "CONTRACT_FIELD_REQUIRED",
                path=f"{path}.{name}",
                value=None,
                message="Required proposal-envelope field is missing.",
                entity_id=str(processing_unit_id or ""),
            )

        kind = proposal.get("kind")
        payload = proposal.get("payload")
        if kind not in PROPOSAL_KINDS:
            _field_issue(
                report,
                "PROPOSAL_KIND_UNSUPPORTED",
                path=f"{path}.kind",
                value=kind,
                message="Proposal kind is not supported by contract 5.0.",
                entity_id=str(processing_unit_id or ""),
            )
            if payload is not None:
                report.add(
                    "CHECK_SKIPPED_PREREQUISITE",
                    severity="info",
                    entity_kind="proposal_batch",
                    entity_id=str(processing_unit_id or ""),
                    path=f"{path}.payload",
                    value=None,
                    rule_id="proposal.kind_payload",
                    message="Payload validation skipped because kind is unsupported.",
                )
            continue
        if not isinstance(payload, Mapping):
            _field_issue(
                report,
                "PROPOSAL_KIND_PAYLOAD_MISMATCH",
                path=f"{path}.payload",
                value=payload,
                message=f"{kind} payload must be an object.",
                entity_id=str(processing_unit_id or ""),
            )
            continue

        _validate_schema(
            payload,
            proposal_payload_schema(schemas, str(kind)),
            path=f"{path}.payload",
            report=report,
            schemas=schemas,
            entity_id=str(processing_unit_id or ""),
        )

        if not _is_strict_json_value(payload):
            _field_issue(
                report,
                "CONTRACT_VALUE_INVALID",
                path=f"{path}.payload",
                value=payload,
                message="Proposal payload must contain only finite JSON values.",
                entity_id=str(processing_unit_id or ""),
            )
            continue

        fingerprint = _canonical_fingerprint({"kind": kind, "payload": payload})
        if fingerprint in content_fingerprints:
            _field_issue(
                report,
                "PROPOSAL_CONTENT_DUPLICATE",
                path=path,
                value={"kind": kind},
                message="The batch repeats identical proposal content.",
                entity_id=str(processing_unit_id or ""),
            )
        content_fingerprints.add(fingerprint)

        if kind == "object":
            object_type = payload.get("object_type")
            canonical_key = payload.get("canonical_key")
            if isinstance(object_type, str) and isinstance(canonical_key, str):
                identity = (object_type.strip().lower(), canonical_key.strip().lower())
                if identity in object_identities:
                    _field_issue(
                        report,
                        "PROPOSAL_IDENTITY_DUPLICATE",
                        path=f"{path}.payload.canonical_key",
                        value=canonical_key,
                        message="The batch repeats an object canonical identity.",
                        entity_id=str(processing_unit_id or ""),
                    )
                object_identities.add(identity)
    return report
