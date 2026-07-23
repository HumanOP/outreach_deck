#!/usr/bin/env python3
"""Single command surface for Strategy Intelligence."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from evidence_graph_server import serve
from source_router import SourceRoutingError, prepare_source
from strategy_exports import (
    export_graphml,
    export_markdown,
    export_neo4j,
    export_source_bundle,
    rebuild_library,
)
from strategy_library import (
    StrategyLibraryError,
    add_knowledge_object,
    add_relationship,
    add_thinker_position,
    complete_processing_unit,
    connect,
    discover_source_files,
    dump_json,
    fail_processing_unit,
    get_ingestion_run,
    get_knowledge_object,
    get_thinker_view,
    ingest_source,
    initialize,
    lease_processing_unit,
    library_status,
    list_anchors,
    query_contract_response,
    read_context,
    read_json,
    resume_ingestion_run,
    start_ingestion_run,
    validate_library,
)
from strategy_ingestion import processing_unit_payload
from strategy_proposals import apply_proposal_batch, stage_proposal_batch
from strategy_retrieval import rebuild_search_index
from strategy_validation import StrategyValidationError


def _library_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--library-root", required=True)


def _input_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", required=True, help="JSON file or - for stdin")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build, inspect, retrieve, and export a Strategy Intelligence library."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("init", help="Initialize a clean library")
    _library_argument(command)

    command = commands.add_parser("discover", help="Discover local source files")
    command.add_argument("--input", required=True)

    command = commands.add_parser("ingest", help="Ingest a supported source document")
    _library_argument(command)
    command.add_argument("--input", required=True)
    command.add_argument("--source-id")
    command.add_argument("--title", required=True)
    command.add_argument("--creator", default="")
    command.add_argument("--source-kind")
    command.add_argument("--locator", default="")
    command.add_argument("--published-at")
    command.add_argument("--metadata")
    command.add_argument("--converter-kind")
    command.add_argument("--converter-version")
    command.add_argument("--observed-path")

    command = commands.add_parser(
        "ingest-auto", help="Convert when needed, archive, schedule, and verify one source"
    )
    _library_argument(command)
    command.add_argument("--input", required=True)
    command.add_argument("--title")
    command.add_argument("--creator")
    command.add_argument("--delete-source-after-ingest", action="store_true")

    command = commands.add_parser("list-anchors", help="List exact revision anchors")
    _library_argument(command)
    command.add_argument("--source-id")
    command.add_argument("--revision-id")
    command.add_argument("--limit", type=int, default=500)

    command = commands.add_parser("read-context", help="Read one evidence envelope")
    _library_argument(command)
    command.add_argument("--anchor-id", required=True)
    command.add_argument("--before", type=int, default=1)
    command.add_argument("--after", type=int, default=1)
    command.add_argument("--no-parent", action="store_true")

    command = commands.add_parser("start-run", help="Schedule one revision")
    _library_argument(command)
    command.add_argument("--revision-id", required=True)
    command.add_argument("--pipeline-version", default="5.0")
    command.add_argument("--prompt-version", default="strategy-extraction")
    command.add_argument("--configuration")

    command = commands.add_parser(
        "lease-unit", help="Lease and return the next contextual semantic work unit"
    )
    _library_argument(command)
    command.add_argument("--run-id", required=True)
    command.add_argument("--lease-owner", required=True)
    command.add_argument("--lease-seconds", type=int, default=900)

    command = commands.add_parser("complete-unit", help="Commit a terminal assessment")
    _library_argument(command)
    command.add_argument("--unit-id", required=True)
    command.add_argument(
        "--assessment-status",
        choices=["objects_found", "no_relevant_object", "skipped_by_policy"],
        required=True,
    )
    command.add_argument("--proposal-count", type=int, default=0)
    command.add_argument("--assessment-summary", default="")
    command.add_argument(
        "--reviewer-state",
        choices=["unreviewed", "accepted", "disputed"],
        default="unreviewed",
    )

    command = commands.add_parser("fail-unit", help="Record a failed or ambiguous unit")
    _library_argument(command)
    command.add_argument("--unit-id", required=True)
    command.add_argument("--error", required=True)
    command.add_argument("--ambiguous", action="store_true")

    command = commands.add_parser("resume-run", help="Retry failed processing units")
    _library_argument(command)
    command.add_argument("--run-id", required=True)
    command.add_argument("--include-ambiguous", action="store_true")

    command = commands.add_parser("run-status", help="Show one run and coverage state")
    _library_argument(command)
    command.add_argument("--run-id", required=True)

    command = commands.add_parser(
        "stage-proposals",
        help="Validate and stage one complete Strategy Intelligence proposal batch",
    )
    _library_argument(command)
    command.add_argument("--unit-id", required=True)
    command.add_argument("--model-id", required=True)
    command.add_argument("--prompt-version", required=True)
    _input_argument(command)

    command = commands.add_parser(
        "apply-proposals", help="Atomically apply one validated proposal batch"
    )
    _library_argument(command)
    command.add_argument("--proposal-batch-id", required=True)

    for name, help_text in (
        ("add-object", "Create/version a canonical object"),
        ("add-relationship", "Add a typed sourced relationship"),
        ("add-thinker-position", "Add a dated sourced thinker position"),
    ):
        command = commands.add_parser(name, help=help_text)
        _library_argument(command)
        _input_argument(command)

    command = commands.add_parser("get-object", help="Inspect one canonical object")
    _library_argument(command)
    command.add_argument("--object-id", required=True)
    command.add_argument("--version-id")

    command = commands.add_parser("get-thinker-view", help="Generate a dated thinker view")
    _library_argument(command)
    command.add_argument("--thinker-id", required=True)

    command = commands.add_parser("query", help="Run strategy-query")
    _library_argument(command)
    command.add_argument("--request", required=True)

    command = commands.add_parser("rebuild-search", help="Rebuild deterministic search projections")
    _library_argument(command)

    command = commands.add_parser("status", help="Show library and ingestion counts")
    _library_argument(command)

    command = commands.add_parser("validate", help="Verify database, hashes, and foreign keys")
    _library_argument(command)

    command = commands.add_parser("observe", help="Open the local Evidence Graph")
    _library_argument(command)
    command.add_argument("--port", type=int, default=0)
    command.add_argument("--no-open", action="store_true")

    command = commands.add_parser("export-source-bundle")
    _library_argument(command)
    command.add_argument("--output", required=True)

    command = commands.add_parser("export-markdown")
    _library_argument(command)
    command.add_argument("--output", required=True)

    command = commands.add_parser("export-graphml")
    _library_argument(command)
    command.add_argument("--output", required=True)

    command = commands.add_parser("export-neo4j")
    _library_argument(command)
    command.add_argument("--output", required=True)

    command = commands.add_parser("rebuild", help="Rebuild a fresh library from canonical sources")
    command.add_argument(
        "--library-root",
        required=True,
        help="Source library root or exported source-bundle root",
    )
    command.add_argument("--output", required=True)
    command.add_argument("--pipeline-version", default="5.0")
    command.add_argument("--prompt-version", default="strategy-extraction")
    return parser


def _ingest_auto(args: argparse.Namespace) -> dict:
    with tempfile.TemporaryDirectory(prefix="strategy-source-") as temporary:
        prepared = prepare_source(args.input, temporary)
        result = ingest_source(
            args.library_root,
            document=prepared.document,
            title=args.title or prepared.title,
            creator=args.creator if args.creator is not None else prepared.creator,
            source_kind=prepared.source_kind,
            locator=prepared.locator,
            published_at=prepared.published_at,
            metadata=dict(prepared.metadata),
            converter_kind=prepared.converter_kind,
            converter_version=prepared.converter_version,
            observed_path=prepared.observed_path,
            asset_registry=dict(prepared.asset_registry),
        )
        validation = validate_library(args.library_root)
        deleted = False
        deletable = prepared.deletable_source_path
        if args.delete_source_after_ingest and deletable:
            Path(deletable).unlink()
            deleted = True
        return {
            **result,
            "converted": prepared.converted,
            "library_integrity": validation["integrity"],
            "input_deleted": deleted,
        }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            result = {**initialize(args.library_root), "status": "initialized"}
        elif args.command == "discover":
            files = discover_source_files(args.input)
            result = {"input": str(Path(args.input).expanduser()), "file_count": len(files), "files": files}
        elif args.command == "ingest":
            with tempfile.TemporaryDirectory(
                prefix="strategy-source-"
            ) as temporary:
                prepared = prepare_source(args.input, temporary)
                supplied_metadata = (
                    json.loads(args.metadata) if args.metadata else {}
                )
                metadata = {
                    **dict(prepared.metadata),
                    **supplied_metadata,
                }
                result = ingest_source(
                    args.library_root,
                    document=prepared.document,
                    title=args.title or prepared.title,
                    creator=args.creator or prepared.creator,
                    source_kind=args.source_kind or prepared.source_kind,
                    locator=args.locator or prepared.locator,
                    published_at=args.published_at or prepared.published_at,
                    metadata=metadata,
                    source_id=args.source_id,
                    converter_kind=(
                        args.converter_kind
                        or str(
                            metadata.get("converter_kind")
                            or metadata.get("conversion")
                            or prepared.converter_kind
                        )
                    ),
                    converter_version=(
                        args.converter_version
                        or str(
                            metadata.get("converter_version")
                            or prepared.converter_version
                        )
                    ),
                    observed_path=args.observed_path or prepared.observed_path,
                    asset_registry=dict(prepared.asset_registry),
                )
        elif args.command == "ingest-auto":
            result = _ingest_auto(args)
        elif args.command == "list-anchors":
            result = {"anchors": list_anchors(args.library_root, source_id=args.source_id, revision_id=args.revision_id, limit=args.limit)}
        elif args.command == "read-context":
            result = read_context(args.library_root, args.anchor_id, before=args.before, after=args.after, include_parent=not args.no_parent)
        elif args.command == "start-run":
            result = start_ingestion_run(
                args.library_root,
                args.revision_id,
                pipeline_version=args.pipeline_version,
                prompt_version=args.prompt_version,
                configuration=json.loads(args.configuration) if args.configuration else {},
            )
        elif args.command == "lease-unit":
            leased = lease_processing_unit(
                args.library_root,
                args.run_id,
                lease_owner=args.lease_owner,
                lease_seconds=args.lease_seconds,
            )
            if leased is None:
                result = None
            else:
                with connect(args.library_root) as connection:
                    result = processing_unit_payload(connection, leased)
        elif args.command == "complete-unit":
            result = complete_processing_unit(
                args.library_root,
                args.unit_id,
                assessment_status=args.assessment_status,
                proposal_count=args.proposal_count,
                assessment_summary=args.assessment_summary,
                reviewer_state=args.reviewer_state,
            )
        elif args.command == "fail-unit":
            result = fail_processing_unit(args.library_root, args.unit_id, error=args.error, ambiguous=args.ambiguous)
        elif args.command == "resume-run":
            result = resume_ingestion_run(args.library_root, args.run_id, include_ambiguous=args.include_ambiguous)
        elif args.command == "run-status":
            result = get_ingestion_run(args.library_root, args.run_id)
        elif args.command == "stage-proposals":
            payload = read_json(args.input)
            with connect(args.library_root) as connection:
                result = stage_proposal_batch(
                    connection,
                    batch=payload,
                    expected_processing_unit_id=args.unit_id,
                    model_id=args.model_id,
                    prompt_version=args.prompt_version,
                )
        elif args.command == "apply-proposals":
            with connect(args.library_root) as connection:
                result = apply_proposal_batch(connection, args.proposal_batch_id)
        elif args.command == "add-object":
            result = add_knowledge_object(args.library_root, read_json(args.input))
        elif args.command == "get-object":
            result = get_knowledge_object(args.library_root, args.object_id, version_id=args.version_id)
        elif args.command == "add-relationship":
            result = add_relationship(args.library_root, read_json(args.input))
        elif args.command == "add-thinker-position":
            result = add_thinker_position(args.library_root, read_json(args.input))
        elif args.command == "get-thinker-view":
            result = get_thinker_view(args.library_root, args.thinker_id)
        elif args.command == "query":
            result = query_contract_response(args.library_root, read_json(args.request))
        elif args.command == "rebuild-search":
            with connect(args.library_root) as connection:
                result = {"indexed": rebuild_search_index(connection)}
        elif args.command == "status":
            result = library_status(args.library_root)
        elif args.command == "validate":
            result = validate_library(args.library_root)
        elif args.command == "observe":
            serve(args.library_root, port=args.port, open_browser=not args.no_open)
            return 0
        elif args.command == "export-source-bundle":
            result = export_source_bundle(args.library_root, args.output)
        elif args.command == "export-markdown":
            result = export_markdown(args.library_root, args.output)
        elif args.command == "export-graphml":
            result = export_graphml(args.library_root, args.output)
        elif args.command == "export-neo4j":
            result = export_neo4j(args.library_root, args.output)
        elif args.command == "rebuild":
            result = rebuild_library(
                args.library_root,
                args.output,
                pipeline_version=args.pipeline_version,
                prompt_version=args.prompt_version,
            )
        else:
            raise StrategyLibraryError(f"unsupported command: {args.command}")
    except StrategyValidationError as exc:
        print(dump_json(exc.report.to_dict()), file=sys.stderr)
        return 2
    except (
        OSError,
        json.JSONDecodeError,
        SourceRoutingError,
        StrategyLibraryError,
        ValueError,
    ) as exc:
        print(dump_json({"error": str(exc)}), file=sys.stderr)
        return 2
    print(dump_json(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
