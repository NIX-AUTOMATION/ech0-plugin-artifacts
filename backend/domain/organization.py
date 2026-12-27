"""The owner's own order of the artifacts, as data: pinned names and groups ({"id", "name", "members"}). Pure: no I/O.

An artifact is pinned or not, and in one group at most. Every change is told which artifacts exist now, and a name
that is not among them is left out (`pruned`), so nothing stays behind for an artifact that is gone.
"""

from __future__ import annotations

import re
import unicodedata

VERSION = 1
MAX_GROUPS = 100
MAX_GROUP_NAME = 60
MAX_PINNED = 500
GROUP_ID = re.compile(r"g[0-9a-f]{12}")


class Unreadable(ValueError):
    """The organization the owner keeps cannot be read: nothing is written over it."""


def empty() -> dict:
    return {"version": VERSION, "pinned": [], "groups": []}


def group_name(raw: object) -> str:
    """A group's name as kept: text, spaces collapsed, 1 to MAX_GROUP_NAME characters, no control or format
    characters (no hidden marks). ValueError says what is wrong, in the owner's words."""
    if not isinstance(raw, str):
        raise ValueError("el nombre del grupo tiene que ser texto")
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in raw if c not in " \t\n"):
        raise ValueError("el nombre del grupo tiene caracteres que no se ven")
    name = " ".join(raw.split())
    if not name:
        raise ValueError("ponle un nombre al grupo")
    if len(name) > MAX_GROUP_NAME:
        raise ValueError(f"el nombre del grupo puede tener hasta {MAX_GROUP_NAME} caracteres")
    return name


def well_formed(data: object) -> dict | None:
    """The registry if it is a version 1 one, else None."""
    if not isinstance(data, dict) or data.get("version") != VERSION:
        return None
    pinned, groups = data.get("pinned"), data.get("groups")
    if not isinstance(pinned, list) or not all(isinstance(n, str) for n in pinned):
        return None
    if not isinstance(groups, list):
        return None
    for g in groups:
        if not (isinstance(g, dict) and isinstance(g.get("id"), str) and GROUP_ID.fullmatch(g["id"])
                and isinstance(g.get("name"), str) and isinstance(g.get("members"), list)
                and all(isinstance(m, str) for m in g["members"])):
            return None
    return {"version": VERSION, "pinned": list(pinned),
            "groups": [{"id": g["id"], "name": g["name"], "members": list(g["members"])} for g in groups]}


def pruned(data: dict, existing: set[str]) -> dict:
    """Only the artifacts that exist, each once: pinned once, in one group at most (the first)."""
    seen_pin: set[str] = set()
    pinned = [n for n in data["pinned"] if n in existing and not (n in seen_pin or seen_pin.add(n))]
    placed: set[str] = set()
    groups = []
    for g in data["groups"]:
        members = [m for m in g["members"] if m in existing and not (m in placed or placed.add(m))]
        groups.append({"id": g["id"], "name": g["name"], "members": members})
    return {"version": VERSION, "pinned": pinned, "groups": groups}


def _group(data: dict, group_id: object) -> dict:
    found = next((g for g in data["groups"] if g["id"] == group_id), None)
    if found is None:
        raise LookupError("no existe ese grupo")
    return found


def _taken(data: dict, name: str, but: str = "") -> None:
    if any(g["name"].casefold() == name.casefold() and g["id"] != but for g in data["groups"]):
        raise ValueError("ya hay un grupo con ese nombre")


def pin(data: dict, name: str, on: bool) -> None:
    if on and name not in data["pinned"]:
        if len(data["pinned"]) >= MAX_PINNED:
            raise ValueError(f"puedes fijar hasta {MAX_PINNED} artifacts")
        data["pinned"].insert(0, name)
    elif not on and name in data["pinned"]:
        data["pinned"].remove(name)


def set_group(data: dict, name: str, group_id: str | None) -> None:
    target = _group(data, group_id) if group_id is not None else None
    for g in data["groups"]:
        if name in g["members"]:
            g["members"].remove(name)
    if target is not None:
        target["members"].insert(0, name)


def create_group(data: dict, raw_name: object, group_id: str) -> dict:
    """A new group with the id the caller drew (GROUP_ID's form)."""
    name = group_name(raw_name)
    _taken(data, name)
    if len(data["groups"]) >= MAX_GROUPS:
        raise ValueError(f"puedes tener hasta {MAX_GROUPS} grupos")
    if not GROUP_ID.fullmatch(group_id) or any(g["id"] == group_id for g in data["groups"]):
        raise ValueError("no pude crear el grupo; inténtalo otra vez")
    group = {"id": group_id, "name": name, "members": []}
    data["groups"].append(group)
    return {"id": group["id"], "name": name}


def rename_group(data: dict, group_id: object, raw_name: object) -> dict:
    name = group_name(raw_name)
    group = _group(data, group_id)
    _taken(data, name, but=group["id"])
    group["name"] = name
    return {"id": group["id"], "name": name}


def delete_group(data: dict, group_id: object) -> None:
    """The group goes; its artifacts stay, with no group."""
    data["groups"].remove(_group(data, group_id))


def forget(data: dict, name: str) -> bool:
    """A deleted artifact's pin and place in a group go. True when something changed."""
    if name not in data["pinned"] and not any(name in g["members"] for g in data["groups"]):
        return False
    data["pinned"] = [n for n in data["pinned"] if n != name]
    for g in data["groups"]:
        g["members"] = [m for m in g["members"] if m != name]
    return True


def decorate(rows: list[dict], snapshot: dict) -> list[dict]:
    """artifacts.list's rows with `pinned` and `group` (the group's id, or None)."""
    pinned = set(snapshot["pinned"])
    where = {m: g["id"] for g in snapshot["groups"] for m in g["members"]}
    for row in rows:
        row["pinned"] = row["name"] in pinned
        row["group"] = where.get(row["name"])
    return rows


def listing(snapshot: dict) -> list[dict]:
    """Each group as artifacts.groups.list answers it: {id, name, count, members}, in the order they were made; the
    members newest first (the last one moved in leads, so a screen can show it)."""
    return [{"id": g["id"], "name": g["name"], "count": len(g["members"]), "members": list(g["members"])}
            for g in snapshot["groups"]]
