"""Core RO-Crate loading, normalization, comparison, and snapshots.

The implementation intentionally uses only the Python standard library and
never fetches a JSON-LD context or any other network resource.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Iterable
from urllib.parse import urlsplit

METADATA_NAMES = ("ro-crate-metadata.json", "ro-crate-metadata.jsonld")
REPORT_SCHEMA_VERSION = 1
SNAPSHOT_FORMAT_VERSION = 1
_ORDERED_REFERENCE_FIELDS = {"hasPart", "hasMember", "itemListElement"}
_UNORDERED_FIELDS = {"@type", "sameAs", "keywords"}
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


class RocdiffError(Exception):
    """A user-facing input or snapshot error."""


@dataclass(frozen=True)
class CrateData:
    """Normalized graph and payload inventory for one crate."""

    graph: dict[str, dict[str, Any]]
    payload: dict[str, dict[str, Any]]
    diagnostics: dict[str, list[str]]
    metadata_name: str


def _is_url(value: str) -> bool:
    parts = urlsplit(value)
    return bool(parts.scheme and parts.netloc)


def normalize_id(value: Any) -> Any:
    """Normalize local path identifiers without changing external IRIs."""

    if not isinstance(value, str):
        return value
    if value in {"", ".", "./"}:
        return "./"
    if _is_url(value) or value.startswith(("#", "urn:", "doi:")):
        return value
    normalized = value.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized or "./"


def _canonical_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def normalize_value(
    value: Any,
    *,
    field: str | None = None,
    path: str = "",
    ignore_fields: frozenset[str] = frozenset(),
) -> Any:
    """Return a deterministic JSON-compatible representation of *value*.

    Object key order is normalized by the comparison/serialization layer.
    Lists generally retain their order.  The exceptions are ``@type``,
    ``sameAs`` and ``keywords``, plus lists consisting solely of ``@id``
    references for fields that are not known to be ordered.  In particular,
    ``hasPart`` order is preserved.
    """

    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key in sorted(value):
            child_path = f"{path}.{key}" if path else key
            if key in ignore_fields or child_path in ignore_fields:
                continue
            item = value[key]
            if key == "@id":
                result[key] = normalize_id(item)
            else:
                result[key] = normalize_value(
                    item,
                    field=key,
                    path=child_path,
                    ignore_fields=ignore_fields,
                )
        return result
    if isinstance(value, list):
        normalized = [
            normalize_value(
                item,
                field=field,
                path=path,
                ignore_fields=ignore_fields,
            )
            for item in value
        ]
        reference_list = bool(normalized) and all(
            isinstance(item, dict) and set(item) == {"@id"} for item in normalized
        )
        if field in _UNORDERED_FIELDS or (
            reference_list and field not in _ORDERED_REFERENCE_FIELDS
        ):
            normalized.sort(key=_canonical_key)
        return normalized
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def normalize_graph(
    graph: Any, *, ignore_fields: Iterable[str] = ()
) -> dict[str, dict[str, Any]]:
    """Normalize an RO-Crate ``@graph`` into an entity map keyed by ``@id``."""

    if not isinstance(graph, list):
        raise RocdiffError("metadata @graph must be an array")
    ignored = frozenset(ignore_fields)
    entities: dict[str, dict[str, Any]] = {}
    for index, entity in enumerate(graph):
        if not isinstance(entity, dict):
            raise RocdiffError(f"metadata @graph[{index}] must be an object")
        raw_id = entity.get("@id")
        if not isinstance(raw_id, str) or not raw_id:
            raise RocdiffError(f"metadata @graph[{index}] is missing a string @id")
        entity_id = normalize_id(raw_id)
        if entity_id in entities:
            raise RocdiffError(
                f"duplicate @id in metadata @graph after normalization: {entity_id}"
            )
        normalized = normalize_value(entity, ignore_fields=ignored)
        normalized["@id"] = entity_id
        entities[entity_id] = normalized
    return dict(sorted(entities.items()))


def _declared_local_paths(graph: dict[str, dict[str, Any]]) -> set[str]:
    declared: set[str] = set()
    for entity_id in graph:
        if entity_id in {"./", *METADATA_NAMES}:
            continue
        if _is_url(entity_id) or entity_id.startswith(("#", "urn:", "doi:")):
            continue
        # A local entity is treated as a declared payload path.  Contextual
        # entities normally use fragment or external identifiers.
        declared.add(entity_id.rstrip("/"))
    return declared


def _diagnostics(
    graph: dict[str, dict[str, Any]], payload: dict[str, dict[str, Any]]
) -> dict[str, list[str]]:
    declared = _declared_local_paths(graph)
    payload_paths = set(payload)
    directories = {
        str(parent)
        for path in payload_paths
        for parent in PurePosixPath(path).parents
        if str(parent) != "."
    }

    missing_declared = sorted(
        path for path in declared if path not in payload_paths and path not in directories
    )

    def is_declared(path: str) -> bool:
        if path in declared:
            return True
        return any(str(parent) in declared for parent in PurePosixPath(path).parents)

    orphan_payload = sorted(path for path in payload_paths if not is_declared(path))
    blank_nodes = sorted(entity_id for entity_id in graph if entity_id.startswith("_:"))
    return {
        "orphan_payload": orphan_payload,
        "missing_declared": missing_declared,
        "blank_nodes": blank_nodes,
    }


def _hash_stream(stream: BinaryIO) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = stream.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        digest.update(chunk)
    return digest.hexdigest(), size


def _payload_entry(size: int, sha256: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"size": size}
    if sha256 is not None:
        entry["sha256"] = sha256
    return entry


def _load_metadata_bytes(raw: bytes, source: str) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise RocdiffError(f"{source}: metadata is not valid UTF-8") from exc
    try:
        metadata = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RocdiffError(
            f"{source}: invalid metadata JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(metadata, dict):
        raise RocdiffError(f"{source}: metadata root must be a JSON object")
    if "@graph" not in metadata:
        raise RocdiffError(f"{source}: metadata is missing @graph")
    return metadata


def _finish_crate(
    metadata: dict[str, Any],
    payload: dict[str, dict[str, Any]],
    metadata_name: str,
    *,
    ignore_fields: Iterable[str],
) -> CrateData:
    graph = normalize_graph(metadata["@graph"], ignore_fields=ignore_fields)
    payload = dict(sorted(payload.items()))
    return CrateData(
        graph=graph,
        payload=payload,
        diagnostics=_diagnostics(graph, payload),
        metadata_name=metadata_name,
    )


def _load_folder(
    root: Path, *, hash_payload: bool, ignore_fields: Iterable[str]
) -> CrateData:
    metadata_path = next(
        (root / name for name in METADATA_NAMES if (root / name).is_file()), None
    )
    if metadata_path is None:
        raise RocdiffError(
            f"{root}: missing ro-crate-metadata.json (or legacy .jsonld)"
        )
    try:
        metadata = _load_metadata_bytes(metadata_path.read_bytes(), str(root))
    except OSError as exc:
        raise RocdiffError(f"{root}: cannot read metadata: {exc}") from exc

    payload: dict[str, dict[str, Any]] = {}
    try:
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if relative in METADATA_NAMES:
                continue
            if path.is_symlink():
                raise RocdiffError(
                    f"{root}: symbolic links are not supported in payload: {relative}"
                )
            if path.is_dir():
                continue
            if not path.is_file():
                continue
            if hash_payload:
                with path.open("rb") as stream:
                    sha256, size = _hash_stream(stream)
            else:
                sha256, size = None, path.stat().st_size
            payload[relative] = _payload_entry(size, sha256)
    except OSError as exc:
        raise RocdiffError(f"{root}: cannot read payload: {exc}") from exc
    return _finish_crate(
        metadata, payload, metadata_path.name, ignore_fields=ignore_fields
    )


def _safe_zip_name(name: str) -> str:
    normalized = name.replace("\\", "/")
    if (
        not normalized
        or normalized.startswith("/")
        or _WINDOWS_DRIVE.match(normalized)
        or ".." in PurePosixPath(normalized).parts
    ):
        raise RocdiffError(f"unsafe path in zip archive: {name!r}")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def _load_zip(
    archive_path: Path, *, hash_payload: bool, ignore_fields: Iterable[str]
) -> CrateData:
    try:
        archive = zipfile.ZipFile(archive_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise RocdiffError(f"{archive_path}: invalid zip archive: {exc}") from exc

    with archive:
        entries: dict[str, zipfile.ZipInfo] = {}
        for info in archive.infolist():
            name = _safe_zip_name(info.filename)
            if not name or name.endswith("/"):
                continue
            if name in entries:
                raise RocdiffError(f"{archive_path}: duplicate zip entry: {name}")
            entries[name] = info

        metadata_candidates: list[tuple[str, str]] = []  # full name, prefix
        for name in entries:
            basename = PurePosixPath(name).name
            if basename in METADATA_NAMES:
                prefix = name[: -len(basename)]
                metadata_candidates.append((name, prefix))
        if not metadata_candidates:
            raise RocdiffError(
                f"{archive_path}: missing ro-crate-metadata.json (or legacy .jsonld)"
            )

        # Prefer a root metadata file; otherwise require one unique crate root.
        root_candidates = [item for item in metadata_candidates if item[1] == ""]
        if root_candidates:
            # .json is preferred over legacy .jsonld when both are present.
            metadata_name, prefix = sorted(
                root_candidates,
                key=lambda item: METADATA_NAMES.index(PurePosixPath(item[0]).name),
            )[0]
        else:
            prefixes = {prefix for _, prefix in metadata_candidates}
            if len(prefixes) != 1:
                raise RocdiffError(
                    f"{archive_path}: ambiguous RO-Crate root in zip archive"
                )
            prefix = prefixes.pop()
            if prefix.count("/") != 1:
                raise RocdiffError(
                    f"{archive_path}: nested RO-Crate root must be a single top-level folder"
                )
            metadata_name = sorted(
                (name for name, item_prefix in metadata_candidates if item_prefix == prefix),
                key=lambda name: METADATA_NAMES.index(PurePosixPath(name).name),
            )[0]
            outside = [name for name in entries if not name.startswith(prefix)]
            if outside:
                raise RocdiffError(
                    f"{archive_path}: files outside the nested RO-Crate root: "
                    + ", ".join(sorted(outside)[:5])
                )

        try:
            with archive.open(entries[metadata_name]) as stream:
                metadata = _load_metadata_bytes(stream.read(), str(archive_path))
        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
            raise RocdiffError(
                f"{archive_path}: cannot read metadata from zip: {exc}"
            ) from exc

        payload: dict[str, dict[str, Any]] = {}
        for name, info in sorted(entries.items()):
            if name == metadata_name:
                continue
            if prefix and not name.startswith(prefix):
                continue
            relative = name[len(prefix) :]
            if not relative or relative in METADATA_NAMES:
                # A second legacy/current metadata file at crate root is not payload.
                continue
            try:
                if hash_payload:
                    with archive.open(info) as stream:
                        sha256, size = _hash_stream(stream)
                else:
                    sha256, size = None, info.file_size
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                raise RocdiffError(
                    f"{archive_path}: cannot read zip entry {name}: {exc}"
                ) from exc
            payload[relative] = _payload_entry(size, sha256)

    return _finish_crate(
        metadata,
        payload,
        PurePosixPath(metadata_name).name,
        ignore_fields=ignore_fields,
    )


def load_crate(
    source: str | Path,
    *,
    hash_payload: bool = True,
    ignore_fields: Iterable[str] = (),
) -> CrateData:
    """Load a crate folder, ``.zip`` archive, or ``.eln`` archive."""

    path = Path(source)
    if not path.exists():
        raise RocdiffError(f"{path}: path does not exist")
    if path.is_dir():
        return _load_folder(path, hash_payload=hash_payload, ignore_fields=ignore_fields)
    if path.is_file():
        # Extension is not trusted as a security boundary; zipfile validates it.
        return _load_zip(path, hash_payload=hash_payload, ignore_fields=ignore_fields)
    raise RocdiffError(f"{path}: unsupported crate source")


def _field_changes(
    old: dict[str, Any], new: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    changes: dict[str, dict[str, Any]] = {}
    for field in sorted(set(old) | set(new)):
        if field == "@id":
            continue
        old_present = field in old
        new_present = field in new
        if old_present and new_present and old[field] == new[field]:
            continue
        change: dict[str, Any] = {
            "old_present": old_present,
            "new_present": new_present,
        }
        if old_present:
            change["old"] = old[field]
        if new_present:
            change["new"] = new[field]
        changes[field] = change
    return changes


def compare_crates(old: CrateData, new: CrateData) -> dict[str, Any]:
    """Compare two normalized crates and return a JSON-compatible report."""

    old_ids, new_ids = set(old.graph), set(new.graph)
    added_entities = sorted(new_ids - old_ids)
    removed_entities = sorted(old_ids - new_ids)
    changed_entities: dict[str, dict[str, dict[str, Any]]] = {}
    for entity_id in sorted(old_ids & new_ids):
        changes = _field_changes(old.graph[entity_id], new.graph[entity_id])
        if changes:
            changed_entities[entity_id] = changes

    old_paths, new_paths = set(old.payload), set(new.payload)
    added_payload = sorted(new_paths - old_paths)
    removed_payload = sorted(old_paths - new_paths)
    modified_payload: dict[str, dict[str, Any]] = {}
    for path in sorted(old_paths & new_paths):
        if old.payload[path] != new.payload[path]:
            modified_payload[path] = {
                "old": old.payload[path],
                "new": new.payload[path],
            }

    metadata_changed = bool(added_entities or removed_entities or changed_entities)
    payload_changed = bool(added_payload or removed_payload or modified_payload)
    if metadata_changed and payload_changed:
        change_kind = "metadata-and-payload"
    elif metadata_changed:
        change_kind = "metadata-only"
    elif payload_changed:
        change_kind = "payload-only"
    else:
        change_kind = "none"

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "equal": not metadata_changed and not payload_changed,
        "change_kind": change_kind,
        "entities": {
            "added": added_entities,
            "removed": removed_entities,
            "changed": changed_entities,
        },
        "payload": {
            "added": added_payload,
            "removed": removed_payload,
            "modified": modified_payload,
        },
        "diagnostics": {
            "old": old.diagnostics,
            "new": new.diagnostics,
        },
    }


def make_snapshot(crate: CrateData) -> dict[str, Any]:
    """Create a deterministic golden snapshot for *crate*."""

    return {
        "schema_version": SNAPSHOT_FORMAT_VERSION,
        "format_version": SNAPSHOT_FORMAT_VERSION,
        "tool": "rocdiff",
        "graph": {"entities": crate.graph},
        "payload": crate.payload,
        "diagnostics": crate.diagnostics,
    }


def crate_from_snapshot(
    snapshot: Any, *, ignore_fields: Iterable[str] = ()
) -> CrateData:
    """Validate and convert a snapshot dictionary back to ``CrateData``."""

    if not isinstance(snapshot, dict):
        raise RocdiffError("snapshot root must be a JSON object")
    if snapshot.get("format_version") != SNAPSHOT_FORMAT_VERSION:
        raise RocdiffError(
            f"unsupported snapshot format_version: {snapshot.get('format_version')!r}"
        )
    # Early v1 snapshots only carried format_version.
    version = snapshot.get("schema_version", SNAPSHOT_FORMAT_VERSION)
    if type(version) is not int or version != SNAPSHOT_FORMAT_VERSION:
        raise RocdiffError(f"unsupported snapshot schema_version: {version!r}")
    graph_section = snapshot.get("graph")
    payload = snapshot.get("payload")
    if not isinstance(graph_section, dict) or not isinstance(
        graph_section.get("entities"), dict
    ):
        raise RocdiffError("snapshot is missing graph.entities")
    if not isinstance(payload, dict):
        raise RocdiffError("snapshot is missing payload")

    ignored = frozenset(ignore_fields)
    graph: dict[str, dict[str, Any]] = {}
    for entity_id, entity in graph_section["entities"].items():
        if not isinstance(entity_id, str) or not isinstance(entity, dict):
            raise RocdiffError("snapshot graph.entities must map ids to objects")
        normalized = normalize_value(entity, ignore_fields=ignored)
        normalized_id = normalize_id(entity_id)
        if normalized_id in graph:
            raise RocdiffError(f"duplicate @id in snapshot: {normalized_id}")
        normalized["@id"] = normalized_id
        graph[normalized_id] = normalized

    normalized_payload: dict[str, dict[str, Any]] = {}
    for path, entry in payload.items():
        if not isinstance(path, str) or not isinstance(entry, dict):
            raise RocdiffError("snapshot payload must map paths to objects")
        if not isinstance(entry.get("size"), int):
            raise RocdiffError(f"snapshot payload entry {path!r} is missing integer size")
        clean_entry: dict[str, Any] = {"size": entry["size"]}
        if "sha256" in entry:
            if not isinstance(entry["sha256"], str):
                raise RocdiffError(
                    f"snapshot payload entry {path!r} has a non-string sha256"
                )
            clean_entry["sha256"] = entry["sha256"]
        normalized_payload[path] = clean_entry

    graph = dict(sorted(graph.items()))
    normalized_payload = dict(sorted(normalized_payload.items()))
    return CrateData(
        graph=graph,
        payload=normalized_payload,
        diagnostics=_diagnostics(graph, normalized_payload),
        metadata_name="snapshot",
    )


def load_snapshot(path: str | Path, *, ignore_fields: Iterable[str] = ()) -> CrateData:
    snapshot_path = Path(path)
    try:
        raw = snapshot_path.read_bytes()
    except OSError as exc:
        raise RocdiffError(f"{snapshot_path}: cannot read snapshot: {exc}") from exc
    try:
        snapshot = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RocdiffError(f"{snapshot_path}: invalid snapshot JSON: {exc}") from exc
    return crate_from_snapshot(snapshot, ignore_fields=ignore_fields)
