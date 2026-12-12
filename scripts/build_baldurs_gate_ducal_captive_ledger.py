# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Map original palace placement and separately sourced supporting interactions."""

CAPTIVE_PATH = "tests/fixtures/baldurs_gate_ducal_captive.json"


def addCaptiveObligations(source, config, methods, add):
    actor_id = "cityAr0111Actor4"
    dialog_id = actor_id + "Dialog"
    placement = source["classicPlacement"]
    original_area_hash = placement["areaSha256"]
    area = "AR0111"
    actor = config.get(actor_id, {}).get("properties", {})
    dialog = config.get(dialog_id, {}).get("properties", {})
    dialog_methods = methods.get("BaldursGateDialog", set())
    targets = (
        [actor_id]
        if actor.get("sourceActor") == placement["sourceId"]
        and actor.get("plugin_cityCreatureSha256") == source["resources"]["SLAVE4.CRE"]["sha256"]
        and actor.get("plugin_cityOriginalAreaSha256") == original_area_hash
        else []
    )
    dialogue_targets = (
        [dialog_id]
        if targets
        and dialog.get("actorId") == actor_id
        and {"ducalCaptiveState", "canSpeakDucalCaptive", "canSpeakCharmedDucalCaptive"} <= dialog_methods
        else []
    )

    def proof(pointer, resource, original=False):
        digest = original_area_hash if original else source["resources"][resource]["sha256"]
        return [{"fixture": CAPTIVE_PATH, "pointer": pointer, "resource": resource, "sha256": digest}]

    engine = source["originalEngineLock"]

    def originalEngineProof(pointer, resource, digest):
        return {
            "fixture": CAPTIVE_PATH,
            "pointer": "/originalEngineLock/" + pointer,
            "resource": resource,
            "sha256": digest,
        }

    def originalTextProof(strref):
        return originalEngineProof("englishTlk/strrefs/" + str(strref), "dialog.tlk", engine["englishTlk"]["sha256"])

    def row(identifier, family, evidence, **kwargs):
        add(
            identifier,
            family,
            evidence,
            area=area,
            phase={"source": "all scheduled hours", "scenarioChapters": [5, 7]},
            **kwargs,
        )

    actor_proof = proof("/classicPlacement", "AR0111.ARE", original=True)
    creature_proof = proof("/creature", "SLAVE4.CRE")
    row(
        placement["sourceId"],
        "actor",
        actor_proof,
        facts={"classicPlacement": placement},
        prerequisites={"outsideMineFreedom": False},
        timers={"hourMask": placement["schedule"]},
        targets=targets,
    )
    row(
        placement["sourceId"] + ":conversation",
        "conversation",
        actor_proof + creature_proof,
        facts={"supportingDialogue": "SLAVE4.DLG", "triggerOrder": [3, 0]},
        targets=dialogue_targets,
    )
    creature = source["creature"]
    row(
        "SLAVE4:creature",
        "creature",
        creature_proof,
        facts={
            k: creature[k]
            for k in ("hit_points", "max_hit_points", "kill_xp", "allegiance", "race", "class", "animation", "scripts")
        },
        ownership={"items": creature["items"], "gold": creature["gold"]},
        targets=targets,
    )
    state_names = ["FORGE", "WORK", "FREE", "CHARMED", "WARN"]
    native_states = {s["properties"]["stateId"]: s["properties"] for s in dialog.get("states", [])}
    for i, state in enumerate(source["dialogueStates"]):
        pointer = "/dialogueStates/" + str(i)
        state_target = dialogue_targets if state_names[i] in native_states else []
        row(
            state["sourceId"],
            "dialogueState",
            proof(pointer, "SLAVE4.DLG") + [originalTextProof(state["speakerStrref"])],
            prerequisites={"entryConditions": state["entryConditions"], "triggerIndex": state["triggerIndex"]},
            choices=[edge["sourceId"] for edge in state["edges"]],
            conversion=(
                {"effect": "cityCharmEffect", "area": "AR0111", "requiresUnexpiredEffect": True}
                if state_names[i] == "CHARMED"
                else None
            ),
            facts={
                "nativeState": state_names[i] if state_target else None,
                "sourceOrphanState": i == 4,
                "reachableFromNormalEntry": i in (0, 1, 2),
                "sourceSpeakerStrref": state["speakerStrref"],
            },
            targets=state_target,
            gaps=["The supporting dialogue has no entry trigger or incoming edge for this warning."] if i == 4 else [],
        )
        for j, edge in enumerate(state["edges"]):
            destination = edge["target"]["state"]
            target_name = "EXIT" if destination is None else state_names[destination]
            options = native_states.get(state_names[i], {}).get("options", [])
            matched = (
                j < len(options)
                and options[j]["properties"].get("nextStateId") == target_name
                and not options[j]["properties"].get("action")
            )
            row(
                edge["sourceId"],
                "dialogueTransition",
                proof(f"{pointer}/edges/{j}", "SLAVE4.DLG")
                + ([originalTextProof(edge["replyStrref"])] if edge["replyStrref"] is not None else []),
                prerequisites={"conditions": edge["conditions"]},
                facts={"replyStrref": edge["replyStrref"]},
                effects={"target": edge["target"], "actions": edge["actions"], "journalStrref": edge["journalStrref"]},
                targets=state_target if matched else [],
            )
    for name, blocks in source["scriptBlocks"].items():
        for i, block in enumerate(blocks):
            row(
                "SLAVE4:" + block["sourceId"],
                "creatureScriptBlock",
                proof(f"/scriptBlocks/{name}/{i}", name + ".BCS"),
                prerequisites={"conditions": block["conditions"]},
                effects={"actions": block["actions"], "responses": block["responses"]},
                targets=targets if name == "SLAVE" else [],
                gaps=(
                    []
                    if name == "SLAVE"
                    else ["Weighted flee, alarm and combat behavior requires native implementation and validation."]
                ),
            )
    outside = source["outsideMineProducer"]
    row(
        "SLAVE4:" + outside["sourceId"],
        "startingHistory",
        proof("/outsideMineProducer", "SLAVLEAD.DLG"),
        prerequisites={"location": "Cloakwood mine", "sourceState": 4},
        effects={"sourceActions": outside["actions"]},
        conversion={"nativeHistoryKey": "cloakwoodWorkers", "startingGoldChange": 0, "playedQuestCredit": False},
        choices=["freed", "held"],
        targets=(
            ["cityStartDialog"]
            if "cityStartDialog" in config
            and {"canChooseCloakwoodWorkersHistory", "historyCloakwoodWorkersFreed", "historyCloakwoodWorkersHeld"}
            <= dialog_methods
            else []
        ),
    )
    lock = source["classicContainerLock"]
    chest = config.get("cityAr0111Container1", {}).get("properties", {})
    row(
        lock["sourceId"] + ":originalLock",
        "containerLock",
        proof("/classicContainerLock", "AR0111.ARE", original=True)
        + proof("/classicContainerLock", "AR0111.ARE")
        + [
            originalEngineProof("actions", "BGMain.exe", engine["engine"]["sha256"]),
            originalTextProof(engine["actions"]["pick"]["failure"]["strref"]),
            originalTextProof(engine["actions"]["bash"]["failure"]["strref"]),
        ],
        facts=lock,
        urls=[
            "https://github.com/gemrb/gemrb/blob/1900789bdd50e4c263e7d85a853f802fe21c2ec2/gemrb/core/Scriptable/Container.cpp#L133-L145",
            "https://github.com/gemrb/gemrb/blob/1900789bdd50e4c263e7d85a853f802fe21c2ec2/gemrb/core/Scriptable/Highlightable.cpp#L159-L180",
        ],
        conversion={"useOriginalDifficulty": 100, "nativeForbidPicking": True, "nativeForbidForcing": True},
        targets=(
            ["cityAr0111Container1"]
            if chest.get("sourceContainer") == lock["sourceId"]
            and chest.get("sourceLockDifficulty") == lock["originalDifficulty"]
            and chest.get("forbidPicking")
            and chest.get("forbidForcing")
            else []
        ),
    )
