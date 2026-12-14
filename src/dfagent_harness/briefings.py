"""Situation briefings (GOAL.md step 5, guidance layer 5).

When a strange mood, siege, caravan, or migrant wave starts, the
event carries a short briefing: what this is, what usually matters,
the options, and the cost of ignoring it — just in time, in a few
hundred tokens. The agent knows nothing about DF; the briefing is
the harness teaching it, in the moment, not in a prompt.

The briefing text is static (curated from the DF wiki, not
generated), so it costs nothing per tick. The wiki references are
the top pages for the event kind, fetched once and cached by kind
(the wiki is static data). The agent can pull the full page with
GET /v1/wiki/<slug> when it needs more than the briefing.

Briefings attach to attention items (see attention.build_attention):
an item whose kind has a briefing carries a ``briefing`` field.
A briefing also folds in what the skill library / reflection
offer for its kind (R2-28: promoted skills declared relevant,
deviation lessons, synthesis lines -- reflection.
briefing_offerings), attached by ``attach_offering`` as an
option with its evidence, never as an instruction.
"""

from __future__ import annotations

import time
from typing import Any

# The briefing for each event kind. Keep each field to one or two
# sentences — the whole briefing is a few hundred tokens at most.
BRIEFINGS: dict[str, dict[str, str]] = {
    "new_arrival": {
        "what": ("A new creature has entered the map — a visitor, a "
                 "wild animal, or livestock. Visitors may petition "
                 "to stay, trade, or just pass through."),
        "matters": ("Whether it is hostile, and how close it is to "
                    "your dwarves. A wild animal near the fort is a "
                    "threat; a visitor at the edge is usually not."),
        "options": ("Watch it, or leave it alone. The line above "
                    "already names what it is, where it is, and how "
                    "close it is to your dwarves. If it is hostile "
                    "and close, the harness locks the fort's doors "
                    "when it closes in; there is no military to "
                    "muster yet."),
        "cost": ("Ignoring a hostile creature near your dwarves "
                 "risks a dwarf being attacked. Ignoring a harmless "
                 "visitor costs nothing."),
    },
    "cavern_creature": {
        # A cavern dweller (demon, troll, troglodyte) deep below the
        # fort — NOT a visitor. units.lua labels any non-citizen,
        # non-hostile, non-animal humanoid a visitor; attention
        # reclassifies deep ones here (run #12: demons labelled
        # "visitor" with immigration/agent/war wiki refs).
        "what": ("A creature from the deep caverns is on the map — "
                 "a demon, troll, troglodyte, or other cavern "
                 "dweller. It lives down there; it did not come "
                 "to visit, trade, or petition."),
        "matters": ("Whether it can reach your dwarves. A cavern "
                    "creature 100+ levels below the fort is no "
                    "threat unless your dwarves dig down to it; "
                    "one near the fort's level is."),
        "options": ("Leave it alone — it stays in the caverns. If "
                    "it climbs toward the fort, the harness locks "
                    "the fort's doors when it closes in; there is "
                    "no military to muster yet."),
        "cost": ("Ignoring a distant cavern creature costs "
                 "nothing. Ignoring one that reaches the fort "
                 "risks dwarf deaths."),
    },
    "citizen_new": {
        "what": ("New dwarves have arrived (a migrant wave). They "
                 "are citizens now and need food, drink, and a bed."),
        "matters": ("More mouths to feed and more hands to work. "
                    "Check drink and food stocks — a wave can halve "
                    "your runway. New dwarves need beds or they "
                    "sleep on the floor and grow unhappy."),
        "options": ("Assign labours (especially mining and "
                    "hauling), build beds, and make sure brewing "
                    "keeps up with the extra drinkers."),
        "cost": ("Ignoring a migrant wave means hungry, thirsty, "
                 "bedless dwarves — stress climbs and someone may "
                 "snap."),
    },
    "hostile": {
        "what": ("A hostile creature is on the map and close enough "
                 "to matter. It wants to kill your dwarves."),
        "matters": ("How many there are, how close they are, and "
                    "whether your military can handle them. A single "
                    "wild animal is a nuisance; a group is a fight."),
        "options": ("Watch the hostile and keep work away from it. "
                    "There is no military to muster yet."),
        "cost": ("Ignoring a hostile near the fort risks dwarf "
                 "deaths. Dwarves will keep working outside unless "
                 "you stop them."),
    },
    "invasion": {
        "what": ("An invading force (goblins, or worse) is besieging "
                 "the fort. They will try to break in and kill "
                 "everyone."),
        "matters": ("Their numbers and whether they have siege "
                    "engines or trolls. Your military strength and "
                    "whether the entrance can be sealed."),
        "options": ("Hold the game paused and keep dwarves inside. "
                    "There is no military to muster yet; when a "
                    "hostile closes in, the harness locks the "
                    "fort's doors and waits it out, then re-opens "
                    "them when the map is clear."),
        "cost": ("A siege left unanswered can destroy the fort. "
                 "Even a survived siege costs lives and months."),
    },
    "strange_mood": {
        "what": ("A dwarf has been taken by a strange mood. They "
                 "will claim a workshop and demand specific "
                 "materials to build an artifact."),
        "matters": ("Which materials they demand — the game tells "
                    "you when they claim the workshop. If the "
                    "materials are not available, the dwarf goes "
                    "insane (berserk, melancholy, or catatonic) and "
                    "usually dies."),
        "options": ("Provide the demanded materials (check the "
                    "workshop claim), or accept the loss. Do not "
                    "forbid the workshop they claimed."),
        "cost": ("An unfulfilled mood almost always kills the "
                 "dwarf, and a berserk dwarf can kill others."),
    },
    "fuel_out": {
        "what": ("A running chain has no fuel: charcoal + coke are "
                 "at zero while a smelt, forge, glass, or kiln job "
                 "is queued. Every such job needs 1 fuel."),
        "matters": ("Fuel is the bottleneck for the whole metal "
                    "chain — no smelt, no bars, no forge work. "
                    "Charcoal comes from the wood furnace (1 log "
                    "per bar); coke comes from smelting coal."),
        "options": ("Queue make_charcoal at the wood furnace "
                    "first (it is the proven job), then re-queue "
                    "the smelt. Never queue a fuel-needing job "
                    "with 0 fuel — it is a refusal, not a queue."),
        "cost": ("A smelt queued with 0 fuel sits unworked and "
                 "the metal chain stalls; the fort burns logs "
                 "elsewhere while the smelter idles."),
    },
    "ore_out": {
        "what": ("The smelter is standing but idle for ore: no ore "
                 "boulder is on hand for the next bar goal."),
        "matters": ("Which ore the next goal needs (galena for "
                    "lead, cassiterite for tin, and so on) and "
                    "where it is — ore comes from mining a vein, "
                    "and only about a third of vein tiles drop a "
                    "boulder (a quarter for plain stone)."),
        "options": ("Dig the vein (4x the boulders needed, for "
                    "the drop rate), or change the bar goal to an "
                    "ore already on hand. Do not queue a smelt "
                    "with no ore."),
        "cost": ("An idle smelter is a stalled metal chain; the "
                 "forge has nothing to work and the fort stays "
                 "on wooden and stone tools."),
    },
    "industry_blocked": {
        "what": ("A production chain whose workshop is standing "
                 "cannot run because an input is at zero."),
        "matters": ("Which input hit zero and whether it is "
                    "gatherable (wood, plants), minable (ore, "
                    "stone, gems), or made (ash, lye, charcoal). "
                    "The chain name and the missing input are in "
                    "the attention text."),
        "options": ("Supply the missing input (gather, mine, or "
                    "make it), or leave the chain idle and work "
                    "another one. Never re-queue a job the game "
                    "cancelled for materials — surface the game's "
                    "reason and fix the rule that produced it."),
        "cost": ("A blocked chain is idle capacity; the fort "
                 "keeps paying the workshop's upkeep in space "
                 "and labour for nothing."),
    },
    "soap_out": {
        "what": ("The soap chain cannot run: the ashery has no "
                 "ash (or no lye) to make soap with."),
        "matters": ("Soap serves the hospital and hygiene, not "
                    "survival this tick — it is P2, never P1. "
                    "Ash comes from the wood furnace (make_ash, "
                    "1 log per bar); lye comes from the ashery "
                    "(make_lye, 1 ash bar + 1 empty bucket). Lye "
                    "goes to soap before potash."),
        "options": ("Make ash, then lye, then soap — in that "
                    "order. Do not spend lye on potash while the "
                    "soap floor is uncovered."),
        "cost": ("No soap means no hospital cleaning and no "
                 "washed dwarves; it never kills the fort on its "
                 "own."),
    },
    "alloy_choice": {
        "what": ("The smelter, metal bars, and fuel are all on "
                 "hand, so an alloy can be made — but which alloy "
                 "is a choice owed to the model, not a default."),
        "matters": ("Which bars are on hand and what the fort "
                    "needs: bronze (tin + copper) for weapons, "
                    "brass for furniture, steel (iron + pig iron "
                    "+ flux + coal) for the best arms. Steel is "
                    "gated on flux stone and iron bars — without "
                    "both, it refuses and names the missing piece."),
        "options": ("Name the alloy reaction (e.g. "
                    "BRONZE_MAKING2 for bars, BRONZE_MAKING for "
                    "ore) and queue it. Do not queue an alloy "
                    "whose reagents are not on hand."),
        "cost": ("An unmade choice is an idle smelter; a wrong "
                 "choice spends scarce bars on an alloy the fort "
                 "does not need."),
    },
    "caravan": {
        "what": ("A trade caravan has arrived at the depot. They "
                 "brought goods to trade and will leave after a "
                 "season."),
        "matters": ("What you need (food, drink, metal, cloth) "
                    "versus what you can spare (crafts, stone "
                    "goods). The broker does the trading."),
        "options": ("Trade at the depot (the broker handles it), "
                    "or ignore them and let them leave. Do not let "
                    "the depot be inaccessible or the caravan "
                    "leaves unhappy."),
        "cost": ("Ignoring a caravan costs nothing but the trade — "
                 "no penalty, just a missed opportunity."),
    },
    "flood": {
        "what": ("Water is inside the fort where it should not "
                 "be — a flooded room, corridor, or workshop. It "
                 "came from somewhere: a breached aquifer, a pond "
                 "or brook that broke in, or a reservoir that "
                 "overflowed."),
        "matters": ("How deep it is (depth 4+ can drown a dwarf "
                    "standing in it), whether it is still rising, "
                    "and what it is covering — workshops and "
                    "stockpiles under water stop working. Magma in "
                    "the fort is always critical and is sealed off, "
                    "never drained."),
        "options": ("Drain it with drain_flood — it channels "
                    "the water to a safe outlet and verifies the "
                    "water drops. Closing the floodgate, walling "
                    "off the source, and moving dwarves out of the "
                    "water are decisions for you: no lever-link "
                    "route, wall-build action, or burrow route "
                    "exists yet."),
        "cost": ("Ignoring a flood drowns dwarves, floods "
                 "workshops and stockpiles, and spreads — water "
                 "that reaches the food and drink stores can end "
                 "the fort."),
    },
    "unit_death": {
        "what": ("A dwarf has died. The cause is in the death "
                 "line above."),
        "matters": ("WHY they died — thirst, hunger, a fight, a "
                 "fall. One death from thirst usually means the "
                 "drink supply is failing — unless the dwarf was "
                 "insane (melancholy, raving, berserk): an insane "
                 "dwarf will not drink however much is in stock, "
                 "so read the cause in the death line before "
                 "brewing. Fix the cause or more will follow."),
        "options": ("Read the death line's cause first: brew more "
                    "drink or cook more food for a supply death, "
                    "lay a slab for a dwarf who died insane, deal "
                    "with the threat for a fight — and check the "
                    "other dwarves' counters."),
        "cost": ("An unaddressed cause kills again. Deaths also "
                 "hurt the mood of every dwarf who knew them."),
    },
    "low_drink": {
        "what": ("Drink is running out. Dwarves drink alcohol, not "
                 "water — without drink they dehydrate and die in "
                 "days. Drink is brewed at a Still from a brewable "
                 "plant (one plant + one empty barrel makes 5 "
                 "drink)."),
        "matters": ("How many days of drink are left (the snapshot "
                    "says), and whether a Still exists. No Still "
                    "means no brewing at all, however many plants "
                    "are in stock."),
        "options": ("Build a Still first if there is none, then "
                    "queue brew jobs at it. If plants or empty "
                    "barrels are short, gather plants or make "
                    "barrels at the Carpenter's workshop first — "
                    "the Materials section names the shortage."),
        "cost": ("Ignoring low drink kills dwarves of thirst. "
                 "The fort's most common killer is running out "
                 "of drink, not monsters."),
    },
    "low_food": {
        "what": ("Food is running out. Food is cooked at a Kitchen "
                 "from raw ingredients — a meal needs 1 raw food "
                 "stack — or gathered and fished raw."),
        "matters": ("How many days of food are left, and whether "
                    "a Kitchen exists. Raw plants can be eaten "
                    "uncooked, but cooking stretches them further."),
        "options": ("Cook meals at the Kitchen (a manager order — "
                    "the fort needs an appointed manager; a direct "
                    "cook job produces nothing), gather plants, or "
                    "fish. If the kitchen is missing, build one — "
                    "it needs stone."),
        "cost": ("Ignoring low food starves dwarves. Hungry "
                 "dwarves work slowly, grow unhappy, and "
                 "eventually die."),
    },
    "distress": {
        "what": ("A citizen is past a distress line — starving, "
                 "thirsty, miserable, or wounded. Distress is the "
                 "fort's early warning: it precedes tantrums, "
                 "madness, and dwarf-on-dwarf killing."),
        "matters": ("Whether drink and food stocks are holding, "
                    "and how many citizens are affected. Chronic "
                    "stress from an earlier shortage outlives the "
                    "shortage itself."),
        "options": ("Fix the stocks first (brew, cook, gather). "
                    "There is no hospital zone yet; a wounded "
                    "dwarf gets no treatment beyond rest."),
        "cost": ("Ignoring distress risks a tantrum spiral: one "
                 "berserk dwarf can kill others, and each death "
                 "stresses the survivors further."),
    },
    "ghost": {
        "what": ("A ghost haunts the fort — a citizen who died "
                 "without a memorial. Ghosts follow the living, "
                 "frighten them, and never leave on their own."),
        "matters": ("Only a memorial slab laid to rest ends it. "
                    "The slab is made at a mason's workshop from "
                    "stone, engraved with the ghost's name, and "
                    "placed as a memorial."),
        "options": ("Build a mason's workshop if there is none "
                    "— the build needs 1 stone, so dig stone first "
                    "if there is none in stock — make a slab, "
                    "engrave it for the ghost, and place the "
                    "memorial. The ghost must be named — a blank "
                    "slab does not lay them to rest."),
        "cost": ("Ignoring a ghost keeps frightening dwarves and "
                 "adds stress to a fort that may already be on "
                 "the edge."),
    },
    "unburied_dead": {
        "what": ("Dead citizens' corpses are unburied. A citizen "
                 "neither buried nor memorialized may rise as a "
                 "ghost within three months of death."),
        "matters": ("Coffin supply against the dead awaiting "
                    "burial: loose, built, burial-enabled and "
                    "ordered coffins, and whether a living dwarf "
                    "holds the HAUL_BODY burial labor."),
        "options": ("The burial rule runs one step per tick: "
                    "make coffins/caskets at a mason/carpenter, "
                    "place a loose coffin, enable it for citizen "
                    "burial (set_coffin_burial), enable HAUL_BODY. "
                    "Memorial slabs remain the route for citizens "
                    "whose bodies are unrecoverable or already "
                    "risen as ghosts."),
        "cost": ("Ignoring unburied corpses adds ghosts that "
                 "frighten and can batter the living, plus "
                 "SawDeadBody unhappy thoughts and miasma."),
    },
    "no_well": {
        "what": "No well; drink low or wounded need water.",
        "matters": "Block/bucket/chain/mechanism stock; "
                   "verified site over water >=3/7.",
        "options": "Well rule makes parts, builds over "
                   "verified water; no site: channel to "
                   "water, water_source zone stopgap.",
        "cost": "Thirst deaths; wounded dehydrate.",
    },
    # R2-16 (justice): one briefing per attention kind. A case
    # with needs_trial is a decision owed to the PLAYER, never
    # the model — the briefings say so, and nothing here appoints,
    # convicts, interrogates, or sentences.
    "crime": {
        "what": ("A crime has been recorded in the fortress. "
                 "The case lists the accused, the victim, and "
                 "the witnesses. A case marked not yet "
                 "discovered/reported has no witnesses and "
                 "cannot be convicted until a witness reports "
                 "it — it is not awaiting a verdict yet."),
        "matters": ("Whether the case needs the player's "
                    "conviction (murder always does; mandate "
                    "violations usually do not), and whether a "
                    "sheriff or captain of the guard is appointed "
                    "to carry the sentence out. With no officer, "
                    "cases pile up and nothing is punished."),
        "options": ("Read the case (accused, victim, witnesses) "
                    "and decide the conviction yourself — the "
                    "harness never picks a convict. If no sheriff "
                    "is appointed, appoint one on the nobles "
                    "screen first, and build restraints before "
                    "you do: an unprepared fort turns every "
                    "sentence into a beating."),
        "cost": ("Ignoring a case costs nothing at once — there "
                 "is no statute of limitations, so the backlog "
                 "only grows, and the law works swiftly down the "
                 "list once an officer is appointed."),
    },
    "punishment_downgrade": {
        "what": ("A sentence is about to be downgraded to a "
                 "beating: imprisonment with no free restraint, "
                 "or hammering with no free chain."),
        "matters": ("The downgraded criminal is happy and the "
                    "injured party is unhappy — justice is not "
                    "seen to be done. Beatings can also kill: "
                    "punches to the head have a very high "
                    "fatality rate, and a metal helm on the "
                    "criminal helps them live."),
        "options": ("Build the missing piece before the sentence "
                    "lands: a chain (or rope) restraint for a "
                    "jail term, a free chain specifically for a "
                    "hammering — a cage cannot be used for "
                    "hammering. Nothing here executes the "
                    "punishment; the guard and hammerer do that."),
        "cost": ("Letting the downgrade happen turns a prison "
                 "term or hammering into a beating that may kill "
                 "the criminal and leaves the victim unsatisfied."),
    },
    "mandate_expiring": {
        "what": ("A noble's mandate is in its final stretch, "
                 "unfulfilled. On expiry the noble is unhappy "
                 "and one or more dwarves are sentenced for the "
                 "violation."),
        "matters": ("What is wanted, how much is still missing, "
                    "and how long is left — and what punishment "
                    "the mandate carries. An export ban "
                    "incriminates the HAULER who carried the "
                    "banned good to the depot, not the trader — "
                    "including goods traded before the ban, if "
                    "the caravan has not left."),
        "options": ("Fulfil a production mandate with a work "
                    "order for the goods, or buy back a banned "
                    "export before the caravan leaves. Never "
                    "trade a banned good out while the ban "
                    "stands."),
        "cost": ("An unfulfilled mandate sentences a dwarf — "
                 "often one with a relevant skill, sometimes at "
                 "random — and upsets the noble."),
    },
    "no_sheriff": {
        "what": ("Cases are open or a mandate is active, and no "
                 "sheriff or captain of the guard is appointed."),
        "matters": ("Without an officer there are no punishments "
                    "— but also no backlog clearing: cases pile "
                    "up, and the law works swiftly down the list "
                    "once one is appointed. A sheriff needs a "
                    "modest office, quarters, and dining room, "
                    "plus a chest, cabinet, weapon rack, and "
                    "armor stand."),
        "options": ("Appoint a sheriff on the nobles screen — a "
                    "dwarf with combat skill and steadiness — "
                    "but build restraints first: appointing one "
                    "activates punishments, and an unprepared "
                    "fort turns every sentence into a beating. "
                    "The harness recommends; a human confirms."),
        "cost": ("Appointing a sheriff into a fort with no jail "
                 "beats every convict. Not appointing one leaves "
                 "the backlog to grow."),
    },
    "jail_short": {
        "what": ("The fort has fewer designated jail cells "
                 "(Chain/Cage rooms) than the fortress guard "
                 "requests — about one tenth of the population."),
        "matters": ("A crime calling for imprisonment with no "
                    "free restraint is downgraded to a beating, "
                    "and a hammering with no free chain is "
                    "downgraded too. A chain lets the prisoner "
                    "move in a 3x3 cube to eat, drink, and sleep; "
                    "a caged prisoner must be fed and watered by "
                    "others or they die."),
        "options": ("Build restraints and designate_jail each "
                    "one before appointing a sheriff: a chain "
                    "from one metal bar at a metalsmith's forge, "
                    "a cage from one log at a carpenter's. An "
                    "whether sentencing honours designation is "
                    "unproven (R2-16). Place "
                    "a bed, table, and chair within one tile of "
                    "each chain."),
        "cost": ("A short jail turns prison sentences into "
                 "beatings, which can kill the criminal."),
    },
    # R2-19 (CLOTHING.md §14.4): one briefing kind for the
    # naked / barefoot / tattered / empty-cloth attention items.
    # Fires only on the event tick, never per tick.
    "clothing": {
        "what": ("A dwarf has no clothes, is barefoot, or is "
                 "wearing tattered clothing (X or XX wear). "
                 "Clothes are armor level 0 items made at a "
                 "clothier's shop from cloth, which is woven "
                 "at a loom from thread."),
        "matters": ("The unhappy thoughts stack: nudity, missing "
                    "upper or lower body, missing footwear, and "
                    "tattered clothing each add one, and stacked "
                    "unhappiness ends in a tantrum. Footwear "
                    "matters twice — bare feet step in "
                    "contaminants."),
        "options": ("Make the missing garments at the clothier's "
                    "shop (shoes first, then upper body, then "
                    "lower body). If there is no cloth, weave "
                    "thread at a loom; if there is no loom, build "
                    "one; if there is no thread, gather webs or "
                    "grow fiber. Trade for clothes at a caravan "
                    "if the chain cannot make them."),
        "cost": ("Ignoring it stacks unhappy thoughts until a "
                 "dwarf snaps. A tattered garment stays an "
                 "unhappy thought even while the dwarf is "
                 "covered."),
    },
    "last_living_citizen": {
        "what": ("Only one living citizen is left. Ghosts are not "
                 "citizens — the count is living dwarves only — "
                 "so this is the fort's true last dwarf, and the "
                 "fort falls when they die."),
        "matters": ("Whether the last dwarf is sane: an insane "
                    "dwarf will not eat or drink, so food and "
                    "drink cannot save them. The only levers are "
                    "memorial slabs for the haunting ghosts, or "
                    "new migrants."),
        "options": ("Lay the ghosts to rest with memorial slabs "
                    "(mason's workshop, stone, engraved with the "
                    "ghost's name, placed as a memorial). If no "
                    "slab route exists, say so plainly: the fort "
                    "is lost, and no gather, brew, or cook job "
                    "changes that."),
        "cost": ("Queueing food for a dwarf who will not eat "
                 "wastes the fort's last ticks. The fort ends by "
                 "extinction the moment the last dwarf dies."),
    },
}

# Cache of wiki references per event kind (the wiki is static).
_wiki_cache: dict[str, list[dict[str, str]]] = {}

# Wiki-unavailable verdicts per event kind: kind -> (monotonic
# expiry, message). A failure is NOT cached as an empty reference
# list (that read as "no relevant page" and stuck for the daemon's
# whole life even after the export appeared); it is surfaced on
# the briefing as wiki_unavailable and retried after the TTL, so
# installing the export heals briefings without a restart. The TTL
# also bounds respawning dfq.py on every attention build while the
# export is broken.
_wiki_unavailable: dict[str, tuple[float, str]] = {}
_WIKI_UNAVAILABLE_TTL = 300.0


def brief_for(kind: str) -> dict[str, Any] | None:
    """The briefing for an event kind, plus the top wiki pages for
    it (cached). Returns None when the kind has no briefing (the
    caller then attaches nothing — no guess). When the wiki export
    did not answer, the briefing carries ``wiki: []`` plus a
    ``wiki_unavailable`` verdict naming the missing piece — never
    a silent empty list."""
    base = BRIEFINGS.get(kind)
    if base is None:
        return None
    briefing = dict(base)
    briefing["kind"] = kind
    if kind in _wiki_cache:
        briefing["wiki"] = _wiki_cache[kind]
        return briefing
    cached_failure = _wiki_unavailable.get(kind)
    if cached_failure is not None \
            and time.monotonic() < cached_failure[0]:
        briefing["wiki"] = []
        briefing["wiki_unavailable"] = cached_failure[1]
        return briefing
    from . import wiki as wiki_mod
    try:
        results = wiki_mod.prefetch_for_event(kind)
    except wiki_mod.WikiUnavailableError as exc:
        message = str(exc)
        _wiki_unavailable[kind] = (
            time.monotonic() + _WIKI_UNAVAILABLE_TTL, message)
        briefing["wiki"] = []
        briefing["wiki_unavailable"] = message
        return briefing
    _wiki_unavailable.pop(kind, None)
    _wiki_cache[kind] = [
        {"slug": r.get("slug"), "title": r.get("title")}
        for r in results[:3]]
    briefing["wiki"] = _wiki_cache[kind]
    return briefing


def attach_offering(briefing: Any, offering: Any) -> Any:
    """Fold one kind's skill/lesson/synthesis offering into a
    briefing dict (bounded, validated; malformed pieces are
    dropped, never rendered). Returns the briefing unchanged
    when there is nothing honest to attach. The offering is
    an option with evidence -- the renderer words it so."""
    if not isinstance(briefing, dict) \
            or not isinstance(offering, dict):
        return briefing
    clean: dict[str, Any] = {"skills": [], "lessons": [],
                             "synthesis": []}
    for skill in (offering.get("skills") or [])[:2]:
        if not isinstance(skill, dict) \
                or not isinstance(skill.get("name"), str) \
                or not isinstance(skill.get("sequence"), list):
            continue
        steps = []
        for step in skill["sequence"][:5]:
            if isinstance(step, dict) and isinstance(
                    step.get("action"), str):
                steps.append({
                    "action": step["action"][:80],
                    "params": (step.get("params")
                               if isinstance(step.get("params"),
                                             dict) else {})})
        if not steps:
            continue
        verification = skill.get("verification") \
            if isinstance(skill.get("verification"),
                          dict) else {}
        evidence = skill.get("evidence") \
            if isinstance(skill.get("evidence"), dict) else {}
        clean["skills"].append({
            "name": skill["name"][:80], "sequence": steps,
            "metric": (verification.get("metric")
                       if isinstance(
                           verification.get("metric"), str)
                       else None),
            "successes": (skill.get("successes")
                          if isinstance(skill.get("successes"),
                                        int)
                          and not isinstance(
                              skill.get("successes"), bool)
                          else None),
            "before": evidence.get("before"),
            "after": evidence.get("after"),
            "fort": (evidence.get("fort")
                     if isinstance(evidence.get("fort"), str)
                     else None)})
    for lesson in (offering.get("lessons") or [])[:2]:
        if isinstance(lesson, dict) and isinstance(
                lesson.get("summary"), str) \
                and lesson["summary"].strip():
            clean["lessons"].append({
                "summary": lesson["summary"].strip()[:300],
                "count": (lesson.get("count")
                          if isinstance(lesson.get("count"), int)
                          and not isinstance(
                              lesson.get("count"), bool)
                          else None)})
    for line in (offering.get("synthesis") or [])[:2]:
        if isinstance(line, str) and line.strip():
            clean["synthesis"].append(line.strip()[:300])
    if not (clean["skills"] or clean["lessons"]
            or clean["synthesis"]):
        return briefing
    briefing = dict(briefing)
    briefing["offering"] = clean
    return briefing


def clear_wiki_cache() -> None:
    """Drop the cached wiki references (tests)."""
    _wiki_cache.clear()
    _wiki_unavailable.clear()
