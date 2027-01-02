from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from copy import copy
from functools import cached_property
from math import cos, isfinite, radians, sin
from xml.etree import ElementTree as ET

import circuit_box
from blueprint import kind_of
from catalog import _csv, _number, light_values
from device_ranges import device_ranges
from edits import (
    _FIRING,
    _PREFAB_FIELDS,
    _get,
    _use_saved_values,
    describe,
    door_axis,
    effective_rect,
    linked_gap,
    links,
    prefab_resets,
    wire_anchors,
    wire_grid,
)

_PREFAB_LIGHT_FIELDS = _PREFAB_FIELDS["lightcomponent"] | {"lightoffset", "alphablend"}

LOGIC_COMPONENTS = (
    "RelayComponent",
    "CircuitBox",
    "WifiComponent",
    "MemoryComponent",
    "DelayComponent",
    "SignalCheckComponent",
    "AndComponent",
    "OrComponent",
    "XorComponent",
    "NotComponent",
    "EqualsComponent",
    "GreaterComponent",
    "AdderComponent",
    "SubtractComponent",
    "RegExFindComponent",
    "ColorComponent",
    "ConcatComponent",
    "DemultiplexerComponent",
    "DivideComponent",
    "ExponentiationComponent",
    "FunctionComponent",
    "ModuloComponent",
    "MultiplexerComponent",
    "MultiplyComponent",
    "OscillatorComponent",
    "TrigonometricFunctionComponent",
)
_LOGIC_TYPES = {name.lower() for name in LOGIC_COMPONENTS}

INSTRUMENTS = {
    "reactor",
    "reactorbase",
    "steering",
    "sonar",
    "pump",
    "engine",
    "powercontainer",
    "powertransfer",
    "powerdistributor",
    "relaycomponent",
    "waterdetector",
    "door",
    "custominterface",
    "fabricator",
    "deconstructor",
    "controller",
    "oxygengenerator",
    "minimap",
    "turret",
    "button",
    "ladder",
    "circuitbox",
}
GRAPHICS = INSTRUMENTS | {
    "wire",
    "textdisplay",
    "label",
    "itemlabel",
    "itemcontainer",
    "lightcomponent",
    "section",
    "dockingport",
    "propulsion",
}
NAMES = {"Hull": "舱室", "Gap": "间隙", "WayPoint": "路径点", "Structure": "结构", "Item": "物品"}
SPAWN = {
    "Path": "路径点",
    "Human": "船员出生点",
    "Enemy": "敌人出生点",
    "Cargo": "货物生成点",
    "Corpse": "遗体生成点",
    "Submarine": "潜艇生成点",
    "ExitPoint": "出口",
    "Disabled": "禁用生成点",
}


def component_types(element, definition):
    return {
        child.tag.lower()
        for source in (element, definition)
        if source is not None
        for child in source
        if isinstance(child.tag, str)
    }


def _circuit_component(item, element, catalog):
    if (
        not item.get("pins")
        or item["disabled"]
        or item.get("parent")
        or item.get("wire")
        or item.get("gapId")
    ):
        return False
    wired = [p for p in item["pins"] if p["wires"]]
    if wired and all(p["power"] for p in wired):
        return False
    prefab = catalog.prefabs.get(item["key"], {})
    tags = _csv(_get(element, "tags", prefab.get("tags", "")))
    if "circuitboxcomponent" in tags:
        return True
    parts = component_types(element, catalog.definitions.get(item["key"]))
    return bool(parts & _LOGIC_TYPES) or (
        "logic" in tags
        and not parts.intersection(("terminal", "itemlabel", "textdisplay", "controller"))
        and any(p["direction"] == "output" and not p["power"] for p in item["pins"])
    )


def numbers(value):
    result = [float(v) for v in value.split(",")]
    if not all(map(isfinite, result)):
        raise ValueError(f"坐标无法使用 · {value}")
    return [int(n) if n.is_integer() else n for n in result]


def union(rects):
    rects = list(rects)
    if not rects:
        return [-768, 400, 1536, 800]
    x = min(r[0] for r in rects)
    y = max(r[1] for r in rects)
    return [x, y, max(r[0] + r[2] for r in rects) - x, y - min(r[1] - r[3] for r in rects)]


def overlap(a, b):
    return min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1], b[1]) > max(a[1] - a[3], b[1] - b[3])


def center(rect):
    return [rect[0] + rect[2] / 2, rect[1] - rect[3] / 2]


def _check_components(data):
    return [
        c for c in data["components"]
        if c["name"].lower() not in ("lightcomponent", "itemlabel", "wire")
    ]


def _wire_bounds(nodes):
    return union([x - 2, y + 2, 4, 4] for x, y in nodes)


def gap_probes(gap):
    x, y, w, h = gap["rect"]
    if gap["horizontal"]:
        return (x - 1, y - h // 2), (x + w + 1, y - h // 2)
    return (x + w // 2, y + 1), (x + w // 2, y - h - 1)


def contains(rect, xy):
    x, y, w, h = rect
    return x <= xy[0] <= x + w and y - h <= xy[1] <= y


def item_condition(attrs, definition):
    if "conditionpercentage" in attrs:
        return max(0, min(1, _number(attrs["conditionpercentage"], 100) / 100))
    maximum = _number(_get(definition, "health"), 100) * _number(attrs.get("healthmultiplier"), 1)
    return max(0, min(1, _number(attrs.get("condition"), maximum) / maximum)) if maximum > 0 else 0


def components(element, catalog, full=False):
    names = Counter()
    result = []
    prefab = None
    for child in element:
        if not isinstance(child.tag, str):
            continue
        name = child.tag.lower()
        if not full and name not in GRAPHICS:
            continue
        row = dict(name=child.tag, index=names[name], attrs=child.attrib)
        if name == "powerdistributor":
            groups = [el for el in child if el.tag.lower() == "powergroup"]
            row["groups"] = [catalog.texts.get(_get(el, "name").lower(), _get(el, "name")) for el in groups]
            row["ratios"] = [_number(_get(el, "ratio"), 1) * 100 for el in groups]
        if name == "custominterface":
            row["labels"] = [
                catalog.texts.get(label.strip().lower(), label.strip())
                for label in _get(child, "Labels").split(",")
            ]
        if element.tag == "Item" and (name in INSTRUMENTS or name == "itemlabel" or full):
            if prefab is None:
                key = catalog.key("Item", _get(element, "identifier"))
                prefab = getattr(catalog, "definitions", {}).get(key, ())
                prefer_prefab = not _use_saved_values(element, catalog.prefabs.get(key, {}))
            defaults = [c for c in prefab if str(c.tag).lower() == name]
            if len(defaults) > names[name]:
                definition = defaults[names[name]]
                row["hasPanel"] = any(c.tag.lower() == "guiframe" for c in definition)
                if not full:
                    row["defaults"] = definition.attrib
                if prefer_prefab and (loaded := prefab_resets(child, definition)):
                    row["loaded"] = loaded
        names[name] += 1
        if name == "lightcomponent":
            key = catalog.key("Item", _get(element, "identifier"))
            use_saved = _use_saved_values(element, catalog.prefabs.get(key, {}))
            values = {
                k.lower(): v.strip()
                for k, v in child.attrib.items()
                if use_saved or k.lower() not in _PREFAB_LIGHT_FIELDS
            }
            row["effective"] = light_values(values, palette=getattr(catalog, "colors", None))
        elif name == "itemlabel":
            values = {k.lower(): v for k, v in row.get("defaults", {}).items()}
            values.update((k.lower(), v) for k, v in child.attrib.items())
            values.update((k.lower(), v) for k, v in row.get("loaded", {}).items())
            row["effective"] = values
            row.pop("defaults", None)
            text = values.get("text", "")
            if values.get("ignorelocalization", "false").lower() != "true":
                row["displayText"] = catalog.texts.get(text.lower(), text)
        result.append(row)
    return result


def _firing_fields(components, definition, use_saved):
    count = Counter()
    for source in definition:
        kind = source.tag.lower()
        fields = _FIRING.get(kind)
        if not fields:
            continue
        index = count[kind]
        count[kind] += 1
        row = next((c for c in components if c["name"].lower() == kind and c["index"] == index), None)
        if row is None:
            row = dict(name=source.tag, index=index, attrs={})
            components.append(row)
        saved = {k.lower(): v for k, v in row["attrs"].items()} if use_saved else {}
        row["firing"] = {
            key: saved.get(key.lower(), _get(source, key, default)) for key, default in fields.items()
        }


def _upgrade_choices(catalog, prefab, definition):
    wall = prefab["kind"] == "Structure"
    if wall and not prefab.get("hasBody"):
        return []
    allowed = _csv(_get(definition, "allowedupgrades"))
    tags = {prefab["identifier"], *_csv(prefab.get("tags", ""))}
    return [
        dict(id=g["id"], name=g["name"], upgrades=g["upgrades"])
        for g in getattr(catalog, "upgrades", ())
        if g["wall"] == wall and (wall or g["id"] in allowed or not tags.isdisjoint(g["targets"]))
    ]


def _shared_hud(source, target, catalog):
    if source["kind"] != "Item" or target["kind"] != "Item":
        return False
    a = catalog.prefabs.get(source["key"], {})
    b = catalog.prefabs.get(target["key"], {})
    flag = next((v for k, v in target["attrs"].items() if k.lower() == "displaysidebysidewhenlinked"), None)
    if not (b.get("sideBySide") if flag is None else flag.lower() == "true"):
        return False
    left = set(a.get("allowedLinks", ()))
    right = set(b.get("allowedLinks", ()))
    return bool(
        "item" in left
        or target["identifier"] in left
        or source["identifier"] in right
        or left.intersection(b.get("tags", "").split(","))
        or right.intersection(a.get("tags", "").split(","))
    )


def metadata(root):
    return {k: v for k, v in root.attrib.items() if k.lower() not in ("previewimage", "checkval")}


def rotated_bounds(rect, degrees):
    cx, cy = center(rect)
    angle = radians(degrees)
    c, s = abs(cos(angle)), abs(sin(angle))
    w, h = rect[2] * c + rect[3] * s, rect[2] * s + rect[3] * c
    return [cx - w / 2, cy + h / 2, w, h]


def physical_bounds(root, catalog):
    if root.find("Hull") is None:
        return None
    rects = [[0, 0, 0, 0]]
    for element in root:
        if element.tag == "Hull":
            rects.append(effective_rect(element, catalog))
            continue
        if element.tag not in ("Structure", "Item"):
            continue
        key = catalog.key(element.tag, element.get("identifier", ""))
        prefab, definition = catalog.prefabs.get(key), catalog.definitions.get(key)
        if not prefab or definition is None:
            continue
        body = None
        if element.tag == "Structure":
            if not prefab["hasBody"] or prefab["platform"] or prefab.get("stairDirection", "none") != "none":
                continue
        else:
            body = next((item for item in definition if str(item.tag).lower() == "staticbody"), None)
            if body is None:
                continue
        rect = effective_rect(element, catalog)
        bounds = rotated_bounds(rect, float(_get(element, "rotation", 0)))
        if body is None:
            rects.append(bounds)
            continue
        scale = float(element.get("Scale", prefab["scale"]))
        bw, bh, radius = (float(body.get(k, "0")) * scale for k in ("width", "height", "radius"))
        if not radius and not (bw and bh):
            continue
        if not bw or not bh:
            bw += 2 * radius
            bh += 2 * radius
        cx, cy = center(rect)
        w, h = max(bounds[2], bw), max(bounds[3], bh)
        rects.append([cx - w / 2, cy + h / 2, w, h])
    return [int(v) for v in union(rects)]


def physical_dimensions(root, catalog):
    rect = physical_bounds(root, catalog)
    return f"{rect[2]},{rect[3]}" if rect else "0,0"


def match(query, *fields):
    text = " ".join(str(v) for v in fields if v is not None).casefold()
    return all(q in text for q in query.casefold().split())


def summary(e):
    return {
        k: e[k]
        for k in (
            "id",
            "kind",
            "identifier",
            "name",
            "rect",
            "room",
            "parent",
            "host",
            "package",
            "wire",
            "endpoints",
            "layer",
        )
        if e.get(k)
    }


def page(items, args):
    skip = max(0, int(args.get("offset", 0)))
    limit = min(2000, max(1, int(args.get("limit", 50))))
    return dict(total=len(items), offset=skip, items=items[skip : skip + limit])


class Scene:
    def __init__(self, root: ET.Element, catalog, *, embedded=True, scope=-1, marks=(), previous=None):
        self.root, self.catalog = root, catalog
        self.meta = metadata(root)
        self.kind = kind_of(root)
        self.name = root.get("name", "")
        self.display = catalog.texts.get("submarine.name." + self.name.lower(), self.name)
        self.elements = {}
        self.entities = {}
        self.rooms = []
        self.issues = []
        self.attached = []
        self.layers = Counter()
        self.types = Counter()
        self.endpoints = defaultdict(list)
        self.passages = defaultdict(list)
        self._local = {}
        self._load(previous)
        self._relate()
        self.wire_grid = self._wire_grid()
        self._wire_anchors(self.entities)
        self._diagnose()
        from blueprint_checks import check

        self.issues.extend(check(self))
        self.checks = {}
        occurrences = Counter()
        for issue in self.issues:
            refs = [(i, self.entities[i]["kind"], self.entities[i]["key"]) for i in issue["ids"]]
            signature = [scope, issue["code"], refs, issue.get("rect"), issue.get("key")]
            digest = hashlib.blake2s(json.dumps(signature).encode(), digest_size=12).hexdigest()
            occurrences[digest] += 1
            self.checks[f"{digest}.{occurrences[digest]}"] = issue
        self.filter_issues(marks)
        if embedded:
            for i, child in enumerate(root.findall("LinkedSubmarine")):
                local = Scene(child, catalog, embedded=False, scope=i, marks=marks)
                self.attached.append(
                    dict(
                        scope=i,
                        name=local.name,
                        pos=numbers(child.get("pos", "0,0")),
                        bounds=local.bounds,
                        wireGrid=local.wire_grid,
                        entities=list(local.entities.values()),
                        issues=local.issues,
                        unimportantIssues=local.unimportant_issues,
                    )
                )
        self.bounds = union(self._bounds())

    def filter_issues(self, marks):
        self.issues, self.unimportant_issues = [], []
        for key, issue in self.checks.items():
            (self.unimportant_issues if key in marks else self.issues).append(issue)

    def _bounds(self):
        for entity in self.entities.values():
            if (
                not entity.get("parent")
                and not entity.get("wire")
                and entity["kind"] in ("Structure", "Item", "Hull")
            ):
                yield entity["rect"]
        for ship in self.attached:
            x, y, w, h = ship["bounds"]
            yield [x + ship["pos"][0], y + ship["pos"][1], w, h]

    def issue(self, code, text, *ids, severity="warning", **details):
        self.issues.append(dict(code=code, text=text, ids=list(ids), severity=severity, **details))

    def _load(self, previous):
        reuse = previous._local if previous is not None and previous.catalog is self.catalog else {}
        for element in self.root:
            kind = element.tag
            if kind not in NAMES:
                continue
            raw_id = _get(element, "ID", None)
            if raw_id is None:
                self.issue("missing-id", f"{kind} 缺少 ID", severity="error", key=kind)
                continue
            id_ = int(raw_id)
            if id_ in self.elements:
                raise ValueError(f"蓝图含重复 ID #{id_}，请先核对源文件。")
            self.elements[id_] = element
            local = reuse.get(id_)
            if (
                local is None or previous.elements[id_] is not element
                or local[0] is not self.catalog.prefabs.get(local[1]["key"])
            ):
                local = self._parse_entity(element, id_)
            self._local[id_] = local
            prefab, data = local
            info = data.copy()
            info["attrs"] = element.attrib
            self.entities[id_] = info
            self.types[kind] += 1
            if info["layer"]:
                self.layers[info["layer"]] += 1
            if kind == "Hull":
                self.rooms.append(info)
            if kind in ("Item", "Structure") and not prefab:
                self.issue("prefab", f"#{id_} 找不到 {info['name']} 的定义，检查已启用的 Mod", id_)
            for pin in info.get("pins", ()):
                for wire, end in zip(pin["wires"], pin["ends"]):
                    self.endpoints[wire].append(dict(id=id_, pin=pin["name"], end=end, power=pin["power"]))

    def _parse_entity(self, element, id_):
        kind = element.tag
        values = {k.lower(): v for k, v in element.attrib.items()}
        identifier = values.get("identifier", "").lower()
        key = self.catalog.key(kind, identifier)
        definition = self.catalog.prefabs.get(key)
        prefab = definition or {}
        name = prefab.get("name") or values.get("name") or identifier or NAMES[kind]
        rect = effective_rect(element, self.catalog)
        if kind == "WayPoint":
            name = SPAWN.get(values.get("spawn", "Path"), "路径点")
            if values.get("job"):
                name += " · " + self.catalog.texts.get("jobname." + values["job"], values["job"])
        if kind == "Hull":
            room_key = values.get("roomname", "")
            name = self.catalog.texts.get(room_key.lower(), room_key) or "未命名舱室"
        info = dict(
            id=id_,
            kind=kind,
            identifier=identifier,
            key=key,
            name=name,
            rect=rect,
            layer=values.get("layer", ""),
            depth=float(values.get("spritedepth", prefab.get("depth", 0.5))),
            package=prefab.get("package", ""),
            links=links(element),
            hidden=values.get("hiddeningame", "").lower() == "true",
            disabled=values.get("isdisabled", "").lower() == "true",
            components=components(element, self.catalog),
        )
        if kind == "Gap":
            info["horizontal"] = (
                values["horizontal"].lower() == "true" if "horizontal" in values else rect[3] > rect[2]
            )
        if kind == "Item":
            info.update(describe(element, self.catalog))
            if prefab.get("pickable") and any(
                str(c.tag).lower() in {"holdable", "throwable", "meleeweapon"}
                and _get(c, "attached").lower() == "true"
                for c in element
            ):
                info["attached"] = True
            if prefab.get("monitorIcon") and values.get("noninteractable", "false").lower() != "true":
                condition = item_condition(values, self.catalog.definitions.get(key))
                info["monitorCondition"] = round(condition * 100, 4)
            if ranges := device_ranges(element, prefab, self.catalog):
                info["ranges"] = ranges
        return definition, info

    def _assign_room(self, entity, rect):
        xy = center(rect)
        room_id = next((r["id"] for r in self.rooms if contains(r["rect"], xy)), None)
        if room_id is None:
            entity.pop("room", None)
        else:
            entity["room"] = room_id

    def _wire_grid(self):
        return wire_grid(e["nodes"] for e in self.entities.values() if e.get("nodes") and "parent" not in e)

    def _wire_anchors(self, ids):
        def nodes_for(wire):
            e = self.entities.get(wire)
            if e and "parent" not in e:
                return e.get("nodes")

        for n in ids:
            e = self.entities[n]
            if not e.get("pins"):
                continue
            door = door_axis(self.elements[n], self.catalog.prefabs.get(e["key"], {}))
            anchor, by_pin = wire_anchors(e["rect"], e["pins"], self.wire_grid, door, nodes_for)
            row = self.entities[n] = e.copy()
            row["wireAnchor"] = anchor
            if by_pin:
                row["wireAnchors"] = by_pin
            else:
                row.pop("wireAnchors", None)

    def _geometry_edit(self, root):
        from crew_paths import door_settings

        if self.attached or any(
            prefab is not self.catalog.prefabs.get(row["key"]) for prefab, row in self._local.values()
        ):
            return None
        scene = copy(self)
        scene.root = root
        scene.elements = self.elements.copy()
        scene.entities = self.entities.copy()
        scene._local = self._local.copy()
        anchors = set()
        changed_bends = False
        for original, element in zip(self.root, root, strict=True):
            if element is original:
                continue
            if element.tag not in ("Item", "Structure"):
                return None
            n = int(_get(element, "ID"))
            old = self.entities[n]
            prefab, data = self._local[n]
            if "parent" in old or old.get("contents") or "gapId" in old or "circuit" in old:
                return None
            if element.tag == "Structure":
                if prefab and prefab.get("hasBody"):
                    return None
            elif door_settings(self, old) or any(
                c["name"].lower() in ("pump", "oxygengenerator") for c in old["components"]
            ):
                return None
            local = scene._parse_entity(element, n)
            updated = local[1]
            if (min(data["rect"][2:]) <= 0) != (min(updated["rect"][2:]) <= 0):
                return None
            if data.keys() != updated.keys() or _check_components(data) != _check_components(updated):
                return None
            if original.find("Wire") is None and element.find("Wire") is not None:
                return None
            if element.tag == "Item":
                definition = self.catalog.definitions.get(old["key"], ())
                if any(str(c.tag).lower() == "staticbody" for c in definition):
                    scene.__dict__.pop("monitor_bounds", None)
            scene.elements[n] = element
            scene._local[n] = local
            row = scene.entities[n] = old | updated
            row["attrs"] = element.attrib
            if row.get("nodes"):
                row["rect"] = _wire_bounds(row["nodes"])
                anchors.update(ep["id"] for ep in row.get("endpoints", ()))
                changed_bends |= old["nodes"][1:-1] != row["nodes"][1:-1]
            elif not row.get("wire"):
                scene._assign_room(row, row["rect"])
                if row.get("pins"):
                    anchors.add(n)
        if changed_bends:
            scene.wire_grid = scene._wire_grid()
        scene._wire_anchors(anchors if scene.wire_grid == self.wire_grid else scene.entities)
        scene.bounds = union(scene._bounds())
        return scene

    def _relate(self):
        docking_ports = {n for sub in self.root.findall("LinkedSubmarine") for n in links(sub)}
        parked = defaultdict(list)
        for n, device in self.entities.items():
            if any(part["name"].lower() == "circuitbox" for part in device["components"]):
                device["circuit"] = circuit_box.read(self, device)
            for wid in device.get("disconnectedWires", ()):
                parked[wid].append(n)
        for id_, e in self.entities.items():
            if id_ in parked:
                e["looseAt"] = parked[id_]
            if e["kind"] == "Gap":
                rooms = [
                    next((r["id"] for r in self.rooms if contains(r["rect"], p)), None) for p in gap_probes(e)
                ]
                e["sides"] = rooms
                if not e["disabled"]:
                    for a, b in (rooms, rooms[::-1]):
                        if a is not None and a != b:
                            self.passages[a].append(dict(gap=id_, room=b))
            for target in e["links"]:
                if target in self.entities:
                    if _shared_hud(e, self.entities[target], self.catalog):
                        e.setdefault("sideBySide", []).append(target)
                else:
                    if id_ in docking_ports and self.elements[id_].find("DockingPort") is not None:
                        continue
                    self.issue("link", f"#{id_} 关联的 #{target} 不存在", id_, severity="error", key=target)
            for child in e.get("contents", []):
                if child not in self.entities:
                    self.issue(
                        "content", f"#{id_} 容器中的 #{child} 不存在", id_, severity="error", key=child
                    )
                elif "parent" in self.entities[child]:
                    self.issue(
                        "multiple-owners", f"#{child} 同时出现在多个容器位置", id_, child, severity="error"
                    )
                else:
                    self.entities[child]["parent"] = id_
            if e.get("nodes") or id_ in self.endpoints or id_ in parked:
                e["wire"] = True
                e["endpoints"] = sorted(self.endpoints.get(id_, []), key=lambda ep: ep["end"] or 0)
                if e.get("nodes"):
                    e["rect"] = _wire_bounds(e["nodes"])
                self.types["Wire"] += 1
        for id_, e in self.entities.items():
            if e["kind"] != "Hull" and (not e.get("wire") or e.get("parent")):
                if (gap_id := linked_gap(self.elements[id_], self.catalog, self.elements)) is not None:
                    gap = self.entities[gap_id]
                    gap.setdefault("doorIds", []).append(id_)
                    e["gapId"] = gap_id
                    e["sides"] = gap["sides"]
                if _circuit_component(e, self.elements[id_], self.catalog):
                    e["circuitComponent"] = True
                top = e
                seen = set()
                while "parent" in top and top["parent"] not in seen:
                    seen.add(top["parent"])
                    top = self.entities[top["parent"]]
                if top is not e:
                    e["host"] = top["id"]
                self._assign_room(e, top["rect"])
        for wire, endpoints in self.endpoints.items():
            if wire not in self.entities or self.elements[wire].find("Wire") is None:
                self.issue(
                    "wire-reference",
                    f"端口引用了不存在的电线 #{wire}",
                    *(ep["id"] for ep in endpoints),
                    severity="error",
                    key=wire,
                )
            elif len(endpoints) > 2:
                self.issue("wire-ends", f"电线 #{wire} 连接了超过两个端口", wire, severity="error")

    def _diagnose(self):
        if not self.rooms:
            self.issue("no-hull", "尚未划分舱室，游戏无法判断室内区域")
        humans = 0
        for id_, e in self.entities.items():
            if e["kind"] == "WayPoint" and not e["disabled"]:
                if "human" in {s.strip().lower() for s in e["attrs"].get("spawn", "").split(",")}:
                    humans += 1
            if min(e["rect"][2:]) <= 0 and e["kind"] in ("Structure", "Hull", "Gap"):
                self.issue("size", f"#{id_} 的宽度或高度无效", id_, severity="error")
            if e.get("wire") and not e.get("parent") and len(e["endpoints"]) < 2:
                if e.get("looseAt"):
                    self.issue(
                        "disconnected-wire",
                        f"电线 #{id_} 未接通，线端保存在接线面板",
                        id_,
                        *e["looseAt"],
                        severity="info",
                    )
                else:
                    self.issue("loose-wire", f"电线 #{id_} 有悬空端点", id_)
        if self.kind in ("Player", "Shuttle") and not humans:
            self.issue("no-spawn", "未找到船员出生点")
        for i, a in enumerate(self.rooms):
            for b in self.rooms[i + 1 :]:
                if overlap(a["rect"], b["rect"]):
                    x, y, w, h = a["rect"]
                    left, top, width, height = b["rect"]
                    dx = min(x + w, left + width) - max(x, left)
                    dy = min(y, top) - max(y - h, top - height)
                    self.issue(
                        "overlap", f"舱室 #{a['id']} 与 #{b['id']} 重叠 {dx:g} × {dy:g} px", a["id"], b["id"]
                    )

    @cached_property
    def monitor_bounds(self):
        return physical_bounds(self.root, self.catalog) if self.rooms else None

    def data(self, previous=None):
        data = dict(
            meta=self.meta,
            display=self.display,
            kind=self.kind,
            counts=dict(self.types),
            bounds=self.bounds,
            wireGrid=self.wire_grid,
            monitorBounds=self.monitor_bounds,
            issues=self.issues,
            unimportantIssues=self.unimportant_issues,
            layers=dict(self.layers),
        )
        if previous is None or previous.catalog is not self.catalog or self.entities.keys() != previous.entities.keys():
            data["entities"] = list(self.entities.values())
            data["attached"] = self.attached
        else:
            data["entityUpdates"] = {
                i: row
                for i, (old, row) in enumerate(zip(previous.entities.values(), self.entities.values()))
                if old != row
            }
            if self.attached != previous.attached:
                data["attached"] = self.attached
        return data

    def overview(self):
        counts = Counter(
            e.get("room") for e in self.entities.values() if e["kind"] == "Item" and not e.get("parent")
        )
        return dict(
            name=self.name,
            display=self.display,
            kind=self.kind,
            bounds=self.bounds,
            wireGrid=self.wire_grid,
            counts=self.types,
            rooms=[
                dict(
                    id=r["id"],
                    name=r["name"],
                    rect=r["rect"],
                    items=counts[r["id"]],
                    adjacent=sorted({p["room"] for p in self.passages[r["id"]] if p["room"]}),
                )
                for r in self.rooms
            ],
            layers=dict(self.layers),
            issues=len(self.issues),
            meta=self.meta,
        )

    def get(self, id_):
        if int(id_) not in self.entities:
            raise ValueError(f"当前蓝图中没有 #{id_}")
        return self.entities[int(id_)]

    def _network(self, id_, depth):
        known = {id_: 0}
        edges = {}
        for step in range(depth):
            for n in [key for key, distance in known.items() if distance == step]:
                e = self.entities[n]
                if e["kind"] == "Hull":
                    for passage in self.passages[n]:
                        gap, other = passage["gap"], passage["room"]
                        edges["gap", gap] = dict(gap=gap, rooms=self.entities[gap]["sides"])
                        if other is not None:
                            known.setdefault(other, step + 1)
                    continue
                wires = [n] if e.get("wire") else [w for pin in e.get("pins", []) for w in pin["wires"]]
                for wire in wires:
                    endpoints = self.endpoints.get(wire, [])
                    edges["wire", wire] = dict(wire=wire, endpoints=endpoints)
                    for ep in endpoints:
                        known.setdefault(ep["id"], step + 1)
                for linked in e["links"]:
                    if linked in self.entities:
                        edges["link", min(n, linked), max(n, linked)] = dict(link=[n, linked])
                        known.setdefault(linked, step + 1)
        return dict(
            nodes=[dict(id=n, name=self.entities[n]["name"], distance=dist) for n, dist in known.items()],
            edges=list(edges.values()),
        )

    def circuit(self, id_):
        return self.get(id_)["circuit"]

    def inspect(self, id_, xml=False, depth=0):
        id_ = int(id_)
        entity, element = self.get(id_), self.elements[id_]
        neighbors = set(entity["links"] + entity.get("contents", []))
        for key in ("parent", "room"):
            if key in entity:
                neighbors.add(entity[key])
        for pin in entity.get("pins", []):
            for wire in pin["wires"]:
                neighbors.add(wire)
                neighbors.update(ep["id"] for ep in self.endpoints.get(wire, []))
        neighbors.update(ep["id"] for ep in entity.get("endpoints", []))
        neighbors.discard(id_)
        result = dict(
            entity,
            components=components(element, self.catalog, full=True),
            related=[summary(self.entities[i]) for i in sorted(neighbors) if i in self.entities],
            issues=[i for i in self.issues if id_ in i["ids"]],
        )
        if entity["kind"] == "Hull":
            result["passages"] = self.passages[id_]
            result["occupants"] = [
                e["id"]
                for e in self.entities.values()
                if e.get("room") == id_ and not e.get("parent") and e["kind"] == "Item"
            ]
        if entity["kind"] in ("Item", "Structure") and (prefab := self.catalog.prefabs.get(entity["key"])):
            definition = getattr(self.catalog, "definitions", {}).get(entity["key"])
            if definition is not None and entity["kind"] == "Item":
                _firing_fields(result["components"], definition, _use_saved_values(element, prefab))
            if choices := _upgrade_choices(self.catalog, prefab, definition):
                result["upgradeCategories"] = choices
        if entity.get("host"):
            result["hostRect"] = self.entities[entity["host"]]["rect"]
        if depth:
            if not isinstance(depth, int) or not 1 <= depth <= 4:
                raise ValueError("连接查询深度应在 0 到 4 之间。")
            result["network"] = self._network(id_, depth)
        if xml:
            result["xml"] = ET.tostring(element, encoding="unicode").strip()
        return result

    def matches(self, e, q):
        words = q.split()
        ids = {int(s[1:]) for s in words if s.startswith("#") and s[1:].isdecimal()}
        if ids and e["id"] not in ids:
            return False
        words = [s for s in words if not (s.startswith("#") and s[1:].isdecimal())]
        room = self.entities.get(e.get("room"), {})
        return match(
            " ".join(words),
            e["name"],
            self.catalog.prefabs.get(e["key"], {}).get("sourceName"),
            e["identifier"],
            e["package"],
            e["layer"],
            e["attrs"].get("Tags", e["attrs"].get("tags", "")),
            "#" + str(e["id"]),
            room.get("name"),
            room.get("attrs", {}).get("RoomName"),
            e["attrs"].get("RoomName"),
            *(str(c.tag) for c in self.elements[e["id"]]),
            *(p.get("customLabel") for p in e.get("pins", ())),
        )

    def find(self, args):
        matches = []
        for e in self.entities.values():
            if args.get("kind") and args["kind"].lower() != ("wire" if e.get("wire") else e["kind"].lower()):
                continue
            if "room" in args and e.get("room") != args["room"] and args["room"] not in e.get("sides", []):
                continue
            if "layer" in args and e["layer"] != args["layer"]:
                continue
            spatial = self.entities[e["host"]] if e.get("host") else e
            if "rect" in args and not overlap(spatial["rect"], args["rect"]):
                continue
            if "point" in args and not contains(spatial["rect"], args["point"]):
                continue
            if "contained" in args and bool(e.get("parent")) != args["contained"]:
                continue
            if args.get("q") and not self.matches(e, args["q"]):
                continue
            matches.append(summary(e))
        return page(matches, args)
