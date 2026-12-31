# Changelog

All notable changes to rocdiff will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- JSON reports and golden snapshots now include `schema_version`. Existing
  `format_version: 1` snapshots remain readable. See the README for the v1
  fields, examples and compatibility rules.

## [0.1.0] - 2026-12-31

### Added

- Semantic comparison of RO-Crate metadata graphs and payload inventories.
- Support for crate folders, `.zip` archives, and `.eln` archives with a
  single nested crate root.
- Deterministic golden snapshots and verification for CI regression tests.
- Text and JSON reports, repeatable `--ignore-field`, and `--no-hash`.
- Diagnostics for orphan payload files, missing declared local entities, and
  blank nodes.
