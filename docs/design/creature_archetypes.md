# Creature Archetypes: Monster Race Family Taxonomy

Status: Approved taxonomy (design), now partially **implemented** in runtime
config. Scope: groups the concrete production monster templates in
`res/config/monsters.json` into **race families**.

This section was originally authored as design-only, but the runtime archetype
config it specifies now exists: `res/config/creature_races.json` and
`res/config/creature_classes.json` are authored and staged, and the
`CCreatureRace` / `CCreatureClass` engine objects consume them (see
`src/object/CCreatureClass.h`, `src/object/CCreatureRace.h`). The race family ids
below remain the source of truth for the monster->race mapping; concrete monster
template ids are still **not** renamed.

### Implementation status

Assignments are **identity-only / baseline-preserving**: each archetype object
contributes no `baseStats`/`actions` (classes declare only a matching `mainStat`),
so composed stats and actions equal the pre-archetype legacy result.

| Monster template | Race | Class | Status |
| --- | --- | --- | --- |
| `Gooby` | `goobyRace` | `bruteClass` | Assigned |
| `OctoBogz` | `octoBogzRace` | `bruteClass` | Assigned |
| `Pritz` | `pritzRace` | `bruteClass` | Assigned |
| `PritzMage` | `pritzRace` | `mageClass` | Assigned |
| `GoblinThief` | `goblinRace` | `thiefClass` | Assigned |
| `Cultist` | `humanRace` | `cultistClass` | Assigned |
| `CultLeader` | `humanRace` | `cultistClass` | Assigned |

Notes:

- **`GoblinThief` → `thiefClass`**: the taxonomy's rogue role. Although the
  class selects `mainStat: agility` over `GoblinThief`'s own `strength`, this is
  numerically baseline-preserving *for this creature*: its `agility` and
  `strength` are equal at base (5 = 5) and in `levelStats` (2 = 2), and it wears
  no equipment, so `getMainValue()` returns the identical value under either main
  stat. Composed stats/actions therefore equal the legacy result.
- **`Cultist`/`CultLeader` race resolved as `humanRace`**: CRA-1 is resolved in
  favor of the human-faction interpretation — "cult" is an affiliation, not a
  biological race, and every use of the `Cultist` template (hostile cultists and
  the `questGiver`/`oldWoman` townsfolk it is reused for) is human, so they share
  `humanRace`. No `cultRace` id was invented. The assignment is race-only and
  baseline-preserving (`humanRace` contributes no stats/actions).
- **`Cultist`/`CultLeader` class assigned as `cultistClass`** at the template
  level. `cultistClass` is minimal (`mainStat: strength`, no actions/level
  growth), so it is mechanically baseline-preserving for every Cultist-derived
  use — the hostile cultists, the derived hostile templates
  (`ritualCultist`/`ashCultist`/`plagueCultist`), and the `questGiver`/`oldWoman`
  NPC reuses all keep their existing `strength` main stat and gain no abilities.
  Trade-off (UNRESOLVED-CLS-1): the two non-combat NPC reuses inherit the
  `cultistClass` *tag*, which is semantically imperfect though behaviorally
  inert. A later refinement can move the class to per-spawn / hostile-only
  assignment (or re-point the NPC reuses to a neutral human template); until
  then the template-level assignment keeps the class identity complete without
  any gameplay change.
- Player-class templates (`Warrior`, `Sorcerer`, `Assasin`, `Wayfarer`,
  `Inquisitor`) are a separate player-class extraction workstream; e.g.
  `WarriorClass` is authored in `res/config/creature_classes.json`.

## Naming policy

Per the creature-archetype naming policy, every race family id:

- uses lowerCamelCase, and
- ends with the suffix `Race` (e.g. `pritzRace`).

Concrete monster template ids in `res/config/monsters.json` (e.g. `Pritz`,
`PritzMage`) are **unchanged** by this taxonomy.

## Monster vs player-class classification

`res/config/monsters.json` mixes two kinds of top-level templates. Per AGENTS.md
("Map NPC vs player template rule"), `CPlayer`-class templates are *player
classes*, not monsters, and must not be placed as ordinary map actors. They are
excluded from the race-family taxonomy below.

Classification by the `class` field of each top-level template:

| Template id | `class` | Kind | In race taxonomy? |
| --- | --- | --- | --- |
| `Assasin` | `CPlayer` | Player class | No (player class) |
| `Sorcerer` | `CPlayer` | Player class | No (player class) |
| `Warrior` | `CPlayer` | Player class | No (player class) |
| `Inquisitor` | `CPlayer` | Player class | No (player class) |
| `Wayfarer` | `CPlayer` | Player class | No (player class) |
| `Gooby` | `CCreature` | Production monster | Yes |
| `OctoBogz` | `CCreature` | Production monster | Yes |
| `Pritz` | `CCreature` | Production monster | Yes |
| `PritzMage` | `CCreature` | Production monster | Yes |
| `Cultist` | `CCreature` | Production monster | Yes |
| `CultLeader` | `CCreature` | Production monster | Yes |
| `GoblinThief` | `CCreature` | Production monster | Yes |

The seven `CCreature` templates are the production monsters that require an
approved target race family (or a documented unresolved blocker).

## Source evidence used for grouping

Grouping is backed by template names/labels, animation paths, and how each
template is actually referenced in map configs/scripts:

- **Pritz / PritzMage** — shared `Pritz` name stem; both used together as the
  Pritscher siege force (`siegePritz` / `siegePritzMage` in
  `res/maps/siege/config.json`, with `"affiliation": "siege"`) and as ritual
  attackers (`ritualPritz` / `ritualMage` -> `PritzMage` in
  `res/maps/ritual/config.json`). `defendSiegeQuest` describes the attackers as
  the "Pritscher siege" and notes "Pritz mages carry extra wands". Shared lore +
  shared name stem => one race, `PritzMage` is the caster variant.
- **Gooby** — the named hunt boss "the Dreaded Gooby" (`res/maps/nouraajd`
  quest/dialog and `gooby` actor in `res/maps/nouraajd/config.json`). Distinct
  named creature; no other template shares its stem.
- **OctoBogz** — described in `res/maps/nouraajd/dialog2.json` as "twisted things
  part octopus, part hare, all shadowcraft" that lash with Abyssal Shadows. A
  distinct aberration lineage; no shared stem with any other template.
- **GoblinThief** — sole goblinoid template; carries the `preciousAmulet` in the
  amulet quest (`goblinThief` in `res/maps/nouraajd/config.json`). No other
  goblin template exists yet.
- **Cultist / CultLeader** — shared `Cult` stem and shared deployment as the
  ritual cult (`ritualCultist`, `ritualLeaderTemplate` -> `CultLeader` in
  `res/maps/ritual/config.json`; `CultLeader`/`Cultist` spawned together in
  `res/maps/nouraajd/script.py`). However `Cultist` is *also* reused as plain
  human NPCs (`questGiver`, `oldWoman` in `res/maps/nouraajd/config.json`, both
  `npc: true`). This makes the underlying race ambiguous (human cult faction vs.
  a distinct creature race), so these two are left **UNRESOLVED** below.

## Approved taxonomy

| Monster template (`res/config/monsters.json`) | Proposed race family id | Status | Source-backed rationale |
| --- | --- | --- | --- |
| `Pritz` | `pritzRace` | Approved | Pritscher siege/ritual footsoldier; shared `Pritz` stem. |
| `PritzMage` | `pritzRace` | Approved | Caster variant of the same Pritz force (siege/ritual mage wave). |
| `Gooby` | `goobyRace` | Approved | Named hunt creature "the Dreaded Gooby"; no shared stem. |
| `OctoBogz` | `octoBogzRace` | Approved | Distinct octopus/hare shadowcraft aberration (dialog2 lore). |
| `GoblinThief` | `goblinRace` | Approved | Sole goblinoid; reserves a goblin race for future goblin templates. |
| `Cultist` | (none yet) | **UNRESOLVED** | See blocker CRA-1. |
| `CultLeader` | (none yet) | **UNRESOLVED** | See blocker CRA-1. |

Every production (`CCreature`) monster template is accounted for: five have an
approved race family, two are explicitly unresolved.

### Proposed race families summary

- `pritzRace` — `Pritz`, `PritzMage`
- `goobyRace` — `Gooby`
- `octoBogzRace` — `OctoBogz`
- `goblinRace` — `GoblinThief`

All proposed ids end with the required `Race` suffix.

## Unresolved design blockers

### CRA-1: Cult templates (`Cultist`, `CultLeader`) race family — RESOLVED (`humanRace`)

**Resolution:** "cult" is a *faction/affiliation*, not a biological race. The
`Cultist` template is not used purely as a hostile creature — it is also the base
template for ordinary town NPCs (`questGiver`, `oldWoman` in
`res/maps/nouraajd/config.json`, both `npc: true` with `CNpcRandomController`) —
and every one of those uses (robed cultists and townsfolk alike) is **human**.
The shared race family is therefore **`humanRace`**, not a `cultRace`. This
answers the original open questions as follows:

1. *Is "cult" a race or a human faction?* — A human faction. Members share
   `humanRace`.
2. *Re-point the NPC reuse, or tolerate it?* — Tolerate it. Because the shared
   race is `humanRace`, it is correct for the `questGiver`/`oldWoman` reuses too,
   so no re-pointing is needed. `race: humanRace` is assigned at the template
   level and is baseline-preserving for every use (the race contributes no
   stats/actions).
3. *Does `CultLeader` share the family?* — Yes; `CultLeader` is also `humanRace`.

No `cultRace` id was invented. What remains deferred is the combat **class**: a
`cultistClass` role would be wrong for the non-combat NPC reuses if attached at
template level (see UNRESOLVED-CLS-1), so the class is left unassigned pending
that separate decision. `Cultist` and `CultLeader` now carry `humanRace`
(race-only).

## Notes for downstream (EPIC_02) work

- This document is the source of truth for the monster->race mapping. The later
  task that authors `res/config/creature_races.json` should consume the approved
  ids above and must also add the file to the root `CMakeLists.txt` resource copy
  rules (creating `res/**` runtime config requires that update). It was
  intentionally **not** created here to avoid stepping on that work and to avoid
  an untracked/uncopied resource.
- Player-class templates (`Assasin`, `Sorcerer`, `Warrior`, `Inquisitor`,
  `Wayfarer`) are out of scope for creature races.

---

# Creature Class IDs: Reusable Combat-Role Taxonomy

Status: Approved taxonomy (design). Scope: defines reusable creature **class
ids** that represent a learned **combat role / progression** (e.g. caster,
front-line bruiser, rogue), to be consumed by the later `res/config/creature_classes.json`
authoring work (EPIC_02). This section **extends** the race-family taxonomy
above; it does not rewrite or contradict it.

A **class is orthogonal to a race**: a race is *what a creature is* (species /
lineage), a class is *what role it has learned to fight as*. Two creatures of
different races can share a class (a Pritz mage and a human cultist can both be
`mageClass`), and a single race can contain members of several classes.

This taxonomy is now **implemented** in runtime config: the class ids it defines
are authored in `res/config/creature_classes.json` (`bruteClass`, `mageClass`,
`WarriorClass`) and referenced from templates via the `creatureClass` property. It
still does **not** rename any concrete template id in `res/config/monsters.json`.
See the Implementation status table at the top of this document for current
assignments.

## Naming policy (classes)

Per the creature-archetype naming policy enforced by
`scripts/validate_content.py` (`CREATURE_CLASS_ID_SUFFIX = "Class"`,
`CREATURE_CLASS_REFERENCE_PROPERTY = "creatureClass"`), every class id:

- uses lowerCamelCase, and
- ends with the suffix `Class` (e.g. `mageClass`).

The JSON property that *references* a class from a template is `creatureClass`,
never the reserved object-constructor key `class`.

Concrete template ids in `res/config/monsters.json` are **unchanged** by this
taxonomy. Existing player templates (`Sorcerer`, `Warrior`, `Assasin`,
`Inquisitor`, `Wayfarer`) remain class-bearing concrete templates with their ids
preserved; the reusable class ids below describe the *role* each one already
embodies and do not replace those templates.

## How existing templates express a role (source evidence)

Roles are grounded in each template's `mainStat` and its `levelling` ability set
in `res/config/monsters.json`:

- **Caster / mage role** — `mainStat: intelligence`; learns offensive spells.
  `Sorcerer` (`MagicMissile`, `FrostBolt`, `ShadowBolt`, `ChaosBlast`, ...),
  `PritzMage` (`MagicMissile`, `FrostBolt`).
- **Front-line bruiser role** — `mainStat: strength`; learns strikes / sustain.
  `Warrior` (`Strike`, `Barrier`, `BloodThirst`, `DeathStrike`),
  plus the strength-based melee monsters `Gooby`, `OctoBogz`, `Pritz`.
- **Rogue / thief role** — `mainStat: agility`; learns stealth / poison / mark
  abilities. `Assasin` (`SneakAttack`, `Mutilation`, `LethalPoison`,
  `Backstab`), `Wayfarer` (`WayfarersStride`, `SneakAttack`, `SmugglersMark`,
  `Backstab`), and the agility-flavoured `GoblinThief` (its `label` is
  "Goblin Thief").
- **Holy / inquisitor martial role** — `mainStat: intelligence` but melee-armed
  (`Sword` + `Robe`); a hybrid sword-and-faith fighter. `Inquisitor`
  (`ExposeCorruption`, `Strike`, `SanctifiedWard`, `Barrier`).
- **Cult role** — `Cultist` / `CultLeader` are deployed as the ritual cult
  (see the race-family section). As a *combat role* they fight as low-tier melee
  (`mainStat: strength`, basic attacks; `CultLeader` is the elite variant). The
  role "cultist" here is a thematic faction-fighter, distinct from the
  unresolved *race* question for these templates (see below).

## Approved class taxonomy

| Class id | Combat role | Primary stat | Maps to existing templates |
| --- | --- | --- | --- |
| `mageClass` | Spell caster (ranged magical damage) | intelligence | `Sorcerer` (player), `PritzMage` |
| `bruteClass` | Front-line melee bruiser | strength | `Warrior` (player), `Gooby`, `OctoBogz`, `Pritz` |
| `thiefClass` | Rogue / stealth striker | agility | `Assasin` (player), `Wayfarer` (player), `GoblinThief` |
| `martialClass` | Sword-and-faith hybrid fighter (holy martial) | intelligence (melee-armed) | `Inquisitor` (player) |
| `cultistClass` | Faction melee fighter / ritual cultist | strength | `Cultist`, `CultLeader` (elite variant) |

Every proposed class id ends with the required `Class` suffix and is
lowerCamelCase. All twelve concrete templates have a role mapping.

### Proposed classes summary

- `mageClass` — caster; `Sorcerer`, `PritzMage`.
- `bruteClass` — strength melee; `Warrior`, `Gooby`, `OctoBogz`, `Pritz`.
- `thiefClass` — agility rogue; `Assasin`, `Wayfarer`, `GoblinThief`.
- `martialClass` — holy martial hybrid; `Inquisitor`.
- `cultistClass` — ritual cult fighter; `Cultist`, `CultLeader`.

## Acceptance: no class id duplicates a concrete template id

Concrete top-level template ids in `res/config/monsters.json` are:
`Assasin`, `Gooby`, `OctoBogz`, `Pritz`, `PritzMage`, `Sorcerer`, `Warrior`,
`Cultist`, `CultLeader`, `GoblinThief`, `Inquisitor`, `Wayfarer`.

None of these template ids end with `Class`, and none equal any approved class
id above (`mageClass`, `bruteClass`, `thiefClass`, `martialClass`,
`cultistClass`). The suffix policy makes collision structurally impossible:
template ids are PascalCase concrete names, class ids are lowerCamelCase ending
in `Class`. **No class id duplicates any concrete template id.**

## Class vs the Cultist/CultLeader race blocker

The race-family section leaves `Cultist` / `CultLeader` **UNRESOLVED** at the
*race* level (blocker CRA-1: is "cult" a biological race or a human faction, and
how to handle the NPC reuse of `Cultist` for `questGiver` / `oldWoman`).

Because **class is orthogonal to race**, `cultistClass` as a *combat role* is
independent of CRA-1 and resolves cleanly: it describes how the hostile cult
templates fight (low-tier melee, `CultLeader` elite), regardless of which race
family they eventually land in. Assigning `cultistClass` does **not** require
CRA-1 to be resolved, and does **not** pre-judge it.

One consequence to flag for downstream: the NPC reuses of the `Cultist`
template (`questGiver`, `oldWoman`, both `npc: true`) are not combatants, so a
`creatureClass: cultistClass` reference, if added at the template level, would
also attach to those NPCs. EPIC_02 authoring should attach class either per
spawn or only to the hostile uses, OR re-point the NPC reuses to a neutral human
template first (this is the same re-pointing question raised by CRA-1, item 2).
Marked **UNRESOLVED-CLS-1** below; it does not block approving the class id list.

## Unresolved class items

### UNRESOLVED-CLS-1: Cultist template's NPC reuse vs `cultistClass` — RESOLVED (template-level, minimal)

The `Cultist` template is reused as non-combat NPCs. This is resolved by keeping
`cultistClass` **minimal** (`mainStat: strength`, no actions or level growth) and
attaching it at the **template level**. Because the class contributes no
abilities and only names the `strength` main stat the Cultist-derived templates
already use, the attachment is mechanically **baseline-preserving for every use**,
including the `questGiver`/`oldWoman` NPC reuses (which keep their stats and gain
nothing). The residual cost is purely semantic — those two NPCs carry a
`cultistClass` tag they would not thematically warrant. A future refinement may
move the class to per-spawn / hostile-only assignment (or re-point the NPC reuses
to a neutral human template); that is a cosmetic cleanup, not a correctness fix,
so it is deferred rather than blocking the class assignment.

### UNRESOLVED-CLS-2: `martialClass` lore name needs human approval

`martialClass` currently has exactly one member (`Inquisitor`) and is partly a
catch-all for the "intelligence main stat but sword-armed holy fighter" shape.
The role exists and is correct, but the *name* (`martialClass` vs e.g. a more
lore-specific holy/inquisitor name) should be confirmed by design before runtime
authoring. The id itself is policy-valid; only the lore label is pending.

## Notes for downstream (EPIC_02) class work

- This section is the source of truth for the template->class (role) mapping.
  The later task that authors `res/config/creature_classes.json` should consume
  the approved class ids above, reference them via the `creatureClass` property
  (never `class`), and must add the new file to the root `CMakeLists.txt`
  resource copy rules. The runtime config was intentionally **not** created here
  (doc-only deliverable; class-config authoring is EPIC_02 work) to avoid an
  untracked/uncopied resource.
- Classes (roles) and races (species) are independent axes. A future template
  may carry both a race family id and a `creatureClass` id.

---

# Creature action merge contract

Under this approved contract, the engine merges actions from least to
most specific. Each source overwrites earlier actions with the same key.
Other actions survive.

## Precedence order

1. Race actions.
2. Class starting actions, then the class's unlocked `levelling` entries.
   With tracks, process each class in track order using that track's level.
   Otherwise use the single class and the creature's level.
3. Template actions in template order.
4. The creature's own unlocked `levelling` entries, then its stored `actions`.

An unlock is available at its level and above. Level keys use the integer
prefix accepted by `std::stoi`. A missing numeric prefix or an out-of-range
integer gives an unlock level of zero.

## Deduplication key (last/most-specific wins)

An action with a `typeId` is keyed by that ID. An action without one is keyed
by its `name`. IDs and names occupy separate namespaces, so an action named
`Attack` with no ID can coexist with an action whose ID is `Attack`.
A concrete definition with that ID replaces an inherited one. Source order
determines which definition survives. The resulting set has its own iteration order.

## Where this is enforced and tested

`CCreature::addAction` uses the same key for the stored set that
`CCreature::getEffectiveInteractions` uses when combining all sources.
`setActions` calls `addAction` per entry. See the following cases in
`tests/unit/test_object.cpp`.

- `test_creature_action_merge_dedupes_by_type_id`
- `test_creature_effective_interactions_compose_archetype_sources`
- `test_creature_effective_interactions_compose_and_dedupe_sources`

---

# Creature stat precedence contract

Under the approved stat contract, every call to `CCreature::getStats`
produces a fresh, mutable stat block. Changing that block leaves the creature
and its sources untouched. A later read reflects the current sources.

## Approved precedence order

A creature's effective stats are composed by accumulating, in this order from
least specific to most specific (a later source's contribution is applied on
top of the earlier ones):

1. **`race.baseStats`** — flat stats every member of the race always has.
2. **`creatureClass.baseStats`** — flat stats granted by the creature's class at
   creation.
3. **`creature.baseStats` overrides** — the concrete template / spawn's own
   `baseStats` (today's `CCreature::baseStats`), layered on top of race/class
   base.
4. **`creatureClass.levelStats` (per level)** — the class's per-level stat growth,
   applied once for each level the creature has reached.
5. **`creature.levelStats` overrides (per level)** — the concrete template's own
   per-level growth (today's `CCreature::levelStats`), applied once per level.
6. **Equipment** — the stat bonuses of every equipped item.
7. **Effects** — the stat bonuses of every active effect.

Numeric stats accumulate additively (each source's per-property value is added),
so for numeric properties "later overrides earlier" means the later source's
contribution is layered on top of (added after) the earlier sources. The
ordering still matters for any non-commutative or selecting step (notably the
main stat below) and to give a single, reproducible composition.

### Racial advancement (racialLevel) — future-gated growth source

Racial advancement is modeled **separately from the class-driven `level`**
(EPIC_08/STORY_04/SUBSTORY_01): `CCreatureRace.racialLevelStats` is a
hit-dice-style per-racial-level growth block and `CCreature.racialLevel` counts
racial levels, distinct from `CCreature.level`. It folds in **between positions
3 and 4** above (position "3a"): race-derived growth is the least-specific
per-level source, so it opens the growth block ahead of
`creatureClass.levelStats` and `creature.levelStats`, mirroring how
`race.baseStats` leads the base block. Both default neutral (`racialLevel = 0`,
empty progression), so the fold is a strict no-op for all existing content, and
there is deliberately **no XP or level-up wiring** for `racialLevel` yet —
raising it requires explicit XP/scale design and is deferred. The legacy path
(`race == null`) has no racial source by construction. Pinned by
`test_racial_progression_defaults_keep_composition_neutral` and
`test_racial_level_composes_race_progression_independently_of_class_level` in
`tests/unit/test_object.cpp`.

## Main stat selection (class first, then legacy creature baseStats)

The first ordered track whose class supplies a nonempty `mainStat` wins.
When there are no tracks, the creature's single `creatureClass.mainStat`
takes that role. If no applicable class names a main stat, use
`creature.baseStats.mainStat`. The race and overlays can change the numeric
value of the selected property. They cannot select a different property.

## Where this is enforced and tested

`CCreature::getStats` adds typed `StatsModifier` values in source order. It
adds each per-level contribution once per level and constructs a new `CStats`
from the total and the selected name. Public `CStats::apply` and `addBonus`
retain all 17 reflective writes, including zero increments, dynamic-property
precedence and notification order. The native tests
`test_no_archetype_creature_stats_keep_legacy_composition` and
`test_creature_stat_precedence_orders_sources_and_main_stat` in
`tests/unit/test_object.cpp` verify composition and the main-stat fallback.

`testClassTrackSelectionWork` in `tests/unit/test_engine_hotspot_performance.cpp`
checks six combinations of tracks and levels. Each check allows one stat
composition, including the action query, and zero reflective increments.

`test_stat_composition_matches_reflective_reference_and_reads_current_inputs`
compares all 17 fields and the selected main stat against the old reflective
sequence for legacy, race, single-class, multiclass and template combinations.
It also checks source immutability and fresh reads after changing levels,
sources, track order, equipment and effects. The native performance guard
`test_stat_composition_eliminates_repeated_reflective_increments` keeps a fixed
224-read workload: the old reference must perform 47,872 reflective increments,
and private composition must perform zero with identical stat values. The
opt-in, thread-local work probe is disabled outside the test scope; it is not a
Python API. Existing performance budgets remain unchanged.

The motivating Linux RelWithDebInfo Callgrind runs are
[36866218517](https://github.com/lisu188/fall-of-nouraajd/actions/runs/36866218517)
(head `a7243c21`, merge checkout `d3ed3b4f`, artifact `11166398195`) and
[36870737479](https://github.com/lisu188/fall-of-nouraajd/actions/runs/36870737479)
(head `01d98505`, merge checkout `2d12ef24`, artifact `11167287018`). Both completed
all 36 handler and 49 map cases with exit zero; `CStats::apply` accounted for
55.07% and 55.39% of handler instruction reads respectively. These are baseline
profiles, not a measured speedup for the private fold. The retained workflow
configured with `GAME_CONFIGURE_BUILD_TYPES=RelWithDebInfo ./configure.sh`, built
`_game`, `handler_unit_tests` and `map_unit_tests`, then ran:

```sh
python3 scripts/profile_native_tests.py --build-dir cmake-build-relwithdebinfo \
  --output-dir "test/native-callgrind/<run-id>-1/runtime" --suite both --timeout-seconds 1800
```

The profiling tool runs the complete binaries on virtual displays. After-change
native guard, full-suite and coverage results must come from the selected build
workflow; a new complete profile is required before reporting timing or
instruction-count improvement.

---

# Legacy fallback compatibility contract

A legacy creature has no race, single class, class tracks or templates.
The following rules keep old saves and unassigned templates compatible.

## Approved hard rule

1. `CCreature::getStats` takes the creature's own `baseStats` including
   `mainStat`, adds its `levelStats` once per level, then applies equipment
   bonuses and effect bonuses. This must reproduce the pre-archetype values.
2. `CCreature::levelUp` increments the level and stores that level's concrete
   unlock in `actions`. A creature with archetype sources instead signals
   `interactionsChanged` so observers can query the derived actions. Both
   cases restore HP and mana after processing unlocks.

## Deserialization assigns no default race or class

`CCreature` declares optional `race`, `creatureClass`, `classTracks` and
`templates` properties in `src/object/CCreature.h`. Missing references stay
null and missing collections stay empty. Loading must preserve a legacy
creature unless an explicit, version-gated migration assigns an archetype.

## Where this is grounded and enforced

`test_no_archetype_creature_stats_keep_legacy_composition` in
`tests/unit/test_object.cpp` checks the legacy stat values.
`test_levelup_legacy_path_serializes_unlock_into_actions` and
`test_levelup_composed_path_unlocks_via_effective_interactions_without_serializing`
in `tests/unit/test_core.cpp` check both forms of level-up.

---

# Creature template overlay layer (future mechanics, EPIC_08)

Status: Scaffolding (definition object + composition hook landed; no content uses
it). Scope: an OPTIONAL, ORDERED transformation layer for variant overlays --
elite, undead, cult-touched, diseased, boss -- applied AFTER race/class
composition. Templates never replace the race or the `creatureClass` reference;
boss/cult status is expressly NOT modeled as a race.

- **Definition object** — `CCreatureTemplate` (`src/object/CCreatureTemplate.h`),
  a CGameObject-derived metadata definition like `CCreatureRace`/`CCreatureClass`
  (registered in `NativePlugin::register_creatures`, never spawnable, never a
  `CCreature` subtype). Properties, all optional with neutral defaults:
  `statAdjustments` (additive `CStats` delta), `actions` (action additions),
  `subtypes` (data-only classification tags), `scaleAdjustment` (delta to
  `getScale`), and `order` (the ordering key).
- **Attachment** — `CCreature.templates` (`std::set` V_PROPERTY, so template
  references serialize/clone exactly like the race/class references). Templates
  apply in ascending `order`, ties broken by configured identity
  (`CCreature::getOrderedTemplates`).
- **Stat hook** — `CCreature::getStats` adds `statAdjustments` in
  template order after growth and
  before equipment/effects. **Action hook** — `getEffectiveInteractions` merges
  template actions after class sources and before the concrete template's own
  sources, under the same dedupe key as the action merge contract. **Scale
  hook** — `getScale` adds the accumulated `scaleAdjustment`.
- **Neutrality invariant** — a creature with NO templates composes bit-identically
  to the contracts above; example definitions in
  `res/config/creature_templates.json` are intentionally unreferenced. Pinned by
  `test_no_template_creature_composes_bit_identically_to_baseline`,
  `test_creature_templates_compose_after_race_and_class_in_order`,
  `test_creature_templates_do_not_replace_race_or_class` and
  `test_creature_template_metadata_round_trip` in `tests/unit/test_object.cpp`.

# Multiclass class-track layer (future mechanics, EPIC_08)

Status: Scaffolding (record object + composition hooks landed; no content uses
it). Scope: support multiclass creatures by storing ORDERED class-level records
alongside — not instead of — the single `creatureClass` reference. Every current
creature has an empty track set and keeps the single-class paths bit-identically.

- **Record object** — `CCreatureClassTrack` (`src/object/CCreatureClassTrack.h`),
  a CGameObject-derived record like the other archetype definitions (registered
  in `NativePlugin::register_creatures`, never spawnable, never a `CCreature`
  subtype). Properties, all with neutral defaults: `creatureClass` (the class the
  track advances; a null class contributes nothing), `level` (the per-track class
  level, default 0) and `order` (the ordering key, default 0).
- **Attachment** — `CCreature.classTracks` (`std::set` V_PROPERTY, so track
  records serialize/clone exactly like the race/class/template references; no
  bespoke serializer needed). Tracks apply in ascending `order`; ties break on an
  explicit chain that exhausts every stable configured field before touching
  names: track `typeId`, then referenced-class `typeId`, then the per-track
  `level`, then track/class names (`CCreature::getOrderedClassTracks`).
  Config-referenced records always carry a stable `typeId`, so distinctly
  configured tracks always order deterministically; same-order tracks that tie on
  the whole configured chain (same class identity, same level) contribute
  identically, so their relative order cannot change the composed result. The one
  residual shape — same-order fully-anonymous tracks referencing *different*
  anonymous inline classes — falls back to engine-generated names (stable within
  a run and across save/load, but not across fresh loads) and is therefore
  documented-unsupported: give such tracks distinct `order` keys or reference
  their classes by id.
- **Precedence vs the single `creatureClass`** — when `classTracks` is non-empty
  the tracks SUBSUME the single `creatureClass` for every class-derived
  contribution (base stats, level growth, actions, mainStat); the `creatureClass`
  reference itself is preserved untouched (never replaced, still serialized).
  This keeps mixed configurations deterministic: class contributions come from
  exactly one source — the tracks when present, the single class otherwise. A
  single track referencing class `K` with level `L` composes identically to the
  legacy single `creatureClass = K` at creature level `L`.
- **Stat growth merge** — `CCreature::getStats` adds each track's
  `class.baseStats` at position 2 and its `class.levelStats` once per track
  level at position 4. Both passes use the same ascending track order. All
  other contributions keep their usual positions.
- **Action merge** — `getEffectiveInteractions` replaces the single-class
  positions 2-3 with the tracks in ascending order: each track contributes its
  class's starting actions then its `levelling` unlocks gated by the TRACK's own
  level. Later tracks win duplicate keys over earlier ones (same dedupe key as
  the action merge contract), and the concrete creature's own levelling/actions
  stay most specific, mirroring the template layer's semantics.
- **Main stat rule** — the FIRST track (in `order`) whose class names a
  non-empty `mainStat` is authoritative; if no track names one, the composed
  block falls back to the legacy `creature.baseStats.mainStat`. With no tracks
  the existing class-first/legacy-fallback rule is untouched.
- **Deferred (not wired yet)** — XP/level-up flow for tracks: `levelUp()` still
  advances only the legacy `level`; per-track levels change only via
  configuration/serialization, exactly like `racialLevel` before its XP design.
- **Neutrality invariant** — a creature with NO tracks composes bit-identically
  to the contracts above. Pinned by
  `test_no_class_track_creature_composes_bit_identically_to_baseline`,
  `test_creature_class_tracks_fold_deterministically_in_order`,
  `test_single_class_track_matches_single_creature_class`,
  `test_same_order_class_tracks_tie_break_deterministically` and
  `test_creature_class_track_metadata_round_trip` in
  `tests/unit/test_object.cpp`, plus the clone round-trip
  `test_creature_clone_preserves_class_tracks` in `tests/unit/test_core.cpp`.

# Developer guide: adding a race, a class, or a monster

Status: Reference. Scope: the concrete, file-level steps for extending the
archetype model, and the rules that must not be violated. This ties together the
taxonomy and the contracts above into a checklist so a future agent adds content
in the right places and does not reintroduce player-only class/race logic.

## Where each thing lives

| Thing | Authored in | Engine object | Notes |
| --- | --- | --- | --- |
| Race archetype | `res/config/creature_races.json` | `CCreatureRace` (`src/object/CCreatureRace.h`) | Metadata only; not a spawnable creature. Id ends with `Race`. |
| Class archetype | `res/config/creature_classes.json` | `CCreatureClass` (`src/object/CCreatureClass.h`) | Metadata only. Id ends with `Class` and must not duplicate a concrete template id. |
| Concrete monster | `res/config/monsters.json` | `CCreature` / `CPlayer` template | Keeps its own id; references a race/class by `{"ref": "..."}`. |

Both archetype objects are registered as constructible types in
`src/core/CModule.cpp` (`register_type_metadata<CCreatureRace, CGameObject>()` /
`<CCreatureClass, CGameObject>()`, plus the pybind `class_` bindings). A new
*field* on either object must be wired through its `V_META` property list and, if
Python needs it, its pybind bindings — but adding a new *instance* (a new race or
class id) needs no C++ change, only JSON.

## Adding a monster archetype (race and/or class)

1. **Add the race** to `res/config/creature_races.json` and/or the **class** to
   `res/config/creature_classes.json`. Follow the naming policy: lowerCamelCase,
   suffix `Race` / `Class`, and never let a class id equal a concrete template id.
2. **Assign it** on the concrete template in `res/config/monsters.json` via a
   `"race": {"ref": "<raceId>"}` and/or `"creatureClass": {"ref": "<classId>"}`
   entry. Do **not** rename the concrete template id.
3. **Keep monster assignments baseline-preserving** unless the task explicitly
   changes balance: an identity-only archetype contributes no `baseStats`/`actions`
   (a class may declare only a matching `mainStat`), so composed stats and actions
   equal the pre-archetype legacy result. See the *Implementation status* table for
   worked examples (e.g. `GoblinThief` → `thiefClass` is baseline-preserving because
   its `agility` and `strength` are equal).
4. **Regenerate the stat baseline fixture** when an assignment changes composed
   stats: `tests/fixtures/creature_stat_scale_baseline.json` is config-derived and
   guarded by `tests/test_creature_stat_scale_baseline.py`.

## Staging is required (do not skip)

`res/config/*.json` files are **not** globbed into the build — each is staged by an
explicit `configure_file(res/config/<name>.json config/<name>.json)` line in
`CMakeLists.txt` (see the block around lines 262–277, which already lists
`creature_races.json` and `creature_classes.json`). If you introduce a **new**
config file, add its `configure_file` line, or the engine will not load it at
runtime and `createObject` will fall back to class-name construction — a failure
that unit tests and `validate_content.py` do not catch but the gameplay
walkthrough does.

## What validation enforces

`scripts/validate_content.py` (run `python3 scripts/validate_content.py
--repo-root .`) already checks that:

- every `CCreatureClass` `actions` / `levelling` entry resolves to a
  `CInteraction`.
- `levelling` keys on creature classes and concrete creature templates use
  decimal strings from `"1"` through `"2147483647"`, with ASCII digits and no
  leading zeros. Larger values overflow the engine's `std::stoi` conversion
  and make the action available at every level on composed creatures.
- map `script.py` player class checks reference a **known** class id
  (`getPlayerClassId()` against config-derived ids);
- only races whose `playerSelectable` property is true participate in player race
  selection.

Extend the validator (and `tests/test_content_validator.py`) when you add a new
class/race invariant rather than relying on runtime discovery.

## Rules that must not be violated

- **Do not rename** concrete monster/player template ids in `monsters.json`, nor
  any quest/dialog/object id. The archetype layer references templates; it never
  renames them.
- **Do not invent a player-selectable race.** `CCreatureRace.playerSelectable`
  defaults to `false`; monster races are non-selectable. Making a race
  player-selectable (or adding a new player race/class) is **content-owner-gated**
  and must not be inferred by an agent — it requires explicit approval, because it
  changes the player-facing new-game roster. Assigning an existing archetype to a
  *monster* is not gated.
- **Never assign a default archetype implicitly.** Per the *Legacy fallback
  compatibility contract*, deserialization must not seed a race/`creatureClass`;
  a creature is legacy unless its data explicitly declares one.
- **Compose, don't special-case.** Stats and actions must flow through the
  documented precedence/merge order (see the *stat precedence* and *action merge*
  contracts), not through player-type or class-name branches in gameplay code.

## Approved player-selectable races

Content-owner approval (recorded 2026-07-20, session-directed by the repository
owner): the playable race roster is the set below — exactly the races already
shipped as `playerSelectable: true` in `res/config/creature_races.json`. This
list is the deliverable of `[EPIC_01][STORY_03][SUBSTORY_01]` (creature-archetype
plan): it was **not** inferred from art, labels, or assumptions; it records the
owner-ratified as-shipped roster. Any future addition to (or removal from) this
roster remains content-owner-gated per the rules above.

| Race id | Label | Description | Stat identity (`baseStats`) |
|---|---|---|---|
| `humanRace` | Human | The marches' baseline people; the neutral default every player template carries when no race is chosen. | Balanced (no modifiers) |
| `outlanderRace` | Outlander | Hardy settlers from beyond the marches; enduring and strong, but unlettered and deliberate. | STR +1, STA +2, AGI −1, INT −2 |
| `highlanderRace` | Highlander | Clansfolk of the high passes; raw strength and endurance over grace and book-learning. | STR +2, STA +1, AGI −1, INT −2 |
| `wandererRace` | Wanderer | Road-worn travellers living by wit and quickness rather than muscle. | AGI +2, INT +1, STR −1, STA −2 |

Monster race families (`goobyRace`, `octoBogzRace`, `pritzRace`, `goblinRace`)
stay `playerSelectable: false` and are intentionally outside the playable
roster. The JSON implementation of this list already exists and round-trips
through the class/race separation (see `res/config/creature_races.json` and the
player-selectable race menu in `res/game.py`); this section is the design record
that approves it.
