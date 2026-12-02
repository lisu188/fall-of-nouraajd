#!/usr/bin/env python3
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Audit the patched original palace basement placement and the supporting EE actor records."""

import argparse
import json
from pathlib import Path
import re
import struct

try:
    from . import audit_baldurs_gate_palace as palace
    from . import audit_candlekeep_source as source
except ImportError:
    import audit_baldurs_gate_palace as palace
    import audit_candlekeep_source as source


PATCH_AREA_SHA256 = "f2c0a1ea7e53d3159b8812d9f45504ab6abcac2b00adf3a09059fe3ed6fa89d9"
SCRIPT_NAMES = ("SLAVE", "RUNENEMY", "WTASIGHT")


PATCH_ENGINE_SHA256 = "eeff4ad22b7aef78b8a94ccb599a37634cec9806ceb0916f86bcb99e5776c131"
PATCH_TLK_SHA256 = "5dcbcbab5df9f808b42d0d1ffa88e63ce264f0aeb3f8682f4da2e7d661635678"


def auditOriginalLock(engine_path, tlk_path, dialogue_strrefs):
    engine = Path(engine_path).read_bytes()
    if source.sha256(engine) != PATCH_ENGINE_SHA256:
        raise ValueError("Expected BGMain.exe from the original international 1.1.4315 patch")
    tlk = Path(tlk_path).read_bytes()
    if source.sha256(tlk) != PATCH_TLK_SHA256:
        raise ValueError("Expected English dialog.tlk from the original international 1.1.4315 patch")

    # This exact PE image maps .text VA 0x401000 to file offset 0x400.
    def word(address, fmt="I"):
        return struct.unpack_from("<" + fmt, engine, address - 0x401000 + 0x400)[0]

    def feedback(push_address, call_address, strref_offset):
        kind = word(push_address + 1, "B")
        dispatcher = call_address + 5 + word(call_address + 1, "i")
        table = word(0x716E1F + 3)
        base = word(0x716E03 + 2, "B")
        handler = word(table + (kind - base) * 4)
        return {
            "feedbackKind": kind,
            "dispatcherVA": dispatcher,
            "handlerVA": handler,
            "strref": word(handler + strref_offset),
        }

    actions = {}
    for action, compare, good, bad, strref_deltas in (
        ("pick", 0x749100, (0x7493C7, 0x7493CF), (0x74965B, 0x749663), (42, 43)),
        ("bash", 0x74A7AC, (0x74A7BD, 0x74A7C5), (0x74ACDF, 0x74ACE7), (43, 43)),
    ):
        # cmp eax, imm8 then jae rel32 (unsigned threshold).
        branch = compare + 3
        if word(compare, "H") != 0xF883 or word(branch, "H") != 0x830F:
            raise ValueError("Unexpected comparison or branch opcode in the original lock action")
        actions[action] = {
            "compareVA": compare,
            "objectLockOffset": word(compare - 4),
            "rejectAtOrAbove": word(compare + 2, "B"),
            "rejectionVA": branch + 6 + word(branch + 2, "i"),
            "success": feedback(*good, strref_deltas[0]),
            "failure": feedback(*bad, strref_deltas[1]),
        }
    text_start = struct.unpack_from("<I", tlk, 14)[0]
    strrefs = set(dialogue_strrefs)
    for result in actions.values():
        strrefs.update(result[k]["strref"] for k in ("success", "failure"))
    strings = {}
    for strref in sorted(strrefs):
        offset, length = struct.unpack_from("<II", tlk, 18 + strref * 26 + 18)
        strings[str(strref)] = {
            "length": length,
            "sha256": source.sha256(tlk[text_start + offset : text_start + offset + length]),
        }
    return {
        "patch": "international 1.1.4315",
        "engine": {"sha256": PATCH_ENGINE_SHA256, "size": len(engine)},
        "englishTlk": {"sha256": PATCH_TLK_SHA256, "size": len(tlk), "strrefs": strings},
        "load": {
            "areaFieldReadVA": 0x46BE08,
            "areaLockOffset": word(0x46BE08 + 3, "B"),
            "storeVA": 0x46BE0C,
            "objectLockOffset": word(0x46BE0C + 3),
        },
        "actions": actions,
    }


def auditCaptive(original_area, game_root):
    raw_area = Path(original_area).read_bytes()
    if source.sha256(raw_area) != PATCH_AREA_SHA256:
        raise ValueError("Expected AR0111.ARE from the original international 1.1.4315 patch")
    area = source.parseArea(raw_area)[0]
    placement = area["actors"][3]
    if placement["creature"] != "SLAVE4":
        raise ValueError("The fourth original basement placement must be SLAVE4")
    index = source.ResourceIndex(game_root)
    fingerprints = {}

    def supporting(name, ext):
        data, origin = index.read(name, ext, "base")
        fingerprints[name + "." + ext] = {"sha256": source.sha256(data), "size": len(data), "origin": origin["source"]}
        return data

    ee_area = source.parseArea(supporting("AR0111", "ARE"))[0]
    chest = area["containers"][0]
    ee_chest = ee_area["containers"][0]
    if {key for key in chest if chest[key] != ee_chest[key]} != {"lock_difficulty"}:
        raise ValueError("Review the first basement container's changed ownership, position or lock record")
    raw_creature = supporting("SLAVE4", "CRE")
    reader = source.Binary(raw_creature)
    creature = source.parseCreature(raw_creature)[0]
    creature.update(palace.creatureMetadata(raw_creature))
    creature.update(animation=reader.number(0x28), gender=reader.number(0x275, "B"))
    raw_dialogue = supporting("SLAVE4", "DLG")
    reader = source.Binary(raw_dialogue)
    dialogue = source.parseDialogue(raw_dialogue)[0]
    states = []
    for i, offset in enumerate(reader.table(reader.number(12), reader.number(8), 16)):
        state = palace.dialogueStateFact("SLAVE4", i, dialogue)
        priority = reader.number(offset + 12)
        state["triggerIndex"] = None if priority == 0xFFFFFFFF else priority
        state["speakerStrref"] = dialogue["states"][i]["text_strref"]
        states.append(state)
    scripts = {}
    tables = [source.parseIds(supporting(name, "IDS")) for name in ("ACTION", "TRIGGER")]
    for name in SCRIPT_NAMES:
        parsed = source.parseScript(supporting(name, "BCS"), *tables)[0]
        blocks = len(re.findall(r"(?m)^CR\r?$", parsed["compiled_text"])) // 2
        facts = [palace.compiledBlockFacts(name, number, parsed) for number in range(blocks)]
        responses = palace.responseFacts(parsed)
        for block in facts:
            action_ids = {row["sourceId"] for row in block["actions"]}
            block["responses"] = []
            for response in responses:
                ids = [f"{name}.BCS#offset{r['offset']}" for r in response["records"]]
                if ids and set(ids).issubset(action_ids):
                    block["responses"].append({"weight": response["weight"], "actionIds": ids})
            if [i for row in block["responses"] for i in row["actionIds"]] != [r["sourceId"] for r in block["actions"]]:
                raise ValueError("Unclassified response group in " + block["sourceId"])
        scripts[name] = facts
    outside = source.parseDialogue(supporting("SLAVLEAD", "DLG"))[0]
    producers = [
        edge
        for i in range(len(outside["states"]))
        for edge in palace.dialogueStateFact("SLAVLEAD", i, outside)["edges"]
        if {"op": "SetGlobal", "args": ["FREESLAV", "GLOBAL", 1]} in edge["actions"]
    ]
    if len(producers) != 1:
        raise ValueError("Expected one independent FREESLAV producer in the outside mine dialogue")
    return {
        "schemaVersion": 1,
        "originalParityEstablished": False,
        "classicPlacement": {
            "sourceId": "AR0111#actor4",
            "patch": "international 1.1.4315",
            "areaSha256": PATCH_AREA_SHA256,
            **placement,
        },
        "supportingSource": "Installed BG1EE base KEY/BIFF records; original CRE, DLG and BCS behavior remains unverified.",
        "eeAreaActorCodes": [row["creature"] for row in ee_area["actors"]],
        "classicContainerLock": {
            "sourceId": "AR0111#container1",
            "name": chest["name"],
            "position": chest["position"],
            "originalDifficulty": chest["lock_difficulty"],
            "eeDifficulty": ee_chest["lock_difficulty"],
            "otherParsedFieldsEqual": True,
        },
        "resources": fingerprints,
        "creature": creature,
        "dialogueStates": states,
        "scriptBlocks": scripts,
        "outsideMineProducer": producers[0],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--classic-area", required=True, type=Path)
    parser.add_argument("--game-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--classic-engine", type=Path, help="Patched BGMain.exe for the original lock action audit")
    parser.add_argument("--classic-tlk", type=Path, help="Patched original English dialog.tlk")
    args = parser.parse_args()
    if bool(args.classic_engine) != bool(args.classic_tlk):
        parser.error("--classic-engine and --classic-tlk must be supplied together")
    report = auditCaptive(args.classic_area, args.game_root)
    if args.classic_engine:
        strrefs = [s["speakerStrref"] for s in report["dialogueStates"]]
        strrefs.extend(
            e["replyStrref"] for s in report["dialogueStates"] for e in s["edges"] if e["replyStrref"] is not None
        )
        report["originalEngineLock"] = auditOriginalLock(args.classic_engine, args.classic_tlk, strrefs)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
