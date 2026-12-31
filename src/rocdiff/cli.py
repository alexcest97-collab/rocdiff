"""Command-line interface for rocdiff."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .core import RocdiffError, compare_crates, load_crate, load_snapshot, make_snapshot


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="output format (default: text)",
    )
    parser.add_argument(
        "--no-hash",
        action="store_true",
        help="compare payload sizes only; do not compute SHA-256 hashes",
    )
    parser.add_argument(
        "--ignore-field",
        action="append",
        default=[],
        metavar="FIELD",
        help="ignore a metadata field name or dotted path; may be repeated",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rocdiff",
        description=(
            "Semantic diff and golden snapshots for local RO-Crate folders, "
            ".zip archives, and .eln archives. No network access is used."
        ),
    )
    parser.add_argument("--version", action="version", version=f"rocdiff {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    compare = subparsers.add_parser("compare", help="compare two crates")
    compare.add_argument("old", help="old crate folder, .zip, or .eln")
    compare.add_argument("new", help="new crate folder, .zip, or .eln")
    _add_common_options(compare)

    snapshot = subparsers.add_parser("snapshot", help="create a golden snapshot")
    snapshot.add_argument("crate", help="crate folder, .zip, or .eln")
    snapshot.add_argument(
        "-o", "--output", help="write snapshot JSON to this file instead of stdout"
    )
    snapshot.add_argument(
        "--no-hash",
        action="store_true",
        help="record payload sizes only; do not compute SHA-256 hashes",
    )
    snapshot.add_argument(
        "--ignore-field",
        action="append",
        default=[],
        metavar="FIELD",
        help="ignore a metadata field name or dotted path; may be repeated",
    )

    verify = subparsers.add_parser("verify", help="verify a crate against a snapshot")
    verify.add_argument("crate", help="crate folder, .zip, or .eln")
    verify.add_argument("--snapshot", required=True, help="golden snapshot JSON file")
    _add_common_options(verify)
    return parser


def _json_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _format_value(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _diagnostic_lines(label: str, diagnostics: dict[str, list[str]]) -> list[str]:
    lines: list[str] = []
    descriptions = {
        "orphan_payload": "payload file not declared in metadata",
        "missing_declared": "declared local entity missing from payload",
        "blank_nodes": "blank node compared literally",
    }
    for key, description in descriptions.items():
        for item in diagnostics.get(key, []):
            lines.append(f"  ! {label}: {description}: {item}")
    return lines


def format_report_text(report: dict[str, Any]) -> str:
    if report["equal"]:
        lines = ["No semantic differences."]
    else:
        lines = [f"Differences found ({report['change_kind']}):"]

    entities = report["entities"]
    for entity_id in entities["added"]:
        lines.append(f"  + entity {entity_id}")
    for entity_id in entities["removed"]:
        lines.append(f"  - entity {entity_id}")
    for entity_id, fields in entities["changed"].items():
        lines.append(f"  ~ entity {entity_id}")
        for field, change in fields.items():
            old = _format_value(change["old"]) if change["old_present"] else "<missing>"
            new = _format_value(change["new"]) if change["new_present"] else "<missing>"
            lines.append(f"      {field}: {old} -> {new}")

    payload = report["payload"]
    for path in payload["added"]:
        lines.append(f"  + payload {path}")
    for path in payload["removed"]:
        lines.append(f"  - payload {path}")
    for path, change in payload["modified"].items():
        lines.append(
            f"  ~ payload {path}: {_format_value(change['old'])} -> "
            f"{_format_value(change['new'])}"
        )

    lines.extend(_diagnostic_lines("old", report["diagnostics"]["old"]))
    lines.extend(_diagnostic_lines("new", report["diagnostics"]["new"]))
    return "\n".join(lines) + "\n"


def _emit_report(report: dict[str, Any], output_format: str) -> int:
    if output_format == "json":
        sys.stdout.write(_json_text(report))
    else:
        sys.stdout.write(format_report_text(report))
    return 0 if report["equal"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            old = load_crate(
                args.old,
                hash_payload=not args.no_hash,
                ignore_fields=args.ignore_field,
            )
            new = load_crate(
                args.new,
                hash_payload=not args.no_hash,
                ignore_fields=args.ignore_field,
            )
            return _emit_report(compare_crates(old, new), args.format)

        if args.command == "snapshot":
            crate = load_crate(
                args.crate,
                hash_payload=not args.no_hash,
                ignore_fields=args.ignore_field,
            )
            text = _json_text(make_snapshot(crate))
            if args.output:
                Path(args.output).write_text(text, encoding="utf-8")
            else:
                sys.stdout.write(text)
            return 0

        if args.command == "verify":
            expected = load_snapshot(args.snapshot, ignore_fields=args.ignore_field)
            actual = load_crate(
                args.crate,
                hash_payload=not args.no_hash,
                ignore_fields=args.ignore_field,
            )
            # Compare the same payload evidence on both sides: if either the
            # snapshot or this verification run has no hashes, strip hashes
            # from the other side instead of reporting false modifications.
            expected_has_hashes = any(
                "sha256" in entry for entry in expected.payload.values()
            )
            actual_has_hashes = any(
                "sha256" in entry for entry in actual.payload.values()
            )
            if expected_has_hashes != actual_has_hashes:
                def strip_hashes(crate):
                    return type(crate)(
                        graph=crate.graph,
                        payload={
                            path: {"size": entry["size"]}
                            for path, entry in crate.payload.items()
                        },
                        diagnostics=crate.diagnostics,
                        metadata_name=crate.metadata_name,
                    )

                expected = strip_hashes(expected)
                actual = strip_hashes(actual)
            return _emit_report(compare_crates(expected, actual), args.format)
    except RocdiffError as exc:
        print(f"rocdiff: error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"rocdiff: error: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
