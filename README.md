# rocdiff

![rocdiff logo](assets/logo.svg)

[![CI](https://github.com/alexcest97-collab/rocdiff/actions/workflows/ci.yml/badge.svg)](https://github.com/alexcest97-collab/rocdiff/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

**Semantic diff and golden snapshots for RO-Crate folders, `.zip` archives,
and `.eln` archives.**

`rocdiff` is a zero-dependency, offline CLI for comparing generic RO-Crate
archives. Unlike raw JSON or text diffs, it compares both the normalized
`@graph` metadata and the SHA-256 payload, flagging metadata-only changes,
payload-only changes, and silent drift between the two. It is built for
deterministic CI pipelines and golden-snapshot regression testing (`compare`,
`snapshot`, `verify`), not for validating specification compliance or fetching
remote JSON-LD contexts. For a browser-based metadata viewer for `.eln` pull
requests or format-specific diffs, see [Related tools](#related-tools).

RO-Crate metadata is a JSON-LD graph. When a generator reserializes it, the
`@graph` order, object key order, formatting, and local path spelling
(`data/file.csv` versus `./data/file.csv`) can all change even when the crate
means exactly the same thing. A normal text diff then reports a wall of noise,
while a real change to a dataset, author, workflow, or payload file hides in
the middle.

`rocdiff` compares the graph and the payload separately:

- entities added, removed, or changed field by field;
- payload files added, removed, or modified by size and SHA-256;
- whether a change is metadata-only, payload-only, or both;
- payload files that are not declared in metadata;
- declared local entities that are missing from the payload;
- deterministic golden snapshots for regression tests in CI.

It runs locally, uses only the Python standard library, and never fetches a
JSON-LD `@context` or any other network resource.

## Demo

The synthetic examples in [`examples/`](examples/) contain the same crate
after a noisy reserialization, plus two real changes: `datePublished` moved by
one day and one CSV value changed.

A text diff rewrites almost every line of `ro-crate-metadata.json`. rocdiff
reports only the meaningful changes:

```console
$ rocdiff compare examples/old examples/new
Differences found (metadata-and-payload):
  ~ entity ./
      datePublished: "2026-01-01" -> "2026-01-02"
  ~ payload data/measurements.csv: {"sha256": "...", "size": 41} -> {"sha256": "...", "size": 41}
```

Exit codes are designed for scripts and CI:

| Exit code | Meaning |
| ---: | --- |
| `0` | No semantic differences |
| `1` | Differences found |
| `2` | Invalid input or another error |

## Install

Install the current release directly from GitHub with pipx:

```console
pipx install git+https://github.com/alexcest97-collab/rocdiff.git
```

Or with pip:

```console
python -m pip install git+https://github.com/alexcest97-collab/rocdiff.git
```

Python 3.11 or newer is required. There are no runtime dependencies.

## Usage

Compare two crate folders:

```console
rocdiff compare old-crate new-crate
```

Compare archives, including `.eln` files whose crate lives in one top-level
folder inside the zip:

```console
rocdiff compare old-crate.zip new-crate.eln
rocdiff compare crate-folder exported-crate.eln
```

Machine-readable output:

```console
rocdiff compare old-crate new-crate --format json
```

Ignore volatile metadata fields:

```console
rocdiff compare old-crate new-crate \
  --ignore-field dateModified \
  --ignore-field sdDatePublished
```

`--ignore-field` accepts a field name, applied at any depth, or a dotted path
such as `creator.name`. It may be repeated.

Skip payload hashing for very large crates:

```console
rocdiff compare old-crate new-crate --no-hash
```

With `--no-hash`, payload comparison uses file sizes only. A same-size content
change will not be detected.

### Golden snapshots

Create a deterministic snapshot:

```console
rocdiff snapshot my-crate -o golden.json
```

Without `-o`, the snapshot JSON is written to stdout.

Verify a regenerated crate against the snapshot:

```console
rocdiff verify regenerated-crate --snapshot golden.json
```

Snapshots contain the normalized entity graph and, for each payload file, its
size and SHA-256 hash (unless `--no-hash` was used). They contain no timestamp,
so regenerating an unchanged crate produces the same snapshot.

Treat snapshots as potentially sensitive: metadata may contain names, email
addresses, identifiers, file names, and hashes of private payload files.

## JSON contracts for CI

`compare --format json` and `verify --format json` write one report object
on exit 0 or 1. `snapshot` writes a different object. For example:

```console
rocdiff snapshot examples/old -o golden.json
rocdiff compare examples/old examples/new --format json
rocdiff verify examples/new --snapshot golden.json --format json
```

The first command produces [this snapshot](examples/snapshot.json). The
other two produce [the same report](examples/report.json) and exit 1:
the date and CSV contents changed, even though the byte count did not.

Both objects carry an integer `schema_version` (currently `1`). Check it
before reading the other fields. Reports and snapshots are versioned
independently of each other and of the package. Within a schema version,
required fields, types and meanings stay stable. Ignore extra fields and
do not depend on whitespace or object key order. Removing or renaming a
field, changing its type or meaning, or extending the set of `change_kind`
values requires a new version of the affected schema.

### Report v1

| Field | Type and meaning |
| --- | --- |
| `equal` | Boolean. True when neither metadata nor payload changed. |
| `change_kind` | String: `none`, `metadata-only`, `payload-only` or `metadata-and-payload`. |
| `entities` | Object: `added` and `removed` are arrays of ID strings; `changed` maps ID → field name → field change. |
| `payload` | Object: `added` and `removed` are arrays of path strings; `modified` maps path → object with `old` and `new` file entries. |
| `diagnostics` | Object with `old` and `new` diagnostic objects. Warnings alone do not make crates unequal. |

A field change has two booleans, `old_present` and `new_present`. Each
corresponding `old` or `new` key exists only when its flag is true. Its
value can be any JSON value, including `null`. For `verify`, the snapshot
is the old side.

### Snapshot v1

| Field | Type and meaning |
| --- | --- |
| `format_version` | Integer `1`, retained for compatibility with older readers. |
| `tool` | String `"rocdiff"`. |
| `graph` | Object with `entities`, a map from normalized ID strings to metadata objects including `@id`. |
| `payload` | Object mapping relative file paths to file entries. |
| `diagnostics` | Diagnostic object, recomputed from the graph and payload on load. |

`verify` also reads older `format_version: 1` snapshots without
`schema_version`. An explicitly unsupported snapshot version is an input
error (exit 2).

In both schemas a **file entry** has an integer `size` in bytes and, when
hashing is enabled, a `sha256` string of 64 lowercase hex digits. `--no-hash`
omits the key. Verification uses sizes alone if either side lacks hashes.
A **diagnostic object** has three arrays of strings: `orphan_payload`
(paths), `missing_declared` (paths) and `blank_nodes` (IDs).

## CI example

```yaml
name: RO-Crate regression check

on: [push, pull_request]

jobs:
  rocdiff:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install git+https://github.com/alexcest97-collab/rocdiff.git
      - run: rocdiff verify build/my-crate --snapshot tests/golden.json
```

## What rocdiff compares

### Metadata graph

- Reads `ro-crate-metadata.json`, or the legacy
  `ro-crate-metadata.jsonld` name.
- Ignores `@graph` order, JSON object key order, and formatting.
- Normalizes local identifiers such as `./data/file.csv` to
  `data/file.csv`, while preserving the crate root `./`.
- Preserves external IRIs and fragment identifiers.
- Sorts `@type`, `sameAs`, `keywords`, and unordered lists of `@id`
  references.
- Preserves list order where order can be meaningful, including `hasPart`,
  `hasMember`, and `itemListElement`.
- Reports changed entities field by field, distinguishing a missing field
  from a field whose value is `null`.

Duplicate `@id` values after normalization are an error: silently choosing
one entity would make the comparison ambiguous.

### Payload

- Inventories every payload file below the crate root, excluding the root
  metadata file itself.
- Streams files through SHA-256; archives are read in place and are never
  extracted to disk.
- Rejects unsafe zip entry paths such as `../outside.txt`.
- Reports orphan payload files and declared local entities missing from the
  payload as diagnostics.

Diagnostics do not by themselves make two otherwise identical crates unequal;
they are shown so metadata/payload drift is visible instead of silent.

## What rocdiff does not do

- It does **not** validate a crate against the RO-Crate specification or any
  profile. Use a validator for conformance checking.
- It does **not** expand JSON-LD or fetch remote `@context` documents.
  Custom contexts that rename terms are therefore compared as written, not by
  their expanded IRIs.
- It does **not** perform RDF graph isomorphism. Blank nodes (`_:b0`) are
  compared literally and reported as a diagnostic; regenerated blank-node
  labels can produce false differences.
- It does **not** inspect the semantic content of payload files. A changed
  CSV, image, or workflow file is reported by path, size, and hash.
- It does **not** follow symbolic links in crate folders.
- It does **not** upload, publish, or transmit crate contents anywhere.

## Privacy

Crates can contain personal data in metadata and sensitive research data in the
payload. rocdiff is local-only: no telemetry, no network requests, no context
fetching, and no archive extraction.

Before sharing a report or snapshot, review it. Entity identifiers, field
values, file names, and hashes can still reveal information about a private
crate. For bug reports, please create a small synthetic crate that reproduces
the problem instead of attaching a real one.

## Development

Run the test suite from a checkout:

```console
PYTHONPATH=src python -m unittest discover -s tests -v
```

Try the examples without installing:

```console
PYTHONPATH=src python -m rocdiff compare examples/old examples/new
```

## Related tools

rocdiff is a general-purpose, local command-line tool for comparing complete
RO-Crate folders and archives, including their payload files, and for golden
snapshot verification in CI.

Related projects solve narrower or format-specific problems:

- [ELN Metadata Diff Viewer](https://achimw.codeberg.page/eln-metadata-diff/)
  shows RO-Crate metadata differences for `.eln` files changed in a GitHub
  pull request or GitLab merge request.
- [DataLab Capsule](https://github.com/DataLab-Platform/DataLab-Capsule)
  provides semantic diffs for its own `.dlcapsule` profile.
- [box-cli](https://github.com/souvenance-org/box_cli) diffs Souvenance
  `.mem` boxes and can export them as RO-Crates.

These projects are independent. Mentioning them here is acknowledgement, not
affiliation or endorsement.

## License and affiliation

rocdiff is free and open-source software under the [MIT License](LICENSE).
It is a community tool, not an official RO-Crate project, and it is not
affiliated with or endorsed by the RO-Crate community. “RO-Crate” is used
descriptively to identify the format this tool reads; no RO-Crate logos or
other project artwork are included.
