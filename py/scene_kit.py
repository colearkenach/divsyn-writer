"""What the scene editor's autocomplete and Insert button offer (Dec 2026): the game's own commands and functions (from
VNSystemManager.cs, by way of project_index), what each argument can be, and the characters, emotions, backgrounds,
music, flags... to pick from. The page's side is web/yarn_tools.js, which the B&S Writer shares.
"""
from __future__ import annotations

import re

# C# parameter name -> (what the page calls it, what kind of value it is)
PARAMS = {
    "slotId": ("slot", "slot"), "characterName": ("character", "character"), "emotionName": ("emotion", "emotion"),
    "position": ("position", "position"), "portraitTag": ("outfit tag", "tag"), "layout": ("layout", "layout"),
    "backgroundResourcePath": ("background", "background"), "resourcePath": ("picture", "background"),
    "scenarioId": ("battle", "battle"), "flagId": ("flag", "flag"), "choiceId": ("choice", "choice_key"), "option": ("option", "option"),
    "counterId": ("counter", "counter"), "noteId": ("note", "note"), "tutorialId": ("tutorial", "tutorial"),
    "nodeId": ("place", "place"), "allegiance": ("allegiance", "allegiance"),
}
STAGE, BACK, SOUND, STORY, PEOPLE = "Stage", "Background and effects", "Sound", "Story", "Characters"
HELP = {
    "show_portrait": (STAGE, "Puts a character on the stage."),
    "set_portrait_emotion": (STAGE, "Changes the expression of whoever is in a slot."),
    "hide_portrait": (STAGE, "Takes a slot's character off the stage (all: everyone)."),
    "move_portrait": (STAGE, "Moves a slot's character to another place."),
    "set_portrait_tag": (STAGE, "Changes a slot's outfit; empty goes back to the usual one."),
    "clear_portraits": (STAGE, "Empties the stage."),
    "focus_portrait": (STAGE, "Dims everyone but this slot; with nothing given, everyone is lit again."),
    "arrange_portraits": (STAGE, "Spreads out everyone on the stage."),
    "flip_portrait": (STAGE, "Mirrors a slot's picture."),
    "bring_portrait_front": (STAGE, "Puts a slot's picture in front of the others."),
    "shake_portrait": (STAGE, "Shakes a slot's picture."),
    "tint_portrait": (STAGE, "Colours a slot's picture (0 to 1 each)."),
    "reset_portrait_style": (STAGE, "Undoes a slot's tint, flip and dimming."),
    "set_portrait_defaults": (STAGE, "The size, height and dimming every portrait starts with."),
    "set_scene": (BACK, "A new place: changes the background and empties the stage."),
    "set_background": (BACK, "Changes the background or shows a CG; the characters stay."),
    "crossfade_background": (BACK, "Fades from one background to another."),
    "clear_background": (BACK, "Takes the background away."),
    "tint_background": (BACK, "Colours the background (0 to 1 each)."),
    "shake_stage": (BACK, "Shakes the whole picture."),
    "flash_stage": (BACK, "A white flash."),
    "fade_out": (BACK, "Fades the screen to black."), "fade_in": (BACK, "Fades the screen back in."),
    "fade_stage_out": (BACK, "Fades out the picture but not the text box."), "fade_stage_in": (BACK, "Fades the picture back in."),
    "reset_stage": (BACK, "Back to an empty stage without effects."),
    "play_bgm": (SOUND, "Plays music."), "stop_bgm": (SOUND, "Stops the music."), "pause_bgm": (SOUND, "Pauses the music."),
    "resume_bgm": (SOUND, "Goes on with paused music."), "set_bgm_volume": (SOUND, "Changes the music's volume."),
    "play_sfx": (SOUND, "Plays a sound."), "stop_sfx": (SOUND, "Stops the sounds."),
    "set_flag": (STORY, "Remembers that something happened, for later scenes to ask about."),
    "clear_flag": (STORY, "Forgets a flag."), "set_choice": (STORY, "Remembers which option was taken."),
    "clear_choice": (STORY, "Forgets a choice."), "add_counter": (STORY, "Raises or lowers a counter."),
    "set_counter": (STORY, "Sets a counter to a value."), "start_battle": (STORY, "Starts a battle."),
    "return_to_world_map": (STORY, "Goes to the world map."), "unlock_world_map_location": (STORY, "Opens a place on the world map."),
    "unlock_note": (STORY, "Unlocks a note in the notebook."), "show_tutorial": (STORY, "Shows a tutorial."),
    "change_affinity": (PEOPLE, "How much a character likes MC."), "change_alignment": (PEOPLE, "A character's alignment."),
    "grant_exp": (PEOPLE, "Gives a character experience."), "set_recruited": (PEOPLE, "Whether a character has been recruited."),
    "set_party_member": (PEOPLE, "Whether a character is in the party."), "set_incapacitated": (PEOPLE, "Whether a character is out of action."),
    "set_alive": (PEOPLE, "Whether a character is alive."), "set_allegiance": (PEOPLE, "Whose side a character is on."),
    "reset_allegiance": (PEOPLE, "Back to the side a character started on."),
}
YARN = [
    {"name": "wait", "group": BACK, "help": "A pause, in seconds.", "args": [{"name": "seconds", "kind": "number", "optional": False, "default": "1"}]},
    {"name": "jump", "group": "Scene", "help": "Goes on in another scene.", "args": [{"name": "scene", "kind": "node", "optional": False}]},
    {"name": "stop", "group": "Scene", "help": "Ends the scene here.", "args": []},
]
FUNCTIONS = {
    "affinity": ("How much a character likes MC.", ["character"]), "alignment": ("A character's alignment.", ["character"]),
    "encroachment": ("A character's encroachment.", ["character"]), "level": ("A character's level.", ["character"]),
    "experience": ("A character's experience.", ["character"]), "alive": ("A character is alive.", ["character"]),
    "recruited": ("A character has been recruited.", ["character"]), "in_party": ("A character is in the party.", ["character"]),
    "incapacitated": ("A character is out of action.", ["character"]), "allegiance": ("Whose side a character is on.", ["character"]),
    "flag": ("A flag is set.", ["flag"]), "choice": ("Which option was taken.", ["choice_key"]),
    "choice_is": ("This option was taken.", ["choice_key", "option"]), "counter": ("A counter's value.", ["counter"]),
    "note_unlocked": ("A note has been unlocked.", ["note"]), "condition": ("A condition from the project holds.", ["condition"]),
    "battle_result": ("How the last battle ended.", []),
}
_TYPES = {"float": "number", "int": "int", "bool": "bool"}
_CMD = re.compile(r"<<\s*(\w+)\s+([^>]*?)\s*>>")
_ARG = re.compile(r'"[^"]*"|\S+')
_CALL = re.compile(r'\b(flag|choice|choice_is|counter)\s*\(\s*"([^"]+)"(?:\s*,\s*"([^"]+)")?')


def _words(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).lower()


def commands(ix) -> list[dict]:
    out = []
    for c in ix.commands.values():
        group, text = HELP.get(c.name, ("Other", ""))
        args = []
        for p in c.params:
            label, kind = PARAMS.get(p.name, (_words(p.name), ""))
            if p.name == "resourcePath" and c.name in ("play_bgm", "play_sfx"):
                label, kind = ("music", "music") if c.name == "play_bgm" else ("sound", "sfx")
            a = {"name": label, "kind": kind or _TYPES.get(p.type, "any"), "optional": p.optional}
            fill = getattr(p, "default", "")
            if fill:
                a["fill"] = fill                 # what the game uses when it is left out, for when a later one is given
            args.append(a)
        out.append({"name": c.name, "group": group, "help": text, "args": args})
    order = {n: i for i, n in enumerate(HELP)}
    out.sort(key=lambda c: order.get(c["name"], 999))
    groups = [STAGE, STORY, PEOPLE, BACK, SOUND, "Scene", "Other"]
    out = out + [y for y in YARN if y["name"] not in ix.commands]
    return sorted(out, key=lambda c: groups.index(c["group"]))


def functions(ix) -> list[dict]:
    out = []
    for f in ix.functions.values():
        text, kinds = FUNCTIONS.get(f.name, ("", ["any"] * len(f.param_types)))
        names = {"choice_key": "choice"}
        out.append({"name": f.name, "help": text, "returns": {"bool": "bool", "string": "text"}.get(f.return_type, "number"),
                    "args": [{"name": names.get(k, k), "kind": k, "optional": False} for k in kinds[:len(f.param_types)]]})
    order = {n: i for i, n in enumerate(["flag", "choice_is", "choice", "counter", "affinity"])}
    return sorted(out, key=lambda f: order.get(f["name"], 9))


def kit(ws) -> dict:
    ix = ws.index
    used: dict[str, dict[str, int]] = {k: {} for k in ("slot", "flag", "choice_key", "counter", "option")}
    options: dict[str, set] = {}
    kinds = {c["name"]: [a["kind"] for a in c["args"]] for c in commands(ix)}
    texts = []
    for f in list(ix.yarn_files) + sorted(ws.drafts_dir.rglob("*.yarn")):
        if ".history" in f.parts:
            continue
        try:
            texts.append(f.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            continue

    def count(kind: str, value: str):
        if kind == "slot":
            value = value.lower()
        if kind in used and value:
            used[kind][value] = used[kind].get(value, 0) + 1
    for text in texts:
        for name, rest in _CMD.findall(text):
            args = [a.strip('"') for a in _ARG.findall(rest)]
            for kind, value in zip(kinds.get(name, []), args):
                count(kind, value)
            if name == "set_choice" and len(args) > 1:
                options.setdefault(args[0], set()).add(args[1])
        for fn, key, option in _CALL.findall(text):
            count({"flag": "flag", "counter": "counter"}.get(fn, "choice_key"), key)
            if fn == "choice_is" and option:
                options.setdefault(key, set()).add(option)
    # The progression registry's kinds: 0 flags, 1 choices, 2 counters (-1: an earlier name)
    registry = {"flag": 0, "choice_key": 1, "counter": 2}
    keys = {k: sorted(set(used[k]) | {n for n, t in ix.progress_keys.items() if t == registry[k]}) for k in registry}
    # Who the scenes call someone: "Gwen" for Gwendolyn (from the scenes, lorebooks and cards)
    aliases: dict[str, set] = {}
    try:
        for r in ws.characters.all():
            if r.portrait and r.speaker:
                aliases.setdefault(r.portrait.lower(), set()).add(r.speaker)
    except Exception:                                                              # noqa: BLE001  (cards are extra)
        pass
    # Without cards (the hosted page): a label in the scenes that starts exactly one character's first name
    first = {c.asset_name: (c.character_name or c.asset_name).split(" ")[0].lower() for c in ix.characters}
    taken = {n.lower() for c in ix.characters for n in c.names()} | set(first.values())
    for s in ix.speakers:
        if len(s) > 2 and s.lower() not in taken:
            hits = [a for a, f in first.items() if f.startswith(s.lower())]
            if len(hits) == 1:
                aliases.setdefault(hits[0].lower(), set()).add(s)
    people = []
    for c in ix.characters:
        names = sorted(aliases.get(c.asset_name.lower(), set()))
        people.append({"id": c.asset_name, "name": c.character_name or c.asset_name, "speaker": names[0] if names else ix.speaker_for(c),
                       "aliases": names, "art": c.has_default_portrait or bool(c.emotions_with_art), "emotions": sorted(c.emotions_with_art),
                       "tags": {t: sorted(e) for t, e in c.tags.items()}})
    return {
        "commands": commands(ix), "functions": functions(ix), "characters": people,
        "speakers": [[s, n] for s, n in ix.speakers.most_common()],
        "slots": sorted(used["slot"], key=lambda s: -used["slot"][s]), "emotions": ix.emotions,
        "positions": sorted(ix.positions), "layouts": sorted(x for x in ix.layouts if x), "allegiances": ["player", "ally", "enemy", "neutral"],
        "backgrounds": ix.backgrounds() + ix.cgs(include_adult=True), "music": ix.music(), "sfx": ix.sfx(),
        "flags": keys["flag"], "choices": keys["choice_key"], "counters": keys["counter"], "options": {k: sorted(v) for k, v in options.items()},
        "battles": sorted(ix.battle_ids), "notes": sorted(ix.note_ids), "places": sorted(ix.map_nodes), "tutorials": sorted(ix.tutorial_ids),
        "conditions": sorted(ix.conditions), "nodes": sorted(ix.node_titles),
    }
