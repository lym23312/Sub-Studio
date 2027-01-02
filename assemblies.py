from __future__ import annotations

import base64
import re
from collections import Counter
from dataclasses import dataclass
from hashlib import blake2s
from pathlib import Path
from xml.etree import ElementTree as ET

import edits
import modules
from blueprint import reserved_name
from catalog import _Package, _Spec, _active_files, _yes

_TAGS = {tag.lower(): tag for tag in ("Item", "Structure", "WayPoint", "Gap", "Hull")}


def library_name(name, occupied=()):
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ") or "组合"
    if reserved_name(base):
        base = "_" + base
    index = 1
    while True:
        suffix = f" ({index})" if index > 1 else ""
        stem = base.encode("utf-16-le")[:60 - 2 * len(suffix)].decode("utf-16-le", "ignore").rstrip(". ")
        candidate = stem + suffix
        if candidate.casefold() not in occupied:
            return candidate
        index += 1


@dataclass(frozen=True)
class Assembly(modules.Module):
    key: str
    identifier: str
    origin: str
    enabled: bool
    hidden: bool

    def info(self, catalog=None):
        row = super().info(catalog)
        row.setdefault("missing", [])
        row.update(key=self.key, identifier=self.identifier, origin=self.origin, enabled=self.enabled, hidden=self.hidden)
        return row


def _contents(element, catalog):
    for node in element:
        if isinstance(node.tag, str):
            node.tag = _TAGS.get(node.tag.lower(), node.tag)
    entities = modules.read_entities(element)
    if not entities:
        raise ValueError("组合内没有蓝图对象。")
    edits._validate_properties(element)
    stored = {}
    wires = set()
    for n, node in entities.items():
        if node.tag in ("Item", "Structure"):
            identifier = edits._get(node, "identifier").strip()
            name = edits._get(node, "name").strip()
            if not identifier and not name:
                raise ValueError(f"#{n} 缺少部件标识符。")
            if not identifier:
                identifier = f"legacy{node.tag.lower()}_{name.replace(' ', '').lower()}"
            key = catalog.key(node.tag, identifier)
            if key not in catalog.prefabs and name:
                key = catalog.key(node.tag, name)
                if key in catalog.prefabs:
                    identifier = catalog.prefabs[key]["identifier"]
            edits._set(node, "identifier", identifier)
            if node.tag == "Structure" and catalog.prefabs.get(key, {}).get("kind") == "Item":
                node.tag = "Item"
            edits._set(node, "name", name)
            for attr in ("Rotation", "Scale", "SpriteDepth"):
                if (value := edits._get(node, attr, None)) is not None:
                    edits._number(value, attr)
        edits._set(node, "hideinassemblypreview", None)
        wire = edits._child(node, "wire")
        coords = edits._get(wire, "nodes").strip("; ")
        if coords.count(";") % 2 == 0 and coords.count(",") == 1:
            edits._set(wire, "nodes", coords.replace(",", ";"))
        edits._translate(node, 0, 0)
        for child in edits._contents(node):
            if child not in entities:
                continue
            if child in stored:
                raise ValueError(f"#{child} 被重复放进库存。")
            stored[child] = n
        wires.update(wid for wid, _ in edits._wire_ends(node))
        if coords:
            wires.add(n)
    checked = set()
    for child in stored:
        seen = set()
        while child in stored and child not in checked:
            if child in seen:
                raise ValueError(f"#{child} 的库存存在循环引用。")
            seen.add(child)
            child = stored[child]
        checked.update(seen)
    visible = [n for n in entities if n not in stored]
    selected = [n for n in visible if n not in wires] or visible
    return edits.make_clipboard(entities, selected, [0, 0], [], catalog)


def _load(spec, key, identifier, origin, catalog):
    root = spec.element
    token = blake2s(ET.tostring(root, encoding="utf-8"), digest_size=16).hexdigest()
    name = catalog.texts.get("entityname." + identifier) or edits._get(root, "name").strip() or identifier
    desc = catalog.texts.get("entitydescription." + identifier) or edits._get(root, "description")
    clip = _contents(root, catalog)
    return Assembly(name, desc, "", spec.owner.name, token, clip, {}, key, identifier,
                    origin, spec.owner.index >= 0, _yes(edits._get(root, "hideinmenus")))


def _local_files(catalog, warnings):
    folder = catalog.game / "LocalMods"
    loaded = {path.resolve() for path in catalog.manifests if path.is_relative_to(folder)}
    for path in sorted(folder.glob("*/filelist.xml")):
        if path.resolve() in loaded or not path.resolve().is_relative_to(folder):
            continue
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError, LookupError, ValueError) as exc:
            warnings.append(f"{path.parent.name} · {exc}")
            continue
        if root.tag.lower() != "contentpackage" or _yes(edits._get(root, "corepackage")):
            continue
        pkg = _Package(path, edits._get(root, "name") or path.parent.name, root, -1, {})
        for tag, filename, group in _active_files(pkg):
            if tag.lower() == "itemassembly":
                yield pkg, catalog._path(filename, pkg), group


def _sources(catalog, args, warnings):
    if args.get("data") is not None:
        data = args["data"]
        if not isinstance(data, str) or len(data) > 4 * ((modules.LIMIT + 2) // 3):
            raise ValueError("请选择不超过 64 MiB 的组合 XML 文件。")
        try:
            raw = base64.b64decode(data, validate=True)
        except ValueError as error:
            raise ValueError("组合文件数据无效。") from error
        root = modules.read_xml(raw)
        name = Path(args.get("filename") or "").name or "XML 文件"
        yield _Package(Path(), name, root, 0, {}), Path(), False, "file", root
        return
    for pkg, path, group in (*catalog.assembly_files, *_local_files(catalog, warnings)):
        if pkg.manifest.is_relative_to(catalog.game / "LocalMods"):
            origin = "local"
        else:
            origin = "vanilla" if pkg.index == 0 else "mod"
        try:
            file = path.resolve()
            roots = catalog._roots if pkg.index >= 0 else (pkg.manifest.parent.resolve(),)
            if file.suffix.lower() != ".xml" or not any(file.is_relative_to(folder) for folder in roots):
                raise ValueError("组合文件超出内容包目录或不是 XML。")
            root = modules.read_xml(modules.read_bytes(file))
        except (OSError, ValueError) as exc:
            warnings.append(f"{pkg.name} · {path.name} · {exc}")
            continue
        yield pkg, file, group, origin, root


def _entries(catalog, args, warnings):
    active = {}
    loose = []
    clear = 0
    for pkg, path, group, origin, root in _sources(catalog, args, warnings):
        occurrences = Counter()
        queue = [(root, False)]
        while queue:
            element, override = queue.pop()
            if not isinstance(element.tag, str):
                continue
            tag = element.tag.lower()
            if tag in ("override", "itemassemblies"):
                queue.extend((child, override or tag == "override") for child in reversed(element))
                continue
            if tag == "clear":
                clear = max(clear, pkg.index)
                continue
            if tag != "itemassembly":
                warnings.append(f"{pkg.name} · 需要 ItemAssembly 或 ItemAssemblies，实际为 {element.tag}")
                continue
            identifier = (edits._get(element, "identifier") or edits._get(element, "name")).strip().lower()
            if not identifier:
                warnings.append(f"{pkg.name} · 组合缺少名称或标识符")
                continue
            spec = _Spec(pkg, path, element, override, group, False)
            occurrences[identifier] += 1
            identity = f"{pkg.manifest}\0{path}\0{identifier}\0{occurrences[identifier]}".casefold()
            key = blake2s(identity.encode(), digest_size=16).hexdigest()
            item = spec, key, identifier, origin
            if origin == "file" or pkg.index < 0:
                loose.append(item)
            elif identifier not in active or spec.priority < active[identifier][0].priority:
                active[identifier] = item
    yield from loose
    yield from (entry for entry in active.values() if entry[0].owner.index >= clear)


def scan(catalog, library, args):
    rows, warnings = [], []
    occupied = {p.name[:-len(modules.SUFFIX)].casefold() for p in library._paths()}
    for spec, key, identifier, origin in _entries(catalog, args, warnings):
        try:
            module = _load(spec, key, identifier, origin, catalog)
            rows.append(dict(module.info(catalog), suggestedName=library_name(module.name, occupied)))
        except ValueError as exc:
            warnings.append(f"{spec.owner.name} · {identifier} · {exc}")
    if not rows and args.get("data") is not None:
        raise ValueError(warnings[0] if warnings else "XML 中没有物品组合。")
    return rows, warnings


def load(catalog, args):
    key = args.get("assemblyKey")
    warnings = []
    entries = list(_entries(catalog, args, warnings))
    if not key:
        if args.get("data") is None or len(entries) != 1:
            if not entries and warnings:
                raise ValueError(warnings[0])
            raise ValueError("请先选择一个游戏组合。")
        key = entries[0][1]
    for spec, assembly_key, identifier, origin in entries:
        if key == assembly_key:
            return _load(spec, key, identifier, origin, catalog)
    raise ValueError("找不到所选游戏组合，请重新读取。")
