#!/usr/bin/env python3
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Audit ordered container types in city areas and compare the available original BG1 patch records."""

import argparse
import hashlib
import json
from pathlib import Path

try:
    from scripts.audit_candlekeep_source import Binary, ResourceIndex
except ModuleNotFoundError:
    from audit_candlekeep_source import Binary, ResourceIndex


FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures"
OUTPUT = FIXTURES / "baldurs_gate_city_container_types.json"
# Area members in the international 1.1.4315 original BG1 patch.
CLASSIC_SHA256 = {
    "AR0109": "1a09832a6bf35cc1ee49b101ad55c6d015df34be3adb105225c7efa67f0c02af",
    "AR0111": "f2c0a1ea7e53d3159b8812d9f45504ab6abcac2b00adf3a09059fe3ed6fa89d9",
    "AR0145": "c0421ac176f55fac691db1985176bb9cc6c30dc4a10df2182b8d90e2cf0e9acb",
    "AR0146": "5ea7668250a4544a71529bdfffd6b8e5e57c98c683d3342f32fa5a90d5a25c9d",
}


def containerRecords(data, expected_hash):
    if hashlib.sha256(data).hexdigest() != expected_hash:
        raise ValueError("Unexpected city ARE fingerprint")
    reader = Binary(data)
    reader.signature(b"AREAV1.0", 0x11C)
    return [
        (
            reader.text(row, 32),
            [reader.number(row + 32, "H"), reader.number(row + 34, "H")],
            reader.number(row + 36, "H"),
        )
        for row in reader.table(reader.number(0x70), reader.number(0x74, "H"), 0xC0)
    ]


def audit(game_root, classic_override):
    source = json.loads((FIXTURES / "baldurs_gate_city_source.json").read_text(encoding="utf-8"))
    index = ResourceIndex(game_root)
    areas = {}
    patch_areas = {}
    for code, area in sorted(source["areas"].items()):
        rows = containerRecords(index.read(code, "ARE", view="base")[0], area["sha256"])
        if [(name, position) for name, position, _ in rows] != [
            (row["name"], row["position"]) for row in area["containers"]
        ]:
            raise ValueError("Unexpected city container identities in " + code)
        areas[code] = {"sha256": area["sha256"], "types": [kind for _, _, kind in rows]}
        if code in CLASSIC_SHA256:
            raw = (classic_override / (code[:1] + code[1:].lower() + ".ARE")).read_bytes()
            classic = containerRecords(raw, CLASSIC_SHA256[code])
            if [(name, kind) for name, _, kind in rows] != [(name, kind) for name, _, kind in classic]:
                raise ValueError("Classic city container identities/types differ in " + code)
            patch_areas[code] = {
                "sha256": CLASSIC_SHA256[code],
                "matchedNamesAndTypes": len(classic),
                "differentPositions": [i for i, (old, new) in enumerate(zip(classic, rows), 1) if old[1] != new[1]],
            }
    return {
        "sourceEdition": "Installed BG1EE base archives",
        "originalParityEstablished": False,
        "classicPatch14315": patch_areas,
        "areas": areas,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-root", type=Path, required=True)
    parser.add_argument("--classic-override", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = audit(args.game_root, args.classic_override)
    if args.check:
        return int(result != json.loads(args.output.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
