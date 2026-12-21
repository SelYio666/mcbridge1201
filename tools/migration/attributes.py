"""Normalize only the supported stack fields. Never execute item data or render game text."""
import json
import math
import re

from .nbt import digest
from .world import IDENTIFIER

NETWORKS = {"ae2", "appliedenergistics2", "refinedstorage", "refinedstorage2", "rs2"}
NESTED_KEYS = {"inventory", "items", "blockentitytag", "container", "bundle_contents",
               "block_entity_data", "storage", "contents", "backpack"}


def risks(identifier, keys=()):
    namespace, _, name = identifier.partition(":")
    flags = set()
    if namespace in NETWORKS:
        flags.add("storage_network")
    if ("backpack" in name or name.endswith("shulker_box") or name == "bundle"
            or any(key.split(":")[-1].lower() in NESTED_KEYS for key in keys)):
        flags.add("nested_storage")
    if re.search(r"(^|[/_])(placeholder|missing_(block|item|entity))($|[/_])", name):
        flags.add("possible_placeholder")
    return flags


def typed(value):
    if isinstance(value, dict):
        kinds = getattr(value, "kinds", {})
        return {key: [kinds.get(key), typed(v)] for key, v in value.items()}
    if isinstance(value, list):
        return [getattr(value, "kind", None), [typed(v) for v in value]]
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("nonfinite")
    return value


def custom_field(mapping, key):
    return digest([getattr(mapping, "kinds", {}).get(key), typed(mapping[key])])


def compound(data):
    if not isinstance(data, dict):
        raise ValueError("not_compound")
    return data


def name_value(raw):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate_text_key")
        return dict(pairs)
    if not isinstance(raw, str):
        raise ValueError("invalid_name")
    value = json.loads(raw, object_pairs_hook=unique)
    if isinstance(value, dict) and set(value) == {"text"}:
        value = value["text"]
    if isinstance(value, str):
        return value
    if not isinstance(value, (dict, list)):
        raise ValueError("invalid_name")
    # Compare structured text as a JSON tree without discarding style and translation keys.
    return {"json": json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)}


def enchantments(raw, modern):
    if modern:
        levels = compound(compound(raw).get("levels"))
        pairs = levels.items()
    else:
        if not isinstance(raw, list):
            raise ValueError("invalid_enchantments")
        pairs = ((compound(row).get("id"), row.get("lvl")) for row in raw)
    result = {}
    for key, level in pairs:
        if (not isinstance(key, str) or not IDENTIFIER.fullmatch(key) or key in result
                or type(level) is not int or level < 1):
            raise ValueError("invalid_enchantment")
        result[key] = level
    return result


def attributes(stack, version, placeholders):
    modern = version == 3955
    name = stack["id"]
    flags = risks(name)
    if name in placeholders:
        flags.add("placeholder")
    values = {"name": None, "damage": 0, "enchants": {}, "stored": {}, "custom": {}}
    extra = values["custom"]
    try:
        main = "components" if modern else "tag"
        props = compound(stack.get(main, {}))
        flags.update(risks(name, props))
        if ("tag" if modern else "components") in stack:
            flags.add("mixed_format")
        for key in stack.keys() - {"Slot", "id", "count", "Count", main}:
            extra["stack:" + key] = custom_field(stack, key)
        damage = "minecraft:damage" if modern else "Damage"
        values["damage"] = props.get(damage, 0)
        if type(values["damage"]) is not int or values["damage"] < 0:
            raise ValueError("invalid_damage")
        handled = {damage}
        repair = "minecraft:repair_cost" if modern else "RepairCost"
        if repair in props:
            if type(props[repair]) is not int or props[repair] < 0:
                raise ValueError("invalid_repair_cost")
            extra["anvil:repair_cost"] = custom_field(props, repair)
            handled.add(repair)
        names = (("minecraft:enchantments", "minecraft:stored_enchantments")
                 if modern else ("Enchantments", "StoredEnchantments"))
        for key, field in zip(names, ("enchants", "stored")):
            if key not in props:
                continue
            values[field] = enchantments(props[key], modern)
            handled.add(key)
            if modern:
                for sub in props[key].keys() - {"levels"}:
                    extra[field + ":" + sub] = custom_field(props[key], sub)
            elif any(row.keys() - {"id", "lvl"} for row in props[key]):
                flags.add("extra_enchantment_data")
        if modern:
            if "minecraft:custom_name" in props:
                values["name"] = name_value(props["minecraft:custom_name"])
            data = compound(props.get("minecraft:custom_data", {}))
            flags.update(risks(name, data))
            for key in data:
                extra["data:" + key] = custom_field(data, key)
            handled.update(("minecraft:custom_name", "minecraft:custom_data"))
        elif "display" in props:
            display = compound(props["display"])
            if "Name" in display:
                values["name"] = name_value(display["Name"])
            for key in display.keys() - {"Name"}:
                extra["display:" + key] = custom_field(display, key)
            handled.add("display")
        for key in props.keys() - handled:
            extra[("component:" if modern else "data:") + key] = custom_field(props, key)
        # Set iteration depends on the process hash seed. Keep local evidence reproducible.
        values["custom"] = dict(sorted(extra.items()))
    except (ValueError, RecursionError):
        flags.add("malformed_fields")
        values = {}
    return {"attributes": values, "flags": sorted(flags)}
