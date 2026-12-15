#!/usr/bin/env python3
"""Fast JSON and script consistency checks for game content.

The validator intentionally avoids importing ``game`` or ``_game`` so it can run
before the native extension is built.  It checks the content shapes that the
runtime loader currently accepts late or silently: missing refs, bad classes,
dialog links/actions, duplicate map object names, and literal script refs.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

JSON_DEPTH_LIMIT = 1024  # simdjson's default for CJson.
JSON_SCHEMA_STACK_RESERVE = 64
JSON_DIGIT_TABLE = bytes.maketrans(b"0123456789", b"0" * 10)
OBJECT_SCHEMA_KEYS = {"class", "ref", "properties"}
# Registered primitive-collection wrapper classes (see src/core/CCoreTypeRegistration.cpp). A property
# whose declared engine type is one of these may be authored either in the legacy schema-1 object-shape
# ({"class": "CListString", "properties": {"values": [...]}}) or in the current flattened shape (a bare
# JSON array for the list wrappers, a bare JSON object for the map wrappers). The validator accepts both.
PRIMITIVE_LIST_WRAPPER_CLASSES = {"CListInt", "CListString"}
PRIMITIVE_MAP_WRAPPER_CLASSES = {"CMapStringString", "CMapStringInt", "CMapIntString", "CMapIntInt"}
# Recognised kinds for an optional map.json top-level "assets" declaration. Each declared asset
# is a safe relative path under its own map directory; the kind documents how the entry resolves.
MAP_ASSET_KINDS = {"file", "directory", "animationRoot", "logicalId"}
# Player class/race profile config files and their allowed top-level profile keys. Profiles are
# data-only config entries (no "class"/"ref"), so the engine's config loader skips them; this
# validator gives them an explicit schema so malformed profiles are still caught.
PLAYER_CLASS_PROFILE_FILE = "classes.json"
PLAYER_RACE_PROFILE_FILE = "races.json"
PLAYER_CLASS_PROFILE_KEYS = {
    "profileKind",
    "label",
    "actions",
    "levelling",
    "statContribution",
    "startingEquipment",
}
PLAYER_RACE_PROFILE_KEYS = {"profileKind", "label", "baseStatContribution", "traits", "resistances", "visual"}
STARTING_EQUIPMENT_POLICIES = {"fixed", "none"}
SCRIPT_REF_CALLS = {"createObject", "addObjectByName"}
SCRIPT_ITEM_CALLS = {"addItem"}
SCRIPT_QUEST_CALLS = {"addQuest", "ensure_quest", "_ensure_quest", "_grant_quest", "grant_quest"}
SCRIPT_MAP_CALLS = {"changeMap"}
# Campaign scenario completion reporting (res/campaign.py). Map scripts declare
# the outcomes they can report in a literal CAMPAIGN_OUTCOMES tuple/list and
# report one via campaign.complete_scenario(game, outcome, fallback_map=...);
# campaign manifests under res/campaigns/ route outcomes to follow-up scenarios.
SCRIPT_CAMPAIGN_COMPLETE_CALLS = {"complete_scenario"}
SCRIPT_CAMPAIGN_OUTCOMES_CONSTANT = "CAMPAIGN_OUTCOMES"
SCRIPT_CAMPAIGN_FALLBACK_KEYWORD = "fallback_map"
CAMPAIGNS_DIR_NAME = "campaigns"
CAMPAIGN_MANIFEST_NAME = "campaign.json"
CAMPAIGN_FORMAT = "fall-of-nouraajd-campaign"
CAMPAIGN_SCHEMA_VERSION = 1
CAMPAIGN_MANIFEST_REQUIRED_KEYS = {"format", "schemaVersion", "campaignId", "title", "start", "scenarios"}
CAMPAIGN_MANIFEST_KEYS = CAMPAIGN_MANIFEST_REQUIRED_KEYS | {"description", "completionText", "artwork"}
CAMPAIGN_SCENARIO_REQUIRED_KEYS = {"map", "title", "briefing", "next"}
CAMPAIGN_SCENARIO_KEYS = CAMPAIGN_SCENARIO_REQUIRED_KEYS | {"epilogue", "carryover", "artwork"}
CAMPAIGN_CARRYOVER_GOLD_MAX = "gold_max"
CAMPAIGN_CARRYOVER_ITEM_KEYS = ("items_allow", "items_deny")
CAMPAIGN_CARRYOVER_KEYS = {CAMPAIGN_CARRYOVER_GOLD_MAX, *CAMPAIGN_CARRYOVER_ITEM_KEYS}
SCRIPT_OBJECT_NAME_CALLS = {"getObjectByName", "removeObjectByName"}
SCRIPT_PROPERTY_READ_CALLS = {"getBoolProperty", "getNumericProperty", "getStringProperty"}
SCRIPT_PROPERTY_WRITE_CALLS = {"setBoolProperty", "setNumericProperty", "setStringProperty", "incProperty"}
SCRIPT_BOOL_PROPERTY_METHODS = {"getBoolProperty", "setBoolProperty"}
SCRIPT_PROPERTY_CLAIM_CALLS = {"claim_once"}
SCRIPT_PROPERTY_DEFAULT_WRITE_CALLS = {
    "_set_bool_property_default": "setBoolProperty",
    "_set_numeric_property_default": "setNumericProperty",
    "set_bool_property_default": "setBoolProperty",
    "set_numeric_property_default": "setNumericProperty",
}
KNOWN_EVENT_NAMES = {
    "onCreate",
    "onDestroy",
    "onEnter",
    "onEquip",
    "onLeave",
    "onTurn",
    "onUnequip",
    "onUse",
}
BUILTIN_CLASSES = {
    "CArmor",
    "CBelt",
    "CBoots",
    "CBuilding",
    "CController",
    "CCreature",
    "CDialog",
    "CDialogOption",
    "CDialogState",
    "CEffect",
    "CEvent",
    "CFightController",
    "CGameObject",
    "CGloves",
    "CGroundController",
    "CHelmet",
    "CInteraction",
    "CItem",
    "CMapObject",
    "CMarket",
    "CMonsterFightController",
    "CNpcRandomController",
    "CPants",
    "CPlayer",
    "CPlayerController",
    "CPlayerFightController",
    "CPotion",
    "CQuest",
    "CRandomController",
    "CRangeController",
    "CScroll",
    "CScript",
    "CShield",
    "CSmallWeapon",
    "CStats",
    "CTargetController",
    "CTile",
    "CTrigger",
    "CWeapon",
}
REVIEWED_DYNAMIC_PROPERTIES = {
    # "race" is the CCreatureRace archetype reference reviewed by
    # _validate_creature_race_reference (EPIC_06/STORY_01/SUBSTORY_01); it is accepted
    # as a known dynamic property so its resolution is checked rather than rejected as
    # an unknown property.
    "CCreature": {"class", "race"},
    "CDialogState": {"condition"},
    "CScroll": {"singleUse"},
}
REVIEWED_DYNAMIC_PROPERTY_TYPES = {
    # These properties are read through CGameObject's typed dynamic accessors by
    # the common panel layout and dialogue renderer. Keep their scope and types
    # explicit; unrelated objects and misspelled names must still be rejected.
    # Map turns read simulationRegion on every CMapObject; city actor provenance,
    # ownership and phase policies use typed CCreature dynamic accessors. These
    # exact names are reviewed metadata, not an open source-property namespace.
    "CMapObject": {"simulationRegion": "std::string"},
    "CCreature": {
        "sourceActor": "std::string",
        "sourceArea": "std::string",
        "sourceCreature": "std::string",
        "sourceDialogue": "std::string",
        "sourceInventory": "std::string",
        "sourceItemSlots": "std::string",
        "sourceKillXp": "int",
        "sourceAllegiance": "int",
        "sourceSchedule": "int",
        "sourceScheduleRaw": "std::string",
        "phaseMin": "int",
        "phaseMax": "int",
        "sourceSpawnFact": "std::string",
        "sourceDisguise": "std::string",
        "pendingTreasure": "std::string",
        "sourceStore": "std::string",
        "custodyRole": "std::string",
        "patrolArea": "std::string",
        "sourceDepartureScript": "std::string",
        "sourceGameNpc": "std::string",
        "sourceOriginalArea": "std::string",
        "sourceOriginalPosition": "std::string",
        "sourceAdaptation": "std::string",
    },
    "CGameGraphicsObject": {
        "uiGroup": "std::string",
        "uiHeading": "bool",
        "uiFooter": "bool",
        "uiTab": "bool",
        "uiFooterGroup": "std::string",
        "uiOrder": "int",
    },
    "CDialog": {"speaker": "std::string", "questIds": "std::string"},
    "CDialogState": {"speaker": "std::string"},
    "CDialogOption": {
        "actionLabel": "std::string",
        "afterCondition": "std::string",
        "afterStateId": "std::string",
        "consequential": "bool",
    },
}
REVIEWED_DYNAMIC_PROPERTY_PREFIXES = {
    "CGameObject": ("campaign_", "plugin_", "quest_state_"),
}
PYTHON_REGISTRATION_DECORATORS = {"register", "trigger"}
TYPE_REGISTRATION_EXCLUSIONS_PATH = Path("scripts/type_registration_exclusions.json")

# Reflective dialog action/condition dispatch fails closed at runtime
# (res/game.py CDialog._get_public_callback): a config-driven callback name is
# rejected unless it is a public identifier that is not the dispatch entry point
# itself. Names rejected here would silently no-op (actions) or evaluate to false
# (conditions, hiding a guarded option) at runtime, so flag them at validation
# time instead of letting authors ship a callback that can never fire.
DIALOG_CALLBACK_DISPATCH_METHODS = {"invokeAction", "invokeCondition"}

# Creature archetype naming and compatibility policy (EPIC_01/STORY_03/SUBSTORY_04).
# Race template ids end with "Race", class template ids end with "Class", and the
# class reference is carried by the JSON property "creatureClass" -- never the bare
# "class" key, which is reserved as the object-constructor key.
CREATURE_RACES_CONFIG = "creature_races.json"
CREATURE_CLASSES_CONFIG = "creature_classes.json"
CREATURE_RACE_ID_SUFFIX = "Race"
CREATURE_CLASS_ID_SUFFIX = "Class"
CREATURE_CLASS_REFERENCE_PROPERTY = "creatureClass"
CREATURE_ARCHETYPE_ID_SUFFIXES = {
    CREATURE_RACES_CONFIG: CREATURE_RACE_ID_SUFFIX,
    CREATURE_CLASSES_CONFIG: CREATURE_CLASS_ID_SUFFIX,
}

# CCreatureClass.mainStat validation (EPIC_06/STORY_02/SUBSTORY_01).
# A creature class archetype names the stat it scales from via the "mainStat"
# property, which the engine resolves at runtime through CStats::getMainValue ->
# CStats::getNumericProperty(mainStat).  That lookup only succeeds when the value
# names one of CStats' numeric (int) metadata properties; a typo such as
# "strenght" would silently resolve to 0 main value at runtime.  The allowed names
# are derived from the live CStats metadata schema (the int-typed properties), never
# hard-coded, so the check stays in lockstep with src/core/CStats.h.  CCreatureClass
# configs do not exist on the current content, so this validator is forward-guarding
# and vacuously satisfied until such archetypes are authored.
CREATURE_CLASS_OBJECT_CLASS = "CCreatureClass"
CREATURE_CLASS_MAIN_STAT_PROPERTY = "mainStat"
MAIN_STAT_SCHEMA_CLASS = "CStats"
MAIN_STAT_NUMERIC_TYPE_TOKEN = "int"

# CCreatureClass action/levelling resolution policy (EPIC_06/STORY_02/SUBSTORY_02).
# A CCreatureClass definition grants interactions through two property blocks that
# the runtime loader resolves late: "actions" is a list of object nodes (each a
# ref or inline class) that must each resolve to a CInteraction, and "levelling" is
# a map from positive decimal levels in the engine's signed int range to
# CInteraction entries. A class must not grant the same effective action id twice
# (whether through "actions" or "levelling"), since a duplicate silently shadows the
# earlier grant at load time instead of being reported.
CREATURE_CLASS_CONSTRUCTOR_CLASS = "CCreatureClass"
CREATURE_CLASS_ACTIONS_PROPERTY = "actions"
CREATURE_LEVELLING_PROPERTY = "levelling"
MAX_UNLOCK_LEVEL = 2**31 - 1
INTERACTION_BASE_CLASS = "CInteraction"
# Explicit effect target routing (EPIC_06/STORY_01/SUBSTORY_03).  CInteraction routes
# its effect to the caster when "selfTarget" is true; a legacy compatibility fallback
# also routes a Buff-tagged effect to the caster even without selfTarget.  A caster-target
# ability must therefore declare selfTarget explicitly rather than lean on the tag, so the
# tag can go back to meaning only classification/stacking/UI/dispel.  This rule flags any
# interaction whose resolved effect carries the Buff tag but does not set selfTarget true.
INTERACTION_EFFECT_PROPERTY = "effect"
INTERACTION_SELF_TARGET_PROPERTY = "selfTarget"
EFFECT_TAGS_PROPERTY = "tags"
BUFF_EFFECT_TAG = "buff"

# CCreatureRace stat/action/type validation (EPIC_06/STORY_03/SUBSTORY_01).
# A CCreatureRace definition carries the per-race template fields the engine merges
# into a creature: "baseStats" is a CStats payload whose keys must each name a CStats
# metadata property (a typo such as "strenght" would be silently dropped at load
# time), "actions" is a list of object nodes that must each resolve to a CInteraction
# (the same resolution the class actions validator enforces), and "creatureType" /
# "subtypes" tag the race for type-driven lookups.  The type fields stay
# mechanically DATA-ONLY: "creatureType" must be a non-empty string that names a
# catalogued creature type (see the creature type catalog below) and every
# "subtypes" entry must be a non-empty string; no mechanical type semantics are
# invented.  The allowed baseStats keys are derived from the live CStats metadata
# schema so they stay in lockstep with src/core/CStats.h, and CInteraction
# resolution reuses the class-action helper.
CREATURE_RACE_CONSTRUCTOR_CLASS = "CCreatureRace"
CREATURE_RACE_BASE_STATS_PROPERTY = "baseStats"
CREATURE_RACE_ACTIONS_PROPERTY = "actions"
CREATURE_RACE_TYPE_PROPERTY = "creatureType"
CREATURE_RACE_SUBTYPES_PROPERTY = "subtypes"
CREATURE_RACE_STATS_SCHEMA_CLASS = "CStats"

# Creature type catalog (EPIC_08/STORY_01/SUBSTORY_01).
# "creatureType" strings were previously free-form data tags; they are now validated
# against a canonical catalog, res/config/creature_types.json, whose single
# "creatureTypeCatalog" entry maps every known type id to a short description.  This
# is a VALIDATION-ONLY promotion: no runtime mechanic (immunities, targeting, ...)
# reads the catalog and current combat behavior is unchanged -- the catalog is
# exactly the set of creatureType strings observed in current content, so validation
# passes by construction.  The membership check fails closed: a creatureType that
# cannot be checked because the catalog file is missing or malformed is reported
# rather than silently accepted.  Content that declares no creatureType does not
# require the catalog file (synthetic fixture repos stay valid), and the catalog
# file itself is schema-checked whenever it exists.  The catalog is data-only (no
# "class"/"ref"), so the engine's config loader skips it the same way it skips the
# player class/race profile files.
CREATURE_TYPES_CONFIG = "creature_types.json"
CREATURE_TYPE_CATALOG_ENTRY = "creatureTypeCatalog"
CREATURE_TYPE_CATALOG_KIND_KEY = "catalogKind"
CREATURE_TYPE_CATALOG_KIND = "creatureType"
CREATURE_TYPE_CATALOG_TYPES_KEY = "types"
CREATURE_TYPE_CATALOG_ENTRY_KEYS = {CREATURE_TYPE_CATALOG_KIND_KEY, CREATURE_TYPE_CATALOG_TYPES_KEY}
CREATURE_TYPE_DESCRIPTION_KEY = "description"

# Archetype-definition base classes (EPIC_06/STORY_04/SUBSTORY_02).
# CCreatureRace and CCreatureClass configs are *referenced definitions* (a race or
# class template carried by a creature via the "creatureClass"/race reference
# property), never actors that can be instantiated onto a map or spawned at
# runtime.  The future-mechanics metadata layers (EPIC_08) are referenced
# definitions in exactly the same sense: CCreatureTemplate overlays (carried via
# the "templates" set) and CCreatureClassTrack multiclass records (carried via the
# "classTracks" set) are registered as constructible CGameObjects but are never
# spawnable actors -- runtime createObject<CMapObject> on one returns null and the
# spawn is silently skipped.  Any config whose effective engine class is one of
# these -- or which is declared in the dedicated archetype config files -- must
# therefore be rejected when used as a concrete spawn target: map object types,
# map tile types, and createObject/addObjectByName script calls.
CREATURE_RACE_BASE_CLASS = "CCreatureRace"
CREATURE_CLASS_BASE_CLASS = "CCreatureClass"
CREATURE_TEMPLATE_BASE_CLASS = "CCreatureTemplate"
CREATURE_CLASS_TRACK_BASE_CLASS = "CCreatureClassTrack"
CREATURE_TEMPLATES_CONFIG = "creature_templates.json"
CREATURE_ARCHETYPE_BASE_CLASSES = (
    CREATURE_RACE_BASE_CLASS,
    CREATURE_CLASS_BASE_CLASS,
    CREATURE_TEMPLATE_BASE_CLASS,
    CREATURE_CLASS_TRACK_BASE_CLASS,
)
CREATURE_ARCHETYPE_DEFINITION_CONFIGS = (CREATURE_RACES_CONFIG, CREATURE_CLASSES_CONFIG, CREATURE_TEMPLATES_CONFIG)

# CCreature.creatureClass reference resolution policy (EPIC_06/STORY_01/SUBSTORY_02).
# A CCreature config carries its class template through the JSON *property*
# "creatureClass" (CREATURE_CLASS_REFERENCE_PROPERTY) -- never the top-level object
# constructor key "class".  That property value is itself an object node (a ref or
# inline class) that the runtime loader resolves late; it must resolve, through any
# ref/config chain, to a definition whose effective engine class is or inherits
# CCreatureClass.  A value that is not an object node (a wrong-typed scalar/array), a
# ref that does not resolve to a known config (missing), and an object that resolves
# to a non-CCreatureClass class (wrong type) are each reported distinctly with the
# exact "...properties.creatureClass" path.  No creature on current content sets this
# property, so the check is forward-guarding and vacuously satisfied until authored.

# CCreature.race resolution policy (EPIC_06/STORY_01/SUBSTORY_01).
# A creature names its race archetype via the "race" property, which the runtime
# loader resolves late through the same ref/config machinery as any object node: the
# value is an object node ({"ref": "<raceId>"} or an inline {"class": ...}) whose
# effective engine class must be -- or inherit from -- CCreatureRace.  A reference to
# an unknown id, to a config whose class is not a CCreatureRace, or a wrong-typed
# (non-object) "race" value would silently resolve to no/wrong race at load time, so
# each is reported here against the exact path (e.g. configId.properties.race.ref).
# CCreature configs do not declare a "race" property on current content, so this
# check is forward-guarding and vacuously satisfied until such configs are authored.
CREATURE_RACE_PROPERTY = "race"

# Player-selectable race label uniqueness (EPIC_06/STORY_03/SUBSTORY_02).
# At character creation res/game.py turns the player-selectable race templates into a
# label->id selection map exactly the way player_class_options builds the class map:
#   label = race.getStringProperty("label") or race_id
#   options[label] = race_id
# The map is keyed by the display label (falling back to the template id when the race
# carries no "label"), so two player-selectable races that resolve to the same label
# would silently collapse to a single entry -- the second id overwrites the first and a
# player picking that label can never reach the shadowed race.  This check enforces that
# every player-selectable CCreatureRace's resolved label-or-id key is unique.  Only races
# whose "playerSelectable" property resolves true participate; non-selectable races never
# enter the selection map, so their labels are free to collide.  No CCreatureRace configs
# exist on current content, so this is forward-guarding and vacuously satisfied today.
CREATURE_RACE_PLAYER_SELECTABLE_PROPERTY = "playerSelectable"
CREATURE_RACE_LABEL_PROPERTY = "label"

# Gooby quest runtime-name preservation (EPIC_05/STORY_03/SUBSTORY_02).
# The Gooby hunt depends on a fixed spawn/rename chain in the nouraajd map script:
# CaveTrigger spawns the template named GOOBY_TEMPLATE_NAME ("gooby") and immediately
# renames the runtime object to GOOBY_RUNTIME_NAME ("gooby1") via
# setStringProperty("name", "gooby1"); GoobyTrigger then fires onDestroy against the
# runtime name "gooby1" and marks the main quest "gooby_slain".  Both names are
# load-bearing constants that a template migration must NOT rename: if the template id
# changed, createObject would spawn nothing; if the runtime name changed, the onDestroy
# trigger and quest-completion flow could never recognize the slain creature.  This
# guard fires only on a map that participates in the chain -- one that spawns the
# "gooby" template or wires a trigger against the "gooby1" runtime name -- so unrelated
# maps and synthetic fixtures stay unaffected, but the real chain is asserted whole.
GOOBY_TEMPLATE_NAME = "gooby"
GOOBY_RUNTIME_NAME = "gooby1"

# Map-local creature override inventory (EPIC_01/STORY_01/SUBSTORY_02).
# Map config files reference creature templates via "ref" plus a "properties" block
# that overrides template behavior.  Any override touching one of these properties
# carries map-local behavior (Pritz controllers, quest-item carriers, npc dressing)
# that a later template migration must preserve rather than flatten.  The native
# CCreature template spells "stats" as the baseStats/levelStats pair and "labels"
# as the singular "label" key, so both spellings are watched here.
CREATURE_BASE_CLASS = "CCreature"
# Player vs monster classification (EPIC_01/STORY_01/SUBSTORY_04).
# CPlayer derives from CCreature in engine metadata (src/object/CPlayer.h:
# V_META(CPlayer, CCreature, ...)), so getAllSubTypes("CCreature") -- used by
# CRngHandler to build the random-encounter creature table -- enumerates player
# templates alongside true monsters.  Classification below is derived purely from
# that metadata inheritance lineage (never from template-id name strings): a
# template is a player when its resolved class inherits CPlayer, and a monster
# when it inherits CCreature but not CPlayer.  The player templates that leak into
# the CCreature enumeration are flagged so random-encounter code can explicitly
# exclude them.
PLAYER_BASE_CLASS = "CPlayer"
# Class-identity checks (EPIC_06/STORY_03/SUBSTORY_05).  Map scripts gate
# class-specific content on the player's class identity.  The migrated form
# reads the explicit CPlayer "playerClassId" property (getPlayerClassId());
# the legacy form compares the raw type id (getTypeId()).  getPlayerClassId()
# falls back to getTypeId() when playerClassId is unset, so a player's valid
# class ids are its explicit playerClassId (when present) and its config id.
PLAYER_CLASS_ID_PROPERTY = "playerClassId"
PLAYER_CLASS_ID_METHOD = "getPlayerClassId"
LEGACY_CLASS_ID_METHOD = "getTypeId"
CREATURE_OVERRIDE_PROPERTIES = (
    "baseStats",
    "levelStats",
    "stats",
    "actions",
    "controller",
    "fightController",
    "affiliation",
    "items",
    "equipped",
    "sw",
    "animation",
    "npc",
    "label",
    "labels",
)

# Amulet quest item/runtime actor preservation (EPIC_05/STORY_02/SUBSTORY_02).
# The amulet quest's thief carrier ("goblinThief") owns the quest item as
# *quest-instance inventory*: the map config attaches "preciousAmulet" through the
# carrier's "items" override, and the map script spawns that carrier at runtime
# (createObject("goblinThief")) under the fixed object name "amuletGoblin", which the
# completion path resolves via getObjectByName("amuletGoblin") to despawn the thief.
# A later archetype migration must keep "preciousAmulet" as instance inventory on the
# thief carrier rather than relocate it onto a shared GoblinRace/thief class template,
# and must keep the runtime actor name resolvable.  This guard therefore asserts, on
# any map that declares the AMULET_CARRIER_CONFIG, that the carrier's effective items
# still include AMULET_QUEST_ITEM (following ref inheritance) and that the script
# spawns the carrier under AMULET_RUNTIME_ACTOR_NAME as a name that getObjectByName can
# resolve.  Maps that do not declare the carrier are vacuously satisfied.  Identifiers
# are matched structurally against config/script content, never inferred from prose.
AMULET_CARRIER_CONFIG = "goblinThief"
AMULET_QUEST_ITEM = "preciousAmulet"
AMULET_RUNTIME_ACTOR_NAME = "amuletGoblin"
CREATURE_ITEMS_PROPERTY = "items"

# Required production archetype enforcement (EPIC_06/STORY_04/SUBSTORY_01).
# Once the archetype migration is declared complete, every production
# CCreature/CPlayer config must declare BOTH its race (CREATURE_RACE_PROPERTY) and
# its class (CREATURE_CLASS_REFERENCE_PROPERTY) reference properties so that no
# production creature can silently remain on the legacy path -- with the only
# permitted gaps being entries listed in an explicit reviewed exception manifest
# (intended for low-level test fixtures, each exempted by exact config path + key
# with a reason).  The migration is NOT complete on current content -- the archetype
# config files do not exist and essentially no production creature declares
# race/creatureClass yet -- so enforcement is gated behind ARCHETYPE_MIGRATION_COMPLETE
# and is fully inert (emits nothing) while that switch is False.  The standalone
# read-only report_unmigrated_creatures() inventory is unaffected and keeps working
# regardless of this switch.
ARCHETYPE_MIGRATION_COMPLETE = False
CREATURE_REQUIRED_ARCHETYPE_PROPERTIES = (
    CREATURE_RACE_PROPERTY,
    CREATURE_CLASS_REFERENCE_PROPERTY,
)


@dataclass(frozen=True)
class ValidationIssue:
    path: str
    location: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.location}: {self.message}"


@dataclass(frozen=True)
class ConfigEntry:
    key: str
    data: Any
    path: Path


@dataclass(frozen=True)
class CreatureOverride:
    path: str
    key: str
    location: str
    template: str
    properties: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "key": self.key,
            "location": self.location,
            "template": self.template,
            "properties": list(self.properties),
        }

    def __str__(self) -> str:
        return f"{self.path}: {self.location}: ref \"{self.template}\" overrides {', '.join(self.properties)}"


@dataclass(frozen=True)
class CreatureClassification:
    """Metadata-inheritance partition of CCreature templates into players vs monsters.

    Derived solely from engine class lineage (CPlayer derives from CCreature), not
    from template-id naming heuristics.  ``players_in_creature_enumeration`` lists the
    player templates that getAllSubTypes("CCreature") returns, so random-encounter
    code can explicitly exclude them.
    """

    player_templates: tuple[str, ...]
    monster_templates: tuple[str, ...]
    players_in_creature_enumeration: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "playerTemplates": list(self.player_templates),
            "monsterTemplates": list(self.monster_templates),
            "playersInCreatureEnumeration": list(self.players_in_creature_enumeration),
        }


@dataclass(frozen=True)
class UnmigratedCreature:
    """A production CCreature/CPlayer config still missing race/creatureClass migration.

    ``config_id`` is the global config key and ``path`` the file that declares it.
    ``missing`` is the sorted tuple of archetype reference properties absent from the
    config's ``properties`` block -- a subset of {"race", "creatureClass"}.  This is a
    purely informational report (it never emits validation issues or affects exit
    status); it drives one migration ticket per remaining creature family so a partial
    archetype migration cannot ship silently.
    """

    config_id: str
    path: str
    missing: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "configId": self.config_id,
            "path": self.path,
            "missing": list(self.missing),
        }

    def __str__(self) -> str:
        return f"{self.path}: {self.config_id}: missing {', '.join(self.missing)}"


@dataclass(frozen=True)
class LegacyClassCheck:
    """A legacy getTypeId()-based player class check pending migration.

    ``path`` is the script file, ``context`` the class/method location, ``lineno``
    the source line, and ``class_id`` the player class id compared against.  This
    is a purely informational migration report: it never emits validation issues
    or affects exit status, so existing ``getTypeId()`` class checks keep working
    during the compatibility phase while still being surfaced for migration to
    ``getPlayerClassId()``.
    """

    path: str
    context: str
    lineno: int
    class_id: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "context": self.context,
            "lineno": self.lineno,
            "classId": self.class_id,
        }

    def __str__(self) -> str:
        location = f"{self.context}:{self.lineno}" if self.context else f"line {self.lineno}"
        return f'{self.path}: {location}: getTypeId() == "{self.class_id}"'


@dataclass(frozen=True)
class RegistrationExclusionUse:
    path: str
    location: str
    reason: str


@dataclass(frozen=True)
class RegistrationExclusion:
    class_name: str
    reason: str
    owner_module: str
    allowed_uses: tuple[RegistrationExclusionUse, ...] = ()


@dataclass(frozen=True)
class CppMetadataProperty:
    owner_class: str
    name: str
    type_token: str


@dataclass
class ScriptCall:
    name: str
    value: str
    lineno: int
    context: str

    @property
    def location(self) -> str:
        call = f'{self.name}("{self.value}")'
        return f"{self.context}:{self.lineno} {call}" if self.context else f"line {self.lineno} {call}"


@dataclass(frozen=True)
class ScriptClassCheck:
    """A literal player class-identity comparison found in a map script.

    ``method`` is the class-id accessor being compared -- either the migrated
    ``getPlayerClassId`` or the legacy ``getTypeId`` -- and ``class_id`` is the
    string literal it is compared against.  ``receiver`` records the resolved
    receiver kind ("player" for player receivers) so legacy ``getTypeId`` checks
    can be scoped to player receivers, since ``getTypeId`` is a generic accessor
    that legitimately compares non-player objects.  Only literal comparisons in
    the script source are captured; nothing is inferred.
    """

    class_id: str
    method: str
    receiver: str
    lineno: int
    context: str

    @property
    def location(self) -> str:
        call = f'{self.method}() == "{self.class_id}"'
        return f"{self.context}:{self.lineno} {call}" if self.context else f"line {self.lineno} {call}"


@dataclass
class SpawnedCreature:
    """A creature template spawned at runtime via createObject/addObjectByName.

    ``template`` is the literal template id passed to the spawn call. ``runtime_name``
    is the post-spawn object name assigned through ``setStringProperty("name", ...)``
    when that name is a string literal, or ``None`` when the spawn stays anonymous or
    the name is computed (e.g. an f-string). These are recorded separately so the
    migration preserves both template ids and runtime names, which trigger validators
    special-case for runtime-spawned quest actors. Nothing here is inferred from design
    docs -- only literal values present in the script source are captured.
    """

    template: str
    spawn_call: str
    lineno: int
    context: str
    runtime_name: str | None = None

    @property
    def location(self) -> str:
        call = f'{self.spawn_call}("{self.template}")'
        return f"{self.context}:{self.lineno} {call}" if self.context else f"line {self.lineno} {call}"


@dataclass
class ScriptQuestStateUsage:
    storage_key: str | None = None
    default_state: str | None = None
    read_states: set[str] = field(default_factory=set)
    written_states: set[str] = field(default_factory=set)
    terminal_check_states: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class ScriptLegacyBoolFlag:
    name: str
    quest: str
    states: tuple[str, ...]
    excluded_states: tuple[str, ...]
    lineno: int
    context: str

    @property
    def location(self) -> str:
        call = f'LegacyBoolFlag("{self.name}")'
        return f"{self.context}:{self.lineno} {call}" if self.context else f"line {self.lineno} {call}"


@dataclass(frozen=True)
class ScriptPropertyAccess:
    owner: str
    access: str
    name: str
    method: str
    lineno: int
    context: str

    @property
    def location(self) -> str:
        call = f'{self.method}("{self.name}")'
        return f"{self.context}:{self.lineno} {call}" if self.context else f"line {self.lineno} {call}"


@dataclass(frozen=True)
class ArchetypeMigrationException:
    """A reviewed exemption from the required-production-archetype rule.

    ``path`` is the repo-relative config file (e.g. "res/config/test_fixtures.json")
    and ``key`` the exact top-level config id within it that is allowed to remain on
    the legacy path without declaring race/creatureClass.  ``reason`` documents why the
    exemption is acceptable -- intended for low-level test fixtures, never production
    creatures.  An entry only suppresses diagnostics for the creature whose path AND
    key match exactly, so a manifest entry can never blanket-exempt real content.
    """

    path: str
    key: str
    reason: str


# Reviewed exemptions from the required-production-archetype rule.  Empty by default:
# no production creature is exempt, and low-level test fixtures are added here only
# with an exact path/key and a reason.  Honored only while ARCHETYPE_MIGRATION_COMPLETE
# is True (and even then, only for the exact path+key listed).
ARCHETYPE_MIGRATION_EXCEPTIONS: tuple[ArchetypeMigrationException, ...] = ()


@dataclass(frozen=True)
class ScriptPropertyHygieneAllowance:
    path: str
    owner: str
    name: str
    reason: str


SCRIPT_PROPERTY_HYGIENE_ALLOWLIST = (
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_poisonCured",
        reason="cityClock.questDefinitions effects.flags writes this cure outcome through applyEffects.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_palaceCleared",
        reason="cityClock.questDefinitions effects.flags writes this outcome; actor and relocation JSON consume it.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_cityInterludeReady",
        reason="cityClock.questDefinitions effects.flags enables the authored interlude.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_eltanCarried",
        reason="cityClock.questDefinitions effects.flags records the carried Eltan outcome.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_eltanSafe",
        reason="cityClock.questDefinitions effects.flags records the rescued Eltan outcome.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_quayleAtGate",
        reason="cityClock.actorDefinitions requiresFlag consumes this explicit boundary-encounter choice.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_eldothJoined",
        reason="cityClock.actorDefinitions requiresFlag consumes the selected outside-history choice.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_aldethSaved",
        reason="cityClock.actorDefinitions requiresFlag consumes the selected outside-history choice.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_narlenWarning",
        reason="cityClock.relocationDefinitions conditions.flags/absentFlags consumes this warning outcome.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_fugitive",
        reason="Serialized interlude state; cityClock.questDefinitions effects.flags clears it after the palace.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_partyPoisoned",
        reason="Serialized poison state; cityClock.questDefinitions effects.flags sets it before the cure clears it.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFlag_guardsAlerted",
        reason="Saved watch telemetry observed by the failed-theft MCP route outside the map script.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityAlliedCombat",
        reason="src/handler/CFightHandler.cpp configured_allies reads this map opt-in flag.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/baldursGate/script.py",
        owner="map",
        name="plugin_cityFixedLoot",
        reason="src/handler/CFightHandler.cpp defeatedCreatureAsync reads this map opt-in flag.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/nouraajd/script.py",
        owner="player",
        name="CAN_CRAFT_SCROLLS",
        reason="Crafting recipes read this player compatibility flag through unlockFlag configuration.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/nouraajd/script.py",
        owner="player",
        name="CAN_BREW_GREATER_POTIONS",
        reason="Crafting recipes read this player compatibility flag through unlockFlag configuration.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/ninemarches/script.py",
        owner="map",
        name="CAN_CRAFT_SCROLLS",
        reason="Crafting recipes read this map flag through unlockFlag configuration.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/multilevel/script.py",
        owner="map",
        name="used_stairs_up",
        reason="Walkthrough and MCP validation read this map telemetry flag outside map script source.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/multilevel/script.py",
        owner="map",
        name="used_stairs_down",
        reason="Walkthrough and MCP validation read this map telemetry flag outside map script source.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/multilevel/script.py",
        owner="map",
        name="visited_multilevel_start",
        reason="Map entry marker is intentionally externally observable instead of read by map script source.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/ritual/script.py",
        owner="map",
        name="ritual_started",
        reason="Walkthrough and MCP validation read this progression flag outside map script source.",
    ),
    ScriptPropertyHygieneAllowance(
        path="res/maps/siege/script.py",
        owner="map",
        name="campaign_completed",
        reason="Campaign completion marker is intentionally externally observable after quest completion.",
    ),
)


@dataclass
class ScriptInfo:
    path: Path
    classes: set[str] = field(default_factory=set)
    registered_classes: set[str] = field(default_factory=set)
    class_bases: dict[str, tuple[str, ...]] = field(default_factory=dict)
    methods_by_class: dict[str, set[str]] = field(default_factory=dict)
    class_quest_constants: dict[str, ast.AST] = field(default_factory=dict)
    class_quest_grant_methods: dict[str, set[str]] = field(default_factory=dict)
    calls: list[ScriptCall] = field(default_factory=list)
    quest_grants: list[ScriptCall] = field(default_factory=list)
    quest_states: dict[str, ScriptQuestStateUsage] = field(default_factory=dict)
    legacy_bool_flags: list[ScriptLegacyBoolFlag] = field(default_factory=list)
    property_reads: list[ScriptPropertyAccess] = field(default_factory=list)
    property_writes: list[ScriptPropertyAccess] = field(default_factory=list)
    trigger_targets: list[ScriptCall] = field(default_factory=list)
    named_objects: set[str] = field(default_factory=set)
    spawns_city_actors: bool = False
    reads_city_outcomes: bool = False
    spawned_creatures: list[SpawnedCreature] = field(default_factory=list)
    class_checks: list[ScriptClassCheck] = field(default_factory=list)
    # None = the script declares no CAMPAIGN_OUTCOMES constant at all.
    campaign_outcomes: set[str] | None = None
    campaign_outcome_invalid_lines: list[int] = field(default_factory=list)
    campaign_completions: list[ScriptCall] = field(default_factory=list)
    campaign_completion_invalid_lines: list[int] = field(default_factory=list)
    campaign_fallbacks: list[ScriptCall] = field(default_factory=list)
    campaign_fallback_invalid_lines: list[int] = field(default_factory=list)


@dataclass
class MapContext:
    name: str
    directory: Path
    map_path: Path
    map_data: dict[str, Any]
    config_entries: dict[str, ConfigEntry]
    config_files: dict[Path, Any]
    script_info: ScriptInfo | None
    placed_names: set[str] = field(default_factory=set)


@dataclass
class CampaignContext:
    name: str
    directory: Path
    manifest_path: Path
    data: dict[str, Any]


class ScriptAnalyzer(ast.NodeVisitor):
    def __init__(self, path: Path) -> None:
        self.info = ScriptInfo(path=path)
        self._class_stack: list[str] = []
        self._function_stack: list[str] = []
        self._state_alias_stack: list[dict[str, str]] = []
        self._string_values_stack: list[dict[str, set[str]]] = []
        # A conditional template alias can create several known templates. Retain
        # its branch predicates so a literal name attaches only to matching choices.
        self._spawn_vars_stack: list[dict[str, list[SpawnedCreature]]] = []
        self._string_choices_stack: list[dict[str, list[tuple[str, tuple[tuple[str, bool], ...]]]]] = []
        self._spawn_guards: dict[int, tuple[tuple[str, bool], ...]] = {}
        self._branch_guards: list[tuple[str, bool]] = []
        self._receiver_helpers_stack: list[dict[str, str]] = [{}]

    def visit_ClassDef(self, node: ast.ClassDef) -> Any:
        self.info.classes.add(node.name)
        base_names = tuple(base_name for base in node.bases if (base_name := python_base_class_name(base)))
        if base_names:
            self.info.class_bases[node.name] = base_names
        if any(is_python_registration_decorator(decorator) for decorator in node.decorator_list):
            self.info.registered_classes.add(node.name)
        self.info.methods_by_class.setdefault(node.name, set())
        self._class_stack.append(node.name)
        for child in node.body:
            if isinstance(child, (ast.Assign, ast.AnnAssign)) and child.value is not None:
                if any(isinstance(target, ast.Name) and target.id == "QUEST" for target in assignment_targets(child)):
                    self.info.class_quest_constants[node.name] = child.value
            self.visit(child)
        self._class_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> Any:
        body = node.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            body = body[1:]
        if not self._class_stack and len(body) == 1 and isinstance(body[0], ast.Return):
            owner = self._receiver_kind(body[0].value)
            if owner != "unknown":
                self._receiver_helpers_stack[-1][node.name] = owner
        self._receiver_helpers_stack.append({})
        if self._class_stack:
            self.info.methods_by_class.setdefault(self._class_stack[-1], set()).add(node.name)
        self._function_stack.append(node.name)
        self._state_alias_stack.append({})
        self._string_values_stack.append({})
        self._spawn_vars_stack.append({})
        self._string_choices_stack.append({})
        for child in node.body:
            self.visit(child)
        self._spawn_vars_stack.pop()
        self._string_choices_stack.pop()
        self._string_values_stack.pop()
        self._state_alias_stack.pop()
        self._function_stack.pop()
        self._receiver_helpers_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> Any:
        self.visit_FunctionDef(node)

    def visit_For(self, node: ast.For) -> None:
        if self._context == "BaldursGateClock.spawnActors" and self._spawnsCityActors(node):
            self.info.spawns_city_actors = True
        self.generic_visit(node)

    def _spawnsCityActors(self, loop: ast.For) -> bool:
        """Recognize the clock's create, name and add sequence for one registry row."""
        source = loop.iter
        if (
            not isinstance(source, ast.Call)
            or call_name(source.func) != "read"
            or not isinstance(loop.target, ast.Name)
        ):
            return False
        if (
            len(source.args) < 2
            or not isinstance(source.args[0], ast.Name)
            or source.args[0].id != "self"
            or string_literal(source.args[1]) != "actorDefinitions"
        ):
            return False

        def rowId(value: ast.AST) -> bool:
            return (
                isinstance(value, ast.Subscript)
                and isinstance(value.value, ast.Name)
                and value.value.id == loop.target.id
                and string_literal(value.slice) == "id"
            )

        created = set()
        named = set()
        for statement in loop.body:
            if isinstance(statement, ast.Assign):
                call = statement.value
                targets = {target.id for target in statement.targets if isinstance(target, ast.Name)}
                created -= targets
                named -= targets
                if (
                    isinstance(call, ast.Call)
                    and call_name(call.func) == "createObject"
                    and call.args
                    and rowId(call.args[0])
                ):
                    created.update(targets)
            if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
                continue
            call = statement.value
            if not isinstance(call.func, ast.Attribute):
                continue
            receiver = call.func.value
            if call.func.attr == "setStringProperty" and isinstance(receiver, ast.Name) and receiver.id in created:
                if len(call.args) == 2 and string_literal(call.args[0]) == "name":
                    named.discard(receiver.id)
                    if rowId(call.args[1]):
                        named.add(receiver.id)
            if call.func.attr == "addObject" and call.args and isinstance(call.args[0], ast.Name):
                if call.args[0].id in named and self._receiver_kind(receiver) == "map":
                    return True
        return False

    def visit_If(self, node: ast.If) -> Any:
        self.visit(node.test)
        condition = ast.dump(node.test, include_attributes=False)
        for branch, children in ((True, node.body), (False, node.orelse)):
            self._branch_guards.append((condition, branch))
            for child in children:
                self.visit(child)
            self._branch_guards.pop()

    def visit_Assign(self, node: ast.Assign) -> Any:
        self._record_class_constant_assignment(node)
        self._record_campaign_outcomes_assignment(node)
        self._record_local_assignment(node.targets, node.value)
        self._record_spawn_assignment(node.targets, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> Any:
        if node.value is not None:
            self._record_class_constant_assignment(node)
            self._record_campaign_outcomes_assignment(node)
            self._record_local_assignment([node.target], node.value)
            self._record_spawn_assignment([node.target], node.value)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> Any:
        name = call_name(node.func)
        if name:
            self._record_script_call(name, node)
            self._recordClassQuestGrant(name, node)
            self._record_named_object(name, node)
            self._record_anonymous_spawn(name, node)
            self._record_runtime_spawn_name(name, node)
            self._record_quest_state_call(name, node)
            self._record_property_access(name, node)
            self._record_campaign_completion(name, node)
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> Any:
        self._record_quest_state_comparison(node, terminal=False)
        self._record_class_check_comparison(node)
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> Any:
        if node.value is not None and self._is_terminal_state_context():
            self._record_terminal_state_checks(node.value)
        self.generic_visit(node)

    def _record_script_call(self, name: str, node: ast.Call) -> None:
        if name == "uiRequest" and node.args and string_literal(node.args[0]) == "gui.addObjectByName":
            name = "addObjectByName"
            values = self._literal_string_values(node.args[2]) if len(node.args) > 2 else set()
        elif name == "createObject" and node.args:
            values = {value for value, _guards in self._string_choices(node.args[0])}
        else:
            literal = first_string_arg(node)
            values = {literal} if literal is not None else set()
        if not values:
            return
        context = ".".join([*self._class_stack, *self._function_stack])
        if (
            name
            in SCRIPT_REF_CALLS | SCRIPT_ITEM_CALLS | SCRIPT_QUEST_CALLS | SCRIPT_MAP_CALLS | SCRIPT_OBJECT_NAME_CALLS
        ):
            for literal in sorted(values):
                call = ScriptCall(name=name, value=literal, lineno=node.lineno, context=context)
                self.info.calls.append(call)
                if name in SCRIPT_QUEST_CALLS:
                    self.info.quest_grants.append(call)

    def _recordClassQuestGrant(self, name: str, node: ast.Call) -> None:
        if name not in SCRIPT_QUEST_CALLS or not self._class_stack or not self._function_stack:
            return
        if any(
            isinstance(arg, ast.Attribute)
            and isinstance(arg.value, ast.Name)
            and arg.value.id == "self"
            and arg.attr == "QUEST"
            for arg in node.args
        ):
            self.info.class_quest_grant_methods.setdefault(self._class_stack[-1], set()).add(self._function_stack[-1])

    def _record_named_object(self, name: str, node: ast.Call) -> None:
        if name == "setStringProperty" and len(node.args) >= 2:
            key = string_literal(node.args[0])
            value = string_literal(node.args[1])
            if key == "name" and value:
                self.info.named_objects.add(value)

    def _record_anonymous_spawn(self, name: str, node: ast.Call) -> None:
        """Record addObjectByName("template", ...) spawns, which are anonymous.

        addObjectByName instantiates a template directly on the map without binding
        a Python variable, so there is never a runtime name to attach.
        """
        if name == "uiRequest" and node.args and string_literal(node.args[0]) == "gui.addObjectByName":
            name = "addObjectByName"
            templates = self._literal_string_values(node.args[2]) if len(node.args) > 2 else set()
        elif name == "addObjectByName":
            template = first_string_arg(node)
            templates = {template} if template is not None else set()
        else:
            return
        for template in sorted(templates):
            self.info.spawned_creatures.append(
                SpawnedCreature(
                    template=template,
                    spawn_call=name,
                    lineno=node.lineno,
                    context=self._context,
                    runtime_name=None,
                )
            )

    def _record_spawn_assignment(self, targets: list[ast.expr], value: ast.AST) -> None:
        """Track ``var = ...createObject("template")`` so a later name write can attach.

        Records the SpawnedCreature immediately (template id) and remembers the local
        variable; the runtime name is filled in when a subsequent
        ``var.setStringProperty("name", literal)`` is seen in the same function scope.
        """
        if not self._spawn_vars_stack:
            return
        spawn_vars = self._spawn_vars_stack[-1]
        templates = self._created_object_templates(value)
        for target in targets:
            target_name = assigned_name(target)
            if target_name is None:
                continue
            if not templates:
                spawn_vars.pop(target_name, None)
                continue
            creatures = []
            for template, guards in templates:
                creature = SpawnedCreature(
                    template=template,
                    spawn_call="createObject",
                    lineno=getattr(value, "lineno", 0),
                    context=self._context,
                    runtime_name=None,
                )
                self.info.spawned_creatures.append(creature)
                creatures.append(creature)
                self._spawn_guards[id(creature)] = guards
            spawn_vars[target_name] = creatures

    def _record_runtime_spawn_name(self, name: str, node: ast.Call) -> None:
        """Attach a literal runtime name to a tracked createObject spawn variable."""
        if name != "setStringProperty" or len(node.args) < 2:
            return
        if string_literal(node.args[0]) != "name":
            return
        runtime_name = string_literal(node.args[1])
        if runtime_name is None:
            return
        receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
        receiver_name = assigned_name(receiver) if receiver is not None else None
        if receiver_name is None or not self._spawn_vars_stack:
            return
        for spawn_vars in reversed(self._spawn_vars_stack):
            creatures = spawn_vars.get(receiver_name)
            if creatures is not None:
                for creature in creatures:
                    guards = self._spawn_guards[id(creature)]
                    if creature.runtime_name is None and not any(
                        (condition, not branch) in self._branch_guards for condition, branch in guards
                    ):
                        creature.runtime_name = runtime_name
                return

    def _created_object_templates(self, node: ast.AST) -> list[tuple[str, tuple[tuple[str, bool], ...]]]:
        if isinstance(node, ast.Call) and call_name(node.func) == "createObject" and node.args:
            return self._string_choices(node.args[0])
        return []

    def _string_choices(self, node: ast.AST) -> list[tuple[str, tuple[tuple[str, bool], ...]]]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [(node.value, ())]
        if isinstance(node, ast.IfExp):
            condition = ast.dump(node.test, include_attributes=False)
            return [
                (value, (*guards, (condition, branch)))
                for branch, expression in ((True, node.body), (False, node.orelse))
                for value, guards in self._string_choices(expression)
            ]
        if isinstance(node, ast.Name):
            for choices in reversed(self._string_choices_stack):
                if node.id in choices:
                    return choices[node.id]
        return []

    def _record_class_constant_assignment(self, node: ast.Assign | ast.AnnAssign) -> None:
        if not self._class_stack:
            return
        value = node.value
        if value is None:
            return
        for target in assignment_targets(node):
            name = assigned_name(target)
            if name == "QUEST_KEYS":
                self._record_quest_keys(value)
            elif name == "QUEST_DEFAULTS":
                self._record_quest_defaults(value)
            elif name == "LEGACY_BOOL_FLAGS":
                self._record_legacy_bool_flags(value, getattr(node, "lineno", 0))

    def _record_campaign_outcomes_assignment(self, node: ast.Assign | ast.AnnAssign) -> None:
        """Record CAMPAIGN_OUTCOMES declarations at any scope.

        Map scripts declare the constant inside ``load()`` where it is
        statically parseable, exactly like the quest-state constants."""
        value = node.value
        if value is None:
            return
        for target in assignment_targets(node):
            if assigned_name(target) != SCRIPT_CAMPAIGN_OUTCOMES_CONSTANT:
                continue
            outcomes = literal_string_sequence(value)
            if outcomes is None:
                self.info.campaign_outcome_invalid_lines.append(node.lineno)
                continue
            existing = self.info.campaign_outcomes or set()
            self.info.campaign_outcomes = existing | set(outcomes)

    def _record_campaign_completion(self, name: str, node: ast.Call) -> None:
        """Record campaign.complete_scenario(game, outcome, fallback_map=...) calls.

        The outcome is the first positional string literal (the first argument
        is the game object); fallback_map keeps the standalone-play map change
        statically checkable the way changeMap literals are."""
        if name not in SCRIPT_CAMPAIGN_COMPLETE_CALLS:
            return
        outcome = next((literal for arg in node.args if (literal := string_literal(arg)) is not None), None)
        if outcome is None:
            self.info.campaign_completion_invalid_lines.append(node.lineno)
        else:
            self.info.campaign_completions.append(
                ScriptCall(name=name, value=outcome, lineno=node.lineno, context=self._context)
            )
        for keyword in node.keywords:
            if keyword.arg != SCRIPT_CAMPAIGN_FALLBACK_KEYWORD:
                continue
            fallback = string_literal(keyword.value)
            if fallback is not None:
                self.info.campaign_fallbacks.append(
                    ScriptCall(
                        name=SCRIPT_CAMPAIGN_FALLBACK_KEYWORD,
                        value=fallback,
                        lineno=node.lineno,
                        context=self._context,
                    )
                )
            elif not (isinstance(keyword.value, ast.Constant) and keyword.value.value is None):
                self.info.campaign_fallback_invalid_lines.append(node.lineno)

    def _record_local_assignment(self, targets: list[ast.expr], value: ast.AST) -> None:
        if not self._state_alias_stack or not self._string_values_stack:
            return
        state_aliases = self._state_alias_stack[-1]
        string_values = self._string_values_stack[-1]
        quest_key = get_state_key(value)
        literal_values = self._literal_string_values(value)
        string_choices = self._string_choices(value)
        for target in targets:
            target_name = assigned_name(target)
            if target_name is None:
                continue
            if string_choices:
                self._string_choices_stack[-1][target_name] = string_choices
            else:
                self._string_choices_stack[-1].pop(target_name, None)
            if quest_key:
                state_aliases[target_name] = quest_key
            else:
                state_aliases.pop(target_name, None)
            if literal_values:
                string_values[target_name] = set(literal_values)
            else:
                string_values.pop(target_name, None)

    def _record_quest_keys(self, value: ast.AST) -> None:
        for quest_key, storage_key in literal_string_dict(value).items():
            self._quest_state_usage(quest_key).storage_key = storage_key

    def _record_quest_defaults(self, value: ast.AST) -> None:
        for quest_key, state in literal_string_dict(value).items():
            self._quest_state_usage(quest_key).default_state = state

    def _record_legacy_bool_flags(self, value: ast.AST, lineno: int) -> None:
        for call in iter_calls(value):
            if call_name(call.func) != "LegacyBoolFlag" or len(call.args) < 2:
                continue
            flag_name = string_literal(call.args[0])
            quest_key = string_literal(call.args[1])
            if not flag_name or not quest_key:
                continue
            self.info.legacy_bool_flags.append(
                ScriptLegacyBoolFlag(
                    name=flag_name,
                    quest=quest_key,
                    states=tuple(sorted(self._keyword_string_values(call, "states"))),
                    excluded_states=tuple(sorted(self._keyword_string_values(call, "excluded_states"))),
                    lineno=getattr(call, "lineno", lineno),
                    context=self._context,
                )
            )

    def _record_quest_state_call(self, name: str, node: ast.Call) -> None:
        if name in {"_set_state", "set_state"} and len(node.args) >= 2:
            quest_key = string_literal(node.args[0])
            if quest_key:
                for state in self._literal_string_values(node.args[1]):
                    self._quest_state_usage(quest_key).written_states.add(state)
        elif name == "state_in" and len(node.args) >= 2:
            quest_key = string_literal(node.args[0])
            if quest_key:
                for state in self._literal_string_values(node.args[1]):
                    self._quest_state_usage(quest_key).read_states.add(state)

    def _record_quest_state_comparison(self, node: ast.Compare, terminal: bool) -> None:
        operands = [node.left, *node.comparators]
        for index, operator in enumerate(node.ops):
            left = operands[index]
            right = operands[index + 1]
            if isinstance(operator, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)):
                self._record_comparison_pair(left, right, terminal)
                self._record_comparison_pair(right, left, terminal)

    def _record_comparison_pair(self, state_expr: ast.AST, value_expr: ast.AST, terminal: bool) -> None:
        quest_key = self._state_key_from_expr(state_expr)
        if not quest_key:
            return
        states = self._literal_string_values(value_expr)
        if not states:
            return
        usage = self._quest_state_usage(quest_key)
        usage.read_states.update(states)
        if terminal:
            usage.terminal_check_states.update(states)

    def _record_class_check_comparison(self, node: ast.Compare) -> None:
        operands = [node.left, *node.comparators]
        for index, operator in enumerate(node.ops):
            if not isinstance(operator, (ast.Eq, ast.NotEq, ast.In, ast.NotIn)):
                continue
            left = operands[index]
            right = operands[index + 1]
            self._record_class_check_pair(left, right)
            self._record_class_check_pair(right, left)

    def _record_class_check_pair(self, call_expr: ast.AST, value_expr: ast.AST) -> None:
        detected = self._class_id_method_call(call_expr)
        if detected is None:
            return
        method, receiver = detected
        # getPlayerClassId is player-specific, so any comparison is a class check.
        # getTypeId is a generic accessor, so only treat it as a legacy class check
        # when it is called on a player receiver -- otherwise it is a normal object
        # type comparison (monsters, items, ...) that must not be flagged.
        if method == LEGACY_CLASS_ID_METHOD and receiver != "player":
            return
        for value in self._literal_string_values(value_expr):
            self.info.class_checks.append(
                ScriptClassCheck(
                    class_id=value,
                    method=method,
                    receiver=receiver,
                    lineno=getattr(call_expr, "lineno", 0),
                    context=self._context,
                )
            )

    def _class_id_method_call(self, node: ast.AST) -> tuple[str, str] | None:
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and not node.args
            and not node.keywords
            and node.func.attr in (PLAYER_CLASS_ID_METHOD, LEGACY_CLASS_ID_METHOD)
        ):
            return node.func.attr, self._receiver_kind(node.func.value)
        return None

    def _record_terminal_state_checks(self, node: ast.AST) -> None:
        if isinstance(node, ast.Compare):
            self._record_quest_state_comparison(node, terminal=True)
            return
        if isinstance(node, ast.BoolOp):
            for value in node.values:
                self._record_terminal_state_checks(value)
            return
        if isinstance(node, ast.UnaryOp):
            self._record_terminal_state_checks(node.operand)
            return
        if isinstance(node, ast.Call) and call_name(node.func) == "state_in" and len(node.args) >= 2:
            quest_key = string_literal(node.args[0])
            if not quest_key:
                return
            states = self._literal_string_values(node.args[1])
            usage = self._quest_state_usage(quest_key)
            usage.read_states.update(states)
            usage.terminal_check_states.update(states)

    def _record_property_access(self, name: str, node: ast.Call) -> None:
        if name in SCRIPT_PROPERTY_CLAIM_CALLS and len(node.args) >= 2:
            owner = self._receiver_kind(node.args[0])
            self._record_property_accesses("read", "getBoolProperty", owner, node.args[1], node)
            self._record_property_accesses("write", "setBoolProperty", owner, node.args[1], node)
        elif name in SCRIPT_PROPERTY_READ_CALLS and node.args:
            self._record_property_accesses("read", name, self._property_receiver(node), node.args[0], node)
        elif name in SCRIPT_PROPERTY_WRITE_CALLS and node.args:
            self._record_property_accesses("write", name, self._property_receiver(node), node.args[0], node)
        elif name in SCRIPT_PROPERTY_DEFAULT_WRITE_CALLS and len(node.args) >= 2:
            self._record_property_accesses(
                "write",
                SCRIPT_PROPERTY_DEFAULT_WRITE_CALLS[name],
                self._receiver_kind(node.args[0]),
                node.args[1],
                node,
            )

    def _record_property_accesses(
        self, access: str, method: str, owner: str, property_expr: ast.AST, node: ast.Call
    ) -> None:
        target = self.info.property_reads if access == "read" else self.info.property_writes
        if (
            method == "getBoolProperty"
            and owner == "map"
            and self._context == "BaldursGateDialog.canQuestOutcome"
            and isinstance(property_expr, ast.Call)
            and isinstance(property_expr.func, ast.Name)
            and property_expr.func.id == "questOutcomeProperty"
            and len(property_expr.args) == 2
            and [arg.id for arg in property_expr.args if isinstance(arg, ast.Name)] == ["key", "outcome_key"]
        ):
            self.info.reads_city_outcomes = True
        for property_name in self._literal_string_values(property_expr):
            target.append(
                ScriptPropertyAccess(
                    owner=owner,
                    access=access,
                    name=property_name,
                    method=method,
                    lineno=node.lineno,
                    context=self._context,
                )
            )

    def _property_receiver(self, node: ast.Call) -> str:
        if isinstance(node.func, ast.Attribute):
            return self._receiver_kind(node.func.value)
        return "unknown"

    def _receiver_kind(self, node: ast.AST) -> str:
        if isinstance(node, ast.Name):
            if node.id == "player" or node.id.endswith("_player"):
                return "player"
            if node.id in {"game_map", "map"} or node.id.endswith("_map"):
                return "map"
            return "unknown"
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id == "self" and node.attr == "map":
                return "map"
            return self._receiver_kind(node.value)
        if isinstance(node, ast.Call):
            name = call_name(node.func)
            if isinstance(node.func, ast.Name):
                for helpers in reversed(self._receiver_helpers_stack):
                    if name in helpers:
                        return helpers[name]
            if name == "getPlayer":
                return "player"
            if name == "getMap":
                return "map"
            if name in {"getObjectByName", "createObject", "getCause"}:
                return "object"
            if isinstance(node.func, ast.Attribute):
                return self._receiver_kind(node.func.value)
        return "unknown"

    def _literal_string_values(self, node: ast.AST) -> set[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            values: set[str] = set()
            for element in node.elts:
                values.update(self._literal_string_values(element))
            return values
        if isinstance(node, ast.IfExp):
            return self._literal_string_values(node.body) | self._literal_string_values(node.orelse)
        if isinstance(node, ast.Name) and self._string_values_stack:
            for string_values in reversed(self._string_values_stack):
                if node.id in string_values:
                    return set(string_values[node.id])
        return set()

    def _keyword_string_values(self, node: ast.Call, keyword_name: str) -> set[str]:
        for keyword in node.keywords:
            if keyword.arg == keyword_name:
                return self._literal_string_values(keyword.value)
        return set()

    def _state_key_from_expr(self, node: ast.AST) -> str | None:
        quest_key = get_state_key(node)
        if quest_key:
            return quest_key
        if isinstance(node, ast.Name) and self._state_alias_stack:
            for state_aliases in reversed(self._state_alias_stack):
                if node.id in state_aliases:
                    return state_aliases[node.id]
        return None

    def _quest_state_usage(self, quest_key: str) -> ScriptQuestStateUsage:
        return self.info.quest_states.setdefault(quest_key, ScriptQuestStateUsage())

    def _is_terminal_state_context(self) -> bool:
        if not self._function_stack:
            return False
        function_name = self._function_stack[-1]
        return (
            function_name == "isCompleted"
            or function_name == "victor_has_ended"
            or function_name.startswith("is_")
            or function_name.endswith(
                ("_completed", "_delivered", "_returned", "_ended", "_done", "_purged", "_good_end", "_bad_end")
            )
        )

    @property
    def _context(self) -> str:
        function_stack = self._function_stack
        if self._class_stack and function_stack and function_stack[0] == "load":
            function_stack = function_stack[1:]
        return ".".join([*self._class_stack, *function_stack])


def call_name(func: ast.AST) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def string_literal(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def first_string_arg(node: ast.Call) -> str | None:
    for arg in node.args:
        literal = string_literal(arg)
        if literal is not None:
            return literal
    return None


def assignment_targets(node: ast.Assign | ast.AnnAssign) -> list[ast.expr]:
    if isinstance(node, ast.Assign):
        return node.targets
    return [node.target]


def assigned_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def get_state_key(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call) and call_name(node.func) == "get_state" and node.args:
        return string_literal(node.args[0])
    return None


def literal_string_sequence(node: ast.AST) -> list[str] | None:
    """The string elements of a literal tuple/list, or None when any element
    (or the node itself) is not a plain string literal."""
    if not isinstance(node, (ast.Tuple, ast.List)):
        return None
    values = []
    for element in node.elts:
        literal = string_literal(element)
        if literal is None:
            return None
        values.append(literal)
    return values


def literal_string_dict(node: ast.AST) -> dict[str, str]:
    if not isinstance(node, ast.Dict):
        return {}
    values: dict[str, str] = {}
    for key_node, value_node in zip(node.keys, node.values):
        key = string_literal(key_node) if key_node is not None else None
        value = string_literal(value_node)
        if key is not None and value is not None:
            values[key] = value
    return values


def iter_calls(node: ast.AST) -> list[ast.Call]:
    return [child for child in ast.walk(node) if isinstance(child, ast.Call)]


def is_python_registration_decorator(decorator: ast.AST) -> bool:
    if isinstance(decorator, ast.Call):
        return call_name(decorator.func) in PYTHON_REGISTRATION_DECORATORS
    return call_name(decorator) in PYTHON_REGISTRATION_DECORATORS


class TriggerAnalyzer(ast.NodeVisitor):
    def __init__(self, info: ScriptInfo) -> None:
        self.info = info
        self._class_stack: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> Any:
        self._class_stack.append(node.name)
        for decorator in node.decorator_list:
            self._record_trigger(decorator, node)
        for child in node.body:
            self.visit(child)
        self._class_stack.pop()

    def _record_trigger(self, decorator: ast.AST, node: ast.ClassDef) -> None:
        if not isinstance(decorator, ast.Call) or call_name(decorator.func) != "trigger":
            return
        event_name = string_literal(decorator.args[1]) if len(decorator.args) >= 2 else None
        target_name = string_literal(decorator.args[2]) if len(decorator.args) >= 3 else None
        context = node.name
        if event_name:
            self.info.trigger_targets.append(
                ScriptCall(name="trigger event", value=event_name, lineno=node.lineno, context=context)
            )
        if target_name:
            self.info.trigger_targets.append(
                ScriptCall(name="trigger target", value=target_name, lineno=node.lineno, context=context)
            )


def is_runtime_registered_config(data: Any) -> bool:
    """Whether the runtime config loader registers this top-level config entry.

    Mirrors CObjectHandler::registerConfig (src/handler/CObjectHandler.cpp): a
    top-level entry that is a JSON object with neither "class" nor "ref" is a
    DATA-ONLY definition (player class/race profiles, crafting recipes, artifact
    sets, the creature type catalog) that the runtime skips at registration, so
    it can never be resolved by createObject/addObjectByName/addItem calls or by
    an object-node ref.  The validator's visibility maps must exclude such
    entries, otherwise a script or config referencing a data-only id would
    validate here yet silently fail to resolve at runtime.
    """
    return not (isinstance(data, dict) and "class" not in data and "ref" not in data)


def is_safe_map_relative_path(path: str) -> bool:
    """Return True when ``path`` is a safe POSIX-style relative path under a map directory.

    Rejects absolute paths, Windows-style separators or drive letters, leading slashes, and any
    ``.``/``..``/empty path segment so a declared asset can never escape its own map directory.
    """
    if not isinstance(path, str) or not path or path != path.strip():
        return False
    if "\\" in path or ":" in path or path.startswith("/"):
        return False
    return all(segment not in ("", ".", "..") for segment in path.split("/"))


def parseJsonInteger(token: str) -> int:
    # CJson stores int64 or uint64. Bound the text before invoking Python's arbitrary-precision parser.
    if len(token) <= 20:
        value = int(token)
        if -(2**63) <= value < 2**64:
            return value
    raise ValueError(f"JSON integer out of range for int64 or uint64: {token[:24]}")


def parseJsonFloat(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite JSON number: {token[:24]}")
    return value


def checkJsonTree(root: dict[str, Any], max_depth: int, check_strings: bool) -> None:
    # Valid surrogate pairs have already been combined by the decoder. Any halves left in
    # strings, including object keys, cannot be encoded as UTF-8.
    pending: list[tuple[dict[str, Any] | list[Any], int]] = [(root, 1)]
    while pending:
        container, depth = pending.pop()
        if depth > max_depth:
            raise ValueError(f"JSON nesting exceeds the validation limit of {max_depth} nonempty containers")
        if isinstance(container, dict):
            if check_strings:
                for key in container:
                    key.encode("utf-8")
            children = container.values()
        else:
            children = container
        for child in children:
            kind = type(child)
            if (kind is dict or kind is list) and child:
                pending.append((child, depth + 1))
            elif check_strings and kind is str:
                child.encode("utf-8")


class ContentValidator:
    def __init__(
        self,
        repo_root: Path,
        property_hygiene_allowlist: tuple[ScriptPropertyHygieneAllowance, ...] | None = None,
        archetype_migration_complete: bool | None = None,
        archetype_migration_exceptions: tuple[ArchetypeMigrationException, ...] | None = None,
    ) -> None:
        self.repo_root = repo_root.resolve()
        self.issues: list[ValidationIssue] = []
        self.global_entries: dict[str, ConfigEntry] = {}
        self.global_files: dict[Path, Any] = {}
        # Parsed creature type catalog (the set of canonical creatureType ids), or None
        # while unparsed / when res/config/creature_types.json is missing or malformed.
        # Populated by _validate_creature_type_catalog before config entries are checked.
        self.creature_type_catalog: set[str] | None = None
        # Top-level config ids the runtime loader never registers (data-only entries,
        # see is_runtime_registered_config); used to explain unresolvable references.
        self.data_only_config_ids: set[str] = set()
        self.map_contexts: list[MapContext] = []
        self.campaign_contexts: list[CampaignContext] = []
        self.plugin_info: list[ScriptInfo] = []
        self.fallback_registered_classes: set[str] = set(BUILTIN_CLASSES)
        self.metadata_declared_classes: set[str] = set()
        self.metadata_class_bases: dict[str, str | None] = {}
        self.metadata_properties: dict[str, dict[str, CppMetadataProperty]] = {}
        self._metadata_property_schema_cache: dict[str, dict[str, CppMetadataProperty] | None] = {}
        self.static_registered_classes: set[str] = set()
        self.python_registered_classes: set[str] = set()
        self.python_class_bases: dict[str, set[str]] = {}
        self.registration_exclusions: dict[str, RegistrationExclusion] = {}
        self.property_hygiene_allowlist = (
            SCRIPT_PROPERTY_HYGIENE_ALLOWLIST if property_hygiene_allowlist is None else property_hygiene_allowlist
        )
        # Required-production-archetype enforcement is gated behind this switch so the
        # rule stays fully inert on pre-migration content; defaults to the module-level
        # ARCHETYPE_MIGRATION_COMPLETE (False today) and is overridable for fixture tests.
        self.archetype_migration_complete = (
            ARCHETYPE_MIGRATION_COMPLETE if archetype_migration_complete is None else archetype_migration_complete
        )
        self.archetype_migration_exceptions = (
            ARCHETYPE_MIGRATION_EXCEPTIONS if archetype_migration_exceptions is None else archetype_migration_exceptions
        )

    def validate(self) -> list[ValidationIssue]:
        self._collect_engine_classes()
        self._collect_plugin_classes()
        self._load_type_registration_exclusions()
        self._validate_type_registration_coverage()
        self._validate_plugin_manifest()
        self._load_global_configs()
        self._load_maps()
        self._load_campaigns()
        self._validate_global_configs()
        for context in self.map_contexts:
            self._validate_map_context(context)
        self._validate_campaigns()
        return sorted(self.issues, key=lambda issue: (issue.path, issue.location, issue.message))

    def _validate_plugin_manifest(self) -> None:
        """Validate optional Python-only plugin ordering and map scopes."""
        path = self.repo_root / "res" / "plugins" / "manifest.json"
        if not path.exists():
            return
        data = self._load_json(path)
        if data is None:
            return
        if data.get("version") != 2:
            self._issue(path, "version", "plugin manifest must declare version 2")
        entries = data.get("plugins")
        if not isinstance(entries, list):
            self._issue(path, "plugins", "plugin manifest must contain a plugins array")
            return
        source_fields = {"python": "path"}
        seen_ids: set[str] = set()
        for index, entry in enumerate(entries):
            location = f"plugins[{index}]"
            if not isinstance(entry, dict):
                self._issue(path, location, "expected plugin entry object")
                continue
            entry_id = entry.get("id")
            if not isinstance(entry_id, str) or not entry_id:
                self._issue(path, location, "plugin entry requires a non-empty string id")
            elif entry_id in seen_ids:
                self._issue(path, location, f'duplicate plugin id "{entry_id}"')
            else:
                seen_ids.add(entry_id)
            kind = entry.get("kind")
            if kind not in source_fields:
                known = ", ".join(sorted(source_fields))
                self._issue(path, location, f'unknown plugin kind "{kind}"; expected one of: {known}')
                continue
            source_field = source_fields[kind]
            source = entry.get(source_field)
            if not isinstance(source, str) or not source:
                self._issue(path, location, f'{kind} plugin entry requires a non-empty "{source_field}" field')
                continue
            if kind == "python":
                expected_suffix = ".py"
                if not source.endswith(expected_suffix):
                    self._issue(path, location, f'{kind} plugin path "{source}" must end with {expected_suffix}')
                elif not (self.repo_root / "res" / source).exists():
                    self._issue(path, location, f'{kind} plugin path "{source}" does not exist under res/')
            scope = entry.get("scope")
            if scope is not None:
                map_name = scope.get("map") if isinstance(scope, dict) else None
                if not isinstance(map_name, str) or not map_name:
                    self._issue(path, location, 'plugin scope must be an object with a non-empty "map" name')
                elif not (self.repo_root / "res" / "maps" / map_name).is_dir():
                    self._issue(path, location, f'plugin scope references unknown map "{map_name}"')

    def inventory_creature_overrides(self) -> list[CreatureOverride]:
        """Enumerate every map-local creature reference that overrides template behavior.

        This shares the class-resolution machinery used by validation but does not
        emit validation issues or affect exit status; it is a read-only report used
        to guard a later creature-template migration against losing map-local
        behavior (controllers, quest-item carriers, npc dressing).
        """
        self._collect_engine_classes()
        self._collect_plugin_classes()
        self._load_global_configs()
        self._load_maps()
        overrides: list[CreatureOverride] = []
        for context in self.map_contexts:
            visible = self._visible_entries(context)
            for entry in context.config_entries.values():
                self._collect_creature_overrides(entry.path, entry.key, entry.key, entry.data, visible, overrides)
        return sorted(overrides, key=lambda override: (override.path, override.location))

    def classify_creature_templates(self) -> CreatureClassification:
        """Partition global CCreature templates into players vs monsters by metadata.

        A template is classified by resolving its effective engine class (following
        ``ref`` chains) and walking the C++ metadata inheritance lineage: it is a
        player when the class inherits ``CPlayer`` and a (non-player) monster when it
        inherits ``CCreature`` but not ``CPlayer``.  No template-id name strings are
        consulted.  Player templates that fall inside the broader CCreature lineage --
        i.e. those that getAllSubTypes("CCreature") would enumerate for random
        encounters -- are also reported separately so encounter code can exclude them.
        """
        self._collect_engine_classes()
        self._collect_plugin_classes()
        self._load_global_configs()
        visible = dict(self.global_entries)
        players: list[str] = []
        monsters: list[str] = []
        for key, entry in self.global_entries.items():
            if not isinstance(entry.data, dict):
                continue
            class_name = self._effective_object_class(entry.data, visible)
            if not isinstance(class_name, str):
                continue
            if not (class_name == CREATURE_BASE_CLASS or self._class_inherits_from(class_name, CREATURE_BASE_CLASS)):
                continue
            if self._class_inherits_from(class_name, PLAYER_BASE_CLASS):
                players.append(key)
            else:
                monsters.append(key)
        players.sort()
        monsters.sort()
        return CreatureClassification(
            player_templates=tuple(players),
            monster_templates=tuple(monsters),
            # CPlayer inherits CCreature, so every player template is also returned by
            # the CCreature subtype enumeration that random-encounter code relies on.
            players_in_creature_enumeration=tuple(players),
        )

    def report_unmigrated_creatures(self) -> list[UnmigratedCreature]:
        """List production CCreature/CPlayer configs missing race and/or creatureClass.

        Resolves each global config's effective engine class (following ``ref`` chains)
        and selects those whose class is, or inherits from, ``CCreature`` -- which also
        covers ``CPlayer`` templates since CPlayer derives from CCreature.  For each such
        config it inspects the ``properties`` block for the archetype reference
        properties ``race`` (CREATURE_RACE_PROPERTY) and ``creatureClass``
        (CREATURE_CLASS_REFERENCE_PROPERTY) and records whichever are absent.  This is a
        read-only report: it shares the validation class-resolution machinery but never
        emits validation issues or changes exit status, so the normal validation run --
        which today would flag every still-unmigrated creature -- stays green.  Results
        are sorted by config id for deterministic output, and each missing-property list
        is itself sorted ("creatureClass" before "race").
        """
        self._collect_engine_classes()
        self._collect_plugin_classes()
        self._load_global_configs()
        visible = dict(self.global_entries)
        unmigrated: list[UnmigratedCreature] = []
        for key, entry in self.global_entries.items():
            if not isinstance(entry.data, dict):
                continue
            class_name = self._effective_object_class(entry.data, visible)
            if not isinstance(class_name, str):
                continue
            if not (class_name == CREATURE_BASE_CLASS or self._class_inherits_from(class_name, CREATURE_BASE_CLASS)):
                continue
            properties = entry.data.get("properties")
            properties = properties if isinstance(properties, dict) else {}
            missing = tuple(
                sorted(
                    name
                    for name in (CREATURE_CLASS_REFERENCE_PROPERTY, CREATURE_RACE_PROPERTY)
                    if name not in properties
                )
            )
            if missing:
                unmigrated.append(UnmigratedCreature(config_id=key, path=self._rel(entry.path), missing=missing))
        return sorted(unmigrated, key=lambda creature: (creature.config_id, creature.path))

    def report_legacy_class_checks(self) -> list[LegacyClassCheck]:
        """List legacy getTypeId()-based player class checks still awaiting migration.

        Loads maps and analyzes each map script for player class-identity comparisons,
        selecting the legacy ``getTypeId()`` form whose literal names a real player
        class id (i.e. one that should be rewritten as ``getPlayerClassId()``).  This
        is a read-only migration report: it shares the validation machinery but never
        emits validation issues or changes exit status, so existing getTypeId() class
        checks keep validating green during the compatibility phase.  Results are
        sorted for deterministic output.
        """
        self._collect_engine_classes()
        self._collect_plugin_classes()
        self._load_global_configs()
        self._load_maps()
        legacy: list[LegacyClassCheck] = []
        for context in self.map_contexts:
            script_info = context.script_info
            if script_info is None or not script_info.class_checks:
                continue
            known_ids = self._known_player_class_ids(self._visible_entries(context))
            for check in script_info.class_checks:
                if check.method != LEGACY_CLASS_ID_METHOD:
                    continue
                if check.class_id not in known_ids:
                    continue
                legacy.append(
                    LegacyClassCheck(
                        path=self._rel(script_info.path),
                        context=check.context,
                        lineno=check.lineno,
                        class_id=check.class_id,
                    )
                )
        return sorted(legacy, key=lambda entry: (entry.path, entry.lineno, entry.class_id))

    def _collect_creature_overrides(
        self,
        path: Path,
        key: str,
        location: str,
        value: Any,
        visible: dict[str, ConfigEntry],
        overrides: list[CreatureOverride],
    ) -> None:
        if isinstance(value, dict):
            properties = value.get("properties")
            if (
                isinstance(value.get("ref"), str)
                and isinstance(properties, dict)
                and self._is_creature_node(value, visible)
            ):
                overridden = tuple(name for name in CREATURE_OVERRIDE_PROPERTIES if name in properties)
                if overridden:
                    overrides.append(
                        CreatureOverride(
                            path=self._rel(path),
                            key=key,
                            location=location,
                            template=value["ref"],
                            properties=overridden,
                        )
                    )
            for child_key, child in value.items():
                self._collect_creature_overrides(
                    path, key, append_field(location, child_key), child, visible, overrides
                )
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._collect_creature_overrides(path, key, append_index(location, index), child, visible, overrides)

    def _is_creature_node(self, value: dict[str, Any], visible: dict[str, ConfigEntry]) -> bool:
        class_name = self._effective_object_class(value, visible)
        if not isinstance(class_name, str):
            return False
        if class_name == CREATURE_BASE_CLASS:
            return True
        return self._class_inherits_from(class_name, CREATURE_BASE_CLASS)

    def _collect_engine_classes(self) -> None:
        source_roots = [self.repo_root / "src"]
        for source_root in source_roots:
            if not source_root.exists():
                continue
            for path in source_root.rglob("*"):
                if path.suffix not in {".cpp", ".h", ".hpp"}:
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    text = path.read_text(encoding="utf-8", errors="ignore")
                for class_name in iter_cpp_template_type_names(text, "register_type_metadata"):
                    self.metadata_declared_classes.add(class_name)
                for class_name in iter_cpp_template_type_names(text, "register_type"):
                    if path.name.endswith("TypeRegistration.cpp"):
                        self.static_registered_classes.add(class_name)
                for class_name, base_class, properties in iter_cpp_metadata_declarations(text):
                    self.metadata_declared_classes.add(class_name)
                    self.metadata_class_bases.setdefault(class_name, base_class)
                    if base_class is not None:
                        self.metadata_class_bases[class_name] = base_class
                    class_properties = self.metadata_properties.setdefault(class_name, {})
                    for cpp_property in properties:
                        class_properties[cpp_property.name] = cpp_property
        self._collect_builtin_gameplay_classes()

    def _collect_builtin_gameplay_classes(self) -> None:
        """Require the core registrar to consume the table before accepting its types."""
        table = self.repo_root / "src" / "core" / "CGameplayTypeTable.h"
        registration = self.repo_root / "src" / "core" / "CGameplayTypeRegistration.cpp"
        if not table.exists():
            return
        source = strip_cpp_comments(read_text_lossy(registration)) if registration.exists() else ""
        registered = (
            re.search(r"\bvoid\s+registerGameplayTypes\s*\(", source) is not None
            and "FN_GAMEPLAY_TYPES(FN_TYPE, FN_WRAPPED)" in source
        )
        text = strip_cpp_comments(read_text_lossy(table))
        row_pattern = re.compile(r"\bFN_(?:TYPE|WRAPPED)\(\s*([A-Za-z_]\w*)")
        for line_number, line in enumerate(text.splitlines(), start=1):
            calls = re.findall(r"\bFN_(?:TYPE|WRAPPED)\(", line)
            if not calls:
                continue
            matches = row_pattern.findall(line)
            row_classes = {name for name in matches if is_concrete_cpp_class_name(name)}
            if len(calls) != len(row_classes):
                self._issue(
                    table,
                    f"line {line_number}",
                    "unparseable gameplay type table row; rows must be one per line as "
                    "FN_TYPE(Class) or FN_WRAPPED(Class)",
                )
                continue
            if registered:
                self.static_registered_classes.update(row_classes)

    def _collect_plugin_classes(self) -> None:
        plugin_dir = self.repo_root / "res" / "plugins"
        for path in sorted(plugin_dir.glob("*.py")):
            info = self._parse_script(path)
            if info:
                self.plugin_info.append(info)
                self.python_registered_classes.update(info.registered_classes)
                self._merge_python_class_bases(info)

    def _load_global_configs(self) -> None:
        config_dir = self.repo_root / "res" / "config"
        for path in sorted(config_dir.glob("*.json")):
            data = self._load_json(path)
            if data is None:
                continue
            self.global_files[path] = data
            for key, value in data.items():
                self.global_entries[key] = ConfigEntry(key=key, data=value, path=path)
                if not is_runtime_registered_config(value):
                    self.data_only_config_ids.add(key)

    def _load_maps(self) -> None:
        maps_dir = self.repo_root / "res" / "maps"
        for directory in sorted(path for path in maps_dir.glob("*") if path.is_dir()):
            map_path = directory / "map.json"
            map_data = self._load_json(map_path)
            if map_data is None:
                continue
            config_entries: dict[str, ConfigEntry] = {}
            config_files: dict[Path, Any] = {}
            for path in sorted(directory.glob("*.json")):
                if path.name == "map.json":
                    continue
                data = self._load_json(path)
                if data is None:
                    continue
                config_files[path] = data
                for key, value in data.items():
                    config_entries[key] = ConfigEntry(key=key, data=value, path=path)
                    if not is_runtime_registered_config(value):
                        self.data_only_config_ids.add(key)
            script_info = self._parse_script(directory / "script.py")
            if script_info:
                self._merge_python_class_bases(script_info)
            self.map_contexts.append(
                MapContext(
                    name=directory.name,
                    directory=directory,
                    map_path=map_path,
                    map_data=map_data,
                    config_entries=config_entries,
                    config_files=config_files,
                    script_info=script_info,
                )
            )

    def _load_campaigns(self) -> None:
        campaigns_dir = self.repo_root / "res" / CAMPAIGNS_DIR_NAME
        if not campaigns_dir.is_dir():
            return
        for directory in sorted(path for path in campaigns_dir.glob("*") if path.is_dir()):
            manifest_path = directory / CAMPAIGN_MANIFEST_NAME
            data = self._load_json(manifest_path)
            if data is None:
                continue
            self.campaign_contexts.append(
                CampaignContext(name=directory.name, directory=directory, manifest_path=manifest_path, data=data)
            )

    def _merge_python_class_bases(self, info: ScriptInfo) -> None:
        for class_name, base_names in info.class_bases.items():
            self.python_class_bases.setdefault(class_name, set()).update(base_names)

    def _load_json(self, path: Path) -> dict[str, Any] | None:
        try:
            raw = path.read_bytes()
            # Even the smallest overflowing integer needs 19 digits. Fold all digits to zero for a
            # cheap precheck so large tile layers don't call a Python function for every cell.
            integer_parser = parseJsonInteger if b"0" * 19 in raw.translate(JSON_DIGIT_TABLE) else int
            data = json.loads(
                raw.decode("utf-8"),
                object_pairs_hook=self._reject_duplicate_keys(path),
                parse_constant=parseJsonFloat,
                parse_float=parseJsonFloat,
                parse_int=integer_parser,
            )
            if not isinstance(data, dict):
                self._issue(path, "$", "expected top-level JSON object")
                return None

            # Python's decoder may accept deeper trees than the recursive schema checks can
            # visit. Leave stack space for the caller, field formatting and diagnostic paths.
            max_depth = min(JSON_DEPTH_LIMIT - 1, sys.getrecursionlimit() - JSON_SCHEMA_STACK_RESERVE)
            check_strings = b"\\ud" in raw or b"\\uD" in raw
            if check_strings or raw.count(b"{") + raw.count(b"[") > max_depth:
                checkJsonTree(data, max_depth, check_strings)
            return data
        except FileNotFoundError:
            self._issue(path, "$", "missing required JSON file")
        except OSError as exc:
            self._issue(path, "$", f"cannot read JSON file: {exc.strerror}")
        except json.JSONDecodeError as exc:
            self._issue(path, f"line {exc.lineno} column {exc.colno}", exc.msg)
        except UnicodeDecodeError as exc:
            self._issue(path, f"byte {exc.start}", f"invalid UTF-8: {exc.reason}")
        except UnicodeEncodeError as exc:
            self._issue(path, "$", f"unpaired Unicode surrogate U+{ord(exc.object[exc.start]):04X}")
        except RecursionError:
            self._issue(path, "$", "JSON nesting exceeds the validator limit")
        except ValueError as exc:
            self._issue(path, "$", str(exc))
        return None

    def _reject_duplicate_keys(self, path: Path):
        def hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result = {}
            for key, value in pairs:
                if key in result:
                    self._issue(path, "$", f"duplicate JSON object key {json.dumps(key)}")
                result[key] = value
            return result

        return hook

    def _load_type_registration_exclusions(self) -> None:
        path = self.repo_root / TYPE_REGISTRATION_EXCLUSIONS_PATH
        if not path.exists():
            return
        data = self._load_json(path)
        if data is None:
            return
        exclusions = data.get("exclusions")
        if not isinstance(exclusions, list):
            self._issue(path, "exclusions", "expected array")
            return
        for index, raw_entry in enumerate(exclusions):
            location = f"exclusions[{index}]"
            exclusion = self._parse_registration_exclusion(path, location, raw_entry)
            if not exclusion:
                continue
            if exclusion.class_name in self.registration_exclusions:
                self._issue(path, f"{location}.className", f'duplicate exclusion for "{exclusion.class_name}"')
                continue
            if exclusion.class_name not in self._known_registration_exclusion_classes():
                self._issue(
                    path,
                    f"{location}.className",
                    f'excluded class "{exclusion.class_name}" is not metadata-declared or registered',
                )
                continue
            self.registration_exclusions[exclusion.class_name] = exclusion

    def _parse_registration_exclusion(self, path: Path, location: str, raw_entry: Any) -> RegistrationExclusion | None:
        if not isinstance(raw_entry, dict):
            self._issue(path, location, "expected exclusion object")
            return None
        class_name = raw_entry.get("className")
        reason = raw_entry.get("reason")
        owner_module = raw_entry.get("ownerModule")
        valid = True
        if not isinstance(class_name, str) or not class_name:
            self._issue(path, f"{location}.className", "expected non-empty class name")
            valid = False
        if not isinstance(reason, str) or not reason:
            self._issue(path, f"{location}.reason", "expected non-empty reason")
            valid = False
        if not isinstance(owner_module, str) or not owner_module:
            self._issue(path, f"{location}.ownerModule", "expected non-empty owner/module")
            valid = False
        allowed_uses = self._parse_registration_exclusion_allowed_uses(
            path, f"{location}.allowedUses", raw_entry.get("allowedUses", [])
        )
        if not valid or allowed_uses is None:
            return None
        return RegistrationExclusion(
            class_name=class_name,
            reason=reason,
            owner_module=owner_module,
            allowed_uses=tuple(allowed_uses),
        )

    def _parse_registration_exclusion_allowed_uses(
        self, path: Path, location: str, raw_uses: Any
    ) -> list[RegistrationExclusionUse] | None:
        if not isinstance(raw_uses, list):
            self._issue(path, location, "expected array")
            return None
        allowed_uses: list[RegistrationExclusionUse] = []
        for index, raw_use in enumerate(raw_uses):
            use_location = f"{location}[{index}]"
            if not isinstance(raw_use, dict):
                self._issue(path, use_location, "expected allowed use object")
                return None
            use_path = raw_use.get("path")
            use_config_location = raw_use.get("location")
            reason = raw_use.get("reason")
            valid = True
            if not isinstance(use_path, str) or not use_path:
                self._issue(path, f"{use_location}.path", "expected non-empty path")
                valid = False
            if not isinstance(use_config_location, str) or not use_config_location:
                self._issue(path, f"{use_location}.location", "expected non-empty location")
                valid = False
            if not isinstance(reason, str) or not reason:
                self._issue(path, f"{use_location}.reason", "expected non-empty reason")
                valid = False
            if not valid:
                return None
            allowed_uses.append(RegistrationExclusionUse(path=use_path, location=use_config_location, reason=reason))
        return allowed_uses

    def _known_registration_exclusion_classes(self) -> set[str]:
        return (
            self.fallback_registered_classes
            | self.metadata_declared_classes
            | self.static_registered_classes
            | self.python_registered_classes
        )

    def _validate_type_registration_coverage(self) -> None:
        """Exhaustively assert that every metadata-declared (``V_META``) engine type is
        accounted for -- either registered as constructible content (static engine types or
        Python plugin registration) or explicitly listed as an intentional exclusion in
        ``scripts/type_registration_exclusions.json``.

        A ``V_META`` type that is neither registered nor excluded is a latent hazard: the
        loader can be asked to build it by name from content and will fail at runtime with
        no static warning, and the exclusion manifest silently stops being authoritative.
        This audit closes that gap so adding a new reflected type forces a deliberate
        choice -- wire it into a ``register*Types`` call / plugin, or document why it is
        constructed only from C++ -- rather than leaving it unreachable by accident.

        Registration is the raw union of the fallback/static/Python registered sets
        (exclusions are NOT subtracted here, unlike ``_constructible_classes``): a type may
        legitimately be both registered for serialization and excluded from content
        instantiation, and either fact is enough to make it "accounted for".
        """
        registered = self.fallback_registered_classes | self.static_registered_classes | self.python_registered_classes
        manifest_path = self.repo_root / TYPE_REGISTRATION_EXCLUSIONS_PATH
        for class_name in sorted(self.metadata_declared_classes):
            if class_name in registered or class_name in self.registration_exclusions:
                continue
            base = self.metadata_class_bases.get(class_name)
            base_hint = f' (extends "{base}")' if base else ""
            self._issue(
                manifest_path,
                "exclusions",
                f'metadata-declared type "{class_name}"{base_hint} is neither registered as '
                "constructible content nor listed as an intentional exclusion; register it "
                "through CTypes (static/Python) or add an exclusion entry with a reason",
            )

    def _parse_script(self, path: Path) -> ScriptInfo | None:
        if not path.exists():
            return None
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            self._issue(path, f"line {exc.lineno or 0}", exc.msg)
            return None
        analyzer = ScriptAnalyzer(path)
        analyzer.visit(tree)
        TriggerAnalyzer(analyzer.info).visit(tree)
        return analyzer.info

    def _validate_global_configs(self) -> None:
        # Parse the creature type catalog first so every subsequent config entry check
        # (global and map-local) sees the resolved canonical type set.
        self._validate_creature_type_catalog()
        visible = self._registered_entries(self.global_entries)
        known_classes = self._constructible_classes()
        for entry in self.global_entries.values():
            self._validate_config_entry(entry, visible, known_classes)
        self._validate_crafting_refs()
        self._validate_artifact_sets()
        self._validate_creature_archetype_naming()
        self._validate_duplicate_player_selectable_race_labels(visible)
        self._validate_required_production_archetypes(visible)
        self._validate_profile_configs()

    def _validate_map_context(self, context: MapContext) -> None:
        visible = self._visible_entries(context)
        known_classes = self._known_classes(context)
        archetype_ids = self._archetype_definition_ids(visible)
        for entry in context.config_entries.values():
            self._validate_config_entry(entry, visible, known_classes)
        self._validate_top_level_ref_cycles(context, visible)
        self._validate_map_json(context, visible, known_classes, archetype_ids)
        self._validate_map_entry_placement(context, visible)
        self._validate_map_assets(context)
        self._validate_dialogs(context, visible)
        self._validate_script_refs(context, visible, known_classes, archetype_ids)
        self._validateClassQuestGrants(context, visible)
        self._validate_gooby_runtime_names(context)
        self._validate_class_id_references(context, visible)
        self._validate_script_property_hygiene(context)
        self._validate_quest_state_transitions(context)
        self._validate_amulet_quest_actor(context, visible)
        self._validate_campaign_script_usage(context)

    def _validate_campaign_script_usage(self, context: MapContext) -> None:
        """Check a map script's campaign declarations and completion reports.

        Every complete_scenario outcome literal must be a declared
        CAMPAIGN_OUTCOMES member, and every fallback_map literal must resolve
        to an existing map (mirroring the changeMap target check it replaces).
        """
        info = context.script_info
        if not info:
            return
        map_names = {map_context.name for map_context in self.map_contexts}
        for lineno in info.campaign_outcome_invalid_lines:
            self._issue(
                info.path,
                f"line {lineno}",
                f"{SCRIPT_CAMPAIGN_OUTCOMES_CONSTANT} must be a literal tuple or list of outcome strings",
            )
        for lineno in info.campaign_completion_invalid_lines:
            self._issue(info.path, f"line {lineno}", "complete_scenario outcome must be a string literal")
        for lineno in info.campaign_fallback_invalid_lines:
            self._issue(
                info.path,
                f"line {lineno}",
                f"complete_scenario {SCRIPT_CAMPAIGN_FALLBACK_KEYWORD} must be a string literal or None",
            )
        for call in info.campaign_completions:
            if info.campaign_outcomes is None:
                self._issue(
                    info.path,
                    call.location,
                    f"complete_scenario is used but the script declares no {SCRIPT_CAMPAIGN_OUTCOMES_CONSTANT}",
                )
            elif call.value not in info.campaign_outcomes:
                self._issue(
                    info.path,
                    call.location,
                    f'outcome "{call.value}" is not declared in {SCRIPT_CAMPAIGN_OUTCOMES_CONSTANT}',
                )
        for call in info.campaign_fallbacks:
            if call.value not in map_names:
                expected = f"res/maps/{call.value}/map.json"
                self._issue(info.path, call.location, f"map transition target is missing {expected}")

    def _validate_campaigns(self) -> None:
        map_contexts_by_name = {map_context.name: map_context for map_context in self.map_contexts}
        for context in self.campaign_contexts:
            self._validate_campaign_manifest(context, map_contexts_by_name)

    def _validate_campaign_manifest(
        self, context: CampaignContext, map_contexts_by_name: dict[str, MapContext]
    ) -> None:
        path = context.manifest_path
        data = context.data
        for key in sorted(CAMPAIGN_MANIFEST_REQUIRED_KEYS - set(data)):
            self._issue(path, "$", f'missing required key "{key}"')
        for key in sorted(set(data) - CAMPAIGN_MANIFEST_KEYS):
            self._issue(path, "$", f'unknown key "{key}"')
        if "format" in data and data["format"] != CAMPAIGN_FORMAT:
            self._issue(path, "$.format", f'expected "{CAMPAIGN_FORMAT}"')
        if "schemaVersion" in data and data["schemaVersion"] != CAMPAIGN_SCHEMA_VERSION:
            self._issue(path, "$.schemaVersion", f"expected {CAMPAIGN_SCHEMA_VERSION}")
        if "campaignId" in data and data["campaignId"] != context.name:
            self._issue(path, "$.campaignId", f'must match its directory name "{context.name}"')
        for key in ("title", "description", "completionText"):
            if key in data and not (isinstance(data[key], str) and data[key]):
                self._issue(path, f"$.{key}", "must be a non-empty string")
        if "artwork" in data:
            self._validate_campaign_artwork(path, "$.artwork", data["artwork"])
        scenarios = data.get("scenarios")
        if "scenarios" in data and not (isinstance(scenarios, dict) and scenarios):
            self._issue(path, "$.scenarios", "expected a non-empty object of scenarios")
            return
        if not isinstance(scenarios, dict):
            return
        start = data.get("start")
        if "start" in data and (not isinstance(start, str) or start not in scenarios):
            self._issue(path, "$.start", "must name a scenario in this campaign")
            start = None
        for scenario_id, scenario in scenarios.items():
            self._validate_campaign_scenario(path, scenario_id, scenario, scenarios, map_contexts_by_name)
        if isinstance(start, str) and start in scenarios:
            self._validate_campaign_graph(path, start, scenarios)

    def _validate_campaign_scenario(
        self,
        path: Path,
        scenario_id: str,
        scenario: Any,
        scenarios: dict[str, Any],
        map_contexts_by_name: dict[str, MapContext],
    ) -> None:
        location = f"$.scenarios.{scenario_id}"
        if not isinstance(scenario, dict):
            self._issue(path, location, "expected a scenario object")
            return
        for key in sorted(CAMPAIGN_SCENARIO_REQUIRED_KEYS - set(scenario)):
            self._issue(path, location, f'missing required key "{key}"')
        for key in sorted(set(scenario) - CAMPAIGN_SCENARIO_KEYS):
            self._issue(path, location, f'unknown key "{key}"')
        for key in ("map", "title", "briefing", "epilogue"):
            if key in scenario and not (isinstance(scenario[key], str) and scenario[key]):
                self._issue(path, f"{location}.{key}", "must be a non-empty string")
        if "artwork" in scenario:
            self._validate_campaign_artwork(path, f"{location}.artwork", scenario["artwork"])
        map_name = scenario.get("map")
        map_context = map_contexts_by_name.get(map_name) if isinstance(map_name, str) else None
        if isinstance(map_name, str) and map_name and map_context is None:
            self._issue(path, f"{location}.map", f"map transition target is missing res/maps/{map_name}/map.json")
        routes = scenario.get("next")
        if "next" in scenario and not isinstance(routes, dict):
            self._issue(path, f"{location}.next", "expected an object mapping outcome to scenario id")
            routes = None
        if isinstance(routes, dict):
            for outcome, target in routes.items():
                if not isinstance(target, str) or target not in scenarios:
                    self._issue(path, f"{location}.next.{outcome}", "must name a scenario in this campaign")
            self._validate_campaign_scenario_outcomes(path, location, map_name, map_context, routes)
        self._validate_campaign_carryover(path, location, scenario.get("carryover"))

    def _validate_campaign_artwork(self, path: Path, location: str, artwork: Any) -> None:
        if not isinstance(artwork, str) or not artwork:
            self._issue(path, location, "must be a non-empty string")
            return
        if (
            not artwork.startswith("images/")
            or not artwork.endswith(".png")
            or any(part in artwork for part in ("..", "\\", ":"))
        ):
            self._issue(path, location, "must be an images/...png resource without traversal or absolute paths")
            return
        resource_root = (self.repo_root / "res").resolve()
        resource_path = (resource_root / artwork).resolve()
        if not resource_path.is_relative_to(resource_root) or not resource_path.is_file():
            self._issue(path, location, "must reference an existing PNG resource under res/")

    def _validate_campaign_scenario_outcomes(
        self, path: Path, location: str, map_name: Any, map_context: MapContext | None, routes: dict[str, Any]
    ) -> None:
        """Cross-check manifest routing against the map script's declarations.

        A non-terminal scenario must route only outcomes its map declares, and
        must route *every* outcome the map's script can report — an unrouted
        report would raise CampaignError at runtime. Terminal scenarios (empty
        ``next``) complete the campaign on any reported outcome.
        """
        if map_context is None or not routes:
            return
        script_info = map_context.script_info
        declared = script_info.campaign_outcomes if script_info else None
        if declared is None:
            self._issue(
                path,
                f"{location}.next",
                f'map "{map_name}" script declares no {SCRIPT_CAMPAIGN_OUTCOMES_CONSTANT}'
                " but this scenario routes outcomes",
            )
            return
        for outcome in sorted(set(routes) - declared):
            self._issue(
                path,
                f"{location}.next.{outcome}",
                f"outcome is not declared in res/maps/{map_name}/script.py {SCRIPT_CAMPAIGN_OUTCOMES_CONSTANT}",
            )
        if script_info:
            for call in script_info.campaign_completions:
                if call.value not in routes:
                    self._issue(
                        path,
                        f"{location}.next",
                        f'map "{map_name}" can report outcome "{call.value}" ({call.location})'
                        " which this non-terminal scenario does not route",
                    )

    def _validate_campaign_carryover(self, path: Path, location: str, carryover: Any) -> None:
        if carryover is None:
            return
        if not isinstance(carryover, dict):
            self._issue(path, f"{location}.carryover", "expected an object")
            return
        for key in sorted(set(carryover) - CAMPAIGN_CARRYOVER_KEYS):
            self._issue(path, f"{location}.carryover", f'unknown carryover key "{key}"')
        if all(key in carryover for key in CAMPAIGN_CARRYOVER_ITEM_KEYS):
            allow, deny = CAMPAIGN_CARRYOVER_ITEM_KEYS
            self._issue(path, f"{location}.carryover", f'may use "{allow}" or "{deny}", not both')
        if CAMPAIGN_CARRYOVER_GOLD_MAX in carryover:
            gold_max = carryover[CAMPAIGN_CARRYOVER_GOLD_MAX]
            if not isinstance(gold_max, int) or isinstance(gold_max, bool) or gold_max < 0:
                self._issue(
                    path,
                    f"{location}.carryover.{CAMPAIGN_CARRYOVER_GOLD_MAX}",
                    "must be a non-negative integer",
                )
        for key in CAMPAIGN_CARRYOVER_ITEM_KEYS:
            if key not in carryover:
                continue
            items = carryover[key]
            if not isinstance(items, list) or not all(isinstance(item, str) and item for item in items):
                self._issue(path, f"{location}.carryover.{key}", "must be a list of non-empty item ids")
                continue
            for item in items:
                if item not in self.global_entries:
                    self._issue(path, f"{location}.carryover.{key}", f'unknown item ref "{item}"')

    def _validate_campaign_graph(self, path: Path, start: str, scenarios: dict[str, Any]) -> None:
        """Reachability, acyclicity, and terminal checks for the scenario DAG.

        Campaign transitions reload destination maps fresh (forward-only), so
        the graph must be acyclic and every scenario reachable from ``start``,
        with at least one reachable terminal scenario ending the campaign.
        """

        def edges(scenario_id: str) -> list[str]:
            scenario = scenarios.get(scenario_id)
            if not isinstance(scenario, dict):
                return []
            routes = scenario.get("next")
            if not isinstance(routes, dict):
                return []
            return sorted({target for target in routes.values() if isinstance(target, str) and target in scenarios})

        reachable: set[str] = set()
        frontier = [start]
        while frontier:
            scenario_id = frontier.pop()
            if scenario_id in reachable:
                continue
            reachable.add(scenario_id)
            frontier.extend(edges(scenario_id))
        for scenario_id in sorted(set(scenarios) - reachable):
            self._issue(path, f"$.scenarios.{scenario_id}", 'unreachable from the campaign "start" scenario')

        in_progress: set[str] = set()
        finished: set[str] = set()
        cycle_reported = False

        def visit(scenario_id: str) -> None:
            nonlocal cycle_reported
            if scenario_id in finished or cycle_reported:
                return
            if scenario_id in in_progress:
                self._issue(
                    path, "$.scenarios", "campaign scenario graph must be acyclic (transitions are forward-only)"
                )
                cycle_reported = True
                return
            in_progress.add(scenario_id)
            for target in edges(scenario_id):
                visit(target)
            in_progress.discard(scenario_id)
            finished.add(scenario_id)

        visit(start)

        def is_terminal(scenario_id: str) -> bool:
            scenario = scenarios.get(scenario_id)
            return isinstance(scenario, dict) and scenario.get("next") == {}

        if not cycle_reported and not any(is_terminal(scenario_id) for scenario_id in reachable):
            self._issue(path, "$.scenarios", 'no reachable terminal scenario (a scenario with an empty "next")')

    def _visible_entries(self, context: MapContext) -> dict[str, ConfigEntry]:
        visible = dict(self.global_entries)
        visible.update(context.config_entries)
        return self._registered_entries(visible)

    def _registered_entries(self, entries: dict[str, ConfigEntry]) -> dict[str, ConfigEntry]:
        """The subset of config entries the runtime loader actually registers.

        Mirrors CObjectHandler::registerConfig via is_runtime_registered_config:
        data-only entries (an object without "class"/"ref") are dropped from the
        visibility map so that script spawn/item calls and object-node refs which
        name them are rejected here instead of silently failing at runtime.  The
        entries themselves still live in global_entries/config_entries, so their
        dedicated file-level validators (profiles, crafting, artifact sets, the
        creature type catalog) keep running.
        """
        return {key: entry for key, entry in entries.items() if is_runtime_registered_config(entry.data)}

    def _unresolvable_config_message(self, label: str, name: str) -> str:
        """Message for a config reference the runtime cannot resolve.

        Distinguishes a reference to a DATA-ONLY entry -- one the runtime config
        loader skips at registration (CObjectHandler::registerConfig), so it can
        never be instantiated, granted, or resolved -- from a plain unknown id.
        """
        if name in self.data_only_config_ids:
            return (
                f'{label} "{name}" names a data-only config entry (an object without "class"/"ref"); '
                f"the runtime config loader never registers such entries, so the reference cannot "
                f"resolve at runtime"
            )
        return f'unknown {label} "{name}"'

    def _known_classes(self, context: MapContext) -> set[str]:
        return self._constructible_classes(context.script_info.registered_classes if context.script_info else set())

    def _constructible_classes(self, extra_registered_classes: set[str] | None = None) -> set[str]:
        classes = (
            self.fallback_registered_classes
            | self.static_registered_classes
            | self.python_registered_classes
            | set(extra_registered_classes or set())
        )
        return classes - set(self.registration_exclusions)

    def _validate_config_entry(
        self, entry: ConfigEntry, visible: dict[str, ConfigEntry], known_classes: set[str]
    ) -> None:
        self._validate_object_shape(entry.path, entry.key, entry.data)
        self._validate_refs(entry.path, entry.key, entry.data, visible)
        self._validate_object_classes(entry.path, entry.key, entry.data, known_classes)
        self._validate_object_properties(entry.path, entry.key, entry.data, visible, known_classes)
        self._validate_creature_class_actions_levelling(entry.path, entry.key, entry.data, visible)
        self._validate_creature_class_property(entry.path, entry.key, entry.data, visible)
        self._validate_creature_race_definition(entry.path, entry.key, entry.data, visible)
        self._validate_interaction_self_target(entry.path, entry.key, entry.data, visible)
        if self._entry_is_quest(entry, visible):
            description = self._effective_property_value(entry.data, "description", visible)
            if not isinstance(description, str) or not description.strip():
                self._issue(entry.path, f"{entry.key}.properties.description", "expected non-empty quest description")

    def _validate_object_shape(self, path: Path, location: str, value: Any) -> None:
        if isinstance(value, dict):
            has_ref = "ref" in value
            has_class = "class" in value
            is_object_node = has_ref or (has_class and ("properties" in value or set(value) <= OBJECT_SCHEMA_KEYS))
            if is_object_node and has_ref and has_class:
                self._issue(path, location, 'object node must not define both "ref" and "class"')
            if is_object_node:
                unexpected = sorted(set(value) - OBJECT_SCHEMA_KEYS)
                if unexpected:
                    self._issue(path, location, f"object node has unsupported keys: {', '.join(unexpected)}")
                properties = value.get("properties")
                if "properties" in value and not isinstance(properties, dict):
                    self._issue(path, f"{location}.properties", "expected object")
            for key, child in value.items():
                self._validate_object_shape(path, append_field(location, key), child)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_object_shape(path, append_index(location, index), child)

    def _validate_object_classes(
        self, path: Path, location: str, value: Any, known_classes: set[str], in_object_node: bool = True
    ) -> None:
        if isinstance(value, dict):
            is_object_node = self._is_object_node(value)
            class_name = value.get("class")
            if is_object_node or in_object_node:
                class_location = f"{location}.class"
                if (
                    isinstance(class_name, str)
                    and class_name not in known_classes
                    and not self._excluded_use_is_allowed(path, class_location, class_name)
                ):
                    self._issue(path, class_location, self._class_reference_message(class_name, "class"))
                elif class_name is not None and not isinstance(class_name, str):
                    self._issue(path, class_location, "expected string class name")
            for key, child in value.items():
                self._validate_object_classes(path, append_field(location, key), child, known_classes, is_object_node)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_object_classes(path, append_index(location, index), child, known_classes, False)

    def _validate_refs(self, path: Path, location: str, value: Any, visible: dict[str, ConfigEntry]) -> None:
        if isinstance(value, dict):
            ref = value.get("ref")
            if ref is not None:
                ref_location = append_field(location, "ref")
                if not isinstance(ref, str):
                    self._issue(path, ref_location, "expected string ref")
                elif ref not in visible:
                    self._issue(path, ref_location, self._unresolvable_config_message("ref", ref))
            for key, child in value.items():
                self._validate_refs(path, append_field(location, key), child, visible)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_refs(path, append_index(location, index), child, visible)

    def _validate_object_properties(
        self, path: Path, location: str, value: Any, visible: dict[str, ConfigEntry], known_classes: set[str]
    ) -> None:
        if isinstance(value, dict):
            if self._is_object_node(value):
                self._validate_object_node_properties(path, location, value, visible, known_classes)
            for key, child in value.items():
                self._validate_object_properties(path, append_field(location, key), child, visible, known_classes)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_object_properties(path, append_index(location, index), child, visible, known_classes)

    def _validate_object_node_properties(
        self,
        path: Path,
        location: str,
        value: dict[str, Any],
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
    ) -> None:
        properties = value.get("properties")
        if not isinstance(properties, dict):
            return
        class_name = self._effective_object_class(value, visible)
        if not class_name:
            return

        levels = properties.get(CREATURE_LEVELLING_PROPERTY)
        if isinstance(levels, dict) and (
            self._class_inherits_from(class_name, CREATURE_BASE_CLASS)
            or self._class_inherits_from(class_name, CREATURE_CLASS_CONSTRUCTOR_CLASS)
        ):
            self._validateUnlockLevels(path, location, levels)

        if class_name in self.python_registered_classes:
            return
        property_schema = self._metadata_property_schema(class_name)
        if property_schema is None:
            return
        dynamic_properties = REVIEWED_DYNAMIC_PROPERTIES.get(class_name, set())
        properties_location = append_field(location, "properties")
        for property_name, property_value in properties.items():
            if property_name in property_schema:
                self._validate_property_value_type(
                    path,
                    append_field(properties_location, property_name),
                    class_name,
                    property_schema[property_name],
                    property_value,
                    visible,
                    known_classes,
                )
                continue
            if property_name not in dynamic_properties and not self._is_reviewed_dynamic_property(
                class_name, property_name
            ):
                self._issue(
                    path,
                    append_field(properties_location, property_name),
                    f'unknown property "{property_name}" for class "{class_name}"',
                )
        self._validate_creature_class_main_stat(path, properties_location, class_name, properties)
        self._validate_creature_race_reference(
            path, properties_location, class_name, properties, visible, known_classes
        )

    def _validate_creature_race_reference(
        self,
        path: Path,
        properties_location: str,
        class_name: str,
        properties: dict[str, Any],
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
    ) -> None:
        """Verify a CCreature.race resolves to a CCreatureRace definition.

        A creature names its race archetype through the "race" property, which the
        engine resolves through the same ref/config machinery as any object node.  The
        value must be an object node ({"ref": "<raceId>"} or an inline {"class": ...})
        whose effective engine class is -- or inherits from -- CCreatureRace.  An
        unknown reference, a reference to a config whose class is not a CCreatureRace,
        or a wrong-typed (non-object / class-less) "race" value would silently resolve
        to no/wrong race at load time, so each is reported against the exact path
        (e.g. configId.properties.race.ref).  CCreature configs do not declare a "race"
        property on current content, so this check is vacuously satisfied (forward
        guarding) until such configs are authored.
        """
        if class_name != CREATURE_BASE_CLASS and not self._class_inherits_from(class_name, CREATURE_BASE_CLASS):
            return
        if CREATURE_RACE_PROPERTY not in properties:
            return
        race_value = properties[CREATURE_RACE_PROPERTY]
        race_location = append_field(properties_location, CREATURE_RACE_PROPERTY)
        if not isinstance(race_value, dict):
            self._issue(
                path,
                race_location,
                f'property "{CREATURE_RACE_PROPERTY}" for class "{class_name}" expected object inheriting from '
                f'"{CREATURE_RACE_BASE_CLASS}"; got {json_value_kind(race_value)}',
            )
            return
        ref = race_value.get("ref")
        declared_class = race_value.get("class")
        if isinstance(ref, str):
            reference_location = append_field(race_location, "ref")
        elif isinstance(declared_class, str):
            reference_location = append_field(race_location, "class")
        else:
            reference_location = race_location
        if isinstance(ref, str) and ref not in visible:
            self._issue(
                path,
                reference_location,
                f'property "{CREATURE_RACE_PROPERTY}" for class "{class_name}" references unknown id "{ref}"; '
                f'expected a "{CREATURE_RACE_BASE_CLASS}" definition',
            )
            return
        actual_class = self._effective_object_class(race_value, visible)
        if actual_class is None:
            self._issue(
                path,
                reference_location,
                f'property "{CREATURE_RACE_PROPERTY}" for class "{class_name}" expected object inheriting from '
                f'"{CREATURE_RACE_BASE_CLASS}"; got object without class/ref',
            )
            return
        if actual_class not in known_classes:
            return
        if actual_class != CREATURE_RACE_BASE_CLASS and not self._class_inherits_from(
            actual_class, CREATURE_RACE_BASE_CLASS
        ):
            self._issue(
                path,
                reference_location,
                f'property "{CREATURE_RACE_PROPERTY}" for class "{class_name}" expected object inheriting from '
                f'"{CREATURE_RACE_BASE_CLASS}"; got "{actual_class}"',
            )

    def _validate_creature_class_main_stat(
        self,
        path: Path,
        properties_location: str,
        class_name: str,
        properties: dict[str, Any],
    ) -> None:
        """Verify a CCreatureClass.mainStat names a numeric CStats property.

        The engine resolves a creature class's main stat through
        ``CStats::getNumericProperty(mainStat)`` (CStats::getMainValue), so a
        non-empty ``mainStat`` must name one of CStats' numeric (int) metadata
        properties.  Empty, non-string, or typo values (e.g. "strenght") would
        resolve to a zero main value at runtime, so they are rejected here with the
        exact class config location.  The allowed names are derived from the live
        CStats metadata schema, so this stays in lockstep with src/core/CStats.h.
        ``CCreatureClass`` archetypes do not exist on current content, so this check
        is vacuously satisfied (forward-guarding) until they are authored.
        """
        if class_name != CREATURE_CLASS_OBJECT_CLASS and not self._class_inherits_from(
            class_name, CREATURE_CLASS_OBJECT_CLASS
        ):
            return
        if CREATURE_CLASS_MAIN_STAT_PROPERTY not in properties:
            return
        main_stat = properties[CREATURE_CLASS_MAIN_STAT_PROPERTY]
        main_stat_location = append_field(properties_location, CREATURE_CLASS_MAIN_STAT_PROPERTY)
        if not isinstance(main_stat, str) or not main_stat:
            self._issue(
                path,
                main_stat_location,
                f'property "{CREATURE_CLASS_MAIN_STAT_PROPERTY}" for class "{class_name}" '
                f"expected a non-empty numeric {MAIN_STAT_SCHEMA_CLASS} property name; "
                f"got {json_value_kind(main_stat)}",
            )
            return
        allowed_stats = self._numeric_main_stat_names()
        if allowed_stats is None:
            return
        if main_stat not in allowed_stats:
            self._issue(
                path,
                main_stat_location,
                f'property "{CREATURE_CLASS_MAIN_STAT_PROPERTY}" for class "{class_name}" '
                f'value "{main_stat}" is not a numeric {MAIN_STAT_SCHEMA_CLASS} property; '
                f"expected one of {', '.join(sorted(allowed_stats))}",
            )

    def _numeric_main_stat_names(self) -> set[str] | None:
        """Return CStats' numeric (int) metadata property names, or None if absent.

        Derived from the live CStats metadata schema so the allowed set never drifts
        from src/core/CStats.h.  Returns None when CStats metadata is unavailable
        (e.g. before the native sources exist), leaving the check inert rather than
        guessing a stat set.
        """
        property_schema = self._metadata_property_schema(MAIN_STAT_SCHEMA_CLASS)
        if not property_schema:
            return None
        return {
            cpp_property.name
            for cpp_property in property_schema.values()
            if cpp_property.type_token == MAIN_STAT_NUMERIC_TYPE_TOKEN
        }

    def _effective_object_class(
        self, value: dict[str, Any], visible: dict[str, ConfigEntry], seen_refs: set[str] | None = None
    ) -> str | None:
        class_name = value.get("class")
        if isinstance(class_name, str):
            return class_name
        ref = value.get("ref")
        if not isinstance(ref, str):
            return None
        seen = set(seen_refs or set())
        if ref in seen:
            return None
        seen.add(ref)
        ref_entry = visible.get(ref)
        if ref_entry is None or not isinstance(ref_entry.data, dict):
            return None
        return self._effective_object_class(ref_entry.data, visible, seen)

    def _metadata_property_schema(
        self, class_name: str, seen_classes: set[str] | None = None
    ) -> dict[str, CppMetadataProperty] | None:
        if seen_classes is None and class_name in self._metadata_property_schema_cache:
            return self._metadata_property_schema_cache[class_name]
        if class_name not in self.metadata_class_bases and class_name not in self.metadata_properties:
            if seen_classes is None:
                self._metadata_property_schema_cache[class_name] = None
            return None
        seen = set(seen_classes or set())
        if class_name in seen:
            return {}
        seen.add(class_name)
        properties: dict[str, CppMetadataProperty] = {}
        base_class = self.metadata_class_bases.get(class_name)
        if base_class:
            base_properties = self._metadata_property_schema(base_class, seen)
            if base_properties:
                properties.update(base_properties)
        for property_name, type_token in REVIEWED_DYNAMIC_PROPERTY_TYPES.get(class_name, {}).items():
            properties[property_name] = CppMetadataProperty(class_name, property_name, type_token)
        properties.update(self.metadata_properties.get(class_name, {}))
        if seen_classes is None:
            self._metadata_property_schema_cache[class_name] = properties
        return properties

    def _validate_property_value_type(
        self,
        path: Path,
        location: str,
        class_name: str,
        cpp_property: CppMetadataProperty,
        value: Any,
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
    ) -> None:
        expected_base_class = expected_cpp_object_base_class(cpp_property.type_token)
        # A primitive-collection wrapper property (EPIC_03/STORY_04) may use either the legacy
        # object-shape ({"class": ..., "properties": {"values": ...}}) or the current flattened shape
        # (a bare JSON array for list wrappers, a bare class-less JSON object for map wrappers). Accept
        # the flattened shape here; the legacy object-shape (a dict carrying "class"/"ref") falls
        # through to the standard object-node compatibility check below.
        if expected_base_class in PRIMITIVE_LIST_WRAPPER_CLASSES and isinstance(value, list):
            return
        if (
            expected_base_class in PRIMITIVE_MAP_WRAPPER_CLASSES
            and isinstance(value, dict)
            and "class" not in value
            and "ref" not in value
        ):
            return
        expected_kind = expected_json_property_kind(cpp_property.type_token)
        if expected_kind is None:
            return
        actual_kind = json_value_kind(value)
        if actual_kind != expected_kind:
            self._issue(
                path,
                location,
                f'property "{cpp_property.name}" for class "{class_name}" expected {expected_kind}; got {actual_kind}',
            )
            return
        if expected_base_class is not None:
            self._validate_property_object_compatibility(
                path,
                location,
                class_name,
                cpp_property,
                value,
                expected_base_class,
                visible,
                known_classes,
            )

    def _validate_property_object_compatibility(
        self,
        path: Path,
        location: str,
        class_name: str,
        cpp_property: CppMetadataProperty,
        value: Any,
        expected_base_class: str,
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
    ) -> None:
        if isinstance(value, list):
            for index, item in enumerate(value):
                self._validate_property_object_value_compatibility(
                    path,
                    append_index(location, index),
                    class_name,
                    cpp_property,
                    item,
                    expected_base_class,
                    visible,
                    known_classes,
                )
            return
        self._validate_property_object_value_compatibility(
            path,
            location,
            class_name,
            cpp_property,
            value,
            expected_base_class,
            visible,
            known_classes,
        )

    def _validate_property_object_value_compatibility(
        self,
        path: Path,
        location: str,
        class_name: str,
        cpp_property: CppMetadataProperty,
        value: Any,
        expected_base_class: str,
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
    ) -> None:
        if not isinstance(value, dict):
            self._issue(
                path,
                location,
                (
                    f'property "{cpp_property.name}" for class "{class_name}" expected object inheriting from '
                    f'"{expected_base_class}"; got {json_value_kind(value)}'
                ),
            )
            return
        actual_class = self._effective_object_class(value, visible)
        if actual_class is None:
            self._issue(
                path,
                location,
                (
                    f'property "{cpp_property.name}" for class "{class_name}" expected object inheriting from '
                    f'"{expected_base_class}"; got object without class/ref'
                ),
            )
            return
        if actual_class not in known_classes:
            return
        if not self._class_inherits_from(actual_class, expected_base_class):
            self._issue(
                path,
                location,
                (
                    f'property "{cpp_property.name}" for class "{class_name}" expected object inheriting from '
                    f'"{expected_base_class}"; got "{actual_class}"'
                ),
            )

    def _class_inherits_from(self, class_name: str, expected_base_class: str) -> bool:
        seen: set[str] = set()
        stack = [class_name]
        while stack:
            current = stack.pop()
            if current == expected_base_class:
                return True
            if current in seen:
                continue
            seen.add(current)
            base_class = self.metadata_class_bases.get(current)
            if base_class:
                stack.append(base_class)
            stack.extend(self.python_class_bases.get(current, set()))
        return False

    def _is_reviewed_dynamic_property(self, class_name: str, property_name: str) -> bool:
        for lineage_class in self._metadata_class_lineage(class_name):
            prefixes = REVIEWED_DYNAMIC_PROPERTY_PREFIXES.get(lineage_class, ())
            if any(property_name.startswith(prefix) for prefix in prefixes):
                return True
        return False

    def _metadata_class_lineage(self, class_name: str) -> tuple[str, ...]:
        lineage: list[str] = []
        seen: set[str] = set()
        current: str | None = class_name
        while current and current not in seen:
            lineage.append(current)
            seen.add(current)
            current = self.metadata_class_bases.get(current)
        return tuple(lineage)

    def _validate_top_level_ref_cycles(self, context: MapContext, visible: dict[str, ConfigEntry]) -> None:
        for entry in list(context.config_entries.values()) + list(self.global_entries.values()):
            seen: list[str] = []
            current = entry
            while isinstance(current.data, dict) and isinstance(current.data.get("ref"), str):
                ref = current.data["ref"]
                if current.key in seen:
                    cycle = " -> ".join([*seen, current.key])
                    self._issue(entry.path, f"{entry.key}.ref", f"cyclic ref chain: {cycle}")
                    break
                seen.append(current.key)
                next_entry = visible.get(ref)
                if next_entry is None:
                    break
                current = next_entry

    def _validate_map_json(
        self,
        context: MapContext,
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
        archetype_ids: set[str],
    ) -> None:
        data = context.map_data
        layers = data.get("layers")
        if not isinstance(layers, list):
            self._issue(context.map_path, "layers", "expected array")
            return
        width = data.get("width")
        height = data.get("height")
        tile_types = tile_types_by_id(data)
        for layer_index, layer in enumerate(layers):
            layer_location = f"layers[{layer_index}]"
            if not isinstance(layer, dict):
                self._issue(context.map_path, layer_location, "expected object")
                continue
            layer_type = layer.get("type")
            if layer_type == "tilelayer":
                self._validate_tile_layer(
                    context, layer, layer_location, width, height, tile_types, visible, known_classes, archetype_ids
                )
            elif layer_type == "objectgroup":
                self._validate_object_layer(context, layer, layer_location, visible, known_classes, archetype_ids)

    def _validate_map_entry_placement(self, context: MapContext, visible: dict[str, ConfigEntry]) -> None:
        # A StartEvent's onEnter fires the instant a creature arrives on its tile and then
        # removes itself (the arrival-intro pattern). The player is placed on the map's entry
        # tile at load time via a real move, so if the entry tile coincides with a StartEvent
        # the intro fires -- and the event deletes itself -- before gameplay begins. The stdio
        # walkthroughs then look the start object up by name and find nothing. Require the
        # entry to sit off the StartEvent (as kadath does) so the player walks onto it.
        data = context.map_data
        if not isinstance(data, dict):
            return
        entry = _parse_entry_coords(data.get("properties"))
        if entry is None:
            return
        entry_x, entry_y, entry_z = entry
        for obj in iter_map_objects(data):
            type_name = obj.get("type")
            if not isinstance(type_name, str) or type_name not in visible:
                continue
            resolved = self._resolve_entry(visible[type_name], visible)
            if not isinstance(resolved.data, dict) or resolved.data.get("class") != "StartEvent":
                continue
            width = obj.get("width")
            height = obj.get("height")
            if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
                continue
            obj_x = obj.get("x")
            obj_y = obj.get("y")
            if not isinstance(obj_x, int) or not isinstance(obj_y, int):
                continue
            if (obj_x // width, obj_y // height, 0) == (entry_x, entry_y, entry_z):
                self._issue(
                    context.map_path,
                    "properties (player entry)",
                    f"player entry ({entry_x}, {entry_y}) sits on self-removing StartEvent "
                    f'"{obj.get("name", type_name)}"; offset the entry so the event survives spawn',
                )

    def _validate_map_assets(self, context: MapContext) -> None:
        data = context.map_data
        if not isinstance(data, dict) or "assets" not in data:
            return
        assets = data.get("assets")
        if not isinstance(assets, list):
            self._issue(context.map_path, "assets", "expected array")
            return
        seen_paths: set[str] = set()
        declared_keys: set[str] = set()
        for index, entry in enumerate(assets):
            location = f"assets[{index}]"
            if not isinstance(entry, dict):
                self._issue(context.map_path, location, "expected object with 'path' and 'kind'")
                continue
            path_value = entry.get("path")
            if not isinstance(path_value, str) or not path_value:
                self._issue(context.map_path, f"{location}.path", "expected non-empty string")
                continue
            if not is_safe_map_relative_path(path_value):
                self._issue(
                    context.map_path,
                    f"{location}.path",
                    "must be a safe relative path under the map directory (no absolute paths, '..' traversal, "
                    "backslashes, drive letters, or empty segments)",
                )
                continue
            if path_value in seen_paths:
                self._issue(context.map_path, f"{location}.path", f"duplicate asset declaration: {path_value}")
            seen_paths.add(path_value)
            kind = entry.get("kind")
            if not isinstance(kind, str) or kind not in MAP_ASSET_KINDS:
                self._issue(
                    context.map_path,
                    f"{location}.kind",
                    f"expected one of {sorted(MAP_ASSET_KINDS)}",
                )
                continue
            self._validate_map_asset_target(context, location, path_value, kind)
            declared_keys.update(self._map_asset_reference_keys(path_value, kind))
        self._validate_map_asset_references(context, declared_keys)

    def _validate_profile_configs(self) -> None:
        for path, data in self.global_files.items():
            if path.name == PLAYER_CLASS_PROFILE_FILE:
                self._validate_profile_file(path, data, "playerClass", PLAYER_CLASS_PROFILE_KEYS)
            elif path.name == PLAYER_RACE_PROFILE_FILE:
                self._validate_profile_file(path, data, "playerRace", PLAYER_RACE_PROFILE_KEYS)

    def _validate_profile_file(self, path: Path, data: Any, kind: str, allowed_keys: set[str]) -> None:
        if not isinstance(data, dict):
            self._issue(path, "$", "expected top-level JSON object")
            return
        for profile_id, profile in data.items():
            self._validate_profile_entry(path, profile_id, profile, kind, allowed_keys)

    def _validate_profile_entry(self, path: Path, profile_id: str, profile: Any, kind: str, allowed: set[str]) -> None:
        if not isinstance(profile, dict):
            self._issue(path, profile_id, "expected object")
            return
        if profile.get("profileKind") != kind:
            self._issue(path, f"{profile_id}.profileKind", f'expected "{kind}"')
        unexpected = sorted(set(profile) - allowed)
        if unexpected:
            self._issue(path, profile_id, f"unsupported profile keys: {', '.join(unexpected)}")
        label = profile.get("label")
        if not isinstance(label, str) or not label:
            self._issue(path, f"{profile_id}.label", "expected non-empty string")
        if kind == "playerClass":
            self._validate_string_list(path, f"{profile_id}.actions", profile.get("actions"), required=True)
            self._validate_string_valued_map(path, f"{profile_id}.levelling", profile.get("levelling"), required=True)
            self._validate_int_valued_map(
                path, f"{profile_id}.statContribution", profile.get("statContribution"), required=True
            )
            self._validate_starting_equipment(path, f"{profile_id}.startingEquipment", profile.get("startingEquipment"))
        else:
            self._validate_int_valued_map(
                path, f"{profile_id}.baseStatContribution", profile.get("baseStatContribution"), required=True
            )
            self._validate_string_list(path, f"{profile_id}.traits", profile.get("traits"), required=False)
            self._validate_int_valued_map(path, f"{profile_id}.resistances", profile.get("resistances"), required=False)

    def _validate_string_list(self, path: Path, location: str, value: Any, *, required: bool) -> None:
        if value is None:
            if required:
                self._issue(path, location, "expected array of non-empty strings")
            return
        if not isinstance(value, list):
            self._issue(path, location, "expected array")
            return
        for index, item in enumerate(value):
            if not isinstance(item, str) or not item:
                self._issue(path, f"{location}[{index}]", "expected non-empty string")

    def _validate_string_valued_map(self, path: Path, location: str, value: Any, *, required: bool) -> None:
        if value is None:
            if required:
                self._issue(path, location, "expected object of non-empty string values")
            return
        if not isinstance(value, dict):
            self._issue(path, location, "expected object")
            return
        for key, item in value.items():
            if not isinstance(item, str) or not item:
                self._issue(path, f"{location}.{key}", "expected non-empty string")

    def _validate_int_valued_map(self, path: Path, location: str, value: Any, *, required: bool) -> None:
        if value is None:
            if required:
                self._issue(path, location, "expected object of integer values")
            return
        if not isinstance(value, dict):
            self._issue(path, location, "expected object")
            return
        for key, item in value.items():
            if isinstance(item, bool) or not isinstance(item, int):
                self._issue(path, f"{location}.{key}", "expected integer")

    def _validate_starting_equipment(self, path: Path, location: str, value: Any) -> None:
        if value is None:
            self._issue(path, location, "expected object with a 'policy'")
            return
        if not isinstance(value, dict):
            self._issue(path, location, "expected object")
            return
        policy = value.get("policy")
        if policy not in STARTING_EQUIPMENT_POLICIES:
            self._issue(path, f"{location}.policy", f"expected one of {sorted(STARTING_EQUIPMENT_POLICIES)}")
        if "slots" in value:
            self._validate_string_valued_map(path, f"{location}.slots", value.get("slots"), required=False)

    def _validate_map_asset_target(self, context: MapContext, location: str, path_value: str, kind: str) -> None:
        if kind == "logicalId":
            return
        target = context.directory / path_value
        if kind == "file":
            if not target.is_file():
                self._issue(context.map_path, f"{location}.path", f"declared file asset not found: {path_value}")
        elif kind == "directory":
            if not target.is_dir():
                self._issue(context.map_path, f"{location}.path", f"declared directory asset not found: {path_value}")
        elif kind == "animationRoot":
            if not target.is_dir() and not (context.directory / f"{path_value}.png").is_file():
                self._issue(
                    context.map_path,
                    f"{location}.path",
                    f"declared animation root resolves to neither a directory nor a '<path>.png' file: {path_value}",
                )

    @staticmethod
    def _map_asset_reference_keys(path_value: str, kind: str) -> set[str]:
        """Normalized reference keys under which a declared asset can be referenced.

        Animation/background fields reference an asset by its map-relative path *without* the
        ``.png`` extension the engine appends when resolving a ``<path>.png`` sprite, so a declared
        ``file``/``animationRoot`` that points at a PNG must also be matchable by its extension-less
        form. Directories are referenced verbatim. ``logicalId`` entries are logical handles, not
        filesystem paths, so they never satisfy a map-local reference and are excluded here.
        """
        keys: set[str] = set()
        if kind == "logicalId":
            return keys
        normalized = path_value.rstrip("/")
        keys.add(normalized)
        if kind in ("file", "animationRoot") and normalized.endswith(".png"):
            keys.add(normalized[: -len(".png")])
        if kind == "animationRoot":
            keys.add(f"{normalized}.png")
        return keys

    @staticmethod
    def _map_asset_path_exists(base: Path, value: str) -> bool:
        """True when ``value`` resolves under ``base`` as a directory, a file, or a ``<value>.png`` sprite."""
        target = base / value
        if target.is_dir() or target.is_file():
            return True
        return (base / f"{value}.png").is_file()

    def _iter_map_asset_reference_sites(self, context: MapContext) -> list[tuple[Path, str, str]]:
        """Collect ``(path, location, value)`` for every animation/background reference owned by a map.

        Reference sites are the map's own object layers (``map.json`` object ``properties.animation`` /
        ``properties.background``), the map-level ``properties.background``, and the map's local config
        entries (per-map ``config.json``/``dialog*.json`` ``properties.animation`` / ``properties.background``).
        Only literal strings authored inside the map directory are collected; values inherited from
        global templates via ``ref`` are not (they live outside the map and are packaged globally).
        """
        sites: list[tuple[Path, str, str]] = []
        reference_fields = ("animation", "background")
        data = context.map_data
        if isinstance(data, dict):
            map_props = data.get("properties")
            if isinstance(map_props, dict):
                background = map_props.get("background")
                if isinstance(background, str) and background:
                    sites.append((context.map_path, "properties.background", background))
            layers = data.get("layers")
            if isinstance(layers, list):
                for layer_index, layer in enumerate(layers):
                    if not isinstance(layer, dict) or layer.get("type") != "objectgroup":
                        continue
                    objects = layer.get("objects")
                    if not isinstance(objects, list):
                        continue
                    for object_index, obj in enumerate(objects):
                        if not isinstance(obj, dict):
                            continue
                        props = obj.get("properties")
                        if not isinstance(props, dict):
                            continue
                        base = f"layers[{layer_index}].objects[{object_index}].properties"
                        for field in reference_fields:
                            value = props.get(field)
                            if isinstance(value, str) and value:
                                sites.append((context.map_path, f"{base}.{field}", value))
        for key, entry in context.config_entries.items():
            entry_data = entry.data
            if not isinstance(entry_data, dict):
                continue
            props = entry_data.get("properties")
            if not isinstance(props, dict):
                continue
            for field in reference_fields:
                value = props.get(field)
                if isinstance(value, str) and value:
                    sites.append((entry.path, f"{key}.properties.{field}", value))
        return sites

    def _validate_map_asset_references(self, context: MapContext, declared_keys: set[str]) -> None:
        """Ensure every map-local animation/background reference is a declared (hence staged) asset.

        Runs only for maps that declare an ``assets`` array. A reference is treated as *map-local*
        when it resolves under the map directory *and* is not already satisfied by a global asset
        under ``res/`` (global animations/backgrounds are packaged independently and must stay valid).
        A map-local reference with no matching declared asset would not be staged into the build, so
        it is flagged. This deliberately never fires for the existing maps: they declare no ``assets``
        (so this method returns immediately) and reference only global ``images/...`` assets.
        """
        if not declared_keys and not self._map_declares_assets(context):
            return
        res_root = self.repo_root / "res"
        for path, location, value in self._iter_map_asset_reference_sites(context):
            normalized = value.strip().rstrip("/")
            if not normalized or not is_safe_map_relative_path(normalized):
                continue
            if self._map_asset_path_exists(res_root, normalized):
                # Satisfied by a global asset; packaged independently of the map, so it is fine.
                continue
            if not self._map_asset_path_exists(context.directory, normalized):
                # Neither global nor map-local: an unrelated/unresolved reference other checks own.
                continue
            if normalized not in declared_keys:
                self._issue(
                    path,
                    location,
                    f"references map-local asset '{value}' that is not declared in the map's 'assets' array; "
                    "declare it (kind file/directory/animationRoot) so it is validated and staged into the build",
                )

    @staticmethod
    def _map_declares_assets(context: MapContext) -> bool:
        data = context.map_data
        return isinstance(data, dict) and isinstance(data.get("assets"), list)

    def _validate_tile_layer(
        self,
        context: MapContext,
        layer: dict[str, Any],
        location: str,
        map_width: Any,
        map_height: Any,
        tile_types: dict[int, str],
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
        archetype_ids: set[str],
    ) -> None:
        data = layer.get("data")
        if not isinstance(data, list):
            self._issue(context.map_path, f"{location}.data", "expected tile data array")
            return
        layer_width = layer.get("width", map_width)
        layer_height = layer.get("height", map_height)
        if isinstance(layer_width, int) and isinstance(layer_height, int):
            expected = layer_width * layer_height
            if len(data) != expected:
                self._issue(context.map_path, f"{location}.data", f"expected {expected} tile ids, got {len(data)}")
        for index, tile_id in enumerate(data):
            if not isinstance(tile_id, int):
                self._issue(context.map_path, f"{location}.data[{index}]", "expected integer tile id")
                continue
            if tile_id == 0:
                continue
            tile_type = tile_types.get(tile_id - 1)
            if not tile_type:
                self._issue(
                    context.map_path,
                    f"{location}.data[{index}]",
                    f"tile id {tile_id} has no tilesets[0].tileproperties[{tile_id - 1}].type",
                )
            elif self._reject_archetype_spawn_target(
                context.map_path, f"{location}.data[{index}]", tile_type, "tile type", archetype_ids
            ):
                continue
            elif (
                tile_type not in visible
                and tile_type not in known_classes
                and not self._excluded_use_is_allowed(context.map_path, f"{location}.data[{index}]", tile_type)
            ):
                self._issue(
                    context.map_path,
                    f"{location}.data[{index}]",
                    self._class_reference_message(tile_type, "tile type"),
                )

    def _validate_object_layer(
        self,
        context: MapContext,
        layer: dict[str, Any],
        location: str,
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
        archetype_ids: set[str],
    ) -> None:
        objects = layer.get("objects")
        if not isinstance(objects, list):
            self._issue(context.map_path, f"{location}.objects", "expected object array")
            return
        seen_names: dict[str, str] = {}
        for object_index, obj in enumerate(objects):
            object_location = f"{location}.objects[{object_index}]"
            if not isinstance(obj, dict):
                self._issue(context.map_path, object_location, "expected object")
                continue
            name = obj.get("name")
            if isinstance(name, str) and name:
                if name in context.placed_names:
                    previous = seen_names.get(name, "another layer")
                    self._issue(
                        context.map_path,
                        f"{object_location}.name",
                        f'duplicate object name "{name}", previously defined at {previous}',
                    )
                else:
                    context.placed_names.add(name)
                    seen_names[name] = object_location
            object_type = obj.get("type")
            if not isinstance(object_type, str) or not object_type:
                self._issue(context.map_path, f"{object_location}.type", "expected non-empty object type")
            elif self._reject_archetype_spawn_target(
                context.map_path, f"{object_location}.type", object_type, "object type", archetype_ids
            ):
                pass
            elif (
                object_type not in visible
                and object_type not in known_classes
                and not self._excluded_use_is_allowed(context.map_path, f"{object_location}.type", object_type)
            ):
                self._issue(
                    context.map_path,
                    f"{object_location}.type",
                    self._class_reference_message(object_type, "object type"),
                )
            for numeric_key in ("width", "height"):
                numeric_value = obj.get(numeric_key)
                if numeric_value is not None and not isinstance(numeric_value, (int, float)):
                    self._issue(context.map_path, f"{object_location}.{numeric_key}", "expected number")
            if name == "castleMission":
                self._validateCastleMission(context, obj, object_location, visible)

    def _validateCastleMission(
        self, context: MapContext, obj: dict[str, Any], location: str, visible: dict[str, ConfigEntry]
    ) -> None:
        marker = {"ref": obj.get("type"), "properties": obj.get("properties", {})}
        text = self._effective_property_value(marker, "campaign_mission", visible)
        mission_location = f"{location}.properties.campaign_mission"
        if not isinstance(text, str) or not text.strip():
            self._issue(context.map_path, mission_location, "expected non-empty castle mission JSON string")
            return
        try:
            mission = json.loads(text.removeprefix("castleMission:"))
        except json.JSONDecodeError as exc:
            self._issue(context.map_path, mission_location, f"invalid castle mission JSON: {exc.msg}")
            return
        if not isinstance(mission, dict):
            self._issue(context.map_path, mission_location, "expected castle mission JSON object")
            return
        quest_id = mission.get("questId")
        if not isinstance(quest_id, str) or not quest_id.strip():
            self._issue(context.map_path, f"{mission_location}.questId", "expected non-empty questId")
            return
        if not self._validateQuestTarget(context.map_path, f"{mission_location}.questId", quest_id, visible):
            return
        scenario_id = mission.get("scenarioId")
        if not isinstance(scenario_id, str) or not scenario_id.strip():
            self._issue(context.map_path, f"{mission_location}.scenarioId", "expected non-empty scenarioId")
            return
        quest_scenario = self._effective_property_value(visible[quest_id].data, "campaign_scenarioId", visible)
        if scenario_id != quest_scenario:
            self._issue(
                context.map_path,
                f"{mission_location}.scenarioId",
                f'"{scenario_id}" does not match quest campaign_scenarioId {quest_scenario!r} for "{quest_id}"',
            )

    def _validate_dialogs(self, context: MapContext, visible: dict[str, ConfigEntry]) -> None:
        if not context.script_info:
            return
        methods_by_class = context.script_info.methods_by_class
        for entry in context.config_entries.values():
            if not isinstance(entry.data, dict):
                continue
            properties = entry.data.get("properties")
            if not isinstance(properties, dict) or not isinstance(properties.get("states"), list):
                continue
            self._validate_dialog(entry, visible, methods_by_class, context.script_info.path)

    def _validate_dialog(
        self,
        entry: ConfigEntry,
        visible: dict[str, ConfigEntry],
        methods_by_class: dict[str, set[str]],
        script_path: Path,
    ) -> None:
        dialog_class = entry.data.get("class")
        states = entry.data.get("properties", {}).get("states", [])
        state_ids: dict[str, int] = {}
        edges: dict[str, set[str]] = {}
        option_numbers: dict[str, set[int]] = {}
        for state_index, state in enumerate(states):
            state_location = f"{entry.key}.properties.states[{state_index}]"
            if not isinstance(state, dict):
                self._issue(entry.path, state_location, "expected dialog state object")
                continue
            props = state.get("properties")
            if not isinstance(props, dict):
                self._issue(entry.path, f"{state_location}.properties", "expected object")
                continue
            state_id = props.get("stateId")
            if not isinstance(state_id, str) or not state_id:
                self._issue(entry.path, f"{state_location}.properties.stateId", "expected non-empty state id")
                continue
            if state_id in state_ids:
                previous = f"{entry.key}.properties.states[{state_ids[state_id]}]"
                self._issue(
                    entry.path,
                    f"{state_location}.properties.stateId",
                    f'duplicate dialog state "{state_id}", previously defined at {previous}',
                )
            state_ids[state_id] = state_index
            edges.setdefault(state_id, set())
            options = props.get("options", [])
            if options is None:
                options = []
            if not isinstance(options, list):
                self._issue(entry.path, f"{state_location}.properties.options", "expected array")
                continue
            for option_index, option in enumerate(options):
                option_location = f"{state_location}.properties.options[{option_index}]"
                option_props = self._merged_option_properties(option, visible)
                if option_props is None:
                    continue
                number = option_props.get("number")
                if isinstance(number, int):
                    used_numbers = option_numbers.setdefault(state_id, set())
                    if number in used_numbers:
                        self._issue(
                            entry.path, f"{option_location}.properties.number", f"duplicate option number {number}"
                        )
                    used_numbers.add(number)
                next_state = option_props.get("nextStateId")
                if isinstance(next_state, str) and next_state != "EXIT":
                    if next_state not in state_ids and not any(
                        get_state_id(candidate) == next_state for candidate in states[state_index + 1 :]
                    ):
                        self._issue(
                            entry.path, f"{option_location}.properties.nextStateId", f'unknown state "{next_state}"'
                        )
                    edges.setdefault(state_id, set()).add(next_state)
                elif next_state is not None and not isinstance(next_state, str):
                    self._issue(entry.path, f"{option_location}.properties.nextStateId", "expected string state id")
                self._validate_dialog_method(
                    entry.path,
                    f"{option_location}.properties.action",
                    option_props.get("action"),
                    dialog_class,
                    methods_by_class,
                    script_path,
                    "action",
                )
                self._validate_dialog_method(
                    entry.path,
                    f"{option_location}.properties.condition",
                    option_props.get("condition"),
                    dialog_class,
                    methods_by_class,
                    script_path,
                    "condition",
                )
        if "ENTRY" not in state_ids:
            self._issue(entry.path, f"{entry.key}.properties.states", "dialog is missing ENTRY state")
            return
        reachable = reachable_states(edges, "ENTRY")
        for state_id, state_index in state_ids.items():
            if state_id not in reachable and state_id != "EXIT":
                state = states[state_index]
                props = state.get("properties") if isinstance(state, dict) else {}
                if isinstance(props, dict) and props.get("condition"):
                    continue
                self._issue(
                    entry.path,
                    f"{entry.key}.properties.states[{state_index}].properties.stateId",
                    f'dialog state "{state_id}" is unreachable from ENTRY',
                )

    def _merged_option_properties(self, option: Any, visible: dict[str, ConfigEntry]) -> dict[str, Any] | None:
        if not isinstance(option, dict):
            return None
        merged: dict[str, Any] = {}
        ref = option.get("ref")
        if isinstance(ref, str):
            ref_entry = visible.get(ref)
            if ref_entry and isinstance(ref_entry.data, dict):
                ref_props = ref_entry.data.get("properties")
                if isinstance(ref_props, dict):
                    merged.update(ref_props)
        props = option.get("properties")
        if isinstance(props, dict):
            merged.update(props)
        return merged

    def _validate_dialog_method(
        self,
        path: Path,
        location: str,
        method: Any,
        dialog_class: Any,
        methods_by_class: dict[str, set[str]],
        script_path: Path,
        method_kind: str,
    ) -> None:
        if method is None:
            return
        if not isinstance(method, str):
            self._issue(path, location, f"expected string dialog {method_kind}")
            return
        # Mirror the runtime fail-closed contract (res/game.py
        # CDialog._get_public_callback): empty / non-identifier / private
        # (leading underscore, dunder) / dispatch-entry-point names are rejected
        # reflectively, so such a config callback can never run.
        if not method:
            self._issue(path, location, f"empty dialog {method_kind} name")
            return
        if not method.isidentifier():
            self._issue(path, location, f'dialog {method_kind} "{method}" is not a valid method name')
            return
        if method.startswith("_"):
            self._issue(
                path,
                location,
                f'dialog {method_kind} "{method}" is private and is rejected by the reflective dispatch',
            )
            return
        if method in DIALOG_CALLBACK_DISPATCH_METHODS:
            self._issue(
                path,
                location,
                f'dialog {method_kind} "{method}" is the reflective dispatch entry point and cannot be a callback',
            )
            return
        if not isinstance(dialog_class, str):
            self._issue(path, location, f'dialog {method_kind} "{method}" has no dialog class')
            return
        available_methods = methods_by_class.get(dialog_class, set())
        if method not in available_methods:
            self._issue(
                path,
                location,
                f'dialog {method_kind} "{method}" is not defined on {dialog_class} in {self._rel(script_path)}',
            )

    def _cityClockRows(self, context: MapContext, key: str) -> list[dict[str, Any]]:
        clock = context.config_entries.get("cityClock")
        if context.name != "baldursGate" or "cityClock" not in context.placed_names or not clock:
            return []
        if not isinstance(clock.data, dict) or clock.data.get("class") != "BaldursGateClock":
            return []
        raw = self._entry_properties(clock.data).get(key)
        if not isinstance(raw, str):
            return []
        try:
            rows = json.loads(raw.removeprefix("city-json:"))
        except (ValueError, RecursionError):
            return []
        if key == "questDefinitions":
            rows = rows.get("quests") if isinstance(rows, dict) else None
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def _cityActorNames(self, context: MapContext) -> set[str]:
        names = set()
        for row in self._cityClockRows(context, "actorDefinitions"):
            actor_id = row.get("id")
            if not isinstance(actor_id, str) or not actor_id:
                continue
            entry = context.config_entries.get(actor_id)
            if not entry or not isinstance(entry.data, dict) or entry.data.get("class") != "CCreature":
                continue
            props = self._entry_properties(entry.data)
            if all(
                isinstance(row.get(field), str) and row[field] and row[field] == props.get(field)
                for field in ("sourceCreature", "sourceArea")
            ):
                names.add(actor_id)
        return names

    def _cityOutcomeProperties(self, context: MapContext) -> set[str]:
        return {
            f"plugin_cityOutcome_{quest['id']}_{outcome['id']}"
            for quest in self._cityClockRows(context, "questDefinitions")
            if isinstance(quest.get("id"), str) and quest["id"] and isinstance(quest.get("outcomes"), list)
            for outcome in quest["outcomes"]
            if isinstance(outcome, dict) and isinstance(outcome.get("id"), str) and outcome["id"]
        }

    def _validate_script_refs(
        self,
        context: MapContext,
        visible: dict[str, ConfigEntry],
        known_classes: set[str],
        archetype_ids: set[str],
    ) -> None:
        if not context.script_info:
            return
        map_names = {map_context.name for map_context in self.map_contexts}
        object_names = context.placed_names | context.script_info.named_objects | {"player"}
        if context.script_info.spawns_city_actors:
            object_names.update(self._cityActorNames(context))
        for call in context.script_info.calls:
            if call.name in SCRIPT_REF_CALLS:
                if self._reject_archetype_spawn_target(
                    context.script_info.path, call.location, call.value, "object ref or class", archetype_ids
                ):
                    continue
                if (
                    call.value not in visible
                    and call.value not in known_classes
                    and not self._excluded_use_is_allowed(context.script_info.path, call.location, call.value)
                ):
                    self._issue(
                        context.script_info.path,
                        call.location,
                        self._class_reference_message(call.value, "object ref or class"),
                    )
            elif call.name in SCRIPT_ITEM_CALLS:
                if call.value not in visible:
                    self._issue(
                        context.script_info.path,
                        call.location,
                        self._unresolvable_config_message("item ref", call.value),
                    )
            elif call.name in SCRIPT_QUEST_CALLS:
                self._validateQuestTarget(context.script_info.path, call.location, call.value, visible)
            elif call.name in SCRIPT_MAP_CALLS:
                if call.value not in map_names:
                    expected = f"res/maps/{call.value}/map.json"
                    self._issue(context.script_info.path, call.location, f"map transition target is missing {expected}")
            elif call.name in SCRIPT_OBJECT_NAME_CALLS and call.value not in object_names:
                self._issue(context.script_info.path, call.location, f'unknown map object name "{call.value}"')
        for trigger in context.script_info.trigger_targets:
            if trigger.name == "trigger event":
                if trigger.value not in KNOWN_EVENT_NAMES:
                    self._issue(context.script_info.path, trigger.location, f'unknown trigger event "{trigger.value}"')
            elif trigger.name == "trigger target" and trigger.value not in object_names:
                self._issue(context.script_info.path, trigger.location, f'unknown trigger target "{trigger.value}"')

    def _known_player_class_ids(self, visible: dict[str, ConfigEntry]) -> set[str]:
        """Resolve the set of valid player class ids from CPlayer config templates.

        getPlayerClassId() returns a player's explicit "playerClassId" property when
        set, otherwise its config/type id.  A class check literal is therefore valid
        when it matches either the config id of a CPlayer template (resolving ``ref``
        chains, like every other class resolution here) or that template's explicit
        playerClassId override.  Derived purely from engine class lineage, never from
        template-id name strings.
        """
        ids: set[str] = set()
        for key, entry in visible.items():
            if not isinstance(entry.data, dict):
                continue
            class_name = self._effective_object_class(entry.data, visible)
            if not isinstance(class_name, str):
                continue
            if class_name != PLAYER_BASE_CLASS and not self._class_inherits_from(class_name, PLAYER_BASE_CLASS):
                continue
            ids.add(key)
            explicit = self._effective_property_value(entry.data, PLAYER_CLASS_ID_PROPERTY, visible)
            if isinstance(explicit, str) and explicit:
                ids.add(explicit)
        return ids

    def _validate_class_id_references(self, context: MapContext, visible: dict[str, ConfigEntry]) -> None:
        """Reject class-specific script content that references an unknown class id.

        A migrated ``getPlayerClassId() == "<id>"`` check must name a real player
        class id (a CPlayer template's config id or explicit playerClassId), so new
        class-specific content cannot silently gate on a class that does not exist.
        Legacy ``getTypeId()``-based class checks are still allowed during the
        compatibility phase (they are surfaced non-fatally by
        report_legacy_class_checks); they are only flagged here when they compare a
        player receiver against a real class id whose migrated accessor would be
        getPlayerClassId -- and even then only as the informational report, never as a
        blocking issue.
        """
        script_info = context.script_info
        if script_info is None or not script_info.class_checks:
            return
        known_ids = self._known_player_class_ids(visible)
        for check in script_info.class_checks:
            if check.method != PLAYER_CLASS_ID_METHOD:
                continue
            if check.class_id not in known_ids:
                self._issue(
                    script_info.path,
                    check.location,
                    f'player class check references unknown class id "{check.class_id}"; '
                    f"no CPlayer template declares it (known: {self._format_id_set(known_ids)})",
                )

    def _format_id_set(self, ids: set[str]) -> str:
        return ", ".join(sorted(ids)) if ids else "<none>"

    def _validate_amulet_quest_actor(self, context: MapContext, visible: dict[str, ConfigEntry]) -> None:
        """Guard that the amulet quest keeps its item carrier and runtime actor name.

        Vacuous unless this map declares the amulet thief carrier
        (AMULET_CARRIER_CONFIG).  When it does, two invariants are enforced so an
        archetype migration cannot quietly drop them:

        * The carrier still carries AMULET_QUEST_ITEM as quest-instance inventory --
            i.e. its effective "items" (resolving ``ref`` inheritance) reference the
            quest item by ref or by a node whose resolved "name" is the quest item.
            Reported against ``<carrier>.properties.items`` so the migration can see the
            item must stay on the instance rather than move to a race/class template.
        * The map script spawns the carrier under AMULET_RUNTIME_ACTOR_NAME and that
            name is recognized as a resolvable map object (the completion path resolves
            it via getObjectByName).  Reported against the spawning script.
        """
        carrier_entry = context.config_entries.get(AMULET_CARRIER_CONFIG)
        if carrier_entry is None:
            return
        if isinstance(carrier_entry.data, dict):
            items = self._effective_property_value(carrier_entry.data, CREATURE_ITEMS_PROPERTY, visible)
            if not self._items_reference(items, AMULET_QUEST_ITEM, visible):
                self._issue(
                    carrier_entry.path,
                    f"{append_field(AMULET_CARRIER_CONFIG, 'properties')}.{CREATURE_ITEMS_PROPERTY}",
                    f'amulet quest carrier "{AMULET_CARRIER_CONFIG}" must carry quest item '
                    f'"{AMULET_QUEST_ITEM}" as instance inventory; it must not be moved to a '
                    f"shared race/class template during the archetype migration",
                )

        info = context.script_info
        if info is None:
            return
        spawns_runtime_actor = any(
            spawn.template == AMULET_CARRIER_CONFIG and spawn.runtime_name == AMULET_RUNTIME_ACTOR_NAME
            for spawn in info.spawned_creatures
        )
        if not spawns_runtime_actor:
            self._issue(
                info.path,
                f'createObject("{AMULET_CARRIER_CONFIG}")',
                f'amulet quest runtime actor name "{AMULET_RUNTIME_ACTOR_NAME}" must be assigned to a '
                f'spawned "{AMULET_CARRIER_CONFIG}"; the completion path resolves it via '
                f"getObjectByName and would otherwise break",
            )
            return
        recognized_names = context.placed_names | info.named_objects | {"player"}
        if AMULET_RUNTIME_ACTOR_NAME not in recognized_names:
            self._issue(
                info.path,
                f'getObjectByName("{AMULET_RUNTIME_ACTOR_NAME}")',
                f'amulet quest runtime actor name "{AMULET_RUNTIME_ACTOR_NAME}" is not resolvable as a '
                f"map object name",
            )

    def _items_reference(self, items: Any, item_id: str, visible: dict[str, ConfigEntry]) -> bool:
        """Whether an "items" value references ``item_id`` by ref or resolved name."""
        if not isinstance(items, list):
            return False
        for entry in items:
            if not isinstance(entry, dict):
                continue
            if entry.get("ref") == item_id:
                return True
            name = self._effective_property_value(entry, "name", visible)
            if name == item_id:
                return True
        return False

    def _validate_gooby_runtime_names(self, context: MapContext) -> None:
        """Assert the Gooby quest spawn/rename chain keeps its load-bearing names.

        EPIC_05/STORY_03/SUBSTORY_02. The chain is: CaveTrigger
        ``createObject("gooby")`` -> ``setStringProperty("name", "gooby1")``, and a
        ``@trigger(..., "onDestroy", "gooby1")`` plus quest-completion flow that
        recognizes the runtime name "gooby1".  A migration must preserve both the
        template id "gooby" and the runtime name "gooby1"; renaming either silently
        breaks the spawn, the onDestroy trigger, or quest completion.

        The guard engages only on a map that already participates in the chain -- one
        that spawns the "gooby" template, or that renames a spawn to "gooby1", or that
        wires a trigger against the "gooby1" runtime name -- so unrelated maps and
        synthetic fixtures stay unaffected.  Once engaged it requires the full chain:
        a "gooby" template spawn that is renamed to "gooby1", and a trigger target
        recognizing "gooby1".  Every diagnostic reports the script path so an author
        sees exactly where the chain broke.
        """
        info = context.script_info
        if not info:
            return

        gooby_template_spawns = [c for c in info.spawned_creatures if c.template == GOOBY_TEMPLATE_NAME]
        renamed_to_runtime = [c for c in info.spawned_creatures if c.runtime_name == GOOBY_RUNTIME_NAME]
        runtime_trigger_targets = [
            t for t in info.trigger_targets if t.name == "trigger target" and t.value == GOOBY_RUNTIME_NAME
        ]

        # Engage only when this map participates in the Gooby chain in some form.
        if not (gooby_template_spawns or renamed_to_runtime or runtime_trigger_targets):
            return

        chain_spawns = [c for c in gooby_template_spawns if c.runtime_name == GOOBY_RUNTIME_NAME]

        if not gooby_template_spawns:
            location = renamed_to_runtime[0].location if renamed_to_runtime else runtime_trigger_targets[0].location
            self._issue(
                info.path,
                location,
                f'Gooby quest chain references runtime name "{GOOBY_RUNTIME_NAME}" but no spawn of '
                f'template "{GOOBY_TEMPLATE_NAME}" remains; the template name must not be renamed',
            )
            return

        if not chain_spawns:
            self._issue(
                info.path,
                gooby_template_spawns[0].location,
                f'CaveTrigger spawns template "{GOOBY_TEMPLATE_NAME}" but does not rename the runtime '
                f'object to "{GOOBY_RUNTIME_NAME}"; the runtime name must be preserved',
            )
            return

        if not runtime_trigger_targets:
            self._issue(
                info.path,
                chain_spawns[0].location,
                f'runtime object "{GOOBY_RUNTIME_NAME}" is spawned from template "{GOOBY_TEMPLATE_NAME}" but no '
                f'trigger recognizes "{GOOBY_RUNTIME_NAME}"; quest-completion flow must keep recognizing it',
            )

    def _validate_script_property_hygiene(self, context: MapContext) -> None:
        info = context.script_info
        if not info:
            return

        valid_legacy_flags = self._validate_legacy_bool_flags(info)
        accesses_by_key: dict[tuple[str, str], dict[str, list[ScriptPropertyAccess]]] = {}
        owners_by_property: dict[str, set[str]] = {}
        unknown_accesses: list[ScriptPropertyAccess] = []

        for legacy_flag in valid_legacy_flags:
            owners_by_property.setdefault(legacy_flag, set()).add("map")

        for access in info.property_reads + info.property_writes:
            if access.method not in SCRIPT_BOOL_PROPERTY_METHODS:
                continue
            if access.owner in {"map", "player"}:
                owners_by_property.setdefault(access.name, set()).add(access.owner)
                by_access = accesses_by_key.setdefault((access.owner, access.name), {"read": [], "write": []})
                by_access[access.access].append(access)
            elif access.owner == "unknown":
                unknown_accesses.append(access)

        for property_name, owners in sorted(owners_by_property.items()):
            if len(owners) <= 1:
                continue
            first_access = self._first_property_access(info, property_name)
            location = first_access.location if first_access else f'property "{property_name}"'
            owner_list = ", ".join(sorted(owners))
            self._issue(
                info.path, location, f'bool property "{property_name}" is used on multiple owners: {owner_list}'
            )

        city_reads = self._cityOutcomeProperties(context) if info.reads_city_outcomes else set()
        for (owner, property_name), accesses in sorted(accesses_by_key.items()):
            if owner == "map" and property_name in valid_legacy_flags:
                continue
            if self._property_hygiene_allowance_reason(info.path, owner, property_name):
                continue

            reads = accesses["read"]
            writes = accesses["write"]
            if reads and not writes:
                self._issue(
                    info.path,
                    reads[0].location,
                    f'{owner} bool property "{property_name}" is read without a write/default, legacy sync, '
                    "or allowlist",
                )
            elif writes and not reads and not (owner == "map" and property_name in city_reads):
                self._issue(
                    info.path,
                    writes[0].location,
                    f'write-only {owner} bool property "{property_name}" has no read, legacy sync, or allowlist',
                )

        reviewed_names = set(owners_by_property)
        for allowance in self.property_hygiene_allowlist:
            if allowance.path == self._rel(info.path):
                reviewed_names.add(allowance.name)
        for access in unknown_accesses:
            if access.name not in reviewed_names:
                continue
            if self._property_hygiene_allowance_reason(info.path, "unknown", access.name):
                continue
            self._issue(
                info.path,
                access.location,
                f'bool property "{access.name}" has unknown receiver; manual review required to classify ownership',
            )

    def _validate_legacy_bool_flags(self, info: ScriptInfo) -> set[str]:
        valid_flags: set[str] = set()
        for flag in info.legacy_bool_flags:
            usage = info.quest_states.get(flag.quest)
            if usage is None or not usage.storage_key:
                self._issue(
                    info.path,
                    flag.location,
                    f'legacy bool flag "{flag.name}" references unknown quest key "{flag.quest}"',
                )
                continue
            valid_flags.add(flag.name)
        return valid_flags

    def _validate_quest_state_transitions(self, context: MapContext) -> None:
        """Validate the state machine declared by a map script's quest-state usage.

        Builds on the quest-state collection produced by ScriptAnalyzer (QUEST_KEYS,
        QUEST_DEFAULTS, _set_state/state_in writes and reads, and terminal completion
        checks). A quest key is "declared" when QUEST_KEYS maps it to a storage key.
        The rules enforced are:

        * every QUEST_DEFAULTS default references a declared quest key;
        * every transition target (a _set_state write) belongs to a declared quest key;
        * every state read (a get_state comparison or state_in) belongs to a declared
            quest key;
        * every terminal completion state is reachable from a default -- i.e. it is the
            default state itself or a state assigned by some transition write. A terminal
            state that is never the default and never written can never be entered, so the
            completion check it guards can never fire.

        Undeclared keys are detected because any get_state/_set_state/state_in reference
        records a ScriptQuestStateUsage entry whose storage_key stays None when the key
        is absent from QUEST_KEYS.
        """
        info = context.script_info
        if not info:
            return
        for quest_key in sorted(info.quest_states):
            usage = info.quest_states[quest_key]
            declared = bool(usage.storage_key)
            location = f'quest "{quest_key}"'
            if usage.default_state is not None and not declared:
                self._issue(
                    info.path,
                    location,
                    f'quest default "{usage.default_state}" references undeclared quest key "{quest_key}" '
                    "(missing from QUEST_KEYS)",
                )
            if not declared:
                for state in sorted(usage.written_states):
                    self._issue(
                        info.path,
                        location,
                        f'transition target "{state}" writes undeclared quest key "{quest_key}" '
                        "(missing from QUEST_KEYS)",
                    )
                for state in sorted(usage.read_states):
                    self._issue(
                        info.path,
                        location,
                        f'state read "{state}" references undeclared quest key "{quest_key}" '
                        "(missing from QUEST_KEYS)",
                    )
                continue
            reachable = set(usage.written_states)
            if usage.default_state is not None:
                reachable.add(usage.default_state)
            for state in sorted(usage.terminal_check_states - reachable):
                self._issue(
                    info.path,
                    location,
                    f'terminal state "{state}" is unreachable: it is neither the default nor a transition target',
                )

    def _first_property_access(self, info: ScriptInfo, property_name: str) -> ScriptPropertyAccess | None:
        accesses = [
            access
            for access in info.property_reads + info.property_writes
            if access.name == property_name and access.owner in {"map", "player"}
        ]
        if not accesses:
            return None
        return min(accesses, key=lambda access: access.lineno)

    def _property_hygiene_allowance_reason(self, path: Path, owner: str, property_name: str) -> str | None:
        relative_path = self._rel(path)
        for allowance in self.property_hygiene_allowlist:
            if allowance.path == relative_path and allowance.owner == owner and allowance.name == property_name:
                return allowance.reason
        return None

    def _validateClassQuestGrants(self, context: MapContext, visible: dict[str, ConfigEntry]) -> None:
        infos = [*self.plugin_info, *([context.script_info] if context.script_info else [])]
        sources = {class_name: info for info in infos for class_name in info.classes}
        concrete_classes = set(context.script_info.registered_classes if context.script_info else ())
        for entry in visible.values():
            if isinstance(entry.data, dict):
                class_name = self._effective_object_class(entry.data, visible)
                if class_name in self.python_registered_classes:
                    concrete_classes.add(class_name)

        def lineage(class_name: str, seen: set[str] | None = None) -> list[tuple[str, ScriptInfo]]:
            visited = set(seen or ())
            if class_name in visited or class_name not in sources:
                return []
            visited.add(class_name)
            info = sources[class_name]
            classes = [(class_name, info)]
            for base in info.class_bases.get(class_name, ()):
                classes.extend(lineage(base, visited))
            return classes

        for class_name in sorted(concrete_classes):
            classes = lineage(class_name)
            resolved_methods: set[str] = set()
            uses_constant = False
            for ancestor, info in classes:
                methods = info.methods_by_class.get(ancestor, set()) - resolved_methods
                if methods & info.class_quest_grant_methods.get(ancestor, set()):
                    uses_constant = True
                resolved_methods.update(methods)
            if not uses_constant:
                continue
            constant_source = next(
                (
                    (info, info.class_quest_constants[ancestor])
                    for ancestor, info in classes
                    if ancestor in info.class_quest_constants
                ),
                None,
            )
            location = f"{class_name}.QUEST"
            if constant_source is None:
                self._issue(
                    sources[class_name].path, location, "expected non-empty quest id for inherited self.QUEST grant"
                )
                continue
            info, value = constant_source
            location += f":{value.lineno}"
            quest_id = string_literal(value)
            if quest_id is None or not quest_id.strip():
                self._issue(info.path, location, "expected non-empty quest id for inherited self.QUEST grant")
                continue
            self._validateQuestTarget(info.path, location, quest_id, visible)

    def _validateQuestTarget(self, path: Path, location: str, quest_id: str, visible: dict[str, ConfigEntry]) -> bool:
        if quest_id not in visible:
            self._issue(path, location, f'unknown quest id "{quest_id}"')
            return False
        if not self._entry_is_quest(visible[quest_id], visible):
            self._issue(path, location, f'"{quest_id}" does not resolve to a quest')
            return False
        return True

    def _entry_is_quest(self, entry: ConfigEntry, visible: dict[str, ConfigEntry]) -> bool:
        if not isinstance(entry.data, dict):
            return False
        class_name = self._effective_object_class(entry.data, visible)
        return isinstance(class_name, str) and self._class_inherits_from(class_name, "CQuest")

    def _resolve_entry(self, entry: ConfigEntry, visible: dict[str, ConfigEntry]) -> ConfigEntry:
        current = entry
        seen: set[str] = set()
        while isinstance(current.data, dict) and isinstance(current.data.get("ref"), str):
            if current.key in seen:
                return current
            seen.add(current.key)
            next_entry = visible.get(current.data["ref"])
            if next_entry is None:
                return current
            current = next_entry
        return current

    def _validate_crafting_refs(self) -> None:
        crafting_path = self.repo_root / "res" / "config" / "crafting.json"
        data = self.global_files.get(crafting_path)
        if not isinstance(data, dict):
            return
        for recipe_name, recipe in data.items():
            if not isinstance(recipe, dict):
                self._issue(crafting_path, recipe_name, "expected recipe object")
                continue
            station = recipe.get("station")
            if isinstance(station, str) and station not in self._crafting_station_ids():
                self._issue(crafting_path, f"{recipe_name}.station", f'unknown crafting station "{station}"')
            inputs = recipe.get("inputs", [])
            if isinstance(inputs, list):
                seen_inputs: set[str] = set()
                for index, item in enumerate(inputs):
                    item_name = self._validate_recipe_item(crafting_path, f"{recipe_name}.inputs[{index}]", item)
                    if item_name is None:
                        continue
                    # The crafting runtime verifies each entry independently, so a
                    # duplicated item id would pass the inventory check with fewer
                    # items than the recipe costs. The runtime now merges duplicates
                    # defensively, but content should still declare each item once.
                    if item_name in seen_inputs:
                        self._issue(
                            crafting_path,
                            f"{recipe_name}.inputs[{index}].item",
                            f'duplicate input item "{item_name}"; declare a single entry with the combined count',
                        )
                    seen_inputs.add(item_name)
            output = recipe.get("output")
            outputs = recipe.get("outputs")
            if output is not None and outputs is not None:
                self._issue(crafting_path, recipe_name, 'recipe defines both "output" and "outputs"; use one')
            if outputs is not None and output is None:
                if isinstance(outputs, list) and outputs:
                    for index, item in enumerate(outputs):
                        self._validate_recipe_item(crafting_path, f"{recipe_name}.outputs[{index}]", item)
                else:
                    self._issue(crafting_path, f"{recipe_name}.outputs", "expected non-empty list of recipe items")
            else:
                self._validate_recipe_item(crafting_path, f"{recipe_name}.output", output)
            self._validate_recipe_scalars(crafting_path, recipe_name, recipe)

    def _validate_recipe_scalars(self, path: Path, recipe_name: str, recipe: dict) -> None:
        gold = recipe.get("gold", recipe.get("gold_cost"))
        if gold is not None and (not isinstance(gold, int) or isinstance(gold, bool) or gold < 0):
            self._issue(path, f"{recipe_name}.gold", "expected non-negative integer gold cost")
        chance = recipe.get("successChance", recipe.get("success_chance"))
        if chance is not None and (not isinstance(chance, int) or isinstance(chance, bool) or not 0 <= chance <= 100):
            self._issue(path, f"{recipe_name}.successChance", "expected integer success chance in 0..100")
        unlock_flag = recipe.get("unlockFlag")
        if unlock_flag is not None and (not isinstance(unlock_flag, str) or not unlock_flag.strip()):
            self._issue(path, f"{recipe_name}.unlockFlag", "expected non-empty string flag name")
        unlock_hint = recipe.get("unlockHint")
        if unlock_hint is not None and (not isinstance(unlock_hint, str) or not unlock_hint.strip()):
            self._issue(path, f"{recipe_name}.unlockHint", "expected non-empty string hint text")

    def _validate_recipe_item(self, path: Path, location: str, item: Any) -> str | None:
        if not isinstance(item, dict):
            self._issue(path, location, "expected recipe item object")
            return None
        count = item.get("count")
        if count is not None and (not isinstance(count, int) or isinstance(count, bool) or count < 1):
            self._issue(path, f"{location}.count", "expected positive integer count")
        item_name = item.get("item")
        if isinstance(item_name, str):
            if item_name not in self.global_entries:
                self._issue(path, f"{location}.item", f'unknown recipe item "{item_name}"')
            return item_name
        if item_name is not None:
            self._issue(path, f"{location}.item", "expected string item id")
        return None

    def _crafting_station_ids(self) -> set[str]:
        station_ids: set[str] = set()
        for entry in self.global_entries.values():
            if not isinstance(entry.data, dict):
                continue
            properties = entry.data.get("properties")
            if not isinstance(properties, dict):
                continue
            station_id = properties.get("craftingStationId")
            if isinstance(station_id, str):
                station_ids.add(station_id)
        return station_ids

    def _artifact_set_slot_types(self) -> dict[str, list[str]]:
        """Map each equipment slot id to the item classes it accepts (from slots.json)."""
        path = self.repo_root / "res" / "config" / "slots.json"
        data = self.global_files.get(path)
        result: dict[str, list[str]] = {}
        if not isinstance(data, dict):
            return result
        configuration = (
            data.get("slotConfiguration", {}).get("properties", {}).get("configuration", {})
            if isinstance(data.get("slotConfiguration"), dict)
            else {}
        )
        if not isinstance(configuration, dict):
            return result
        for slot_id, slot in configuration.items():
            properties = slot.get("properties", {}) if isinstance(slot, dict) else {}
            types = properties.get("types", []) if isinstance(properties, dict) else []
            if isinstance(types, list):
                result[str(slot_id)] = [value for value in types if isinstance(value, str)]
        return result

    def _slot_for_item_class(self, item_class: str, slot_types: dict[str, list[str]]) -> str | None:
        """Return the slot id an item of the given class fits, resolving inheritance."""
        for slot_id, accepted in slot_types.items():
            for base in accepted:
                if item_class == base or self._class_inherits_from(item_class, base):
                    return slot_id
        return None

    @staticmethod
    def _entry_properties(entry: Any) -> dict[str, Any]:
        if isinstance(entry, dict):
            properties = entry.get("properties")
            if isinstance(properties, dict):
                return properties
        return {}

    def _item_class(self, item_id: str) -> str | None:
        entry = self.global_entries.get(item_id)
        if entry is None or not isinstance(entry.data, dict):
            return None
        item_class = entry.data.get("class")
        return item_class if isinstance(item_class, str) else None

    def _item_tags(self, item_id: str) -> set[str]:
        entry = self.global_entries.get(item_id)
        if entry is None:
            return set()
        tags = self._entry_properties(entry.data).get("tags")
        if isinstance(tags, list):
            return {tag for tag in tags if isinstance(tag, str)}
        return set()

    def _validate_artifact_sets(self) -> None:
        path = self.repo_root / "res" / "config" / "artifact_sets.json"
        data = self.global_files.get(path)
        if data is None:
            return
        if not isinstance(data, dict):
            self._issue(path, "$", "expected top-level JSON object")
            return
        slot_types = self._artifact_set_slot_types()
        piece_owner: dict[str, str] = {}
        for set_id, definition in data.items():
            if not isinstance(definition, dict):
                self._issue(path, set_id, "expected artifact set object")
                continue
            for key in sorted(set(definition) - {"label", "pieces", "combined"}):
                self._issue(path, f"{set_id}.{key}", "unknown artifact set field")
            label = definition.get("label")
            if not isinstance(label, str) or not label.strip():
                self._issue(path, f"{set_id}.label", "expected non-empty label string")
            pieces = definition.get("pieces")
            combined = definition.get("combined")
            if not isinstance(pieces, list) or len(pieces) < 2 or not all(isinstance(p, str) for p in pieces):
                self._issue(path, f"{set_id}.pieces", "expected a list of at least two item ids")
                continue
            if not isinstance(combined, str) or not combined:
                self._issue(path, f"{set_id}.combined", "expected combined item id string")
                continue

            for index, piece_id in enumerate(pieces):
                if piece_id not in self.global_entries:
                    self._issue(path, f"{set_id}.pieces[{index}]", f'unknown piece item "{piece_id}"')
                if piece_id in piece_owner and piece_owner[piece_id] != set_id:
                    self._issue(
                        path,
                        f"{set_id}.pieces[{index}]",
                        f'piece "{piece_id}" already belongs to set "{piece_owner[piece_id]}"',
                    )
                piece_owner[piece_id] = set_id
            if combined not in self.global_entries:
                self._issue(path, f"{set_id}.combined", f'unknown combined item "{combined}"')
            if combined in pieces:
                self._issue(path, f"{set_id}.combined", "combined item cannot also be a set piece")

            # Every piece must resolve to a distinct equipment slot.
            piece_slots: dict[str, str] = {}
            slots_seen: set[str] = set()
            for index, piece_id in enumerate(pieces):
                piece_class = self._item_class(piece_id)
                if piece_class is None:
                    continue
                slot = self._slot_for_item_class(piece_class, slot_types)
                if slot is None:
                    self._issue(
                        path,
                        f"{set_id}.pieces[{index}]",
                        f'piece "{piece_id}" (class "{piece_class}") does not fit any equipment slot',
                    )
                    continue
                if slot in slots_seen:
                    self._issue(
                        path,
                        f"{set_id}.pieces[{index}]",
                        f'piece "{piece_id}" occupies slot {slot} already used by another piece in this set',
                    )
                slots_seen.add(slot)
                piece_slots[piece_id] = slot

            # The combined item's own slot is its primary; it must match one piece's slot,
            # and its coveredSlots must equal the remaining pieces' slots.
            combined_class = self._item_class(combined)
            if combined_class is None:
                continue
            primary_slot = self._slot_for_item_class(combined_class, slot_types)
            if primary_slot is None:
                self._issue(
                    path,
                    f"{set_id}.combined",
                    f'combined item "{combined}" (class "{combined_class}") does not fit any equipment slot',
                )
            elif primary_slot not in piece_slots.values():
                self._issue(
                    path,
                    f"{set_id}.combined",
                    f'combined item "{combined}" occupies slot {primary_slot}, which no set piece uses',
                )

            combined_props = (
                self._entry_properties(self.global_entries[combined].data) if combined in self.global_entries else {}
            )
            covered = combined_props.get("coveredSlots", [])
            covered_set = {str(slot) for slot in covered} if isinstance(covered, list) else set()
            expected_covered = set(piece_slots.values()) - ({primary_slot} if primary_slot else set())
            if covered_set != expected_covered:
                self._issue(
                    path,
                    f"{set_id}.combined",
                    f'combined item "{combined}" coveredSlots {sorted(covered_set)} '
                    f"must equal the non-primary piece slots {sorted(expected_covered)}",
                )

            # A combined artifact must carry the "compound" tag so random loot / markets
            # never hand it out directly (only its pieces).
            if combined in self.global_entries and "compound" not in self._item_tags(combined):
                self._issue(
                    path,
                    f"{set_id}.combined",
                    f'combined item "{combined}" must declare the "compound" tag',
                )

            # A quest piece must not silently lose its un-droppable status on assembly.
            quest_pieces = [piece_id for piece_id in pieces if "quest" in self._item_tags(piece_id)]
            if quest_pieces and combined in self.global_entries and "quest" not in self._item_tags(combined):
                self._issue(
                    path,
                    f"{set_id}.combined",
                    f'combined item "{combined}" must declare the "quest" tag because piece(s) '
                    f"{quest_pieces} are quest items",
                )

    def _validate_creature_archetype_naming(self) -> None:
        config_dir = self.repo_root / "res" / "config"
        for filename, suffix in CREATURE_ARCHETYPE_ID_SUFFIXES.items():
            path = config_dir / filename
            data = self.global_files.get(path)
            if not isinstance(data, dict):
                continue
            for template_id, entry in data.items():
                if isinstance(template_id, str) and not template_id.endswith(suffix):
                    self._issue(
                        path,
                        template_id,
                        f'{filename} template id "{template_id}" must end with "{suffix}"',
                    )
                self._validate_creature_class_reference(path, template_id, entry)

    def _validate_creature_class_reference(self, path: Path, location: str, value: Any) -> None:
        if isinstance(value, dict):
            properties = value.get("properties")
            if isinstance(properties, dict) and "class" in properties:
                self._issue(
                    path,
                    f"{append_field(location, 'properties')}.class",
                    f'class reference must use property "{CREATURE_CLASS_REFERENCE_PROPERTY}", '
                    f'never the reserved object-constructor key "class"',
                )
            for key, child in value.items():
                self._validate_creature_class_reference(path, append_field(location, key), child)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_creature_class_reference(path, append_index(location, index), child)

    def _validate_duplicate_player_selectable_race_labels(self, visible: dict[str, ConfigEntry]) -> None:
        """Reject duplicate selection labels among player-selectable CCreatureRace configs.

        res/game.py builds the race-selection menu as a label->id map (mirroring
        player_class_options): the key is the race's resolved "label" property, falling
        back to its template id when no label is set, and the value is the template id.
        Two player-selectable races sharing that key collapse to one menu entry, so the
        second silently overwrites the first.  This enumerates every global config whose
        effective class is (or inherits) CCreatureRace and whose resolved
        "playerSelectable" property is true, keys each by label-or-id, and reports any key
        claimed by more than one race -- naming the conflicting ids and their paths.
        Non-player-selectable races are ignored because they never enter the menu.
        """
        labels: dict[str, list[ConfigEntry]] = {}
        for key, entry in self.global_entries.items():
            if not isinstance(entry.data, dict):
                continue
            class_name = self._effective_object_class(entry.data, visible)
            if not isinstance(class_name, str):
                continue
            if not (
                class_name == CREATURE_RACE_BASE_CLASS
                or self._class_inherits_from(class_name, CREATURE_RACE_BASE_CLASS)
            ):
                continue
            selectable = self._effective_property_value(entry.data, CREATURE_RACE_PLAYER_SELECTABLE_PROPERTY, visible)
            if selectable is not True:
                continue
            label = self._effective_property_value(entry.data, CREATURE_RACE_LABEL_PROPERTY, visible)
            selection_key = label if isinstance(label, str) and label else key
            labels.setdefault(selection_key, []).append(entry)
        for selection_key, entries in labels.items():
            if len(entries) < 2:
                continue
            conflicting = sorted(entry.key for entry in entries)
            for entry in sorted(entries, key=lambda candidate: candidate.key):
                others = ", ".join(other for other in conflicting if other != entry.key)
                self._issue(
                    entry.path,
                    entry.key,
                    f'player-selectable race selection label "{selection_key}" is not unique; '
                    f"it collides with {others} -- res/game.py maps a selected label back to a "
                    f"single race id, so duplicate labels make the selection ambiguous",
                )

    def _validate_required_production_archetypes(self, visible: dict[str, ConfigEntry]) -> None:
        """Require every production creature to declare race AND creatureClass post-migration.

        Once the archetype migration is declared complete, no production CCreature/CPlayer
        config may silently remain on the legacy path: each must declare both its race
        (CREATURE_RACE_PROPERTY) and its class (CREATURE_CLASS_REFERENCE_PROPERTY) reference
        property in its ``properties`` block.  Production creatures are the global
        res/config entries whose effective engine class is, or inherits from, CCreature
        (which also covers CPlayer, since CPlayer derives from CCreature) -- the exact same
        resolution the read-only report_unmigrated_creatures() inventory uses.  Every
        missing archetype across all production creatures is reported in a single run, with
        one issue per absent property naming the precise ``configId.properties.<prop>`` path.

        Enforcement is gated behind ``self.archetype_migration_complete`` so the rule is
        fully inert on pre-migration content: while the switch is False (the default today)
        nothing is emitted, keeping the standard validation green.  When the switch is on, a
        creature exempted in the reviewed exception manifest (by exact path AND key) is not
        flagged -- the manifest is intended for low-level test fixtures only.
        """
        if not self.archetype_migration_complete:
            return
        exempt_keys = {(exception.path, exception.key) for exception in self.archetype_migration_exceptions}
        for key, entry in self.global_entries.items():
            if not isinstance(entry.data, dict):
                continue
            class_name = self._effective_object_class(entry.data, visible)
            if not isinstance(class_name, str):
                continue
            if not (class_name == CREATURE_BASE_CLASS or self._class_inherits_from(class_name, CREATURE_BASE_CLASS)):
                continue
            if (self._rel(entry.path), key) in exempt_keys:
                continue
            properties = entry.data.get("properties")
            properties = properties if isinstance(properties, dict) else {}
            properties_location = append_field(key, "properties")
            for property_name in CREATURE_REQUIRED_ARCHETYPE_PROPERTIES:
                if property_name not in properties:
                    self._issue(
                        entry.path,
                        append_field(properties_location, property_name),
                        f'production creature "{key}" (class "{class_name}") must declare archetype '
                        f'property "{property_name}" after archetype migration; legacy creatures without '
                        f"race/creatureClass are no longer allowed unless listed in the reviewed archetype "
                        f"exception manifest",
                    )

    def _effective_property_value(
        self,
        value: dict[str, Any],
        property_name: str,
        visible: dict[str, ConfigEntry],
        seen_refs: set[str] | None = None,
    ) -> Any:
        """Resolve a property's effective value, honoring ``ref`` inheritance.

        A config node may define properties inline or inherit them from a referenced
        template via ``ref``; an inline ``properties`` value overrides the referenced
        one.  Returns ``None`` when the property is absent (or the ref chain cycles or
        dangles), mirroring how the runtime loader resolves overrides on top of a base
        template.
        """
        properties = value.get("properties")
        if isinstance(properties, dict) and property_name in properties:
            return properties[property_name]
        ref = value.get("ref")
        if not isinstance(ref, str):
            return None
        seen = set(seen_refs or set())
        if ref in seen:
            return None
        seen.add(ref)
        ref_entry = visible.get(ref)
        if ref_entry is None or not isinstance(ref_entry.data, dict):
            return None
        return self._effective_property_value(ref_entry.data, property_name, visible, seen)

    def _validate_creature_class_actions_levelling(
        self, path: Path, location: str, value: Any, visible: dict[str, ConfigEntry]
    ) -> None:
        """Validate CCreatureClass.actions / levelling resolve to CInteraction.

        Recurses through the config tree so a CCreatureClass node nested under a ref
        chain or another object is still checked.  For every node whose effective
        class is ``CCreatureClass`` it verifies that both ``actions`` entries and
        ``levelling`` values resolve to ``CInteraction`` objects and that no effective
        action id (the ref target id) is granted more than once across both blocks.
        """
        if isinstance(value, dict):
            if self._effective_object_class(value, visible) == CREATURE_CLASS_CONSTRUCTOR_CLASS:
                self._validate_creature_class_grants(path, location, value, visible)
            for key, child in value.items():
                self._validate_creature_class_actions_levelling(path, append_field(location, key), child, visible)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_creature_class_actions_levelling(path, append_index(location, index), child, visible)

    def _validate_creature_class_grants(
        self, path: Path, location: str, value: dict[str, Any], visible: dict[str, ConfigEntry]
    ) -> None:
        properties = value.get("properties")
        if not isinstance(properties, dict):
            return
        properties_location = append_field(location, "properties")
        seen_action_ids: dict[str, str] = {}
        self._validate_creature_class_actions(
            path,
            append_field(properties_location, CREATURE_CLASS_ACTIONS_PROPERTY),
            properties.get(CREATURE_CLASS_ACTIONS_PROPERTY),
            visible,
            seen_action_ids,
        )
        self._validate_creature_class_levelling(
            path,
            append_field(properties_location, CREATURE_LEVELLING_PROPERTY),
            properties.get(CREATURE_LEVELLING_PROPERTY),
            visible,
            seen_action_ids,
        )

    def _validate_creature_class_actions(
        self,
        path: Path,
        location: str,
        actions: Any,
        visible: dict[str, ConfigEntry],
        seen_action_ids: dict[str, str],
    ) -> None:
        if actions is None:
            return
        if not isinstance(actions, list):
            self._issue(path, location, "expected array of CInteraction action entries")
            return
        for index, action in enumerate(actions):
            entry_location = append_index(location, index)
            self._validate_creature_class_interaction_entry(path, entry_location, action, visible)
            self._record_effective_action_id(path, entry_location, action, seen_action_ids)

    def _validateUnlockLevels(self, path: Path, location: str, levels: dict[str, Any]) -> None:
        levels_location = append_field(append_field(location, "properties"), CREATURE_LEVELLING_PROPERTY)
        for key in levels:
            if not isValidUnlockLevel(key):
                self._issue(
                    path,
                    append_field(levels_location, key),
                    f"levelling key {json.dumps(key)} must be a positive-integer string from 1 to {MAX_UNLOCK_LEVEL}",
                )

    def _validate_creature_class_levelling(
        self,
        path: Path,
        location: str,
        levelling: Any,
        visible: dict[str, ConfigEntry],
        seen_action_ids: dict[str, str],
    ) -> None:
        if levelling is None:
            return
        if not isinstance(levelling, dict):
            self._issue(path, location, "expected object keyed by positive-integer level")
            return
        for level_key, action in levelling.items():
            entry_location = append_field(location, level_key)
            self._validate_creature_class_interaction_entry(path, entry_location, action, visible)
            self._record_effective_action_id(path, entry_location, action, seen_action_ids)

    def _validate_creature_class_interaction_entry(
        self, path: Path, location: str, action: Any, visible: dict[str, ConfigEntry]
    ) -> None:
        if not isinstance(action, dict):
            self._issue(path, location, f'expected object resolving to "{INTERACTION_BASE_CLASS}"')
            return
        class_name = self._effective_object_class(action, visible)
        if class_name is None:
            self._issue(
                path,
                location,
                f'expected object resolving to "{INTERACTION_BASE_CLASS}"; got object without class/ref',
            )
            return
        if not self._class_resolves_to_interaction(class_name):
            self._issue(
                path,
                location,
                f'expected object resolving to "{INTERACTION_BASE_CLASS}"; got "{class_name}"',
            )

    def _class_resolves_to_interaction(self, class_name: str) -> bool:
        return class_name == INTERACTION_BASE_CLASS or self._class_inherits_from(class_name, INTERACTION_BASE_CLASS)

    def _validate_interaction_self_target(
        self, path: Path, location: str, value: Any, visible: dict[str, ConfigEntry]
    ) -> None:
        """Require caster-target interactions to declare selfTarget explicitly.

        Recurses the config tree so an interaction nested under a ref chain or another
        object is still checked.  For every node whose effective class resolves to
        CInteraction, it resolves the interaction's ``effect`` (following ref chains) and
        its effect tags: when the effect carries the Buff tag -- which historically routed
        the effect back to the caster through the legacy tag-based fallback -- the
        interaction must set ``selfTarget`` true so the routing is explicit rather than
        inferred from the tag.  Interactions without an effect, or with a non-Buff effect,
        are unaffected, and the Buff tag itself is preserved for classification.
        """
        if isinstance(value, dict):
            if self._is_interaction_node(value, visible):
                self._check_interaction_self_target(path, location, value, visible)
            for key, child in value.items():
                self._validate_interaction_self_target(path, append_field(location, key), child, visible)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_interaction_self_target(path, append_index(location, index), child, visible)

    def _is_interaction_node(self, value: dict[str, Any], visible: dict[str, ConfigEntry]) -> bool:
        class_name = self._effective_object_class(value, visible)
        return isinstance(class_name, str) and self._class_resolves_to_interaction(class_name)

    def _check_interaction_self_target(
        self, path: Path, location: str, value: dict[str, Any], visible: dict[str, ConfigEntry]
    ) -> None:
        effect_value = self._effective_property_value(value, INTERACTION_EFFECT_PROPERTY, visible)
        if not isinstance(effect_value, dict):
            return
        tags = self._effective_property_value(effect_value, EFFECT_TAGS_PROPERTY, visible)
        if not (isinstance(tags, list) and BUFF_EFFECT_TAG in tags):
            return
        self_target = self._effective_property_value(value, INTERACTION_SELF_TARGET_PROPERTY, visible)
        if self_target is not True:
            self._issue(
                path,
                append_field(append_field(location, "properties"), INTERACTION_SELF_TARGET_PROPERTY),
                f'interaction with a Buff-tagged effect must declare "selfTarget": true so caster '
                f"targeting is explicit; it currently relies on the deprecated Buff-tag routing fallback",
            )

    def _validate_creature_class_property(
        self, path: Path, location: str, value: Any, visible: dict[str, ConfigEntry]
    ) -> None:
        """Validate a CCreature's "creatureClass" property resolves to a CCreatureClass.

        Recurses through the config tree so a creature node nested under a ref chain
        or another object is still checked.  For every node whose effective class is or
        inherits ``CCreature`` it inspects the *property* ``properties.creatureClass``
        (never the top-level object-constructor key ``class``) and verifies that its
        value is an object node resolving, through any ref/config chain, to a definition
        whose effective class is or inherits ``CCreatureClass``.  Wrong-typed values,
        unresolvable/missing references, and resolved-but-wrong-class targets are each
        reported distinctly at the exact ``properties.creatureClass`` path.
        """
        if isinstance(value, dict):
            if self._is_creature_node(value, visible):
                self._validate_creature_class_reference_target(path, location, value, visible)
            for key, child in value.items():
                self._validate_creature_class_property(path, append_field(location, key), child, visible)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_creature_class_property(path, append_index(location, index), child, visible)

    def _validate_creature_class_reference_target(
        self, path: Path, location: str, value: dict[str, Any], visible: dict[str, ConfigEntry]
    ) -> None:
        properties = value.get("properties")
        if not isinstance(properties, dict) or CREATURE_CLASS_REFERENCE_PROPERTY not in properties:
            return
        reference = properties[CREATURE_CLASS_REFERENCE_PROPERTY]
        reference_location = append_field(append_field(location, "properties"), CREATURE_CLASS_REFERENCE_PROPERTY)
        if not isinstance(reference, dict):
            self._issue(
                path,
                reference_location,
                f'property "{CREATURE_CLASS_REFERENCE_PROPERTY}" expected an object resolving to '
                f'"{CREATURE_CLASS_BASE_CLASS}"; got {json_value_kind(reference)}',
            )
            return
        resolved_class = self._effective_object_class(reference, visible)
        if resolved_class is None:
            self._issue(
                path,
                reference_location,
                f'property "{CREATURE_CLASS_REFERENCE_PROPERTY}" expected an object resolving to '
                f'"{CREATURE_CLASS_BASE_CLASS}"; reference does not resolve to a known config',
            )
            return
        if not self._class_resolves_to_creature_class(resolved_class):
            self._issue(
                path,
                reference_location,
                f'property "{CREATURE_CLASS_REFERENCE_PROPERTY}" expected an object resolving to '
                f'"{CREATURE_CLASS_BASE_CLASS}"; got "{resolved_class}"',
            )

    def _class_resolves_to_creature_class(self, class_name: str) -> bool:
        return class_name == CREATURE_CLASS_BASE_CLASS or self._class_inherits_from(
            class_name, CREATURE_CLASS_BASE_CLASS
        )

    def _record_effective_action_id(
        self, path: Path, location: str, action: Any, seen_action_ids: dict[str, str]
    ) -> None:
        if not isinstance(action, dict):
            return
        action_id = action.get("ref")
        if not isinstance(action_id, str) or not action_id:
            return
        previous = seen_action_ids.get(action_id)
        if previous is not None:
            self._issue(
                path,
                location,
                f'duplicate action id "{action_id}", previously granted at {previous}',
            )
            return
        seen_action_ids[action_id] = location

    def _validate_creature_race_definition(
        self, path: Path, location: str, value: Any, visible: dict[str, ConfigEntry]
    ) -> None:
        """Validate CCreatureRace baseStats keys, actions, and type fields.

        Recurses through the config tree so a CCreatureRace node nested under a ref
        chain or another object is still checked.  For every node whose effective class
        is ``CCreatureRace`` it verifies that each ``baseStats`` key names a ``CStats``
        metadata property, that each ``actions`` entry resolves to a ``CInteraction``,
        that ``creatureType`` is a non-empty string naming a catalogued creature type
        (res/config/creature_types.json), and that every ``subtypes`` entry is a
        non-empty string.  The type fields stay mechanically DATA-ONLY; the catalog is
        validation-only metadata and no mechanical type semantics are inferred.
        """
        if isinstance(value, dict):
            if self._effective_object_class(value, visible) == CREATURE_RACE_CONSTRUCTOR_CLASS:
                self._validate_creature_race_fields(path, location, value, visible)
            for key, child in value.items():
                self._validate_creature_race_definition(path, append_field(location, key), child, visible)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._validate_creature_race_definition(path, append_index(location, index), child, visible)

    def _validate_creature_race_fields(
        self, path: Path, location: str, value: dict[str, Any], visible: dict[str, ConfigEntry]
    ) -> None:
        properties = value.get("properties")
        if not isinstance(properties, dict):
            return
        properties_location = append_field(location, "properties")
        if CREATURE_RACE_BASE_STATS_PROPERTY in properties:
            self._validate_creature_race_base_stats(
                path,
                append_field(properties_location, CREATURE_RACE_BASE_STATS_PROPERTY),
                properties[CREATURE_RACE_BASE_STATS_PROPERTY],
            )
        if CREATURE_RACE_ACTIONS_PROPERTY in properties:
            self._validate_creature_race_actions(
                path,
                append_field(properties_location, CREATURE_RACE_ACTIONS_PROPERTY),
                properties[CREATURE_RACE_ACTIONS_PROPERTY],
                visible,
            )
        if CREATURE_RACE_TYPE_PROPERTY in properties:
            self._validate_creature_race_type(
                path,
                append_field(properties_location, CREATURE_RACE_TYPE_PROPERTY),
                properties[CREATURE_RACE_TYPE_PROPERTY],
            )
        if CREATURE_RACE_SUBTYPES_PROPERTY in properties:
            self._validate_creature_race_subtypes(
                path,
                append_field(properties_location, CREATURE_RACE_SUBTYPES_PROPERTY),
                properties[CREATURE_RACE_SUBTYPES_PROPERTY],
            )

    def _validate_creature_race_base_stats(self, path: Path, location: str, base_stats: Any) -> None:
        allowed_keys = self._creature_race_stats_property_names()
        if allowed_keys is None:
            return
        if not isinstance(base_stats, dict):
            self._issue(
                path,
                location,
                f"expected {CREATURE_RACE_STATS_SCHEMA_CLASS}-compatible object; got {json_value_kind(base_stats)}",
            )
            return
        # baseStats is deserialized through the standard object envelope
        # ({"class": "CStats", "properties": {<stat>: <int>}}) -- the same nested form every
        # other CStats payload in content uses -- and content loads under a strict deserialize
        # scope, so a bare/flat stat map (stat keys at the top level, no "class") fails to
        # construct at load time. Require the envelope and validate the inner stat keys.
        if "class" not in base_stats and "ref" not in base_stats:
            self._issue(
                path,
                location,
                f"expected a {CREATURE_RACE_STATS_SCHEMA_CLASS} object node "
                f'(e.g. {{"class": "{CREATURE_RACE_STATS_SCHEMA_CLASS}", "properties": {{...}}}})',
            )
            return
        stat_properties = base_stats.get("properties")
        if stat_properties is None:
            return
        if not isinstance(stat_properties, dict):
            self._issue(
                path,
                append_field(location, "properties"),
                f"expected object; got {json_value_kind(stat_properties)}",
            )
            return
        properties_location = append_field(location, "properties")
        for stat_key in stat_properties:
            if stat_key not in allowed_keys:
                self._issue(
                    path,
                    append_field(properties_location, stat_key),
                    f'"{stat_key}" is not a {CREATURE_RACE_STATS_SCHEMA_CLASS} property; '
                    f"expected one of {', '.join(sorted(allowed_keys))}",
                )

    def _creature_race_stats_property_names(self) -> set[str] | None:
        """Return all CStats metadata property names, or None when CStats is absent.

        Derived from the live CStats metadata schema so the allowed baseStats keys
        never drift from src/core/CStats.h.  Returns None when CStats metadata is
        unavailable (e.g. before the native sources exist), leaving the check inert
        rather than guessing a stat set.
        """
        property_schema = self._metadata_property_schema(CREATURE_RACE_STATS_SCHEMA_CLASS)
        if not property_schema:
            return None
        return set(property_schema)

    def _validate_creature_race_actions(
        self, path: Path, location: str, actions: Any, visible: dict[str, ConfigEntry]
    ) -> None:
        if not isinstance(actions, list):
            self._issue(path, location, f"expected array of {INTERACTION_BASE_CLASS} action entries")
            return
        for index, action in enumerate(actions):
            self._validate_creature_class_interaction_entry(path, append_index(location, index), action, visible)

    def _validate_creature_race_type(self, path: Path, location: str, creature_type: Any) -> None:
        if not isinstance(creature_type, str) or not creature_type:
            self._issue(
                path,
                location,
                f'"{CREATURE_RACE_TYPE_PROPERTY}" expected a non-empty string; got {json_value_kind(creature_type)}',
            )
            return
        # Catalog membership (EPIC_08/STORY_01/SUBSTORY_01): every creatureType string
        # must name a canonical type from res/config/creature_types.json.  The check
        # fails closed -- a type that cannot be verified because the catalog is missing
        # or malformed is reported instead of silently accepted.
        if self.creature_type_catalog is None:
            self._issue(
                path,
                location,
                f'{CREATURE_RACE_TYPE_PROPERTY} "{creature_type}" cannot be validated: the creature type '
                f"catalog res/config/{CREATURE_TYPES_CONFIG} is missing or malformed; declare a "
                f'"{CREATURE_TYPE_CATALOG_ENTRY}" entry listing every canonical creature type',
            )
            return
        if creature_type not in self.creature_type_catalog:
            self._issue(
                path,
                location,
                f'unknown {CREATURE_RACE_TYPE_PROPERTY} "{creature_type}"; expected one of '
                f"{', '.join(sorted(self.creature_type_catalog))} "
                f"(add the new type to res/config/{CREATURE_TYPES_CONFIG} or fix the value)",
            )

    def _validate_creature_type_catalog(self) -> None:
        """Parse and schema-check the creature type catalog config.

        The catalog file res/config/creature_types.json declares a single data-only
        entry, ``creatureTypeCatalog``, whose ``types`` object maps every canonical
        ``creatureType`` id to a definition carrying a short human-readable
        ``description``.  On success ``self.creature_type_catalog`` becomes the set of
        canonical type ids used by _validate_creature_race_type; when the file is
        absent, unreadable, or its ``types`` map is unusable, the catalog stays None
        and every creatureType usage in content is reported as unverifiable (fail
        closed).  A missing catalog file alone is NOT an issue -- content that never
        declares a creatureType (e.g. synthetic fixture repos) does not need one --
        but a catalog file that exists is always schema-checked.  Validation-only:
        nothing at runtime reads the catalog.
        """
        catalog_path = None
        data = None
        for path, file_data in self.global_files.items():
            if path.name == CREATURE_TYPES_CONFIG:
                catalog_path = path
                data = file_data
                break
        if catalog_path is None or not isinstance(data, dict):
            # Absent file, unreadable JSON, or a non-object document; the latter two are
            # already reported by the loader, and creatureType usages fail closed.
            return
        unexpected_entries = sorted(set(data) - {CREATURE_TYPE_CATALOG_ENTRY})
        if unexpected_entries:
            self._issue(
                catalog_path,
                "$",
                f'creature type catalog must declare only the "{CREATURE_TYPE_CATALOG_ENTRY}" entry; '
                f"unexpected entries: {', '.join(unexpected_entries)}",
            )
        entry = data.get(CREATURE_TYPE_CATALOG_ENTRY)
        if entry is None:
            self._issue(
                catalog_path,
                "$",
                f'creature type catalog is missing the "{CREATURE_TYPE_CATALOG_ENTRY}" entry',
            )
            return
        if not isinstance(entry, dict):
            self._issue(
                catalog_path,
                CREATURE_TYPE_CATALOG_ENTRY,
                f"expected object; got {json_value_kind(entry)}",
            )
            return
        if entry.get(CREATURE_TYPE_CATALOG_KIND_KEY) != CREATURE_TYPE_CATALOG_KIND:
            self._issue(
                catalog_path,
                append_field(CREATURE_TYPE_CATALOG_ENTRY, CREATURE_TYPE_CATALOG_KIND_KEY),
                f'expected "{CREATURE_TYPE_CATALOG_KIND}"',
            )
        unexpected_keys = sorted(set(entry) - CREATURE_TYPE_CATALOG_ENTRY_KEYS)
        if unexpected_keys:
            self._issue(
                catalog_path,
                CREATURE_TYPE_CATALOG_ENTRY,
                f"unsupported catalog keys: {', '.join(unexpected_keys)}",
            )
        types = entry.get(CREATURE_TYPE_CATALOG_TYPES_KEY)
        types_location = append_field(CREATURE_TYPE_CATALOG_ENTRY, CREATURE_TYPE_CATALOG_TYPES_KEY)
        if not isinstance(types, dict):
            self._issue(
                catalog_path,
                types_location,
                f"expected object mapping creature type ids to definitions; got {json_value_kind(types)}",
            )
            return
        if not types:
            self._issue(catalog_path, types_location, "creature type catalog must declare at least one type")
            return
        for type_id, definition in types.items():
            self._validate_creature_type_definition(
                catalog_path, append_field(types_location, type_id), type_id, definition
            )
        self.creature_type_catalog = {type_id for type_id in types if type_id}

    def _validate_creature_type_definition(self, path: Path, location: str, type_id: str, definition: Any) -> None:
        """Check one catalog type entry: non-empty id plus a described definition object.

        A malformed definition is reported but does not invalidate the whole catalog --
        the sibling type ids stay usable for membership checks, and the validation run
        already fails through the definition issue itself.
        """
        if not type_id:
            self._issue(path, location, "creature type ids must be non-empty strings")
        if not isinstance(definition, dict):
            self._issue(path, location, f"expected object; got {json_value_kind(definition)}")
            return
        unexpected = sorted(set(definition) - {CREATURE_TYPE_DESCRIPTION_KEY})
        if unexpected:
            self._issue(path, location, f"unsupported creature type keys: {', '.join(unexpected)}")
        description = definition.get(CREATURE_TYPE_DESCRIPTION_KEY)
        if not isinstance(description, str) or not description:
            self._issue(
                path,
                append_field(location, CREATURE_TYPE_DESCRIPTION_KEY),
                f"expected non-empty string; got {json_value_kind(description)}",
            )

    def _validate_creature_race_subtypes(self, path: Path, location: str, subtypes: Any) -> None:
        if not isinstance(subtypes, list):
            self._issue(
                path,
                location,
                f'"{CREATURE_RACE_SUBTYPES_PROPERTY}" expected an array of non-empty strings; '
                f"got {json_value_kind(subtypes)}",
            )
            return
        for index, subtype in enumerate(subtypes):
            if not isinstance(subtype, str) or not subtype:
                self._issue(
                    path,
                    append_index(location, index),
                    f"expected a non-empty string; got {json_value_kind(subtype)}",
                )

    def _issue(self, path: Path, location: str, message: str) -> None:
        self.issues.append(ValidationIssue(path=self._rel(path), location=location, message=message))

    def _rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.repo_root).as_posix()
        except ValueError:
            return path.as_posix()

    def _is_object_node(self, value: dict[str, Any]) -> bool:
        has_ref = "ref" in value
        has_class = "class" in value
        return has_ref or (has_class and ("properties" in value or set(value) <= OBJECT_SCHEMA_KEYS))

    def _archetype_definition_ids(self, visible: dict[str, ConfigEntry]) -> set[str]:
        """Resolve config ids that name an archetype/metadata *definition*.

        An id is an archetype definition when its effective engine class (following
        ``ref`` chains) is one of CREATURE_ARCHETYPE_BASE_CLASSES (CCreatureRace,
        CCreatureClass, CCreatureTemplate, CCreatureClassTrack) or inherits from
        one, or when it is a top-level entry declared in the dedicated archetype
        config files (creature_races.json / creature_classes.json /
        creature_templates.json).  Such ids are referenced definitions, not actors,
        so using them as a concrete spawn target is rejected.  Resolution is purely
        structural -- never from id name strings.
        """
        archetype_ids: set[str] = set()
        for key, entry in visible.items():
            if not isinstance(entry.data, dict):
                continue
            if self._is_archetype_definition_node(entry.data, visible) or self._is_archetype_definition_config(
                entry.path
            ):
                archetype_ids.add(key)
        return archetype_ids

    def _is_archetype_definition_node(self, value: dict[str, Any], visible: dict[str, ConfigEntry]) -> bool:
        class_name = self._effective_object_class(value, visible)
        if not isinstance(class_name, str):
            return False
        return class_name in CREATURE_ARCHETYPE_BASE_CLASSES or any(
            self._class_inherits_from(class_name, base) for base in CREATURE_ARCHETYPE_BASE_CLASSES
        )

    def _is_archetype_definition_config(self, path: Path) -> bool:
        return self._rel(path) in {
            (Path("res") / "config" / name).as_posix() for name in CREATURE_ARCHETYPE_DEFINITION_CONFIGS
        }

    def _reject_archetype_spawn_target(
        self, path: Path, location: str, name: str, label: str, archetype_ids: set[str]
    ) -> bool:
        """Emit an issue when ``name`` is an archetype definition used as a spawn target.

        Returns True when the name was rejected so callers can skip the regular
        unknown-reference diagnostic.
        """
        if name not in archetype_ids:
            return False
        self._issue(
            path,
            location,
            f'{label} "{name}" is a creature archetype definition '
            f"({'/'.join(CREATURE_ARCHETYPE_BASE_CLASSES)}) and cannot be used as a concrete spawn target",
        )
        return True

    def _class_reference_message(self, class_name: str, label: str) -> str:
        exclusion = self.registration_exclusions.get(class_name)
        if exclusion:
            return (
                f'{label} "{class_name}" is excluded from content instantiation: '
                f"{exclusion.reason} (owner/module: {exclusion.owner_module})"
            )
        if class_name in self.metadata_declared_classes:
            return f'{label} "{class_name}" is declared in metadata but is not registered as constructible content'
        return self._unresolvable_config_message(label, class_name)

    def _excluded_use_is_allowed(self, path: Path, location: str, class_name: str) -> bool:
        exclusion = self.registration_exclusions.get(class_name)
        if not exclusion:
            return False
        relative_path = self._rel(path)
        return any(
            allowed_use.path == relative_path and allowed_use.location == location
            for allowed_use in exclusion.allowed_uses
        )


def _parse_entry_coords(properties: Any) -> tuple[int, int, int] | None:
    """Return the (x, y, z) player-entry tile from a map's top-level properties.

    Tiled stores these as strings; return None when any axis is missing or non-integer
    so the caller skips maps whose entry metadata other validators already flag.
    """
    if not isinstance(properties, dict):
        return None
    coords: list[int] = []
    for axis in ("x", "y", "z"):
        value = properties.get(axis, 0 if axis == "z" else None)
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            coords.append(value)
        elif isinstance(value, str):
            try:
                coords.append(int(value))
            except ValueError:
                return None
        else:
            return None
    return coords[0], coords[1], coords[2]


def iter_map_objects(map_data: Any) -> list[dict[str, Any]]:
    objects: list[dict[str, Any]] = []
    if not isinstance(map_data, dict):
        return objects
    layers = map_data.get("layers")
    if not isinstance(layers, list):
        return objects
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("type") != "objectgroup":
            continue
        layer_objects = layer.get("objects")
        if isinstance(layer_objects, list):
            objects.extend(obj for obj in layer_objects if isinstance(obj, dict))
    return objects


def tile_types_by_id(map_data: Any) -> dict[int, str]:
    if not isinstance(map_data, dict):
        return {}
    tilesets = map_data.get("tilesets")
    if not isinstance(tilesets, list) or not tilesets or not isinstance(tilesets[0], dict):
        return {}
    tileproperties = tilesets[0].get("tileproperties")
    if not isinstance(tileproperties, dict):
        return {}
    tile_types: dict[int, str] = {}
    for raw_tile_id, tile_config in tileproperties.items():
        try:
            tile_id = int(raw_tile_id)
        except (TypeError, ValueError):
            continue
        if isinstance(tile_config, dict) and isinstance(tile_config.get("type"), str):
            tile_types[tile_id] = tile_config["type"]
    return tile_types


def expected_json_property_kind(type_token: str) -> str | None:
    if type_token == "bool":
        return "bool"
    if type_token == "int":
        return "int"
    if type_token == "std::string":
        return "string"
    if type_token == "CTags" or re.match(r"^std::(?:set|list|vector)<", type_token):
        return "array"
    if type_token.startswith("std::shared_ptr<") or type_token in {
        "CInteractionMap",
        "CItemMap",
        "CSlotMap",
        "int_int_map",
        "int_string_map",
        "string_int_map",
        "string_string_map",
    }:
        return "object"
    return None


def expected_cpp_object_base_class(type_token: str) -> str | None:
    match = re.search(r"\bstd::shared_ptr<([A-Za-z_]\w*)>", type_token)
    if match:
        return match.group(1)
    return None


def json_value_kind(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    if value is None:
        return "null"
    return type(value).__name__


def isValidUnlockLevel(value: Any) -> bool:
    # CCreature uses std::stoi and treats conversion failures as level zero.
    # Check the canonical decimal spelling and limit its length before parsing.
    if not isinstance(value, str) or re.fullmatch(r"[1-9][0-9]{0,9}", value) is None:
        return False
    return int(value) <= MAX_UNLOCK_LEVEL


def normalize_cpp_type(raw: str) -> str:
    name = raw.strip()
    wrapper_match = re.match(r"CWrapper<\s*([A-Za-z_]\w*)\s*>?$", name)
    if wrapper_match:
        return wrapper_match.group(1)
    return re.sub(r"\s+", "", name)


def read_text_lossy(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="ignore")


def iter_cpp_function_bodies(text: str) -> list[tuple[str, str]]:
    functions: list[tuple[str, str]] = []
    pattern = re.compile(
        r"(?:extern\s+\"C\"\s+)?(?:[A-Z_]+\s+)*bool\s+([A-Za-z_]\w*)\s*\([^)]*\)\s*\{",
        re.MULTILINE,
    )
    for match in pattern.finditer(text):
        body_start = match.end()
        depth = 1
        index = body_start
        while index < len(text) and depth:
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
            index += 1
        if depth == 0:
            functions.append((match.group(1), text[body_start : index - 1]))
    return functions


def _first_template_argument(text: str, start: int) -> str | None:
    """Return the first top-level template argument beginning at ``text[start]``
    (just past the opening ``<``), honoring nested ``<...>``.

    Returns None for a malformed/unterminated template. Unlike a ``[^,;\\n]``
    capture, this stops the first argument at the matching top-level ``>`` or
    ``,``, so a single-argument registration (``register_type<CFoo>()``) and a
    nested wrapper (``register_type<CWrapper<CInner>>()``) are captured correctly
    instead of swallowing the trailing ``>()`` and being rejected.
    """
    depth = 0
    chars: list[str] = []
    for ch in text[start:]:
        if ch == "<":
            depth += 1
            chars.append(ch)
        elif ch == ">":
            if depth == 0:
                return "".join(chars)
            depth -= 1
            chars.append(ch)
        elif ch == "," and depth == 0:
            return "".join(chars)
        elif ch in ";\n":
            return None
        else:
            chars.append(ch)
    return None


def iter_cpp_template_type_names(text: str, call_name: str) -> set[str]:
    names: set[str] = set()
    # Strip comments first so a commented-out (runtime-disabled) registration is
    # not counted as a live one. Without this, iter_cpp_metadata_declarations
    # (which strips comments) would omit a commented V_META while this scan still
    # honored a commented register_type<...>, letting an unregistered reflected
    # type pass the coverage audit and then fail at runtime when built by name.
    text = strip_cpp_comments(text)
    pattern = re.compile(rf"\b{re.escape(call_name)}\s*<")
    for match in pattern.finditer(text):
        argument = _first_template_argument(text, match.end())
        if argument is None:
            continue
        name = normalize_cpp_type(argument)
        if is_concrete_cpp_class_name(name):
            names.add(name)
    return names


def iter_cpp_metadata_declarations(text: str) -> list[tuple[str, str | None, list[CppMetadataProperty]]]:
    declarations: list[tuple[str, str | None, list[CppMetadataProperty]]] = []
    text = strip_cpp_comments(text)
    for body in iter_cpp_macro_bodies(text, "V_META"):
        args = split_cpp_args(body)
        if len(args) < 2:
            continue
        class_name = normalize_cpp_class_token(args[0])
        if not is_concrete_cpp_class_name(class_name):
            continue
        base_class = normalize_cpp_class_token(args[1])
        if not is_concrete_cpp_class_name(base_class):
            base_class = None
        properties: list[CppMetadataProperty] = []
        for property_body in iter_cpp_macro_bodies(body, "V_PROPERTY"):
            property_args = split_cpp_args(property_body)
            if len(property_args) < 3:
                continue
            owner_class = normalize_cpp_class_token(property_args[0])
            property_name = property_args[2].strip()
            if not is_concrete_cpp_class_name(owner_class) or not re.match(r"^[A-Za-z_]\w*$", property_name):
                continue
            properties.append(
                CppMetadataProperty(
                    owner_class=owner_class,
                    name=property_name,
                    type_token=normalize_cpp_type_token(property_args[1]),
                )
            )
        declarations.append((class_name, base_class, properties))
    return declarations


def strip_cpp_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/|//[^\n\r]*", "", text, flags=re.DOTALL)


def iter_cpp_macro_bodies(text: str, macro_name: str) -> list[str]:
    bodies: list[str] = []
    pattern = re.compile(rf"\b{re.escape(macro_name)}\s*\(")
    for match in pattern.finditer(text):
        open_index = text.find("(", match.start(), match.end())
        close_index = find_matching_parenthesis(text, open_index)
        if close_index is not None:
            bodies.append(text[open_index + 1 : close_index])
    return bodies


def find_matching_parenthesis(text: str, open_index: int) -> int | None:
    if open_index < 0 or open_index >= len(text) or text[open_index] != "(":
        return None
    depth = 0
    quote: str | None = None
    escaped = False
    for index in range(open_index, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in {'"', "'"}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return None


def split_cpp_args(text: str) -> list[str]:
    args: list[str] = []
    start = 0
    paren_depth = 0
    angle_depth = 0
    square_depth = 0
    brace_depth = 0
    quote: str | None = None
    escaped = False
    for index, char in enumerate(text):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            continue
        if char in {'"', "'"}:
            quote = char
        elif char == "(":
            paren_depth += 1
        elif char == ")":
            paren_depth = max(0, paren_depth - 1)
        elif char == "<":
            angle_depth += 1
        elif char == ">":
            angle_depth = max(0, angle_depth - 1)
        elif char == "[":
            square_depth += 1
        elif char == "]":
            square_depth = max(0, square_depth - 1)
        elif char == "{":
            brace_depth += 1
        elif char == "}":
            brace_depth = max(0, brace_depth - 1)
        elif char == "," and paren_depth == 0 and angle_depth == 0 and square_depth == 0 and brace_depth == 0:
            args.append(text[start:index].strip())
            start = index + 1
    tail = text[start:].strip()
    if tail:
        args.append(tail)
    return args


def normalize_cpp_class_token(raw: str) -> str:
    return re.sub(r"\s+", "", raw.strip())


def normalize_cpp_type_token(raw: str) -> str:
    token = re.sub(r"\s+", " ", raw.strip())
    return re.sub(r"\s*([<>,:&*])\s*", r"\1", token)


def python_base_class_name(base: ast.expr) -> str | None:
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    return None


def is_concrete_cpp_class_name(name: str) -> bool:
    return name != "CWrapper" and re.match(r"^C[A-Za-z_]\w*$", name) is not None


def append_field(location: str, key: Any) -> str:
    if isinstance(key, str) and re.match(r"^[A-Za-z_]\w*$", key):
        return f"{location}.{key}"
    return f"{location}[{json.dumps(key)}]"


def append_index(location: str, index: int) -> str:
    return f"{location}[{index}]"


def get_state_id(state: Any) -> str | None:
    if not isinstance(state, dict):
        return None
    props = state.get("properties")
    if not isinstance(props, dict):
        return None
    state_id = props.get("stateId")
    return state_id if isinstance(state_id, str) else None


def reachable_states(edges: dict[str, set[str]], start: str) -> set[str]:
    seen: set[str] = set()
    pending = [start]
    while pending:
        state = pending.pop()
        if state in seen:
            continue
        seen.add(state)
        pending.extend(edges.get(state, set()) - seen)
    return seen


def validate_repo(repo_root: Path | str) -> list[ValidationIssue]:
    return ContentValidator(Path(repo_root)).validate()


def inventory_creature_overrides(repo_root: Path | str) -> list[CreatureOverride]:
    return ContentValidator(Path(repo_root)).inventory_creature_overrides()


def classify_creature_templates(repo_root: Path | str) -> CreatureClassification:
    return ContentValidator(Path(repo_root)).classify_creature_templates()


def report_unmigrated_creatures(repo_root: Path | str) -> list[UnmigratedCreature]:
    return ContentValidator(Path(repo_root)).report_unmigrated_creatures()


def report_legacy_class_checks(repo_root: Path | str) -> list[LegacyClassCheck]:
    return ContentValidator(Path(repo_root)).report_legacy_class_checks()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate game JSON resources and literal script refs.")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument(
        "--report-creature-overrides",
        action="store_true",
        help="Print the map-local creature override inventory as JSON and exit without validating.",
    )
    parser.add_argument(
        "--report-creature-classification",
        action="store_true",
        help="Print the metadata-derived player/monster classification as JSON and exit without validating.",
    )
    parser.add_argument(
        "--report-unmigrated",
        action="store_true",
        help=(
            "Print the production CCreature/CPlayer configs still missing race and/or "
            "creatureClass as JSON and exit without validating."
        ),
    )
    parser.add_argument(
        "--report-legacy-class-checks",
        action="store_true",
        help=(
            "Print the legacy getTypeId()-based player class checks still awaiting "
            "migration to getPlayerClassId() as JSON and exit without validating."
        ),
    )
    args = parser.parse_args(argv)

    if args.report_creature_overrides:
        overrides = inventory_creature_overrides(args.repo_root)
        json.dump([override.as_dict() for override in overrides], sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    if args.report_creature_classification:
        classification = classify_creature_templates(args.repo_root)
        json.dump(classification.as_dict(), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    if args.report_unmigrated:
        unmigrated = report_unmigrated_creatures(args.repo_root)
        json.dump([creature.as_dict() for creature in unmigrated], sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    if args.report_legacy_class_checks:
        legacy = report_legacy_class_checks(args.repo_root)
        json.dump([check.as_dict() for check in legacy], sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    issues = validate_repo(args.repo_root)
    if issues:
        for issue in issues:
            print(issue)
        print(f"Content validation failed: {len(issues)} issue(s)", file=sys.stderr)
        return 1

    print("Content validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
