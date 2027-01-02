from copy import deepcopy
from dataclasses import dataclass
from math import dist, trunc
from xml.etree import ElementTree as ET

import edits
from blueprint import kind_of
from scene import center, numbers, union


_ATTACHMENT = {
    "pos", "linkedto", "originallinkedto", "location", "worldpos", "posrelativetomainsub", "purchasedlostshuttle",
}
_OMIT = _ATTACHMENT | {"id", "filepath", "originalmyport", "previewimage"}


def _copy(source, tag):
    root = deepcopy(source)
    root.tag = tag
    root.tail = None
    root.attrib = {k: v for k, v in root.attrib.items() if k.lower() not in _OMIT}
    ids = {int(edits._get(item, "ID", 0)) for item in root}
    for item in edits._children(root, "item", "structure", "hull"):
        linked = edits.links(item)
        if not ids.issuperset(linked):
            edits._write_links(item, [n for n in linked if n in ids])
    return root


def standalone(child: ET.Element) -> ET.Element:
    if child.tag != "LinkedSubmarine" or not any(isinstance(e.tag, str) for e in child):
        raise ValueError("关联艇中没有可导出的蓝图。")
    root = _copy(child, "Submarine")
    for nested in root.iter("LinkedSubmarine"):
        edits._set(nested, "filepath", None)
    return root


@dataclass
class _Port:
    id: int
    identifier: str
    position: list[float]
    horizontal: bool
    direction: str

    def fits(self, other):
        return self.horizontal == other.horizontal and (self.direction == "none" or self.direction != other.direction)


def _ports(root, catalog):
    for item in root.findall("Item"):
        key = catalog.key("Item", edits._get(item, "identifier"))
        definition = catalog.definitions.get(key)
        default = edits._child(definition, "dockingport")
        if definition is not None and default is None:
            continue
        use_saved = definition is None or edits._use_saved_values(item, catalog.prefabs.get(key, {}))
        saved = edits._child(item, "dockingport") if use_saved else None
        if saved is None and default is None:
            continue
        horizontal = edits._get(saved, "IsHorizontal", edits._get(default, "IsHorizontal", "true"))
        direction = edits._get(saved, "ForceDockingDirection", edits._get(default, "ForceDockingDirection", "None"))
        yield _Port(
            int(edits._get(item, "ID")), key,
            center(edits.effective_rect(item, catalog)),
            horizontal.strip().lower() in ("true", "1"), direction.strip().lower(),
        )


def _default_port(old, main, replacement, catalog, options):
    original = int(edits._get(old, "originalmyport") or 0)
    candidate = next((p for p in options if p.id == original), None)
    if candidate:
        previous = next((p for p in _ports(old, catalog) if p.id == original), None)
        same_name = old.get("name") and old.get("name") == replacement.get("name")
        if previous and previous.identifier == candidate.identifier and (same_name or previous.position == candidate.position):
            return original
    pos = numbers(edits._get(old, "pos", "0,0"))
    if len(pos) != 2:
        raise ValueError("关联艇位置应为 X、Y 坐标。")
    hulls = [edits.effective_rect(h, catalog) for h in replacement.findall("Hull")]
    offset = center(union(hulls))
    target = [p - x + trunc(o / 16) * 16 for p, x, o in zip(main.position, pos, offset)]
    return min(options, key=lambda p: dist(p.position, target)).id


def replace(parent, scope, replacement, catalog, *, port=None):
    children = parent.findall("LinkedSubmarine")
    if type(scope) is not int or not 0 <= scope < len(children):
        raise ValueError("没有该关联潜艇。")
    if replacement.tag != "Submarine" or kind_of(replacement) not in ("Player", "Shuttle"):
        raise ValueError("请选择潜艇或穿梭艇蓝图。")
    if replacement.find("LinkedSubmarine") is not None:
        raise ValueError("这艘艇还带有关联艇，请先单独导出要使用的艇。")
    if replacement.find("Hull") is None:
        raise ValueError("新艇缺少舱室，请先添加 Hull。")
    old = children[scope]
    child = _copy(replacement, "LinkedSubmarine")
    child.attrib.update((k, v) for k, v in old.attrib.items() if k.lower() in _ATTACHMENT)
    parents = {p.id: p for p in _ports(parent, catalog)}
    linked = edits.links(old)
    original = int(edits._get(old, "originallinkedto") or 0)
    main = next((parents[n] for n in linked if n in parents), parents.get(original))
    if main is None:
        if linked or original:
            raise ValueError("找不到关联艇连接的主艇对接口，请检查主艇的对接设备。")
        if port is not None:
            raise ValueError("关联艇未连接主艇对接口，无法指定新艇的对接口。")
        return child, dict(mainPort=None, childPort=None, ports=[])
    options = [p for p in _ports(replacement, catalog) if p.fits(main)]
    if not options:
        axis = "水平" if main.horizontal else "垂直"
        raise ValueError(f"新艇没有可连接主艇 #{main.id} 的{axis}对接口，请检查对接方向。")
    ports = [p.id for p in options]
    if port is None:
        port = _default_port(old, main, replacement, catalog, options)
    elif type(port) is not int or port not in ports:
        choices = "、".join(f"#{n}" for n in ports)
        raise ValueError(f"请选择可连接主艇 #{main.id} 的对接口：{choices}。")
    child.set("originalmyport", str(port))
    return child, dict(mainPort=main.id, childPort=port, ports=ports)
