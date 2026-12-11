"""Character references for the writer: SillyTavern character cards, reference entries built
from the game (lorebook + Character assets), and custom characters added in the panel.
Also builds SillyTavern cards for the main cast."""
from __future__ import annotations

import base64
import json
import re
import shutil
import struct
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from project_index import ProjectIndex
from prompt_builder import Lorebook

HERE = Path(__file__).resolve().parent
CUSTOM_FILE = HERE / "characters.json"
CARDS_DIR = HERE / "cards"

# Character assets that are generic NPCs or tied to MC's abuse backstory: no cards.
SKIP_ASSETS = {"Thug", "BMR Agent", "DEA Agent", "BloodMan_1", "MC_Father", "MC_Mother"}
# Lorebook people that are not individual characters.
SKIP_LORE = {"The Vanderburghs"}
# Existing SillyTavern cards that already cover a game character.
CARD_ALIASES = {"MC": ["Faye McLaughlin"]}


@dataclass
class CharRef:
    id: str                 # "card:<file>", "game:<asset or lore name>", "custom:<name>"
    name: str
    source: str             # card | game | custom
    description: str
    speaker: str = ""       # label before the colon in Yarn
    portrait: str = ""      # Character asset name for show_portrait ("" = no portrait)
    keys: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    minor: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


# ---- PNG card reading/writing --------------------------------------------------
def _png_chunks(data: bytes):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    i = 8
    while i < len(data):
        n, t = struct.unpack(">I4s", data[i:i + 8])
        yield t, data[i + 8:i + 8 + n], i
        i += 12 + n
        if t == b"IEND":
            break


def read_card(path: Path) -> dict | None:
    try:
        data = path.read_bytes()
        found = {}
        for t, d, _ in _png_chunks(data):
            if t == b"tEXt":
                k, _, v = d.partition(b"\x00")
                if k in (b"chara", b"ccv3"):
                    found[k] = v
        raw = found.get(b"ccv3") or found.get(b"chara")
        if not raw:
            return None
        card = json.loads(base64.b64decode(raw).decode("utf-8"))
        return card.get("data", card)
    except Exception:
        return None


def write_card(image: bytes, card: dict, dest: Path) -> None:
    """Writes a PNG character card (chara_card_v2 in a 'chara' tEXt chunk)."""
    payload = base64.b64encode(json.dumps(card, ensure_ascii=False).encode("utf-8"))
    chunk_data = b"chara\x00" + payload
    chunk = struct.pack(">I", len(chunk_data)) + b"tEXt" + chunk_data
    chunk += struct.pack(">I", zlib.crc32(b"tEXt" + chunk_data) & 0xFFFFFFFF)
    out, iend = bytearray(), None
    for t, d, pos in _png_chunks(image):
        if t == b"tEXt" and d.split(b"\x00", 1)[0] in (b"chara", b"ccv3"):
            continue
        if t == b"IEND":
            iend = pos
            break
    if iend is None:
        raise ValueError("PNG has no IEND chunk")
    # Rebuild: signature + all chunks except old card chunks, then ours, then IEND.
    out += image[:8]
    for t, d, pos in _png_chunks(image):
        if t == b"IEND":
            break
        if t == b"tEXt" and d.split(b"\x00", 1)[0] in (b"chara", b"ccv3"):
            continue
        out += image[pos:pos + 12 + len(d)]
    out += chunk + image[iend:]
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(bytes(out))


# ---- sources -----------------------------------------------------------------------
class CharacterLibrary:
    def __init__(self, index: ProjectIndex, lore: Lorebook, st_characters: Path | None):
        self.ix = index
        self.lore = lore
        self.st_characters = st_characters

    def _lore_people(self) -> dict[str, object]:
        out = {}
        for e in self.lore.entries:
            if e.title.startswith("Person:"):
                name = re.sub(r"\s*\(.*\)", "", e.title.split(":", 1)[1]).strip()
                out[name] = e
        return out

    def game_refs(self) -> list[CharRef]:
        """Every named game character: Character assets plus lorebook people."""
        people = self._lore_people()
        refs, used = [], set()
        for c in self.ix.characters:
            if c.asset_name in SKIP_ASSETS:
                continue
            entry = None
            for name, e in people.items():
                keys = {k.lower() for k in e.keys}
                if name.lower() == c.character_name.lower() or c.asset_name.lower() in keys \
                        or c.character_name.lower() in keys or name.split(" ")[0].lower() == c.asset_name.lower():
                    entry = e
                    used.add(name)
                    break
            keys = list(entry.keys) if entry else []
            desc = entry.content.strip() if entry else ""
            asset_desc = self._asset_description(c)
            if asset_desc and asset_desc not in desc:
                desc = (desc + "\n\nIn the game: " + asset_desc).strip()
            minor = c.age.isdigit() and int(c.age) < 18
            label = self.ix.speaker_for(c, keys)
            full = c.character_name or c.asset_name
            lore_name = next((n for n, e2 in people.items() if e2 is entry), "") if entry else ""
            if lore_name.lower().startswith(full.lower()) and len(lore_name) > len(full) and "(" not in lore_name:
                full = lore_name          # Lydia -> Lydia Juniper, Sam -> Sam Reece
            refs.append(CharRef(
                id=f"game:{c.asset_name}", name=full, source="game",
                description=desc or f"{c.character_name}: a character in Divinity Syndrome.",
                speaker=label, portrait=c.asset_name,
                keys=sorted({c.asset_name, c.character_name, full, c.character_name.split(" ")[0], label, *keys}),
                tags=[t for t in [self._faction(c)] if t], minor=minor))
        for name, e in people.items():
            if name in used or name in SKIP_LORE:
                continue
            used_label = [k for k in e.keys if self.ix.speakers.get(k)]
            plain = re.sub(r"^The ", "", name)
            words = plain.split()
            label = used_label[0] if used_label else (words[0] if words[0] in e.keys else plain)
            refs.append(CharRef(id=f"game:{name}", name=name, source="game", description=e.content.strip(),
                                speaker=label, portrait="", keys=sorted(set(e.keys) | {name})))
        return refs

    def _asset_description(self, c) -> str:
        try:
            text = (self.ix.assets / c.path).read_text(encoding="utf-8-sig")
        except OSError:
            return ""
        m = re.search(r"^  characterDescription: (.*?)(?=^  \w+:)", text, re.M | re.S)
        if not m:
            return ""
        d = m.group(1).strip().strip("'\"")
        return re.sub(r"\s*\n\s*", " ", d).replace("\\n", " ").strip()

    def _faction(self, c) -> str:
        try:
            text = (self.ix.assets / c.path).read_text(encoding="utf-8-sig")
        except OSError:
            return ""
        m = re.search(r"^  affiliation: (.*)$", text, re.M)
        v = m.group(1).strip() if m else ""
        return "" if v in ("", "None") else v

    def card_refs(self) -> list[CharRef]:
        refs = []
        if not self.st_characters or not self.st_characters.exists():
            return refs
        for f in sorted(self.st_characters.glob("*.png")):
            d = read_card(f)
            if not d or not d.get("name"):
                continue
            desc = "\n".join(x for x in [d.get("description", ""), d.get("personality", "")] if x).strip()
            refs.append(CharRef(id=f"card:{f.name}", name=d["name"], source="card", description=desc,
                                speaker="", portrait="", keys=[d["name"], d["name"].split(" ")[0]],
                                tags=list(d.get("tags") or [])))
        return refs

    @staticmethod
    def custom_refs() -> list[CharRef]:
        if not CUSTOM_FILE.exists():
            return []
        out = []
        for c in json.loads(CUSTOM_FILE.read_text(encoding="utf-8")):
            out.append(CharRef(id=f"custom:{c['name']}", name=c["name"], source="custom",
                               description=c.get("description", ""), speaker=c.get("speaker") or c["name"].split(" ")[0],
                               portrait=c.get("portrait", ""), keys=[c["name"], c["name"].split(" ")[0],
                                                                    c.get("speaker") or ""]))
        return out

    @staticmethod
    def save_custom(items: list[dict]) -> None:
        clean = []
        for c in items:
            name = str(c.get("name", "")).strip()
            if not name:
                continue
            clean.append({"name": name, "speaker": str(c.get("speaker", "")).strip(),
                          "portrait": str(c.get("portrait", "")).strip(),
                          "description": str(c.get("description", "")).strip()})
        CUSTOM_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")

    def all(self) -> list[CharRef]:
        game = self.game_refs()
        cards = self.card_refs()
        # A card that covers a game character inherits its speaker label and portrait.
        for card in cards:
            for g in game:
                aliases = CARD_ALIASES.get(g.portrait, []) + [g.name]
                if card.name.lower() in (a.lower() for a in aliases):
                    card.speaker, card.portrait = g.speaker, g.portrait
                    card.keys = sorted(set(card.keys) | set(g.keys))
                    card.minor = g.minor
        # Show a person once: their card when they have one, otherwise the game entry.
        carded = {c.portrait for c in cards if c.portrait} | {c.name.lower() for c in cards}
        game = [g for g in game if not ((g.portrait and g.portrait in carded) or g.name.lower() in carded)]
        return game + cards + self.custom_refs()

    @staticmethod
    def suggest(refs: list[CharRef], text: str) -> list[str]:
        """Ids of characters named in the text (prefers cards over game entries for the same person)."""
        norm = re.sub(r"['’]", "", text)
        hits, covered = [], set()
        order = sorted(refs, key=lambda r: {"custom": 0, "card": 1, "game": 2}[r.source])
        for r in order:
            for k in r.keys:
                k2 = re.sub(r"['’]", "", k or "").strip()
                if len(k2) < 2:
                    continue
                flags = 0 if len(k2) <= 3 else re.I
                if re.search(rf"(?<!\w){re.escape(k2)}(?!\w)", norm, flags):
                    person = r.portrait or r.name.lower()
                    if r.source == "card" and not r.portrait and "Divinity Syndrome" not in r.tags:
                        break  # another fandom's card that happens to share a name
                    if person not in covered:
                        hits.append(r.id)
                        covered.add(person)
                    break
        return hits


# ---- building SillyTavern cards for the main cast ----------------------------------------
def build_cards(index: ProjectIndex, lore: Lorebook, st_characters: Path | None, default_avatar: Path) -> list[dict]:
    """Writes cards/<Name>.png for the main cast. Minors and existing cards are skipped."""
    lib = CharacterLibrary(index, lore, st_characters)
    existing = {r.name.lower() for r in lib.card_refs()}
    report = []
    for r in lib.game_refs():
        aliases = [r.name] + CARD_ALIASES.get(r.portrait, [])
        if r.minor:
            report.append({"name": r.name, "status": "skipped (minor in the game's data; reference entry only)"})
            continue
        if any(a.lower() in existing for a in aliases):
            report.append({"name": r.name, "status": "skipped (a SillyTavern card already exists)"})
            continue
        image = None
        c = index.find_character(r.portrait) if r.portrait else None
        if c:
            p = index.path_for_guid(c.portrait_guid_for("Normal"))
            if p and p.suffix.lower() == ".png":
                image = p.read_bytes()
        if image is None:
            image = default_avatar.read_bytes()
        voice = re.search(r"Voice:\s*(.*)$", r.description, re.S)
        card = {
            "spec": "chara_card_v2", "spec_version": "2.0",
            "data": {
                "name": r.name,
                "description": r.description + (f"\n\nAge: {c.age}." if c and c.age.isdigit() else ""),
                "personality": voice.group(1).strip() if voice else "",
                "scenario": "Divinity Syndrome: an alternate-history United States in 2028, centred on Lancaster, "
                            "New Hampshire, where hidden Manifesters fight in the Interstitium.",
                "first_mes": f"*{r.speaker or r.name.split(' ')[0]} is here, in the middle of their own business.*",
                "mes_example": "",
                "creator_notes": "Made by Yarn Writer from the Divinity Syndrome lorebook and the game's Character "
                                 "asset. The greeting is a placeholder; edit freely.",
                "system_prompt": "", "post_history_instructions": "", "alternate_greetings": [],
                "tags": ["Divinity Syndrome", "Original"] + r.tags,
                "creator": "Yarn Writer", "character_version": "1.0",
                "extensions": {"world": "Divinity Syndrome", "talkativeness": "0.5", "fav": False},
            },
        }
        safe = re.sub(r'[<>:"/\\|?*]', "", r.name).strip()
        write_card(image, card, CARDS_DIR / f"{safe}.png")
        report.append({"name": r.name, "status": "built", "file": str(CARDS_DIR / f"{safe}.png")})
    return report


def install_cards(st_characters: Path) -> list[dict]:
    """Copies cards/*.png into SillyTavern's characters folder; never overwrites an existing file."""
    out = []
    st_characters.mkdir(parents=True, exist_ok=True)
    for f in sorted(CARDS_DIR.glob("*.png")):
        dest = st_characters / f.name
        if dest.exists():
            out.append({"name": f.stem, "status": "exists, left alone"})
            continue
        shutil.copy2(f, dest)
        out.append({"name": f.stem, "status": "installed"})
    return out
