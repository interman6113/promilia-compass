"""Offline, read-only companion guide. It never touches route or player data."""
from __future__ import annotations

import base64
import binascii
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
import html
import json
from pathlib import Path
import re

from atlas import ASSETS

FILE = ASSETS / "local-guide.json"
SITE = "https://azurpromiliawiki.net/zh-tw/"
GROUPS = {"innate":"先天", "normal":"一般", "flash":"彩色", "neg":"負面"}
TYPES = {"stat":"數值型", "trig":"觸發型"}
QUALITIES = ("普通", "優良", "卓越")
VARIANTS = ("星彩", "異色")
SKILLS = {"fixed":"固定技能", "s1":"技能", "s2":"技能", "s3":"技能", "combo":"合擊技能"}
ZONES = {"xysg":"新芽山谷", "fls":"弗利斯城邦"}


@dataclass(frozen=True)
class Slot:
    position: int
    name: str
    grade: str


@dataclass(frozen=True)
class Feeding:
    name: str = ""
    variant: str = ""
    slots: tuple[Slot, ...] = ()
    # Relative to the captured client. A position change does not change the selection.
    anchor: tuple[float,float,float] | None = field(default=None,compare=False,repr=False)


def plain(text):
    # Only static game text is displayed. Don't pass wiki markup into Qt.
    text = re.sub(r"<br\s*/?>", "\n", str(text or ""), flags=re.I)
    text = re.sub(r"\[\[([^]|]+)(?:\|([^]]+))?\]\]",lambda m:m[2] or m[1],text)
    return html.unescape(re.sub(r"<[^>]*>", "", text)).strip()


def skill_text(skill, level):
    if level == 1 and skill.get("t1"):
        return plain(skill["t1"])
    values = skill.get("lv") or [[]]
    row = values[max(0, min(level, len(values)) - 1)]
    def replace(match):
        i = int(match.group(1))
        return str(row[i]) if i < len(row) and row[i] is not None else "—"
    return re.sub(r"\{(\d+)\}", replace, plain(skill.get("tpl")))


def code(pet):
    return (str(pet["no"]) + str(pet.get("nx",""))) if pet.get("no") else ""


def effects(factor):
    values = factor["fx"]
    if len(values)==3:
        return tuple(zip(QUALITIES, values))
    return (("僅卓越" if factor.get("top") else "單一效果", values[0]),)


def fold(value):
    return "".join(str(value).casefold().split()).replace("・","").replace("·","")


def search_pet(pet, query):
    q = fold(query)
    for prefix in VARIANTS:
        if q.startswith(prefix):
            q = q[len(prefix):]
            break
    return not q or any(q in fold(s) for s in (
        pet["n"],pet.get("k",""),pet["id"],"#"+code(pet),"No."+code(pet),
        pet.get("race",""),pet.get("tag",""),*pet.get("work",())
    ))


def search_factor(factor, query):
    q = fold(query)
    return not q or any(q in fold(s) for s in (
        factor["n"],factor.get("k",""),GROUPS[factor["g"]],TYPES.get(factor.get("t"),""),
        factor.get("fruit",""),*(factor.get("pet") or ()),*factor["fx"]
    ) if s)


class Guide:
    def __init__(self, data):
        if data.get("format") != 1:
            raise ValueError("Unknown guide format")
        self.pets = {}
        self.by_name = defaultdict(list)
        self.factors = {}
        self.souls = data["souls"]
        self.faces = data.get("faces",{})
        self.glyphs = data.get("glyphs",{})
        if not 0 < len(data["kibo"]) <= 1500 or not 0 < len(data["factors"]) <= 1000:
            raise ValueError("Incomplete guide")
        for pet in sorted(data["kibo"], key=lambda k:(k.get("no") or 10000,k.get("nx") or "",k["id"])):
            key = pet["id"]
            if (not re.fullmatch(r"[0-9]{4,10}", key) or key in self.pets
                    or not 1 <= len(pet["n"]) <= 30):
                raise ValueError("Invalid Kibo")
            self.pets[key] = pet
            self.by_name[pet["n"]].append(key)
        for item in data["factors"]:
            if (item["g"] not in GROUPS or not 1 <= len(item["n"]) <= 24 or item["n"] in self.factors
                    or len(item["fx"]) not in (1,3) or not all(isinstance(v,str) for v in item["fx"])):
                raise ValueError("Invalid factor")
            self.factors[item["n"]] = item

    def family(self, pet):
        name = pet.get("seriesK")
        group = [v for v in self.pets.values() if v.get("seriesK")==name] if name else [pet]
        def depth(p):
            seen=set()
            while p.get("fromK") and p["id"] not in seen:
                seen.add(p["id"])
                nxt=next((v for v in group if v.get("k")==p["fromK"] and v is not p),None)
                if not nxt:
                    break
                p=nxt
            return len(seen)
        return sorted(group,key=depth,reverse=True)

    def face(self, key):
        try:
            value = self.faces.get(key, "")
            if len(value)<150000:
                return base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error, TypeError):
            pass
        return b""


@lru_cache(maxsize=1)
def guide(path: Path = FILE):
    try:
        if path.stat().st_size <= 24*1024*1024:
            return Guide(json.loads(path.read_bytes()))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
        pass
    return None
