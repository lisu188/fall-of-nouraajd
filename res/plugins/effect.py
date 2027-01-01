# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2025-2026  Andrzej Lis
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
def load(self, context):
    from game import CTag
    from game import CEffect
    from game import randint
    from game import register

    # CDamage has no Python constructor binding, so build damage packets
    # through the victim's game object factory.
    def spell_damage(creature):
        return creature.getGame().createObject("CDamage")

    def is_cultist(creature):
        affiliation = creature.getStringProperty("affiliation")
        return affiliation in {"cult", "marumi"} or "Cult" in creature.getType()

    @register(context)
    class Stun(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class EndlessPainEffect(CEffect):
        def onEffect(self):
            self.hurtVictim(self.getCaster().getDmgFor(self.getVictim()) * 15 // 100)

    @register(context)
    class AbyssalShadowsEffect(CEffect):
        def onEffect(self):
            dmg = spell_damage(self.getVictim())
            if self.getTimeLeft() > 1:
                dmg.setNumericProperty("shadow", self.getCaster().getDmgFor(self.getVictim()) * 45 // 100)
            else:
                dmg.setNumericProperty("shadow", self.getCaster().getDmgFor(self.getVictim()))
            self.hurtVictim(dmg)

    @register(context)
    class ArmorOfEndlessWinterEffect(CEffect):
        def onEffect(self):
            self.getVictim().healProc(20)

    @register(context)
    class MutilationEffect(CEffect):
        def onEffect(self):
            self.hurtVictim(self.getCaster().getStats().getNumericProperty("agility") // 4)

    @register(context)
    class LethalPoisonEffect(CEffect):
        def onEffect(self):
            self.hurtVictim(self.getCaster().getDmgFor(self.getVictim()) * 4 // 6)

    @register(context)
    class BloodlashEffect(CEffect):
        def onEffect(self):
            self.hurtVictim(int(self.getCaster().getDmgFor(self.getVictim()) * 0.75))

    @register(context)
    class ChloroformEffect(CEffect):
        def onEffect(self):
            victim = self.getVictim()
            if victim.getHp() * 4 > victim.getHpMax():
                self.removeTag(CTag.STUN)
            else:
                self.addTag(CTag.STUN)

    @register(context)
    class BarrierEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class ExposeCorruptionEffect(CEffect):
        def onEffect(self):
            caster = self.getCaster()
            victim = self.getVictim()
            clues = self.getNumericProperty("inquisitor_clues")
            base = max(1, caster.getStats().getNumericProperty("intelligence") // 3 + caster.getLevel())
            if is_cultist(victim):
                base += 2 + clues * 2
            damage = spell_damage(self.getVictim())
            damage.setNumericProperty("fire", base)
            self.hurtVictim(damage)

    @register(context)
    class SanctifiedWardEffect(CEffect):
        def onEffect(self):
            clues = self.getNumericProperty("inquisitor_clues")
            self.getVictim().healProc(3 + clues * 2)
            self.getVictim().addManaProc(4 + clues)

    @register(context)
    class WayfarersStrideEffect(CEffect):
        def onEffect(self):
            routes = self.getNumericProperty("wayfarer_routes")
            self.getVictim().addManaProc(6 + routes * 2)
            self.getVictim().healProc(2 + routes)

    @register(context)
    class SmugglersMarkEffect(CEffect):
        def onEffect(self):
            caster = self.getCaster()
            routes = self.getNumericProperty("wayfarer_routes")
            damage = spell_damage(self.getVictim())
            damage.setNumericProperty(
                "normal",
                max(1, caster.getStats().getNumericProperty("agility") // 3 + caster.getLevel() // 2 + routes),
            )
            self.hurtVictim(damage)

    # Baldur's Gate inspired repertoire.

    @register(context)
    class MelfsAcidArrowEffect(CEffect):
        def onEffect(self):
            self.hurtVictim(2 + self.getCaster().getLevel() // 2)

    @register(context)
    class CloudkillEffect(CEffect):
        def onEffect(self):
            damage = spell_damage(self.getVictim())
            damage.setNumericProperty("shadow", 3 + self.getCaster().getLevel())
            self.hurtVictim(damage)

    @register(context)
    class HoldPersonEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class WebEffect(CEffect):
        def onEffect(self):
            agility = self.getVictim().getStats().getNumericProperty("agility")
            if randint(1, 100) <= 35 + agility * 2:
                self.removeTag(CTag.STUN)
            else:
                self.addTag(CTag.STUN)

    @register(context)
    class SlowEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class ChillTouchEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class DoomEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class HasteEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class MirrorImageEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class StoneskinEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class BlessEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class ArmorOfFaithEffect(CEffect):
        def onEffect(self):
            pass

    @register(context)
    class DrawUponHolyMightEffect(CEffect):
        def onEffect(self):
            pass
