from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from rocdiff.core import (  # noqa: E402
    RocdiffError,
    compare_crates,
    load_crate,
    load_snapshot,
    make_snapshot,
)


def base_metadata() -> dict:
    return {
        "@context": "https://w3id.org/ro/crate/1.1/context",
        "@graph": [
            {
                "@id": "ro-crate-metadata.json",
                "@type": "CreativeWork",
                "about": {"@id": "./"},
                "conformsTo": {"@id": "https://w3id.org/ro/crate/1.1"},
            },
            {
                "@id": "./",
                "@type": "Dataset",
                "name": "Synthetic crate",
                "dateModified": "2026-01-01",
                "hasPart": [
                    {"@id": "data/a.csv"},
                    {"@id": "data/b.csv"},
                ],
                "creator": [{"@id": "#person-2"}, {"@id": "#person-1"}],
            },
            {"@id": "data/a.csv", "@type": "File", "name": "A"},
            {"@id": "data/b.csv", "@type": "File", "name": "B"},
            {"@id": "#person-1", "@type": ["Person", "Thing"], "name": "Invented One"},
            {"@id": "#person-2", "@type": "Person", "name": "Invented Two"},
        ],
    }


class RocdiffTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_crate(
        self,
        name: str,
        metadata: dict | None = None,
        files: dict[str, bytes] | None = None,
        metadata_name: str = "ro-crate-metadata.json",
    ) -> Path:
        crate = self.root / name
        crate.mkdir(parents=True)
        (crate / metadata_name).write_text(
            json.dumps(metadata or base_metadata()), encoding="utf-8"
        )
        for relative, content in (
            files if files is not None else {"data/a.csv": b"a\n", "data/b.csv": b"b\n"}
        ).items():
            path = crate / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return crate

    def write_zip(
        self,
        name: str,
        metadata: dict | None = None,
        files: dict[str, bytes] | None = None,
        prefix: str = "",
        metadata_name: str = "ro-crate-metadata.json",
    ) -> Path:
        archive = self.root / name
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr(
                prefix + metadata_name,
                json.dumps(metadata or base_metadata()),
            )
            for relative, content in (
                files
                if files is not None
                else {"data/a.csv": b"a\n", "data/b.csv": b"b\n"}
            ).items():
                zipped.writestr(prefix + relative, content)
        return archive

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(SRC)
        return subprocess.run(
            [sys.executable, "-m", "rocdiff", *args],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_reordering_and_path_spelling_are_noops(self) -> None:
        old = self.write_crate("old")
        metadata = base_metadata()
        metadata["@graph"] = list(reversed(metadata["@graph"]))
        root_entity = next(e for e in metadata["@graph"] if e["@id"] == "./")
        root_entity["hasPart"] = [
            {"@id": "./data/a.csv"},
            {"@id": "./data/b.csv"},
        ]
        root_entity["creator"] = [{"@id": "#person-1"}, {"@id": "#person-2"}]
        person = next(e for e in metadata["@graph"] if e["@id"] == "#person-1")
        person["@type"] = ["Thing", "Person"]
        for entity in metadata["@graph"]:
            if entity["@id"].startswith("data/"):
                entity["@id"] = "./" + entity["@id"]
        new = self.write_crate("new", metadata)
        report = compare_crates(load_crate(old), load_crate(new))
        self.assertTrue(report["equal"])
        self.assertEqual(report["change_kind"], "none")

    def test_haspart_order_is_preserved(self) -> None:
        old = self.write_crate("old")
        metadata = base_metadata()
        root_entity = next(e for e in metadata["@graph"] if e["@id"] == "./")
        root_entity["hasPart"] = list(reversed(root_entity["hasPart"]))
        new = self.write_crate("new", metadata)
        report = compare_crates(load_crate(old), load_crate(new))
        self.assertFalse(report["equal"])
        self.assertIn("hasPart", report["entities"]["changed"]["./"])

    def test_folder_zip_and_eln_are_equivalent(self) -> None:
        folder = self.write_crate("folder")
        archive = self.write_zip("crate.zip")
        eln = self.write_zip("crate.eln", prefix="exported-crate/")
        folder_data = load_crate(folder)
        self.assertTrue(compare_crates(folder_data, load_crate(archive))["equal"])
        self.assertTrue(compare_crates(folder_data, load_crate(eln))["equal"])

    def test_legacy_metadata_name(self) -> None:
        crate = self.write_crate(
            "legacy", metadata_name="ro-crate-metadata.jsonld"
        )
        self.assertEqual(load_crate(crate).metadata_name, "ro-crate-metadata.jsonld")

    def test_metadata_only_change(self) -> None:
        old = self.write_crate("old")
        metadata = base_metadata()
        metadata["@graph"][1]["name"] = "Renamed synthetic crate"
        new = self.write_crate("new", metadata)
        report = compare_crates(load_crate(old), load_crate(new))
        self.assertEqual(report["change_kind"], "metadata-only")
        change = report["entities"]["changed"]["./"]["name"]
        self.assertEqual(change["old"], "Synthetic crate")
        self.assertEqual(change["new"], "Renamed synthetic crate")

    def test_payload_only_change(self) -> None:
        old = self.write_crate("old")
        new = self.write_crate(
            "new", files={"data/a.csv": b"changed\n", "data/b.csv": b"b\n"}
        )
        report = compare_crates(load_crate(old), load_crate(new))
        self.assertEqual(report["change_kind"], "payload-only")
        self.assertIn("data/a.csv", report["payload"]["modified"])

    def test_added_removed_entities_and_payload(self) -> None:
        old = self.write_crate("old")
        metadata = base_metadata()
        metadata["@graph"] = [
            entity for entity in metadata["@graph"] if entity["@id"] != "#person-2"
        ]
        metadata["@graph"].append(
            {"@id": "#person-3", "@type": "Person", "name": "Invented Three"}
        )
        new = self.write_crate(
            "new", metadata, files={"data/a.csv": b"a\n", "data/c.csv": b"c\n"}
        )
        report = compare_crates(load_crate(old), load_crate(new))
        self.assertEqual(report["entities"]["added"], ["#person-3"])
        self.assertEqual(report["entities"]["removed"], ["#person-2"])
        self.assertEqual(report["payload"]["added"], ["data/c.csv"])
        self.assertEqual(report["payload"]["removed"], ["data/b.csv"])

    def test_drift_diagnostics_orphan_and_missing_declared(self) -> None:
        crate = self.write_crate(
            "drift",
            files={"data/a.csv": b"a\n", "undeclared.txt": b"orphan\n"},
        )
        diagnostics = load_crate(crate).diagnostics
        self.assertEqual(diagnostics["orphan_payload"], ["undeclared.txt"])
        self.assertEqual(diagnostics["missing_declared"], ["data/b.csv"])

    def test_ignore_field(self) -> None:
        old = self.write_crate("old")
        metadata = base_metadata()
        metadata["@graph"][1]["dateModified"] = "2026-02-01"
        new = self.write_crate("new", metadata)
        report = compare_crates(
            load_crate(old, ignore_fields=["dateModified"]),
            load_crate(new, ignore_fields=["dateModified"]),
        )
        self.assertTrue(report["equal"])

    def test_snapshot_roundtrip_and_tamper_detection(self) -> None:
        crate = self.write_crate("crate")
        snapshot = make_snapshot(load_crate(crate))
        snapshot_path = self.root / "golden.json"
        snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
        expected = load_snapshot(snapshot_path)
        self.assertTrue(compare_crates(expected, load_crate(crate))["equal"])

        tampered = copy.deepcopy(snapshot)
        tampered["payload"]["data/a.csv"]["sha256"] = "0" * 64
        snapshot_path.write_text(json.dumps(tampered), encoding="utf-8")
        report = compare_crates(load_snapshot(snapshot_path), load_crate(crate))
        self.assertFalse(report["equal"])
        self.assertIn("data/a.csv", report["payload"]["modified"])

    def test_no_hash_compares_size_only(self) -> None:
        old = self.write_crate("old")
        new = self.write_crate(
            "new", files={"data/a.csv": b"z\n", "data/b.csv": b"b\n"}
        )
        self.assertFalse(compare_crates(load_crate(old), load_crate(new))["equal"])
        report = compare_crates(
            load_crate(old, hash_payload=False),
            load_crate(new, hash_payload=False),
        )
        self.assertTrue(report["equal"])
        self.assertNotIn("sha256", load_crate(old, hash_payload=False).payload["data/a.csv"])

    def test_invalid_inputs_raise_clear_errors(self) -> None:
        missing = self.root / "missing"
        missing.mkdir()
        with self.assertRaisesRegex(RocdiffError, "missing ro-crate-metadata"):
            load_crate(missing)

        invalid_json = self.root / "invalid-json"
        invalid_json.mkdir()
        (invalid_json / "ro-crate-metadata.json").write_text("{nope", encoding="utf-8")
        with self.assertRaisesRegex(RocdiffError, "invalid metadata JSON"):
            load_crate(invalid_json)

        no_graph = self.write_crate("no-graph", {"@context": "example"})
        with self.assertRaisesRegex(RocdiffError, "missing @graph"):
            load_crate(no_graph)

        not_zip = self.root / "not-a-crate.zip"
        not_zip.write_bytes(b"not a zip")
        with self.assertRaisesRegex(RocdiffError, "invalid zip archive"):
            load_crate(not_zip)

    def test_zip_slip_path_is_rejected_without_extraction(self) -> None:
        archive = self.root / "unsafe.eln"
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr("ro-crate-metadata.json", json.dumps(base_metadata()))
            zipped.writestr("../outside.txt", "escape")
        with self.assertRaisesRegex(RocdiffError, "unsafe path"):
            load_crate(archive)
        self.assertFalse((self.root / "outside.txt").exists())

    def test_duplicate_id_is_an_error(self) -> None:
        metadata = base_metadata()
        metadata["@graph"].append({"@id": "./data/a.csv", "@type": "File"})
        crate = self.write_crate("duplicate", metadata)
        with self.assertRaisesRegex(RocdiffError, "duplicate @id"):
            load_crate(crate)

    def test_blank_nodes_are_diagnosed_and_compared_literally(self) -> None:
        metadata = base_metadata()
        metadata["@graph"].append({"@id": "_:b0", "@type": "Thing"})
        old = self.write_crate("old", metadata)
        changed = copy.deepcopy(metadata)
        changed["@graph"][-1]["@id"] = "_:b1"
        new = self.write_crate("new", changed)
        self.assertEqual(load_crate(old).diagnostics["blank_nodes"], ["_:b0"])
        report = compare_crates(load_crate(old), load_crate(new))
        self.assertEqual(report["entities"]["added"], ["_:b1"])
        self.assertEqual(report["entities"]["removed"], ["_:b0"])

    def test_cli_json_output_and_exit_codes(self) -> None:
        old = self.write_crate("old")
        same = self.write_crate("same")
        result = self.run_cli("compare", str(old), str(same), "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["equal"])
        self.assertEqual(report["schema_version"], 1)

        metadata = base_metadata()
        metadata["@graph"][1]["name"] = "Changed"
        changed = self.write_crate("changed", metadata)
        result = self.run_cli("compare", str(old), str(changed), "--format", "json")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["change_kind"], "metadata-only")

        result = self.run_cli("compare", str(old), str(self.root / "absent"))
        self.assertEqual(result.returncode, 2)
        self.assertIn("path does not exist", result.stderr)

    def test_cli_snapshot_stdout_file_and_verify(self) -> None:
        crate = self.write_crate("crate")
        result = self.run_cli("snapshot", str(crate))
        self.assertEqual(result.returncode, 0, result.stderr)
        snapshot = json.loads(result.stdout)
        self.assertEqual(snapshot["format_version"], 1)
        self.assertIn("data/a.csv", snapshot["payload"])

        snapshot_path = self.root / "golden.json"
        result = self.run_cli("snapshot", str(crate), "-o", str(snapshot_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_cli(
            "verify", str(crate), "--snapshot", str(snapshot_path)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No semantic differences", result.stdout)

    def test_documented_snapshot_and_report(self) -> None:
        examples = ROOT / "examples"
        golden = examples / "snapshot.json"
        expected = json.loads((examples / "report.json").read_text(encoding="utf-8"))
        result = self.run_cli("snapshot", "examples/old")
        self.assertEqual(result.returncode, 0, result.stderr)
        snapshot = json.loads(result.stdout)
        self.assertIs(type(snapshot["schema_version"]), int)
        self.assertEqual(snapshot, json.loads(golden.read_text(encoding="utf-8")))

        for args in (
            ("compare", "examples/old", "examples/new"),
            ("verify", "examples/new", "--snapshot", str(golden)),
        ):
            with self.subTest(command=args[0]):
                result = self.run_cli(*args, "--format", "json")
                self.assertEqual(result.returncode, 1, result.stderr)
                report = json.loads(result.stdout)
                self.assertIs(type(report["schema_version"]), int)
                self.assertEqual(report, expected)

    def test_snapshot_schema_compatibility(self) -> None:
        crate = load_crate(self.write_crate("crate"))
        snapshot = make_snapshot(crate)
        path = self.root / "snapshot.json"
        # Older format_version 1 snapshots have no schema_version.
        snapshot.pop("schema_version", None)
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        self.assertTrue(compare_crates(crate, load_snapshot(path))["equal"])

        for version in (2, "1", None, True, 1.0):
            with self.subTest(version=version):
                snapshot["schema_version"] = version
                path.write_text(json.dumps(snapshot), encoding="utf-8")
                with self.assertRaisesRegex(RocdiffError, "schema_version"):
                    load_snapshot(path)

    def test_cli_verify_no_hash_snapshot(self) -> None:
        crate = self.write_crate("crate")
        snapshot_path = self.root / "golden-no-hash.json"
        result = self.run_cli(
            "snapshot", str(crate), "--no-hash", "-o", str(snapshot_path)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(snapshot_path.read_text(encoding="utf-8"))["payload"]
        self.assertEqual(payload["data/a.csv"], {"size": 2})
        result = self.run_cli(
            "verify", str(crate), "--snapshot", str(snapshot_path), "--no-hash"
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
