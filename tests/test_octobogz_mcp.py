# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later

import json
from hashlib import sha256
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter, sleep
import unittest
import uuid
from unittest.mock import patch

from tests import test_ui_mcp_dialogue as dialogue_mcp
from tests.castle_walkthrough import TransitRoutes, shortestRoute
from tests.narrative_walkthrough import authoredRegion


class EarlyNativeTraceDiagnostics:
    """Summarize already-written early trace records without touching the engine or accepting gameplay."""

    def __init__(self, *, read_limit=4 * 1024 * 1024, output_limit=32768):
        if read_limit < 512 or output_limit < 512:
            raise ValueError("Early trace diagnostic limits must be at least 512 bytes")
        self.read_limit, self.output_limit = read_limit, output_limit
        self.read_bytes, self.emitted_bytes, self.seq = 0, 0, 0
        self.files, self.movements, self.player_events, self.turns = {}, [], [], {}
        self.issues, self.complete, self.details_truncated, self.pending_bytes = [], False, False, 0
        self.reported_movement_seq, self.reported_player_seq, self.reported_turns, self.reported_status = 0, 0, {}, None

    def issue(self, name):
        if name not in self.issues:
            self.issues.append(name)

    def capture(self, path):
        if self.complete or self.read_bytes >= self.read_limit:
            return
        if path is None:
            self.issue("traceUnavailable")
            return
        capture_start = self.read_bytes
        found, self.pending_bytes = False, 0
        for candidate in (Path(str(path) + ".1"), Path(path)):
            try:
                stat = candidate.stat()
                found = True
                signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
                previous = self.files.get(str(candidate))
                if previous and previous[0] == signature and previous[2] >= stat.st_size:
                    continue
                remaining = min(self.read_limit - self.read_bytes, 65536 - (self.read_bytes - capture_start))
                if remaining <= 0:
                    if self.read_bytes >= self.read_limit:
                        self.issue("readLimit")
                    break
                with candidate.open("rb") as stream:
                    marker = stream.readline(min(1024, remaining))
                    self.read_bytes += len(marker)
                    offset = previous[2] if previous and previous[1] == sha256(marker).hexdigest() else 0
                    offset = offset if offset <= stat.st_size else 0
                    stream.seek(offset)
                    raw = stream.read(min(self.read_limit - self.read_bytes, 65536 - (self.read_bytes - capture_start)))
                    self.read_bytes += len(raw)
                end = raw.rfind(b"\n") + 1
                if raw and not end:
                    self.issue("incompleteOrOversizedRecord")
                self.files[str(candidate)] = (signature, sha256(marker).hexdigest(), offset + end)
                self.pending_bytes += max(0, stat.st_size - offset - end)
                for line in raw[:end].splitlines():
                    if len(line) > 16384:
                        self.issue("oversizedRecord")
                        continue
                    try:
                        self.accept(json.loads(line))
                    except (ValueError, TypeError, KeyError):
                        self.issue("malformedRecord")
                    if self.complete:
                        break
            except FileNotFoundError:
                continue
            except (OSError, UnicodeError):
                self.issue("traceReadError")
            if self.complete or self.pending_bytes:
                break
        if not found:
            self.issue("traceUnavailable")
        if self.read_bytes >= self.read_limit:
            self.issue("readLimit")

    def accept(self, record):
        if not isinstance(record, dict):
            raise ValueError("Native trace record must be an object")
        seq = record.get("seq")
        if type(seq) is not int or seq <= 0:
            raise ValueError("Invalid native sequence")
        if seq <= self.seq:
            return
        if not self.seq and seq != 1:
            self.issue("missingPrefix")
        elif self.seq and seq != self.seq + 1:
            self.issue("sequenceGap")
        self.seq = seq
        turn = record.get("turn")
        if record.get("map") != "nouraajd" or type(turn) is not int or turn < 0:
            return
        if turn > 95:
            self.complete = True
            return
        event = record.get("event")
        references = {}
        for key in (
            "object",
            "actor",
            "owner",
            "item",
            "attacker",
            "survivor",
            "winner",
            "loser",
            "recipient",
            "defeated",
        ):
            value = record.get(key)
            if isinstance(value, dict):
                references[key] = {
                    name: value[name][:96] if isinstance(value[name], str) else value[name]
                    for name in ("name", "typeId", "isPlayer")
                    if name in value and isinstance(value[name], (str, bool))
                }
        opponents = [
            {
                key: value[key][:96] if isinstance(value[key], str) else value[key]
                for key in ("name", "typeId", "isPlayer")
                if key in value and isinstance(value[key], (str, bool))
            }
            for value in record.get("opponents", [])[:8]
            if isinstance(value, dict)
        ]
        player_event = event in {
            "combat_started",
            "combat_finished",
            "experience_changed",
            "reward_granted",
            "inventory_added",
            "inventory_removed",
            "item_used",
            "gold_changed",
        } and any(value.get("isPlayer") is True for value in (*references.values(), *opponents))
        if event != "movement" and not player_event:
            return
        row = {"seq": seq, "turn": turn, "event": event, **references}
        for key in ("before", "after", "delta", "outcome", "scale", "ownedGold"):
            if type(record.get(key)) is int:
                row[key] = record[key]
        for key in ("from", "to"):
            value = record.get(key)
            if isinstance(value, dict) and all(type(value.get(axis)) is int for axis in "xyz"):
                row[key] = {axis: value[axis] for axis in "xyz"}
        if opponents:
            row["opponents"] = opponents
        if isinstance(record.get("items"), list):
            row["items"] = [
                {key: item[key][:96] for key in ("name", "typeId") if isinstance(item.get(key), str)}
                for item in record["items"][:8]
                if isinstance(item, dict)
            ]
            self.details_truncated |= len(record["items"]) > 8
        digest, count = self.turns.setdefault(turn, (sha256(), 0))
        digest.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode())
        self.turns[turn] = (digest, count + 1)
        target, limit = (self.movements, 64) if event == "movement" else (self.player_events, 32)
        if len(target) < limit:
            target.append(row)
        else:
            self.details_truncated = True

    def report(self, stage, player_class):
        available = min(8192, self.output_limit - self.emitted_bytes)
        if available < 512:
            return None
        status = (self.seq, tuple(self.issues), self.pending_bytes, self.complete)
        result = {
            "stage": stage[:96],
            "class": player_class[:96],
            "turnLimit": 95,
            "coverage": "observedTracePrefix" if self.complete and not self.issues else "partialTraceOnly",
            "issues": list(self.issues),
            "readBytes": self.read_bytes,
            "readLimit": self.read_limit,
            "pendingBytes": self.pending_bytes,
            "lastSeq": self.seq,
            "nativeAcceptance": False,
            "detailsTruncated": self.details_truncated,
            "movements": [row for row in self.movements if row["seq"] > self.reported_movement_seq],
            "playerEvents": [row for row in self.player_events if row["seq"] > self.reported_player_seq],
            "turns": [
                {"turn": turn, "count": count, "sha256": digest.hexdigest()}
                for turn, (digest, count) in sorted(self.turns.items())
                if self.reported_turns.get(turn) != digest.hexdigest()
            ],
        }
        if status == self.reported_status and not any(result[key] for key in ("movements", "playerEvents", "turns")):
            return None
        while len(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()) > available:
            result["detailsTruncated"] = True
            key = next((name for name in ("movements", "turns", "playerEvents") if result[name]), None)
            if key is None:
                return None
            result[key].pop()
        self.emitted_bytes += len(json.dumps(result, sort_keys=True, separators=(",", ":")).encode())
        if result["movements"]:
            self.reported_movement_seq = result["movements"][-1]["seq"]
        if result["playerEvents"]:
            self.reported_player_seq = result["playerEvents"][-1]["seq"]
        self.reported_turns.update({row["turn"]: row["sha256"] for row in result["turns"]})
        self.reported_status = status
        return result


def readNativeLogTail(path, *, max_bytes=65536, max_lines=256):
    if max_bytes <= 0 or max_lines <= 0:
        raise ValueError("Native diagnostic tail limits must be positive")
    path = Path(path)
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        offset = max(0, size - max_bytes)
        stream.seek(offset)
        raw = stream.read(max_bytes)
    lines = raw.splitlines()
    if offset and lines:
        lines = lines[1:]
    omitted_lines = max(0, len(lines) - max_lines)
    selected = b"\n".join(lines[-max_lines:])
    # Replacement characters can expand malformed UTF-8; bound the printed text as well as the read.
    encoded = selected.decode("utf-8", errors="replace").encode("utf-8")
    text = encoded[-max_bytes:].decode("utf-8", errors="ignore")
    return {
        "path": str(path),
        "fileBytes": size,
        "startOffset": offset,
        "readBytes": len(raw),
        "printedBytes": len(text.encode("utf-8")),
        "byteLimit": max_bytes,
        "lineLimit": max_lines,
        "truncated": bool(offset or omitted_lines or len(encoded) > max_bytes),
        "text": text,
    }


def retainDecisionReplayStreams(stdout, stderr):
    evidence = {"paths": {}, "bytes": {}, "errors": []}

    def report():
        try:
            print("Saved hunt decision replay streams", evidence, file=sys.stderr, flush=True)
        except Exception as error:
            evidence["errors"].append({"stream": "report", "type": type(error).__name__, "message": str(error)[:512]})

    try:
        import test as harness

        output = Path(harness.TEST_OUTPUT_DIR)
        output.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="mcp-octobogz-decision-", dir=output))
    except Exception as error:
        evidence["errors"].append({"stream": "directory", "type": type(error).__name__, "message": str(error)[:512]})
        report()
        return evidence
    for name, value in (("stdout", stdout), ("stderr", stderr)):
        path = directory / (name + ".log")
        try:
            raw = value if isinstance(value, bytes) else (value or "").encode("utf-8")
            with path.open("xb") as stream:
                stream.write(raw)
            evidence["paths"][name] = str(path)
            evidence["bytes"][name] = len(raw)
        except Exception as error:
            evidence["errors"].append({"stream": name, "type": type(error).__name__, "message": str(error)[:512]})
    report()
    return evidence


def reportDecisionReplayFailure(stdout, returncode, evidence):
    try:
        marker = "NATIVE_HUNT_DECISION_RESULT "
        reports = [json.loads(line[len(marker) :]) for line in stdout.splitlines() if line.startswith(marker)]
        if len(reports) != 1 or not isinstance(reports[0], dict):
            return
        report = reports[0]
        decisions = report.get("decisions", [])
        if not isinstance(decisions, list):
            return
        columns = (
            "index",
            "round",
            "slot",
            "target",
            "phase",
            "action",
            "hpBefore",
            "hpAfter",
            "hpMax",
            "manaBefore",
            "manaAfter",
            "enemyHpBefore",
            "enemyHpAfter",
            "enemyManaBefore",
            "enemyManaAfter",
            "cost",
            "refund",
            "item.typeId",
            "item.name",
            "item.power",
            "consumedOnce",
            "healOnlyDisposable",
            "inventoryCountBefore",
            "inventoryCountAfter",
            "finishingHitConditional",
            "finishingHitMinimum",
        )
        truncated_fields = 0

        def scalar(value, byte_limit=64):
            nonlocal truncated_fields
            if value is None or isinstance(value, (bool, int, float)):
                return value
            if not isinstance(value, str):
                truncated_fields += 1
                return None
            raw = value.encode("utf-8", errors="replace")
            if len(raw) > byte_limit:
                truncated_fields += 1
                return raw[:byte_limit].decode("utf-8", errors="ignore")
            return value

        rows = []
        for index, decision in enumerate(decisions[:256]):
            row = [index]
            for key in columns[1:]:
                if key.startswith("item."):
                    item = decision.get("item") if isinstance(decision, dict) else None
                    value = item.get(key[5:]) if isinstance(item, dict) else None
                else:
                    value = decision.get(key) if isinstance(decision, dict) else None
                row.append(scalar(value))
            encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            if len(encoded.encode("utf-8")) > 4096:
                truncated_fields += 1
                encoded = json.dumps([index] + [None] * (len(columns) - 1), separators=(",", ":"))
            rows.append(encoded)
        metadata = {
            key: scalar(report.get(key))
            for key in (
                "mode",
                "saveSlot",
                "seed",
                "success",
                "movements",
                "cardinalVerified",
                "paidBarriers",
                "playerAlive",
                "defeatReceiptUnchanged",
                "sourceUnchanged",
            )
        }
        metadata.update(returncode=returncode, error=scalar(report.get("error"), 256))
        before = report.get("playerBefore", {})
        metadata["playerBefore"] = (
            {
                key: scalar(before.get(key))
                for key in (
                    "name",
                    "typeId",
                    "classId",
                    "level",
                    "exp",
                    "hp",
                    "hpMax",
                    "mana",
                    "manaMax",
                    "gold",
                )
            }
            if isinstance(before, dict)
            else None
        )
        composed = report.get("playerComposedStatsBefore", {})
        properties = composed.get("properties", {}) if isinstance(composed, dict) else {}
        metadata["composedStatsBefore"] = (
            {
                key: scalar(properties.get(key))
                for key in (
                    "dmgMin",
                    "dmgMax",
                    "damage",
                    "hit",
                    "attack",
                    "armor",
                    "normalResist",
                    "shadowResist",
                    "crit",
                    "block",
                )
            }
            if isinstance(properties, dict)
            else None
        )
        metadata.update(
            totalDecisions=len(decisions),
            printedDecisions=len(rows),
            decisionsTruncated=len(decisions) > 256,
            truncatedFields=truncated_fields,
            rowByteLimit=4096,
            metadataByteLimit=8192,
        )
        metadata["artifactPaths"] = {key: scalar(value, 256) for key, value in evidence["paths"].items()}
        metadata["truncatedFields"] = truncated_fields
        encoded = json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 8192:
            encoded = json.dumps(
                {
                    "returncode": returncode,
                    "totalDecisions": len(decisions),
                    "printedDecisions": len(rows),
                    "decisionsTruncated": len(decisions) > 256,
                    "metadataTruncated": True,
                    "metadataByteLimit": 8192,
                    "rowByteLimit": 4096,
                },
                separators=(",", ":"),
            )
        print("HUNT_DECISION_FAILURE_META " + encoded, file=sys.stderr, flush=True)
        print("HUNT_DECISION_FAILURE_COLUMNS " + json.dumps(columns), file=sys.stderr, flush=True)
        for row in rows:
            print("HUNT_DECISION_FAILURE_ROW " + row, file=sys.stderr, flush=True)
    except Exception:
        pass


class ScoutHealingBoundaryEvidence:
    """Exact bounded observations; native item-use fields never imply an unobserved consumption."""

    INVENTORY_LIMIT = 128
    EVENT_LIMIT = 128
    PAYLOAD_LIMIT = 65536
    PART_CHARS = 256
    STAGES = frozenset(
        {
            "before entering the hunt lair",
            "after scout",
            "partial reload",
            "before owned town portal retreat",
            "owned town portal retreat complete",
            "readiness inventory",
        }
    )

    def __init__(self, sequence, player_name):
        self.sequence, self.started_sequence = sequence, sequence
        self.player_name = player_name
        self.positions, self.boundaries, self.events, self.gaps = {}, {}, [], []
        self.validator_sequence = sequence
        self.baseline_aligned = False
        self.discarded_before_baseline = 0
        if player_name is not None and (
            not isinstance(player_name, str) or not player_name or len(player_name.encode("utf-8")) > 160
        ):
            self.gap("player-identity-cap")

    def gap(self, reason):
        if reason not in self.gaps:
            self.gaps.append(reason)

    def alignBaseline(self, sequence, discarded=0):
        if type(sequence) is not int or sequence < self.sequence:
            self.gap("baseline-sequence-invalid")
            return False
        self.sequence = self.started_sequence = sequence
        self.discarded_before_baseline = discarded
        self.baseline_aligned = True
        return True

    def inventory(self, stage, properties, sequence_before=None, sequence_after=None):
        if stage not in self.STAGES:
            return
        items = properties.get("items") or []
        rows = []
        if len(items) > self.INVENTORY_LIMIT:
            self.gap("inventory-cap")
        for item in items[: self.INVENTORY_LIMIT]:
            values = item.get("properties", item)
            name, type_id = values.get("name"), values.get("typeId")
            if not isinstance(name, str) or not name or not isinstance(type_id, str):
                self.gap("missing-identity")
                continue
            if len(name.encode("utf-8")) > 160 or len(type_id.encode("utf-8")) > 80:
                self.gap("identity-cap")
                continue
            rows.append(
                {
                    "name": name,
                    "typeId": type_id,
                    "power": values.get("power", 0),
                    "tags": sorted(values.get("tags") or []),
                }
            )
        rows.sort(key=lambda row: row["name"])
        if len({row["name"] for row in rows}) != len(rows):
            self.gap("duplicate-identity")
        if sequence_before is None or sequence_after is None:
            self.gap("boundary-sequence-unavailable")
        self.boundaries[stage] = {
            "sequenceBefore": sequence_before,
            "sequenceAfter": sequence_after,
            "itemCount": len(items),
            "recordedCount": len(rows),
            "items": rows,
            "hp": properties.get("hp"),
            "mana": properties.get("mana"),
        }

    def native(self, records):
        if not self.baseline_aligned:
            self.gap("baseline-unaligned")
            return
        for record in records:
            seq = record.get("seq")
            if type(seq) is not int or seq != self.sequence + 1:
                self.gap("trace-sequence-gap")
            if type(seq) is not int or seq <= self.sequence:
                continue
            self.sequence = seq
            if record.get("event") not in {
                "item_used",
                "inventory_added",
                "inventory_removed",
                "combat_started",
                "combat_finished",
            }:
                continue
            refs = [record.get(key) for key in ("actor", "owner", "attacker")]
            refs += record.get("opponents", [])
            if not any(
                isinstance(ref, dict) and ref.get("isPlayer") is True and ref.get("name") == self.player_name
                for ref in refs
            ):
                continue
            if record.get("event") == "item_used":
                item = record.get("item", {})
                if record.get("itemNameLength") != len(item.get("name", "").encode("utf-8")):
                    self.gap("native-item-name-truncated")
            if len(self.events) < self.EVENT_LIMIT:
                self.events.append(json.loads(json.dumps(record, allow_nan=False)))
            else:
                self.gap("native-event-cap")

    @classmethod
    def decodeNotes(cls, notes):
        parts = [json.loads(note.removeprefix("SCOUT_HEALING_PART ")) for note in notes]
        if not parts:
            raise ValueError("Missing Scout diagnostic parts")
        first = parts[0]
        total = first.get("parts")
        if type(total) is not int or not 1 <= total <= cls.PAYLOAD_LIMIT // cls.PART_CHARS + 1:
            raise ValueError("Invalid Scout diagnostic part count")
        if len(parts) != total or {row.get("part") for row in parts} != set(range(1, total + 1)):
            raise ValueError("Missing or duplicate Scout diagnostic part")
        if any(
            any(row.get(key) != first.get(key) for key in ("v", "parts", "sha256", "payloadBytes")) for row in parts
        ):
            raise ValueError("Mixed Scout diagnostic payloads")
        encoded = "".join(row["data"] for row in sorted(parts, key=lambda row: row["part"]))
        if len(encoded.encode()) != first["payloadBytes"] or sha256(encoded.encode()).hexdigest() != first["sha256"]:
            raise ValueError("Altered Scout diagnostic payload")
        return json.loads(encoded)

    def notes(self):
        gaps = list(self.gaps)
        if not self.baseline_aligned:
            gaps.append("baseline-unaligned")
        for stage in ("before entering the hunt lair", "after scout", "partial reload", "readiness inventory"):
            if stage not in self.boundaries:
                gaps.append("missing-" + stage)
        payload = {
            "v": 1,
            "scope": "Scout-start-through-postreload-readiness",
            "complete": not gaps,
            "gaps": gaps,
            "validatorSeqBeforeAlignment": self.validator_sequence,
            "startSeq": self.started_sequence,
            "discardedBeforeBaseline": self.discarded_before_baseline,
            "baselineAligned": self.baseline_aligned,
            "boundaryOrdering": "Inventory serialization is bracketed by sequenceBefore/sequenceAfter; no finer event order is inferred.",
            "lastSeq": self.sequence,
            "boundaries": self.boundaries,
            "nativeEventCount": len(self.events),
            "nativeEvents": self.events,
        }
        encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        if len(encoded.encode()) > self.PAYLOAD_LIMIT:
            payload = {
                "v": 1,
                "scope": payload["scope"],
                "complete": False,
                "gaps": gaps + ["payload-cap"],
                "observedPayloadBytes": len(encoded.encode()),
                "nativeEventCount": len(self.events),
                "boundaryCounts": {key: value["itemCount"] for key, value in self.boundaries.items()},
            }
            encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        digest = sha256(encoded.encode()).hexdigest()
        chunks = [encoded[index : index + self.PART_CHARS] for index in range(0, len(encoded), self.PART_CHARS)]
        result = []
        for index, chunk in enumerate(chunks):
            note = "SCOUT_HEALING_PART " + json.dumps(
                {
                    "v": 1,
                    "part": index + 1,
                    "parts": len(chunks),
                    "sha256": digest,
                    "payloadBytes": len(encoded.encode()),
                    "data": chunk,
                },
                ensure_ascii=True,
                separators=(",", ":"),
            )
            escaped = note.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            if max(len(note.encode()), len(escaped.encode())) + 2 > 1400:
                raise ValueError("Scout diagnostic part exceeds annotation bound")
            result.append(note)
        return result


class OctobogzMcpWalkthroughTest(unittest.TestCase):
    def setUp(self):
        import test as harness
        from types import SimpleNamespace

        self.native_log_path = harness.TEST_OUTPUT_DIR / f"mcp-octobogz-native-{uuid.uuid4().hex}.log"
        self.test_seed = 100
        startup_evidence = {
            "case": "canonical_octobogz_walkthrough",
            "method": self._testMethodName,
            "seed": self.test_seed,
        }
        self.native_seed_path = self.native_log_path.with_suffix(".startup.json")
        self.native_seed_path.parent.mkdir(parents=True, exist_ok=True)
        self.native_seed_path.write_text(json.dumps(startup_evidence) + "\n", encoding="utf-8")
        print("MCP hunt deterministic startup", {**startup_evidence, "path": str(self.native_seed_path)}, flush=True)
        startup = harness.McpServerTest._start_stdio_mcp_process

        def startWithNativeLog(instance, *args, **kwargs):
            kwargs.setdefault("map_name", "nouraajd")
            kwargs.setdefault("trace_name", "octobogz-" + uuid.uuid4().hex)
            with patch.dict(os.environ, GAME_PLAYTEST_TRACE_RETAIN_RECENT="1"):
                return startup(instance, *args, native_log_file=self.native_log_path, fixture_seed=100, **kwargs)

        with patch.object(harness.McpServerTest, "_start_stdio_mcp_process", startWithNativeLog):
            dialogue_mcp.DialogueMcpWalkthroughTest.setUp(self)
        prefix = "MCP fixture random seed "
        deadline = perf_counter() + 5
        while True:
            stderr = self.harness._mcp_process_tail_text(self.process, "stderr")
            receipts = [
                line[len(prefix) :]
                for line in stderr.splitlines(keepends=True)
                if line.startswith(prefix) and line.endswith(("\n", "\r"))
            ]
            if receipts:
                self.assertEqual(1, len(receipts), "The fresh MCP process must seed its fixture exactly once")
                receipt = json.loads(receipts[0])
                self.assertEqual({"seed": 100}, receipt)
                print("MCP hunt fixture startup", {"pid": self.process.pid, "receipt": receipt}, flush=True)
                break
            self.assertIsNone(self.process.poll(), "The seeded MCP process exited before publishing its receipt")
            self.assertLess(perf_counter(), deadline, "The fresh MCP process did not publish its seed receipt")
            sleep(0.001)
        self._native_combat_validator = SimpleNamespace(
            test=self,
            trace_path=self.process._playtest_trace_path,
            _combat_trace_positions={},
            _combat_trace_seq=0,
            _combat_failure=None,
            player=None,
            harness=self.harness,
            session=self.session,
        )
        self.assertIsNotNone(self._native_combat_validator.trace_path)
        print("MCP hunt native log", str(self.native_log_path), flush=True)
        print("MCP hunt native trace", str(self._native_combat_validator.trace_path), flush=True)

    def pump(self):
        from tests.gameplay_branch_driver import GameplayBranchDriver

        validator = getattr(self, "_native_combat_validator", None)
        if validator is not None:
            GameplayBranchDriver.assertNativeCombatOutcomes(validator)
        loop = self.engine("event_loop.instance")
        for _ in range(3):
            self.call(loop, "run")
            if validator is not None:
                GameplayBranchDriver.assertNativeCombatOutcomes(validator)
        self.captureEarlyNativeTrace()

    def captureEarlyNativeTrace(self, stage=None):
        try:
            collector = getattr(self, "_early_native_trace", None)
            if collector is None:
                collector = self._early_native_trace = EarlyNativeTraceDiagnostics()
            collector.capture(self.nativeHuntTracePath())
            if stage is not None:
                report = collector.report(stage, getattr(self, "mcp_profile_class", "unassigned"))
                if report is not None:
                    print(
                        "MCP hunt early native trace",
                        json.dumps(report, sort_keys=True, separators=(",", ":")),
                        flush=True,
                    )
        except Exception as error:
            try:
                print("MCP hunt early native trace unavailable", type(error).__name__, flush=True)
            except Exception:
                pass

    def restartMcpSession(self):
        self.assertTrue(self.doCleanups(), "The previous MCP process and environment must close before class restart")
        self.setUp()

    object = dialogue_mcp.DialogueMcpWalkthroughTest.object
    dialog = dialogue_mcp.DialogueMcpWalkthroughTest.dialog
    action = dialogue_mcp.DialogueMcpWalkthroughTest.action
    questNames = dialogue_mcp.DialogueMcpWalkthroughTest.questNames

    def resetMcpProfile(self, player_class):
        self.mcp_profile_class = player_class
        self.mcp_profile_started = perf_counter()
        self.mcp_method_profile = {}
        self._early_native_trace = None

    def startFreshHuntGame(self, player_class):
        from tests.gameplay_branch_driver import GameplayBranchDriver
        from tests.gameplay_branch_rewards import resetMainQuestRewardSession

        self.healing_conservation = {}
        self.scout_healing_evidence = None
        validator = self._native_combat_validator
        GameplayBranchDriver.assertNativeCombatOutcomes(validator)
        resetMainQuestRewardSession(validator)
        self.game = self.engine("CGameLoader.loadGame")
        self.engine("CGameLoader.startGameWithPlayer", self.game, "nouraajd", player_class)
        self.refresh()
        self.pump()

    def profiledMcpCall(self, key, callback, *args):
        started = perf_counter()
        failed = False
        try:
            return callback(self, *args)
        except BaseException:
            failed = True
            raise
        finally:
            elapsed = perf_counter() - started
            if not hasattr(self, "mcp_method_profile"):
                self.mcp_method_profile = {}
                self.mcp_profile_started = started
            entry = self.mcp_method_profile.setdefault(key, {"count": 0, "seconds": 0.0, "max": 0.0, "failures": 0})
            entry["count"] += 1
            entry["seconds"] += elapsed
            entry["max"] = max(entry["max"], elapsed)
            entry["failures"] += int(failed)

    def engine(self, name, *args):
        return self.profiledMcpCall("export:" + name, dialogue_mcp.DialogueMcpWalkthroughTest.engine, name, *args)

    def call(self, handle, method, *args):
        return self.profiledMcpCall(
            "handle:" + method, dialogue_mcp.DialogueMcpWalkthroughTest.call, handle, method, *args
        )

    def reportMcpProfile(self, stage):
        profile = getattr(self, "mcp_method_profile", {})
        now = perf_counter()
        methods = [
            {
                "method": name,
                **{key: round(value, 6) if isinstance(value, float) else value for key, value in values.items()},
            }
            for name, values in sorted(profile.items(), key=lambda entry: (-entry[1]["seconds"], entry[0]))[:64]
        ]
        print(
            "MCP hunt method profile",
            {
                "class": getattr(self, "mcp_profile_class", "unassigned"),
                "stage": stage,
                "steps": getattr(self, "movement_steps", 0),
                "elapsed": round(now - getattr(self, "mcp_profile_started", now), 6),
                "calls": sum(entry["count"] for entry in profile.values()),
                "rpcSeconds": round(sum(entry["seconds"] for entry in profile.values()), 6),
                "methods": methods,
                "omittedMethods": max(0, len(profile) - len(methods)),
            },
            flush=True,
        )

    def probeCoordinateReadCosts(self):
        expected = self.fullJsonCoords()
        turn_before = self.call(self.game_map, "getTurn")
        state_before = self.state()
        resources_before = (self.call(self.player, "getHp"), self.call(self.player, "getMana"))
        full_samples, scalar_samples = [], []
        for index in range(21):
            started = perf_counter()
            full_coords = self.fullJsonCoords()
            full_elapsed = perf_counter() - started
            started = perf_counter()
            scalar_coords = tuple(self.call(self.player, "getNumericProperty", "pos" + axis) for axis in "xyz")
            scalar_elapsed = perf_counter() - started
            self.assertEqual(expected, full_coords)
            self.assertEqual(full_coords, scalar_coords)
            self.assertEqual(turn_before, self.call(self.game_map, "getTurn"))
            self.assertEqual(state_before, self.state())
            if index:
                full_samples.append(full_elapsed)
                scalar_samples.append(scalar_elapsed)
        self.assertEqual(resources_before, (self.call(self.player, "getHp"), self.call(self.player, "getMana")))
        print(
            "MCP hunt paired coordinate read probe",
            {
                "class": getattr(self, "mcp_profile_class", "unassigned"),
                "samples": 20,
                "warmup": 1,
                "coords": expected,
                "turn": turn_before,
                "fullJsonRpcPerSample": 1,
                "scalarRpcPerSample": 3,
                "fullJsonMedianSeconds": round(median(full_samples), 6),
                "scalarMedianSeconds": round(median(scalar_samples), 6),
                "fullJsonTotalSeconds": round(sum(full_samples), 6),
                "scalarTotalSeconds": round(sum(scalar_samples), 6),
            },
            flush=True,
        )

    def state(self):
        return json.loads(
            self.call(self.game_map, "getStringProperty", "octobogzHuntRegistry").removeprefix("octobogzHunt.v1:")
        )

    def refresh(self):
        self.game_map = self.call(self.game, "getMap")
        self.player = self.call(self.game_map, "getPlayer")
        registered = self.call(self.game_map, "getObjectByName", self.call(self.player, "getName"))
        self.assertEqual(self.player["__handle__"], registered["__handle__"])

    def fullJsonCoords(self, handle=None):
        data = json.loads(self.engine("jsonify", handle or self.player))["properties"]
        return tuple(data["pos" + axis] for axis in "xyz")

    def coords(self, handle=None):
        actor = handle or self.player
        return tuple(self.call(actor, "getNumericProperty", "pos" + axis) for axis in "xyz")

    def snapshot(self, stage):
        scout_sequence = None
        try:
            scout_sequence = self.beginScoutHealingBoundary(stage)
        except BaseException:
            pass
        data = json.loads(self.engine("jsonify", self.player))["properties"]
        try:
            self.observeScoutHealingBoundary(stage, data, scout_sequence)
        except BaseException:
            pass
        try:
            self.captureScoutCombatContext(stage)
        except BaseException:
            evidence = getattr(self, "scout_healing_evidence", None)
            if evidence is not None:
                evidence.gap("combat-context-observation-error")
        items = data.get("items") or []
        coords = self.coords()
        self.assertEqual(
            tuple(data["pos" + axis] for axis in "xyz"), coords, "Scalar coordinates must match the native snapshot"
        )
        result = {
            "stage": stage,
            "coords": coords,
            "level": self.call(self.player, "getLevel"),
            "exp": self.call(self.player, "getNumericProperty", "exp"),
            "hp": data.get("hp"),
            "mana": self.call(self.player, "getMana"),
            "gold": self.call(self.player, "getGold"),
            "items": [item["properties"].get("typeId") for item in items],
            "itemDetails": sorted(
                [{**self.itemIdentity(item), "tags": sorted(item["properties"].get("tags") or [])} for item in items],
                key=lambda item: item["name"],
            )[:128],
            "itemDetailsTruncated": len(items) > 128,
            "turn": self.call(self.game_map, "getTurn"),
            "defeat": self.call(self.player, "getStringProperty", "uiDefeatReceipt"),
        }
        try:
            self.rememberHealingConservation(stage, items)
        except BaseException:
            pass
        print("MCP hunt journey", result, flush=True)
        self.captureEarlyNativeTrace(stage)
        self.reportMcpProfile(stage)
        return result

    def step(self, destination):
        origin = self.coords()
        defeat_before = self.call(self.player, "getStringProperty", "uiDefeatReceipt")
        self.assertEqual(1, sum(abs(a - b) for a, b in zip(origin, destination)))
        tile = self.call(self.game_map, "getTile", *destination)
        self.assertIsNotNone(tile, destination)
        self.assertTrue(self.call(tile, "getBoolProperty", "canStep"), destination)
        capture = getattr(self, "capture_before_move", None)
        if capture:
            capture(origin, destination)
        # Native adjacent moveTo checks CMap.canStep before committing, including object footprints.
        self.call(self.player, "moveTo", *destination)
        self.pump()
        if capture:
            capture(origin, destination)
        if not self.call(self.player, "isAlive"):
            self.fail(self.snapshot("defeated during movement"))
        if self.call(self.player, "getStringProperty", "uiDefeatReceipt") != defeat_before:
            self.fail(self.snapshot("lost authored combat and respawned"))
        recover = getattr(self, "recover_before_map_turn", None)
        if recover:
            recover()
        turn = self.call(self.game_map, "getTurn")
        self.call(self.game_map, "move")
        self.pump()
        self.assertEqual(turn + 1, self.call(self.game_map, "getTurn"))
        if not self.call(self.player, "isAlive"):
            self.fail(self.snapshot("defeated during movement"))
        if self.call(self.player, "getStringProperty", "uiDefeatReceipt") != defeat_before:
            self.fail(self.snapshot("lost authored combat and respawned"))
        arrival = self.coords()
        if sum(abs(a - b) for a, b in zip(origin, arrival)) > 1:
            self.fail(
                ("Unexpected movement without an authored transit", origin, destination, self.snapshot("arrival"))
            )
        self.movement_steps += 1
        if self.movement_steps % 128 == 0:
            self.reportMcpProfile("adjacent movement checkpoint")
        return arrival

    def walkTo(self, name, *, allow_removed=False):
        return self.walkRoute(name, allow_removed=allow_removed)

    def walkCoords(self, coords):
        return self.walkRoute(tuple(coords))

    def walkRoute(self, target, *, allow_removed=False):
        route = []
        planned_target = None
        blockers = None
        for _ in range(512):
            actor = self.call(self.game_map, "getObjectByName", target) if isinstance(target, str) else None
            if isinstance(target, str):
                if actor is None and allow_removed:
                    return
                self.assertIsNotNone(actor, target)
                destination = self.coords(actor)
            else:
                destination = target
            current = self.coords()
            if current == destination:
                return actor
            if planned_target != destination or not route:
                route = shortestRoute(self.walkable, TransitRoutes(), current, destination)
                planned_target = destination
            step, expected = route.pop(0)
            tile = self.call(self.game_map, "getTile", *step)
            self.assertIsNotNone(tile, step)
            if not self.call(tile, "getBoolProperty", "canStep"):
                self.walkable.discard(step)
                route = []
                continue
            # A Brood encounter can finish during the preceding map turn, before this next movement.
            self.recoverIncidentalBroodBeforeMapTurn()
            if self.step(step) != expected:
                # Player victories restore the origin, including repeated fights in a cave cell.
                if blockers is None:
                    blockers = [
                        candidate
                        for candidate in self.call(self.game_map, "getObjects")
                        if not self.call(candidate, "getBoolProperty", "canStep")
                    ]
                for blocker in blockers:
                    if self.coords(blocker) == step and not self.call(
                        self.game_map, "canStep", self.call(blocker, "getCoords")
                    ):
                        self.walkable.discard(step)
                route = []
        self.fail(("Bounded adjacent hunt route did not reach its target", target, self.snapshot("route blocked")))

    def roadDepartureState(self):
        properties = json.loads(self.engine("jsonify", self.player))["properties"]
        controller = self.call(self.player, "getFightController")
        movement_controller = self.call(self.player, "getController")
        return {
            "player": {key: value for key, value in properties.items() if key not in ("hp", "items")},
            "hpMax": self.call(self.player, "getHpMax"),
            "mana": self.call(self.player, "getMana"),
            "manaMax": self.call(self.player, "getManaMax"),
            "controller": controller["__handle__"] if controller else None,
            "movementController": movement_controller["__handle__"] if movement_controller else None,
            "coords": self.coords(),
            "turn": self.call(self.game_map, "getTurn"),
            "registry": self.call(self.game_map, "getStringProperty", "octobogzHuntRegistry"),
            "quests": self.questNames(),
            "completed": self.questNames("getCompletedQuests"),
        }

    def recoverBeforeRoadDeparture(self, *, target_percent=75):
        self.assertIn(target_percent, (75, 100))
        self.assertTrue(self.call(self.player, "isAlive"), "Road recovery cannot revive a defeated player")
        self.assertEqual("", self.call(self.player, "getStringProperty", "uiDefeatReceipt"))
        hp_max = self.call(self.player, "getHpMax")
        self.assertGreater(hp_max, 0)
        hp = self.call(self.player, "getHp")
        self.assertGreater(hp, 0)
        if hp * 100 >= hp_max * target_percent:
            return
        configured = json.loads(
            (Path(__file__).resolve().parents[1] / "res/config/potions.json").read_text(encoding="utf-8")
        )
        life_ids = {
            type_id
            for type_id, definition in configured.items()
            if definition.get("class") == "LifePotion" and definition.get("properties", {}).get("singleUse") is True
        }
        candidates = []
        for item in self.call(self.player, "getItems"):
            type_id = self.call(item, "getTypeId")
            if type_id not in life_ids or self.call(item, "getType") != "LifePotion":
                continue
            if not self.call(item, "getBoolProperty", "singleUse"):
                continue
            if (
                not self.call(item, "hasTag", "heal")
                or self.call(item, "hasTag", "mana")
                or self.call(item, "hasTag", "quest")
            ):
                continue
            power = self.call(item, "getNumericProperty", "power")
            if power > 0:
                candidates.append((power, type_id, self.call(item, "getName"), item))
        self.assertLessEqual(len(candidates), 128)
        for power, type_id, name, item in sorted(candidates, key=lambda candidate: candidate[:3]):
            self.assertTrue(self.call(self.player, "isAlive"))
            self.assertEqual("", self.call(self.player, "getStringProperty", "uiDefeatReceipt"))
            hp_before = self.call(self.player, "getHp")
            self.assertGreater(hp_before, 0)
            if hp_before * 100 >= hp_max * target_percent:
                break
            owned = self.call(self.player, "getItems")
            identities = {candidate["__handle__"] for candidate in owned}
            identity = item["__handle__"]
            self.assertIn(identity, identities)
            before = self.roadDepartureState()
            self.call(self.player, "useItem", item)
            self.assertTrue(self.call(self.player, "isAlive"))
            self.assertEqual("", self.call(self.player, "getStringProperty", "uiDefeatReceipt"))
            hp_after = self.call(self.player, "getHp")
            self.assertEqual(min(hp_max, hp_before + max(1, int(power * 20 / 100.0 * hp_max))), hp_after)
            self.assertGreater(hp_after, hp_before)
            after_items = self.call(self.player, "getItems")
            self.assertEqual(identities - {identity}, {candidate["__handle__"] for candidate in after_items})
            self.assertEqual(len(owned) - 1, len(after_items))
            self.assertEqual(before, self.roadDepartureState())
            print(
                "MCP hunt owned departure recovery",
                {"typeId": type_id, "name": name, "hpBefore": hp_before, "hpAfter": hp_after},
                flush=True,
            )

    def recoverOnAuthoredRoad(self):
        actors = getattr(self, "hunt_actors", {})
        try:
            actors = self.livingActors()
            self.recoverBeforeRoadDeparture()
            self.recoverOnRoadPair((118, 21, 0), (118, 20, 0), "hunt road recovery", actors)
        except Exception:
            try:
                self.reportCombatFailure("hunt road recovery", getattr(self, "hunt_actors", actors))
            except Exception:
                pass
            raise

    def equipEarnedBroodWeapon(self):
        inventory = self.call(self.player, "getItems")
        swords = [item for item in inventory if self.call(item, "getTypeId") == "LongSword"]
        if not swords:
            return None
        current = self.call(self.player, "getItemAtSlot", "0")
        if current is None or self.call(current, "getTypeId") != "Staff":
            return None
        self.assertLessEqual(len(swords), 128)
        sword = min(swords, key=lambda item: self.call(item, "getName"))
        self.assertEqual("CWeapon", self.call(sword, "getType"))
        old_bonus = json.loads(self.engine("jsonify", current))["properties"]["bonus"]["properties"]
        new_bonus = json.loads(self.engine("jsonify", sword))["properties"]["bonus"]["properties"]
        delta = {
            key: new_bonus.get(key, 0) - old_bonus.get(key, 0)
            for key in ("dmgMin", "dmgMax", "stamina", "intelligence")
        }
        self.assertGreater(delta["dmgMin"], 0)
        self.assertGreater(delta["dmgMax"], 0)
        self.assertEqual(0, delta["stamina"], "Earned weapon preparation must preserve the native HP maximum")

        def nativeContext():
            data = json.loads(self.engine("jsonify", self.player))["properties"]
            return (
                {key: value for key, value in data.items() if key not in ("items", "equipped", "hp", "mana")},
                self.coords(),
                self.call(self.game_map, "getTurn"),
                self.state(),
                self.questNames(),
                self.questNames("getCompletedQuests"),
            )

        context = nativeContext()
        equipped_before = self.call(self.player, "getEquipped")
        owned_before = {item["__handle__"] for item in inventory}
        hp_before, mana_before = self.call(self.player, "getHp"), self.call(self.player, "getMana")
        hp_max, mana_max = self.call(self.player, "getHpMax"), self.call(self.player, "getManaMax")
        self.call(self.player, "equipItem", "0", sword)
        self.assertEqual({**equipped_before, "0": sword}, self.call(self.player, "getEquipped"))
        self.assertEqual(
            (owned_before - {sword["__handle__"]}) | {current["__handle__"]},
            {item["__handle__"] for item in self.call(self.player, "getItems")},
        )
        self.assertEqual(context, nativeContext(), "An owned equipment swap cannot change progression or other gear")
        self.assertEqual(hp_max, self.call(self.player, "getHpMax"))
        self.assertEqual(mana_max + delta["intelligence"] * 7, self.call(self.player, "getManaMax"))
        self.assertEqual(hp_before, self.call(self.player, "getHp"))
        self.assertEqual(min(mana_before, self.call(self.player, "getManaMax")), self.call(self.player, "getMana"))
        receipt = {
            "weapon": self.call(sword, "getName"),
            "ownedHandle": sword["__handle__"],
            "weaponBonusDelta": delta,
            "hpMaxBefore": hp_max,
            "hpMaxAfter": self.call(self.player, "getHpMax"),
            "manaMaxBefore": mana_max,
            "manaMaxAfter": self.call(self.player, "getManaMax"),
            "manaBefore": mana_before,
            "manaAfter": self.call(self.player, "getMana"),
        }
        print("MCP hunt actual earned weapon preparation", receipt, flush=True)
        return receipt

    def recoverBeforeRemainingBrood(self, player_class):
        if self.state()["slots"]["brood"]["status"] == "dead":
            self.assertSlotDefeated("brood")
            return
        self.assertIsNotNone(self.call(self.game_map, "getObjectByName", "cave2"))
        self.assertFalse(self.call(self.game_map, "getBoolProperty", "OCTOBOGZ_SLAIN"))
        self.recoverOnAuthoredRoad()
        if self.state()["slots"]["brood"]["status"] == "dead":
            self.assertSlotDefeated("brood")
            return
        if player_class == "Sorcerer":
            self.prepareHealingStockAtAuthoredMarket(initial=False)
            self.equipEarnedBroodWeapon()
            self.recoverOnAuthoredRoad()

    def collectAuthoredRetreatScroll(self):
        before = self.call(self.player, "countItems", "TownPortalScroll")
        self.walkTo("townPortalScroll", allow_removed=True)
        self.assertIsNone(self.call(self.game_map, "getObjectByName", "townPortalScroll"))
        self.assertEqual(before + 1, self.call(self.player, "countItems", "TownPortalScroll"))
        self.snapshot("collected authored retreat scroll")

    def retreatWithOwnedAuthoredScroll(self):
        scrolls = [
            item for item in self.call(self.player, "getItems") if self.call(item, "getTypeId") == "TownPortalScroll"
        ]
        self.assertEqual(1, len(scrolls), "Retreat must use the actual collected, owned source scroll")
        before = self.snapshot("before owned town portal retreat")
        hunt_before = self.state()
        count_before = self.call(self.player, "countItems", "TownPortalScroll")
        self.call(self.player, "useItem", scrolls[0])
        self.pump()
        self.assertEqual(self.game_map, self.call(self.game, "getMap"))
        self.assertEqual(self.player, self.call(self.game_map, "getPlayer"))
        entry = tuple(self.call(self.game_map, method) for method in ("getEntryX", "getEntryY", "getEntryZ"))
        self.assertEqual((110, 111, 0), entry)
        self.assertEqual(entry, self.coords())
        self.assertEqual(before["defeat"], self.call(self.player, "getStringProperty", "uiDefeatReceipt"))
        self.assertEqual(hunt_before, self.state())
        self.assertEqual(count_before - 1, self.call(self.player, "countItems", "TownPortalScroll"))
        self.assertGreater(self.call(self.player, "getHp"), 0)
        self.snapshot("owned town portal retreat complete")
        self.recoverOnRoadPair((110, 111, 0), (109, 111, 0), "town portal road recovery")

    def recoverOnRoadPair(self, first, second, stage, actors=None):
        self.assertEqual(1, sum(abs(a - b) for a, b in zip(first, second)))
        for destination in (first, second):
            tile = self.call(self.game_map, "getTile", *destination)
            self.assertEqual("RoadTile", self.call(tile, "getTypeId"))

        def livingResources():
            hp, mana = self.call(self.player, "getHp"), self.call(self.player, "getMana")
            self.assertGreater(hp, 0, "Road recovery cannot revive a defeated player")
            self.assertGreaterEqual(mana, 0, "Road recovery cannot repair invalid negative mana")
            return hp, mana

        livingResources()
        self.walkCoords(first)
        livingResources()
        self.snapshot(stage + " arrival")
        if actors:
            self.observeActors(stage + " arrival", actors)
        for index in range(128):
            destination = second if index % 2 == 0 else first
            tile = self.call(self.game_map, "getTile", *destination)
            self.assertEqual("RoadTile", self.call(tile, "getTypeId"))
            self.step(destination)
            hp, mana = livingResources()
            # Expired stat bonuses may leave a valid excess that native restoration preserves.
            if hp >= self.call(self.player, "getHpMax") and mana >= self.call(self.player, "getManaMax"):
                self.snapshot(stage + " complete")
                return
        self.fail(
            ("Authored road steps did not restore the ordinary player", self.snapshot("road recovery incomplete"))
        )

    def nearbyAuthoredPritz(self, anchor):
        current = self.coords()
        candidates = []
        for actor in self.call(self.game_map, "getObjects"):
            if self.call(actor, "getTypeId") != "Pritz" or not self.call(actor, "isAlive"):
                continue
            if self.call(actor, "getStringProperty", "affiliation") != "gooby":
                continue
            coords = self.coords(actor)
            if coords[2] == anchor[2] and abs(coords[0] - anchor[0]) + abs(coords[1] - anchor[1]) <= 55:
                candidates.append((sum(abs(a - b) for a, b in zip(current, coords)), self.call(actor, "getName")))
        return sorted(candidates)

    def nearbyRolfEnemies(self):
        return self.nearbyAuthoredPritz((19, 10, 0))

    def marketTransactionState(self):
        player = json.loads(self.engine("jsonify", self.player))["properties"]
        try:
            self.rememberHealingConservation("market", player.get("items") or [])
        except BaseException:
            pass
        return {
            "player": {key: value for key, value in player.items() if key not in ("items", "gold")},
            "turn": self.call(self.game_map, "getTurn"),
            "registry": self.call(self.game_map, "getStringProperty", "octobogzHuntRegistry"),
            "quests": self.questNames(),
            "completed": self.questNames("getCompletedQuests"),
        }

    def sellWeakHealingStockAtAuthoredMarket(self, preserve_ingredients=False, require_strong=False):
        self.walkTo("market1")
        market_actor = self.object("market1")
        self.assertEqual((106, 111, 0), self.coords(market_actor))
        self.assertEqual(self.coords(market_actor), self.coords())
        market = self.call(market_actor, "getObjectProperty", "market")
        self.assertIsNotNone(market)
        inventory = self.call(self.player, "getItems")
        strong = [
            item
            for item in inventory
            if self.call(item, "hasTag", "heal") and self.call(item, "getNumericProperty", "power") > 1
        ]
        if require_strong or not preserve_ingredients:
            self.assertTrue(strong, "Ordinary preparation must retain genuinely earned stronger healing stock")
        weak = [
            item
            for item in inventory
            if self.call(item, "hasTag", "heal")
            and not self.call(item, "hasTag", "mana")
            and self.call(item, "getNumericProperty", "power") == 1
            and self.call(item, "getBoolProperty", "singleUse")
            and (not preserve_ingredients or self.call(item, "getTypeId") != "LesserLifePotion")
        ]
        weak.sort(key=lambda item: (self.call(item, "getTypeId"), self.call(item, "getName")))
        self.assertLessEqual(len(weak), 128)
        before = self.marketTransactionState()
        sold = []
        for item in weak:
            identity = item["__handle__"]
            self.assertIn(identity, [owned["__handle__"] for owned in self.call(self.player, "getItems")])
            gold_before = self.call(self.player, "getGold")
            price = self.call(market, "getBuyCost", item)
            self.assertGreater(price, 0)
            self.call(market, "buyItem", self.player, item)
            self.assertEqual(gold_before + price, self.call(self.player, "getGold"))
            self.assertNotIn(identity, [owned["__handle__"] for owned in self.call(self.player, "getItems")])
            self.assertIn(identity, [stocked["__handle__"] for stocked in self.call(market, "getItems")])
            self.assertEqual(before, self.marketTransactionState())
            sold.append({"name": self.call(item, "getName"), "typeId": self.call(item, "getTypeId"), "price": price})
        for item in strong:
            self.assertIn(item["__handle__"], [owned["__handle__"] for owned in self.call(self.player, "getItems")])
        try:
            self.recordHealingConservationEffect("weak sold", rows=sold)
        except BaseException:
            pass
        print("MCP hunt ordinary authored market preparation", {"sold": sold, "strongStock": len(strong)}, flush=True)

    def basicLesserIngredients(self, items):
        return sorted(
            [item for item in items if self.call(item, "getTypeId") == "LesserLifePotion"],
            key=lambda item: self.call(item, "getName"),
        )

    def brewOwnedBasicLifePotions(self):
        self.walkTo("alchemyTable1")
        station = self.object("alchemyTable1")
        self.assertEqual((105, 110, 0), self.coords(station))
        self.assertEqual(self.coords(station), self.coords())
        self.assertEqual("CraftingStation", self.call(station, "getType"))
        self.assertEqual("alchemyTable1", self.call(station, "getTypeId"))
        self.assertEqual("alchemyTable", self.call(station, "getStringProperty", "craftingStationId"))
        self.assertTrue(self.call(station, "getBoolProperty", "enabled"))
        crafted = 0
        while len(self.basicLesserIngredients(self.call(self.player, "getItems"))) >= 2:
            gold_before = self.call(self.player, "getGold")
            if gold_before < 20:
                break
            self.assertLess(crafted, 64, "Basic brewing must consume bounded existing ingredients")
            before = self.marketTransactionState()
            inventory = self.call(self.player, "getItems")
            identities = {item["__handle__"]: item for item in inventory}
            lesser = {item["__handle__"] for item in self.basicLesserIngredients(inventory)}
            result = self.engine("craftRecipe", self.game, station, "brew_life_potion")
            self.pump()
            self.assertEqual({"ok": True, "reason": ""}, result)
            self.assertEqual(gold_before - 20, self.call(self.player, "getGold"))
            after_items = {item["__handle__"]: item for item in self.call(self.player, "getItems")}
            removed = set(identities) - set(after_items)
            added = set(after_items) - set(identities)
            self.assertEqual(2, len(removed))
            self.assertTrue(removed <= lesser, "The ordinary recipe must consume only actual Lesser Life ingredients")
            self.assertEqual(1, len(added))
            output = after_items[added.pop()]
            self.assertEqual("LifePotion", self.call(output, "getTypeId"))
            self.assertEqual(2, self.call(output, "getNumericProperty", "power"))
            self.assertEqual(before, self.marketTransactionState())
            try:
                self.recordHealingConservationEffect("basic craft verified")
            except BaseException:
                pass
            crafted += 1
        print(
            "MCP hunt ordinary basic brewing",
            {"crafted": crafted, "gold": self.call(self.player, "getGold")},
            flush=True,
        )
        return crafted

    def fundBasicIngredientsWithOwnedMana(self, market, required_gold):
        self.assertEqual((106, 111, 0), self.coords())
        self.assertEqual(market, self.call(self.object("market1"), "getObjectProperty", "market"))
        shortfall = required_gold - self.call(self.player, "getGold")
        if shortfall <= 0 or self.call(self.player, "getMana") < self.call(self.player, "getManaMax"):
            return 0
        potions = json.loads(
            (Path(__file__).resolve().parents[1] / "res/config/potions.json").read_text(encoding="utf-8")
        )
        disposable_mana_ids = {
            type_id
            for type_id, config in potions.items()
            if config.get("class") == "ManaPotion" and config.get("properties", {}).get("singleUse") is True
        }
        inventory = self.call(self.player, "getItems")
        candidates = [
            item
            for item in inventory
            if self.call(item, "getTypeId") in disposable_mana_ids
            and self.call(item, "hasTag", "mana")
            and not self.call(item, "hasTag", "heal")
            and not self.call(item, "hasTag", "quest")
            and self.call(item, "getBoolProperty", "singleUse")
        ]
        self.assertLessEqual(len(candidates), 128)
        quoted = [
            (self.call(market, "getBuyCost", item), self.call(item, "getTypeId"), self.call(item, "getName"), item)
            for item in candidates
        ]
        quoted = sorted((quote for quote in quoted if quote[0] > 0), key=lambda quote: quote[:3])
        selected, proceeds = [], 0
        for quote in quoted:
            selected.append(quote)
            proceeds += quote[0]
            if proceeds >= shortfall:
                break
        if proceeds < shortfall:
            return 0
        before = self.marketTransactionState()
        owned = {item["__handle__"] for item in inventory}
        stocked = {item["__handle__"] for item in self.call(market, "getItems")}
        sold = []
        for price, type_id, name, item in selected:
            identity = item["__handle__"]
            self.assertIn(identity, owned)
            self.assertNotIn(identity, stocked)
            self.assertIn(identity, [entry["__handle__"] for entry in self.call(self.player, "getItems")])
            gold_before = self.call(self.player, "getGold")
            self.call(market, "buyItem", self.player, item)
            self.assertEqual(gold_before + price, self.call(self.player, "getGold"))
            owned.remove(identity)
            stocked.add(identity)
            self.assertEqual(owned, {entry["__handle__"] for entry in self.call(self.player, "getItems")})
            self.assertEqual(stocked, {entry["__handle__"] for entry in self.call(market, "getItems")})
            self.assertEqual(before, self.marketTransactionState())
            sold.append({"name": name, "typeId": type_id, "price": price})
        self.assertGreaterEqual(self.call(self.player, "getGold"), required_gold)
        try:
            self.recordHealingConservationEffect("mana sold", rows=sold)
        except BaseException:
            pass
        print(
            "MCP hunt owned mana funding",
            {"sold": sold, "requiredGold": required_gold, "gold": self.call(self.player, "getGold")},
            flush=True,
        )
        return len(sold)

    def buyFiniteBasicIngredientsAtAuthoredMarket(self, initial):
        self.walkTo("market1")
        market_actor = self.object("market1")
        self.assertEqual((106, 111, 0), self.coords(market_actor))
        self.assertEqual(self.coords(market_actor), self.coords())
        market = self.call(market_actor, "getObjectProperty", "market")
        candidates = self.basicLesserIngredients(self.call(market, "getItems"))
        if initial and not hasattr(self, "original_lesser_shop_names"):
            self.original_lesser_shop_names = tuple(self.call(item, "getName") for item in candidates)
            self.purchased_lesser_shop_names = set()
            self.retained_lesser_shop_name = self.call(candidates[-1], "getName") if candidates else None
        original_names = getattr(self, "original_lesser_shop_names", ())
        purchased_names = getattr(self, "purchased_lesser_shop_names", set())
        candidates = [
            item
            for item in candidates
            if self.call(item, "getName") in original_names and self.call(item, "getName") not in purchased_names
        ]
        if initial:
            candidates = [item for item in candidates if self.call(item, "getName") != self.retained_lesser_shop_name]
        needed = 1 if len(self.basicLesserIngredients(self.call(self.player, "getItems"))) % 2 else 2
        receipt = {
            "initial": initial,
            "originalNames": list(original_names),
            "purchasedNames": sorted(purchased_names),
            "availableOriginalNames": [self.call(item, "getName") for item in candidates],
            "needed": needed,
            "gold": self.call(self.player, "getGold"),
        }
        candidates = candidates[:needed]
        if len(candidates) < needed:
            self.rememberFiniteOriginalHealingStock(receipt, None, "incomplete original pair")
            print("MCP hunt finite original stock", {**receipt, "skip": "incomplete original pair"}, flush=True)
            return 0
        quotes = [self.call(market, "getSellCost", item) for item in candidates]
        self.assertTrue(all(price > 0 for price in quotes))
        required_gold = sum(quotes) + 20
        if required_gold > self.call(self.player, "getGold"):
            self.fundBasicIngredientsWithOwnedMana(market, required_gold)
            receipt["gold"] = self.call(self.player, "getGold")
        if required_gold > self.call(self.player, "getGold"):
            self.rememberFiniteOriginalHealingStock(receipt, quotes, "unaffordable")
            print("MCP hunt finite original stock", {**receipt, "quotes": quotes, "skip": "unaffordable"}, flush=True)
            return 0
        self.rememberFiniteOriginalHealingStock(receipt, quotes, "")
        print("MCP hunt finite original stock", {**receipt, "quotes": quotes, "skip": ""}, flush=True)
        before = self.marketTransactionState()
        purchases = []
        for item, price in zip(candidates, quotes):
            identity = item["__handle__"]
            self.assertIn(identity, [stocked["__handle__"] for stocked in self.call(market, "getItems")])
            self.assertNotIn(identity, [owned["__handle__"] for owned in self.call(self.player, "getItems")])
            gold_before = self.call(self.player, "getGold")
            self.assertTrue(self.call(market, "sellItem", self.player, item))
            self.assertEqual(gold_before - price, self.call(self.player, "getGold"))
            self.assertNotIn(identity, [stocked["__handle__"] for stocked in self.call(market, "getItems")])
            self.assertIn(identity, [owned["__handle__"] for owned in self.call(self.player, "getItems")])
            self.assertEqual(before, self.marketTransactionState())
            name = self.call(item, "getName")
            self.purchased_lesser_shop_names.add(name)
            purchases.append({"name": name, "price": price})
        try:
            self.recordHealingConservationEffect("Lesser bought", rows=purchases)
        except BaseException:
            pass
        print("MCP hunt finite authored ingredient purchase", {"initial": initial, "items": purchases}, flush=True)
        return len(purchases)

    def convertOwnedHealingAtAuthoredMarket(self, initial):
        self.brewOwnedBasicLifePotions()
        self.sellWeakHealingStockAtAuthoredMarket(preserve_ingredients=True)
        self.brewOwnedBasicLifePotions()
        self.buyFiniteBasicIngredientsAtAuthoredMarket(initial)
        self.brewOwnedBasicLifePotions()

    def healingPreparationInventory(self):
        scout_sequence = None
        try:
            scout_sequence = self.beginScoutHealingBoundary("readiness inventory")
        except BaseException:
            pass
        properties = json.loads(self.engine("jsonify", self.player))["properties"]
        try:
            self.observeScoutHealingBoundary("readiness inventory", properties, scout_sequence)
        except BaseException:
            pass
        items = {}
        for item in properties.get("items") or []:
            identity = self.itemIdentity(item)
            self.assertTrue(identity["name"], "Earned preparation items must have native identities")
            self.assertNotIn(identity["name"], items, "Earned preparation must not clone item identities")
            items[identity["name"]] = {**identity, "heal": "heal" in item["properties"].get("tags", [])}
        strong = sum(item["heal"] and item["power"] > 1 for item in items.values())
        lesser = sum(item["typeId"] == "LesserLifePotion" for item in items.values())
        gold = self.call(self.player, "getGold")
        self.healing_preparation_gold = gold
        try:
            self.rememberHealingConservation("readiness inventory", properties.get("items") or [])
        except BaseException:
            pass
        return {"items": items, "strong": strong, "brewable": min(lesser // 2, gold // 20)}

    def ensureAuthoredHealingReadiness(self, initial=True):
        # The Scout has consumed six strong heals in a single fight. With one recipe left at the
        # market, carrying 15 allows ten on return without counting on a particular later drop.
        target = 13 if initial else 10
        desired = 15 if initial else target
        reserve_attempts = desired - target
        fights = 0
        self.convertOwnedHealingAtAuthoredMarket(initial)
        inventory = self.healingPreparationInventory()

        def reportReadiness():
            try:
                self.rememberHealingConservation("ready13" if initial else "ready10", None)
            except BaseException:
                pass
            print(
                "MCP hunt measured healing readiness",
                {"initial": initial, "target": target, "strongStock": inventory["strong"], "fights": fights},
                flush=True,
            )

        if inventory["strong"] >= desired:
            reportReadiness()
            return
        anchors = ((19, 10, 0), (57, 103, 0))
        original = {}
        for actor in self.call(self.game_map, "getObjects"):
            if self.call(actor, "getTypeId") != "Pritz" or not self.call(actor, "isAlive"):
                continue
            if self.call(actor, "getStringProperty", "affiliation") != "gooby":
                continue
            position = self.coords(actor)
            eligible = [index for index, anchor in enumerate(anchors) if anchor[2] == position[2]]
            if not eligible:
                continue
            anchor_index = min(eligible, key=lambda index: sum(abs(a - b) for a, b in zip(position, anchors[index])))
            name = self.call(actor, "getName")
            self.assertEqual(actor, self.call(self.game_map, "getObjectByName", name))
            original[name] = (actor, anchor_index)
        print(
            "MCP hunt frozen authored healing pool",
            {"initial": initial, "target": target, "count": len(original), "names": sorted(original)},
            flush=True,
        )
        consumed = set()
        conversions = 1
        while inventory["strong"] < desired:
            while inventory["strong"] + inventory["brewable"] < desired:
                current = self.coords()
                candidates = []
                for name, (frozen_actor, index) in original.items():
                    actor = self.call(self.game_map, "getObjectByName", name)
                    if actor is None:
                        continue
                    self.assertEqual(frozen_actor, actor, "Preparation must retain the frozen authored actor identity")
                    if not self.call(actor, "isAlive"):
                        continue
                    destination = self.coords(actor)
                    if destination[2] != anchors[index][2]:
                        continue
                    self.assertEqual("Pritz", self.call(actor, "getTypeId"))
                    self.assertEqual("gooby", self.call(actor, "getStringProperty", "affiliation"))
                    candidates.append((sum(abs(a - b) for a, b in zip(current, destination)), name, index))
                candidates.sort()
                if fights >= 18 or not candidates:
                    if fights or inventory["strong"] < target:
                        # An odd earned Lesser can still pair with the untouched original shop item.
                        self.assertLess(conversions, 20, "Earned healing conversion must remain bounded")
                        self.convertOwnedHealingAtAuthoredMarket(initial)
                        conversions += 1
                        inventory = self.healingPreparationInventory()
                    if inventory["strong"] >= target:
                        reportReadiness()
                        return
                try:
                    self.assertLess(
                        fights, 18, ("Bounded authored healing preparation exhausted", target, inventory, fights)
                    )
                    self.assertTrue(
                        candidates,
                        ("Finite living authored Pritz exhausted before healing readiness", target, inventory),
                    )
                except AssertionError as error:
                    try:
                        self.reportAuthoredHealingReadinessFailure(
                            initial, target, inventory, fights, conversions, original, candidates
                        )
                    except BaseException:
                        pass
                    try:
                        self.addHealingConservationNote(error, initial)
                    except BaseException:
                        pass
                    raise
                _, name, anchor_index = candidates[0]
                actor = self.call(self.game_map, "getObjectByName", name)
                self.assertEqual(original[name][0], actor, "Preparation must fight the existing authored actor")
                before = self.healingPreparationInventory()
                if reserve_attempts and before["strong"] + before["brewable"] >= target:
                    # Keep optional training to two fights even when neither yields healing.
                    reserve_attempts -= 1
                    if reserve_attempts == 0:
                        desired = target
                exp_before = self.call(self.player, "getNumericProperty", "exp")
                road = ((9, 36, 0), (9, 37, 0)) if anchor_index == 0 else ((57, 115, 0), (58, 115, 0))
                self.recoverOnRoadPair(*road, "earned healing road recovery")
                if self.call(self.game_map, "getObjectByName", name) is not None:
                    self.walkTo(name, allow_removed=True)
                self.assertIsNone(self.call(self.game_map, "getObjectByName", name))
                exp_after = self.call(self.player, "getNumericProperty", "exp")
                self.assertGreater(exp_after, exp_before, "Healing preparation must earn experience in real combat")
                inventory = self.healingPreparationInventory()
                self.assertFalse(consumed.intersection(inventory["items"]), "Consumed earned items must not reappear")
                removed = before["items"].keys() - inventory["items"].keys()
                added = inventory["items"].keys() - before["items"].keys()
                for retained in before["items"].keys() & inventory["items"].keys():
                    self.assertEqual(before["items"][retained], inventory["items"][retained])
                consumed.update(removed)
                fights += 1
                try:
                    self.recordHealingConservationEffect("Pritz observed", removed=removed, added=added, actor=name)
                except BaseException:
                    pass
                print(
                    "MCP hunt earned healing combat receipt",
                    {
                        "name": name,
                        "expBefore": exp_before,
                        "expAfter": exp_after,
                        "consumed": [before["items"][key] for key in sorted(removed)],
                        "earned": [inventory["items"][key] for key in sorted(added)],
                        "strongStock": inventory["strong"],
                        "ownedBrewable": inventory["brewable"],
                        "fights": fights,
                        "fightBudget": 18,
                    },
                    flush=True,
                )
            self.assertLess(conversions, 20, "Earned healing conversion must remain bounded")
            self.convertOwnedHealingAtAuthoredMarket(initial)
            conversions += 1
            inventory = self.healingPreparationInventory()
        reportReadiness()

    def prepareHealingStockAtAuthoredMarket(self, initial=True):
        try:
            self.brewOwnedBasicLifePotions()
            self.sellWeakHealingStockAtAuthoredMarket(preserve_ingredients=True)
            self.brewOwnedBasicLifePotions()
            self.buyFiniteBasicIngredientsAtAuthoredMarket(initial)
            self.brewOwnedBasicLifePotions()
            self.sellWeakHealingStockAtAuthoredMarket(preserve_ingredients=True, require_strong=True)
            self.snapshot("initial basic healing preparation" if initial else "new loot healing preparation")
        except Exception:
            try:
                self.reportCombatFailure("healing preparation", getattr(self, "hunt_actors", {}))
            except Exception:
                pass
            raise

    def earnSorcererWardScroll(self):
        self.assertEqual(self.coords(self.object("nouraajdChapel")), self.coords())
        dialog = self.dialog("berenDialog")
        self.assertTrue(self.call(dialog, "invokeCondition", "can_decode_stained_glass_ward"))
        before = {item["__handle__"] for item in self.call(self.player, "getItems")}
        self.action(dialog, "decode_stained_glass_ward")
        inventory = self.call(self.player, "getItems")
        after = {item["__handle__"] for item in inventory}
        self.assertTrue(before <= after, "The actual class deed must preserve existing owned items")
        awarded = [item for item in inventory if item["__handle__"] not in before]
        self.assertEqual(1, len(awarded), "The actual class deed must award exactly one new parchment")
        self.assertEqual("Scroll", self.call(awarded[0], "getTypeId"))
        self.earned_ward_scroll_name = self.call(awarded[0], "getName")
        self.assertTrue(self.earned_ward_scroll_name)
        self.assertEqual(1, sum(self.call(item, "getName") == self.earned_ward_scroll_name for item in inventory))

    def purchaseVictorLifePotionWithEarnedWard(self):
        self.assertEqual("good_end", self.call(self.game_map, "getStringProperty", "quest_state_victor"))
        self.assertTrue(self.call(self.game_map, "getBoolProperty", "VICTOR_REWARD_GRANTED"))
        handler = self.call(self.game, "getGuiHandler")
        market = self.call(handler, "getRequestedTradeMarket")
        self.assertIsNotNone(market, "The real rescue must expose its actual one-time merchant")
        self.assertEqual("victorMarket", self.call(market, "getTypeId"))
        stock = self.call(market, "getItems")
        self.assertEqual(["LifePotion", "ManaPotion"], sorted(self.call(item, "getTypeId") for item in stock))
        life = next(item for item in stock if self.call(item, "getTypeId") == "LifePotion")
        inventory = self.call(self.player, "getItems")
        self.assertTrue(getattr(self, "earned_ward_scroll_name", None), "The actual class-deed reward must be tracked")
        scrolls = [
            item
            for item in inventory
            if self.call(item, "getTypeId") == "Scroll" and self.call(item, "getName") == self.earned_ward_scroll_name
        ]
        self.assertEqual(1, len(scrolls), "Only the actual class-deed parchment may fund this purchase")
        parchment = scrolls[0]
        equipped = self.call(self.player, "getEquipped")
        self.assertNotIn(parchment, equipped.values())
        self.assertFalse(self.call(parchment, "hasTag", "quest"))
        self.assertTrue(self.call(self.player, "getBoolProperty", "decoded_stained_glass_ward"))
        before = self.marketTransactionState()
        owned = {item["__handle__"] for item in inventory}
        portals = {item["__handle__"] for item in inventory if self.call(item, "getTypeId") == "TownPortalScroll"}
        self.assertEqual(1, len(portals), "The later actual retreat still needs its collected scroll")
        gold_before = self.call(self.player, "getGold")
        sale_price = self.call(market, "getBuyCost", parchment)
        purchase_price = self.call(market, "getSellCost", life)
        self.assertEqual(160, sale_price)
        self.assertEqual(800, purchase_price)
        self.assertGreaterEqual(
            gold_before + sale_price, purchase_price, "Earned gold and the ward must fund this trade"
        )
        self.call(market, "buyItem", self.player, parchment)
        self.assertEqual(gold_before + sale_price, self.call(self.player, "getGold"))
        self.assertEqual(
            owned - {parchment["__handle__"]}, {item["__handle__"] for item in self.call(self.player, "getItems")}
        )
        self.assertEqual(
            {item["__handle__"] for item in stock} | {parchment["__handle__"]},
            {item["__handle__"] for item in self.call(market, "getItems")},
        )
        self.assertTrue(self.call(market, "sellItem", self.player, life))
        gold_after = gold_before + sale_price - purchase_price
        self.assertEqual(gold_after, self.call(self.player, "getGold"))
        self.assertEqual(
            (owned - {parchment["__handle__"]}) | {life["__handle__"]},
            {item["__handle__"] for item in self.call(self.player, "getItems")},
        )
        self.assertTrue(portals <= {item["__handle__"] for item in self.call(self.player, "getItems")})
        self.assertEqual(equipped, self.call(self.player, "getEquipped"))
        self.assertEqual(before, self.marketTransactionState())
        remaining = {item["__handle__"] for item in self.call(market, "getItems")}
        self.assertEqual(
            ({item["__handle__"] for item in stock} - {life["__handle__"]}) | {parchment["__handle__"]}, remaining
        )
        self.assertEqual(market, self.call(handler, "getRequestedTradeMarket"))
        self.assertFalse(self.call(market, "sellItem", self.player, life))
        self.assertEqual(gold_after, self.call(self.player, "getGold"))
        self.assertEqual(remaining, {item["__handle__"] for item in self.call(market, "getItems")})
        print(
            "MCP hunt actual Victor merchant preparation",
            {"life": life, "soldEarnedWard": parchment, "gold": gold_after},
            flush=True,
        )
        try:
            self.recordHealingConservationEffect("Victor purchase verified")
        except BaseException:
            pass
        return life

    def prepareVictorHealingStock(self):
        from tests.gameplay_branch_driver import GameplayBranchDriver

        self.finishOriginalMainQuest()
        walkthrough = self

        class PreparationDialogue:
            test = walkthrough
            map_name = "nouraajd"
            game = walkthrough.game
            _dialog_positions = {}
            call = staticmethod(walkthrough.call)
            pump = staticmethod(walkthrough.pump)
            _dialogStates = GameplayBranchDriver._dialogStates
            choose = GameplayBranchDriver.choose
            select = GameplayBranchDriver.select

            def record(self, choice, **kwargs):
                print("MCP hunt Victor preparation dialogue", choice, flush=True)

        dialogue = PreparationDialogue()

        def select(dialog_id, state_id, number):
            actor = "nouraajdTownHall" if dialog_id == "townHallDialog" else "nouraajdTavern"
            self.assertEqual(self.coords(self.object(actor)), self.coords(), "Quest choices require actual arrival")
            return dialogue.select(dialog_id, state_id, number)

        defeat_before = self.call(self.player, "getStringProperty", "uiDefeatReceipt")

        def recentTrace():
            validator = getattr(self, "_native_combat_validator", None)
            path = getattr(validator, "trace_path", None)
            if path is None:
                return (), ()
            tails, combats = [], {}
            for source in (Path(str(path) + ".1"), Path(path)):
                if not source.is_file():
                    continue
                tail = readNativeLogTail(source, max_bytes=32768, max_lines=128)
                tails.append(tail)
                for line in tail["text"].splitlines():
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(record, dict) or record.get("event") != "combat_finished":
                        continue
                    participants = [record.get("attacker"), *record.get("opponents", ())]
                    if any(isinstance(actor, dict) and actor.get("isPlayer") is True for actor in participants):
                        combats[record["seq"]] = record
            return tuple(tails), tuple(combats[key] for key in sorted(combats))

        def diagnostic(stage, trace=None):
            # Capture the trace before diagnostic RPCs, retaining the combat that caused the checkpoint.
            try:
                tails, combats = recentTrace() if trace is None else trace
                print("MCP hunt Victor native trace checkpoint", {"stage": stage, "combats": combats}, flush=True)
                for tail in tails:
                    print("MCP hunt Victor native trace tail", {"stage": stage, **tail}, flush=True)
            except Exception as error:
                print("MCP hunt Victor trace unavailable", stage, type(error).__name__, str(error)[:512], flush=True)
            try:
                actors = {}
                for name in ("cultLeaderQuest", *("victorCultist" + str(index) for index in range(1, 5))):
                    actor = self.call(self.game_map, "getObjectByName", name)
                    if actor is not None:
                        actors[name] = actor
                self.reportCombatFailure("Victor preparation " + stage, actors)
            except Exception as error:
                print("MCP hunt Victor snapshot unavailable", stage, type(error).__name__, str(error)[:512], flush=True)

        def nativeTurn():
            before = self.call(self.game_map, "getTurn")
            history = self.call(self.game_map, "getStringProperty", "combatHistory")
            validator = getattr(self, "_native_combat_validator", None)
            previous_seq = getattr(validator, "_combat_trace_seq", 0)
            diagnosed = False
            try:
                self.call(self.game_map, "move")
                self.pump()
                self.assertEqual(before + 1, self.call(self.game_map, "getTurn"))
                alive = self.call(self.player, "isAlive")
                receipt = self.call(self.player, "getStringProperty", "uiDefeatReceipt")
                if not alive or receipt != defeat_before:
                    diagnostic("failed native turn")
                    diagnosed = True
                if not alive:
                    self.fail(self.snapshot("Victor preparation survival"))
                self.assertEqual(defeat_before, receipt)
            except BaseException:
                if not diagnosed:
                    diagnostic("failed native turn")
                raise
            try:
                trace = recentTrace()
                completed = any(record["seq"] > previous_seq for record in trace[1])
                if completed or history != self.call(self.game_map, "getStringProperty", "combatHistory"):
                    diagnostic("completed native combat", trace)
            except Exception as error:
                print("MCP hunt Victor checkpoint unavailable", type(error).__name__, str(error)[:512], flush=True)

        diagnostic("before tavern approach")
        self.walkTo("nouraajdTavern")
        tavern = self.object("nouraajdTavern")
        self.assertEqual(1, self.call(tavern, "getNumericProperty", "visited"))
        select("tavernDialog1", "INKEEPER_ABOUT_CULTISTS", 1)
        select("tavernDialog1", "INKEEPER_ABOUT_GIRL", 2)
        opened = self.call(tavern, "getNumericProperty", "time_visited")
        for _ in range(51):
            if self.call(self.game_map, "getTurn") - opened > 50:
                break
            nativeTurn()
        self.assertGreater(self.call(self.game_map, "getTurn") - opened, 50)
        position = self.coords(tavern)
        neighbors = [(position[0] + dx, position[1] + dy, position[2]) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        departure = next((value for value in neighbors if value in self.walkable), None)
        self.assertIsNotNone(departure, "The authored tavern must have a cardinal exit")
        self.step(departure)
        self.walkTo("nouraajdTavern")
        self.assertEqual(2, self.call(tavern, "getNumericProperty", "visited"))
        select("tavernDialog2", "INKEEPER_RANT", 1)
        select("tavernDialog2", "YELLED_AT_VICTOR", 0)
        self.assertTrue(self.call(self.game_map, "getBoolProperty", "TALKED_TO_VICTOR"))
        select("tavernDialog2", "VICTOR_SPEECH", 1)
        select("tavernDialog2", "SUGGEST_TOWN_HALL", 0)
        self.walkTo("nouraajdTownHall")
        self.assertTrue(self.call(self.dialog("townHallDialog"), "invokeCondition", "can_discuss_victor_records"))
        diagnostic("before spawning courtyard")
        dialogue.choose("townHallDialog", "spawn_cultists", condition=None)
        diagnostic("after spawning courtyard")
        self.assertEqual("encounter_active", self.call(self.game_map, "getStringProperty", "quest_state_victor"))
        leader = self.object("cultLeaderQuest")
        self.assertTrue(self.call(leader, "isAlive"))
        spawned = self.call(self.game_map, "getNumericProperty", "VICTOR_COURTYARD_TURN")
        experience = self.call(self.player, "getNumericProperty", "exp")
        # Actual targeting opponents approach the town hall; chasing the moving leader can oscillate beside a wall.
        for _ in range(75):
            if self.call(self.game_map, "getStringProperty", "quest_state_victor") != "encounter_active":
                break
            self.assertLess(self.call(self.game_map, "getTurn") - spawned, 75)
            nativeTurn()
        self.assertEqual("good_end", self.call(self.game_map, "getStringProperty", "quest_state_victor"))
        self.assertFalse(self.call(leader, "isAlive"), "Only an actual leader defeat can complete the rescue")
        self.assertIsNone(self.call(self.game_map, "getObjectByName", "cultLeaderQuest"))
        self.assertGreater(self.call(self.player, "getNumericProperty", "exp"), experience)
        history = json.loads(self.call(self.game_map, "getStringProperty", "combatHistory"))
        self.assertTrue(history, "The real rescue must retain its native combat witness")
        self.call(self.player, "checkQuests")
        self.assertIn("victorQuest", self.questNames("getCompletedQuests"))
        print(
            "MCP hunt actual Victor rescue",
            {"turns": self.call(self.game_map, "getTurn") - spawned, "combat": history[-8:]},
            flush=True,
        )
        self.purchaseVictorLifePotionWithEarnedWard()

    def prepareSorcererForHunt(self):
        self.prepareVictorHealingStock()
        self.prepareHealingStockAtAuthoredMarket()

    def prepareThroughRolf(self):
        self.recoverOnRoadPair((44, 106, 0), (44, 107, 0), "opened gate road recovery")
        self.snapshot("before original Rolf cave")
        self.walkTo("cave1", allow_removed=True)
        self.assertTrue(self.call(self.game_map, "getBoolProperty", "completed_rolf"))
        self.assertGreater(self.call(self.player, "countItems", "skullOfRolf"), 0)
        self.snapshot("after original Rolf cave")
        for _ in range(32):
            if self.call(self.player, "getLevel") >= 4:
                break
            candidates = self.nearbyRolfEnemies()
            if not candidates:
                break
            if self.call(self.player, "getHp") < self.call(self.player, "getHpMax") or self.call(
                self.player, "getMana"
            ) < self.call(self.player, "getManaMax"):
                self.recoverOnRoadPair((9, 36, 0), (9, 37, 0), "Rolf road recovery")
                candidates = self.nearbyRolfEnemies()
                if not candidates:
                    break
            name = candidates[0][1]
            before = self.snapshot("before authored Pritz " + name)
            self.walkTo(name, allow_removed=True)
            after = self.snapshot("after authored Pritz " + name)
            self.assertIsNone(self.call(self.game_map, "getObjectByName", name))
            self.assertGreater(after["exp"], before["exp"], "Preparation must earn experience through real combat")
        self.assertGreaterEqual(self.call(self.player, "getLevel"), 3, self.snapshot("Rolf preparation complete"))
        self.recoverOnRoadPair((9, 36, 0), (9, 37, 0), "before hunt Rolf road recovery")

    def prepareThroughCatacombs(self):
        original_catacombs = self.call(self.game_map, "getObjectByName", "catacombs")
        if original_catacombs is not None or self.call(self.player, "getLevel") < 4:
            # Follow authored roads; the grass shortcut crosses the occupied cave before recovery.
            for waypoint in ((9, 39, 0), (8, 39, 0), (8, 49, 0), (9, 49, 0), (9, 81, 0), (30, 81, 0), (30, 115, 0)):
                self.walkCoords(waypoint)
            self.recoverOnRoadPair((57, 115, 0), (58, 115, 0), "before original catacombs road recovery")
            catacombs = self.call(self.game_map, "getObjectByName", "catacombs")
            self.assertIsNotNone(catacombs)
            self.assertEqual(original_catacombs, catacombs, "Preparation must visit the original authored cave")
            relics_before = self.call(self.player, "countItems", "holyRelic")
            self.snapshot("before original catacombs")
            self.walkTo("catacombs", allow_removed=True)
            self.assertIsNone(self.call(self.game_map, "getObjectByName", "catacombs"))
            self.assertEqual(relics_before + 1, self.call(self.player, "countItems", "holyRelic"))
            self.snapshot("after original catacombs arrival")
            for _ in range(18):
                if self.call(self.player, "getLevel") >= 4:
                    break
                candidates = self.nearbyAuthoredPritz((57, 103, 0))
                if not candidates:
                    break
                if self.call(self.player, "getHp") < self.call(self.player, "getHpMax") or self.call(
                    self.player, "getMana"
                ) < self.call(self.player, "getManaMax"):
                    self.recoverOnRoadPair((57, 115, 0), (58, 115, 0), "catacombs road recovery")
                    candidates = self.nearbyAuthoredPritz((57, 103, 0))
                    if not candidates:
                        break
                name = candidates[0][1]
                before = self.snapshot("before authored catacombs Pritz " + name)
                self.walkTo(name, allow_removed=True)
                after = self.snapshot("after authored catacombs Pritz " + name)
                self.assertIsNone(self.call(self.game_map, "getObjectByName", name))
                self.assertGreater(
                    after["exp"], before["exp"], "Catacombs preparation must earn real combat experience"
                )
            self.recoverOnRoadPair((57, 115, 0), (58, 115, 0), "after catacombs road recovery")
        self.assertGreaterEqual(self.call(self.player, "getLevel"), 4, self.snapshot("earned hunt preparation"))
        self.assertGreaterEqual(self.call(self.player, "getNumericProperty", "exp"), 6000)

    def advanceQuestEvaluationTurn(self):
        self.assertTrue(self.call(self.player, "isAlive"))
        defeat_before = self.call(self.player, "getStringProperty", "uiDefeatReceipt")
        turn = self.call(self.game_map, "getTurn")
        self.call(self.game_map, "move")
        self.pump()
        self.assertEqual(turn + 1, self.call(self.game_map, "getTurn"))
        self.assertTrue(self.call(self.player, "isAlive"))
        self.assertEqual(defeat_before, self.call(self.player, "getStringProperty", "uiDefeatReceipt"))

    def requireOriginalMainQuestReward(self):
        from tests.gameplay_branch_driver import GameplayBranchDriver
        from tests.gameplay_branch_rewards import requireMainQuestReward

        validator = getattr(self, "_native_combat_validator", None)
        self.assertIsNotNone(validator, "MainQuest requires its native reward evidence")
        GameplayBranchDriver.assertNativeCombatOutcomes(validator)
        return requireMainQuestReward(validator, self.call(self.player, "getName"))

    def finishOriginalMainQuest(self):
        self.snapshot("before original Gooby approach after hunt")
        self.recoverOnRoadPair((109, 100, 0), (109, 101, 0), "Gooby road recovery")
        self.walkTo("gooby1", allow_removed=True)
        self.assertTrue(self.call(self.game_map, "getBoolProperty", "completed_gooby"))
        if "mainQuest" not in self.questNames("getCompletedQuests"):
            gold = self.call(self.player, "getGold")
            self.advanceQuestEvaluationTurn()
            self.assertEqual(gold + 200, self.call(self.player, "getGold"))
        self.assertIn("mainQuest", self.questNames("getCompletedQuests"))
        self.requireOriginalMainQuestReward()
        self.snapshot("original MainQuest complete after hunt")

    def useOrdinaryCombatController(self, player_class):
        # Attachment and save restoration install the interactive controller.
        template = self.call(self.game, "createObject", player_class)
        self.call(self.player, "setFightController", self.call(template, "getFightController"))

    def livingActors(self):
        return {
            slot: self.call(self.game_map, "getObjectByName", record["name"])
            for slot, record in self.state()["slots"].items()
            if record["status"] == "living"
        }

    def trackLivingHuntActors(self):
        for slot, actor in self.livingActors().items():
            self.assertIsNotNone(actor, slot)
            self.assertTrue(self.call(actor, "isAlive"), slot)
            if self.hunt_actors.get(slot) != actor:
                self.hunt_actors[slot] = actor
                resources = {
                    "slot": slot,
                    "name": self.call(actor, "getName"),
                    "hp": self.call(actor, "getHp"),
                    "mana": self.call(actor, "getMana"),
                }
                self.assertGreater(resources["hp"], 0, resources)
                print("MCP hunt tracked living actor", resources, flush=True)

    def captureHuntActors(self, origin, destination):
        distance = min(
            sum(abs(a - b) for a, b in zip(coords, self.hunt_lair_coords)) for coords in (origin, destination)
        )
        if distance <= 12:
            self.trackLivingHuntActors()

    def assertSlotDefeated(self, slot):
        record = self.state()["slots"][slot]
        actor = self.hunt_actors.get(slot)
        self.assertIsNotNone(actor, "The actual living actor must be captured before its fight: " + slot)
        self.assertEqual(record["name"], self.call(actor, "getName"))
        self.assertFalse(self.call(actor, "isAlive"), slot)
        self.assertIsNone(self.call(self.game_map, "getObjectByName", record["name"]), slot)
        self.assertEqual("dead", record["status"])
        if slot not in self.confirmed_dead:
            self.observeActors("confirmed actual " + slot + " defeat", {slot: actor})
            self.confirmed_dead.add(slot)

    def enterHunt(self):
        lair = self.object("cave2")
        self.hunt_lair_coords = self.coords(lair)
        self.capture_before_move = self.captureHuntActors
        before = self.snapshot("before entering the hunt lair")
        healing_stock = [
            {"type": self.call(item, "getTypeId"), "power": self.call(item, "getNumericProperty", "power")}
            for item in self.call(self.player, "getItems")
            if self.call(item, "hasTag", "heal")
        ]
        print("MCP hunt actual earned healing stock", healing_stock, flush=True)
        self.walkTo("cave2")
        self.assertIn(self.state()["stage"], ("scout", "brood"))
        if self.state()["slots"]["scout"]["status"] == "dead":
            self.assertSlotDefeated("scout")
            self.assertGreater(self.call(self.player, "getNumericProperty", "exp"), before["exp"])
        else:
            self.defeat("scout")
        self.assertEqual("brood", self.state()["stage"])
        self.assertFalse(self.call(self.game_map, "getBoolProperty", "octobogzHuntCleared"))
        self.trackLivingHuntActors()
        if getattr(self, "mcp_profile_class", None) == "Sorcerer":
            self.snapshot("after scout")
            self.equipEarnedBroodWeapon()

    def observeActors(self, stage, actors):
        for slot, actor in actors.items():
            self.assertIsNotNone(actor, slot)
            properties = json.loads(self.engine("jsonify", actor))["properties"]
            packet = (
                self.call(actor, "getObjectProperty", "enemyRoleDamagePacket")
                if properties.get("enemyRoleDamagePacket") is not None
                else None
            )
            observation = {
                "stage": stage,
                "slot": slot,
                "phase": self.call(actor, "getStringProperty", "octobogzCombatPhase"),
                "pulse": self.call(actor, "getBoolProperty", "octobogzPulseUsed"),
                "effect": self.call(actor, "getBoolProperty", "octobogzPulseEffectApplied"),
                "damage_roll": self.call(actor, "getNumericProperty", "enemyRoleAttackBudget"),
                "normal": self.call(packet, "getNumericProperty", "normal") if packet else 0,
                "shadow": self.call(packet, "getNumericProperty", "shadow") if packet else 0,
                "alive": self.call(actor, "isAlive"),
                "hp": self.call(actor, "getHp"),
                "mana": self.call(actor, "getMana"),
            }
            print("MCP hunt actor combat", observation, flush=True)
            self.phase_observations.append(observation)

    def reportCombatFailure(self, stage, actors):
        tail = None
        tail_error = None
        try:
            tail = readNativeLogTail(self.native_log_path)
        except Exception as exc:
            tail_error = (type(exc).__name__, str(exc))
        evidence = {"stage": stage, "class": getattr(self, "mcp_profile_class", "unassigned")}
        try:
            if self.process.poll() is not None:
                raise RuntimeError("MCP process exited before the failure snapshot")
            for key, method, args in (
                ("combatHistory", "getStringProperty", ["combatHistory"]),
                ("combatStatus", "getStringProperty", ["combatStatus"]),
                ("combatRound", "getNumericProperty", ["combatRound"]),
                ("turn", "getTurn", []),
            ):
                evidence[key] = self.harness._mcp_handle_call(self.session, self.game_map, method, args, timeout=5)
            for key, actor in [("player", self.player), *sorted(actors.items())]:
                evidence[key] = json.loads(self.harness._mcp_engine_call(self.session, "jsonify", [actor], timeout=5))
                evidence.setdefault("actorLimits", {})[key] = {
                    "hpMax": self.harness._mcp_handle_call(self.session, actor, "getHpMax", [], timeout=5),
                    "manaMax": self.harness._mcp_handle_call(self.session, actor, "getManaMax", [], timeout=5),
                }
        except Exception as exc:
            evidence["diagnosticError"] = {"type": type(exc).__name__, "message": str(exc)}
        finally:
            try:
                path = self.native_log_path.with_suffix(".failure.jsonl")
                serialized = json.dumps(evidence, ensure_ascii=False)
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(serialized + "\n")
                encoded = serialized.encode("utf-8")
                print(
                    "MCP hunt combat failure snapshot",
                    {"path": str(path), "bytes": len(encoded), "byteLimit": 65536, "truncated": len(encoded) > 65536},
                    flush=True,
                )
                print(encoded[:65536].decode("utf-8", errors="ignore"), flush=True)
            except Exception as exc:
                print("MCP hunt failure snapshot unavailable", type(exc).__name__, str(exc), flush=True)
            try:
                if tail is not None:
                    text = tail.pop("text")
                    print("MCP hunt native failure tail", tail, flush=True)
                    print(text, flush=True)
                else:
                    print("MCP hunt native failure tail unavailable", tail_error, flush=True)
            except Exception as exc:
                print("MCP hunt native failure tail unavailable", type(exc).__name__, str(exc), flush=True)

    def nativeHuntTracePath(self):
        return getattr(getattr(self, "process", None), "_playtest_trace_path", None)

    def captureAlphaApproachRecovery(self):
        failure = getattr(self, "_incidental_brood_recovery_failure", None)
        if failure is not None:
            self.fail(("Incidental Brood recovery failed", failure))
        path = self.nativeHuntTracePath()
        if path is None:
            return None
        brood = self.hunt_actors.get("brood")
        if brood is None or not self.call(brood, "isAlive"):
            return None
        tail = readNativeLogTail(path)
        records = [json.loads(line) for line in tail["text"].splitlines() if line.strip()]
        self.assertTrue(records, "The Alpha approach requires its current native trace checkpoint")
        seq = records[-1].get("seq")
        self.assertIs(type(seq), int)
        self.assertGreater(seq, 0)
        return {
            "path": path,
            "positions": {},
            "startSeq": seq,
            "seq": seq,
            "playerName": self.call(self.player, "getName"),
            "brood": brood,
            "broodName": self.call(brood, "getName"),
            "victory": None,
            "handled": False,
            "failure": None,
        }

    def recoverIncidentalBroodBeforeMapTurn(self):
        state = getattr(self, "_alpha_approach_recovery", None)
        if state is None:
            return
        from tests.gameplay_branch_driver import readNewNativeTrace

        if state["failure"] is not None:
            self.fail(("Incidental Brood recovery failed", state["failure"]))
        try:
            records = readNewNativeTrace(state["path"], state["positions"], state["seq"])
            if records:
                state["seq"] = records[-1]["seq"]

            def actualPlayer(actor):
                return (
                    isinstance(actor, dict)
                    and actor.get("isPlayer") is True
                    and actor.get("name") == state["playerName"]
                )

            def actualBrood(actor):
                return (
                    isinstance(actor, dict)
                    and actor.get("isPlayer") is False
                    and actor.get("name") == state["broodName"]
                )

            for record in records:
                if (
                    record.get("event") != "combat_finished"
                    or record.get("map") != "nouraajd"
                    or type(record.get("outcome")) is not int
                    or record["outcome"] not in (1, 2)
                    or not actualPlayer(record.get("survivor"))
                ):
                    continue
                attacker, opponents = record.get("attacker"), record.get("opponents", ())
                if (
                    record["outcome"] == 1 and actualPlayer(attacker) and any(actualBrood(actor) for actor in opponents)
                ) or (
                    record["outcome"] == 2 and actualBrood(attacker) and any(actualPlayer(actor) for actor in opponents)
                ):
                    state["victory"] = record
            if state["handled"] or self.call(state["brood"], "isAlive"):
                return
            self.assertEqual(state["brood"], self.hunt_actors.get("brood"))
            self.assertEqual(state["playerName"], self.call(self.player, "getName"))
            self.assertIsNotNone(state["victory"], "Incidental Brood death requires a fresh resolved native victory")
            self.assertGreater(state["victory"]["seq"], state["startSeq"])
            self.assertSlotDefeated("brood")
            before = self.snapshot("actual incidental Brood victory before the next Alpha approach turn")
            self.recoverBeforeRoadDeparture(target_percent=100)
            self.assertGreaterEqual(
                self.call(self.player, "getHp"),
                self.call(self.player, "getHpMax"),
                "Finite owned healing cannot safely continue the Alpha approach after the Brood victory",
            )
            state["handled"] = True
            print(
                "MCP hunt incidental Brood owned recovery",
                {"combatSeq": state["victory"]["seq"], "before": before, "hpAfter": self.call(self.player, "getHp")},
                flush=True,
            )
        except Exception as error:
            state["failure"] = (type(error).__name__, str(error)[:2048])
            self._incidental_brood_recovery_failure = state["failure"]
            raise

    def recoverAfterAlphaVictoryBeforeMapTurn(self, alpha):
        if self.call(alpha, "isAlive"):
            self.recoverIncidentalBroodBeforeMapTurn()
            return
        self.assertEqual(alpha, self.hunt_actors.get("alpha"))
        self.assertSlotDefeated("alpha")
        self.recover_before_map_turn = None
        record = self.state()["slots"]["brood"]
        if record["status"] != "living":
            return
        brood = self.hunt_actors.get("brood")
        self.assertIsNotNone(brood, "The living Brood must retain its captured native identity")
        self.assertEqual(record["name"], self.call(brood, "getName"))
        self.assertEqual(brood, self.call(self.game_map, "getObjectByName", record["name"]))
        self.assertTrue(self.call(brood, "isAlive"))
        before = self.snapshot("actual Alpha victory before the next native map turn")
        self.recoverBeforeRoadDeparture(target_percent=100)
        print(
            "MCP hunt post-Alpha owned recovery",
            {"before": before, "hpAfter": self.call(self.player, "getHp")},
            flush=True,
        )

    def defeat(self, slot):
        record = self.state()["slots"][slot]
        if record["status"] == "dead":
            self.assertSlotDefeated(slot)
            return
        self.assertEqual("living", record["status"])
        self.trackLivingHuntActors()
        actors = self.livingActors()
        self.snapshot("before " + slot)
        previous_recovery = getattr(self, "recover_before_map_turn", None)
        previous_approach = getattr(self, "_alpha_approach_recovery", None)
        try:
            if slot == "alpha":
                alpha = self.hunt_actors.get("alpha")
                self.assertIsNotNone(alpha)
                self.assertTrue(self.call(alpha, "isAlive"))
                self._alpha_approach_recovery = self.captureAlphaApproachRecovery()
                self.recover_before_map_turn = lambda: self.recoverAfterAlphaVictoryBeforeMapTurn(alpha)
            self.walkTo(record["name"], allow_removed=True)
            self.snapshot("after " + slot)
            self.observeActors("after " + slot, actors)
            self.assertGreater(
                self.call(self.player, "getNumericProperty", "hp"), 0, "Ordinary player loadout failed against " + slot
            )
            self.assertSlotDefeated(slot)
        except Exception:
            try:
                self.reportCombatFailure("defeat " + slot, actors)
            except Exception:
                pass
            raise
        finally:
            self.recover_before_map_turn = previous_recovery
            self._alpha_approach_recovery = previous_approach

    @staticmethod
    def itemIdentity(item):
        if item is None:
            return None
        properties = item["properties"]
        return {key: properties.get(key, 0 if key == "power" else "") for key in ("name", "typeId", "power")}

    def captureDecisionReplayState(self, slot):
        data = json.loads(self.engine("jsonify", self.player))["properties"]
        player = {
            "name": self.call(self.player, "getName"),
            "classId": self.mcp_profile_class,
            "typeId": self.call(self.player, "getTypeId"),
            "level": self.call(self.player, "getLevel"),
            "exp": data["exp"],
            "hp": data["hp"],
            "mana": data["mana"],
            "gold": self.call(self.player, "getGold"),
            "hpMax": self.call(self.player, "getHpMax"),
            "manaMax": self.call(self.player, "getManaMax"),
            "effects": data["effects"],
            "coords": {axis: data["pos" + axis] for axis in "xyz"},
            "raceId": data.get("raceId", ""),
            "archetypeRaceId": self.call(self.player, "getArchetypeRaceId"),
            "archetypeClassId": self.call(self.player, "getArchetypeClassId"),
            "baseStats": data["baseStats"],
            "levelStats": data["levelStats"],
            "equipment": {slot: self.itemIdentity(item) for slot, item in (data.get("equipped") or {}).items()},
            "inventory": sorted(
                (self.itemIdentity(item) for item in data.get("items") or []),
                key=lambda item: (item["name"], item["typeId"], item["power"]),
            ),
        }
        actors = []
        for actor_slot, actor in sorted(self.livingActors().items()):
            actors.append(
                {
                    "slot": actor_slot,
                    "name": self.call(actor, "getName"),
                    "typeId": self.call(actor, "getTypeId"),
                    "level": self.call(actor, "getLevel"),
                    "hp": self.call(actor, "getHp"),
                    "mana": self.call(actor, "getMana"),
                    "phase": self.call(actor, "getStringProperty", "octobogzCombatPhase"),
                    "role": self.call(actor, "getStringProperty", "octobogzCombatRole"),
                }
            )
        return {
            "saveSlot": slot,
            "playerBefore": player,
            "actorsBefore": actors,
            "registryBefore": self.call(self.game_map, "getStringProperty", "octobogzHuntRegistry"),
        }

    def validateDecisionReplay(self, result, expected):
        self.assertTrue(result["success"])
        self.assertEqual("deterministic-manual-earned-save", result["mode"])
        self.assertEqual(expected["saveSlot"], result["saveSlot"])
        self.assertIsInstance(result["playerComposedStatsBefore"], dict)
        self.assertIsInstance(result["playerComposedStatsBefore"]["properties"], dict)
        self.assertEqual(100, result["seed"])
        for field in ("playerBefore", "actorsBefore", "registryBefore"):
            self.assertEqual(expected[field], result[field], field)
        self.assertTrue(result["cardinalVerified"])
        self.assertGreater(result["movements"], 0)
        self.assertLessEqual(result["movements"], 512)
        self.assertTrue(result["playerAlive"])
        self.assertTrue(result["defeatReceiptUnchanged"])
        self.assertTrue(result["sourceUnchanged"])
        barriers = [decision for decision in result["decisions"] if decision["action"] == "Barrier"]
        self.assertEqual(len(barriers), result["paidBarriers"])
        self.assertGreater(result["paidBarriers"], 0)
        for decision in barriers:
            self.assertEqual(17, decision["cost"], "The learned Barrier must retain its authored cost")
            self.assertGreaterEqual(decision["refund"], 0)
            self.assertLessEqual(decision["refund"], decision["cost"])
            self.assertEqual(decision["cost"] - decision["refund"], decision["manaBefore"] - decision["manaAfter"])
        self.assertTrue(any(decision["refund"] < decision["cost"] for decision in barriers))
        consumed_names = set()
        for decision in (entry for entry in result["decisions"] if entry["action"] == "UseItem"):
            self.assertTrue(decision["consumedOnce"])
            self.assertTrue(decision["healOnlyDisposable"])
            self.assertIn(decision["item"], expected["playerBefore"]["inventory"])
            self.assertNotIn(decision["item"]["name"], consumed_names)
            consumed_names.add(decision["item"]["name"])
            self.assertEqual(0, decision["cost"])
            self.assertEqual(0, decision["refund"])
            self.assertEqual(decision["manaBefore"], decision["manaAfter"])
            self.assertEqual(decision["enemyHpBefore"], decision["enemyHpAfter"])
            self.assertEqual(decision["enemyManaBefore"], decision["enemyManaAfter"])
            self.assertEqual(decision["inventoryCountBefore"] - 1, decision["inventoryCountAfter"])
            self.assertGreater(decision["hpAfter"], decision["hpBefore"])
            self.assertEqual(
                min(decision["hpMax"], decision["hpBefore"] + decision["item"]["power"] * decision["hpMax"] // 5),
                decision["hpAfter"],
            )
        self.assertTrue(result["positivePackets"], "A real paid defensive turn must expose a positive pulse")
        for packet in result["positivePackets"]:
            self.assertIn(packet["slot"], ("brood", "alpha"))
            self.assertTrue(packet["pulse"])
            self.assertTrue(packet["effect"])
            self.assertGreater(packet["damage_roll"], 0)
            self.assertEqual(1, packet["shadow"])
            self.assertEqual(packet["damage_roll"] - 1, packet["normal"])
            self.assertEqual(5, packet["enemyManaBefore"] - packet["enemyManaAfter"])
            effect = packet["linkedEffect"]
            self.assertEqual("octobogzShadowPulseEffect", effect["typeId"])
            actor = next(actor for actor in expected["actorsBefore"] if actor["slot"] == packet["slot"])
            self.assertEqual(actor["name"], effect["caster"])
            self.assertEqual(expected["playerBefore"]["name"], effect["victim"])
            self.assertEqual(1, effect["duration"])
            self.assertEqual(1, effect["timeTotal"])
            self.assertIn(effect["time"], (0, 1))
            bonus = effect["bonus"]["properties"]
            self.assertEqual(-1, bonus["shadowResist"])
            self.assertTrue(
                all(value == 0 for key, value in bonus.items() if key != "shadowResist" and isinstance(value, int))
            )
        return result["positivePackets"]

    def requireDecisionReplayExecutable(self):
        import test as harness

        executable_name = "monster_balance_unit_tests" + (".exe" if os.name == "nt" else "")
        candidates = [Path(directory) / executable_name for directory in (*harness.extension_dirs, self.build_dir)]
        executable = next((path for path in candidates if path.is_file()), None)
        if executable is None:
            if os.environ.get("CI"):
                self.fail("The required native saved-hero decision fixture is missing: " + str(candidates))
            self.skipTest("The current monster_balance_unit_tests binary is required for the saved-hero replay")
        return executable

    def replaySavedOrdinaryDefensiveDecisions(self, slot, save_path, expected):
        executable = getattr(self, "decision_executable", None) or self.requireDecisionReplayExecutable()
        environment = os.environ.copy()
        if os.name == "nt":
            cache = self.build_dir / "CMakeCache.txt"
            values = {}
            if cache.is_file():
                for line in cache.read_text(encoding="utf-8").splitlines():
                    if "=" in line and ":" in line.split("=", 1)[0]:
                        key, value = line.split("=", 1)
                        values[key.split(":", 1)[0]] = value
            python_path = Path(values.get("Python3_EXECUTABLE", sys.executable)).parent
            installed = values.get("_VCPKG_INSTALLED_DIR") or values.get("VCPKG_INSTALLED_DIR")
            triplet = values.get("VCPKG_TARGET_TRIPLET")
            runtime_paths = [executable.parent, self.build_dir, python_path]
            if installed and triplet:
                runtime_paths.append(Path(installed) / triplet / "bin")
            environment["PYTHONHOME"] = str(python_path)
            environment["PATH"] = os.pathsep.join(map(str, runtime_paths)) + os.pathsep + environment.get("PATH", "")
        before_hash = sha256(save_path.read_bytes()).hexdigest()
        live_before = (self.game, self.game_map, self.player, self.call(self.game_map, "getTurn"), self.state())
        resources_before = (self.call(self.player, "getHp"), self.call(self.player, "getMana"), self.coords())
        try:
            completed = subprocess.run(
                [str(executable), "--hunt-decision", slot],
                cwd=self.build_dir,
                env=environment,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            evidence = retainDecisionReplayStreams(completed.stdout, completed.stderr)
            if completed.returncode != 0:
                reportDecisionReplayFailure(completed.stdout, completed.returncode, evidence)
            self.assertEqual(0, completed.returncode, (completed.stdout[-8192:], completed.stderr[-8192:]))
            marker = "NATIVE_HUNT_DECISION_RESULT "
            results = [
                json.loads(line[len(marker) :]) for line in completed.stdout.splitlines() if line.startswith(marker)
            ]
            self.assertEqual(1, len(results), completed.stdout[-8192:])
            packets = self.validateDecisionReplay(results[0], expected)
            self.assertFalse(evidence["errors"], ("Unable to retain the complete replay evidence", evidence))
            print("MCP hunt deterministic ordinary defensive replay", results[0], flush=True)
            return packets
        except subprocess.TimeoutExpired as error:
            retainDecisionReplayStreams(error.stdout, error.stderr)
            for name in ("stdout", "stderr"):
                output = getattr(error, name) or ""
                if isinstance(output, bytes):
                    output = output.decode("utf-8", errors="replace")
                try:
                    print("Saved hunt decision replay timeout " + name, output[-8192:], file=sys.stderr, flush=True)
                except Exception:
                    pass
            raise
        finally:
            self.assertEqual(
                before_hash, sha256(save_path.read_bytes()).hexdigest(), "Replay must not rewrite the save"
            )
            self.assertEqual(
                live_before, (self.game, self.game_map, self.player, self.call(self.game_map, "getTurn"), self.state())
            )
            self.assertEqual(
                resources_before, (self.call(self.player, "getHp"), self.call(self.player, "getMana"), self.coords())
            )

    def assertMeaningfulPulseWitness(self):
        self.assertTrue(self.manual_phase_observations, "The ordinary saved-hero defensive replay remains mandatory")
        positive_packets = [
            observed
            for observed in self.phase_observations + self.manual_phase_observations
            if observed["pulse"] and observed["damage_roll"] > 0 and observed["shadow"] == 1
        ]
        self.assertTrue(positive_packets, "Real combat must exercise a positive shadow packet, not only a phase flag")
        for observed in positive_packets:
            self.assertEqual(
                observed["damage_roll"] - 1, observed["normal"], "The original damage budget must be preserved"
            )

    def testWarriorAndSorcererFinishThreeRealEncountersWithPartialReloadAndRewardOnce(self):
        self.decision_executable = self.requireDecisionReplayExecutable()
        self.phase_observations = []
        self.manual_phase_observations = []
        for player_class in ("Warrior", "Sorcerer"):
            if player_class == "Sorcerer":
                self.restartMcpSession()
            with self.subTest(player_class=player_class):
                self.resetMcpProfile(player_class)
                self.hunt_actors, self.confirmed_dead = {}, set()
                self.capture_before_move = None
                self.startFreshHuntGame(player_class)
                _, self.walkable = authoredRegion("nouraajd")
                self.movement_steps = 0
                self.assertIsNone(self.call(self.game, "getGui"), "The hunt must not create a desktop window")
                self.snapshot("entry")
                starting_blades = self.call(self.player, "countItems", "ShadowBlade")
                # The template's existing AI uses ordinary spells, equipment and carried potions.
                self.useOrdinaryCombatController(player_class)
                self.collectAuthoredRetreatScroll()
                # Earn the authored class discovery reward through its NPC action.
                if player_class == "Warrior":
                    self.walkTo("nouraajdDoor")
                    self.action(self.dialog("doorDialog"), "brace_gate")
                else:
                    self.walkTo("nouraajdDoor")
                    self.action(self.dialog("doorDialog"), "open_door")
                    _, self.walkable = authoredRegion("nouraajd")
                    self.walkTo("nouraajdChapel")
                    self.earnSorcererWardScroll()
                self.prepareThroughRolf()
                self.probeCoordinateReadCosts()
                self.prepareThroughCatacombs()
                if player_class == "Sorcerer":
                    self.prepareSorcererForHunt()
                    self.ensureAuthoredHealingReadiness()
                    self.prepareHealingStockAtAuthoredMarket()
                self.walkTo("questGiver")
                if player_class == "Warrior":
                    self.action(self.dialog("dialog"), "accept_quest")
                    self.assertIn("octoBogzQuest", self.questNames())
                self.walkTo("ambientOctobogzNet")
                self.recoverOnRoadPair((118, 21, 0), (118, 20, 0), "before hunt road recovery")
                self.enterHunt()

                slot = "mcp-octobogz-" + uuid.uuid4().hex
                save_path = self.build_dir / "save" / (slot + ".json")
                self.assertFalse(save_path.exists())
                try:
                    self.assertTrue(self.engine("CMapLoader.saveWithResult", self.game_map, slot))
                    self.assertTrue(save_path.is_file())
                    old_state = self.state()
                    self.game = self.engine("CGameLoader.loadGame")
                    self.engine("CGameLoader.loadSavedGame", self.game, slot)
                    self.refresh()
                    self.pump()
                    self.assertEqual(old_state, self.state())
                    self.useOrdinaryCombatController(player_class)
                    self.trackLivingHuntActors()
                    self.snapshot("partial reload")
                    decision_state = self.captureDecisionReplayState(slot) if player_class == "Warrior" else None
                    gold_before_final = self.call(self.player, "getGold")
                    self.retreatWithOwnedAuthoredScroll()
                    if player_class == "Sorcerer":
                        self.ensureAuthoredHealingReadiness(initial=False)
                        self.prepareHealingStockAtAuthoredMarket(initial=False)
                    self.recoverOnAuthoredRoad()
                    self.defeat("alpha")
                    self.recoverBeforeRemainingBrood(player_class)
                    self.defeat("brood")
                    self.assertEqual({"scout", "brood", "alpha"}, self.confirmed_dead)
                    self.assertEqual("cleared", self.state()["stage"])
                    self.assertTrue(self.call(self.game_map, "getBoolProperty", "OCTOBOGZ_SLAIN"))
                    self.assertIsNone(self.call(self.game_map, "getObjectByName", "cave2"))
                    self.walkTo("questGiver")
                    gold_before_claim = self.call(self.player, "getGold")
                    self.action(self.dialog("dialog"), "accept_quest")
                    gold_after_claim = self.call(self.player, "getGold")
                    if player_class == "Sorcerer":
                        self.assertEqual(gold_before_claim + 1000, gold_after_claim)
                    else:
                        self.assertGreaterEqual(gold_before_claim, gold_before_final + 1000)
                        self.assertEqual(gold_before_claim, gold_after_claim)
                    self.assertEqual(starting_blades + 1, self.call(self.player, "countItems", "ShadowBlade"))
                    self.assertIn("octoBogzQuest", self.questNames("getCompletedQuests"))
                    self.action(self.dialog("dialog"), "accept_quest")
                    self.assertEqual(gold_after_claim, self.call(self.player, "getGold"))
                    self.assertEqual(starting_blades + 1, self.call(self.player, "countItems", "ShadowBlade"))
                    self.finishOriginalMainQuest()
                    self.assertGreater(self.movement_steps, 100)
                    self.snapshot("completed")
                    print(
                        "MCP OctoBogz real combat completed for",
                        player_class,
                        "adjacent steps",
                        self.movement_steps,
                        flush=True,
                    )
                    if decision_state is not None:
                        self.manual_phase_observations += self.replaySavedOrdinaryDefensiveDecisions(
                            slot, save_path, decision_state
                        )
                finally:
                    save_path.unlink(missing_ok=True)
                    save_path.with_suffix(".json.bak").unlink(missing_ok=True)
        self.assertMeaningfulPulseWitness()

    def readScoutHealingTrace(self, evidence, *, baseline=False):
        validator = getattr(self, "_native_combat_validator", None)
        path = getattr(validator, "trace_path", None)
        if path is None:
            evidence.gap("native-trace-unavailable")
            return None
        if not baseline and not evidence.baseline_aligned:
            evidence.gap("baseline-unaligned")
            return None
        try:
            from tests.gameplay_branch_driver import readNewNativeTrace

            records = readNewNativeTrace(path, evidence.positions, evidence.sequence)
            if baseline:
                head = records[-1]["seq"] if records else evidence.sequence
                evidence.alignBaseline(head, len(records))
            else:
                evidence.native(records)
            return evidence.sequence
        except BaseException:
            evidence.gap("baseline-trace-read-error" if baseline else "native-trace-read-error")
            return None

    def beginScoutHealingBoundary(self, stage):
        if getattr(self, "mcp_profile_class", None) != "Sorcerer" or stage not in ScoutHealingBoundaryEvidence.STAGES:
            return None
        evidence = getattr(self, "scout_healing_evidence", None)
        if evidence is None:
            if stage != "before entering the hunt lair":
                return None
            validator = getattr(self, "_native_combat_validator", None)
            evidence = ScoutHealingBoundaryEvidence(getattr(validator, "_combat_trace_seq", 0), None)
            self.scout_healing_evidence = evidence
            return self.readScoutHealingTrace(evidence, baseline=True)
        return self.readScoutHealingTrace(evidence)

    def captureScoutCombatContext(self, stage):
        evidence = getattr(self, "scout_healing_evidence", None)
        if (
            getattr(self, "mcp_profile_class", None) != "Sorcerer"
            or stage not in ("before entering the hunt lair", "after scout")
            or evidence is None
            or stage not in evidence.boundaries
        ):
            return
        context = {"complete": True, "gaps": [], "sequenceBefore": evidence.sequence}
        limits = {"equipped": 8, "effects": 12, "actions": 16}
        stat_keys = (
            "strength",
            "agility",
            "stamina",
            "intelligence",
            "armor",
            "block",
            "dmgMin",
            "dmgMax",
            "attack",
            "hit",
            "crit",
            "fireResist",
            "frostResist",
            "normalResist",
            "thunderResist",
            "shadowResist",
            "damage",
            "mainStat",
        )

        def gap(reason):
            if reason not in context["gaps"]:
                context["gaps"].append(reason)

        def text(value, limit):
            if type(value) is not str or len(value.encode("utf-8")) > limit:
                raise ValueError("Bounded native text required")
            return value

        def integer(value):
            if type(value) is not int or not -(2**31) <= value < 2**31:
                raise ValueError("Native integer required")
            return value

        def boolean(value):
            if type(value) is not bool:
                raise ValueError("Native boolean required")
            return value

        def stats(properties):
            result = {}
            for key in stat_keys:
                value = properties[key]
                if key == "mainStat":
                    result[key] = text(value, 80)
                else:
                    result[key] = integer(value)
            return result

        def properties(handle):
            raw = self.engine("jsonify", handle)
            if type(raw) is not str or len(raw.encode("utf-8")) > 4096:
                raise ValueError("Native descriptor exceeds diagnostic cap")
            result = json.loads(raw)["properties"]
            if type(result) is not dict:
                raise ValueError("Native descriptor required")
            return result

        def identity(values):
            return {"name": text(values["name"], 160), "typeId": text(values["typeId"], 80)}

        def effect(values):
            if values is None:
                return None
            values = values["properties"]
            return {
                **identity(values),
                "duration": integer(values["duration"]),
                "timeLeft": integer(values["timeLeft"]),
                "cumulative": boolean(values["cumulative"]),
                "bonus": stats(values["bonus"]["properties"]) if values.get("bonus") is not None else None,
                "buff": "buff" in (values.get("tags") or []),
            }

        try:
            context["turnBefore"] = self.call(self.game_map, "getTurn")
        except BaseException:
            gap("turn-read-error")
        try:
            context["stats"] = stats(properties(self.call(self.player, "getStats")))
        except BaseException:
            gap("stats-read-error")
        for key, getter in (
            ("equipped", "getEquipped"),
            ("effects", "getEffects"),
            ("actions", "getEffectiveInteractions"),
        ):
            rows = []
            try:
                collection = self.call(self.player, getter)
                if key == "equipped":
                    if type(collection) is not dict:
                        raise ValueError("Native equipment map required")
                    entries = []
                    for slot, handle in collection.items():
                        entries.append((slot, handle))
                        if len(entries) == limits[key]:
                            break
                    entries.sort(key=lambda row: row[0])
                else:
                    if type(collection) is not list:
                        raise ValueError("Native collection required")
                    entries = list(enumerate(collection[: limits[key]]))
                context[key + "Count"] = len(collection)
                if len(collection) > limits[key]:
                    gap(key + "-count-cap")
                for slot, handle in entries[: limits[key]]:
                    try:
                        values = properties(handle)
                        if key == "equipped":
                            row = {
                                **identity(values),
                                "slot": text(slot, 16),
                                "power": integer(values["power"]),
                                "bonus": (
                                    stats(values["bonus"]["properties"]) if values.get("bonus") is not None else None
                                ),
                            }
                        elif key == "effects":
                            row = effect({"properties": values})
                        else:
                            row = {
                                **identity(values),
                                "manaCost": integer(values["manaCost"]),
                                "selfTarget": boolean(values["selfTarget"]),
                                "committedManaRefund": integer(
                                    self.call(handle, "getCommittedManaRefund", self.player)
                                ),
                                "effect": effect(values.get("effect")),
                            }
                        if len(json.dumps(row, ensure_ascii=True, allow_nan=False).encode()) > 2048:
                            raise ValueError("Native diagnostic row exceeds cap")
                        rows.append(row)
                    except BaseException:
                        gap(key + "-row-read-error")
            except BaseException:
                gap(key + "-read-error")
            context[key] = sorted(rows, key=lambda row: (row.get("slot", ""), row["name"], row["typeId"]))
            context[key + "RecordedCount"] = len(rows)
        try:
            context["turnAfter"] = self.call(self.game_map, "getTurn")
            if context.get("turnBefore") != context["turnAfter"]:
                gap("turn-changed-during-reads")
        except BaseException:
            gap("turn-read-error")
        context["sequenceAfter"] = self.readScoutHealingTrace(evidence)
        if context["sequenceAfter"] is None:
            gap("context-trace-unavailable")
        elif context["sequenceAfter"] != context["sequenceBefore"]:
            gap("trace-changed-during-reads")
        context["complete"] = not context["gaps"]
        encoded = json.dumps(context, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        if len(encoded.encode()) > 8192:
            context = {
                "complete": False,
                "gaps": context["gaps"] + ["context-byte-cap"],
                "observedBytes": len(encoded.encode()),
                "counts": {key: context.get(key + "Count") for key in limits},
                "sequenceBefore": context["sequenceBefore"],
                "sequenceAfter": context["sequenceAfter"],
            }
        if not context["complete"]:
            evidence.gap("combat-context-incomplete-" + stage)
        evidence.boundaries[stage]["combatContext"] = context

    def observeScoutHealingBoundary(self, stage, properties, sequence_before=None):
        evidence = getattr(self, "scout_healing_evidence", None)
        if evidence is None or stage not in ScoutHealingBoundaryEvidence.STAGES:
            return
        name = properties.get("name", "")
        if evidence.player_name is None:
            evidence.player_name = name
        if not name or name != evidence.player_name or len(name.encode("utf-8")) > 160:
            evidence.gap("player-identity-mismatch")
        sequence_after = self.readScoutHealingTrace(evidence)
        evidence.inventory(stage, properties, sequence_before, sequence_after)

    def rememberHealingConservation(self, stage, serialized_items=None):
        try:
            if getattr(self, "mcp_profile_class", None) != "Sorcerer":
                return
            state = getattr(self, "healing_conservation", None)
            if not state:
                state = {"ids": [], "events": [], "effects": [], "anchors": {}, "last": None, "gaps": []}
                self.healing_conservation = state

            def gap(reason):
                if reason not in state["gaps"] and len(state["gaps"]) < 8:
                    state["gaps"].append(reason)

            if serialized_items is not None:
                rows = []
                if len(serialized_items) > 128:
                    gap("inventory-cap")
                for item in serialized_items[:128]:
                    values = item.get("properties", item)
                    tags = values.get("tags") or []
                    name, type_id, power = values.get("name"), values.get("typeId"), values.get("power", 0)
                    if "heal" not in tags and "mana" not in tags and type_id != "LesserLifePotion":
                        continue
                    if not isinstance(name, str) or not name or not isinstance(type_id, str):
                        gap("missing-descriptor")
                        continue
                    if len(name) > 160 or len(type_id) > 80 or type(power) not in (int, float):
                        gap("descriptor-cap")
                        continue
                    rows.append([name, type_id, power, int("heal" in tags) | (2 * int("mana" in tags))])
                rows.sort(key=lambda row: row[0])
                current = []
                by_name = {row[0]: index for index, row in enumerate(state["ids"])}
                for row in rows:
                    if row[0] in by_name:
                        index = by_name[row[0]]
                        if state["ids"][index] != row:
                            gap("descriptor-changed")
                    elif len(state["ids"]) < 64:
                        index = len(state["ids"])
                        by_name[row[0]] = index
                        state["ids"].append(row)
                    else:
                        gap("identity-cap")
                        continue
                    if index in current:
                        gap("duplicate-name")
                    else:
                        current.append(index)
                previous = state["last"]
                removed = sorted(set(previous or ()) - set(current))
                added = sorted(set(current) - set(previous or ()))
                state["marketDelta"] = [removed, added] if stage == "market" and previous is not None else None
                if previous is None or removed or added:
                    event = {"s": stage[:64], "r": removed, "a": added}
                    if previous is None:
                        event["baseline"] = True
                    if len(state["events"]) >= 24:
                        state["events"].pop(0)
                        gap("event-cap")
                    state["events"].append(event)
                state["last"] = current
                state["observedRelevantCount"] = len(rows)
            anchors = {
                "ready13": "ready13",
                "ready10": "ready10",
                "before entering the hunt lair": "hunt",
                "after scout": "scout",
                "partial reload": "reload",
                "before owned town portal retreat": "retreatBefore",
                "owned town portal retreat complete": "retreatAfter",
            }
            if stage in anchors and state["last"] is not None:
                state["anchors"].setdefault(anchors[stage], list(state["last"]))
        except BaseException:
            try:
                state = getattr(self, "healing_conservation", None)
                if state is not None and "observation-error" not in state["gaps"]:
                    state["gaps"].append("observation-error")
            except BaseException:
                pass

    def recordHealingConservationEffect(self, kind, rows=None, removed=None, added=None, actor=None):
        try:
            state = getattr(self, "healing_conservation", None)
            if not state:
                return
            by_name = {row[0]: index for index, row in enumerate(state["ids"])}
            effect = {"k": kind}
            if rows is not None:
                effect["i"] = [[by_name.get(row["name"]), row["price"]] for row in rows[:16]]
                if len(rows) > 16 or any(row[0] is None for row in effect["i"]):
                    if "effect-cap-or-unseen-name" not in state["gaps"]:
                        state["gaps"].append("effect-cap-or-unseen-name")
            elif removed is not None:
                effect["r"] = [by_name.get(name) for name in sorted(removed)[:64]]
                effect["a"] = [by_name.get(name) for name in sorted(added)[:64]]
                if len(removed) > 64 or len(added) > 64 or any(index is None for index in effect["r"] + effect["a"]):
                    if "effect-unseen-name" not in state["gaps"]:
                        state["gaps"].append("effect-unseen-name")
                effect["actor"] = actor[:160]
            else:
                effect["delta"] = state.get("marketDelta")
                if effect["delta"] is None and "effect-boundary-unavailable" not in state["gaps"]:
                    state["gaps"].append("effect-boundary-unavailable")
            if len(state["effects"]) >= 16:
                state["effects"].pop(0)
                if "effect-cap" not in state["gaps"]:
                    state["gaps"].append("effect-cap")
            state["effects"].append(effect)
        except BaseException:
            try:
                if state is not None and "effect-error" not in state["gaps"]:
                    state["gaps"].append("effect-error")
            except BaseException:
                pass

    def healingConservationNote(self, initial):
        state = getattr(self, "healing_conservation", None) or {}
        names = [row[0] for row in state.get("ids", ())]
        prefix = os.path.commonprefix(names) if names else ""
        types = sorted({row[1] for row in state.get("ids", ())})
        gaps = list(state.get("gaps", ()))
        if state.get("last") is None:
            gaps.append("observations-unavailable")
        anchors = state.get("anchors", {})
        if not initial and "ready13" not in anchors:
            gaps.append("initial13-unobserved")
        if not initial:
            for name in ("hunt", "reload", "retreatBefore", "retreatAfter"):
                if name not in anchors:
                    gaps.append("missing-" + name)
        if "reload" in anchors and "scout" not in anchors:
            gaps.append("Scout/equipment/reload-boundary-unavailable")
        payload = {
            "v": 1,
            "complete": not gaps,
            "gaps": gaps,
            "prefix": prefix,
            "types": types,
            "ids": [[row[0][len(prefix) :], types.index(row[1]), row[2], row[3]] for row in state.get("ids", ())],
            "anchors": anchors,
            "events": list(state.get("events", ())),
            "effects": list(state.get("effects", ())),
            "last": state.get("last"),
            "observedRelevantCount": state.get("observedRelevantCount"),
        }

        def encode():
            return "HEALING_CONSERVATION " + json.dumps(
                payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False
            )

        def fits(note):
            escaped = note.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            return len(note.encode("utf-8")) + 2 <= 1400 and len(escaped.encode("utf-8")) + 2 <= 1400

        note = encode()
        while not fits(note) and (payload["events"] or payload["effects"]):
            payload["complete"] = False
            if "note-byte-cap" not in payload["gaps"]:
                payload["gaps"].append("note-byte-cap")
            if payload["events"]:
                payload["events"].pop(0)
            else:
                payload["effects"].pop(0)
            note = encode()
        if not fits(note):
            payload = {
                "v": 1,
                "complete": False,
                "gaps": ["note-byte-cap"],
                "identityCount": len(names),
                "anchorCounts": {key: len(value) for key, value in anchors.items()},
                "observedRelevantCount": state.get("observedRelevantCount"),
            }
            note = encode()
        return note

    def addHealingConservationNote(self, error, initial):
        try:
            error.add_note(self.healingConservationNote(initial))
            evidence = getattr(self, "scout_healing_evidence", None)
            if evidence is not None:
                for note in evidence.notes():
                    error.add_note(note)
        except BaseException:
            pass

    def rememberFiniteOriginalHealingStock(self, receipt, quotes, skip):
        row = {key: receipt[key] for key in ("initial", "needed", "gold")}
        for key in ("originalNames", "purchasedNames", "availableOriginalNames"):
            row[key] = [name[:160] for name in receipt[key][:16]]
            row[key + "Count"] = len(receipt[key])
        reserved = getattr(self, "retained_lesser_shop_name", None)
        row["reservedName"] = reserved[:160] if reserved else None
        row["quotes"] = list(quotes) if quotes is not None else None
        row["skip"] = skip
        row["quotedPurchaseAttempt"] = not skip
        self.healing_original_stock_receipts = [*getattr(self, "healing_original_stock_receipts", ())[-3:], row]

    def reportAuthoredHealingReadinessFailure(
        self, initial, target, inventory, fights, conversions, original, candidates
    ):
        owned = [
            {key: item[key][:160] if isinstance(item[key], str) else item[key] for key in ("name", "typeId", "power")}
            for item in inventory["items"].values()
            if (item.get("heal") and item["power"] > 1) or item["typeId"] == "LesserLifePotion"
        ]
        receipt = {
            "initial": initial,
            "target": target,
            "strong": inventory["strong"],
            "brewable": inventory["brewable"],
            "goldAtInventoryRead": getattr(self, "healing_preparation_gold", None),
            "fights": fights,
            "fightBudget": 18,
            "conversions": conversions,
            "conversionLimit": 20,
            "frozenActorCount": len(original),
            "livingCandidateCount": len(candidates),
            "ownedHealing": owned[:128],
            "ownedHealingCount": len(owned),
            "originalStockReceipts": list(getattr(self, "healing_original_stock_receipts", ())),
            "purchasedOriginalNames": [
                name[:160] for name in sorted(getattr(self, "purchased_lesser_shop_names", ()))[:16]
            ],
            "class": getattr(self, "mcp_profile_class", "")[:80],
        }
        # Scalar observations only on failure; the owned inventory is the existing readiness snapshot.
        for method in ("getMana", "getManaMax", "getHp", "getHpMax"):
            try:
                receipt[method] = self.call(self.player, method)
            except Exception as error:
                receipt[method] = {"errorType": type(error).__name__}
        print("MCP hunt healing readiness failure", receipt, flush=True)


class OctobogzDiagnosticTest(unittest.TestCase):

    def scoutCombatContextFixture(self):
        from types import SimpleNamespace

        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.mcp_profile_class = "Sorcerer"
        walker.player, walker.game_map = "player", "map"
        walker.scout_healing_evidence, _items = self.scoutEvidenceFixture(0)
        values = {
            key: 0
            for key in (
                "strength",
                "agility",
                "stamina",
                "intelligence",
                "armor",
                "block",
                "dmgMin",
                "dmgMax",
                "attack",
                "hit",
                "crit",
                "fireResist",
                "frostResist",
                "normalResist",
                "thunderResist",
                "shadowResist",
                "damage",
            )
        }
        values.update(mainStat="intelligence", hit=75, armor=10, dmgMin=21, dmgMax=26, stamina=13)
        descriptors = {
            "stats": {"properties": values},
            "weapon": {
                "properties": {
                    "name": "earnedStaff",
                    "typeId": "Staff",
                    "power": 3,
                    "bonus": {"properties": dict(values)},
                }
            },
            "effect": {
                "properties": {
                    "name": "nativeWard",
                    "typeId": "ArmorOfEndlessWinterEffect",
                    "duration": 3,
                    "timeLeft": 2,
                    "cumulative": False,
                    "bonus": {"properties": dict(values)},
                    "tags": ["buff"],
                }
            },
            "action": {
                "properties": {
                    "name": "nativeFrostBolt",
                    "typeId": "FrostBolt",
                    "manaCost": 20,
                    "selfTarget": False,
                    "effect": None,
                }
            },
        }
        collections = {"getEquipped": {"0": "weapon"}, "getEffects": ["effect"], "getEffectiveInteractions": ["action"]}
        calls = []

        def call(handle, operation, *args):
            calls.append(("call", handle, operation, args))
            if handle == "map" and operation == "getTurn":
                return 2132
            if handle == "player" and operation == "getStats":
                return "stats"
            if handle == "player" and operation in collections:
                return collections[operation]
            if handle == "action" and operation == "getCommittedManaRefund" and args == ("player",):
                return 3
            raise AssertionError(("Non-read or unknown native method", handle, operation, args))

        def engine(operation, handle):
            calls.append(("engine", operation, handle))
            if operation != "jsonify":
                raise AssertionError(("Non-read engine operation", operation))
            return json.dumps(descriptors[handle])

        walker.call, walker.engine = call, engine
        walker.readScoutHealingTrace = lambda evidence: evidence.sequence
        return SimpleNamespace(walker=walker, descriptors=descriptors, collections=collections, calls=calls)

    def testScoutCombatContextAddsBoundedNativeReadsToTheExistingCheckedPayload(self):
        fixture = self.scoutCombatContextFixture()
        evidence = fixture.walker.scout_healing_evidence
        original = json.loads(json.dumps(evidence.boundaries))
        for stage in ("before entering the hunt lair", "after scout"):
            fixture.walker.captureScoutCombatContext(stage)
        payload = ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())
        self.assertTrue(payload["complete"], payload)
        for stage in ("before entering the hunt lair", "after scout"):
            context = payload["boundaries"][stage].pop("combatContext")
            self.assertTrue(context["complete"], context)
            self.assertEqual(75, context["stats"]["hit"])
            self.assertEqual(10, context["stats"]["armor"])
            self.assertEqual("Staff", context["equipped"][0]["typeId"])
            self.assertEqual(2, context["effects"][0]["timeLeft"])
            self.assertTrue(context["effects"][0]["buff"])
            self.assertEqual((20, 3), (context["actions"][0]["manaCost"], context["actions"][0]["committedManaRefund"]))
            self.assertEqual((2132, 2132), (context["turnBefore"], context["turnAfter"]))
            self.assertEqual((100, 100), (context["sequenceBefore"], context["sequenceAfter"]))
        self.assertEqual(original, payload["boundaries"])
        self.assertEqual([], payload["nativeEvents"])
        self.assertEqual(22, len(fixture.calls), "Two boundaries need only the fixed small read set")

    def testScoutCombatContextActualSnapshotRetainsBothCheckedContextsBeforeAnyGearChange(self):
        fixture = self.scoutCombatContextFixture()
        walker = fixture.walker
        old_engine, old_call = walker.engine, walker.call

        def engine(operation, handle):
            if handle == "player" and operation == "jsonify":
                return json.dumps(
                    {
                        "properties": {
                            "name": "actualHero",
                            "hp": 91,
                            "mana": 140,
                            "items": [],
                            "posx": 1,
                            "posy": 2,
                            "posz": 0,
                        }
                    }
                )
            return old_engine(operation, handle)

        def call(handle, operation, *args):
            values = {
                "getLevel": 4,
                "getNumericProperty": 6374,
                "getMana": 140,
                "getGold": 880,
                "getStringProperty": "",
            }
            if handle == "player" and operation in values:
                return values[operation]
            return old_call(handle, operation, *args)

        walker.engine, walker.call = engine, call
        walker.coords = lambda: (1, 2, 0)
        walker.rememberHealingConservation = lambda *args: None
        walker.captureEarlyNativeTrace = lambda *args: None
        walker.reportMcpProfile = lambda *args: None
        with patch("builtins.print"):
            for stage in ("before entering the hunt lair", "after scout"):
                result = walker.snapshot(stage)
                self.assertEqual((91, 140, 880), (result["hp"], result["mana"], result["gold"]))
                boundary = walker.scout_healing_evidence.boundaries[stage]
                self.assertIn("combatContext", boundary, "The real snapshot must retain the missing combat context")
                self.assertTrue(boundary["combatContext"]["complete"], boundary)
        notes = walker.scout_healing_evidence.notes()
        payload = ScoutHealingBoundaryEvidence.decodeNotes(notes)
        self.assertTrue(payload["complete"], payload)
        self.assertEqual(
            "Staff", payload["boundaries"]["before entering the hunt lair"]["combatContext"]["equipped"][0]["typeId"]
        )

    def testScoutCombatContextAndOriginalInventoryShareTheSamePayloadCapAndChecksum(self):
        fixture = self.scoutCombatContextFixture()
        evidence, _items = self.scoutEvidenceFixture(52)
        fixture.walker.scout_healing_evidence = evidence
        for stage in ("before entering the hunt lair", "after scout"):
            fixture.walker.captureScoutCombatContext(stage)
        payload = ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())
        self.assertTrue(payload["complete"], payload)
        for stage in ScoutHealingBoundaryEvidence.STAGES:
            self.assertEqual(52, payload["boundaries"][stage]["recordedCount"])
        self.assertLessEqual(len(json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode()), 65536)
        evidence.events = [{"diagnostic-size-control": "x" * 62000}]
        capped = ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())
        self.assertFalse(capped["complete"])
        self.assertIn("payload-cap", capped["gaps"])
        self.assertIn("boundaryCounts", capped)
        self.assertNotIn("nativeEvents", capped)
        self.assertLessEqual(len(json.dumps(capped).encode()), 65536)

    def testScoutCombatContextGetterContractMatchesExistingNativeBindingsAndDispatcher(self):
        import ast
        import re

        root = Path(__file__).resolve().parents[1]
        source = (root / "mcp.py").read_text(encoding="utf-8")
        allowlist = next(
            ast.literal_eval(node.value)
            for node in ast.parse(source).body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "MCP_ALLOWED_HANDLE_METHODS" for target in node.targets
            )
        )
        self.assertTrue({"getStats", "getEquipped", "getEffects", "getEffectiveInteractions"} <= allowlist["CCreature"])
        self.assertIn("getTurn", allowlist["CMap"])
        self.assertIn("getCommittedManaRefund", allowlist["CInteraction"])
        admission = next(
            node
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.FunctionDef) and node.name == "_allowed_handle_methods_for"
        )
        admission.decorator_list = []
        namespace = {"MCP_ALLOWED_HANDLE_METHODS": allowlist, "Any": object}
        exec(
            compile(
                ast.fix_missing_locations(ast.Module(body=[admission], type_ignores=[])),
                "<actual-mcp-admission>",
                "exec",
            ),
            namespace,
        )
        creature = type("CCreature", (), {})
        player = type("CPlayer", (creature,), {})
        interaction = type("CInteraction", (), {})
        derived_action = type("FrostBolt", (interaction,), {})
        admitted = namespace["_allowed_handle_methods_for"]
        self.assertTrue({"getStats", "getEquipped", "getEffects", "getEffectiveInteractions"} <= admitted(player()))
        self.assertIn("getCommittedManaRefund", admitted(derived_action()))
        self.assertNotIn("getManaCost", admitted(derived_action()))
        self.assertNotIn("performAction", admitted(derived_action()))
        bindings = (root / "src/core/bindings/CModuleCreatures.cpp").read_text(encoding="utf-8")
        for getter in ("getStats", "getEquipped", "getEffects", "getEffectiveInteractions"):
            self.assertRegex(bindings, re.escape('.def("' + getter + '", &CCreature::' + getter))
        action_binding = (root / "src/core/bindings/CModuleGameplay.cpp").read_text(encoding="utf-8")
        self.assertIn(
            '.def("getCommittedManaRefund", &CInteraction::getCommittedManaRefund, py::arg("caster")', action_binding
        )

    def testScoutCombatContextCountCapsBoundActualDescriptorReadsAndAreExplicitlyIncomplete(self):
        fixture = self.scoutCombatContextFixture()
        fixture.collections["getEquipped"] = {str(index): "weapon" for index in range(9)}
        fixture.collections["getEffects"] = ["effect"] * 13
        fixture.collections["getEffectiveInteractions"] = ["action"] * 17
        fixture.walker.captureScoutCombatContext("after scout")
        context = fixture.walker.scout_healing_evidence.boundaries["after scout"]["combatContext"]
        self.assertFalse(context["complete"])
        self.assertTrue({"equipped-count-cap", "effects-count-cap", "actions-count-cap"} <= set(context["gaps"]))
        descriptor_reads = [call for call in fixture.calls if call[0] == "engine"]
        self.assertEqual(1 + 8 + 12 + 16, len(descriptor_reads))
        self.assertLessEqual(len(json.dumps(context).encode()), 8192)
        self.assertFalse(
            ScoutHealingBoundaryEvidence.decodeNotes(fixture.walker.scout_healing_evidence.notes())["complete"]
        )

    def testScoutCombatContextDescriptorBytesAndObservationErrorsNeverEscapeOrRetainPayloads(self):
        for cause in ("oversize", "getter-error", "wrong-stats", "bad-refund", "trace-changed"):
            with self.subTest(cause=cause):
                fixture = self.scoutCombatContextFixture()
                if cause == "oversize":
                    fixture.descriptors["stats"]["private"] = "UNRETAINED" * 1000
                elif cause == "getter-error":
                    fixture.collections["getEffects"] = None
                elif cause == "wrong-stats":
                    fixture.descriptors["stats"]["properties"]["hit"] = 75.0
                elif cause == "trace-changed":
                    fixture.walker.readScoutHealingTrace = lambda evidence: evidence.sequence + 1
                else:
                    old_call = fixture.walker.call

                    def read(handle, operation, *args):
                        return 3.0 if operation == "getCommittedManaRefund" else old_call(handle, operation, *args)

                    fixture.walker.call = read
                fixture.walker.captureScoutCombatContext("after scout")
                context = fixture.walker.scout_healing_evidence.boundaries["after scout"]["combatContext"]
                self.assertFalse(context["complete"])
                self.assertLessEqual(len(json.dumps(context).encode()), 8192)
                self.assertNotIn("UNRETAINED", json.dumps(context))
                primary = AssertionError("Finite living authored Pritz exhausted before healing readiness")
                try:
                    try:
                        raise primary
                    finally:
                        fixture.walker.captureScoutCombatContext("after scout")
                except AssertionError as caught:
                    self.assertIs(primary, caught)

    def testScoutCombatContextUnrelatedStagesOrClassesPerformNoAdditionalReads(self):
        fixture = self.scoutCombatContextFixture()
        for stage in ("partial reload", "readiness inventory", "not a Scout boundary"):
            fixture.walker.captureScoutCombatContext(stage)
        fixture.walker.mcp_profile_class = "Warrior"
        fixture.walker.captureScoutCombatContext("before entering the hunt lair")
        self.assertEqual([], fixture.calls)
        self.assertFalse(
            any("combatContext" in row for row in fixture.walker.scout_healing_evidence.boundaries.values())
        )

    def testScoutCombatContextSnapshotReadsStayAfterTheOriginalInventoryBoundary(self):
        import ast

        source = Path(__file__).read_text()
        owner = next(
            node
            for node in ast.parse(source).body
            if isinstance(node, ast.ClassDef) and node.name == "OctobogzMcpWalkthroughTest"
        )
        methods = {node.name: node for node in owner.body if isinstance(node, ast.FunctionDef)}
        snapshot = ast.get_source_segment(source, methods["snapshot"])
        self.assertLess(
            snapshot.index("self.observeScoutHealingBoundary"), snapshot.index("self.captureScoutCombatContext")
        )
        self.assertLess(snapshot.index("self.captureScoutCombatContext"), snapshot.index('print("MCP hunt journey"'))
        helper = ast.get_source_segment(source, methods["captureScoutCombatContext"])
        self.assertIn('evidence.gap("combat-context-incomplete-" + stage)', helper)
        for operation in ("moveTo", "useItem", "useAction", "equipItem", "setFightController", "addItem"):
            self.assertNotIn('"' + operation + '"', helper)
        self.assertIn(
            "target = 13 if initial else 10", ast.get_source_segment(source, methods["ensureAuthoredHealingReadiness"])
        )

    def scoutEvidenceFixture(self, count=52):
        evidence = ScoutHealingBoundaryEvidence(100, "actualHero")
        evidence.alignBaseline(100)
        items = [
            {"properties": {"name": "fixture-100-" + str(index), "typeId": "LifePotion", "power": 2, "tags": ["heal"]}}
            for index in range(count)
        ]
        for stage in ScoutHealingBoundaryEvidence.STAGES:
            evidence.inventory(
                stage,
                {"name": "actualHero", "hp": 91, "mana": 140, "items": items},
                evidence.sequence,
                evidence.sequence,
            )
        return evidence, items

    def testScoutBoundaryRealRouteSnapshotsAfterScoutBeforeEquipmentAndRetainsReadiness(self):
        import ast

        source = Path(__file__).read_text()
        owner = next(
            node
            for node in ast.parse(source).body
            if isinstance(node, ast.ClassDef) and node.name == "OctobogzMcpWalkthroughTest"
        )
        methods = {node.name: node for node in owner.body if isinstance(node, ast.FunctionDef)}
        body = ast.get_source_segment(source, methods["enterHunt"])
        self.assertEqual(1, body.count('self.snapshot("after scout")'))
        self.assertLess(
            body.index('self.assertEqual("brood", self.state()["stage"])'), body.index('self.snapshot("after scout")')
        )
        self.assertLess(body.index('self.snapshot("after scout")'), body.index("self.equipEarnedBroodWeapon()"))
        readiness = ast.get_source_segment(source, methods["ensureAuthoredHealingReadiness"])
        self.assertIn("target = 13 if initial else 10", readiness)
        self.assertIn("fights, 18", readiness)
        self.assertIn("conversions, 20", readiness)
        self.assertIn(
            "self.scout_healing_evidence = None", ast.get_source_segment(source, methods["startFreshHuntGame"])
        )

    def testScoutBoundarySplitsExactFiftyTwoIdentitiesWithoutDroppingThemForNoteSize(self):
        evidence, items = self.scoutEvidenceFixture()
        notes = evidence.notes()
        self.assertGreater(len(notes), 1)
        for note in notes:
            escaped = note.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            self.assertLessEqual(max(len(note.encode()), len(escaped.encode())) + 2, 1400)
        payload = ScoutHealingBoundaryEvidence.decodeNotes(notes)
        self.assertTrue(payload["complete"], payload)
        self.assertEqual([], payload["gaps"])
        for boundary in payload["boundaries"].values():
            self.assertEqual((52, 52), (boundary["itemCount"], boundary["recordedCount"]))
            self.assertEqual({row["properties"]["name"] for row in items}, {row["name"] for row in boundary["items"]})

    def testScoutBoundaryPartsRejectOmissionDuplicateAndAlteredPayload(self):
        evidence, _ = self.scoutEvidenceFixture()
        notes = evidence.notes()
        changed = json.loads(notes[0].removeprefix("SCOUT_HEALING_PART "))
        changed["data"] = changed["data"].replace("Scout-start", "Scout-stort")
        forged = "SCOUT_HEALING_PART " + json.dumps(changed)
        for rows in (notes[:-1], notes + [notes[0]], [forged, *notes[1:]]):
            with self.assertRaises(ValueError):
                ScoutHealingBoundaryEvidence.decodeNotes(rows)

    def testScoutBoundaryNativeUseRetainsHpAndConsumptionAndOnlyMarksActualOverflow(self):
        evidence, _ = self.scoutEvidenceFixture(count=1)

        def event(seq):
            return {
                "seq": seq,
                "event": "item_used",
                "actor": {"name": "actualHero", "isPlayer": True},
                "item": {"name": "fixture-100-0", "typeId": "LifePotion"},
                "itemNameLength": 13,
                "hpBefore": 41,
                "hpAfter": 77,
                "hpMaxBefore": 91,
                "hpMaxAfter": 91,
                "ownedBefore": True,
                "ownedAfter": False,
                "onlyUsedItemRemoved": True,
                "removedCount": 1,
                "addedCount": 0,
            }

        row = event(101)
        row["itemNameLength"] = len(row["item"]["name"])
        events = [{**row, "seq": seq} for seq in range(101, 229)]
        evidence.native(events)
        self.assertEqual(128, len(evidence.events))
        payload = ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())
        # This deliberately large bounded batch can exceed the payload cap, never silently the event cap.
        self.assertTrue(payload["complete"], payload["gaps"])
        self.assertNotIn("native-event-cap", payload["gaps"])
        self.assertEqual(
            (41, 77, True),
            (evidence.events[0]["hpBefore"], evidence.events[0]["hpAfter"], evidence.events[0]["onlyUsedItemRemoved"]),
        )
        evidence.native([{**row, "seq": 229}])
        self.assertEqual(128, len(evidence.events))
        self.assertIn("native-event-cap", ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())["gaps"])

    def testScoutBoundaryInventoryAndPayloadOverflowRemainExplicitlyPartial(self):
        evidence, _ = self.scoutEvidenceFixture(count=129)
        payload = ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())
        self.assertFalse(payload["complete"])
        self.assertIn("inventory-cap", payload["gaps"])
        evidence, _ = self.scoutEvidenceFixture(count=1)
        items = [
            {"properties": {"name": "n" * 150 + str(index), "typeId": "t" * 80, "tags": ["heal"], "power": 2}}
            for index in range(128)
        ]
        for stage in ScoutHealingBoundaryEvidence.STAGES:
            evidence.inventory(stage, {"items": items}, evidence.sequence, evidence.sequence)
        payload = ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())
        self.assertFalse(payload["complete"])
        self.assertIn("payload-cap", payload["gaps"])

    def testScoutBoundaryObservationReadsOnlyCachedInventoryAndExistingLocalTrace(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from tests import gameplay_branch_driver

        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.mcp_profile_class = "Sorcerer"
        walker._native_combat_validator = SimpleNamespace(
            _combat_trace_seq=10, trace_path=Path("existing-native-trace")
        )
        walker.call = Mock(side_effect=AssertionError("Diagnostics cannot query or mutate engine"))
        walker.engine = walker.call
        props = {"name": "actualHero", "hp": 91, "mana": 140, "items": []}
        with patch.object(gameplay_branch_driver, "readNewNativeTrace", return_value=[]) as read:
            before = walker.beginScoutHealingBoundary("before entering the hunt lair")
            walker.observeScoutHealingBoundary("before entering the hunt lair", props, before)
        self.assertEqual(10, before)
        self.assertEqual(2, read.call_count)
        records = [
            {
                "seq": 11,
                "event": "inventory_removed",
                "owner": {"name": "actualHero", "isPlayer": True},
                "item": {"name": "used"},
            },
            {
                "seq": 12,
                "event": "item_used",
                "actor": {"name": "actualHero", "isPlayer": True},
                "item": {"name": "used"},
                "itemNameLength": 4,
                "hpBefore": 41,
                "hpAfter": 77,
            },
        ]
        with patch.object(gameplay_branch_driver, "readNewNativeTrace", side_effect=[records, []]):
            before = walker.beginScoutHealingBoundary("after scout")
            walker.observeScoutHealingBoundary("after scout", props, before)
        self.assertEqual(records, walker.scout_healing_evidence.events)
        self.assertEqual(
            (12, 12),
            (
                walker.scout_healing_evidence.boundaries["after scout"]["sequenceBefore"],
                walker.scout_healing_evidence.boundaries["after scout"]["sequenceAfter"],
            ),
        )
        walker.call.assert_not_called()
        walker.scout_healing_evidence.native([{"seq": 14, "event": "unrelated"}])
        self.assertIn("trace-sequence-gap", walker.scout_healing_evidence.gaps)

    def testScoutBoundaryStaleValidatorDiscardsOldUseAndBracketsSerializedReload(self):
        from types import SimpleNamespace
        from tests import gameplay_branch_driver

        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.mcp_profile_class = "Sorcerer"
        walker._native_combat_validator = SimpleNamespace(_combat_trace_seq=10, trace_path=Path("trace"))
        props = {
            "name": "actualHero",
            "hp": 91,
            "mana": 140,
            "items": [{"properties": {"name": "remaining", "typeId": "LifePotion", "power": 2}}],
        }

        def used(seq, name):
            return {
                "seq": seq,
                "event": "item_used",
                "actor": {"name": "actualHero", "isPlayer": True},
                "item": {"name": name, "typeId": "LifePotion"},
                "itemNameLength": len(name.encode()),
                "hpBefore": 41,
                "hpAfter": 77,
                "ownedBefore": True,
                "ownedAfter": False,
                "onlyUsedItemRemoved": True,
            }

        old = [used(11, "before-baseline"), {"seq": 12, "event": "unrelated"}]
        during = used(13, "during-baseline-serialization")
        after = used(14, "after-baseline")
        batches = [old, [during], [after], [], [{"seq": 15, "event": "unrelated"}], [], [], []]
        with patch.object(gameplay_branch_driver, "readNewNativeTrace", side_effect=batches) as read:
            token = walker.beginScoutHealingBoundary("before entering the hunt lair")
            walker.observeScoutHealingBoundary("before entering the hunt lair", props, token)
            token = walker.beginScoutHealingBoundary("after scout")
            walker.observeScoutHealingBoundary("after scout", props, token)
            restored = json.loads(json.dumps(props))
            token = walker.beginScoutHealingBoundary("partial reload")
            walker.observeScoutHealingBoundary("partial reload", restored, token)
            token = walker.beginScoutHealingBoundary("readiness inventory")
            walker.observeScoutHealingBoundary("readiness inventory", restored, token)
        evidence = walker.scout_healing_evidence
        payload = ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())
        self.assertTrue(payload["complete"], payload)
        self.assertEqual(
            (10, 12, 2, 15),
            (
                payload["validatorSeqBeforeAlignment"],
                payload["startSeq"],
                payload["discardedBeforeBaseline"],
                payload["lastSeq"],
            ),
        )
        self.assertEqual([13, 14], [row["seq"] for row in payload["nativeEvents"]])
        self.assertEqual([10, 12, 13, 14, 14, 15, 15, 15], [row.args[2] for row in read.call_args_list])
        for stage, expected in (
            ("before entering the hunt lair", (12, 13)),
            ("after scout", (14, 14)),
            ("partial reload", (15, 15)),
            ("readiness inventory", (15, 15)),
        ):
            boundary = payload["boundaries"][stage]
            self.assertEqual(expected, (boundary["sequenceBefore"], boundary["sequenceAfter"]))
            self.assertEqual(["remaining"], [row["name"] for row in boundary["items"]])
        self.assertIn("no finer event order is inferred", payload["boundaryOrdering"])

    def testScoutBoundaryBaselineContinuityFailureCannotBecomeComplete(self):
        from types import SimpleNamespace
        from tests import gameplay_branch_driver

        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.mcp_profile_class = "Sorcerer"
        walker._native_combat_validator = SimpleNamespace(_combat_trace_seq=10, trace_path=Path("trace"))
        with patch.object(gameplay_branch_driver, "readNewNativeTrace", side_effect=AssertionError("lost 11")) as read:
            for stage in ScoutHealingBoundaryEvidence.STAGES:
                token = walker.beginScoutHealingBoundary(stage)
                walker.observeScoutHealingBoundary(stage, {"name": "actualHero", "items": []}, token)
            # The baseline must actually initialize regardless of set iteration order.
            token = walker.beginScoutHealingBoundary("before entering the hunt lair")
            walker.observeScoutHealingBoundary("before entering the hunt lair", {"name": "actualHero"}, token)
        evidence = walker.scout_healing_evidence
        evidence.native([{"seq": 11, "event": "unrelated"}])
        payload = ScoutHealingBoundaryEvidence.decodeNotes(evidence.notes())
        self.assertFalse(payload["complete"])
        self.assertFalse(payload["baselineAligned"])
        self.assertIn("baseline-trace-read-error", payload["gaps"])
        self.assertIn("baseline-unaligned", payload["gaps"])
        self.assertIn("boundary-sequence-unavailable", payload["gaps"])
        self.assertEqual([], payload["nativeEvents"])
        self.assertEqual(1, read.call_count)

    def testScoutBoundaryFreshCursorPrecedesSerializationAndPostCursorImmediatelyFollows(self):
        import ast

        source = Path(__file__).read_text()
        owner = next(
            n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "OctobogzMcpWalkthroughTest"
        )
        methods = {n.name: n for n in owner.body if isinstance(n, ast.FunctionDef)}
        for method in ("snapshot", "healingPreparationInventory"):
            body = ast.get_source_segment(source, methods[method])
            self.assertLess(body.index("self.beginScoutHealingBoundary("), body.index('self.engine("jsonify"'))
            self.assertLess(body.index('self.engine("jsonify"'), body.index("self.observeScoutHealingBoundary("))
            self.assertLess(
                body.index("self.observeScoutHealingBoundary("), body.index("self.rememberHealingConservation(")
            )
        for method in ("readScoutHealingTrace", "beginScoutHealingBoundary", "observeScoutHealingBoundary"):
            body = ast.get_source_segment(source, methods[method])
            self.assertNotIn("self.call(", body)
            self.assertNotIn("self.engine(", body)

    def testScoutBoundarySupplementaryPartsSurviveTheActualLegacyNoteByteCap(self):
        evidence, _ = self.scoutEvidenceFixture()
        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.scout_healing_evidence = evidence
        rows = evidence.boundaries["after scout"]["items"]
        indices = list(range(len(rows)))
        walker.healing_conservation = {
            "ids": [[row["name"], row["typeId"], row["power"], 1] for row in rows],
            "events": [],
            "effects": [],
            "last": indices,
            "gaps": [],
            "observedRelevantCount": 52,
            "anchors": {
                key: indices for key in ("ready13", "hunt", "scout", "reload", "retreatBefore", "retreatAfter")
            },
        }
        primary = AssertionError("same actual finite readiness assertion")
        walker.addHealingConservationNote(primary, False)
        legacy = json.loads(primary.__notes__[0].removeprefix("HEALING_CONSERVATION "))
        self.assertFalse(legacy["complete"])
        self.assertIn("note-byte-cap", legacy["gaps"])
        self.assertNotIn("ids", legacy)
        payload = ScoutHealingBoundaryEvidence.decodeNotes(
            [note for note in primary.__notes__ if note.startswith("SCOUT_HEALING_PART ")]
        )
        self.assertTrue(payload["complete"])
        self.assertEqual(52, payload["boundaries"]["after scout"]["recordedCount"])
        self.assertEqual(("same actual finite readiness assertion",), primary.args)

    def testScoutBoundaryFailureNotesCannotReplaceOriginalReadinessException(self):
        from unittest.mock import Mock

        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.scout_healing_evidence, _ = self.scoutEvidenceFixture()
        walker.healingConservationNote = Mock(return_value="HEALING_CONSERVATION legacy partial note")
        primary = AssertionError("unchanged readiness10 failure")
        walker.addHealingConservationNote(primary, False)
        self.assertEqual(("unchanged readiness10 failure",), primary.args)
        parts = [note for note in primary.__notes__ if note.startswith("SCOUT_HEALING_PART ")]
        self.assertTrue(ScoutHealingBoundaryEvidence.decodeNotes(parts)["complete"])
        with patch.object(
            walker.scout_healing_evidence, "notes", side_effect=RuntimeError("diagnostic emission failed")
        ):
            walker.addHealingConservationNote(primary, False)
        self.assertEqual(("unchanged readiness10 failure",), primary.args)

    def healingConservationData(self, walker, initial=False):
        method = getattr(walker, "healingConservationNote", None)
        self.assertTrue(callable(method), "Readiness must retain pure cached conservation data at failure")
        note = method(initial)
        self.assertTrue(note.startswith("HEALING_CONSERVATION "))
        return json.loads(note.removeprefix("HEALING_CONSERVATION "))

    def healingConservationNames(self, data, indices):
        return [data["prefix"] + data["ids"][index][0] for index in indices]

    def testHealingConservationKeepsInitialThirteenAndActualFailureIdentityWithoutQueries(self):
        from unittest.mock import Mock

        walker, state, items, *_ = self.authoredReadinessFixture(strong=13, foes=0)
        walker.mcp_profile_class = "Sorcerer"
        walker.engine = Mock(wraps=walker.engine)
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness()
        initial_names = set(items)
        for name in sorted(items)[:4]:
            del items[name]
        failures = []
        original_assert = walker.assertTrue

        def assert_true(value, message=None):
            try:
                original_assert(value, message)
            except AssertionError as error:
                failures.append((error, error.args))
                raise

        walker.assertTrue = assert_true
        with patch("builtins.print"), self.assertRaises(AssertionError) as raised:
            walker.ensureAuthoredHealingReadiness(initial=False)
        self.assertIs(raised.exception, failures[-1][0])
        self.assertIs(raised.exception.args, failures[-1][1])
        notes = getattr(raised.exception, "__notes__", [])
        self.assertEqual(1, len(notes), "The same primary assertion needs a bounded cached end note")
        data = self.healingConservationData(walker)
        self.assertIn("ready13", data["anchors"])
        self.assertEqual(initial_names, set(self.healingConservationNames(data, data["anchors"]["ready13"])))
        self.assertEqual(set(items), set(self.healingConservationNames(data, data["last"])))
        self.assertEqual(4, len(data["events"][-1]["r"]))
        self.assertNotIn("consumed", notes[0])
        self.assertEqual(3, walker.engine.call_count, "Observe the original one plus two serialized inventories only")
        self.assertEqual(0, state["fights"])
        walker.walkTo.assert_not_called()

    def testHealingConservationUsesRealSnapshotRowsAcrossScoutReloadAndOwnedRetreat(self):
        from unittest.mock import Mock

        walker, _, items, *_ = self.authoredReadinessFixture(strong=13, foes=0)
        walker.mcp_profile_class = "Sorcerer"
        calls = []

        def engine(method, player):
            calls.append(("engine", method))
            self.assertEqual(("jsonify", walker.player), (method, player))
            return json.dumps(
                {
                    "properties": {
                        "items": [{"properties": row, "__handle__": walker.player} for row in items.values()],
                        "posx": 57,
                        "posy": 115,
                        "posz": 0,
                        "hp": 91,
                    }
                }
            )

        def call(handle, method, *args):
            calls.append(("call", method))
            return {
                "getObjects": [],
                "getGold": 1600,
                "getLevel": 4,
                "getNumericProperty": 6250,
                "getMana": 140,
                "getTurn": 300,
                "getStringProperty": "",
            }[method]

        walker.call, walker.engine = call, engine
        walker.captureEarlyNativeTrace, walker.reportMcpProfile = Mock(), Mock()
        walker.captureScoutCombatContext = Mock()
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness()
            walker.snapshot("before entering the hunt lair")
            del items["earnedStrong0"]
            walker.snapshot("after scout")
            walker.player = "new-native-handle-after-reload"
            walker.snapshot("partial reload")
            walker.snapshot("before owned town portal retreat")
            del items["earnedStrong1"]
            walker.snapshot("owned town portal retreat complete")
        data = self.healingConservationData(walker)
        anchors = data["anchors"]
        self.assertEqual(anchors["scout"], anchors["reload"], "New native handles cannot invent item loss")
        self.assertEqual(13, len(anchors["hunt"]))
        self.assertEqual(11, len(anchors["retreatAfter"]))
        self.assertTrue(data["complete"])
        self.assertEqual(6, sum(row[0] == "engine" for row in calls))
        self.assertEqual(1, calls.count(("call", "getObjects")))
        self.assertEqual(32, sum(row[0] == "call" for row in calls))
        before_note = list(calls)
        self.healingConservationData(walker)
        self.assertEqual(before_note, calls, "Rendering the trail cannot query a game")

    def testHealingConservationQualifiesMissingScoutBoundaryAndEqualCountReplacement(self):
        walker, _, items, *_ = self.authoredReadinessFixture(strong=13, foes=0)
        walker.mcp_profile_class = "Sorcerer"
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness()
            old = items.pop("earnedStrong0")
            items["differentEarnedItem"] = {**old, "name": "differentEarnedItem"}
            walker.healingPreparationInventory()
        remember = getattr(walker, "rememberHealingConservation", None)
        self.assertTrue(callable(remember))
        remember("partial reload")
        data = self.healingConservationData(walker)
        self.assertFalse(data["complete"])
        self.assertIn("Scout/equipment/reload-boundary-unavailable", data["gaps"])
        last = data["events"][-1]
        self.assertEqual(["earnedStrong0"], self.healingConservationNames(data, last["r"]))
        self.assertEqual(["differentEarnedItem"], self.healingConservationNames(data, last["a"]))
        self.assertEqual(13, len(data["last"]))

    def testHealingConservationRecordsVerifiedCraftAndSaleWithoutCallingUnknownLossConsumption(self):
        walker, owned, _, state, transactions = self.healingIngredientConservationFixture(
            lesser_count=2, remaining_originals=()
        )
        walker.mcp_profile_class = "Sorcerer"
        with patch("builtins.print"):
            walker.prepareHealingStockAtAuthoredMarket()
        data = self.healingConservationData(walker, initial=True)
        kinds = [row["k"] for row in data["effects"]]
        self.assertIn("basic craft verified", kinds)
        self.assertIn("weak sold", kinds)
        craft = next(row for row in data["effects"] if row["k"] == "basic craft verified")
        self.assertEqual(
            {"earnedLesser0", "earnedLesser1"}, set(self.healingConservationNames(data, craft["delta"][0]))
        )
        self.assertEqual(["craftedLife1"], self.healingConservationNames(data, craft["delta"][1]))
        sold = next(row for row in data["effects"] if row["k"] == "weak sold" and row["i"])
        self.assertEqual(["earnedBeer"], self.healingConservationNames(data, [row[0] for row in sold["i"]]))
        self.assertEqual(1, state["crafted"])
        self.assertEqual(2, len(transactions))
        owned[:] = [row for row in owned if row["__handle__"] != "retainedStrong"]
        walker.healingPreparationInventory()
        data = self.healingConservationData(walker, initial=True)
        self.assertEqual(["retainedStrong"], self.healingConservationNames(data, data["events"][-1]["r"]))
        self.assertNotIn("consumed", walker.healingConservationNote(True))

    def testHealingConservationBoundedNoteIsAsciiExplicitAboutDroppedDataAndDescriptorChanges(self):
        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.mcp_profile_class = "Sorcerer"
        remember = getattr(walker, "rememberHealingConservation", None)
        self.assertTrue(callable(remember))
        for index in range(40):
            remember(
                "ordinary observed interval",
                [
                    {
                        "properties": {
                            "name": f"native-{index}-"
                            + "%ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â§ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¦ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢\ud800\r\n::error"
                            * 4,
                            "typeId": "LifePotion",
                            "power": 2,
                            "tags": ["heal"],
                        }
                    }
                ],
            )
        remember("ready13")
        for index in range(100):
            remember(
                "overflow interval",
                [{"properties": {"name": f"overflow{index}", "typeId": "LifePotion", "power": 2, "tags": ["heal"]}}],
            )
        note = walker.healingConservationNote(False)
        self.assertTrue(note.isascii())
        self.assertLessEqual(len(note.encode("utf-8")) + 2, 1400)
        self.assertLessEqual(len(note.replace("%", "%25").encode("utf-8")) + 2, 1400)
        data = self.healingConservationData(walker)
        self.assertFalse(data["complete"])
        self.assertTrue(data["gaps"])
        self.assertNotIn("\r", note)
        self.assertNotIn("\n", note)
        clean = OctobogzMcpWalkthroughTest("runTest")
        clean.mcp_profile_class = "Sorcerer"
        clean.rememberHealingConservation(
            "first", [{"name": "same", "typeId": "LifePotion", "power": 2, "tags": ["heal"]}]
        )
        clean.rememberHealingConservation(
            "next", [{"name": "same", "typeId": "ManaPotion", "power": 2, "tags": ["mana"]}]
        )
        self.assertIn("descriptor-changed", self.healingConservationData(clean, initial=True)["gaps"])

    def testHealingConservationReportAndNoteFailuresCannotReplaceThePrimaryAssertion(self):
        from unittest.mock import Mock

        for broken in ("report", "note", "note-builder"):
            for error_type in (OSError, KeyboardInterrupt):
                with self.subTest(broken=broken, error_type=error_type.__name__):
                    walker, *_ = self.authoredReadinessFixture(strong=9, foes=0)
                    walker.mcp_profile_class = "Sorcerer"
                    primary = AssertionError("same native readiness failure")
                    original_assert = walker.assertTrue

                    def assert_true(value, message=None):
                        if (
                            isinstance(message, tuple)
                            and message[0] == "Finite living authored Pritz exhausted before healing readiness"
                        ):
                            raise primary
                        return original_assert(value, message)

                    walker.assertTrue = assert_true
                    target = {
                        "report": "reportAuthoredHealingReadinessFailure",
                        "note": "addHealingConservationNote",
                        "note-builder": "healingConservationNote",
                    }[broken]
                    setattr(walker, target, Mock(side_effect=error_type("report unavailable")))
                    caught = None
                    with patch("builtins.print"):
                        try:
                            walker.ensureAuthoredHealingReadiness(initial=False)
                        except BaseException as error:
                            caught = error
                    self.assertIs(primary, caught)
                    self.assertEqual(("same native readiness failure",), caught.args)

    def testHealingConservationPritzEffectsRemainObservedIntervalsAndDoNotAddRpcCalls(self):
        from unittest.mock import Mock

        walker, state, _, *_ = self.authoredReadinessFixture(strong=9, foes=1)
        walker.mcp_profile_class = "Sorcerer"
        walker.engine = Mock(wraps=walker.engine)
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness(initial=False)
        data = self.healingConservationData(walker)
        effect_row = next((row for row in data["effects"] if row["k"] == "Pritz observed"), None)
        self.assertIsNotNone(effect_row)
        self.assertEqual("existingPritz0", effect_row["actor"])
        self.assertEqual([], effect_row["r"])
        self.assertEqual(["actualLoot1-0"], self.healingConservationNames(data, effect_row["a"]))
        self.assertEqual(1, state["fights"])
        self.assertEqual(4, walker.engine.call_count)
        self.assertNotIn("consumed", walker.healingConservationNote(False))

    def testHealingConservationRetainsVerifiedFundingNamesUsingExistingMarketObservations(self):
        from tests.test_octobogz_hunt import OctobogzHuntTest
        from unittest.mock import Mock

        walker, handles, inventory, stock, sold, gold = OctobogzHuntTest("runTest").authoredMarketFixture()
        walker.mcp_profile_class = "Sorcerer"
        original_engine = walker.engine

        def serialized_engine(method, player):
            data = json.loads(original_engine(method, player))
            data["properties"]["items"] = []
            for handle in inventory:
                row = walker.fixture_metadata[handle["__handle__"]]
                data["properties"]["items"].append(
                    {"properties": {**row, "tags": [tag for tag in ("heal", "mana") if row[tag]]}}
                )
            return json.dumps(data)

        walker.engine = Mock(side_effect=serialized_engine)
        market = walker.call(walker.object("market1"), "getObjectProperty", "market")
        projection = json.dumps({"SpicedBeer": {"class": "ManaPotion", "properties": {"singleUse": True}}})
        with patch("pathlib.Path.read_text", return_value=projection), patch("builtins.print"):
            self.assertEqual(1, walker.fundBasicIngredientsWithOwnedMana(market, 300))
        data = self.healingConservationData(walker, initial=True)
        row = next((row for row in data["effects"] if row["k"] == "mana sold"), None)
        self.assertIsNotNone(row)
        self.assertEqual(["manaBeer"], self.healingConservationNames(data, [item[0] for item in row["i"]]))
        self.assertEqual([[row["i"][0][0], 320]], row["i"])
        self.assertEqual([handles["mana"]], sold)
        self.assertEqual([handles["mana"]], stock)
        self.assertEqual(520, gold[0])
        self.assertEqual(2, walker.engine.call_count, "Only the existing transaction snapshots serialize inventory")

    def testHealingConservationFreshClassResetUsesTheOriginalNativeCallSequence(self):
        import sys
        import types
        from unittest.mock import Mock

        driver = types.ModuleType("tests.gameplay_branch_driver")
        driver.GameplayBranchDriver = types.SimpleNamespace(assertNativeCombatOutcomes=Mock())
        rewards = types.ModuleType("tests.gameplay_branch_rewards")
        rewards.resetMainQuestRewardSession = Mock()
        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.healing_conservation = {"stale": "previous class data"}
        walker._native_combat_validator = object()
        walker.engine = Mock(return_value="fresh game")
        walker.refresh, walker.pump = Mock(), Mock()
        with patch.dict(sys.modules, {driver.__name__: driver, rewards.__name__: rewards}):
            walker.startFreshHuntGame("Sorcerer")
        self.assertEqual({}, walker.healing_conservation)
        self.assertEqual(
            [("CGameLoader.loadGame",), ("CGameLoader.startGameWithPlayer", "fresh game", "nouraajd", "Sorcerer")],
            [row.args for row in walker.engine.call_args_list],
        )
        walker.refresh.assert_called_once_with()
        walker.pump.assert_called_once_with()

    def healingIngredientConservationFixture(
        self, *, lesser_count=1, remaining_originals=("reservedThird",), untracked_lesser=False, strong=True
    ):
        from unittest.mock import Mock

        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.player, walker.game, walker.game_map = "player", "game", "map"
        records, owned, stocked, transactions = {}, [], [], []
        state = {"gold": 1000, "position": None, "crafted": 0}

        def item(name, type_id, power, buy_cost, sell_cost):
            handle = {"__handle__": name}
            records[name] = {
                "name": name,
                "typeId": type_id,
                "power": power,
                "tags": ["heal"],
                "singleUse": True,
                "buyCost": buy_cost,
                "sellCost": sell_cost,
            }
            return handle

        # These are controlled transport quotes, not an additional native price/loot claim.
        if strong:
            owned.append(item("retainedStrong", "LifePotion", 2, 0, 0))
        owned.append(item("earnedBeer", "DarkBeer", 1, 320, 0))
        for index in range(lesser_count):
            owned.append(item(f"earnedLesser{index}", "LesserLifePotion", 1, 160, 400))
        for name in remaining_originals:
            stocked.append(item(name, "LesserLifePotion", 1, 160, 400))
        if untracked_lesser:
            stocked.append(item("untrackedLesser", "LesserLifePotion", 1, 160, 400))
        original_names = ("originalOne", "originalTwo", "reservedThird")
        walker.original_lesser_shop_names = original_names
        walker.purchased_lesser_shop_names = set(original_names) - set(remaining_originals)
        walker.retained_lesser_shop_name = "reservedThird"

        def call(handle, method, *args):
            if handle == "player":
                return {"getItems": lambda: list(owned), "getGold": lambda: state["gold"]}[method]()
            if handle == "map":
                self.assertIn((method, args), (("getTurn", ()), ("getStringProperty", ("octobogzHuntRegistry",))))
                return 12 if method == "getTurn" else "unchanged registry"
            if handle == "market1":
                self.assertEqual((method, args), ("getObjectProperty", ("market",)))
                return "market"
            if handle == "alchemyTable1":
                return {
                    ("getType", ()): "CraftingStation",
                    ("getTypeId", ()): "alchemyTable1",
                    ("getStringProperty", ("craftingStationId",)): "alchemyTable",
                    ("getBoolProperty", ("enabled",)): True,
                }[(method, args)]
            if handle == "market":
                if method == "getItems":
                    return list(stocked)
                if method in ("getBuyCost", "getSellCost"):
                    return records[args[0]["__handle__"]]["buyCost" if method == "getBuyCost" else "sellCost"]
                self.assertIn(method, ("buyItem", "sellItem"))
                self.assertEqual("player", args[0])
                selected = args[1]
                source, destination = (owned, stocked) if method == "buyItem" else (stocked, owned)
                self.assertIn(selected, source)
                self.assertNotIn(selected, destination)
                source.remove(selected)
                destination.append(selected)
                quote = records[selected["__handle__"]]["buyCost" if method == "buyItem" else "sellCost"]
                state["gold"] += quote if method == "buyItem" else -quote
                transactions.append((method, selected["__handle__"], quote))
                return True
            values = records[handle["__handle__"]]
            if method == "hasTag":
                return args[0] in values["tags"]
            if method in ("getNumericProperty", "getBoolProperty"):
                return values[args[0]]
            return {"getTypeId": values["typeId"], "getName": values["name"]}[method]

        def engine(method, *args):
            if method == "jsonify":
                self.assertEqual(("player",), args)
                return json.dumps(
                    {
                        "properties": {
                            "items": [{"properties": records[x["__handle__"]]} for x in owned],
                            "gold": state["gold"],
                            "exp": 6250,
                            "hp": 91,
                        }
                    }
                )
            self.assertEqual((method, args), ("craftRecipe", ("game", "alchemyTable1", "brew_life_potion")))
            ingredients = walker.basicLesserIngredients(owned)[:2]
            self.assertEqual(2, len(ingredients))
            self.assertGreaterEqual(state["gold"], 20)
            for ingredient in ingredients:
                owned.remove(ingredient)
            state["gold"] -= 20
            state["crafted"] += 1
            name = f"craftedLife{state['crafted']}"
            self.assertNotIn(name, records)
            owned.append(item(name, "LifePotion", 2, 0, 0))
            transactions.append(("craft", tuple(x["__handle__"] for x in ingredients), name, 20))
            return {"ok": True, "reason": ""}

        positions = {"market1": (106, 111, 0), "alchemyTable1": (105, 110, 0)}
        walker.call, walker.engine = call, engine
        walker.walkTo = lambda name: state.update(position=positions[name])
        walker.object = lambda name: name
        walker.coords = lambda actor=None: positions[actor] if actor else state["position"]
        walker.pump, walker.snapshot, walker.reportCombatFailure = Mock(), Mock(), Mock()
        walker.questNames = lambda method="getQuests": [method]
        walker.fundBasicIngredientsWithOwnedMana = Mock(
            side_effect=AssertionError("Fixture supply is already affordable")
        )
        return walker, owned, stocked, state, transactions

    def testInitialHealingPreparationRetainsEarnedLesserForThePostScoutOriginalPartner(self):
        walker, owned, stocked, state, transactions = self.healingIngredientConservationFixture()
        with patch("builtins.print"):
            walker.prepareHealingStockAtAuthoredMarket(initial=True)
            self.assertIn({"__handle__": "earnedLesser0"}, owned)
            self.assertEqual(["reservedThird", "earnedBeer"], [item["__handle__"] for item in stocked])
            self.assertEqual([("buyItem", "earnedBeer", 320)], transactions)
            self.assertEqual({"originalOne", "originalTwo"}, walker.purchased_lesser_shop_names)
            walker.prepareHealingStockAtAuthoredMarket(initial=False)
            self.assertEqual(900, state["gold"])
            self.assertEqual({"retainedStrong", "craftedLife1"}, {item["__handle__"] for item in owned})
            self.assertEqual(["earnedBeer"], [item["__handle__"] for item in stocked])
            self.assertEqual(
                [
                    ("buyItem", "earnedBeer", 320),
                    ("sellItem", "reservedThird", 400),
                    ("craft", ("earnedLesser0", "reservedThird"), "craftedLife1", 20),
                ],
                transactions,
            )
            self.assertEqual({"originalOne", "originalTwo", "reservedThird"}, walker.purchased_lesser_shop_names)
            before = (list(owned), list(stocked), state["gold"], list(transactions))
            walker.prepareHealingStockAtAuthoredMarket(initial=False)
            self.assertEqual(before, (owned, stocked, state["gold"], transactions))
        walker.fundBasicIngredientsWithOwnedMana.assert_not_called()
        self.assertEqual(("originalOne", "originalTwo", "reservedThird"), walker.original_lesser_shop_names)

    def testHealingPreparationPreservesEvenPairsAndUnmatchedPostScoutIngredients(self):
        for initial in (True, False):
            for lesser_count in (1, 2):
                with self.subTest(initial=initial, lesser_count=lesser_count):
                    # No original supply remains; sold earned ingredients must never become new original stock.
                    walker, owned, stocked, state, transactions = self.healingIngredientConservationFixture(
                        lesser_count=lesser_count, remaining_originals=(), untracked_lesser=True
                    )
                    with patch("builtins.print"):
                        walker.prepareHealingStockAtAuthoredMarket(initial=initial)
                        self.assertEqual(lesser_count % 2, len(walker.basicLesserIngredients(owned)))
                        self.assertEqual(lesser_count // 2, state["crafted"])
                        self.assertEqual(1320 - (lesser_count // 2) * 20, state["gold"])
                        self.assertEqual(["untrackedLesser", "earnedBeer"], [item["__handle__"] for item in stocked])
                        self.assertIn({"__handle__": "retainedStrong"}, owned)
                        before = (list(owned), list(stocked), state["gold"], list(transactions))
                        walker.prepareHealingStockAtAuthoredMarket(initial=False)
                        self.assertEqual(before, (owned, stocked, state["gold"], transactions))
                    self.assertFalse(any(entry[0] == "sellItem" for entry in transactions))
                    walker.fundBasicIngredientsWithOwnedMana.assert_not_called()

    def testFinalHealingPreparationStillRequiresEarnedStrongerStock(self):
        walker, owned, stocked, state, transactions = self.healingIngredientConservationFixture(
            remaining_originals=(), strong=False
        )
        with patch("builtins.print"):
            with self.assertRaisesRegex(AssertionError, "retain genuinely earned stronger healing stock"):
                walker.prepareHealingStockAtAuthoredMarket(initial=False)
        self.assertEqual([{"__handle__": "earnedLesser0"}], owned)
        self.assertEqual(["earnedBeer"], [item["__handle__"] for item in stocked])
        self.assertEqual([("buyItem", "earnedBeer", 320)], transactions)
        self.assertEqual(1320, state["gold"])

    def testPostAlphaRecoveryDoesNotReapplyThePostScoutStockThreshold(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        recovery = Mock()
        preparation = Mock()
        readiness = Mock(side_effect=AssertionError("The post-Scout stock was already checked before Alpha"))
        equipment = Mock()
        walker = SimpleNamespace(
            state=lambda: {"slots": {"brood": {"status": "living"}}},
            game_map="map",
            call=lambda handle, method, *args: "originalCave" if method == "getObjectByName" else False,
            assertIsNotNone=self.assertIsNotNone,
            assertFalse=self.assertFalse,
            recoverOnAuthoredRoad=recovery,
            prepareHealingStockAtAuthoredMarket=preparation,
            ensureAuthoredHealingReadiness=readiness,
            equipEarnedBroodWeapon=equipment,
        )
        OctobogzMcpWalkthroughTest.recoverBeforeRemainingBrood(walker, "Sorcerer")
        self.assertEqual(2, recovery.call_count)
        preparation.assert_called_once_with(initial=False)
        readiness.assert_not_called()
        equipment.assert_called_once_with()

    def authoredReadinessFixture(self, *, strong=8, foes=10, lesser_loot=False, corruption=None):
        from unittest.mock import Mock

        walker = OctobogzMcpWalkthroughTest("runTest")
        walker.player, walker.game_map = "player", "map"
        actors = {f"existingPritz{index}": {"__handle__": f"existingPritz{index}"} for index in range(foes)}
        living = dict(actors)
        items = {
            f"earnedStrong{index}": {
                "name": f"earnedStrong{index}",
                "typeId": "LifePotion",
                "power": 2,
                "tags": ["heal"],
            }
            for index in range(strong)
        }
        state = {"exp": 6250, "gold": 1600, "fights": 0}
        walker.original_lesser_shop_names = ("originalOne", "originalTwo", "reservedThird")
        walker.purchased_lesser_shop_names = {"originalOne", "originalTwo"}
        walker.retained_lesser_shop_name = "reservedThird"
        stock = ["reservedThird"]
        walker.coords = lambda actor=None: (57, 103, 0) if actor else (57, 115, 0)

        def call(handle, method, *args):
            if handle == "player":
                if method == "getGold":
                    return state["gold"]
                self.assertEqual(("getNumericProperty", "exp"), (method, *args))
                return state["exp"]
            if handle == "map":
                if method == "getObjects":
                    return list(living.values())
                self.assertEqual("getObjectByName", method)
                return living.get(args[0])
            name = handle["__handle__"]
            return {
                "getTypeId": "Pritz",
                "isAlive": name in living,
                "getStringProperty": "gooby",
                "getName": name,
            }[method]

        def engine(name, handle):
            self.assertEqual(("jsonify", "player"), (name, handle))
            return json.dumps({"properties": {"items": [{"properties": item} for item in items.values()]}})

        def fight(name, **kwargs):
            self.assertEqual({"allow_removed": True}, kwargs)
            self.assertIn(name, actors, "Readiness may fight only the originally living authored foes")
            del living[name]
            state["fights"] += 1
            if corruption != "noExperience":
                state["exp"] += 125
            if corruption != "noLoot":
                for index in range(2 if lesser_loot else 1):
                    identity = f"actualLoot{state['fights']}-{index}"
                    items[identity] = {
                        "name": identity,
                        "typeId": "LesserLifePotion" if lesser_loot else "LifePotion",
                        "power": 1 if lesser_loot else 2,
                        "tags": ["heal"],
                    }
            if corruption == "restoredConsumed":
                if state["fights"] == 1:
                    state["consumed"] = items.pop("earnedStrong0")
                elif state["fights"] == 2:
                    items["earnedStrong0"] = state["consumed"]
            if state["fights"] == 1:
                living["unearnedNewPritz"] = {"__handle__": "unearnedNewPritz"}

        def convert(initial):
            self.assertEqual(["reservedThird"], stock)
            lesser = [name for name, item in items.items() if item["typeId"] == "LesserLifePotion"]
            for index in range(0, len(lesser) - 1, 2):
                self.assertGreaterEqual(state["gold"], 20)
                del items[lesser[index]]
                del items[lesser[index + 1]]
                identity = f"actualBrew{state['fights']}-{index}"
                items[identity] = {"name": identity, "typeId": "LifePotion", "power": 2, "tags": ["heal"]}
                state["gold"] -= 20

        walker.call, walker.engine = call, engine
        walker.convertOwnedHealingAtAuthoredMarket = Mock(side_effect=convert)
        walker.walkTo = Mock(side_effect=fight)
        walker.recoverOnRoadPair = Mock()
        return walker, state, items, living, stock

    def testReadinessEarnsMeasuredInitialStockFromFiniteAuthoredFoesAndBatchesActualBrewing(self):
        for foes, fights, exp, gold, ready in ((5, 5, 6875, 1500, 13), (10, 7, 7125, 1460, 15)):
            with self.subTest(foes=foes):
                walker, state, items, living, stock = self.authoredReadinessFixture(foes=foes, lesser_loot=True)
                with patch("builtins.print"):
                    walker.ensureAuthoredHealingReadiness()
                self.assertEqual(fights, state["fights"])
                self.assertEqual(exp, state["exp"])
                self.assertEqual(gold, state["gold"])
                self.assertEqual(ready, walker.healingPreparationInventory()["strong"])
                self.assertEqual(0, walker.healingPreparationInventory()["brewable"])
                self.assertEqual(2, walker.convertOwnedHealingAtAuthoredMarket.call_count)
                self.assertEqual(fights, walker.recoverOnRoadPair.call_count)
                self.assertIn("unearnedNewPritz", living)
                self.assertEqual(["reservedThird"], stock)
                self.assertEqual({"originalOne", "originalTwo"}, walker.purchased_lesser_shop_names)
                self.assertTrue(
                    all(
                        call.args[:2] == ((57, 115, 0), (58, 115, 0))
                        for call in walker.recoverOnRoadPair.call_args_list
                    )
                )

    def testReadinessEarnsAScoutReserveBeforeDeparture(self):
        walker, state, items, living, _ = self.authoredReadinessFixture(strong=14, foes=3)
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness()
            self.assertEqual(1, state["fights"])
            self.assertEqual(6375, state["exp"])
            self.assertEqual(15, walker.healingPreparationInventory()["strong"])
            self.assertIn("actualLoot1-0", items)
            self.assertIn("existingPritz1", living)
            self.assertIn("existingPritz2", living)

            # After six Scout heals, one brew from two owned ingredients should be enough.
            for index in range(6):
                del items[f"earnedStrong{index}"]
            for index in range(2):
                name = f"returnedLesser{index}"
                items[name] = {"name": name, "typeId": "LesserLifePotion", "power": 1, "tags": ["heal"]}
            walker.ensureAuthoredHealingReadiness(initial=False)
        self.assertEqual(1, state["fights"])
        self.assertEqual(10, walker.healingPreparationInventory()["strong"])
        self.assertEqual(1580, state["gold"])

    def testReadinessLimitsOptionalTrainingWhenTheExtraPotionsDoNotDrop(self):
        walker, state, _, living, _ = self.authoredReadinessFixture(strong=13, foes=4, corruption="noLoot")
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness()
        self.assertEqual(2, state["fights"])
        self.assertEqual(13, walker.healingPreparationInventory()["strong"])
        self.assertEqual({"existingPritz2", "existingPritz3", "unearnedNewPritz"}, set(living))

    def testReadinessStillRequiresThirteenAndTenWhenNoReserveDrops(self):
        walker, state, _, living, _ = self.authoredReadinessFixture(strong=13, foes=1, corruption="noLoot")
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness()
        self.assertEqual(1, state["fights"])
        self.assertEqual(13, walker.healingPreparationInventory()["strong"])
        self.assertEqual({"unearnedNewPritz"}, set(living))
        with patch("builtins.print"), self.assertRaisesRegex(AssertionError, "Finite living authored Pritz exhausted"):
            self.authoredReadinessFixture(strong=12, foes=0)[0].ensureAuthoredHealingReadiness()
        with patch("builtins.print"), self.assertRaisesRegex(AssertionError, "Finite living authored Pritz exhausted"):
            self.authoredReadinessFixture(strong=9, foes=0)[0].ensureAuthoredHealingReadiness(initial=False)

    def testReadinessRebuildsActualDepletedPostReloadStockWithoutAssumingScoutIngredients(self):
        walker, state, items, living, stock = self.authoredReadinessFixture(strong=0)
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness(initial=False)
        self.assertEqual(10, state["fights"])
        self.assertEqual(10, walker.healingPreparationInventory()["strong"])
        self.assertEqual(1600, state["gold"])
        self.assertEqual(["reservedThird"], stock)
        self.assertEqual(2, walker.convertOwnedHealingAtAuthoredMarket.call_count)
        self.assertTrue(
            all(call.args == (False,) for call in walker.convertOwnedHealingAtAuthoredMarket.call_args_list)
        )
        self.assertEqual({"unearnedNewPritz"}, set(living))

    def testReadinessUsesExistingSufficientStockWithoutTrainingOrExtraMarketVisits(self):
        for initial, count in ((True, 13), (False, 10)):
            with self.subTest(initial=initial):
                walker, state, *_ = self.authoredReadinessFixture(strong=count, foes=0)
                with patch("builtins.print"):
                    walker.ensureAuthoredHealingReadiness(initial=initial)
                self.assertEqual(0, state["fights"])
                walker.walkTo.assert_not_called()
                walker.recoverOnRoadPair.assert_not_called()
                walker.convertOwnedHealingAtAuthoredMarket.assert_called_once_with(initial)

    def testReadinessUsesTheUntouchedOriginalShopPartnerBeforeReportingFiniteFoesExhausted(self):
        from unittest.mock import Mock

        walker, state, items, living, stock = self.authoredReadinessFixture(strong=9, foes=1)
        actual_fight = walker.walkTo.side_effect

        def fight(name, **kwargs):
            actual_fight(name, **kwargs)
            items["actualLoot1-0"].update(typeId="LesserLifePotion", power=1)

        def convert(initial):
            self.assertFalse(initial)
            if stock and "actualLoot1-0" in items:
                self.assertEqual("LesserLifePotion", items.pop("actualLoot1-0")["typeId"])
                original = stock.pop()
                self.assertEqual("reservedThird", original)
                walker.purchased_lesser_shop_names.add(original)
                state["gold"] -= 420
                items["actualPairedBrew"] = {
                    "name": "actualPairedBrew",
                    "typeId": "LifePotion",
                    "power": 2,
                    "tags": ["heal"],
                }

        walker.walkTo.side_effect = fight
        walker.convertOwnedHealingAtAuthoredMarket = Mock(side_effect=convert)
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness(initial=False)
        self.assertEqual(1, state["fights"])
        self.assertEqual(1180, state["gold"])
        self.assertEqual(10, walker.healingPreparationInventory()["strong"])
        self.assertEqual([], stock)
        self.assertEqual({"originalOne", "originalTwo", "reservedThird"}, walker.purchased_lesser_shop_names)

    def testReadinessRejectsExhaustedOriginalFoesAndNeverUsesNewlyAppearingActors(self):
        walker, state, *_ = self.authoredReadinessFixture(foes=2)
        with patch("builtins.print"), self.assertRaisesRegex(AssertionError, "Finite living authored Pritz exhausted"):
            walker.ensureAuthoredHealingReadiness()
        self.assertEqual(2, state["fights"])

    def testReadinessFollowsFrozenAuthoredActorsAfterTheyWanderOutsideTheirDiscoveryRadius(self):
        walker, state, items, living, stock = self.authoredReadinessFixture(strong=11, foes=2)
        original_coords = walker.coords
        walker.coords = lambda actor=None: (
            (140, 110, 0) if actor is not None and state["fights"] else original_coords(actor)
        )
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness()
        self.assertEqual(2, state["fights"])
        self.assertEqual(13, walker.healingPreparationInventory()["strong"])
        self.assertEqual(["existingPritz0", "existingPritz1"], [call.args[0] for call in walker.walkTo.call_args_list])
        self.assertIn("unearnedNewPritz", living)

    def testReadinessFindsLivingAuthoredActorsThatWanderedBeforePreparationStarted(self):
        walker, state, *_ = self.authoredReadinessFixture(strong=11, foes=2)
        walker.coords = lambda actor=None: (140, 110, 0) if actor is not None else (57, 115, 0)
        with patch("builtins.print"):
            walker.ensureAuthoredHealingReadiness()
        self.assertEqual(2, state["fights"])
        self.assertEqual(13, walker.healingPreparationInventory()["strong"])

    def testReadinessCapsActualPreparationFightsAndRejectsExperienceOrIdentityCorruption(self):
        for corruption, pattern, expected_fights in (
            ("noLoot", "Bounded authored healing preparation exhausted", 18),
            ("noExperience", "earn experience in real combat", 1),
            ("restoredConsumed", "Consumed earned items must not reappear", 2),
        ):
            with self.subTest(corruption=corruption):
                walker, state, *_ = self.authoredReadinessFixture(foes=20, corruption=corruption)
                with patch("builtins.print"), self.assertRaisesRegex(AssertionError, pattern):
                    walker.ensureAuthoredHealingReadiness()
                self.assertEqual(expected_fights, state["fights"])

    def testReadinessRejectsClonedInventoryIdentitiesAndKeepsEarnedStockAssertions(self):
        walker, *_ = self.authoredReadinessFixture()
        duplicate = {"properties": {"name": "duplicate", "typeId": "LifePotion", "power": 2, "tags": ["heal"]}}
        walker.engine = lambda *args: json.dumps({"properties": {"items": [duplicate, duplicate]}})
        with self.assertRaisesRegex(AssertionError, "must not clone item identities"):
            walker.healingPreparationInventory()
        source = Path(__file__).read_text(encoding="utf-8")
        import ast

        methods = {node.name: node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)}
        readiness = ast.get_source_segment(source, methods["ensureAuthoredHealingReadiness"])
        forbidden = ("createObject", "addItems", "seed")
        for node in ast.walk(methods["ensureAuthoredHealingReadiness"]):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                self.assertNotIn(node.func.attr, forbidden)
                self.assertFalse(node.func.attr.startswith("set"))
        self.assertIn("fights, 18", readiness)
        self.assertNotIn("getLevel", readiness)
        preparation = methods["prepareHealingStockAtAuthoredMarket"]
        sales = sorted(
            (
                node
                for node in ast.walk(preparation)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "sellWeakHealingStockAtAuthoredMarket"
            ),
            key=lambda node: node.lineno,
        )
        self.assertEqual(2, len(sales))
        self.assertEqual([], sales[-1].args)
        self.assertEqual(
            {"preserve_ingredients": True, "require_strong": True},
            {keyword.arg: ast.literal_eval(keyword.value) for keyword in sales[-1].keywords},
        )
        seller = methods["sellWeakHealingStockAtAuthoredMarket"]
        self.assertEqual(
            [("preserve_ingredients", False), ("require_strong", False)],
            list(
                zip((argument.arg for argument in seller.args.args[-2:]), map(ast.literal_eval, seller.args.defaults))
            ),
        )
        strong_guard = next(
            (
                node
                for node in ast.walk(seller)
                if isinstance(node, ast.If)
                and isinstance(node.test, ast.BoolOp)
                and isinstance(node.test.op, ast.Or)
                and any(isinstance(value, ast.Name) and value.id == "require_strong" for value in node.test.values)
                and any(
                    isinstance(value, ast.UnaryOp)
                    and isinstance(value.op, ast.Not)
                    and isinstance(value.operand, ast.Name)
                    and value.operand.id == "preserve_ingredients"
                    for value in node.test.values
                )
            ),
            None,
        )
        self.assertIsNotNone(strong_guard)
        self.assertEqual(
            1,
            sum(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "assertTrue"
                and bool(node.args)
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == "strong"
                for statement in strong_guard.body
                for node in ast.walk(statement)
            ),
        )
        route = ast.get_source_segment(
            source, methods["testWarriorAndSorcererFinishThreeRealEncountersWithPartialReloadAndRewardOnce"]
        )
        self.assertLess(route.index("self.ensureAuthoredHealingReadiness()"), route.index("self.enterHunt()"))
        after_reload = route[route.index('self.snapshot("partial reload")') :]
        self.assertLess(
            after_reload.index("self.ensureAuthoredHealingReadiness(initial=False)"),
            after_reload.index('self.defeat("alpha")'),
        )
        brood = ast.get_source_segment(source, methods["recoverBeforeRemainingBrood"])
        self.assertNotIn("ensureAuthoredHealingReadiness", brood)
        self.assertIn("self.prepareHealingStockAtAuthoredMarket(initial=False)", brood)

    def incidentalBroodFixture(self, trace, *, record_changes=None, healing=True):
        from types import SimpleNamespace

        from tests.test_octobogz_hunt import OctobogzHuntTest

        fixture = OctobogzHuntTest("runTest").alphaVictoryStepFixture()
        walker, handles, inventory, uses, properties, gold, turn, events, calls, guard = fixture
        alpha, brood = walker.hunt_actors["alpha"], walker.hunt_actors["brood"]
        slots = walker.state()["slots"]
        walker.process = SimpleNamespace(_playtest_trace_path=trace)
        trace.write_text(json.dumps({"seq": 1, "event": "map_loaded"}) + "\n", encoding="utf-8")
        if not healing:
            inventory.remove(handles["strong"])
        original_call = walker.call
        moved = False

        def call(handle, method, *args):
            nonlocal moved
            if handle == "player" and method == "getName":
                return "actualPlayer"
            if handle == "player" and method == "moveTo":
                events.append("moveTo")
                if not moved:
                    moved = True
                    brood.setHp(0)
                    slots["brood"]["status"] = "dead"
                    properties.update(hp=62, exp=6250)
                    record = {
                        "seq": 2,
                        "event": "combat_finished",
                        "map": "nouraajd",
                        "attacker": {"name": "actualPlayer", "isPlayer": True},
                        "opponents": [{"name": "brood", "isPlayer": False}],
                        "survivor": {"name": "actualPlayer", "isPlayer": True},
                        "outcome": 1,
                    }
                    record.update(record_changes or {})
                    with trace.open("a", encoding="utf-8") as output:
                        output.write(json.dumps(record) + "\n")
                return
            if handle == "map" and method == "getObjectByName" and args == ("brood",):
                return None
            return original_call(handle, method, *args)

        def walk(name, **kwargs):
            walker.step((158, 25, 0))
            alpha.setHp(0)
            slots["alpha"]["status"] = "dead"

        walker.call, walker.walkTo = call, walk
        return fixture

    def testIncidentalBroodVictoryHealsBeforeTheNextAlphaApproachTurnWithoutRelocation(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = self.incidentalBroodFixture(Path(directory) / "native.jsonl")
            walker, handles, inventory, uses, properties, gold, turn, events, _, _ = fixture
            before = (properties["mana"], gold[0], walker.coords(), walker.questNames(), properties["equipped"].copy())
            walker.defeat("alpha")
            self.assertEqual(["moveTo", "pump", "useItem", "map.move", "pump"], events)
            self.assertEqual([handles["strong"]], uses)
            self.assertNotIn(handles["strong"], inventory)
            self.assertEqual(91, properties["hp"])
            self.assertEqual(1140, turn[0])
            self.assertEqual(
                before,
                (properties["mana"], gold[0], walker.coords(), walker.questNames(), properties["equipped"].copy()),
            )
            self.assertEqual({"alpha", "brood"}, walker.confirmed_dead)
            self.assertIsNone(walker.recover_before_map_turn)

    def testIncidentalBroodRecoveryRequiresFreshResolvedExactNativeVictory(self):
        invalid = (
            {"outcome": 0},
            {"outcome": 3},
            {"outcome": 4},
            {"outcome": True},
            {"opponents": [{"name": "otherBrood", "isPlayer": False}]},
            {"survivor": {"name": "otherPlayer", "isPlayer": True}},
            {"attacker": {"name": "otherPlayer", "isPlayer": True}},
            {
                "outcome": 2,
                "attacker": {"name": "otherEnemy", "isPlayer": False},
                "opponents": [{"name": "actualPlayer", "isPlayer": True}, {"name": "brood", "isPlayer": False}],
            },
            {"map": "otherMap"},
            {"seq": 1},
            {"seq": 3},
        )
        for changes in invalid:
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as directory:
                fixture = self.incidentalBroodFixture(Path(directory) / "native.jsonl", record_changes=changes)
                walker, _, _, uses, _, _, turn, events, _, _ = fixture
                with self.assertRaises(AssertionError):
                    walker.defeat("alpha")
                self.assertEqual([], uses)
                self.assertNotIn("map.move", events)
                self.assertEqual(1139, turn[0])

    def testIncidentalBroodRecoveryAcceptsAnActualSurvivingPlayerDefender(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = self.incidentalBroodFixture(
                Path(directory) / "native.jsonl",
                record_changes={
                    "attacker": {"name": "brood", "isPlayer": False},
                    "opponents": [{"name": "actualPlayer", "isPlayer": True}],
                    "outcome": 2,
                },
            )
            walker, handles, _, uses, properties, _, _, events, _, _ = fixture
            walker.defeat("alpha")
            self.assertEqual([handles["strong"]], uses)
            self.assertEqual(91, properties["hp"])
            self.assertLess(events.index("useItem"), events.index("map.move"))

    def testIncidentalBroodRecoveryStopsBeforeNextMapTurnWhenOwnedHealingIsInsufficient(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = self.incidentalBroodFixture(Path(directory) / "native.jsonl", healing=False)
            walker, _, _, uses, properties, _, turn, events, _, _ = fixture
            with self.assertRaisesRegex(AssertionError, "Finite owned healing"):
                walker.defeat("alpha")
            self.assertEqual([], uses)
            self.assertEqual(62, properties["hp"])
            self.assertEqual(1139, turn[0])
            self.assertNotIn("map.move", events)

    def testIncidentalBroodVictoryDuringMapTurnHealsBeforeTheNextWalkRouteMovement(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = self.incidentalBroodFixture(Path(directory) / "native.jsonl")
            walker, handles, _, uses, properties, _, _, events, _, _ = fixture
            walker._alpha_approach_recovery = walker.captureAlphaApproachRecovery()
            current, destinations = [(158, 24, 0)], []
            walker.coords = lambda handle=None: current[0]
            walker.walkable = {(158, y, 0) for y in range(24, 27)}

            def completedNativeStep(destination):
                if destinations:
                    self.assertGreaterEqual(properties["hp"], 91, "Next native movement preceded Brood recovery")
                    events.append("next movement")
                else:
                    walker.call(walker.player, "moveTo", *destination)
                    events.append("completed native turn")
                destinations.append(destination)
                current[0] = destination
                return destination

            walker.step = completedNativeStep
            walker.walkRoute((158, 26, 0))
            self.assertEqual([(158, 25, 0), (158, 26, 0)], destinations)
            self.assertEqual([handles["strong"]], uses)
            self.assertLess(events.index("completed native turn"), events.index("useItem"))
            self.assertLess(events.index("useItem"), events.index("next movement"))

    def testIncidentalBroodRecoveryFailureCannotBeClearedByALaterVictoryOrNewApproach(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "native.jsonl"
            fixture = self.incidentalBroodFixture(trace, record_changes={"seq": 3})
            walker, _, _, uses, _, _, turn, events, _, _ = fixture
            with self.assertRaisesRegex(AssertionError, "Native trace evidence was lost"):
                walker.defeat("alpha")
            with trace.open("a", encoding="utf-8") as output:
                output.write(json.dumps({"seq": 4, "event": "combat_finished", "outcome": 1}) + "\n")
            with self.assertRaisesRegex(AssertionError, "Incidental Brood recovery failed"):
                walker.defeat("alpha")
            self.assertEqual([], uses)
            self.assertEqual(1139, turn[0])
            self.assertNotIn("map.move", events)

    def roadResourceFixture(self, *, hp=8, hp_max=10, mana=7, mana_max=10, corrupt_after_step=None):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from tests.test_gameplay_route_dialogs import authoredFunction

        first, second = (118, 21, 0), (118, 20, 0)
        state = {
            "hp": hp,
            "hpMax": hp_max,
            "mana": mana,
            "manaMax": mana_max,
            "coords": first,
            "turn": 0,
            "steps": [],
        }
        fixture = OctobogzMcpWalkthroughTest("runTest")
        fixture.player, fixture.game_map = "player", "map"

        def restore(key, amount):
            # CCreature heal/addMana preserve an existing excess after a stat bonus expires.
            if state[key] > state[key + "Max"]:
                return
            state[key] = min(state[key + "Max"], state[key] + amount)

        creature = SimpleNamespace(heal=lambda amount: restore("hp", amount))
        road_step = authoredFunction("res/plugins/tile.py", "onStep", class_id="RoadTile")

        def call(handle, method, *args):
            if handle == "map" and method == "getTile":
                self.assertIn(args, (first, second))
                return "road"
            if handle == "road" and method == "getTypeId":
                return "RoadTile"
            if handle == "player":
                key = {"getHp": "hp", "getHpMax": "hpMax", "getMana": "mana", "getManaMax": "manaMax"}.get(method)
                if key:
                    return state[key]
            self.fail((handle, method, args))

        def step(destination):
            self.assertEqual(1, sum(abs(a - b) for a, b in zip(destination, state["coords"])))
            restore("mana", 1)
            road_step(None, creature)
            state["coords"] = destination
            state["turn"] += 1
            state["steps"].append(destination)
            if corrupt_after_step:
                state.update(corrupt_after_step)

        fixture.call = call
        fixture.step = step
        fixture.walkCoords = lambda destination: self.assertEqual(first, destination)
        fixture.snapshot = Mock(
            side_effect=lambda label: {key: value for key, value in state.items() if key != "steps"}
        )
        fixture.observeActors = Mock()
        return fixture, state, first, second

    def testRoadRecoveryRetainsExpiredBonusExcessAndRestoresOnlyTheRemainingDeficit(self):
        for resources, expected_steps in (({"mana": 14}, 2), ({"hp": 12, "mana": 8}, 2), ({}, 3)):
            with self.subTest(resources=resources):
                fixture, state, first, second = self.roadResourceFixture(**resources)
                fixture.recoverOnRoadPair(first, second, "actual resource recovery", {"brood": "live"})
                self.assertEqual(expected_steps, state["turn"])
                self.assertEqual(expected_steps, len(state["steps"]))
                self.assertEqual(max(resources.get("hp", 8), 10), state["hp"])
                self.assertEqual(max(resources.get("mana", 7), 10), state["mana"])
                fixture.observeActors.assert_called_once_with("actual resource recovery arrival", {"brood": "live"})
                self.assertEqual("actual resource recovery complete", fixture.snapshot.call_args.args[0])

    def testRoadRecoveryRejectsDefeatAndNegativeManaBeforeMovementAndAfterAnActualStep(self):
        for invalid in ({"hp": 0}, {"hp": -1}, {"mana": -1}):
            with self.subTest(invalid=invalid, stage="before movement"):
                fixture, state, first, second = self.roadResourceFixture(**invalid)
                with self.assertRaises(AssertionError):
                    fixture.recoverOnRoadPair(first, second, "invalid initial resources")
                self.assertEqual([], state["steps"])
                self.assertEqual(0, state["turn"])
            with self.subTest(invalid=invalid, stage="after native step"):
                fixture, state, first, second = self.roadResourceFixture(corrupt_after_step=invalid)
                with self.assertRaises(AssertionError):
                    fixture.recoverOnRoadPair(first, second, "invalid resulting resources")
                self.assertEqual([second], state["steps"])
                self.assertEqual(1, state["turn"])

    def testRoadRecoveryKeepsIts128ActualStepLimitWhenARealDeficitRemains(self):
        fixture, state, first, second = self.roadResourceFixture(hp=1, hp_max=200)
        with self.assertRaisesRegex(AssertionError, "did not restore the ordinary player"):
            fixture.recoverOnRoadPair(first, second, "bounded actual recovery")
        self.assertEqual(128, state["turn"])
        self.assertEqual(128, len(state["steps"]))
        self.assertEqual(129, state["hp"])

    def testNativeRestorationPreservesExistingExcessWhenAnEffectBonusExpires(self):
        source = (Path(__file__).resolve().parents[1] / "src/object/CCreature.cpp").read_text(encoding="utf-8")
        for method, next_method, resource in (
            ("heal(int i)", "healProc", "hp"),
            ("addMana(int i)", "addManaProc", "mana"),
        ):
            with self.subTest(method=method):
                body = source[
                    source.index("void CCreature::" + method) : source.index("void CCreature::" + next_method)
                ]
                self.assertIn("if (" + resource + " > " + resource + "Max)", body)
                self.assertLess(body.index("return;"), body.index(resource + " += i;"))
        removal = source[source.index("void CCreature::removeEffect(") : source.index("void CCreature::useItem(")]
        self.assertIn("effects.erase(effectIt);", removal)
        for clamp in ("setHp(", "setMana(", "std::min(hp", "std::min(mana"):
            self.assertNotIn(clamp, removal)

    def testLegacyStartupOptsIntoBoundedRecentTraceBeforeTheActualServerEnvironmentIsCopied(self):
        from types import SimpleNamespace

        import test as harness

        startups = []

        def start(command, **kwargs):
            startups.append((command, kwargs))
            return SimpleNamespace(pid=12345)

        def dialogueSetup(instance):
            native_harness = SimpleNamespace(
                assertTrue=self.assertTrue,
                _start_stdio_process=start,
                _mcp_process_tail_text=lambda *_args: 'MCP fixture random seed {"seed": 100}\n',
            )
            instance.process = harness.McpServerTest._start_stdio_mcp_process(native_harness)
            instance.harness, instance.session = native_harness, {"proc": instance.process}

        with tempfile.TemporaryDirectory() as temporary:
            fixture = OctobogzMcpWalkthroughTest("runTest")
            with (
                patch.dict(os.environ, GAME_PLAYTEST_TRACE_RETAIN_RECENT="0"),
                patch.object(harness, "TEST_OUTPUT_DIR", Path(temporary)),
                patch.object(dialogue_mcp.DialogueMcpWalkthroughTest, "setUp", dialogueSetup),
            ):
                fixture.setUp()
                self.assertEqual("0", os.environ["GAME_PLAYTEST_TRACE_RETAIN_RECENT"])
                self.assertEqual(1, len(startups))
                command, kwargs = startups[0]
                self.assertEqual("nouraajd", kwargs["map_name"])
                self.assertEqual("1", kwargs["env"]["GAME_PLAYTEST_TRACE"])
                self.assertEqual("1", kwargs["env"]["GAME_PLAYTEST_TRACE_RETAIN_RECENT"])
                self.assertEqual(str(fixture.process._playtest_trace_path), kwargs["env"]["GAME_PLAYTEST_TRACE_FILE"])
                self.assertEqual(Path(temporary), fixture.process._playtest_trace_path.parent)
                self.assertTrue(fixture.process._playtest_trace_path.name.startswith("mcp_walkthrough_octobogz-"))
                self.assertEqual(fixture.native_log_path, fixture.process._native_log_file)
                self.assertIn(str(fixture.native_log_path), command)
                # The shared harness retains its caller's opt-in/default behavior outside this route.
                native_harness = SimpleNamespace(assertTrue=self.assertTrue, _start_stdio_process=start)
                harness.McpServerTest._start_stdio_mcp_process(native_harness, "nouraajd", trace_name="ordinary")
                self.assertEqual("0", startups[1][1]["env"]["GAME_PLAYTEST_TRACE_RETAIN_RECENT"])

    def testCanonicalStartupRecordsOneStableIdentitySeedBeforeLaunchingTheNativeServer(self):
        import contextlib
        import io
        from types import SimpleNamespace

        import test as harness

        startups = []
        canonical = "testWarriorAndSorcererFinishThreeRealEncountersWithPartialReloadAndRewardOnce"

        def start(command, **kwargs):
            seed = int(command[command.index("--fixture-seed") + 1])
            evidence = list(Path(temporary).glob("*.startup.json"))
            self.assertTrue(evidence, "The seed must be retained before the child process launches")
            self.assertIn(seed, [json.loads(path.read_text(encoding="utf-8"))["seed"] for path in evidence])
            startups.append(command)
            return SimpleNamespace(pid=12345)

        def dialogueSetup(instance):
            native_harness = SimpleNamespace(
                assertTrue=self.assertTrue,
                _start_stdio_process=start,
                _mcp_process_tail_text=lambda *_args: 'MCP fixture random seed {"seed": 100}\n',
            )
            instance.process = harness.McpServerTest._start_stdio_mcp_process(native_harness)
            instance.harness, instance.session = native_harness, {"proc": instance.process}

        with tempfile.TemporaryDirectory() as temporary:
            seeds = []
            for method_name in (canonical, canonical, "runTest"):
                fixture = OctobogzMcpWalkthroughTest(method_name)
                output = io.StringIO()
                with (
                    contextlib.redirect_stdout(output),
                    patch.object(harness, "TEST_OUTPUT_DIR", Path(temporary)),
                    patch.object(dialogue_mcp.DialogueMcpWalkthroughTest, "setUp", dialogueSetup),
                ):
                    fixture.setUp()
                expected = 100
                self.assertEqual(expected, fixture.test_seed)
                self.assertEqual(
                    {"case": "canonical_octobogz_walkthrough", "method": method_name, "seed": expected},
                    json.loads(fixture.native_seed_path.read_text(encoding="utf-8")),
                )
                self.assertIn(str(expected), output.getvalue())
                self.assertEqual(1, startups[-1].count("--fixture-seed"))
                self.assertNotIn("--test-seed", startups[-1])
                seeds.append(fixture.test_seed)
            self.assertEqual(seeds[0], seeds[1], "Random diagnostic filenames must not choose a different seed")
            self.assertEqual(seeds[0], seeds[2], "The canonical fixture seed stays 100 for every diagnostic method")

    def testLegacyPumpStopsAtTheFirstUnresolvedPlayerCombatAndCannotRetryIntoALaterVictory(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        for outcome in (0, 3, 4):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as directory:
                trace = Path(directory) / "actual-native.trace.jsonl"
                validator = SimpleNamespace(
                    test=self,
                    trace_path=trace,
                    _combat_trace_positions={},
                    _combat_trace_seq=0,
                    _combat_failure=None,
                    player=None,
                    harness=SimpleNamespace(_mcp_engine_call=Mock(return_value=True)),
                    session={},
                )
                calls = []

                def append(seq, result):
                    with trace.open("a", encoding="utf-8") as output:
                        output.write(
                            json.dumps(
                                {
                                    "seq": seq,
                                    "event": "combat_finished",
                                    "attacker": {"isPlayer": True},
                                    "opponents": [{"isPlayer": False}],
                                    "outcome": result,
                                }
                            )
                            + "\n"
                        )

                def run(handle, method):
                    calls.append(method)
                    append(1, outcome)

                fixture = SimpleNamespace(
                    _native_combat_validator=validator, engine=Mock(return_value="loop"), call=run
                )
                with self.assertRaisesRegex(AssertionError, "Unresolved native player combat"):
                    OctobogzMcpWalkthroughTest.pump(fixture)
                self.assertEqual(["run"], calls)
                append(2, 1)
                with self.assertRaisesRegex(AssertionError, "Unresolved native player combat"):
                    OctobogzMcpWalkthroughTest.pump(fixture)
                self.assertEqual(
                    ["run"], calls, "A later victory cannot clear the first native failure or advance another turn"
                )
                fixture.engine.assert_called_once()

    def testSorcererWardTracksTheNewAuthoredRewardAmongExistingParchments(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from tests.test_gameplay_route_dialogs import authoredFunction

        player = {"__handle__": "player"}
        dialog = {"__handle__": "beren"}
        chapel = {"__handle__": "chapel"}
        original = [{"__handle__": name} for name in ("loot-scroll", "portal", "starter")]
        awarded = {"__handle__": "ward"}
        owned = list(original)
        flags = {}
        native_player = SimpleNamespace(
            incProperty=Mock(),
            setBoolProperty=lambda key, value: flags.update({key: value}),
            addItem=lambda identity: owned.append(awarded) if identity == "Scroll" else self.fail(identity),
            addExp=Mock(),
        )
        native_game = SimpleNamespace(getMap=lambda: SimpleNamespace(getPlayer=lambda: native_player))
        ward = authoredFunction(
            "res/maps/nouraajd/script.py",
            "decode_stained_glass_ward",
            class_id="BerenDialog",
            rewardSnapshot=Mock(),
            showRewardReceipt=Mock(),
        )

        def action(selected, name):
            self.assertEqual((dialog, "decode_stained_glass_ward"), (selected, name))
            ward(SimpleNamespace(getGame=lambda: native_game, can_decode_stained_glass_ward=lambda: True))

        def call(handle, method, *args):
            if method == "getItems":
                self.assertEqual(player, handle)
                return list(owned)
            if method == "invokeCondition":
                self.assertEqual((dialog, "can_decode_stained_glass_ward"), (handle, args[0]))
                return not flags.get("decoded_stained_glass_ward", False)
            if method == "getTypeId":
                return (
                    "Scroll"
                    if handle in (original[0], awarded)
                    else "TownPortalScroll" if handle == original[1] else "Staff"
                )
            if method == "getName":
                return "native-" + handle["__handle__"]
            raise AssertionError((handle, method, args))

        fixture = SimpleNamespace(
            player=player,
            object=lambda name: chapel if name == "nouraajdChapel" else self.fail(name),
            coords=lambda handle=None: (43, 113, 0),
            dialog=lambda name: dialog if name == "berenDialog" else self.fail(name),
            call=call,
            action=action,
            assertEqual=self.assertEqual,
            assertTrue=self.assertTrue,
        )
        OctobogzMcpWalkthroughTest.earnSorcererWardScroll(fixture)
        self.assertEqual("native-ward", fixture.earned_ward_scroll_name)
        self.assertEqual([*original, awarded], owned)
        self.assertTrue(flags["decoded_stained_glass_ward"])

    def testVictorMerchantUsesTheTrackedWardAfterHandleRefreshAndRetainsOtherScrollLoot(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from tests.test_gameplay_route_dialogs import authoredFunction

        state = {"gold": 0, "flags": {}, "victor": "encounter_active"}
        handles = {
            name: {"__handle__": name}
            for name in (
                "player",
                "world",
                "game",
                "handler",
                "market",
                "life",
                "mana",
                "ward",
                "loot-scroll",
                "portal",
                "starter",
                "quest",
            )
        }
        items = {
            "life": "LifePotion",
            "mana": "ManaPotion",
            "ward": "Scroll",
            "loot-scroll": "Scroll",
            "portal": "TownPortalScroll",
            "starter": "Staff",
            "quest": "letterFromRolf",
        }
        owned, stock = {"portal", "starter", "quest", "loot-scroll"}, {"life", "mana"}
        sold, purchases = [], []
        equipped = {"0": handles["starter"]}
        native_player = SimpleNamespace(
            addGold=lambda value: state.update(gold=state["gold"] + value),
            healProc=Mock(),
            addItem=lambda identity: owned.add("ward") if identity == "Scroll" else self.fail(identity),
            incProperty=Mock(),
            setBoolProperty=lambda key, value: state["flags"].update({key: value}),
            addExp=Mock(),
        )
        market_object = object()
        gui = SimpleNamespace(showTrade=Mock())
        native_game = SimpleNamespace(getGuiHandler=lambda: gui)
        world = SimpleNamespace(
            getGame=lambda: native_game,
            getPlayer=lambda: native_player,
            getBoolProperty=lambda key: state["flags"].get(key, False),
            setBoolProperty=lambda key, value: state["flags"].update({key: value}),
        )
        native_game.getMap = lambda: world
        native_game.createObject = lambda identity: (
            market_object if identity == "victorMarket" else SimpleNamespace(getStates=lambda: [])
        )

        def claim_once(world, flag):
            if state["flags"].get(flag):
                return False
            state["flags"][flag] = True
            return True

        source = "res/maps/nouraajd/script.py"
        ward = authoredFunction(
            source, "decode_stained_glass_ward", class_id="BerenDialog", rewardSnapshot=Mock(), showRewardReceipt=Mock()
        )
        ward(SimpleNamespace(getGame=lambda: native_game, can_decode_stained_glass_ward=lambda: True))
        gooby = authoredFunction(
            source,
            "onComplete",
            class_id="MainQuest",
            claim_once=claim_once,
            rewardSnapshot=Mock(),
            showRewardReceipt=Mock(),
            MAIN_QUEST_GOLD_REWARD=200,
        )
        gooby(SimpleNamespace(getGame=lambda: native_game))
        quest_system = SimpleNamespace(
            get_state=lambda quest: state["victor"], mark_victor_good_end=lambda: state.update(victor="good_end")
        )
        clear_encounter = Mock()

        def clearEncounterFlow(game_map):
            clear_encounter(game_map)
            yield from ()

        rescued = authoredFunction(
            source,
            "trigger",
            class_id="CultLeaderQuestTrigger",
            _quest_system_from=lambda obj: quest_system,
            claim_once=claim_once,
            rewardSnapshot=Mock(),
            showRewardReceipt=Mock(),
            narrative=SimpleNamespace(victorResponse=lambda game: ""),
            clearVictorEncounterFlow=clearEncounterFlow,
        )
        rescued(SimpleNamespace(getGame=lambda: native_game), object(), object())
        clear_encounter.assert_called_once_with(world)
        gui.showTrade.assert_called_once_with(market_object)
        self.assertEqual(700, state["gold"])
        # Native names survive save/reload; MCP handles need not retain their original values.
        handles["ward"] = {"__handle__": "refreshed-ward"}

        def call(handle, method, *args):
            identity = next(name for name, current in handles.items() if current == handle)
            if method == "getStringProperty":
                return state["victor"]
            if method == "getBoolProperty":
                return state["flags"].get(args[0], False)
            if method == "getGuiHandler":
                return handles["handler"]
            if method == "getRequestedTradeMarket":
                return handles["market"]
            if method == "getTypeId":
                return "victorMarket" if identity == "market" else items[identity]
            if method == "getName":
                return "native-" + identity
            if method == "getItems":
                return [handles[key] for key in sorted(owned if identity == "player" else stock)]
            if method == "getEquipped":
                return dict(equipped)
            if method == "hasTag":
                return identity == "quest"
            if method == "getGold":
                return state["gold"]
            if method == "getBuyCost":
                self.assertEqual(handles["ward"], args[0])
                return 160
            if method == "getSellCost":
                self.assertEqual(handles["life"], args[0])
                return 800
            if method == "buyItem":
                self.assertEqual((handles["player"], handles["ward"]), args)
                owned.remove("ward")
                stock.add("ward")
                state["gold"] += 160
                sold.append("ward")
                return
            if method == "sellItem":
                self.assertEqual((handles["player"], handles["life"]), args)
                if "life" not in stock:
                    return False
                self.assertGreaterEqual(state["gold"], 800)
                stock.remove("life")
                owned.add("life")
                state["gold"] -= 800
                purchases.append("life")
                return True
            raise AssertionError((identity, method, args))

        fixture = SimpleNamespace(
            call=call,
            game=handles["game"],
            game_map=handles["world"],
            player=handles["player"],
            earned_ward_scroll_name="native-ward",
            marketTransactionState=lambda: {"context": "unchanged"},
        )
        for name in (
            "assertEqual",
            "assertTrue",
            "assertFalse",
            "assertNotIn",
            "assertIsNotNone",
            "assertGreaterEqual",
        ):
            setattr(fixture, name, getattr(self, name))
        self.assertEqual(handles["life"], OctobogzMcpWalkthroughTest.purchaseVictorLifePotionWithEarnedWard(fixture))
        self.assertEqual(60, state["gold"])
        self.assertEqual(["ward"], sold)
        self.assertEqual(["life"], purchases)
        self.assertEqual({"life", "portal", "starter", "quest", "loot-scroll"}, owned)
        self.assertEqual({"mana", "ward"}, stock)
        # Claim-first source callbacks cannot mint a second payout or replace the depleted market.
        gooby(SimpleNamespace(getGame=lambda: native_game))
        rescued(SimpleNamespace(getGame=lambda: native_game), object(), object())
        self.assertEqual(60, state["gold"])
        gui.showTrade.assert_called_once()

    def testSorcererEarnsVictorSuppliesBeforeInitialHuntPreparation(self):
        import ast
        import inspect
        import textwrap

        calls = []

        class PreparationRecorder(unittest.TestCase):
            game, game_map, player = "recorded-game", "recorded-map", "recorded-player"
            player_class = None
            prepareSorcererForHunt = OctobogzMcpWalkthroughTest.prepareSorcererForHunt

            def requireDecisionReplayExecutable(self):
                return "not-executed-by-this-source-regression"

            def resetMcpProfile(self, player_class):
                self.player_class = player_class

            def call(self, target, method, *args):
                if (target, method) == (self.game, "getGui"):
                    return None
                if (target, method) == (self.player, "countItems"):
                    return 0
                raise AssertionError((target, method, args))

            def dialog(self, name):
                return name

            def __getattr__(self, name):
                allowed = {
                    "restartMcpSession",
                    "startFreshHuntGame",
                    "snapshot",
                    "useOrdinaryCombatController",
                    "collectAuthoredRetreatScroll",
                    "walkTo",
                    "action",
                    "earnSorcererWardScroll",
                    "prepareThroughRolf",
                    "probeCoordinateReadCosts",
                    "prepareThroughCatacombs",
                    "ensureAuthoredHealingReadiness",
                    "prepareVictorHealingStock",
                    "prepareHealingStockAtAuthoredMarket",
                }
                if name not in allowed:
                    raise AttributeError(name)
                return lambda *args, **kwargs: calls.append((self.player_class, name))

        canonical = (
            OctobogzMcpWalkthroughTest.testWarriorAndSorcererFinishThreeRealEncountersWithPartialReloadAndRewardOnce
        )
        method = ast.parse(textwrap.dedent(inspect.getsource(canonical))).body[0]
        method.decorator_list = []
        loop = next(statement for statement in method.body if isinstance(statement, ast.For))
        context = next(statement for statement in loop.body if isinstance(statement, ast.With))
        preparation = next(
            index
            for index, statement in enumerate(context.body)
            if isinstance(statement, ast.If)
            and any(
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "ensureAuthoredHealingReadiness"
                for child in ast.walk(statement)
            )
        )
        context.body = context.body[: preparation + 1]
        method.body = method.body[: method.body.index(loop) + 1]
        namespace = {"authoredRegion": lambda name: (None, set())}
        exec(
            compile(
                ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[])), "canonical-source-prefix", "exec"
            ),
            namespace,
        )
        namespace[method.name](PreparationRecorder())
        sorcerer = [name for player_class, name in calls if player_class == "Sorcerer"]
        self.assertEqual(1, sorcerer.count("prepareVictorHealingStock"))
        self.assertLess(sorcerer.index("prepareThroughCatacombs"), sorcerer.index("prepareVictorHealingStock"))
        self.assertLess(sorcerer.index("prepareVictorHealingStock"), sorcerer.index("ensureAuthoredHealingReadiness"))
        preparation_indices = [
            index for index, name in enumerate(sorcerer) if name == "prepareHealingStockAtAuthoredMarket"
        ]
        self.assertEqual(2, len(preparation_indices))
        self.assertLess(preparation_indices[0], sorcerer.index("ensureAuthoredHealingReadiness"))
        self.assertGreater(preparation_indices[1], sorcerer.index("ensureAuthoredHealingReadiness"))
        self.assertNotIn(
            "prepareVictorHealingStock", [name for player_class, name in calls if player_class == "Warrior"]
        )

    def victorPreparationSequence(self, mode="success"):
        from types import SimpleNamespace
        from unittest.mock import Mock

        state = {
            "turn": 10,
            "coords": (58, 115, 0),
            "visited": 0,
            "opened": 0,
            "flags": {},
            "victor": "not_started",
            "alive": True,
            "leader_alive": True,
            "exp": 6000,
            "gold": 200,
            "receipt": "",
            "spawned": None,
            "history": [],
        }
        positions = {"nouraajdTavern": (48, 99, 0), "nouraajdTownHall": (43, 101, 0)}
        actions, visits = [], []
        handles = {name: {"__handle__": name} for name in ("player", "world", "game", "cultLeaderQuest", *positions)}

        def turn():
            state["turn"] += 1
            if state["victor"] == "encounter_active":
                elapsed = state["turn"] - state["spawned"]
                state["history"] = [f"Actual courtyard encounter {elapsed} completed."]
                if mode in ("defeat", "respawn"):
                    state.update(alive=mode == "respawn", receipt="actual defeat")
                elif mode == "timeout" and elapsed == 75:
                    state["victor"] = "bad_end"
                elif mode == "success" and elapsed == 2:
                    state.update(victor="good_end", leader_alive=False, gold=700, exp=6250)

        def call(handle, method, *args):
            identity = handle["__handle__"]
            if method == "createObject":
                return {"__handle__": args[0]}
            if method == "getTurn":
                return state["turn"]
            if method == "move":
                turn()
                return
            if method == "getGold":
                return state["gold"]
            if method == "getNumericProperty":
                if args[0] == "visited":
                    return state["visited"]
                if args[0] == "time_visited":
                    return state["opened"]
                if args[0] == "VICTOR_COURTYARD_TURN":
                    return state["spawned"]
                return state[args[0]]
            if method == "getStringProperty":
                if args[0] == "quest_state_victor":
                    return state["victor"]
                if args[0] == "combatHistory":
                    return json.dumps(state["history"])
                return state["receipt"]
            if method == "getBoolProperty":
                return state["flags"].get(args[0], False)
            if method == "isAlive":
                return state["leader_alive"] if identity == "cultLeaderQuest" else state["alive"]
            if method == "getObjectByName":
                return None if args[0] == "cultLeaderQuest" and not state["leader_alive"] else handles.get(args[0])
            if method == "checkQuests":
                self.assertEqual("good_end", state["victor"])
                return
            if method == "invokeCondition":
                return {
                    "asked_about_girl": state["flags"].get("ASKED_ABOUT_GIRL", False),
                    "can_discuss_victor_records": state["flags"].get("TALKED_TO_VICTOR", False)
                    and state["victor"] == "not_started",
                }.get(args[0], False)
            if method == "invokeAction":
                expected = "nouraajdTownHall" if identity == "townHallDialog" else "nouraajdTavern"
                self.assertEqual(positions[expected], state["coords"], "Actual dialogue actions cannot run remotely")
                actions.append(args[0])
                if args[0] == "asked_about_girl":
                    state["flags"]["ASKED_ABOUT_GIRL"] = True
                elif args[0] == "talked_to_victor":
                    self.assertEqual(2, state["visited"])
                    state["flags"]["TALKED_TO_VICTOR"] = True
                elif args[0] == "spawn_cultists":
                    self.assertTrue(state["flags"]["TALKED_TO_VICTOR"])
                    state.update(victor="encounter_active", spawned=state["turn"])
                else:
                    self.assertEqual("calmVictor", args[0])
                return
            raise AssertionError((identity, method, args))

        def walkTo(name):
            visits.append(name)
            state["coords"] = positions[name]
            if name == "nouraajdTavern":
                if state["visited"] == 0:
                    state.update(visited=1, opened=state["turn"])
                elif state["turn"] - state["opened"] > 50:
                    state["visited"] = 2

        def step(destination):
            self.assertEqual(1, sum(abs(a - b) for a, b in zip(destination, state["coords"])))
            state["coords"] = destination
            turn()

        fixture = SimpleNamespace(
            call=call,
            game=handles["game"],
            game_map=handles["world"],
            player=handles["player"],
            object=lambda name: handles[name],
            coords=lambda handle=None: state["coords"] if handle is None else positions[handle["__handle__"]],
            walkTo=walkTo,
            step=step,
            walkable={(49, 99, 0)},
            pump=Mock(),
            snapshot=lambda label: label,
            finishOriginalMainQuest=Mock(),
            dialog=lambda name: {"__handle__": name},
            questNames=lambda method: ["victorQuest"] if state["victor"] == "good_end" else [],
            purchaseVictorLifePotionWithEarnedWard=Mock(),
            reportCombatFailure=Mock(),
        )
        for name in (
            "assertEqual",
            "assertTrue",
            "assertFalse",
            "assertIsNotNone",
            "assertIsNone",
            "assertGreater",
            "assertLess",
            "assertIn",
            "fail",
        ):
            setattr(fixture, name, getattr(self, name))
        return fixture, state, actions, visits

    def testVictorPreparationUsesTheAuthoredDialogueGraphAfterActualVisitsAndNativeWaiting(self):
        fixture, state, actions, visits = self.victorPreparationSequence()
        OctobogzMcpWalkthroughTest.prepareVictorHealingStock(fixture)
        self.assertEqual(["nouraajdTavern", "nouraajdTavern", "nouraajdTownHall"], visits)
        self.assertEqual(["asked_about_girl", "calmVictor", "talked_to_victor", "spawn_cultists"], actions)
        self.assertEqual(2, state["turn"] - state["spawned"])
        self.assertEqual((43, 101, 0), state["coords"], "The actual targeting enemies approach the current town hall")
        fixture.purchaseVictorLifePotionWithEarnedWard.assert_called_once_with()

    def testVictorPreparationDoesNotBuyAfterDefeatOrTheRealDeadline(self):
        for mode in ("defeat", "timeout"):
            with self.subTest(mode=mode):
                fixture, state, _actions, _visits = self.victorPreparationSequence(mode)
                with self.assertRaises(AssertionError):
                    OctobogzMcpWalkthroughTest.prepareVictorHealingStock(fixture)
                self.assertLessEqual(state["turn"] - state["spawned"], 75)
                fixture.purchaseVictorLifePotionWithEarnedWard.assert_not_called()

    def testVictorPreparationRetainsBoundariesAndCompletedCombatWithoutAddingNativeTurns(self):
        fixture, state, _actions, _visits = self.victorPreparationSequence()
        OctobogzMcpWalkthroughTest.prepareVictorHealingStock(fixture)
        self.assertEqual(
            [
                "Victor preparation before tavern approach",
                "Victor preparation before spawning courtyard",
                "Victor preparation after spawning courtyard",
                "Victor preparation completed native combat",
                "Victor preparation completed native combat",
            ],
            [call.args[0] for call in fixture.reportCombatFailure.call_args_list],
        )
        self.assertEqual(2, state["turn"] - state["spawned"])
        fixture.purchaseVictorLifePotionWithEarnedWard.assert_called_once_with()

    def testVictorPreparationRetainsFailedTurnBeforeRejectingTheUnchangedDefeatReceipt(self):
        fixture, _state, _actions, _visits = self.victorPreparationSequence("respawn")
        events = []
        original_assertion = fixture.assertEqual

        def assertEqual(expected, actual, *args):
            if expected == "" and actual == "actual defeat":
                events.append("receipt assertion")
            return original_assertion(expected, actual, *args)

        fixture.assertEqual = assertEqual
        fixture.reportCombatFailure.side_effect = lambda stage, actors: events.append(stage)
        with self.assertRaisesRegex(AssertionError, "actual defeat"):
            OctobogzMcpWalkthroughTest.prepareVictorHealingStock(fixture)
        self.assertLess(events.index("Victor preparation failed native turn"), events.index("receipt assertion"))
        self.assertEqual(1, events.count("Victor preparation failed native turn"))
        fixture.purchaseVictorLifePotionWithEarnedWard.assert_not_called()

    def testVictorPreparationDiagnosticsCannotReplaceTheOriginalNativeFailure(self):
        fixture, _state, _actions, _visits = self.victorPreparationSequence("respawn")
        fixture.reportCombatFailure.side_effect = OSError("diagnostic storage unavailable")
        with self.assertRaisesRegex(AssertionError, "actual defeat"):
            OctobogzMcpWalkthroughTest.prepareVictorHealingStock(fixture)
        fixture.purchaseVictorLifePotionWithEarnedWard.assert_not_called()

    def testVictorPreparationUsesBoundedActualTraceEvenWhenConsecutiveCombatHistoryMatches(self):
        import contextlib
        import io
        from types import SimpleNamespace

        fixture, state, _actions, _visits = self.victorPreparationSequence()
        original_call = fixture.call
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "native.trace.jsonl"
            trace.write_text("old unrelated trace record\n" * 4000, encoding="utf-8")
            validator = SimpleNamespace(trace_path=trace, _combat_trace_seq=0)
            fixture._native_combat_validator = validator
            seq = 0

            def call(handle, method, *args):
                nonlocal seq
                result = original_call(handle, method, *args)
                if method == "move" and state["spawned"] is not None:
                    seq += 1
                    record = {
                        "seq": seq,
                        "event": "combat_finished",
                        "attacker": {"name": "cultist", "isPlayer": False},
                        "opponents": [{"name": "player", "isPlayer": True}],
                        "survivor": {"name": "player", "isPlayer": True},
                        "outcome": 2,
                    }
                    with trace.open("a", encoding="utf-8") as output:
                        output.write(json.dumps(record) + "\n")
                if method == "getStringProperty" and args == ("combatHistory",):
                    return '["The cultist is defeated."]'
                return result

            fixture.call = call
            fixture.pump.side_effect = lambda: setattr(validator, "_combat_trace_seq", seq)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                OctobogzMcpWalkthroughTest.prepareVictorHealingStock(fixture)
            self.assertEqual(
                2,
                sum(
                    call.args[0] == "Victor preparation completed native combat"
                    for call in fixture.reportCombatFailure.call_args_list
                ),
            )
            self.assertIn("'truncated': True", output.getvalue())
            self.assertIn("'byteLimit': 32768", output.getvalue())
            self.assertIn("'seq': 2", output.getvalue())
            self.assertLess(len(output.getvalue().encode("utf-8")), 150000)

    def testNativeLoggerIsOptInAndPassesTheExactFileArgument(self):
        import ast
        from types import SimpleNamespace

        root = Path(__file__).resolve().parents[1]
        tree = ast.parse((root / "test.py").read_text(encoding="utf-8"))
        city_cases = next(
            node.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "CITY_WALKTHROUGH_CASES" for target in node.targets)
        )
        owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "McpServerTest")
        method = next(
            node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "_start_stdio_mcp_process"
        )
        with tempfile.TemporaryDirectory() as temporary:
            namespace = {
                "CITY_WALKTHROUGH_CASES": ast.literal_eval(city_cases),
                "REPO_ROOT": Path(dialogue_mcp.__file__).resolve().parents[1],
                "TEST_OUTPUT_DIR": Path(temporary),
                "build_dir": root / "cmake-build-release",
                "build_config": "Release",
                "Path": Path,
                "os": os,
                "sys": sys,
            }
            exec(compile(ast.Module(body=[method], type_ignores=[]), "<exact-mcp-startup>", "exec"), namespace)
            commands = []

            def start(command, **kwargs):
                commands.append((command, kwargs))
                return SimpleNamespace()

            fixture = SimpleNamespace(assertTrue=self.assertTrue, _start_stdio_process=start)
            default = namespace[method.name](fixture)
            path = Path(temporary) / "nested" / "native log.txt"
            enabled = namespace[method.name](fixture, native_log_file=path)
            self.assertIsNone(default._native_log_file)
            self.assertEqual(path, enabled._native_log_file)
            self.assertTrue(path.parent.is_dir())
            self.assertIn("disabled", commands[0][0])
            self.assertNotIn("--native-log-file", commands[0][0])
            sink_index = commands[1][0].index("--native-log-sink")
            self.assertEqual(
                ["--native-log-sink", "file", "--native-log-file", str(path)],
                commands[1][0][sink_index : sink_index + 4],
            )
            self.assertEqual(commands[0][1], commands[1][1])
            self.assertIsNone(default._playtest_trace_path)
            self.assertIsNone(enabled._playtest_trace_path)
            self.assertNotIn("--test-seed", commands[0][0])
            self.assertNotIn("--test-seed", commands[1][0])
            for seed in (0, 0xFFFFFFFF):
                seeded = namespace[method.name](fixture, native_log_file=path, test_seed=seed)
                self.assertEqual(path, seeded._native_log_file)
                self.assertEqual(commands[1][0] + ["--test-seed", str(seed)], commands[-1][0])
                self.assertEqual(commands[1][1], commands[-1][1])
            count = len(commands)
            with self.assertRaisesRegex(ValueError, "fixture_seed or test_seed"):
                namespace[method.name](fixture, fixture_seed=100, test_seed=17)
            self.assertEqual(count, len(commands), "Conflicting seed paths cannot launch or seed a child")
            self.assertEqual({"candlekeep", "baldursGate"}, set(namespace["CITY_WALKTHROUGH_CASES"]))
            for map_name in namespace["CITY_WALKTHROUGH_CASES"]:
                with self.subTest(city_trace=map_name), patch.dict(os.environ, GAME_PLAYTEST_TRACE_RETAIN_RECENT="0"):
                    trace_name = "isolated-" + map_name
                    city = namespace[method.name](fixture, map_name, trace_name=trace_name, test_seed=17)
                    expected_trace = Path(temporary) / f"mcp_walkthrough_{trace_name}_trace.jsonl"
                    self.assertEqual(expected_trace, city._playtest_trace_path)
                    self.assertIsNone(city._native_log_file)
                    self.assertEqual(map_name, commands[-1][1]["map_name"])
                    environment = commands[-1][1]["env"]
                    self.assertEqual("1", environment["GAME_PLAYTEST_TRACE"])
                    self.assertEqual(str(expected_trace), environment["GAME_PLAYTEST_TRACE_FILE"])
                    self.assertEqual("1", environment["GAME_PLAYTEST_TRACE_RETAIN_RECENT"])
                    self.assertEqual("0", os.environ["GAME_PLAYTEST_TRACE_RETAIN_RECENT"])
                    self.assertEqual(["--test-seed", "17"], commands[-1][0][-2:])
                    self.assertNotIn("--fixture-seed", commands[-1][0])
                    self.assertNotIn("--native-log-file", commands[-1][0])

    def testNativeTailBoundsBothReadsAndPrintedBytesAndLines(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "native.log"
            for raw in (b"early\n" * 100 + b"last1\nlast2\n", b"\xff" * 100 + b"\nlast\n"):
                with self.subTest(raw=raw[-16:]):
                    path.write_bytes(raw)
                    tail = readNativeLogTail(path, max_bytes=32, max_lines=2)
                    self.assertEqual(raw, path.read_bytes())
                    self.assertEqual(len(raw), tail["fileBytes"])
                    self.assertLessEqual(tail["readBytes"], 32)
                    self.assertLessEqual(len(tail["text"].encode("utf-8")), 32)
                    self.assertLessEqual(len(tail["text"].splitlines()), 2)
                    self.assertTrue(tail["truncated"])
                    self.assertTrue(tail["text"].endswith("last2" if raw.endswith(b"last2\n") else "last"))
            for limits in ({"max_bytes": 0}, {"max_lines": 0}):
                with self.subTest(limits=limits), self.assertRaises(ValueError):
                    readNativeLogTail(path, **limits)

    def testFailureCapturesReadOnlyCombatAndActualLinkedEffectJson(self):
        import contextlib
        import io
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "native.log"
            path.write_text("actual effect applied\n", encoding="utf-8")
            calls = []

            def handle(session, actor, method, args, *, timeout):
                calls.append((method, args, timeout))
                with path.open("a", encoding="utf-8") as stream:
                    stream.write("snapshot getter noise\n" * 4096)
                return "recorded combat" if method == "getStringProperty" else 7

            def engine(session, name, args, *, timeout):
                calls.append((name, args, timeout))
                return json.dumps(
                    {"properties": {"name": args[0], "effects": [{"caster": "brood", "victim": "player"}]}}
                )

            fixture = SimpleNamespace(
                process=SimpleNamespace(poll=lambda: None),
                harness=SimpleNamespace(_mcp_handle_call=handle, _mcp_engine_call=engine),
                session={},
                game_map="map",
                player="player",
                native_log_path=path,
                mcp_profile_class="Sorcerer",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                OctobogzMcpWalkthroughTest.reportCombatFailure(fixture, "defeat brood", {"brood": "brood"})
            evidence = json.loads(path.with_suffix(".failure.jsonl").read_text(encoding="utf-8"))
            self.assertEqual("recorded combat", evidence["combatHistory"])
            self.assertEqual(7, evidence["combatRound"])
            self.assertEqual({"caster": "brood", "victim": "player"}, evidence["player"]["properties"]["effects"][0])
            self.assertEqual("brood", evidence["brood"]["properties"]["name"])
            self.assertEqual({"hpMax": 7, "manaMax": 7}, evidence["actorLimits"]["player"])
            self.assertEqual({"hpMax": 7, "manaMax": 7}, evidence["actorLimits"]["brood"])
            self.assertEqual(
                [
                    "getStringProperty",
                    "getStringProperty",
                    "getNumericProperty",
                    "getTurn",
                    "jsonify",
                    "getHpMax",
                    "getManaMax",
                    "jsonify",
                    "getHpMax",
                    "getManaMax",
                ],
                [entry[0] for entry in calls],
            )
            self.assertTrue(all(entry[2] == 5 for entry in calls))
            self.assertIn("actual effect applied", output.getvalue())
            self.assertNotIn("snapshot getter noise", output.getvalue())

    def testNativeTailSurvivesFailedDiagnosticRpc(self):
        import contextlib
        import io
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "native.log"
            path.write_text("last actual combat action\n", encoding="utf-8")

            def broken(*args, **kwargs):
                raise OSError("stdio unavailable")

            fixture = SimpleNamespace(
                process=SimpleNamespace(poll=lambda: None),
                harness=SimpleNamespace(_mcp_handle_call=broken),
                session={},
                game_map="map",
                native_log_path=path,
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                OctobogzMcpWalkthroughTest.reportCombatFailure(fixture, "defeat brood", {})
            evidence = json.loads(path.with_suffix(".failure.jsonl").read_text(encoding="utf-8"))
            self.assertEqual("OSError", evidence["diagnosticError"]["type"])
            self.assertIn("last actual combat action", output.getvalue())

    def testMovementStopsAtTheFirstDefeatBeforeAnotherMapTurn(self):
        from types import SimpleNamespace

        for mode in ("move-defeat", "move-dead", "pump-defeat", "turn-defeat", "success", "acknowledged-success"):
            with self.subTest(mode=mode):
                calls = []
                prior_receipt = "earlier acknowledged defeat" if mode == "acknowledged-success" else ""
                state = {"coords": (0, 0, 0), "receipt": prior_receipt, "alive": True, "turn": 7}
                pumps = []

                def pump():
                    pumps.append(len(pumps) + 1)
                    if mode == "pump-defeat" and len(pumps) == 1:
                        state["receipt"] = "first defeat"
                        state["coords"] = (0, 0, 0)

                def call(actor, method, *args):
                    calls.append((actor, method))
                    if method == "getStringProperty":
                        self.assertEqual(("uiDefeatReceipt",), args)
                        return state["receipt"]
                    if method == "getTile":
                        return "tile"
                    if method == "getBoolProperty":
                        self.assertEqual(("canStep",), args)
                        return True
                    if method == "moveTo":
                        state["coords"] = args
                        if mode == "move-defeat":
                            state["receipt"] = "first defeat"
                            state["coords"] = (0, 0, 0)
                        elif mode == "move-dead":
                            state["alive"] = False
                        return None
                    if method == "getTurn":
                        return state["turn"]
                    if method == "move":
                        state["turn"] += 1
                        if mode == "turn-defeat":
                            state["receipt"] = "first defeat"
                            state["coords"] = (0, 0, 0)
                        elif mode == "move-defeat":
                            state["receipt"] = "overwritten defeat"
                        return None
                    if method == "isAlive":
                        return state["alive"]
                    self.fail("Unexpected movement RPC: " + method)

                fixture = SimpleNamespace(
                    coords=lambda: state["coords"],
                    call=call,
                    player="player",
                    game_map="map",
                    assertEqual=self.assertEqual,
                    assertIsNotNone=self.assertIsNotNone,
                    assertTrue=self.assertTrue,
                    fail=self.fail,
                    snapshot=lambda stage: stage,
                    pump=pump,
                    movement_steps=0,
                )
                if mode in ("success", "acknowledged-success"):
                    self.assertEqual((1, 0, 0), OctobogzMcpWalkthroughTest.step(fixture, (1, 0, 0)))
                    self.assertEqual(1, fixture.movement_steps)
                else:
                    with self.assertRaisesRegex(
                        AssertionError,
                        "defeated during movement" if mode == "move-dead" else "lost authored combat and respawned",
                    ):
                        OctobogzMcpWalkthroughTest.step(fixture, (1, 0, 0))
                    self.assertEqual(0, fixture.movement_steps)
                self.assertEqual(
                    0 if mode.startswith("move-") or mode == "pump-defeat" else 1,
                    calls.count(("map", "move")),
                    "A failed move must not issue a turn that can overwrite its first defeat receipt",
                )
                self.assertEqual("first defeat" if "defeat" in mode else prior_receipt, state["receipt"])
                self.assertEqual(1 if mode.startswith("move-") or mode == "pump-defeat" else 2, len(pumps))

    def testDiagnosticFailurePreservesTheOriginalCombatException(self):
        from types import SimpleNamespace

        failure = AssertionError("original authored combat failure")
        calls = []

        def walk(name, *, allow_removed):
            calls.append((name, allow_removed))
            raise failure

        def diagnostic(*args):
            raise OSError("diagnostic output failed")

        fixture = SimpleNamespace(
            state=lambda: {"slots": {"brood": {"status": "living", "name": "actualBrood"}}},
            assertEqual=self.assertEqual,
            trackLivingHuntActors=lambda: None,
            livingActors=lambda: {"brood": "actualBrood"},
            snapshot=lambda stage: None,
            walkTo=walk,
            reportCombatFailure=diagnostic,
        )
        with self.assertRaises(AssertionError) as raised:
            OctobogzMcpWalkthroughTest.defeat(fixture, "brood")
        self.assertIs(failure, raised.exception)
        self.assertEqual([("actualBrood", True)], calls)

    def testPreparationFailureRetainsNativeTailAndPreservesItsOriginalAssertion(self):
        import contextlib
        import io
        from types import SimpleNamespace
        from unittest.mock import Mock

        for diagnostic_failure in (None, "rpc", "read", "print"):
            with self.subTest(diagnostic_failure=diagnostic_failure), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "native.log"
                path.write_text("last actual Alpha combat action\n", encoding="utf-8")
                failure = AssertionError("original stronger healing stock assertion")
                actions, diagnostics = [], []

                def brew():
                    actions.append("brew")

                def sell(preserve_ingredients=False, require_strong=False):
                    self.assertIs(True, preserve_ingredients)
                    self.assertIsInstance(require_strong, bool)
                    actions.append(("sell", preserve_ingredients, require_strong))
                    if require_strong or not preserve_ingredients:
                        raise failure

                def handle(*args, **kwargs):
                    if diagnostic_failure == "rpc":
                        raise OSError("diagnostic RPC failed")
                    return 7

                fixture = SimpleNamespace(
                    brewOwnedBasicLifePotions=brew,
                    sellWeakHealingStockAtAuthoredMarket=sell,
                    buyFiniteBasicIngredientsAtAuthoredMarket=lambda initial: actions.append(("buy", initial)),
                    snapshot=lambda stage: actions.append(("snapshot", stage)),
                    process=SimpleNamespace(poll=lambda: None),
                    harness=SimpleNamespace(
                        _mcp_handle_call=handle,
                        _mcp_engine_call=lambda *args, **kwargs: json.dumps({"properties": {"hp": 91}}),
                    ),
                    session={},
                    game_map="map",
                    player="player",
                    native_log_path=path,
                    mcp_profile_class="Sorcerer",
                    hunt_actors={"alpha": "actualAlpha", "brood": "actualBrood"},
                )

                def diagnostic(stage, actors):
                    diagnostics.append((stage, actors))
                    OctobogzMcpWalkthroughTest.reportCombatFailure(fixture, stage, actors)

                fixture.reportCombatFailure = diagnostic
                output = io.StringIO()
                with contextlib.ExitStack() as stack:
                    stack.enter_context(contextlib.redirect_stdout(output))
                    if diagnostic_failure == "read":
                        stack.enter_context(patch(__name__ + ".readNativeLogTail", side_effect=OSError("read failed")))
                    if diagnostic_failure == "print":
                        stack.enter_context(patch("builtins.print", side_effect=OSError("report failed")))
                    with self.assertRaises(AssertionError) as raised:
                        OctobogzMcpWalkthroughTest.prepareHealingStockAtAuthoredMarket(fixture, initial=False)
                self.assertIs(failure, raised.exception)
                self.assertEqual(
                    ["brew", ("sell", True, False), "brew", ("buy", False), "brew", ("sell", True, True)], actions
                )
                self.assertEqual([("healing preparation", fixture.hunt_actors)], diagnostics)
                if diagnostic_failure in (None, "rpc"):
                    self.assertIn("last actual Alpha combat action", output.getvalue())
                self.assertEqual("last actual Alpha combat action\n", path.read_text(encoding="utf-8"))

        actions = []
        fixture.brewOwnedBasicLifePotions = lambda: actions.append("brew")
        fixture.sellWeakHealingStockAtAuthoredMarket = lambda **kwargs: actions.append(("sell", kwargs))
        fixture.buyFiniteBasicIngredientsAtAuthoredMarket = lambda initial: actions.append(("buy", initial))
        fixture.snapshot = lambda stage: actions.append(("snapshot", stage))
        fixture.reportCombatFailure = Mock(side_effect=AssertionError("successful preparation must not diagnose"))
        OctobogzMcpWalkthroughTest.prepareHealingStockAtAuthoredMarket(fixture, initial=False)
        fixture.reportCombatFailure.assert_not_called()
        self.assertEqual(7, len(actions))
        self.assertEqual(
            [
                ("sell", {"preserve_ingredients": True}),
                ("sell", {"preserve_ingredients": True, "require_strong": True}),
            ],
            [action for action in actions if isinstance(action, tuple) and action[0] == "sell"],
        )

    def testRoadRecoveryFailureRetainsNativeTailAndPreservesItsOriginalTravelException(self):
        import contextlib
        import io
        from types import SimpleNamespace
        from unittest.mock import Mock

        for diagnostic_failure in (None, "rpc", "read", "print"):
            with self.subTest(diagnostic_failure=diagnostic_failure), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "actual-road-native.log"
                path.write_text("actual native road combat sentinel\n", encoding="utf-8")
                failure = RuntimeError("original actual road travel failure")
                diagnostics = []

                def handle(*args, **kwargs):
                    if diagnostic_failure == "rpc":
                        raise OSError("diagnostic RPC failed")
                    return 7

                fixture = SimpleNamespace(
                    livingActors=lambda: {"brood": "actualBrood"},
                    recoverBeforeRoadDeparture=lambda: None,
                    recoverOnRoadPair=Mock(side_effect=failure),
                    process=SimpleNamespace(poll=lambda: None),
                    harness=SimpleNamespace(
                        _mcp_handle_call=handle,
                        _mcp_engine_call=lambda *args, **kwargs: json.dumps({"properties": {"hp": 91}}),
                    ),
                    session={},
                    game_map="map",
                    player="player",
                    native_log_path=path,
                    mcp_profile_class="Sorcerer",
                    hunt_actors={"alpha": "actualAlpha", "brood": "actualBrood"},
                )

                def diagnostic(stage, actors):
                    diagnostics.append((stage, actors))
                    OctobogzMcpWalkthroughTest.reportCombatFailure(fixture, stage, actors)

                fixture.reportCombatFailure = diagnostic
                output = io.StringIO()
                with contextlib.ExitStack() as stack:
                    stack.enter_context(contextlib.redirect_stdout(output))
                    if diagnostic_failure == "read":
                        stack.enter_context(patch(__name__ + ".readNativeLogTail", side_effect=OSError("read failed")))
                    if diagnostic_failure == "print":
                        stack.enter_context(patch("builtins.print", side_effect=OSError("report failed")))
                    with self.assertRaises(RuntimeError) as raised:
                        OctobogzMcpWalkthroughTest.recoverOnAuthoredRoad(fixture)
                self.assertIs(failure, raised.exception)
                self.assertEqual([("hunt road recovery", fixture.hunt_actors)], diagnostics)
                if diagnostic_failure in (None, "rpc"):
                    self.assertIn("actual native road combat sentinel", output.getvalue())
                self.assertEqual("actual native road combat sentinel\n", path.read_text(encoding="utf-8"))

    def victorNaturalMerchantFixture(self, gold, *, sale_price=160, purchase_price=800, credited_sale=160):
        from types import SimpleNamespace

        names = (
            "game",
            "map",
            "player",
            "handler",
            "market",
            "life",
            "mana",
            "ward",
            "portal",
            "staff",
            "other-scroll",
        )
        handles = {name: {"__handle__": name} for name in names}
        types = {
            "life": "LifePotion",
            "mana": "ManaPotion",
            "ward": "Scroll",
            "portal": "TownPortalScroll",
            "staff": "Staff",
            "other-scroll": "Scroll",
        }
        state = {
            "gold": gold,
            "owned": {"ward", "portal", "staff", "other-scroll"},
            "stock": {"life", "mana"},
            "equipped": {"0": handles["staff"]},
            "operations": [],
        }

        def call(handle, method, *args):
            identity = handle["__handle__"]
            if method == "getStringProperty":
                return "good_end"
            if method == "getBoolProperty":
                return args[0] in {"VICTOR_REWARD_GRANTED", "decoded_stained_glass_ward"}
            if method == "getGuiHandler":
                return handles["handler"]
            if method == "getRequestedTradeMarket":
                return handles["market"]
            if method == "getTypeId":
                return "victorMarket" if identity == "market" else types[identity]
            if method == "getName":
                return "recorded-" + identity
            if method == "getItems":
                return [handles[key] for key in sorted(state["owned"] if identity == "player" else state["stock"])]
            if method == "getEquipped":
                return dict(state["equipped"])
            if method == "hasTag":
                return False
            if method == "getGold":
                return state["gold"]
            if method == "getBuyCost":
                self.assertEqual(handles["ward"], args[0])
                return sale_price
            if method == "getSellCost":
                self.assertEqual(handles["life"], args[0])
                return purchase_price
            if method == "buyItem":
                self.assertEqual((handles["player"], handles["ward"]), args)
                state["owned"].remove("ward")
                state["stock"].add("ward")
                state["gold"] += credited_sale
                state["operations"].append("sell-earned-ward")
                return
            if method == "sellItem":
                self.assertEqual((handles["player"], handles["life"]), args)
                if "life" not in state["stock"]:
                    return False
                self.assertGreaterEqual(state["gold"], purchase_price)
                state["stock"].remove("life")
                state["owned"].add("life")
                state["gold"] -= purchase_price
                state["operations"].append("buy-original-life")
                return True
            raise AssertionError((identity, method, args))

        fixture = SimpleNamespace(
            game=handles["game"],
            game_map=handles["map"],
            player=handles["player"],
            call=call,
            earned_ward_scroll_name="recorded-ward",
            marketTransactionState=lambda: ("unchanged",),
        )
        for name in (
            "assertEqual",
            "assertTrue",
            "assertFalse",
            "assertIsNotNone",
            "assertNotIn",
            "assertGreaterEqual",
        ):
            setattr(fixture, name, getattr(self, name))
        return fixture, state, handles

    def testVictorTradePreservesEarlierEarningsAndOriginalFiniteStock(self):
        for gold in (700, 701, 2640, 640):
            with self.subTest(gold=gold):
                fixture, state, handles = self.victorNaturalMerchantFixture(gold)
                life = OctobogzMcpWalkthroughTest.purchaseVictorLifePotionWithEarnedWard(fixture)
                self.assertEqual(handles["life"], life)
                self.assertEqual(gold - 640, state["gold"])
                self.assertEqual({"life", "portal", "staff", "other-scroll"}, state["owned"])
                self.assertEqual({"mana", "ward"}, state["stock"])
                self.assertEqual({"0": handles["staff"]}, state["equipped"])
                self.assertEqual(["sell-earned-ward", "buy-original-life"], state["operations"])
                with self.assertRaises(AssertionError):
                    OctobogzMcpWalkthroughTest.purchaseVictorLifePotionWithEarnedWard(fixture)
                self.assertEqual(gold - 640, state["gold"])
                self.assertEqual(["sell-earned-ward", "buy-original-life"], state["operations"])

    def testVictorTradeRejectsChangedPricesAndPartialTransactions(self):
        for options in ({"sale_price": 159}, {"purchase_price": 799}, {"gold": 639}):
            with self.subTest(options=options):
                fixture, state, _ = self.victorNaturalMerchantFixture(**({"gold": 700} | options))
                before = (state["gold"], set(state["owned"]), set(state["stock"]))
                with self.assertRaises(AssertionError):
                    OctobogzMcpWalkthroughTest.purchaseVictorLifePotionWithEarnedWard(fixture)
                self.assertEqual(before, (state["gold"], state["owned"], state["stock"]))
                self.assertEqual([], state["operations"])
        fixture, state, _ = self.victorNaturalMerchantFixture(701, credited_sale=159)
        with self.assertRaises(AssertionError):
            OctobogzMcpWalkthroughTest.purchaseVictorLifePotionWithEarnedWard(fixture)
        self.assertEqual(["sell-earned-ward"], state["operations"])
        self.assertNotIn("life", state["owned"])

    def testVictorPreparationAcceptsEarlierEarningsAfterTheActualMainQuestStep(self):
        import ast
        import inspect
        import textwrap
        from types import SimpleNamespace

        method = ast.parse(
            textwrap.dedent(inspect.getsource(OctobogzMcpWalkthroughTest.prepareVictorHealingStock))
        ).body[0]
        boundary = next(index for index, statement in enumerate(method.body) if isinstance(statement, ast.ClassDef))
        method.body = [statement for statement in method.body[:boundary] if not isinstance(statement, ast.ImportFrom)]
        namespace = {}
        exec(
            compile(
                ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[])), "victor-source-prefix", "exec"
            ),
            namespace,
        )
        for earlier_gold in (0, 1, 1940):
            with self.subTest(earlier_gold=earlier_gold):
                state = {"gold": earlier_gold, "calls": 0}

                def finish():
                    state["gold"] += 200
                    state["calls"] += 1

                fixture = SimpleNamespace(
                    finishOriginalMainQuest=finish,
                    player="player",
                    call=lambda *args: state["gold"],
                    assertEqual=self.assertEqual,
                )
                namespace[method.name](fixture)
                self.assertEqual(1, state["calls"])
                self.assertEqual(earlier_gold + 200, state["gold"])

    def testExhaustedReadinessReportsExistingOwnedStockAndContextWithoutExtraInventoryReads(self):
        from unittest.mock import Mock

        walker, state, items, *_ = self.authoredReadinessFixture(strong=8, foes=0)
        walker.mcp_profile_class = "Sorcerer"
        original_call = walker.call
        scalar_calls = []

        def call(handle, method, *args):
            if handle == "player" and method in ("getMana", "getManaMax", "getHp", "getHpMax"):
                scalar_calls.append(method)
                return {"getMana": 17, "getManaMax": 16, "getHp": 91, "getHpMax": 91}[method]
            return original_call(handle, method, *args)

        walker.call = call
        walker.engine = Mock(wraps=walker.engine)
        original_assert = walker.assertTrue
        original_failures = []

        def assert_true(value, message=None):
            try:
                original_assert(value, message)
            except AssertionError as error:
                original_failures.append(error)
                raise

        walker.assertTrue = assert_true
        with patch("builtins.print") as output, self.assertRaises(AssertionError) as raised:
            walker.ensureAuthoredHealingReadiness(initial=False)
        self.assertIs(original_failures[-1], raised.exception)
        reports = [
            call.args[1] for call in output.call_args_list if call.args[0] == "MCP hunt healing readiness failure"
        ]
        self.assertEqual(1, len(reports), "The exhausted readiness assertion must retain failure-only accounting")
        report = reports[0]
        self.assertEqual(
            (False, 10, 8, 0, 1600),
            tuple(report[key] for key in ("initial", "target", "strong", "brewable", "goldAtInventoryRead")),
        )
        self.assertEqual(
            (0, 18, 2, 20, 0, 0),
            tuple(
                report[key]
                for key in (
                    "fights",
                    "fightBudget",
                    "conversions",
                    "conversionLimit",
                    "frozenActorCount",
                    "livingCandidateCount",
                )
            ),
        )
        self.assertEqual(set(items), {item["name"] for item in report["ownedHealing"]})
        self.assertEqual(8, report["ownedHealingCount"])
        self.assertEqual((17, 16), (report["getMana"], report["getManaMax"]))
        self.assertEqual(["getMana", "getManaMax", "getHp", "getHpMax"], scalar_calls)
        self.assertEqual(2, walker.engine.call_count, "Diagnostics must reuse the two existing inventory snapshots")
        self.assertEqual(0, state["fights"])
        walker.walkTo.assert_not_called()

    def testReadinessDiagnosticErrorsPreserveTheOriginalFailureAndSuccessDoesNotDiagnose(self):
        from unittest.mock import Mock

        for mode in ("scalar", "print", "helper"):
            with self.subTest(mode=mode):
                walker, *_ = self.authoredReadinessFixture(strong=8, foes=0)
                failure = AssertionError("original exhausted authored readiness assertion")
                original_assert = walker.assertTrue

                def assert_true(value, message=None):
                    if (
                        isinstance(message, tuple)
                        and message[0] == "Finite living authored Pritz exhausted before healing readiness"
                    ):
                        raise failure
                    return original_assert(value, message)

                walker.assertTrue = assert_true
                original_call = walker.call

                def call(handle, method, *args):
                    if method in ("getMana", "getManaMax", "getHp", "getHpMax"):
                        if mode == "scalar":
                            raise OSError("diagnostic scalar unavailable")
                        return 91
                    return original_call(handle, method, *args)

                walker.call = call
                if mode == "helper":
                    walker.reportAuthoredHealingReadinessFailure = Mock(side_effect=OSError("diagnostic unavailable"))

                def print_report(*args, **kwargs):
                    if args[0] == "MCP hunt healing readiness failure" and mode == "print":
                        raise OSError("diagnostic output unavailable")

                with patch("builtins.print", side_effect=print_report), self.assertRaises(AssertionError) as raised:
                    walker.ensureAuthoredHealingReadiness(initial=False)
                self.assertIs(failure, raised.exception)
                if mode == "helper":
                    walker.reportAuthoredHealingReadinessFailure.assert_called_once()
        for initial, strong in ((True, 13), (False, 10)):
            walker, *_ = self.authoredReadinessFixture(strong=strong, foes=0)
            walker.reportAuthoredHealingReadinessFailure = Mock(side_effect=AssertionError("success must not diagnose"))
            with patch("builtins.print"):
                walker.ensureAuthoredHealingReadiness(initial=initial)
            walker.reportAuthoredHealingReadinessFailure.assert_not_called()

    def testFiniteOriginalHealingStockDiagnosticsRetainObservedQuotesAndBoundHistory(self):
        for lesser_count, gold, expected_skip, quotes in (
            (0, 1000, "incomplete original pair", None),
            (1, 100, "unaffordable", [400]),
            (1, 1000, "", [400]),
        ):
            with self.subTest(expected_skip=expected_skip):
                walker, owned, stocked, state, transactions = self.healingIngredientConservationFixture(
                    lesser_count=lesser_count
                )
                state["gold"] = gold
                walker.fundBasicIngredientsWithOwnedMana = lambda market, required_gold: 0
                with patch("builtins.print"):
                    bought = walker.buyFiniteBasicIngredientsAtAuthoredMarket(False)
                rows = getattr(walker, "healing_original_stock_receipts", [])
                self.assertEqual(1, len(rows), "Every finite-shop decision must retain its already-observed accounting")
                row = rows[0]
                self.assertEqual((expected_skip, quotes, gold), (row["skip"], row["quotes"], row["gold"]))
                self.assertEqual(["reservedThird"], row["availableOriginalNames"])
                self.assertEqual(["originalOne", "originalTwo"], row["purchasedNames"])
                self.assertEqual("reservedThird", row["reservedName"])
                self.assertEqual(not expected_skip, row["quotedPurchaseAttempt"])
                self.assertEqual(int(not expected_skip), bought)
                self.assertEqual(0 if expected_skip else 1, len(transactions))
                for index in range(6):
                    walker.rememberFiniteOriginalHealingStock(
                        {
                            "initial": False,
                            "needed": 2,
                            "gold": index,
                            "originalNames": ["x" * 300] * 30,
                            "purchasedNames": [],
                            "availableOriginalNames": [],
                        },
                        None,
                        "incomplete original pair",
                    )
                rows = walker.healing_original_stock_receipts
                self.assertEqual([2, 3, 4, 5], [row["gold"] for row in rows])
                self.assertTrue(
                    all(len(row["originalNames"]) == 16 and row["originalNamesCount"] == 30 for row in rows)
                )
                self.assertTrue(all(len(name) == 160 for row in rows for name in row["originalNames"]))

    def testOwnedManaFundingAcceptsFullOrValidExcessButNeverBelowMaximum(self):
        from tests.test_octobogz_hunt import OctobogzHuntTest

        projection = json.dumps({"SpicedBeer": {"class": "ManaPotion", "properties": {"singleUse": True}}})
        for mana, required_gold, expected_sales in ((174, 300, 0), (175, 300, 1), (176, 300, 1), (176, 200, 0)):
            with self.subTest(mana=mana, required_gold=required_gold):
                fixture = OctobogzHuntTest("runTest")
                walker, handles, inventory, stock, sold, gold = fixture.authoredMarketFixture()
                walker.fixture_properties["mana"] = mana
                market = walker.call(walker.object("market1"), "getObjectProperty", "market")
                original_inventory = list(inventory)
                original_state = walker.marketTransactionState()
                with patch("pathlib.Path.read_text", return_value=projection) as read_projection, patch(
                    "builtins.print"
                ):
                    result = walker.fundBasicIngredientsWithOwnedMana(market, required_gold)
                self.assertEqual(expected_sales, result)
                self.assertEqual([handles["mana"]] if expected_sales else [], sold)
                self.assertEqual(
                    200 + expected_sales * 320, gold[0], "Only the actual quoted owned item may fund the shortfall"
                )
                self.assertEqual([handles["mana"]] if expected_sales else [], stock)
                self.assertEqual(
                    [item for item in original_inventory if not expected_sales or item != handles["mana"]], inventory
                )
                self.assertEqual(
                    original_state,
                    walker.marketTransactionState(),
                    "Funding must not restore or consume native resources",
                )
                self.assertEqual(expected_sales, read_projection.call_count)
                self.assertEqual(mana, walker.fixture_properties["mana"])


if __name__ == "__main__":
    unittest.main()
