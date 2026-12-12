# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Extract the Charm Person target profiles used by the city conversion."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import struct

try:
    from scripts.audit_candlekeep_source import ResourceIndex, parseArea
except ModuleNotFoundError:
    from audit_candlekeep_source import ResourceIndex, parseArea


def sourceProfiles(source, index, classic_dir):
    originals = {p.name.upper(): p for p in classic_dir.iterdir() if p.is_file()}
    groups = defaultdict(list)
    classic_hashes = {}
    gear = {}
    creatures = dict(source["creatures"])
    added = {}
    for area in sorted(source["areas"]):
        area_path = originals.get(area + ".ARE")
        if area_path is None:
            continue
        raw = area_path.read_bytes()
        for ordinal, actor in enumerate(parseArea(raw)[0]["actors"], 1):
            code = actor["creature"]
            if not code or actor.get("embedded_creature") or code in creatures:
                continue
            fingerprint = hashlib.sha256(index.read(code, "CRE", "base")[0]).hexdigest()
            creatures[code] = {"sha256": fingerprint}
            added[code] = {
                "originalActor": f"{area}#actor{ordinal}",
                "originalAreaSha256": hashlib.sha256(raw).hexdigest(),
                "eeBaseCreatureSha256": fingerprint,
            }
    for code, creature in sorted(creatures.items()):
        if creature.get("excludedAddition"):
            continue
        name = code + ".CRE"
        data = index.read(code, "CRE", "base")[0]
        if hashlib.sha256(data).hexdigest() != creature["sha256"]:
            raise ValueError("City CRE fingerprint changed: " + name)
        if name in originals:
            data = originals[name].read_bytes()
            classic_hashes[name] = hashlib.sha256(data).hexdigest()
        if data[:8] != b"CRE V1.0":
            raise ValueError(name)
        # Humanoids only. Explicitly exclude ogres and unreleased petrified figures.
        if data[0x271] != 1 or data[0x272] == 113:
            continue
        save = struct.unpack_from("b", data, 0x58)[0]
        resistance = max(0, min(100, struct.unpack_from("b", data, 0x5D)[0]))
        offset, count = struct.unpack_from("<II", data, 0x2C4)
        width = 48 if data[0x33] == 0 else 264
        assert offset + count * width <= len(data)
        immune = False
        for i in range(count):
            at = offset + i * width
            op, p2 = (
                (struct.unpack_from("<H", data, at)[0], struct.unpack_from("<I", data, at + 8)[0])
                if width == 48
                else (struct.unpack_from("<I", data, at + 8)[0], struct.unpack_from("<I", data, at + 24)[0])
            )
            immune = immune or (op == 101 and p2 == 5)
        groups[save, resistance, immune].append(code)
    for code in sorted(source["items"]):
        name = code + ".ITM"
        data = originals[name].read_bytes() if name in originals else index.read(code, "ITM", "base")[0]
        if data[:8] != b"ITM V1  ":
            raise ValueError(name)
        effect, first, count = struct.unpack_from("<IHH", data, 0x6A)
        assert not count or effect + 48 * (first + count) <= len(data)
        immunity = False
        for i in range(first, first + count):
            at = effect + 48 * i
            op = struct.unpack_from("<H", data, at)[0]
            p2 = struct.unpack_from("<I", data, at + 8)[0]
            resref = data[at + 20 : at + 28].rstrip(b"\0").upper()
            immunity = immunity or (op == 101 and p2 == 5) or (op == 206 and resref == b"SPWI104")
        if immunity:
            gear[code] = hashlib.sha256(data).hexdigest()
    return {
        "genuineClassicCreOverrides": classic_hashes,
        "additionalOriginalPlacements": added,
        "protectionWhileEquipped": gear,
        "groups": [
            {"saveVsSpell": k[0], "magicResistance": k[1], "innateCharmImmunity": k[2], "creatures": v}
            for k, v in sorted(groups.items())
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_root", type=Path)
    parser.add_argument("classic_override", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = json.loads(
        (Path(__file__).resolve().parents[1] / "tests/fixtures/baldurs_gate_city_source.json").read_text(
            encoding="utf-8"
        )
    )
    report = sourceProfiles(source, ResourceIndex(args.game_root), args.classic_override)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
