import re
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from itertools import groupby
from math import cos, dist, floor, isfinite, radians, sin
from xml.etree import ElementTree as ET

from blueprint import validate_name
from catalog import GAME_COLORS, RGBA_FIELDS, _vector, item_lights

MAX_ID = 65531
MAX_STACK = 63
_INT_RANGE = (-2147483648, 2147483647)

_PREFAB_DATA = frozenset(
    """
    body staticbody trigger inventoryicon sprite deconstruct brokensprite
    decorativesprite upgradepreviewsprite price levelcommonness suitabletreatment
    containedsprite fabricate fabricable fabricableitem upgrade preferredcontainer
    upgrademodule upgradeoverride minimapicon infectedsprite damagedinfectedsprite
    swappableitem skillrequirementhint hidelinkedentity hidelinkedentities
    catalogitem attackoverride statuseffectoverride aitarget
""".split()
)
_REF_FIELDS = frozenset(
    """
    id identifier linked linkedto originallinkedto originalmyport gap ladders
    contained disconnectedwires nodes filepath previewimage checkval xmlns
""".split()
)
_WAY_LINK = re.compile(r"linkedto(\d+)", re.I)
_ATTRIBUTE_KEY = re.compile(r"[^\W\d][\w.-]*")
_TERMINAL_FIELD = re.compile(r"(?:msg|color|welcomemessage)\d+")
_CAMPAIGN_IDS = {
    "controller": "PermanentSaveId",
    "workstationcomponent": "GeneratorId",
    "conditionalresourcegeneratorcomponent": "GeneratorId",
    "creatureresourcegeneratorcomponent": "GeneratorId",
    "growableresourcegeneratorcomponent": "GeneratorId",
}
_TYPES = ("Player", "Outpost", "OutpostModule", "Wreck", "BeaconStation", "AIControlled", "Ruin")
_SPAWNS = ("Path", "Human", "Enemy", "Cargo", "Corpse", "Submarine", "ExitPoint", "Disabled")


def _key(element, key):
    if key in element.attrib:
        return key
    lower = key.lower()
    return next((k for k in element.attrib if k.lower() == lower), key)


def _get(element, key, default=""):
    return element.get(_key(element, key), default) if element is not None else default


def _set(element, key, value):
    key = _key(element, key)
    if value is None:
        element.attrib.pop(key, None)
    else:
        element.set(key, str(value))


def _children(element, *names):
    if element is None:
        return []
    return [e for e in element if isinstance(e.tag, str) and e.tag.lower() in names]


def _child(element, name):
    return next(iter(_children(element, name)), None)


def _definition(element, catalog):
    return catalog.definitions.get(catalog.key(element.tag, _get(element, "identifier")))


def _component_defs(definition, name):
    if name == "lightcomponent" and definition is not None:
        return [node for node, _ in item_lights(definition)]
    return _children(definition, name)


def _number(value, label):
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f"{label} 需要数字") from None
    if isinstance(value, bool) or not isfinite(n):
        raise ValueError(f"{label} 需要有限数字")
    return int(n) if n.is_integer() else n


def _integer(value, label):
    n = _number(value, label)
    if not isinstance(n, int) or not _INT_RANGE[0] <= n <= _INT_RANGE[1]:
        raise ValueError(f"{label} 需要 32 位整数")
    return n


def _csv(values):
    return ",".join(map(str, values))


def _ids(value, separator=","):
    return [int(v) for v in value.split(separator) if v.strip() and int(v) > 0]


def _rect(value, *, prefab_size=False):
    parts = value.split(",") if isinstance(value, str) else value
    if not isinstance(parts, (list, tuple)) or len(parts) != 4:
        raise ValueError("rect 应为左上角 X、Y、宽度和高度")
    rect = [_integer(n, "rect") for n in parts]
    if min(rect[2:]) <= 0 and not (prefab_size and rect[2:] == [0, 0]):
        raise ValueError("宽度和高度应大于 0")
    return rect


def _center(rect):
    x, y, w, h = rect
    return [x + w // 2, y - h // 2]


def _resize_hull(hull, old, new, attrs):
    fields = {key.lower() for key in attrs}
    resized = old[2:] != new[2:]
    if resized and "oxygen" not in fields and (oxygen := _get(hull, "oxygen")):
        volume = old[2] * old[3]
        fraction = _number(oxygen, "Oxygen") / volume if volume > 0 else 1
        amount = round(min(1, max(0, fraction)) * new[2] * new[3], 9)
        _set(hull, "Oxygen", _number(amount, "Oxygen"))
    paint = _get(hull, "backgroundsections")
    supplied = "backgroundsections" in fields
    if not paint or not (resized or supplied):
        return
    source = new if supplied else old
    source_columns = source[2] // 16
    count = source_columns * (source[3] // 16)
    columns, rows = new[2] // 16, new[3] // 16
    cells = []
    for cell in paint.split(";"):
        parts = cell.split(":")
        if len(parts) != 3:
            continue
        try:
            index = int(parts[0])
            float(parts[2])
        except ValueError:
            continue
        if supplied:
            if not 0 <= index < count:
                raise ValueError(f"背景分区编号 {index} 超出舱室范围")
            continue
        if not 0 <= index < count:
            continue
        y, x = divmod(index, source_columns)
        if x < columns and y < rows:
            cells.append(f"{y * columns + x}:{parts[1]}:{parts[2]}")
    if not supplied:
        _set(hull, "backgroundsections", ";".join(cells))


def _item_scale(element, definition, prefab, *, editing_scale=False):
    scale = _get(element, "Scale", prefab["scale"])
    if "turret" in prefab and not editing_scale and not _use_saved_values(element, prefab):
        scale = _get(definition, "scale", scale)
    return min(
        float(_get(definition, "maxscale", 10)),
        max(float(_get(definition, "minscale", 0.01)), _number(scale, "Scale")),
    )


def effective_rect(element, catalog, *, editing_scale=False):
    if element.tag == "WayPoint":
        return [int(_get(element, "x")), int(_get(element, "y")), 16, 16]
    if element.tag in {"Gap", "Hull"} and not _get(element, "rect"):
        return [int(_get(element, key)) for key in ("x", "y", "width", "height")]
    rect = [int(v) for v in _get(element, "rect", "0,0,0,0").split(",")]
    if len(rect) != 4:
        raise ValueError(f"#{_get(element, 'ID')} 的矩形格式错误")
    if element.tag not in ("Item", "Structure"):
        return rect
    key = catalog.key(element.tag, _get(element, "identifier"))
    prefab = catalog.prefabs.get(key)
    if not prefab or not prefab["scale"]:
        return rect
    if element.tag == "Item" and rect[2:] == [0, 0]:
        rect[2:] = [prefab["width"], prefab["height"]]
    if element.tag == "Item":
        scale = _item_scale(element, catalog.definitions[key], prefab, editing_scale=editing_scale)
    else:
        scale = min(10, max(0.1, _number(_get(element, "Scale", prefab["scale"]), "Scale")))
    ratio = scale / prefab["scale"]
    for i, axis in enumerate(("resizeX", "resizeY"), 2):
        if not prefab[axis]:
            rect[i] = max(1, int(rect[i] * ratio))
    return rect


def links(element):
    if element.tag == "WayPoint":
        result = []
        while v := _get(element, "linkedto" + str(len(result))):
            result.append(int(v))
        return result
    if element.tag == "LinkedSubmarine":
        result = []
        for part in _get(element, "linkedto").split(","):
            try:
                target = int(part)
            except ValueError:
                continue
            if target > 0:
                result.append(target)
        return result
    return _ids(_get(element, "linked"))


def linked_gap(item, catalog, entities):
    if item.tag != "Item" or not _get(item, "linked"):
        return None
    if _child(item, "door") is None and _child(_definition(item, catalog), "door") is None:
        return None
    return next((n for n in links(item) if n in entities and entities[n].tag == "Gap"), None)


def _write_links(element, targets):
    if element.tag == "WayPoint":
        for key in list(element.attrib):
            if _WAY_LINK.fullmatch(key):
                del element.attrib[key]
        for i, target in enumerate(targets):
            element.set(f"linkedto{i}", str(target))
    else:
        key = "linkedto" if element.tag == "LinkedSubmarine" else "linked"
        _set(element, key, _csv(targets) or None)


def _nodes(wire):
    raw = _get(wire, "nodes").strip("; ")
    if not raw:
        return []
    coords = [_number(n, "电线坐标") for n in raw.split(";")]
    if len(coords) % 2:
        raise ValueError("电线节点的 X、Y 坐标不完整")
    return [coords[i : i + 2] for i in range(0, len(coords), 2)]


def _write_nodes(wire, nodes):
    if wire is None:
        raise ValueError("所选对象没有 Wire 组件")
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("请提供至少一个电线节点")
    if any(not isinstance(p, (list, tuple)) or len(p) != 2 for p in nodes):
        raise ValueError("每个电线节点应为一对坐标 [x, y]")
    _set(wire, "nodes", ";".join(str(_number(n, "电线坐标")) for p in nodes for n in p))


def wire_grid(paths):
    votes = [Counter(), Counter()]
    sources = [Counter(), Counter()]
    total = 0
    for nodes in paths:
        if len(nodes) < 3:
            continue
        total += len(nodes) - 2
        seen = [set(), set()]
        for point in nodes[1:-1]:
            for axis, coord in enumerate(point):
                nearest = round(coord * 2) / 2
                if abs(coord - nearest) <= 0.05:
                    offset = nearest % 8
                    votes[axis][offset] += 1
                    seen[axis].add(offset)
        for axis in (0, 1):
            sources[axis].update(seen[axis])
    result = [0, 0]
    for axis, counts in enumerate(votes):
        if counts:
            offset, hits = counts.most_common(1)[0]
            if hits >= 6 and hits * 3 >= total * 2 and sources[axis][offset] >= 3:
                result[axis] = offset
    return result


def wire_anchors(rect, pins, grid, door, nodes_for):
    x, y, w, h = rect
    center = (x + w / 2, y - h / 2)

    def preferred(points):
        return max(points, key=lambda p: (points[p], -dist(center, p)))

    current = {}
    attached = Counter()
    for pin in pins:
        if not pin["wires"]:
            continue
        ends = Counter()
        for wire, end in zip(pin["wires"], pin["ends"]):
            nodes = nodes_for(wire)
            if not nodes:
                continue
            candidates = (nodes[-end],) if end in (0, 1) else (nodes[0], nodes[-1])
            inside = (p for p in candidates if x <= p[0] <= x + w and y - h <= p[1] <= y)
            point = min(inside, key=lambda p: dist(center, p), default=None)
            if point:
                ends[tuple(point)] += 1
        if ends:
            current[pin["name"]] = preferred(ends)
            attached.update(ends)
    if attached:
        anchor = preferred(attached)
        return list(anchor), {name: list(p) for name, p in current.items() if p != anchor}
    anchor = [offset + 8 * round((coord - offset + 8) / 8) - 8 for coord, offset in zip(center, grid)]
    for axis, span in enumerate((w, h)):
        if door == axis or abs(anchor[axis] - center[axis]) >= span / 2:
            anchor[axis] = center[axis]
    return anchor, {}


def door_axis(item, prefab):
    if door := prefab.get("door"):
        return int(door["horizontal"])
    component = _child(item, "door")
    if component is not None:
        return int(_get(component, "horizontal").lower() == "true")
    return None


def _route_points(op, ends):
    if "nodes" in op:
        if "via" in op:
            raise ValueError("nodes 和 via 只能选一种走线方式")
        return op["nodes"]
    if not ends:
        raise ValueError("电线没有端点，请用 nodes 指定完整路径")
    start, end = ends[0], ends[-1]
    via = op.get("via", [])
    if isinstance(via, dict):
        if set(via) == {"x"}:
            via = [[via["x"], start[1]], [via["x"], end[1]]]
        elif set(via) == {"y"}:
            via = [[start[0], via["y"]], [end[0], via["y"]]]
        else:
            raise ValueError("via 需要折点列表，或一条主线的 x 或 y 坐标")
    if not isinstance(via, list):
        raise ValueError("via 需要折点列表或主线坐标")
    points = [start]
    for point in [*via, end]:
        if point != points[-1]:
            points.append(point)
    return points


def _slots(container):
    return [_ids(slot, ";") for slot in _get(container, "contained").split(",")]


def _write_slots(container, slots):
    _set(container, "contained", ",".join(";".join(map(str, stack)) for stack in slots))


def _slot_defs(definition):
    if definition is None:
        return []
    slots = [definition] * int(_get(definition, "capacity", 5))
    for sub in _children(definition, "subcontainer"):
        slots.extend([sub] * int(_get(sub, "capacity", 1)))
    return slots


def _pin_label(pin, texts, name):
    for field in ("displayname", "fallbackdisplayname"):
        tag, *args = _get(pin, field).split("~")
        label = texts.get(tag.lower())
        if label:
            for arg in args:
                token, _, value = arg.partition("=")
                if token:
                    label = label.replace(token, value)
            return label
    return name


def _pin_records(element, catalog):
    definition = _definition(element, catalog) if element.tag == "Item" else None
    src = _children(_child(definition, "connectionpanel"), "input", "output")
    saved = _children(_child(element, "connectionpanel"), "input", "output")
    highest = {}
    for i, pin in enumerate(src or saved):
        entry = saved[i] if i < len(saved) else None
        direction = pin.tag.lower()
        order = int(_get(pin, "displayorderoverride", highest.get(direction, -1) + 1))
        highest[direction] = max(order, highest.get(direction, order))
        name = _get(pin, "name", direction)
        attached = _children(entry, "link")
        yield {
            "name": name,
            "label": _pin_label(pin, catalog.texts, name),
            "aliases": [v.strip() for v in _get(pin, "aliases").split(",") if v.strip()],
            "direction": direction,
            "displayOrder": order,
            "power": _get(pin, "ispower", str(name in {"power", "power_in", "power_out"})).lower() == "true",
            "maxWires": int(_get(pin, "maxwires", 5)),
            "wires": [int(_get(a, "w", 0)) for a in attached],
            "ends": [int(v) if (v := _get(a, "i")) else None for a in attached],
        }


def _use_saved_values(element, prefab):
    return bool(prefab.get("isOverride")) == (_get(element, "isoverride").strip().lower() == "true")


def _circuit_locked(item, catalog):
    key = catalog.key("Item", _get(item, "identifier"))
    source = _child(catalog.definitions.get(key), "circuitbox")
    use_saved = source is None or _use_saved_values(item, catalog.prefabs.get(key, {}))
    saved = _child(item, "circuitbox") if use_saved else None
    return _get(saved, "locked", _get(source, "locked")).strip().lower() == "true"


def _full_turn(limits):
    lo, hi = limits
    return abs(radians(lo)) < 0.0001 and abs(hi - 360) < 0.0001 * (abs(hi) + 360)


def _turret_settings(element, catalog, key, prefab):
    defaults = prefab["turret"]
    saved = _child(element, "turret")
    definition = catalog.definitions[key]
    limits = _vector(_get(saved, "rotationlimits"), defaults["rotationLimits"])
    barrel = _vector(
        _get(saved, "barrelpos") if _use_saved_values(element, prefab) else "", defaults["barrelPos"]
    )
    base = _get(element, "rotation", defaults["baseRotation"])
    angle = _number(_get(saved, "baserotation", base), "底座角度")
    if _get(definition, "allowrotatingineditor", "true").lower() == "false":
        angle = 0
    scale = _item_scale(element, definition, prefab)
    rect = effective_rect(element, catalog)
    if saved is not None and _get(element, "flippedx").lower() in ("1", "true") and not _full_turn(limits):
        barrel[0] = rect[2] / scale - barrel[0]
    cx, cy = _center(rect)
    dx, dy = barrel[0] * scale - rect[2] // 2, barrel[1] * scale - rect[3] // 2
    a = radians(angle)
    pivot = [cx + dx * cos(a) - dy * sin(a), cy - dx * sin(a) - dy * cos(a)]
    span = limits[1] - limits[0]
    if span > 360 or -0.02 < radians(span) < 0:
        middle = sum(limits) / 2
        radius = 180 if limits[1] > limits[0] else 0
        limits = [middle - radius, middle + radius]
    return dict(limits=limits, barrelPos=barrel, baseRotation=angle, scale=scale, pivot=pivot)


def describe(element, catalog):
    containers = []
    saved = _children(element, "itemcontainer")
    key = catalog.key("Item", _get(element, "identifier")) if element.tag == "Item" else None
    defs = _children(catalog.definitions.get(key), "itemcontainer")
    prefab = catalog.prefabs.get(key, {})
    use_saved = _use_saved_values(element, prefab)
    for i in range(max(len(defs), len(saved))):
        slots = _slots(saved[i]) if i < len(saved) else []
        definition = defs[i] if i < len(defs) else None
        instance = saved[i] if use_saved and i < len(saved) else None
        slot_defs = _slot_defs(definition)
        capacity = len(slot_defs) if definition is not None else len(slots)
        if len(slots) > capacity and not any(slots[capacity:]):
            del slots[capacity:]
        slots.extend([] for _ in range(capacity - len(slots)))
        rules = []
        start = 0
        for group, members in groupby(slot_defs):
            count = len(list(members))
            rules.append(
                dict(
                    start=start,
                    count=count,
                    maxStack=_stack_limit(group, definition),
                    accept=_accept_rules(group),
                )
            )
            start += count
        flags = {
            field: _get(instance, field, _get(definition, field, "true")).lower() == "true"
            for field in ("drawInventory", "allowDragAndDrop", "allowAccess")
        }
        per_row = max(1, int(_get(definition, "slotsperrow", 5)))
        containers.append(
            dict(index=i, capacity=capacity, slotsPerRow=per_row, slots=slots, rules=rules, **flags)
        )
    return {
        **({"turret": _turret_settings(element, catalog, key, prefab)} if "turret" in prefab else {}),
        "pins": list(_pin_records(element, catalog)),
        "disconnectedWires": [
            wid
            for panel in _children(element, "connectionpanel")
            for wid in _ids(_get(panel, "disconnectedwires"))
        ],
        "nodes": _nodes(_child(element, "wire")),
        "contents": [v for c in containers for stack in c["slots"] for v in stack],
        "containers": containers,
    }


def _component(parent, definition, light=None):
    kind = definition.tag.lower()
    defaults = _COMPONENT_DEFAULTS.get(kind, {})
    component = ET.SubElement(parent, definition.tag, defaults)
    for key, value in definition.attrib.items():
        saved_key = _FIELD_NAMES.get(key.lower())
        if saved_key in defaults or saved_key in _OTHER_FIELDS:
            component.set(saved_key, value)
    for req in _children(definition, "requireditem", "requireditems"):
        ET.SubElement(component, req.tag, req.attrib)
    if kind == "motionsensor" and (radius := _get(definition, "range")):
        _set(component, "Range", None)
        component.attrib.update(RangeX=radius, RangeY=radius)
    elif kind == "lightcomponent" and light is not None:
        _set(component, "IsOn", str(light["on"]).lower())
        if _get(component, "IsActive", None) is not None:
            _set(component, "IsActive", _get(component, "IsOn"))
    elif kind == "connectionpanel":
        for pin in _children(definition, "input", "output"):
            direction = pin.tag.lower()
            ET.SubElement(component, direction, name=_get(pin, "name", direction))
    elif kind == "itemcontainer":
        _write_slots(component, [[] for _ in _slot_defs(definition)])
    elif kind == "holdable" and _get(definition, "attachable").lower() == "true":
        attached = _get(definition, "attachedbydefault", "true").lower() == "true"
        component.set("Attached", str(attached and not _get(definition, "attachasidentifier")).lower())
    return component


_SIGNAL = dict(Output="1", FalseOutput="0")
_LOGIC = dict(**_SIGNAL, TimeFrame="0", MaxOutputLength="200")
_TRANSFER = dict(CanBeOverloaded="true", OverloadVoltage="2", FireProbability="0.15")
_EDITABLE = {
    "circuitbox": dict(Locked="false"),
    "memorycomponent": dict(Value="", Writeable="true", MaxValueLength="200"),
    "controller": dict(**_SIGNAL, IsToggle="false", State="false"),
    "signalcheckcomponent": dict(**_SIGNAL, TargetSignal="", MaxOutputLength="200"),
    "notcomponent": dict(ContinuousOutput="false"),
    "delaycomponent": dict(
        Delay="1", ResetWhenSignalReceived="false", ResetWhenDifferentSignalReceived="false"
    ),
    "oscillatorcomponent": dict(OutputType="Pulse", Frequency="1"),
    "concatcomponent": dict(Separator="", MaxOutputLength="256", TimeFrame="0"),
    "regexfindcomponent": dict(
        **_SIGNAL,
        Expression="",
        UseCaptureGroup="false",
        ContinuousOutput="true",
        OutputEmptyCaptureGroup="false",
        MaxOutputLength="200",
    ),
    "exponentiationcomponent": dict(Exponent="1"),
    "modulocomponent": dict(Modulus="1"),
    "trigonometricfunctioncomponent": dict(UseRadians="false"),
    **dict.fromkeys(("andcomponent", "orcomponent", "xorcomponent"), _LOGIC),
    **dict.fromkeys(("equalscomponent", "greatercomponent"), dict(**_LOGIC, Value1="", Value2="")),
    **dict.fromkeys(
        ("addercomponent", "subtractcomponent", "multiplycomponent", "dividecomponent"),
        dict(ClampMin="-999999", ClampMax="999999", TimeFrame="0"),
    ),
    **dict.fromkeys(
        ("multiplexercomponent", "demultiplexercomponent"),
        dict(SelectedConnection="0", WrapAround="true", SkipEmptyConnections="true"),
    ),
    **dict.fromkeys(("smokedetector", "waterdetector"), _SIGNAL),
    "motionsensor": dict(
        **_SIGNAL,
        Target="Any",
        IgnoreDead="false",
        RangeX="0",
        RangeY="0",
        DetectOffset="0,0",
        UpdateInterval="0.1",
        MinimumVelocity="0",
    ),
    "wificomponent": dict(
        Channel="0", Range="20000", LinkToChat="false", AllowCrossTeamCommunication="false"
    ),
    "colorcomponent": dict(UseHSV="false"),
    "itemlabel": dict(
        Text="", IgnoreLocalization="false", TextColor="0,0,0,255", TextScale="1", Scrollable="false",
        ScrollSpeed="20",
    ),
    "terminal": dict(WelcomeMessage="", TextColor="50,205,50,255", LineStartSymbol="> ", Readonly="false"),
    "lightcomponent": dict(
        Range="100",
        IsOn="false",
        LightColor="255,255,255,255",
        CastShadows="true",
        DrawBehindSubs="false",
        LightSpriteScale="1",
        PulseFrequency="0",
        PulseAmount="0",
        BlinkFrequency="0",
        Flicker="0",
        FlickerSpeed="1",
    ),
    "door": dict(
        IsOpen="false",
        OpeningSpeed="3",
        ClosingSpeed="3",
        ToggleCoolDown="1",
        UseBetweenOutpostModules="true",
        BotsShouldKeepOpen="false",
    ),
    "dockingport": dict(MainDockingPort="false", ForceDockingDirection="None"),
    "connectionpanel": dict(Locked="false"),
    "wire": dict(Width="0.3", NoAutoLock="false", UseSpriteDepth="false"),
    "powertransfer": _TRANSFER,
    "relaycomponent": dict(**_TRANSFER, IsOn="true", MaxPower="1000"),
    "powercontainer": dict(
        MaxOutPut="10", Capacity="10", Charge="0", MaxRechargeSpeed="10", RechargeSpeed="0", Efficiency="0.95"
    ),
    "pump": dict(IsOn="true", MaxFlow="80"),
    "steering": dict(NeutralBallastLevel="0.5"),
    "itemcontainer": dict(AutoFill="true", ContainableRestrictions=""),
    "quality": dict(QualityLevel="0"),
}
_FIRING = {
    "turret": dict(MaxChargeTime="0", Reload="5", ShotsPerBurst="1", DelayBetweenBursts="0"),
    "rangedweapon": dict(MaxChargeTime="0"),
    "electricaldischarger": dict(Reload="0.25"),
}
_COMPONENT_DEFAULTS = _EDITABLE | _FIRING
_OTHER_FIELDS = frozenset(
    """
    IsActive IsOn Msg AllowInGameEditing PickingTime CanBePicked PowerConsumption
    MinVoltage MaxPowerOutput MaxForce FuelConsumptionRate FireDelay MeltdownDelay
    VulnerableToEMP Locked ExtraStackSize PropellerPos FlowPercentage Range
    DrawBehindSubs PowerOn AutoTemp Padding BarrelPos RotationLimits BaseRotation
    Reload Spread DropOnConnect
""".split()
)
_FIELD_NAMES = {key.lower(): key for key in _OTHER_FIELDS}
_FIELD_NAMES.update({key.lower(): key for defaults in _COMPONENT_DEFAULTS.values() for key in defaults})

_MAP_FIELDS = """
    rect Layer IsDisabled HiddenInGame Scale SpriteDepth DisallowedUpgrades RemoveIfLinkedOutpostDoorInUse
"""
_VISUAL_FIELDS = _MAP_FIELDS + " name Rotation SpriteColor FlippedX FlippedY "
_ENTITY_FIELD_NAMES = {
    "Item": _VISUAL_FIELDS
    + """
        markedfordeconstruction pendingswap availableswaps isoverride condition conditionpercentage DescriptionTag
        NonInteractable NonPlayerTeamInteractable AllowSwapping PurchasedNewSwap ImpactTolerance
        ImpactDamage ImpactDamageProbability InventoryIconColor ContainerColor SonarLabel OnInsertedEffectsApplied
        OffsetOnSelectedMultiplier HealthMultiplier MaxRepairConditionMultiplier HasBeenInstantiatedOnce
        InvulnerableToDamage AllowStealing OriginalLocationSeed Tags DisplaySideBySideWhenLinked
        OrderedToBeIgnored ProstheticSwappableIndex
    """,
    "Structure": _VISUAL_FIELDS
    + """
        Indestructible DisableCollision CastShadow MaxHealth CrushDepth SpecialTag UseDropShadow
        DropShadowOffset TextureScale TextureOffset NoAITarget
    """,
    "Hull": _MAP_FIELDS
    + """
        water backgroundsections RoomName AmbientLight OriginalAmbientLight Oxygen IsWetRoom AvoidStaying
    """,
    "Gap": "rect horizontal HiddenInGame IsDisabled Layer",
    "WayPoint": "x y spawn IsDisabled Layer idcarddesc idcardtags exitpointsize tags job",
    "section": "damage OrderedToBeIgnored",
}
_ENTITY_FIELDS = {
    kind: {key.lower(): key for key in fields.split()} for kind, fields in _ENTITY_FIELD_NAMES.items()
}
_COMPONENT_FIELDS = {
    key.lower(): key
    for key in """
        IsActive Msg AllowInGameEditing PickingTime CanBePicked LockGuiFramePosition GuiFrameOffset
        AutoActivateOnUse ManuallySelectedSound MinVoltage PowerConsumption CurrPowerConsumption Voltage
        VulnerableToEMP
    """.split()
}
_COMPONENT_EXTRAS = {
    "pump": "Disabled FlowPercentage CanCauseLethalPressure",
    "door": "IsStuck Stuck ToggleWhenClicked",
    "dockingport": "ApplyEffectsOnDocking WasDocked",
    "lightcomponent": "PlantLight",
    "itemlabel": "Padding",
    "itemcontainer": """
        ExtraStackSize AlwaysContainedItemsSpawned QuickUseMovesItemsInside AutoInteractWithContainedTags
    """,
    "motionsensor": "TargetCharacters MaxOutputLength DetectOwnMotion",
    "powercontainer": """
        IndicatorPosition IndicatorSize IsHorizontal ExponentialRechargeSpeed FlipIndicator RechargeAdjustSpeed
    """,
    "smokedetector": "MaxOutputLength",
    "steering": "AutoPilot DockingAssistThreshold LevelEndSelected",
    "terminal": "UseMonospaceFont WelcomeMessageDisplayed",
    "trigonometricfunctioncomponent": "Function",
    "waterdetector": "MaxOutputLength",
    "wificomponent": "TeamID MinChatMessageInterval DiscardDuplicateChatMessages channelmemory",
    "wire": "DropOnConnect",
}


def _prefab_fields():
    result = defaultdict(set)
    for kinds, names in (
        (
            """
            AdderComponent AndComponent ArithmeticComponent BooleanOperatorComponent ButtonTerminal
            CircuitBox ColorComponent ConcatComponent ConnectionPanel ConnectionSelectorComponent
            Controller CustomInterface Deconstructor DelayComponent DemultiplexerComponent
            DivideComponent DockingPort Door ElectricalDischarger Engine EntitySpawnerComponent
            EqualsComponent ExponentiationComponent Fabricator FunctionComponent GeneticMaterial
            GreaterComponent Growable Holdable IdCard InheritConditionFromLinkedWall ItemComponent
            ItemContainer ItemLabel Ladder LevelResource LightComponent
            LinkedControllerCharacterComponent MeleeWeapon MemoryComponent MiniMap ModuloComponent
            MotionSensor MultiplexerComponent MultiplyComponent NameTag NotComponent OrComponent
            OscillatorComponent OutpostTerminal OxygenDetector OxygenGenerator Pickable Planter
            PowerContainer PowerDistributor PowerTransfer Powered Projectile Propulsion Pump Quality
            RangedWeapon Reactor ReactorBase RegExFindComponent RelayComponent RemoteController
            RepairTool Repairable Rope Scanner SelectiveColliderComponent SignalCheckComponent
            SmokeDetector Sonar SonarTransducer Sprayer StatusHUD Steering StringComponent
            SubtractComponent SwappableProsthetic Terminal Throwable TriggerComponent
            TrigonometricFunctionComponent Turret TurretAmmo Vent WaterDetector Wearable WifiComponent
            Wire XorComponent
        """,
            """
            AllowInGameEditing AutoActivateOnUse CanBePicked GuiFrameOffset LockGuiFramePosition Msg
            PickingTime
        """,
        ),
        (
            """
            Deconstructor ElectricalDischarger Engine Fabricator LightComponent MiniMap OxygenGenerator
            PowerContainer PowerDistributor PowerTransfer Powered Pump Reactor ReactorBase RelayComponent
            Sonar SonarTransducer Steering Turret
        """,
            "CurrPowerConsumption IsActive MinVoltage PowerConsumption Voltage VulnerableToEMP",
        ),
        (
            """
            AndComponent BooleanOperatorComponent ConcatComponent EqualsComponent GreaterComponent
            MotionSensor OrComponent RegExFindComponent SignalCheckComponent SmokeDetector WaterDetector
            XorComponent
        """,
            "MaxOutputLength",
        ),
        ("ElectricalDischarger MeleeWeapon RemoteController RepairTool Sonar Sprayer StatusHUD", "Range"),
        ("ElectricalDischarger MeleeWeapon RangedWeapon Sprayer Turret", "Reload"),
        ("Projectile RangedWeapon RepairTool Sprayer Turret", "Spread"),
        ("PowerDistributor PowerTransfer RelayComponent RepairTool", "FireProbability"),
        ("RangedWeapon RepairTool Sprayer Turret", "BarrelPos"),
        (
            "Holdable MeleeWeapon Throwable",
            """
            Aimable CameraAimOffset CanBeUnheld CanPush DisallowAttachingOverSize
            DisallowAttachingOverTags EquipRotationDegrees EquipRotationDuration MsgWhenDropped
            SpriteDepthWhenDropped
        """,
        ),
        ("PowerDistributor PowerTransfer RelayComponent", "CanBeOverloaded OverloadVoltage"),
        ("RangedWeapon Sprayer Turret", "MaxChargeTime"),
        ("DockingPort PowerContainer", "IsHorizontal"),
        ("Fabricator Repairable", "SkillRequirementMultiplier"),
        ("ItemContainer PowerContainer", "Capacity"),
        (
            "RangedWeapon Sprayer",
            """
            DualWieldAccuracyPenalty DualWieldReloadTimePenaltyMultiplier Penetration
            WeaponDamageModifier
        """,
        ),
        ("Reactor ReactorBase", "AutoTemp AvailableFuel FuelConsumptionRate LastUserWasPlayer Load PowerOn"),
        ("TriggerComponent Wire", "Width"),
        ("CircuitBox", "Locked"),
        ("ConcatComponent", "Separator"),
        ("CustomInterface", "IsEnabled ShowInsufficientPowerWarning"),
        (
            "Deconstructor",
            """
            ActivateButtonText DeconstructItemsSimultaneously DeconstructionSpeed InfoAreaWidth InfoText
            ShowOutput
        """,
        ),
        ("DockingPort", "ApplyEffectsOnDocking ForceDockingDirection MainDockingPort WasDocked"),
        ("Door", "ClosingSpeed IsOpen OpeningSpeed Stuck ToggleCoolDown ToggleWhenClicked"),
        (
            "ElectricalDischarger",
            """
            ChildArcVariance ChildArcVarianceAcrossStructures DischargeDuration ElectricityColor1
            ElectricityColor2 ElectricityScale ElectricityScaleRandomMultiplier MainArcVariance
            OutdoorsOnly RangeMultiplierInWalls RaycastRange SmokeParticleSize
            SparkParticleColorMultiplier SparkParticleInterval SparkParticleLifetime SparkParticleSize
        """,
        ),
        ("Engine", "DisablePropellerDamage DisablePropellerParticles MaxForce PropellerPos"),
        (
            "EntitySpawnerComponent",
            """
            AffectedByPvPSpawnMonstersSetting CanSpawn CrewAreaBounds CrewAreaOffset CrewAreaRadius
            CrewAreaShape ItemIdentifier MaximumAmount MaximumAmountInArea MaximumAmountRangePadding
            OnlySpawnWhenCrewInRange PreloadCharacter SpawnAmountRange SpawnAreaBounds SpawnAreaOffset
            SpawnAreaRadius SpawnAreaShape SpawnTimerRange SpeciesName
        """,
        ),
        ("Fabricator", "AmountToFabricate CreateButtonText FabricationLimitReachedText FabricationSpeed"),
        (
            "GeneticMaterial",
            "CanBeUntainted Effect SelectedTaintedEffect SetTaintedOnDeath Tainted TaintedEffect",
        ),
        (
            "Growable",
            """
            BaseFlowerScale BaseHealth BaseLeafScale DeadTint DrynessDamage FertilizerUsedPerVine
            FireVulnerability FlowerQuantity FlowerTint GrowthInterval GrowthWeights Health HealthPerVine
            LeafProbability LeafTint LinearProductAndSeedMultiplierBeforeFullyGrown MaxFlowerRotation
            MaxFlowerScale MaxLeafRotation MaxLeafScale MaximumVines MinFlowerRotation MinFlowerScale
            MinLeafRotation MinLeafScale MinimumPlanterSize MutationProbability NotEnoughLightDamage
            NotEnoughLightThreshold OptimalHealthRecovery OverfertilizedColor OverfertilizedDamage
            OverfertilizedThreshold OverwaterDamage OverwaterThreshold OverwateredColor OxygenPerVine
            ProductInterval ProductSpawnChance RequiredVinePercentageForProducts SalinityEffect
            SaltAbsorption SeedSpawnChance TooDryColor TooDryThreshold TooMuchLightDamage
            TooMuchLightThreshold UnderfertilizedColor UnderfertilizedDamage UnderfertilizedThreshold
            VineScale VineTileSize VineTint WaterUsedPerVine
        """,
        ),
        (
            "ItemContainer",
            "AutoFill AutoInteractWithContainedTags ContainableRestrictions QuickUseMovesItemsInside",
        ),
        ("ItemLabel", "IgnoreLocalization Padding ScrollSpeed Scrollable"),
        (
            "LightComponent",
            "BlinkFrequency Flicker FlickerSpeed LightSpriteScale PlantLight PulseAmount PulseFrequency",
        ),
        ("MeleeWeapon", "Swing SwingForce SwingPos"),
        ("MemoryComponent", "MaxValueLength"),
        (
            "MiniMap",
            """
            EnableElectricalView EnableHullStatus EnableItemFinder RequireOxygenDetectors
            RequireWaterDetectors ShowHullIntegrity
        """,
        ),
        ("MotionSensor", "DetectOffset DetectOwnMotion"),
        ("Planter", "CurrentWater Fertilizer Salinity TargetWaterLevel"),
        (
            "PowerContainer",
            """
            Charge Efficiency ExponentialRechargeSpeed FlipIndicator IndicatorPosition IndicatorSize
            MaxOutPut MaxRechargeSpeed RechargeSpeed RechargeWarningIndicatorHigh
            RechargeWarningIndicatorLow
        """,
        ),
        ("Propulsion", "FixedForce Force MaxVelocity"),
        ("Pump", "CanCauseLethalPressure FlowPercentage"),
        ("Quality", "QualityLevel"),
        (
            "Reactor",
            """
            CorrectTurbineOutput ExplosionDamagesOtherSubs FireDelay FissionRate MeltdownDelay
            TargetFissionRate TargetTurbineOutput Temperature TemperatureCritical TurbineOutput
        """,
        ),
        ("RelayComponent", "MaxPower"),
        ("RemoteController", "Target"),
        (
            "Repairable",
            """
            DeteriorationSpeed FixDurationHighSkill FixDurationLowSkill MaxDeteriorationDelay
            MaxStressDeteriorationMultiplier MinDeteriorationCondition MinDeteriorationDelay
            MinSabotageCondition RepairThreshold SabotageDeteriorationDuration
            StressDeteriorationDecreaseSpeed StressDeteriorationIncreaseSpeed
            StressDeteriorationThreshold
        """,
        ),
        ("RepairTool", "BarrelRotation"),
        ("Sonar", "CenterOnTransducers HasMineralScanner RightLayout UseTransducers"),
        ("Steering", "DockingAssistThreshold NeutralBallastLevel"),
        ("Terminal", "LineStartSymbol Readonly"),
        ("TriggerComponent", "BodyOffset Height Radius"),
        (
            "Turret",
            """
            AIMaxActiveProjectiles AimDelay AllowAutoOperateWithWiring AlternatingFiringOffset
            AutoOperate DelayBetweenBursts FiringOffset FriendlyTag FriendlyTeamType HudTint
            LaunchImpulse RandomAimAmount RandomAimMaxTime RandomAimMinTime RandomMovement RecoilDistance
            RecoilTime RetractionDelay RetractionDurationMultiplier RotationSpeedHighSkill
            RotationSpeedLowSkill ShotsPerBurst SpinningBarrelDistance SpringDampingHighSkill
            SpringDampingLowSkill SpringStiffnessHighSkill SpringStiffnessLowSkill TargetCharacters
            TargetHumans TargetItems TargetMonsters TargetSubmarines
        """,
        ),
        ("Vent", "LinkWithOtherVentsIdOrTag"),
        ("WifiComponent", "DiscardDuplicateChatMessages MinChatMessageInterval"),
        ("Wire", "DropOnConnect UseSpriteDepth"),
    ):
        for kind in kinds.lower().split():
            result[kind].update(names.lower().split())
    return dict(result)


_PREFAB_FIELDS = _prefab_fields()
_TEXT_FIELDS = frozenset(
    """
    ActivateButtonText AutoInteractWithContainedTags BarrelPos ContainableRestrictions CreateButtonText
    DisallowAttachingOverTags Effect FabricationLimitReachedText FriendlyTag InfoText ItemIdentifier
    LineStartSymbol LinkWithOtherVentsIdOrTag Msg MsgWhenDropped SelectedTaintedEffect Separator
    SpeciesName TaintedEffect Target
""".lower().split()
)


_EDITABLE_FIELDS = {
    kind: _COMPONENT_FIELDS | {
        k.lower(): k for k in (*defaults, *_COMPONENT_EXTRAS.get(kind, "").split())
    }
    for kind, defaults in _EDITABLE.items()
}


def _attribute_name(element, key, definition):
    field = key.lower()
    kind = element.tag.lower()
    if _get(element, key, None) is not None:
        return _key(element, key)
    if definition is not None and _get(definition, key, None) is not None:
        return _key(definition, key)
    if field == "maxflow" and kind != "pump":
        raise ValueError(f"{element.tag} 没有属性 {key}，请指定 component=Pump")
    if kind == "terminal" and _TERMINAL_FIELD.fullmatch(field):
        return field
    if element.tag in _ENTITY_FIELDS:
        fields = _ENTITY_FIELDS[element.tag]
    elif kind in _EDITABLE_FIELDS:
        fields = _EDITABLE_FIELDS[kind]
    else:
        return _FIELD_NAMES.get(field, key)
    if field in fields:
        return fields[field]
    owners = [name for name, defaults in _COMPONENT_DEFAULTS.items() if _FIELD_NAMES.get(field) in defaults]
    hint = f"，请指定 component={','.join(owners)}" if owners else "，请检查属性名和组件名称"
    raise ValueError(f"{element.tag} 没有属性 {key}{hint}")


def _equal_value(field, a, b):
    if a == b:
        return True
    if a is None or b is None or field in _TEXT_FIELDS:
        return False
    if a.lower() in {"true", "false"}:
        return a.lower() == b.lower()
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def prefab_resets(element, definition):
    if definition is None:
        return {}
    kind = element.tag.lower()
    fields = _PREFAB_FIELDS.get(kind, ())
    defaults = _COMPONENT_DEFAULTS.get(kind, {})
    changes = {}
    for key, saved in element.attrib.items():
        field = key.lower()
        if field not in fields:
            continue
        current = _get(definition, field, None)
        if current is None:
            current = defaults.get(_FIELD_NAMES.get(field))
            if kind == "pump" and field == "flowpercentage":
                current = "0"
        if current is not None and not _equal_value(field, saved, current):
            changes[key] = current
    return changes


def _changes_prefab_value(element, definition, field, value):
    if definition is None:
        return False
    default = _get(definition, field, None)
    if element.tag == "Item":
        if field != "scale" or default is None:
            return False
    elif field not in _PREFAB_FIELDS.get(element.tag.lower(), ()):
        return False
    return not _equal_value(field, value, _get(element, field, default))


_SHIP_LIMITS = {
    "tier": ("级别", 1, 3),
    "recommendedcrewsizemin": ("最少船员", 1, 128),
    "recommendedcrewsizemax": ("最多船员", 1, 128),
    "minreputationtobuy": ("最低声望", 0, 100),
}
_META_INTEGERS = {
    **_SHIP_LIMITS,
    "cargocapacity": ("货物容量", -2147483648, 2147483647),
    "price": ("售价", 0, 999999),
    "maxcount": ("数量上限", -2147483648, 2147483647),
    "reward": ("报酬", -2147483648, 2147483647),
}
_COLOR_FIELDS = {
    "item": {"spritecolor", "inventoryiconcolor", "containercolor"},
    "structure": {"spritecolor"},
    "hull": {"ambientlight"},
    "lightcomponent": {"lightcolor"},
    "itemlabel": {"textcolor"},
    "terminal": {"textcolor"},
    "turret": {"hudtint"},
    "electricaldischarger": {"electricitycolor1", "electricitycolor2", "sparkparticlecolormultiplier"},
    "growable": {
        "flowertint", "leaftint", "vinetint", "deadtint", "toodrycolor", "overwateredcolor",
        "underfertilizedcolor", "overfertilizedcolor",
    },
}
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def _valid_color(value):
    if isinstance(value, str):
        if "," not in value:
            value = value.strip().lower()
            if match := RGBA_FIELDS.fullmatch(value):
                return all(int(channel) <= 255 for channel in match.groups())
            return value in GAME_COLORS or bool(re.fullmatch(r"#[0-9a-f]{1,8}|(?:gui|faction)\.[^\s,]+", value))
        value = value.split(",")
    if not isinstance(value, list) or len(value) not in (3, 4):
        return False
    parts = [str(v).strip() for v in value]
    if not all(_DECIMAL.fullmatch(v) for v in parts):
        return False
    channels = [float(v) for v in parts]
    return all(0 <= n <= 1 for n in channels) or all(0 <= n <= 255 and n.is_integer() for n in channels)


def _numeric_fields():
    integers = set("""
        aimaxactiveprojectiles amounttofabricate channel flowerquantity maximumamount maximumamountinarea
        maximumvines maxoutputlength maxvaluelength minimumplantersize qualitylevel selectedconnection
        shotsperburst vinetilesize
    """.split())
    numbers = set("""
        availablefuel barrelrotation baseflowerscale basehealth baseleafscale blinkfrequency cameraaimoffset
        charge childarcvariance childarcvarianceacrossstructures clampmax clampmin closingspeed
        correctturbineoutput crewarearadius currentwater currpowerconsumption deconstructionspeed delay
        delaybetweenbursts deteriorationspeed dischargeduration dockingassistthreshold drynessdamage
        dualwieldaccuracypenalty dualwieldreloadtimepenaltymultiplier efficiency equiprotationdegrees
        equiprotationduration exponent fabricationspeed fertilizer fertilizerusedpervine firedelay fireprobability
        firevulnerability fissionrate fixdurationhighskill fixdurationlowskill flicker flickerspeed flowpercentage
        force frequency fuelconsumptionrate growthinterval health healthpervine height infoareawidth launchimpulse
        leafprobability lightspritescale load mainarcvariance maxchargetime maxdeteriorationdelay maxflow
        maxflowerrotation maxflowerscale maxforce maximumamountrangepadding maxleafrotation maxleafscale
        maxoutput maxpower maxrechargespeed maxstressdeteriorationmultiplier maxvelocity meltdowndelay
        minchatmessageinterval mindeteriorationcondition mindeteriorationdelay minflowerrotation minflowerscale
        minimumvelocity minleafrotation minleafscale minsabotagecondition minvoltage modulus mutationprobability
        neutralballastlevel notenoughlightdamage notenoughlightthreshold openingspeed optimalhealthrecovery
        overfertilizeddamage overfertilizedthreshold overloadvoltage overwaterdamage overwaterthreshold
        oxygenpervine penetration pickingtime plantlight powerconsumption productinterval productspawnchance
        pulseamount pulsefrequency radius randomaimamount randomaimmaxtime randomaimmintime range
        rangemultiplierinwalls rangex rangey raycastrange rechargespeed rechargewarningindicatorhigh
        rechargewarningindicatorlow recoildistance recoiltime reload repairthreshold requiredvinepercentageforproducts
        retractiondelay retractiondurationmultiplier rotationspeedhighskill rotationspeedlowskill
        sabotagedeteriorationduration salinity salinityeffect saltabsorption scrollspeed seedspawnchance
        skillrequirementmultiplier sparkparticleinterval sparkparticlelifetime spawnarearadius spinningbarreldistance
        spread springdampinghighskill springdampinglowskill springstiffnesshighskill springstiffnesslowskill
        spritedepthwhendropped stressdeteriorationdecreasespeed stressdeteriorationincreasespeed
        stressdeteriorationthreshold stuck targetfissionrate targetturbineoutput targetwaterlevel temperature
        textscale timeframe togglecooldown toodrythreshold toomuchlightdamage toomuchlightthreshold turbineoutput
        underfertilizeddamage underfertilizedthreshold updateinterval vinescale voltage waterusedpervine
        weapondamagemodifier width
    """.split())
    fields = {}
    for kind, prefab in _PREFAB_FIELDS.items():
        keys = prefab.union(k.lower() for k in _COMPONENT_DEFAULTS.get(kind, ()))
        keys.update(_COMPONENT_EXTRAS.get(kind, "").lower().split())
        fields[kind] = dict.fromkeys(keys & numbers, float) | dict.fromkeys(keys & integers, int)
    fields["itemcontainer"].update(capacity=int, extrastacksize=int)
    fields["powercontainer"]["capacity"] = float
    fields["item"] = dict.fromkeys(
        "condition impacttolerance impactdamage impactdamageprobability offsetonselectedmultiplier "
        "healthmultiplier maxrepairconditionmultiplier".split(), float
    )
    fields["item"]["prostheticswappableindex"] = int
    fields["structure"] = {"maxhealth": float, "crushdepth": float}
    fields["hull"] = {"water": float, "oxygen": float}
    fields["section"] = {"damage": float}
    return fields


_NUMERIC_FIELDS = _numeric_fields()
_INT_LIMITS = {
    "qualitylevel": (0, 3),
    "shotsperburst": (1, 100),
    "maximumamount": (0, _INT_RANGE[1]),
    "maximumamountinarea": (0, _INT_RANGE[1]),
}
_FLOAT_MAX = 3.4028235e38
_ATTRIBUTE_LIMITS = {
    "spritedepth": (0, 1),
    "conditionpercentage": (0, 100),
}
_COMPONENT_LIMITS = {
    ("wire", "width"): (0.01, 10),
    ("delaycomponent", "delay"): (0, 60),
    ("turret", "reload"): (0, 1000),
    ("turret", "delaybetweenbursts"): (0, 1000),
    ("electricaldischarger", "reload"): (0, 60),
    ("turret", "maxchargetime"): (0, None),
    ("rangedweapon", "maxchargetime"): (0, None),
}
_BOOLEAN_FIELDS = {
    "wire": {"usespritedepth", "noautolock", "locked"},
    "circuitbox": {"locked"},
}
_SWITCHES = {"pump", "lightcomponent"}


def _validate_property(kind, key, value):
    field = key.lower()
    if kind in ("submarine", "linkedsubmarine"):
        if field not in _META_INTEGERS:
            return
        label, low, high = _META_INTEGERS[field]
        number_type = int
    elif field in _COLOR_FIELDS.get(kind, ()):
        if not _valid_color(value):
            label = "贴图颜色" if field == "spritecolor" else key
            raise ValueError(f"{label} 需要 RGB 或 RGBA（0–255 整数或 0–1 小数）、十六进制颜色或颜色名")
        return
    else:
        fields = _NUMERIC_FIELDS.get(kind)
        if not fields or field not in fields:
            return
        number_type = fields[field]
        label = key
        if number_type is int:
            low, high = _INT_LIMITS.get(field, _INT_RANGE)
    if number_type is int:
        if isinstance(value, str) and not re.fullmatch(r"[+-]?[0-9]+", value.strip()):
            raise ValueError(f"{label} 需要整数")
        if not low <= _integer(value, label) <= high:
            raise ValueError(f"{label} 应在 {low} 至 {high} 之间")
    else:
        if isinstance(value, str) and not _DECIMAL.fullmatch(value.strip()):
            raise ValueError(f"{label} 需要有效数字")
        if abs(_number(value, label)) > _FLOAT_MAX:
            raise ValueError(f"{label} 超出游戏浮点数范围")


def _validate_properties(root):
    def check(node, entity):
        if not isinstance(node.tag, str):
            return
        kind = node.tag.lower()
        try:
            for key, value in node.attrib.items():
                _validate_property(kind, key, value)
        except ValueError as exc:
            owner = f" #{_get(entity, 'ID')} {node.tag}" if entity is not root else ""
            raise ValueError(f"请先修正「{root.get('name', '')}」{owner} 的属性：{exc}") from None

    check(root, root)
    for entity in root:
        if entity.tag == "LinkedSubmarine":
            _validate_properties(entity)
        elif entity.tag in _ENTITY_FIELDS:
            check(entity, entity)
            if entity.tag in ("Item", "Structure"):
                for component in entity:
                    check(component, entity)


def _reference_field(kind, field):
    return (
        field in _REF_FIELDS
        or _WAY_LINK.fullmatch(field)
        or (kind == "section" and field == "i")
        or (kind == "controller" and field == "permanentsaveid")
    )


def _write_restriction(element, field):
    if element.tag in {"Item", "Structure", "Gap", "Hull"}:
        if field in ("x", "y", "width", "height"):
            return "请用 rect 修改实体的位置和尺寸，或使用 move 平移"
    elif field == "rect":
        return "只有带矩形边界的实体支持 rect"
    if element.tag == "Item" and field == "condition" and _get(element, "conditionpercentage"):
        return "游戏优先读取 conditionpercentage，请用这个属性设置耐久度百分比"


def _attrs(element, values, *, meta=False, definition=None):
    if not isinstance(values, dict):
        raise ValueError("attrs 应为属性名和值组成的对象")
    seen = set()
    needs_override_sync = False
    kind = element.tag.lower()
    for key, value in values.items():
        if not isinstance(key, str) or not _ATTRIBUTE_KEY.fullmatch(key):
            raise ValueError(f"XML 属性名无效：{key}")
        field = key.lower()
        if field in seen:
            raise ValueError(f"属性 {key} 重复，属性名不区分大小写")
        seen.add(field)
        if _reference_field(kind, field):
            raise ValueError(f"{key} 为标识或引用字段，请使用对应的编辑操作")
        _validate_property(kind, key, value)
        if isinstance(value, bool):
            value = str(value).lower()
        elif isinstance(value, list):
            value = _csv(value)
        elif isinstance(value, (int, float)):
            value = str(_number(value, key))
        if not isinstance(value, str) or re.search(
            r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value
        ):
            raise ValueError(f"{key} 需要合法的 XML 属性值")
        if restriction := _write_restriction(element, field):
            raise ValueError(restriction)
        if field == "rect":
            rect = _rect(value)
            if element.tag in {"Gap", "Hull"} and not _get(element, "rect"):
                for axis, size in zip(("x", "y", "width", "height"), rect):
                    _set(element, axis, size)
                continue
            value = _csv(rect)
        elif field in ("x", "y") and element.tag == "WayPoint":
            value = str(_integer(value, key))
        elif element.tag == "Gap" and field == "horizontal":
            value = value.lower()
            if value not in ("true", "false"):
                raise ValueError("horizontal 应为 true 或 false")
        elif element.tag == "WayPoint" and field == "spawn":
            if any(part.strip() not in _SPAWNS for part in value.split(",")):
                raise ValueError(f"无效的出生点类型：{value}")
        elif meta and field == "type" and value not in _TYPES:
            raise ValueError(f"无效的蓝图类型：{value}")
        elif meta and field == "class" and value not in ("Scout", "Attack", "Transport", "Undefined"):
            raise ValueError(f"无效的潜艇级别：{value}")
        elif meta and field == "name":
            value = validate_name(value)
        elif meta and field == "description" and len(value.encode("utf-16le")) > 1000:
            raise ValueError("蓝图描述最多 500 个字符")
        elif field in {"scale", "rotation", "spritedepth", "conditionpercentage"}:
            n = _number(value, key)
            if field == "scale" and n <= 0:
                raise ValueError("缩放比例应大于 0")
            if field in _ATTRIBUTE_LIMITS:
                low, high = _ATTRIBUTE_LIMITS[field]
                if not low <= n <= high:
                    label = "贴图深度" if field == "spritedepth" else "耐久度百分比"
                    raise ValueError(f"{label}应在 {low} 至 {high} 之间")
            value = str(n)
        elif kind == "wire" and field == "width":
            width = _number(value, "电线宽度")
            low, high = _COMPONENT_LIMITS[kind, field]
            if not low <= width <= high:
                raise ValueError(f"电线宽度应在 {low} 至 {high} 之间")
            value = str(width)
        elif field in _BOOLEAN_FIELDS.get(kind, ()):
            value = value.strip().lower()
            if value not in ("true", "false"):
                raise ValueError(f"{key} 应为 true 或 false")
        elif kind == "pump" and field in {"maxflow", "flowpercentage"}:
            value = str(_number(value, key))
        elif kind == "delaycomponent" and field == "delay":
            delay = _number(value, "信号延迟")
            low, high = _COMPONENT_LIMITS[kind, field]
            if not low <= delay <= high:
                raise ValueError(f"信号延迟应在 {low} 至 {high} 秒之间")
            value = str(delay)
        elif kind == "turret" and field == "shotsperburst":
            value = str(int(value))
        elif (kind, field) in _COMPONENT_LIMITS:
            seconds = _number(value, key)
            low, high = _COMPONENT_LIMITS[kind, field]
            if seconds < low:
                raise ValueError("等待时间不能为负数")
            if high is not None and seconds > high:
                raise ValueError(f"间隔不能超过 {high} 秒")
            value = str(seconds)
        elif kind == "turret" and field in {"rotationlimits", "barrelpos"}:
            parts = value.split(",")
            if len(parts) != 2:
                raise ValueError(f"{key} 需要两个逗号分隔的数值")
            a, b = (_number(n, key) for n in parts)
            if field == "rotationlimits" and (a > b or round(b - a, 9) > 360):
                raise ValueError("射界终点应在起点至起点加 360° 之间，跨越 0° 可用 315,405")
            value = _csv((a, b))
        elif kind == "turret" and field == "baserotation":
            value = str(_number(value, key))
        elif kind in _SWITCHES and field in {"ison", "isactive"}:
            value = value.lower()
            if value not in ("true", "false"):
                raise ValueError(f"{key} 应为 true 或 false")
            other = "IsActive" if field == "ison" else "IsOn"
            if other.lower() in seen and _get(element, other) != value:
                raise ValueError(f"{element.tag} 的 IsOn 与 IsActive 必须一致")
            if _get(element, other, None) is not None:
                _set(element, other, value)
        if not meta:
            key = _attribute_name(element, key, definition)
            needs_override_sync |= _changes_prefab_value(element, definition, field, value)
        _set(element, key, value)
    return needs_override_sync


def _panel_links(panel):
    for index, pin in enumerate(_children(panel, "input", "output")):
        for link in _children(pin, "link"):
            yield index, link


def _wire_ends(element):
    for panel in _children(element, "connectionpanel"):
        for _, link in _panel_links(panel):
            end = _get(link, "i")
            yield int(_get(link, "w", 0)), int(end) if end else None
        for wid in _ids(_get(panel, "disconnectedwires")):
            yield wid, None


def _require_wire_slot(n, pin):
    if len(pin["wires"]) >= pin["maxWires"]:
        raise ValueError(f"#{n} 的 {pin['name']} 端口已接满 {pin['maxWires']} 条线")


def _check_connection(first, last):
    if first["power"] != last["power"]:
        raise ValueError("供电端口与信号端口不能相连")
    if set(first["wires"]) & set(last["wires"]):
        raise ValueError("这两个端口已连接")


def _contents(element):
    for container in _children(element, "itemcontainer"):
        for stack in _slots(container):
            yield from stack


def _map_references(e, target):
    changed = False

    def mapped(ids):
        nonlocal changed
        new = [n for i in ids if (n := target(i)) is not None]
        if new != ids:
            changed = True
        return new

    old = links(e)
    new = mapped(old)
    if old != new:
        _write_links(e, new)
    fields = ("ladders", "gap") if e.tag == "WayPoint" else ()
    if e.tag == "LinkedSubmarine":
        fields = ("originallinkedto",)
    for key in fields:
        ref = int(_get(e, key, 0))
        if ref and (new_id := target(ref)) != ref:
            _set(e, key, new_id)
            changed = True
    for panel in _children(e, "connectionpanel"):
        old = _ids(_get(panel, "disconnectedwires"))
        new = mapped(old)
        if old != new:
            _set(panel, "disconnectedwires", _csv(new) or None)
        for pin in _children(panel, "input", "output"):
            for link in _children(pin, "link"):
                ref = int(_get(link, "w", 0))
                new_id = target(ref)
                if new_id != ref:
                    changed = True
                    if new_id is None:
                        pin.remove(link)
                    else:
                        _set(link, "w", new_id)
    for container in _children(e, "itemcontainer"):
        old = _slots(container)
        new = [mapped(stack) for stack in old]
        if old != new:
            _write_slots(container, new)
    if e.tag == "Hull":
        for flora in _children(e, "ballastflorabehavior"):
            for node in list(flora):
                if not isinstance(node.tag, str) or node.tag.lower() not in {"claimedtarget", "branch"}:
                    continue
                field = "id" if node.tag.lower() == "claimedtarget" else "claimed"
                ref = int(_get(node, field, -1))
                if ref > 0 and (new_id := target(ref)) != ref:
                    changed = True
                    if field == "id" and new_id is None:
                        flora.remove(node)
                    else:
                        _set(node, field, new_id)
    return changed


def _translate(e, dx, dy):
    if e.tag == "WayPoint" or (e.tag in {"Gap", "Hull"} and not _get(e, "rect")):
        for key, delta in (("x", dx), ("y", dy)):
            _set(e, key, _integer(int(_get(e, key)) + delta, key))
    else:
        x, y, w, h = _rect(_get(e, "rect"), prefab_size=e.tag == "Item")
        _set(e, "rect", _csv([_integer(x + dx, "x"), _integer(y + dy, "y"), w, h]))
    wire = _child(e, "wire")
    if points := _nodes(wire):
        _write_nodes(wire, [[x + dx, y + dy] for x, y in points])


def _identifiers(record, prefix=""):
    for field in ("items", "item", "identifiers", "tags", "identifier", "tag"):
        if text := _get(record, prefix + field):
            return {token.strip().lower() for token in text.split(",") if token.strip()}
    return set()


def _accept_rules(slot_def):
    return [
        dict(
            items=sorted(items),
            exclude=sorted(_identifiers(rule, "excluded")),
            variants=_get(rule, "allowvariants", "true").lower() == "true",
        )
        for rule in _children(slot_def, "containable")
        if (items := _identifiers(rule))
    ]


def _stack_limit(slot_def, container_def):
    limit = max(1, int(_get(container_def, "maxstacksize", 64)))
    if slot_def is not container_def:
        limit = int(_get(slot_def, "maxstacksize", limit))
    return min(MAX_STACK, max(0, limit))


def _item_limit(definition, portable):
    if portable:
        for field in ("maxstacksizeholdableorwearableinventory", "maxstacksizecharacterinventory"):
            if (bound := int(_get(definition, field, -1))) > 0:
                return bound
    return max(1, int(_get(definition, "maxstacksize", 1)))


def _quality(item, definition, prefab):
    default = _get(_child(definition, "quality"), "qualitylevel", 0)
    saved = _child(item, "quality") if _use_saved_values(item, prefab) else None
    return min(3, max(0, int(_get(saved, "qualitylevel", default))))


def _stack_condition(item, definition):
    percentage = _get(item, "conditionpercentage")
    if percentage:
        amount, full = float(percentage), 100
    else:
        full = float(_get(definition, "health", 100))
        amount = float(_get(item, "condition", full))
    if abs(amount - full) < 0.0001 * (abs(amount) + full):
        return "full"
    if abs(amount) < 0.0001:
        return "empty"
    return None


def _check_slot(item, slot, stack, catalog, container, slot_def, container_def, owner_def):
    ident = catalog.key("Item", _get(item, "identifier"))
    definition = _definition(item, catalog)
    tags = {tag.strip().lower() for source in (definition, item) for tag in _get(source, "tags").split(",")}
    keys = tags | {ident}
    rules = _accept_rules(slot_def)
    prefab = catalog.prefabs.get(ident, {})
    parent = prefab.get("variantOf", _get(definition, "variantof")).lower()
    for rule in rules:
        variant = rule["variants"] and parent in rule["items"]
        if (variant or not keys.isdisjoint(rule["items"])) and keys.isdisjoint(rule["exclude"]):
            break
    else:
        if rules:
            raise ValueError(f"第 {slot + 1} 个槽位（下标 {slot}）不接受 {ident} 的标识符或标签")
    quality = _quality(item, definition, prefab)
    if any(
        catalog.key("Item", _get(other, "identifier")) != ident
        or _quality(other, definition, prefab) != quality
        for other in stack
    ):
        raise ValueError(f"第 {slot + 1} 个槽位（下标 {slot}）已有不同种类或品质的物品")
    condition = _stack_condition(item, definition)
    if stack and (
        condition is None or any(_stack_condition(other, definition) != condition for other in stack)
    ):
        raise ValueError(f"第 {slot + 1} 个槽位只允许堆叠耐久度全部满值或全部为零的物品")

    holdables = _children(owner_def, "holdable", "meleeweapon", "throwable")
    portable = _child(owner_def, "wearable") is not None or (
        bool(holdables) and _get(holdables[0], "attachable").lower() != "true"
    )
    limit = _item_limit(definition, portable)
    if limit > 1:
        limit += max(0, int(_get(container, "extrastacksize", 0)))
    base = prefab.get("skinBase", ident)
    vanilla = getattr(catalog, "vanilla_stacks", {}).get(base)
    if vanilla is not None:
        limit = min(limit, _item_limit(vanilla, portable))
    return min(limit if condition is not None else 1, _stack_limit(slot_def, container_def))


@dataclass(frozen=True)
class Clipboard:
    entities: dict[int, ET.Element]
    selected: list[int]
    anchor: list[float]
    external_wires: list[int]
    packages: tuple[str, ...]


def _geometry_only(operations):
    return all(isinstance(op, dict) and op.get("op") in ("move", "transform") for op in operations)


def require_packages(root, names, previous=""):
    packages = [name.strip() for name in _get(root, "requiredcontentpackages").split(",") if name.strip()]
    known = {name.strip().casefold() for name in (*packages, *previous.split(","))}
    initial = len(packages)
    for name in names:
        name = (name or "").strip()
        if name and name.casefold() not in known:
            packages.append(name)
            known.add(name.casefold())
    if len(packages) > initial:
        _set(root, "requiredcontentpackages", ", ".join(packages))


class _Batch:
    def __init__(self, root, catalog, clipboard=None, *, copy_on_write=False, reserve_ids=True):
        self.root = root
        self.catalog = catalog
        self.wire_grid = None
        self.clipboard = clipboard
        self.pasted = []
        self.entities = {}
        self.circuit_owners = {}
        self._shared = {}
        for i, e in enumerate(root):
            if copy_on_write:
                self._shared[e] = i
            if raw := _get(e, "ID"):
                n = int(raw)
                if n in self.entities:
                    raise ValueError(f"蓝图存在重复 ID {n}")
                self._index(n, e)
        if reserve_ids:
            self._reserve_ids()
        self.created = []
        self.changed = set()
        self.override_changes = set()
        self.deleted = set()
        self.aliases = {}
        self.generation = None
        self.arrangements = []
        self.circuit_layouts = []

    def _index(self, n, element):
        self.entities[n] = element
        if element.tag == "Item" and _child(element, "circuitbox") is not None:
            self.circuit_owners.update((child, n) for child in _contents(element))

    def _detach(self, element):
        index = self._shared.pop(element, None)
        if index is None:
            return element
        clone = deepcopy(element)
        self.root[index] = clone
        if raw := _get(clone, "ID"):
            self.entities[int(raw)] = clone
        return clone

    def _writable(self, n):
        return self._detach(self.entities[n])

    def _reserve_ids(self):
        self.next_id = max(self.entities, default=0) + 1
        self.used = set(self.entities)
        if self.root.tag == "LinkedSubmarine":
            self.used.add(int(_get(self.root, "originalmyport", 0)))

        def reserve(n):
            self.used.add(n)
            return n

        for e in self.root:
            _map_references(e, reserve)

    def _allocate(self):
        for _ in range(MAX_ID):
            if self.next_id > MAX_ID:
                self.next_id = 1
            result = self.next_id
            self.next_id += 1
            if result not in self.used:
                self.used.add(result)
                return result
        raise ValueError("潜艇实体 ID 已用尽")

    def _resolve(self, value):
        if isinstance(value, str) and value in self.aliases:
            value = self.aliases[value]
        n = _integer(value, f"实体 ID 或别名 {value}")
        if n not in self.entities:
            raise ValueError(f"找不到实体 #{n}")
        return n

    def _selection(self, op):
        values = op["ids"] if "ids" in op else [op["id"]]
        if not isinstance(values, list) or not values:
            raise ValueError("请提供非空的实体 ID 列表")
        return list(dict.fromkeys(self._resolve(v) for v in values))

    def _register(self, n, element):
        _set(element, "ID", n)
        self._index(n, element)
        self.root.append(element)
        self.created.append(n)
        return n

    def add(self, op):
        kind = op.get("kind", "")
        identifier = op.get("identifier", "")
        if not isinstance(identifier, str) or not isinstance(kind, str):
            raise ValueError("kind 与 identifier 需要字符串")
        prefab = None
        definition = None
        if identifier:
            key = self.catalog.key(kind, identifier)
            prefab = self.catalog.prefabs.get(key)
            if not prefab:
                raise ValueError(f"找不到已启用的预制件 {identifier}")
            if kind and kind != prefab["kind"]:
                raise ValueError(f"{identifier} 属于 {prefab['kind']}，无法按 {kind} 放置")
            kind = prefab["kind"]
            definition = self.catalog.definitions[key]
        elif kind not in {"WayPoint", "Gap", "Hull"}:
            raise ValueError("请指定物品或结构的 identifier，或选择 Hull、Gap、WayPoint")

        e = ET.Element(kind)
        x, y = _integer(op.get("x", 0), "x"), _integer(op.get("y", 0), "y")
        if kind == "WayPoint":
            if "rect" in op:
                x, y = _rect(op["rect"])[:2]
            e.attrib.update(x=str(x), y=str(y), spawn="Path")
        else:
            width, height = (16, 64) if kind == "Gap" else (128, 128)
            if prefab:
                width, height = prefab["width"], prefab["height"]
            rect = _rect(op.get("rect", [x, y, width, height]))
            e.set("rect", _csv(rect))
            if kind == "Hull":
                e.attrib.update(water="0", RoomName="", Oxygen=str(rect[2] * rect[3]))
            elif prefab:
                e.attrib.update(
                    name=_get(definition, "name"),
                    identifier=prefab["identifier"],
                    Scale=str(prefab["scale"]),
                    SpriteDepth=str(prefab["depth"]),
                    SpriteColor=_csv(prefab["color"]),
                    Rotation="0",
                )
                if kind == "Structure":
                    e.set("TextureScale", _csv(prefab["textureScale"]))
                else:
                    e.attrib.update(Tags=prefab["tags"], conditionpercentage="100")
                    if prefab.get("isOverride"):
                        e.set("isoverride", "true")
                    for source in definition:
                        if (
                            isinstance(source.tag, str)
                            and source.tag.lower() not in _PREFAB_DATA
                            and source.tag.lower() != "lightcomponent"
                        ):
                            _component(e, source)
                    lights = prefab.get("lights", ())
                    for index, (source, _) in enumerate(item_lights(definition)):
                        _component(e, source, lights[index] if index < len(lights) else None)
                require_packages(self.root, [prefab.get("package")])
        attrs = op.get("attrs", {})
        if kind == "Item" and "turret" in prefab and attrs:
            proposed = ET.Element(e.tag, e.attrib)
            _attrs(proposed, attrs, definition=definition)
            self._turret_transform(e, proposed, definition, attrs)
            e.attrib.update(proposed.attrib)
        else:
            _attrs(e, attrs, definition=definition)
        if kind == "Gap" and not _get(e, "horizontal"):
            width, height = effective_rect(e, self.catalog)[2:]
            e.set("horizontal", str(width < height).lower())
        if kind == "Hull" and attrs:
            _resize_hull(e, rect, effective_rect(e, self.catalog), attrs)
        n = self._register(self._allocate(), e)
        door = _child(definition, "door")
        if door is not None:
            gap_id = self.add(
                {
                    "kind": "Gap",
                    "rect": effective_rect(e, self.catalog),
                    "attrs": {
                        "horizontal": _get(door, "horizontal").lower() != "true",
                        "Layer": _get(e, "Layer"),
                    },
                }
            )
            _write_links(e, [gap_id])
        return n

    def generate(self, op):
        from auto_layout import Generation

        if self.generation is None:
            self.generation = Generation()
        self.generation.run(self, op)

    def _expand(self, selection, *, inventory=True):
        result = list(selection)
        seen = set(selection)
        gaps = {n for n in selection if self.entities[n].tag == "Gap"}
        if gaps:
            for n, e in self.entities.items():
                if n not in seen and linked_gap(e, self.catalog, self.entities) in gaps:
                    seen.add(n)
                    result.append(n)
        for n in result:
            e = self.entities[n]
            gap = linked_gap(e, self.catalog, self.entities)
            related = [] if gap is None else [gap]
            if inventory:
                related.extend(_contents(e))
            for child in related:
                if child not in seen and child in self.entities:
                    seen.add(child)
                    result.append(child)
        return result

    def _shift_wires(self, moved, dx, dy):
        if not dx and not dy:
            return
        adjustments = defaultdict(list)
        for n in moved:
            e = self.entities[n]
            for wid, end in _wire_ends(e):
                if wid not in moved and wid in self.entities:
                    adjustments[wid].append((e, end))
        missing = {wid for wid, ends in adjustments.items() if len(ends) == 1 and ends[0][1] is None}
        if missing:
            for n, e in self.entities.items():
                if n not in moved:
                    for wid, end in _wire_ends(e):
                        if wid in missing and end in (0, 1):
                            adjustments[wid][0] = (adjustments[wid][0][0], 1 - end)
        for wid, ends in adjustments.items():
            wire = _child(self.entities[wid], "wire")
            nodes = _nodes(wire)
            if not nodes:
                continue
            if len(ends) > 1:
                nodes = [[x + dx, y + dy] for x, y in nodes]
            else:
                device, end = ends[0]
                if end is None:
                    center = _center(effective_rect(device, self.catalog))
                    end = int(dist(center, nodes[-1]) < dist(center, nodes[0]))
                if len(nodes) == 1:
                    nodes.append(nodes[0].copy())
                point = nodes[-1 if end else 0]
                point[0] += dx
                point[1] += dy
            _write_nodes(_child(self._writable(wid), "wire"), nodes)
            self.changed.add(wid)

    def move(self, op):
        dx, dy = _integer(op.get("dx", 0), "dx"), _integer(op.get("dy", 0), "dy")
        moved = set(self._expand(self._selection(op)))
        self._shift_wires(moved, dx, dy)
        for n in moved:
            _translate(self._writable(n), dx, dy)
            self.changed.add(n)

    def _instance(self, e, name, index=0):
        if not isinstance(name, str) or not name:
            raise ValueError("请提供组件名称")
        index = _integer(index, "组件下标")
        name = name.lower()
        saved = _children(e, name)
        if index < 0:
            raise ValueError("组件下标从 0 开始")
        if index < len(saved):
            return saved[index]
        choices = _component_defs(_definition(e, self.catalog), name) if e.tag == "Item" else []
        if name in _PREFAB_DATA or index >= len(choices):
            raise ValueError(f"#{_get(e, 'ID')} 找不到组件 {name}[{index}]")
        lights = (
            self.catalog.prefabs[self.catalog.key("Item", _get(e, "identifier"))].get("lights", ())
            if name == "lightcomponent"
            else ()
        )
        for source in choices[len(saved) : index + 1]:
            saved.append(_component(e, source, lights[len(saved)] if len(saved) < len(lights) else None))
        return saved[index]

    def _turret_transform(self, item, proposed, definition, attrs):
        keys = {k.lower() for k in attrs}
        if not keys.intersection(("rotation", "flippedx", "flippedy")):
            return
        source = _child(definition, "turret")
        if source is None:
            return
        turret = _child(item, "turret")
        changed = []
        for axis in ("x", "y"):
            field = "flipped" + axis
            if field not in keys:
                continue
            before = _get(item, field).lower() in ("1", "true")
            after = _get(proposed, field).lower() in ("1", "true")
            if before != after:
                changed.append(axis)
        if changed:
            if turret is None:
                turret = self._instance(item, "Turret")
            limits = _vector(_get(turret, "rotationlimits", _get(source, "rotationlimits")))
            angle = _number(_get(turret, "baserotation", _get(item, "rotation", 0)), "底座角度")
            for axis in changed:
                if _get(definition, "canflip" + axis, "true").lower() == "false":
                    raise ValueError("此炮塔不支持该方向的翻转")
                angle = -angle if axis == "x" else 180 + angle
                if not _full_turn(limits):
                    origin = 180 if axis == "x" else 0
                    start, end = origin - limits[1], origin - limits[0]
                    shift = -360 * min(0, floor(start / 360))
                    limits = [round(start + shift, 9), round(end + shift, 9)]
                    _set(turret, "RotationLimits", _csv(_number(v, "射界") for v in limits))
            can_rotate = _get(definition, "allowrotatingineditor", "true").lower() != "false"
            if "rotation" not in keys and can_rotate:
                _set(proposed, "Rotation", _number(round((angle + 180) % 360 - 180, 9), "底座角度"))
        if ("rotation" in keys or changed) and _get(turret, "baserotation", None) is not None:
            _set(turret, "BaseRotation", _get(proposed, "rotation", 0))

    def transform(self, op):
        from selection_transform import transform

        transform(self, op)

    def arrange(self, op):
        from arrangement import arrange

        self.arrangements.append(arrange(self, op))

    def mirror(self, op):
        from arrangement import mirror

        created, report = mirror(self, op)
        self.arrangements.append(report)
        return created

    def arrange_circuit(self, op):
        from circuit_layout import arrange_circuit

        self.circuit_layouts.append(arrange_circuit(self, op))

    def circuit(self, op):
        from circuit_box import Circuit

        return Circuit(self, op["id"]).edit(op)

    def set(self, op, *, move_dependents=True):
        if "ids" in op:
            fields = {key: value for key, value in op.items() if key != "ids"}
            for target in self._selection(op):
                self.set(dict(fields, id=target), move_dependents=move_dependents)
            return
        n = self._resolve(op["id"])
        owner = self.circuit_owners.get(n)
        if owner is not None and _circuit_locked(self.entities[owner], self.catalog):
            raise ValueError(f"#{n} 所在的电路盒已锁定")
        e = self._writable(n)
        definition = _definition(e, self.catalog) if e.tag in {"Item", "Structure"} else None
        if "component" in op:
            index = _integer(op.get("index", 0), "组件下标")
            component = self._instance(e, op["component"], index)
            if "group" in op:
                group = _integer(op["group"], "分组下标")
                groups = _children(component, "powergroup")
                if component.tag.lower() != "powerdistributor" or group < 0 or group >= len(groups):
                    raise ValueError("找不到指定的配电分组")
                values = op["attrs"]
                if not isinstance(values, dict) or not values or set(values) - {"name", "ratio"}:
                    raise ValueError("配电分组可调整名称或比例")
                if "ratio" in values and not 0 <= _number(values["ratio"], "分配比例") <= 1:
                    raise ValueError("分配比例范围为 0 到 1")
                _attrs(groups[group], values)
                self.changed.add(n)
                return
            choices = _component_defs(definition, component.tag.lower())
            source = choices[index] if index < len(choices) else None
            resets = {}
            if e.tag == "Item" and not _use_saved_values(
                e, self.catalog.prefabs.get(self.catalog.key("Item", _get(e, "identifier")), {})
            ):
                resets = prefab_resets(component, source)
            sync = _attrs(component, op["attrs"], definition=source)
            sync |= any(_key(component, field) in resets for field in op["attrs"])
            if component.tag.lower() == "turret" and any(k.lower() == "baserotation" for k in op["attrs"]):
                _set(e, "Rotation", _get(component, "baserotation"))
        else:
            if "index" in op:
                raise ValueError("指定组件下标时需要提供 component")
            proposed = ET.Element(e.tag, e.attrib)
            sync = _attrs(proposed, op["attrs"], definition=definition)
            if e.tag == "Item":
                self._turret_transform(e, proposed, definition, op["attrs"])
            old = effective_rect(e, self.catalog)
            new = effective_rect(proposed, self.catalog, editing_scale=sync)
            if e.tag == "Hull":
                _resize_hull(proposed, old, new, op["attrs"])
            if e.tag == "Gap" and not any(k.lower() == "horizontal" for k in op["attrs"]):
                if (old[2] < old[3] and new[2] > new[3]) or (old[2] > old[3] and new[2] < new[3]):
                    _set(proposed, "horizontal", str(new[3] > new[2]).lower())
            gap = linked_gap(e, self.catalog, self.entities)
            if move_dependents and e.tag == "Gap" and old != new and old[2:] == new[2:]:
                self.move({"ids": [n], "dx": new[0] - old[0], "dy": new[1] - old[1]})
            if move_dependents and e.tag == "Item" and old != new:
                x, y = _center(old)
                nx, ny = _center(new)
                if (x, y) != (nx, ny):
                    self.move({"ids": [n], "dx": nx - x, "dy": ny - y})
                if gap is not None and old[2:] != new[2:]:
                    _attrs(self._writable(gap), {"rect": new})
                    self.changed.add(gap)
            if gap is not None and _get(e, "Layer") != _get(proposed, "Layer"):
                _set(self._writable(gap), "Layer", _get(proposed, "Layer"))
                self.changed.add(gap)
            e.attrib.update(proposed.attrib)
        if sync and e.tag == "Item":
            prefab = self.catalog.prefabs[self.catalog.key("Item", _get(e, "identifier"))]
            if not _use_saved_values(e, prefab):
                _set(e, "isoverride", "true" if prefab.get("isOverride") else None)
                self.override_changes.add(n)
        self.changed.add(n)

    def meta(self, op):
        _attrs(self.root, op["attrs"], meta=True)

    def skin(self, op):
        n = self._resolve(op["id"])
        entity = self._writable(n)
        if entity.tag not in ("Item", "Structure"):
            raise ValueError("只有物品和结构可更换贴图")
        old_key = self.catalog.key(entity.tag, _get(entity, "identifier"))
        old = self.catalog.prefabs.get(old_key, {})
        original = old.get("skinBase", old_key)
        if not original:
            raise ValueError("独立贴图没有原始外观。可直接删除或换成其他装饰。")
        key = op["key"]
        if key is not None:
            replacement = self.catalog.prefabs.get(key, {})
            if replacement.get("skinBase") != original or entity.tag != replacement.get("kind"):
                raise ValueError("这张贴图与选中部件不匹配。请以 " + original + " 为基础重新导入。")
        else:
            if not old.get("skinBase"):
                raise ValueError("该部件已经使用原始贴图")
            replacement = self.catalog.prefabs[original]
        _set(entity, "identifier", replacement["identifier"])
        if entity.tag == "Item":
            _set(entity, "isoverride", "true" if replacement.get("isOverride") else None)
        self.changed.add(n)

    def _pin(self, address, *, require_space=True):
        if not isinstance(address, (list, tuple)) or len(address) != 2:
            raise ValueError("端口应为 [实体 ID, 端口名称]")
        n, name = self._resolve(address[0]), address[1]
        e = self.entities[n]
        if e.tag != "Item" or not isinstance(name, str):
            raise ValueError(f"#{n} 需要有效的物品端口")
        pins = list(_pin_records(e, self.catalog))
        index = next((i for i, p in enumerate(pins) if p["name"].lower() == name.lower()), None)
        if index is None:
            index = next(
                (i for i, p in enumerate(pins) if name.lower() in map(str.lower, p["aliases"])), None
            )
        if index is None:
            raise ValueError(f"#{n} 没有端口 {name}，可用端口：{_csv(p['name'] for p in pins) or '无'}")
        pin = pins[index]
        if require_space:
            _require_wire_slot(n, pin)
        return n, index, pin

    def _saved_pin(self, n, index):
        e = self._writable(n)
        panel = self._instance(e, "ConnectionPanel")
        saved = _children(panel, "input", "output")
        if index >= len(saved):
            for p in list(_pin_records(e, self.catalog))[len(saved) :]:
                saved.append(ET.SubElement(panel, p["direction"], name=p["name"]))
        return saved[index]

    def _wire_anchor(self, n, pin, parents):
        def nodes_for(wire):
            if wire not in parents:
                return _nodes(_child(self.entities.get(wire), "wire"))

        if self.wire_grid is None:
            self.wire_grid = wire_grid(
                _nodes(component) for number, e in self.entities.items()
                if number not in parents and (component := _child(e, "wire")) is not None
            )
        element = self.entities[n]
        key = self.catalog.key("Item", _get(element, "identifier"))
        door = door_axis(element, self.catalog.prefabs.get(key, {}))
        anchor, by_pin = wire_anchors(
            effective_rect(element, self.catalog), _pin_records(element, self.catalog), self.wire_grid, door, nodes_for
        )
        return by_pin.get(pin["name"], anchor)

    def connect(self, op):
        a, start, first = self._pin(op["from"])
        b, finish, last = self._pin(op["to"])
        parents = self._parents()
        if a in parents or b in parents:
            raise ValueError("请先从容器中取出设备再接线")
        if (a, start) == (b, finish):
            raise ValueError("请选择两个不同的接线端口")
        _check_connection(first, last)
        identifier = op.get("wire", "redwire")
        if not isinstance(identifier, str):
            raise ValueError("wire 需要电线的物品标识符")
        definition = self.catalog.definitions.get(self.catalog.key("Item", identifier))
        if _child(definition, "wire") is None or _child(definition, "dockingport") is not None:
            raise ValueError(f"{identifier} 不是可用的电线")
        ends = [] if "nodes" in op else [self._wire_anchor(a, first, parents), self._wire_anchor(b, last, parents)]
        points = _route_points(op, ends)
        wire = self.add({"kind": "Item", "identifier": identifier, "attrs": op.get("attrs", {})})
        _write_nodes(_child(self.entities[wire], "wire"), points)
        if "wireAttrs" in op:
            self.set(dict(id=wire, component="Wire", attrs=op["wireAttrs"]))
        for i, (n, index) in enumerate(((a, start), (b, finish))):
            ET.SubElement(self._saved_pin(n, index), "link", w=str(wire), i=str(i))
        self.changed.update((a, b))
        return wire

    def rewire(self, op):
        wire = self._resolve(op["id"])
        element = self.entities[wire]
        nodes = _nodes(_child(element, "wire"))
        if not nodes or _child(element, "dockingport") is not None:
            raise ValueError(f"#{wire} 不是可手动改接的电线")
        a, start, source = self._pin(op["from"], require_space=False)
        b, finish, destination = self._pin(op["to"])
        if wire not in source["wires"]:
            raise ValueError(f"电线 #{wire} 没有连接到 #{a} 的 {source['name']} 端口")
        if wire in destination["wires"]:
            raise ValueError(f"电线 #{wire} 已连接到该端口")
        parents = self._parents()
        if any(n in parents for n in (wire, a, b)):
            raise ValueError("请先从容器中取出设备和电线再接线")

        panel = _child(self._writable(a), "connectionpanel")
        old = _children(panel, "input", "output")[start]
        moving = _children(old, "link")[source["wires"].index(wire)]
        other, fixed = None, None
        for n, device in self.entities.items():
            for i, link in _panel_links(_child(device, "connectionpanel")):
                if link is moving or int(_get(link, "w", 0)) != wire:
                    continue
                if other is not None:
                    raise ValueError(f"电线 #{wire} 连接了超过两个端口")
                pins = list(_pin_records(device, self.catalog))
                if i >= len(pins) or n in parents:
                    raise ValueError(f"电线 #{wire} 的另一端不可用")
                _check_connection(pins[i], destination)
                other, fixed = link, n
        if other is None and source["power"] != destination["power"]:
            raise ValueError("供电端口与信号端口不能相连")

        end = _get(moving, "i")
        opposite = _get(other, "i")
        if end not in ("", "0", "1") or opposite not in ("", "0", "1") or (end and end == opposite):
            raise ValueError(f"电线 #{wire} 的两端编号有误")
        if end or opposite:
            index = int(end) if end else 1 - int(opposite)
        else:
            center = _center(effective_rect(self.entities[a], self.catalog))
            costs = [dist(center, nodes[0]), dist(center, nodes[-1])]
            if other is not None:
                fixed_center = _center(effective_rect(self.entities[fixed], self.catalog))
                costs[0] += dist(fixed_center, nodes[-1])
                costs[1] += dist(fixed_center, nodes[0])
            index = int(costs[1] < costs[0])

        if a != b:
            point = self._wire_anchor(b, destination, parents)
            if len(nodes) == 1:
                nodes.append(nodes[0].copy())
            nodes[-1 if index else 0] = point
            if len(nodes) == 2 and nodes[0] == nodes[1]:
                nodes.pop()
            _write_nodes(_child(self._writable(wire), "wire"), nodes)
            self.changed.add(wire)
        if other is not None and not opposite:
            panel = _child(self._writable(fixed), "connectionpanel")
            other = next(
                link for _, link in _panel_links(panel) if link is not moving and int(_get(link, "w", 0)) == wire
            )
            _set(other, "i", 1 - index)
            self.changed.add(fixed)
        _set(moving, "i", index)
        old.remove(moving)
        self._saved_pin(b, finish).append(moving)
        self.changed.update((a, b))

    def route(self, op):
        parents = self._parents()
        if not any(k in op for k in ("nodes","via","attrs","wireAttrs")):
            raise ValueError("请指定电线节点、折点或线路属性")
        for n in self._selection(op):
            element = self._writable(n)
            wire = _child(element, "wire")
            if wire is None:
                raise ValueError(f"#{n} 不是电线")
            if _child(element, "dockingport") is not None:
                raise ValueError("对接口中的 Wire 组件不用于手动布线")
            if n in parents:
                raise ValueError("容器内的电线不能用于舱内布线")
            if "nodes" in op or "via" in op:
                _write_nodes(wire, _route_points(op, [] if "nodes" in op else _nodes(wire)))
            if "attrs" in op:
                self.set(dict(id=n, attrs=op["attrs"]))
            if "wireAttrs" in op:
                self.set(dict(id=n, component="Wire", attrs=op["wireAttrs"]))
            self.changed.add(n)

    def link(self, op):
        a, b = self._resolve(op["from"]), self._resolve(op["to"])
        if a == b:
            raise ValueError("实体不能关联自身")
        remove = op.get("remove", False)
        ea, eb = self.entities[a], self.entities[b]
        kinds = {ea.tag, eb.tag}
        if "WayPoint" in kinds and len(kinds) != 1:
            if eb.tag == "WayPoint":
                a, b, ea, eb = b, a, eb, ea
            if eb.tag == "Gap":
                field = "gap"
            elif eb.tag == "Item" and (
                _child(eb, "ladder") is not None
                or _child(_definition(eb, self.catalog), "ladder") is not None
            ):
                field = "ladders"
            else:
                raise ValueError("路径点可关联其他路径点、梯子或间隙")
            if not remove or _get(ea, field) == str(b):
                _set(self._writable(a), field, None if remove else b)
                self.changed.add(a)
            return
        if ea.tag == eb.tag and ea.tag in {"WayPoint", "Hull", "Item"}:
            pairs = ((a, b), (b, a))
        elif "Item" in kinds and ("Structure" in kinds or "Gap" in kinds):
            pairs = [(a, b) if ea.tag == "Item" else (b, a)]
        else:
            raise ValueError(f"游戏不保存 {ea.tag} 和 {eb.tag} 之间的关联")
        for src, dst in pairs:
            e = self.entities[src]
            targets = links(e)
            if remove and dst in targets:
                targets.remove(dst)
            elif not remove and dst not in targets:
                targets.append(dst)
            else:
                continue
            _write_links(self._writable(src), targets)
            self.changed.add(src)

    def _parents(self):
        return {child: n for n, e in self.entities.items() for child in _contents(e)}

    def _inventory_source(self, op):
        child = self._resolve(op["id"])
        item = self.entities[child]
        if item.tag != "Item":
            raise ValueError("只有物品可以放进容器")
        destination = op["container"]
        parents = self._parents()
        owner = parents.get(child)
        if owner is not None and _child(self.entities[owner], "circuitbox") is not None:
            raise ValueError("请在电路盒内移除元件或断开电线")
        if destination is not None:
            seen = {child}
            ancestor = self._resolve(destination)
            while ancestor is not None:
                if ancestor in seen:
                    raise ValueError("物品不能装进自身或其子容器")
                seen.add(ancestor)
                ancestor = parents.get(ancestor)
            if any(_wire_ends(item)) or _nodes(_child(item, "wire")):
                raise ValueError("请先断开物品上的电线")
        return child, owner

    def _slot(self, op, child=None, *, in_box=False):
        if child is None:
            identifier = op.get("identifier")
            if not isinstance(identifier, str) or not identifier.strip():
                raise ValueError("请指定物品标识符 identifier")
            key = self.catalog.key("Item", identifier)
            prefab = self.catalog.prefabs.get(key)
            if not prefab or prefab["kind"] != "Item":
                raise ValueError(f"找不到已启用的物品 {identifier}")
            item = ET.Element("Item", identifier=key, Tags=prefab["tags"], conditionpercentage="100")
        else:
            item = self.entities[child]
        dest = self._resolve(op.get("container"))
        container = self.entities[dest]
        if not in_box and _child(container, "circuitbox") is not None:
            raise ValueError("请在电路盒内添加元件")
        index = _integer(op.get("index", 0), "容器下标")
        owner_def = _definition(container, self.catalog)
        saved = _children(container, "itemcontainer")
        defs = _children(owner_def, "itemcontainer")
        if not 0 <= index < max(len(saved), len(defs)):
            raise ValueError(f"#{dest} 找不到容器组件 ItemContainer[{index}]")
        target = saved[index] if index < len(saved) else None
        container_def = defs[index] if index < len(defs) else None
        slot_defs = _slot_defs(container_def)
        slots = _slots(target)
        capacity = len(slot_defs) if container_def is not None else len(slots)
        slot = _integer(op.get("slot"), "槽位")
        if not 0 <= slot < capacity:
            raise ValueError(f"容器 #{dest} 有 {capacity} 个槽位，下标从 0 开始")
        ids = slots[slot] if slot < len(slots) else []
        stack = [self.entities[self._resolve(member)] for member in ids if member != child]
        limit = _check_slot(
            item,
            slot,
            stack,
            self.catalog,
            target if target is not None else container_def,
            slot_defs[slot] if slot_defs else None,
            container_def,
            owner_def,
        )
        return dict(
            container=dest,
            index=index,
            slot=slot,
            capacity=capacity,
            limit=limit,
            used=len(ids),
            remaining=max(0, limit - len(ids)),
            alreadyContained=child in ids,
        )

    def _put(self, place, children):
        dest = place["container"]
        container = self._writable(dest)
        target = self._instance(container, "ItemContainer", place["index"])
        slots = _slots(target)
        slots.extend([] for _ in range(place["capacity"] - len(slots)))
        slots[place["slot"]].extend(children)
        _write_slots(target, slots)
        self.changed.add(dest)
        for child in children:
            holdable = _child(self._writable(child), "holdable")
            if _get(holdable, "attached").lower() == "true":
                _set(holdable, "Attached", "false")
        x, y = _center(effective_rect(self.entities[children[0]], self.catalog))
        cx, cy = _center(effective_rect(container, self.catalog))
        self.move({"ids": children, "dx": cx - x, "dy": cy - y})

    def stock(self, op):
        count = _integer(op["count"], "放入数量")
        if count < 1:
            raise ValueError("放入数量至少为 1")
        place = self._slot(op)
        if count > place["remaining"]:
            raise ValueError(
                f"第 {place['slot'] + 1} 个槽位的堆叠上限为 {place['limit']}，"
                f"已有 {place['used']} 件，还可放入 {place['remaining']} 件"
            )
        children = [self.add({"kind": "Item", "identifier": op["identifier"]}) for _ in range(count)]
        self._put(place, children)

    def contain(self, op):
        child, owner = self._inventory_source(op)
        if op["container"] is not None:
            place = self._slot(op, child)
            if place["alreadyContained"]:
                return
            if not place["remaining"]:
                raise ValueError(f"第 {place['slot'] + 1} 个槽位的物品已达到堆叠上限 {place['limit']}")
        if owner is not None:
            for source in _children(self._writable(owner), "itemcontainer"):
                slots = _slots(source)
                if any(child in stack for stack in slots):
                    _write_slots(source, [[v for v in stack if v != child] for stack in slots])
                    self.changed.add(owner)
        if op["container"] is not None:
            self._put(place, [child])
        elif owner is None:
            raise ValueError(f"物品 #{child} 当前不在容器内")

    def remove(self, op):
        targets = set(self._expand(self._selection(op), inventory=op.get("cascade") is True))
        for n in list(targets):
            e = self.entities[n]
            if any(child in self.entities and child not in targets for child in _contents(e)):
                raise ValueError(f"#{n} 内仍有物品，请先取出，或明确设置 cascade=true 一并删除")
            targets.update(
                wid
                for wid, _ in _wire_ends(e)
                if wid in self.entities and _child(self.entities[wid], "wire") is not None
            )
        for parent, e in self.entities.items():
            if parent in targets:
                continue
            if _child(e, "circuitbox") is not None and targets.intersection(_contents(e)):
                raise ValueError(f"请在电路盒 #{parent} 内移除元件或断开电线")
        for n in sorted(targets):
            self.root.remove(self.entities.pop(n))
        self.deleted.update(targets)
        if self.root.tag == "LinkedSubmarine" and int(_get(self.root, "originalmyport", 0)) in targets:
            _set(self.root, "originalmyport", None)

        def keep(ref):
            return None if ref in targets else ref

        def probe(ref):
            nonlocal affected
            if ref in targets:
                affected = True
            return ref

        for i, e in enumerate(self.root):
            if e in self._shared:
                self._shared[e] = i
                affected = False
                _map_references(e, probe)
                if not affected:
                    continue
                e = self._detach(e)
            if _map_references(e, keep) and _get(e, "ID"):
                self.changed.add(int(_get(e, "ID")))

    def _copy_group(self, source, *, clipboard=False):
        selection = self._expand(source)
        chosen = set(selection)
        ends = defaultdict(list)
        for n, e in self.entities.items():
            for wire, _ in _wire_ends(e):
                ends[wire].append(n)
        external = set()
        for wire, terminals in ends.items():
            if all(n in chosen for n in terminals):
                if wire in chosen:
                    continue
                if len(terminals) >= 2 and wire in self.entities:
                    selection.append(wire)
                    continue
            elif wire in chosen and not clipboard:
                raise ValueError(f"复制电线 #{wire} 时请同时选中两端设备")
            if wire in chosen or any(n in chosen for n in terminals):
                external.add(wire)
        entities = {n: self.entities[n] for n in selection if n not in external}
        selected = [n for n in source if n in entities]
        if not selected:
            raise ValueError("复制电线时请同时选中两端设备")
        return entities, selected, sorted(external)

    def _clone_group(self, entities, selected, dx, dy):
        copies = {n: self._allocate() for n in entities}
        clones = {}
        for n, original in entities.items():
            clone = deepcopy(original)
            _map_references(clone, copies.get)
            for component in clone:
                if isinstance(component.tag, str) and (field := _CAMPAIGN_IDS.get(component.tag.lower())):
                    _set(component, field, None)
            _translate(clone, dx, dy)
            clones[copies[n]] = clone
        for n, clone in clones.items():
            self._register(n, clone)
        self.pasted.extend(copies[n] for n in selected)
        return copies[selected[0]] if len(selected) == 1 else None

    def duplicate(self, op):
        entities, selected, _ = self._copy_group(self._selection(op))
        dx, dy = _integer(op.get("dx", 16), "dx"), _integer(op.get("dy", -16), "dy")
        return self._clone_group(entities, selected, dx, dy)

    def paste(self, op):
        clip = self.clipboard
        if clip is None:
            raise ValueError("剪贴板中没有可粘贴的蓝图对象")
        dx = dy = 0
        if "x" in op or "y" in op:
            dx = floor(_number(op["x"], "x") - clip.anchor[0] + 0.5)
            dy = floor(_number(op["y"], "y") - clip.anchor[1] + 0.5)
        result = self._clone_group(clip.entities, clip.selected, dx, dy)
        require_packages(self.root, (*clip.packages, *_entity_packages(clip.entities, self.catalog)))
        return result


_OPERATIONS = {
    name: getattr(_Batch, name)
    for name in (
        "add",
        "generate",
        "move",
        "transform",
        "arrange",
        "mirror",
        "arrange_circuit",
        "circuit",
        "set",
        "meta",
        "connect",
        "rewire",
        "route",
        "link",
        "contain",
        "stock",
        "remove",
        "duplicate",
        "paste",
        "skin",
    )
}


def slot_capacity(root: ET.Element, catalog, args: dict) -> dict:
    if ("id" in args) == ("identifier" in args):
        raise ValueError("请指定物品标识符 identifier 或现有物品 ID，两者选一")
    if args.get("container") is None:
        raise ValueError("请指定目标容器 ID")
    batch = _Batch(root, catalog)
    child = batch._inventory_source(args)[0] if "id" in args else None
    return batch._slot(args, child)


def copy_selection(root: ET.Element, catalog, ids: list[int]) -> Clipboard:
    batch = _Batch(root, catalog)
    source = batch._selection({"ids": ids})
    entities, selected, external = batch._copy_group(source, clipboard=True)
    contents = {n for e in entities.values() for n in _contents(e)}
    rects = [
        effective_rect(entities[n], catalog)
        for n in selected
        if n not in contents and not _nodes(_child(entities[n], "wire"))
    ]
    if not rects:
        rects = [[x, y, 0, 0] for n in selected for x, y in _nodes(_child(entities[n], "wire"))]
    left = min(r[0] for r in rects)
    right = max(r[0] + r[2] for r in rects)
    top = max(r[1] for r in rects)
    bottom = min(r[1] - r[3] for r in rects)
    anchor = [(left + right) / 2, (top + bottom) / 2]
    return make_clipboard(deepcopy(entities), selected, anchor, external, catalog)


def make_clipboard(entities, selected, anchor, external, catalog):
    local = {n: n for n in entities}
    for e in entities.values():
        _map_references(e, local.get)
    return Clipboard(entities, selected, anchor, external, _entity_packages(entities, catalog))


def _entity_packages(entities, catalog):
    packages = []
    for e in entities.values():
        if e.tag in ("Item", "Structure"):
            key = catalog.key(e.tag, _get(e, "identifier"))
            prefab = catalog.prefabs.get(key, {})
            if base := prefab.get("skinBase"):
                prefab = catalog.prefabs[base]
            if package := prefab.get("package"):
                packages.append(package)
    return tuple(dict.fromkeys(packages))


def apply(
    root: ET.Element, catalog, operations: list[dict], *, clipboard: Clipboard | None = None, copy_on_write=False,
    grid=None,
) -> dict:
    if not isinstance(operations, list) or not operations:
        raise ValueError("请提供非空的编辑操作列表")
    batch = _Batch(root, catalog, clipboard, copy_on_write=copy_on_write, reserve_ids=not _geometry_only(operations))
    batch.wire_grid = grid
    for index, op in enumerate(operations, 1):
        if not isinstance(op, dict) or not isinstance(op.get("op"), str) or op["op"] not in _OPERATIONS:
            raise ValueError(f"第 {index} 步未指定有效的编辑操作")
        action = op["op"]
        try:
            created = _OPERATIONS[action](batch, op)
            if "as" in op:
                alias = op["as"]
                if created is None:
                    raise ValueError("仅新增、接线或复制单个对象时可设置别名")
                if not isinstance(alias, str) or not alias.strip() or alias.strip().isdecimal():
                    raise ValueError("别名需要非空且非纯数字的字符串")
                if alias in batch.aliases:
                    raise ValueError(f"别名 {alias} 已被使用")
                batch.aliases[alias] = created
        except KeyError as exc:
            raise ValueError(f"第 {index} 步 {action} 缺少字段或引用 {exc}") from None
        except ValueError as exc:
            raise ValueError(f"第 {index} 步 {action}：{exc}") from None
    result = {
        "created": [n for n in batch.created if n not in batch.deleted],
        "changed": sorted(batch.changed.difference(batch.deleted, batch.created)),
        "deleted": sorted(batch.deleted.difference(batch.created)),
        "aliases": {key: n for key, n in batch.aliases.items() if n not in batch.deleted},
    }
    if overrides := batch.override_changes.difference(batch.deleted):
        result["overrideChanges"] = sorted(overrides)
    if batch.pasted:
        result["pasted"] = [n for n in batch.pasted if n not in batch.deleted]
    if batch.generation is not None:
        result["generation"] = batch.generation.report(batch)
    if batch.arrangements:
        result["arrangements"] = batch.arrangements
    if batch.circuit_layouts:
        result["circuitLayouts"] = batch.circuit_layouts
    return result
