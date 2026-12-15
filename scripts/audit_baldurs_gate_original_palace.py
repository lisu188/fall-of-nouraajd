# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the four original palace patch resources with the installed Enhanced Edition archive."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct

if __package__:
    from . import audit_candlekeep_source as source
    from .audit_baldurs_gate_palace import compiledBlockFacts, encodeReport
    from .build_baldurs_gate_prison_source_fixture import expressionFacts
else:
    import audit_candlekeep_source as source
    from audit_baldurs_gate_palace import compiledBlockFacts, encodeReport
    from build_baldurs_gate_prison_source_fixture import expressionFacts


def originalPalaceFacts(resources, actions, triggers):
    """Extract the duke vitality, dialogue timer setter, and its distinct compiled consumers."""
    dukes = {}
    for duke in ("BELT", "LIIA"):
        data = resources[duke + ".CRE"]
        row, _, _ = source.parseCreature(data)
        current_hp, max_hp = struct.unpack_from("<hh", data, 0x24)
        dukes[duke] = {"currentHp": current_hp, "maxHp": max_hp, "deathVariable": row["death_variable"]}
    dialog, _, _ = source.parseDialogue(resources["SAREVO.DLG"])
    setters = []
    for state_index, state in enumerate(dialog["states"]):
        first = state["first_transition"]
        for transition_index in range(first, first + state["transition_count"]):
            edge = dialog["transitions"][transition_index]
            facts = expressionFacts(edge.get("action"))
            if any(row.get("op") == "SetGlobalTimer" and row["args"][:2] == ["SarevokRun", "GLOBAL"] for row in facts):
                setters.append(
                    {
                        "state": state_index,
                        "transition": transition_index,
                        "lineStrref": state["text_strref"],
                        "actions": facts,
                    }
                )
    script, _, warnings = source.parseScript(resources["SAREVOK.BCS"], actions, triggers)
    if warnings or script["warnings"]:
        raise source.AuditError("Unresolved SAREVOK.BCS opcode")
    block_count = len(re.findall(r"(?m)^CR\s*$", script["compiled_text"])) // 2
    consumers = []
    for number in range(block_count):
        block = compiledBlockFacts("SAREVOK", number, script)
        if any(
            c["operation"] == "HPLT"
            or (c["operation"] == "GlobalTimerExpired" and c["strings"][:2] == ["SarevokRun", "GLOBAL"])
            for c in block["conditions"]
        ):
            consumers.append(block)
    return {
        "resources": {
            name: {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
            for name, body in sorted(resources.items())
        },
        "dukes": dukes,
        "timerDialogue": setters,
        "timerAndHpBlocks": consumers,
    }


def auditOriginalPalace(game_root, original_override):
    """Compare four supplied BG1 patch resources to the installed EE base archive."""
    index = source.ResourceIndex(game_root)
    ids = {name: index.read(name, "IDS", "base")[0] for name in ("ACTION", "TRIGGER")}
    decoders = [source.parseIds(ids[name]) for name in ("ACTION", "TRIGGER")]
    names = ("BELT.CRE", "LIIA.CRE", "SAREVO.DLG", "SAREVOK.BCS")
    paths = {}
    for path in Path(original_override).iterdir():
        name = path.name.upper()
        if name in names and path.is_file():
            if name in paths:
                raise source.AuditError("Ambiguous original palace resource " + name)
            paths[name] = path
    missing = set(names) - paths.keys()
    if missing:
        raise source.AuditError("Missing original palace resources: " + ", ".join(sorted(missing)))
    classic = {name: path.read_bytes() for name, path in paths.items()}
    enhanced = {name: index.read(*name.split("."), "base")[0] for name in names}
    return {
        "schemaVersion": 1,
        "scope": "Four BG1 1.1.4315 international patch records compared with installed Enhanced Edition base resources",
        "originalParityEstablished": False,
        "creHpOffsets": {"current": 36, "maximum": 38},
        "opcodeNamesFrom": {
            "edition": "Enhanced Edition base",
            "sha256": {name: hashlib.sha256(body).hexdigest() for name, body in ids.items()},
        },
        "original": originalPalaceFacts(classic, *decoders),
        "enhancedEdition": originalPalaceFacts(enhanced, *decoders),
        "limitations": [
            "The original patch omits AR0108, ENDCUT01 and the six disguise and replacement creature resources.",
            "The value 10 is the literal timer argument; a conversion to native turns needs separate evidence.",
            "Original SAREVOK.BCS has a separate HP-triggered dialogue. Its Winski extraction block tests the timer, behavior, visibility and Winski's absence.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-root", type=Path, required=True)
    parser.add_argument("--original-override", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = auditOriginalPalace(args.game_root, args.original_override)
    encoded = encodeReport(result).encode("utf-8")
    with args.output.open("xb") as stream:
        stream.write(encoded)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "resources": len(result["original"]["resources"]),
                "originalParityEstablished": result["originalParityEstablished"],
            }
        )
    )


if __name__ == "__main__":
    main()
