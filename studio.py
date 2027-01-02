from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import secrets
import subprocess
import threading
import zlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from xml.etree import ElementTree as ET

import assemblies
import edits
import harbor
import linked_sub
import modules
from blueprint import (
    Library,
    atomic_save,
    decode,
    encode,
    file_stamp,
    installed_version,
    kind_of,
    library_key,
    new_design,
    package_zip,
    parse_xml,
    prepare_export,
)
from catalog import Catalog
from changes import History, actor, change_details, describe_changes, impact_report, settings_details
from collaboration import Collaboration
from installation import BASE, PORTABLE
from mod_loader import ModList, package_key
from preferences import DEFAULTS, Preferences
from proposals import Reviews
from scene import Scene, match, page, physical_dimensions, summary, union
from ship_settings import apply_ship_settings, ship_settings
from survey import Survey
from textures import Textures

NO_DOCUMENT = "当前没有打开的蓝图，请先新建或打开蓝图。"


class Conflict(ValueError):
    pass


@dataclass
class Entry:
    xml: ET.Element | bytes
    identity: str
    view_scope: int
    label: str
    rename: bool
    name_only: bool
    purchase: dict | None
    batch: int
    edit_scope: int
    affected: frozenset[int]
    sizes: list[tuple[str, str | None]]


@dataclass
class Selection:
    data: edits.Clipboard
    skins: dict
    info: dict


def _fork(root):
    draft = copy.copy(root)
    draft.attrib = root.attrib.copy()
    for i, child in enumerate(root):
        if child.tag == "LinkedSubmarine":
            draft[i] = _fork(child)
    return draft


class Studio:
    def __init__(self, game: Path, projects=None, extracted=None, version=None, *, workshop=None):
        self.game = game.resolve()
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="blueprints")
        version_job = self.pool.submit(installed_version, self.game) if not version else None
        self.workshop = workshop
        self.follow_game = True
        self.catalog = Catalog(self.game, mods=ModList(self.game, self.workshop))
        self.textures = Textures()
        self.version = version or version_job.result()
        project_root = BASE.parent if PORTABLE else BASE
        save_root = BASE.parent if PORTABLE else BASE.parent.parent
        self.library = Library(
            self.game, (projects or project_root / "Projects").resolve(), extracted or save_root / "Save/sub"
        )
        self.checks_dir = (
            self.library.projects / ".checks"
            if projects
            else Path(os.environ["LOCALAPPDATA"]) / "SubStudio/Checks"
        )
        preferences = self.library.projects / ".editor.json" if projects else self.checks_dir.parent / "editor.json"
        self.preferences = Preferences(preferences)
        self.modules = modules.ModuleLibrary(self.library.projects / ".modules" if projects else None)
        self.index = self.pool.submit(self.library.refresh, self.catalog)
        self.revision = 0
        self.catalog_revision = 1
        self.session = secrets.token_hex(6)
        self.undo_list = deque(maxlen=60)
        self.redo_list = deque(maxlen=60)
        self.focus_serial = 0
        self.reviews = Reviews()
        self.clipboard: Selection | None = None
        self._open(None)

    def _new(self, name, kind):
        return new_design(name, kind, self.version, self.catalog.packages[0]["name"])

    def _read_marks(self, key):
        path = self.checks_dir / f"{key}.json"
        return set(json.loads(path.read_text(encoding="utf-8"))) if key and path.is_file() else set()

    def _write_marks(self, key, marks):
        if not key:
            return
        path = self.checks_dir / f"{key}.json"
        if marks:
            self.checks_dir.mkdir(parents=True, exist_ok=True)
            atomic_save(path, json.dumps(sorted(marks)).encode(), replace=True)
        else:
            path.unlink(missing_ok=True)

    def _mark_issue(self, args):
        index, unimportant = args.get("index"), args.get("unimportant")
        if not isinstance(unimportant, bool):
            raise ValueError("unimportant 应为布尔值。")
        rows = self.scene.issues if unimportant else self.scene.unimportant_issues
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValueError("检查项序号无效。")
        key = next(k for k, issue in self.scene.checks.items() if issue is rows[index])
        marks = self.marks | {key} if unimportant else self.marks - {key}
        self._write_marks(self.marks_key, marks)
        self.marks = marks
        self.scene.filter_issues(marks)
        self.revision += 1
        return self.status()

    def _open(self, root, path=None, origin=None):
        catalog = self.textures.base_catalog(self.catalog) if path or self.textures.skins else self.catalog
        textures = Textures()
        scene, sizes = None, []
        imported = encode(root) if origin == "import" else None
        marks_key = library_key(path) if path else None
        if imported:
            marks_key = "import-" + hashlib.blake2s(imported, digest_size=10).hexdigest()
        marks = self._read_marks(marks_key)
        if root is not None:
            textures.restore(catalog, path, root)
            scene = Scene(root, catalog, marks=marks)
            sizes = [
                (physical_dimensions(group, catalog), edits._get(group, "dimensions", None))
                for group in [root, *root.findall("LinkedSubmarine")]
            ]
        stamp = file_stamp(path) if path else None
        purchase = harbor.load(catalog, root, path, origin)
        if self.textures.skins or textures.skins:
            self.catalog_revision += 1
        self.catalog, self.textures = catalog, textures
        self.source = path
        self.origin = origin
        self.saved_location = (path, origin) if path else None
        self.imported = imported
        self.marks_key, self.marks = marks_key, marks
        self.source_stamp = stamp
        self.source_purchase = self.purchase = purchase
        self.harbor_stamp = harbor.stamps(path) if origin == "local" else None
        self.project = path if origin == "project" else None
        self.project_stamp = self.source_stamp if self.project else None
        self.base_preview = root.attrib.pop("previewimage", None) if root is not None else None
        self.document = secrets.token_hex(6) if root is not None else None
        self.pending_publish = None
        self.linked_projects = {}
        self.root, self.scene, self.scope = root, scene, -1
        self.scope_revision = 0
        self.undo_list.clear()
        self.redo_list.clear()
        self.history = History()
        self.activity = self.history.rows
        self.identity = secrets.token_hex(6) if root is not None else None
        self.original_sizes = sizes
        self.saved = self.identity if origin != "new" else ""
        self.camera = {}
        self.focus = None
        self.collaboration = Collaboration()
        self.revision += 1

    @staticmethod
    def _scope(root, scope):
        if type(scope) is not int:
            raise ValueError("艇编号应为整数。")
        if scope == -1:
            return root
        children = root.findall("LinkedSubmarine")
        if scope < 0 or scope >= len(children):
            raise ValueError("没有该关联潜艇。")
        return children[scope]

    def _scene(self, root, scope, catalog=None):
        return Scene(self._scope(root, scope), catalog or self.catalog, scope=scope, marks=self.marks)

    def _sync_dimensions(self, root, scope=-1, sizes=None):
        sizes = self.original_sizes if sizes is None else sizes
        groups = [root, *root.findall("LinkedSubmarine")] if scope == -1 else [root]
        for group, (original, stored) in zip(groups, sizes[scope + 1:]):
            size = physical_dimensions(group, self.catalog)
            edits._set(group, "dimensions", stored if size == original else size)

    def _set_scene(self, root, scene, scope):
        if scope != self.scope:
            self.focus, self.camera = None, {}
        if self.focus and any(i not in scene.entities for i in self.focus["ids"]):
            self.focus = None
        if self.camera.get("selected"):
            self.camera["selected"] = [i for i in self.camera["selected"] if i in scene.entities]
        self.root, self.scene, self.scope = root, scene, scope

    def _reset_linked_view(self):
        self.scope_revision += 1
        self.focus, self.camera = None, {}

    def status(self):
        root = self.root
        opened = root is not None
        name = root.get("name") if opened else None
        textures = len(self.textures.used(root)) if opened else 0
        return dict(
            session=self.session,
            revision=self.revision,
            catalogRevision=self.catalog_revision,
            customTextures=textures,
            scopeTextures=len(self.textures.used(self.scene.root)) if self.scope >= 0 else textures,
            scopeRevision=self.scope_revision,
            hasDocument=opened,
            document=self.document,
            dirty=self.saved != self.identity,
            scope=self.scope,
            mainName=name,
            mainKind=kind_of(root) if opened else None,
            origin=self.origin,
            project=self.project.stem if self.project else None,
            canUpdate=self.origin == "local" and self.source is not None and self.source.stem == name,
            linked=[s.get("name") for s in root.findall("LinkedSubmarine")] if opened else [],
            canUndo=bool(self.undo_list),
            canRedo=bool(self.redo_list),
            clipboard=self.clipboard.info.copy() if self.clipboard else None,
            focusSerial=self.focus_serial,
            settingsRevision=self.preferences.revision,
            focus=self.focus,
            indexed=self.index.done(),
            version=self.version,
        )

    def _guard(self, args):
        if args.get("revision") != self.revision or args.get("session") != self.session:
            raise Conflict(f"蓝图已变化，请先读取最新状态。当前版本为 {self.revision}。")

    def _require_document(self):
        if self.root is None:
            raise ValueError(NO_DOCUMENT)

    @staticmethod
    def _trace(scene, options, result=None):
        from circuit_layout import trace_signal

        ids = options.get("ids")
        if not isinstance(ids,list) or not ids:
            raise ValueError("请选择要追踪的设备或电线")
        aliases = result["aliases"] if result else {}
        resolved = [edits._integer(aliases.get(n,n) if isinstance(n,str) else n,"实体 ID") for n in ids]
        return trace_signal(scene, list(dict.fromkeys(resolved)), pin=options.get("pin"))

    def _copy(self, ids):
        data = edits.copy_selection(self.scene.root, self.catalog, ids)
        skins = self.textures.capture(data.entities)
        info = dict(
            token=secrets.token_hex(8),
            source=self.scene.name,
            scope=self.scope,
            count=len(data.selected),
            total=len(data.entities),
            anchor=list(data.anchor),
            wires=sum(bool(self.scene.entities.get(n, {}).get("wire")) for n in data.entities),
            externalWires=len(data.external_wires),
            textures=len(skins),
        )
        self.clipboard = Selection(data, skins, info)
        return dict(self.status(), externalWireIds=data.external_wires)

    def _discard(self):
        if self.identity == self.saved:
            return self.status()
        if self.saved_location and self.saved_location[0].is_file():
            path, origin = self.saved_location
            self._open(decode(path.read_bytes()), path, origin)
        elif self.imported:
            self._open(decode(self.imported), None, "import")
        else:
            self._open(None)
        return self.status()

    def _module(self, args):
        action = args["action"]
        name = args.get("name")
        native = args.get("data") is not None or args.get("assemblyKey") is not None or args.get("source") == "game"
        if not isinstance(args.get("dryRun", True), bool):
            raise ValueError("dryRun 应为布尔值。")
        commit = args.get("dryRun") is False
        if action == "module_list":
            if native:
                items, warnings = assemblies.scan(self.catalog, self.modules, args)
            else:
                items, warnings = self.modules.scan(self.catalog)
            if q := args.get("q"):
                items = [
                    row for row in items
                    if match(q, row["name"], row.get("identifier"), row["description"], row["source"])
                ]
            return dict(items=items, warnings=warnings)
        if native and action in ("module_delete", "module_save"):
            raise ValueError("游戏组合只读，请导入组合库后操作。")
        if action in ("module_get", "module_import"):
            if action == "module_import":
                self._guard(args)
            if native or action == "module_import":
                module = assemblies.load(self.catalog, args)
                if args.get("token") is not None and args["token"] != module.token:
                    raise Conflict("游戏组合已更新，请重新打开。")
            else:
                module = self.modules.load(name)
            if action == "module_import":
                info = self.modules.save(
                    name if name is not None else assemblies.library_name(module.name),
                    module.data, description=module.description, source=module.source, dry_run=not commit,
                )
                return dict(module=info, committed=commit)
            data = dict(module=module.info(self.catalog))
            if args.get("scene"):
                root = self._new("组合", "Player")
                root.set("name", module.name)
                root.extend(module.data.entities.values())
                catalog = self.textures.base_catalog(self.catalog) if self.textures.skins else self.catalog
                catalog, textures = Textures().with_imports(catalog, module.skins(catalog))
                scene = Scene(root, catalog)
                data.update(scene.data(), catalogRevision=self.catalog_revision, custom=textures.preview_imports(textures.skins))
                if "trace" in args:
                    data["trace"] = self._trace(scene, args["trace"])
            return data
        if action == "module_delete":
            info = self.modules.delete(name, token=args.get("token")) if commit else self.modules.get(name)
            return dict(module=info, committed=commit)
        self._guard(args)
        self._require_document()
        if action == "module_save":
            clip = edits.copy_selection(self.scene.root, self.catalog, args.get("ids"))
            info = self.modules.save(
                name, clip, skins=self.textures.capture(clip.entities), description=args.get("description", ""),
                source=self.scene.name, dry_run=not commit,
            )
            return dict(module=info, externalWires=len(clip.external_wires), committed=commit)
        if action != "module_insert":
            raise ValueError(f"未知的组合操作 {action}")
        if ("x" in args) != ("y" in args):
            raise ValueError("请同时指定组合中心的 X 和 Y 坐标。")
        op = dict(op="paste")
        if native:
            op.update({k: args[k] for k in ("assemblyKey", "data", "filename") if args.get(k) is not None})
            if "assemblyKey" not in op and "data" not in op:
                raise ValueError("请先选择一个游戏组合。")
        else:
            op["module"] = name
        op.update({k: args[k] for k in ("token", "x", "y") if k in args})
        result, scene, _ = self._edit(dict(args, operations=[op]), commit)
        return dict(module=result["module"], committed=result["committed"], result=result,
                    affected=[summary(scene.entities[n]) for n in result["pasted"][:100]])

    def _snapshot(self, compact):
        return zlib.compress(ET.tostring(self.root, encoding="utf-8"), 1) if compact else self.root

    def _capture(self, label, rename, name_only, result=None):
        affected = frozenset(result["created"] + result["changed"] + result["deleted"]) if result else frozenset()
        return Entry(
            xml=self._snapshot(len(affected) >= 64),
            identity=self.identity,
            view_scope=self.scope,
            label=label,
            rename=rename,
            name_only=name_only,
            purchase=self.purchase,
            batch=self.revision + 1,
            edit_scope=self.scope,
            affected=affected,
            sizes=self.original_sizes,
        )

    def _restore(self, undo, args):
        src, dst = (self.undo_list, self.redo_list) if undo else (self.redo_list, self.undo_list)
        if not src:
            raise ValueError("没有可以撤销的修改。" if undo else "没有可以重做的修改。")
        entry = src[-1]
        compact = isinstance(entry.xml, bytes)
        root = parse_xml(zlib.decompress(entry.xml)) if compact else _fork(entry.xml)
        if not entry.rename and self.root.get("name") is not None:
            root.set("name", self.root.get("name"))
        self._sync_dimensions(root, sizes=entry.sizes)
        scene = self._scene(root, entry.view_scope)
        dst.append(replace(entry, xml=self._snapshot(compact), identity=self.identity, purchase=self.purchase,
                           view_scope=self.scope, sizes=self.original_sizes))
        src.pop()
        self.purchase = entry.purchase
        if self.original_sizes is not entry.sizes and entry.edit_scope == entry.view_scope:
            self._reset_linked_view()
        self.original_sizes = entry.sizes
        self._set_scene(root, scene, entry.view_scope)
        self.identity = entry.identity
        self.revision += 1
        row = dict(label=("撤销 · " if undo else "重做 · ") + entry.label, revision=self.revision,
                   batch=entry.batch, action="undo" if undo else "redo", by=actor(args), scope=entry.edit_scope)
        self.history.record(row, None, entry.affected)
        return self.status()

    def _edit(self, args, commit, *, review=None):
        operations = args.get("operations")
        if type(args.get("impact", False)) is not bool:
            raise ValueError("impact 应为布尔值。")
        if (
            not isinstance(operations, list)
            or not operations
            or not all(isinstance(op, dict) for op in operations)
        ):
            raise ValueError("operations 必须是非空的操作数组。")
        catalog, textures = self.catalog, self.textures
        pastes = [op for op in operations if op.get("op") == "paste"]
        clip = self.clipboard if pastes else None
        module = None
        if pastes:
            if any("module" in op or "assemblyKey" in op or "data" in op for op in pastes):
                first = pastes[0]
                fields = ("module", "assemblyKey", "data")
                if any("clipboard" in op or any(op.get(k) != first.get(k) for k in fields) for op in pastes):
                    raise ValueError("同一批粘贴操作请使用同一个组合。")
                if "assemblyKey" in first or "data" in first:
                    if "module" in first:
                        raise ValueError("请只指定一个组合来源。")
                    module = assemblies.load(self.catalog, first)
                else:
                    module = self.modules.load(first.get("module"))
                if any("token" in op and op["token"] != module.token for op in pastes):
                    raise Conflict("组合已更新，请重新打开。")
                info = module.info(self.catalog)
                if missing := info.get("missing"):
                    raise ValueError(f"组合「{module.name}」缺少部件 {', '.join(missing[:8])}，请先启用对应 Mod。")
                clip = Selection(module.data, module.skins(self.catalog), info)
            elif not clip:
                raise ValueError("请先复制蓝图对象。")
            elif any("clipboard" in op and op["clipboard"] != clip.info["token"] for op in pastes):
                raise Conflict("剪贴板已更新，请核对复制内容后重新粘贴。")
            catalog, textures = self.textures.with_imports(self.catalog, clip.skins)
        root = _fork(self.root)
        target = self._scope(root, self.scope)
        prior_packages = target.get("requiredcontentpackages", "")
        result = edits.apply(
            target, catalog, operations, clipboard=clip.data if clip else None, copy_on_write=True, grid=self.scene.wire_grid
        )
        if module:
            result["module"] = clip.info
        if self.scope >= 0 and target.get("requiredcontentpackages", "") != prior_packages:
            edits.require_packages(root, target.get("requiredcontentpackages", "").split(","), prior_packages)
        next_scene = None
        if not result.get("overrideChanges") and edits._geometry_only(operations):
            next_scene = self.scene._geometry_edit(target)
        if next_scene is None:
            next_scene = Scene(target, catalog, scope=self.scope, marks=self.marks, previous=self.scene)
        describe_changes(self.scene, next_scene, result, self.root, root)
        if "generation" in result:
            from auto_layout import check_counts

            result["generation"]["checks"] = {
                "before": check_counts(self.scene),
                "after": check_counts(next_scene),
            }
        if result.get("overrideChanges"):
            result["overrideNote"] = (
                "已同步这些物品的 isoverride，游戏也将读取它们此前受覆盖影响的其他实例参数。"
            )
        result["newIssues"] = [
            issue
            for key, issue in next_scene.checks.items()
            if key not in self.scene.checks and key not in self.marks
        ]
        if args.get("impact"):
            result["impact"] = impact_report(self.scene, next_scene, result, operations, self.root, root,
                                             self.marks, self.scope)
        if review:
            review(root, next_scene, textures)
        commit = commit and not result["noChange"]
        result["committed"] = commit
        default_label = f"插入组合 · {module.name}" if module else " · ".join(op["op"] for op in operations[:3])
        label = str(args.get("label") or default_label)[:100]
        if commit:
            rename = self.root.get("name") != root.get("name")
            name_only = (
                rename and len(result["changes"]) == 1 and not (result["created"] or result["deleted"])
            )
            details = change_details(self.scene, next_scene, result)
            entry = self._capture(label, rename, name_only, result)
            self.undo_list.append(entry)
            if catalog is not self.catalog:
                self.catalog, self.textures = catalog, textures
                self.catalog_revision += 1
            self.redo_list.clear()
            self.identity = secrets.token_hex(6)
            self._set_scene(root, next_scene, self.scope)
            self.revision += 1
            row = dict(label=label, revision=self.revision, by=actor(args), scope=self.scope,
                       created=len(result["created"]), changed=len(result["changed"]), deleted=len(result["deleted"]))
            if review:
                row["approvedBy"] = "界面"
            self.history.record(row, details, entry.affected, result["created"])
        return result, next_scene, textures

    def _configured(self, args):
        source = self._scope(self.root, args.get("scope", -1))
        root = _fork(source) if source is self.root else linked_sub.standalone(source)
        module = source is self.root and kind_of(root) == "OutpostModule"
        purchase = self.purchase if module else None
        if "ship" in args:
            apply_ship_settings(root, self.catalog, args["ship"])
        if "description" in args:
            if not isinstance(args["description"], str):
                raise ValueError("描述须为文本。")
            edits._attrs(root, {"description": args["description"]}, meta=True)
        if "harbor" in args:
            if not module:
                raise ValueError("只有站点模块可以设置港口建造条件。")
            purchase = harbor.settings(purchase, args["harbor"])
        directions = None
        if purchase and purchase["enabled"]:
            directions = harbor.connectors(root)
            harbor.configure(root, purchase, self.purchase, directions)
        changed = source is self.root and (root.attrib != source.attrib or purchase != self.purchase)
        return root, purchase, changed, directions

    def _remember_settings(self, purchase, args, root):
        details = settings_details(self.root, root, self.purchase, purchase)
        label = "港口建设设置" if purchase else "潜艇保存设置"
        self.undo_list.append(self._capture(label, False, False))
        self.redo_list.clear()
        self.identity = secrets.token_hex(6)
        self.purchase = purchase
        self.history.record(dict(label=label, revision=self.revision + 1, by=actor(args), scope=self.scope,
                                 created=0, changed=0, deleted=0), details)

    def _replace_linked(self, args):
        scope = args.get("scope")
        if type(scope) is not int or scope < 0:
            raise ValueError("请选择要替换的关联艇。")
        old = self._scope(self.root, scope)
        dry = args.get("dryRun", True)
        if type(dry) is not bool:
            raise ValueError("dryRun 仅接受 true 或 false。")
        if ("key" in args) == ("data" in args):
            raise ValueError("请选择一份蓝图库文件或 .sub 文件。")
        path = None
        if "key" in args:
            self.index.result()
            path = self.library.path(args["key"])
            raw = path.read_bytes()
        else:
            raw = base64.b64decode(args["data"], validate=True)
        incoming = decode(raw)
        edits._validate_properties(incoming)
        catalog, textures = self.textures.linked_assets(self.catalog, path, incoming)
        child, ports = linked_sub.replace(self.root, scope, incoming, catalog, port=args.get("port"))
        token = hashlib.blake2s(digest_size=16)
        token.update(json.dumps([self.session, self.revision, self.catalog_revision, scope,
                                 args.get("key"), ports["childPort"]]).encode())
        token.update(raw)
        for skin in textures.used(child):
            token.update(json.dumps([skin.identifier, skin.name, skin.base_key]).encode())
            token.update(skin.png)
        token = token.hexdigest()
        if not dry and token != args.get("token"):
            raise Conflict("替换方案已变化，请重新预览。")
        preview = Scene(child, catalog, scope=scope, marks=self.marks)
        summary = dict(session=self.session, revision=self.revision, scope=scope, token=token,
                       name=preview.name, oldName=old.get("name", ""), kind=preview.kind,
                       count=len(preview.entities), committed=not dry, **ports)
        if dry:
            image = incoming.get("previewimage")
            if args.get("image") and image and image.startswith("iVBORw0KGgo"):
                summary["preview"] = image
            return summary

        root = _fork(self.root)
        root[list(self.root).index(old)] = child
        edits.require_packages(root, child.get("requiredcontentpackages", "").split(","))
        scene = preview if self.scope == scope else self._scene(root, self.scope, catalog)
        sizes = self.original_sizes.copy()
        sizes[scope + 1] = physical_dimensions(child, catalog), edits._get(child, "dimensions", None)
        before = [int(value) for node in old if (value := edits._get(node, "ID"))]
        after = list(preview.entities)
        label = f"替换关联艇 · {summary['oldName']} → {preview.name}"
        entry = self._capture(label, False, False, dict(created=after, deleted=before, changed=[]))
        entry.edit_scope = scope
        self.undo_list.append(entry)
        self.redo_list.clear()
        self.original_sizes = sizes
        if catalog is not self.catalog:
            self.catalog, self.textures = catalog, textures
            self.catalog_revision += 1
        if self.scope == scope:
            self._reset_linked_view()
        self._set_scene(root, scene, self.scope)
        self.identity = secrets.token_hex(6)
        self.revision += 1
        self.history.record(dict(label=label, revision=self.revision, by=actor(args), scope=scope,
                                 created=len(after), deleted=len(before), changed=0), None, entry.affected, after)
        return dict(summary, revision=self.revision)

    def _save_options(self, args):
        self._require_document()
        source = self._scope(self.root, args.get("scope", -1))
        writing = any(k in args for k in ("ship", "harbor", "description"))
        if writing or "session" in args or "revision" in args:
            self._guard(args)
        if type(args.get("dryRun", True)) is not bool:
            raise ValueError("dryRun 仅接受 true 或 false。")
        if writing:
            if source is not self.root:
                raise ValueError("请在单独导出或另存关联艇时传入保存设置。")
            root, purchase, changed, directions = self._configured(args)
        else:
            root, purchase, changed, directions = source, self.purchase if source is self.root else None, False, None
        result = {}
        if kind_of(root) == "OutpostModule":
            data = purchase or harbor.DEFAULT
            if directions is None:
                directions = harbor.connectors(root)
            result.update(
                harbor=copy.deepcopy(data), directions=directions,
                issues=harbor.issues(root, data, self.catalog, directions),
                nameInUse=self._module_in_use(root.get("name")),
                **self.catalog.harbor.choices(self.catalog),
            )
        else:
            result["ship"] = ship_settings(root, self.catalog)
        commit = changed and args.get("dryRun") is False
        if commit:
            scene = self._scene(root, self.scope)
            self._remember_settings(purchase, args, root)
            self._set_scene(root, scene, self.scope)
            self.revision += 1
        return dict(result, session=self.session, revision=self.revision, scope=args.get("scope", -1), name=root.get("name"),
                    description=root.get("description", ""), kind=kind_of(root), changed=changed, committed=commit)

    def _module_in_use(self, name, *, publishing=False):
        self.index.result()
        filename = f"{name}.sub".casefold()
        for key, row in self.library.entries.items():
            if row["kind"] not in ("OutpostModule", "Ruin") or row["file"].casefold() != filename:
                continue
            path = self.library.paths[key]
            if row["source"] not in ("vanilla", "local", "mod"):
                continue
            if not publishing and self.origin == "local" and path == self.source:
                continue
            if path == self.library.locals / name / f"{name}.sub":
                owner = library_key(self.project) if self.project else self.document
                if publishing or self.library.publication(path, owner):
                    continue
            return True
        return False

    def _export(self, args):
        scope = args.get("scope", -1)
        root, purchase, changed, directions = self._configured(args)
        edits._validate_properties(root)
        preview = args.get("preview")
        if scope == -1 and not preview and self.identity == self.saved:
            preview = self.base_preview
        if preview and kind_of(root) not in ("Player", "Shuttle"):
            preview = None
        prepare_export(root, args.get("name") or root.get("name"), self.version, preview)
        packaging = args["action"] == "publish" or (args["action"] == "export" and args.get("pack") is True)
        if packaging and kind_of(root) in ("OutpostModule", "Ruin"):
            if directions is not None:
                errors = harbor.issues(root, purchase, self.catalog, directions)
                if errors:
                    raise ValueError(" ".join(errors))
            if self._module_in_use(root.get("name"), publishing=args["action"] == "publish"):
                raise ValueError("已有同名站点或遗迹模块，请给新模块换个名称。")
        edits.require_packages(root, (s.source_package for s in self.textures.used(root)))
        self._sync_dimensions(root, scope)
        return root, purchase, changed

    def _publication_owner(self, scope, name):
        owner = library_key(self.project) if self.project else self.document
        if scope == -1:
            return owner
        target = self.library.projects / f"{name}.sub"
        stamp = self.linked_projects.get((scope, target))
        if stamp and target.is_file() and file_stamp(target) == stamp:
            return library_key(target)
        return f"{owner}/linked/{scope}"

    def _write_project(self, root, purchase, scope):
        standalone = scope >= 0
        folder = self.library.projects
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{root.get('name')}.sub"
        same_file = not standalone and target == self.project
        if same_file and (not target.is_file() or file_stamp(target) != self.project_stamp):
            raise Conflict("项目已被外部修改或删除，请使用新名称另存。")
        if not same_file and target.exists():
            raise Conflict("已存在同名项目，请使用其他名称。")
        data = encode(root)
        key = library_key(target)
        with ExitStack() as rollback:
            if not same_file:
                document = self._publication_owner(scope, target.stem) if standalone or not self.project else None
                self.library.bind_project(target, document, rollback)
                if not standalone:
                    previous = self._read_marks(key)
                    if previous != self.marks:
                        self._write_marks(key, self.marks)
                        rollback.callback(self._write_marks, key, previous)
            textures = copy.copy(self.textures) if standalone else self.textures
            textures.save(target, root, same_file, data, harbor=purchase)
            rollback.pop_all()
        if standalone:
            self.linked_projects[scope, target] = file_stamp(target)
        return target

    def _save(self, args):
        root, purchase, changed = self._export(args)
        scope = args.get("scope", -1)
        standalone = scope >= 0
        name = root.get("name")
        publish = args["action"] == "publish"
        self.index.result()
        folder = self.library.locals / name
        replace = publish and (args.get("update") is True or args.get("confirmation") is not None
                               or (args.get("review") is True and folder.exists()))
        local = not standalone and replace and self.origin == "local" and self.source == folder / f"{name}.sub"
        if replace and not standalone and name != self.root.get("name"):
            raise ValueError("仅可使用当前蓝图的原名更新本地 Mod。")
        update = not standalone and (not publish or (local and not self.project))
        scene = self._scene(root, self.scope) if update else None
        result = dict(name=name, savedScope=scope) if standalone else {}
        backup = None
        if publish:
            registration = purchase if purchase and purchase["enabled"] else None
            owner = self._publication_owner(scope, name)
            skins = self.textures.used(root)
            if replace:
                confirmation = args.get("confirmation")
                options = {k: args.get(k) for k in ("revision", "scope", "name", "ship", "harbor", "description", "preview")}
                pending = self.pending_publish
                self.pending_publish = None
                if confirmation is not None and (not pending or pending[:2] != (confirmation, options)):
                    raise Conflict("导出确认已失效，请重新核对。")
                token = confirmation if confirmation is not None else secrets.token_hex(12)
                review, files = self.library.replacement(
                    root, self.version, skins, registration, owner=owner,
                    source=self.source if local else None, stamp=self.source_stamp,
                    harbor_stamp=self.harbor_stamp, token=token, expected=pending[2:] if confirmation is not None else None,
                )
                if not review["files"] and not review["removed"]:
                    return dict(self.status(), path=review["path"], unchanged=True, **result)
                if confirmation is None:
                    self.pending_publish = token, options, review, files
                    return dict(self.status(), replacement=review, confirmation=token, **result)
                target = Path(review["path"])
                backup = review["backup"]
                if local:
                    self.source_stamp = file_stamp(target)
                    self.harbor_stamp = harbor.stamps(target)
            else:
                target = self.library.publish(root, self.version, skins, purchase=registration, owner=owner)
        else:
            target = self._write_project(root, purchase, scope)
        if not publish and not standalone:
            self.marks_key = library_key(target)
            self.project, self.project_stamp = target, file_stamp(target)
            self.saved_location = (target, "project")
            self.imported = None
            if self.root.get("name") != name:
                for history in (self.undo_list, self.redo_list):
                    for entry in tuple(history):
                        if entry.name_only:
                            history.remove(entry)
                        else:
                            entry.rename = False
                self.identity = secrets.token_hex(6)
        if scene is not None:
            if changed:
                self._remember_settings(purchase, args, root)
            self.base_preview = root.attrib.pop("previewimage", None)
            self.root, self.scene = root, scene
            self.saved = self.identity
        self.index = self.pool.submit(self.library.refresh, self.catalog)
        if not standalone:
            self.revision += 1
        if backup:
            result["backup"] = backup
        return dict(self.status(), path=str(target), **result)

    def _catalog_find(self, args):
        result = []
        for key, p in self.catalog.prefabs.items():
            if not args.get("hidden") and p["hidden"]:
                continue
            if any(
                p[k].casefold() != args[k].casefold() for k in ("kind", "package", "category") if args.get(k)
            ):
                continue
            if not match(
                args.get("q", ""),
                p["name"],
                p.get("sourceName"),
                key,
                p["tags"],
                p["package"],
                p["subcategory"],
            ):
                continue
            item = {
                k: p[k]
                for k in (
                    "key",
                    "name",
                    "identifier",
                    "category",
                    "package",
                    "kind",
                    "width",
                    "height",
                    "scale",
                    "resizeX",
                    "resizeY",
                    "tags",
                )
            }
            if args.get("details"):
                from edits import describe

                item.update(
                    description=p["description"],
                    **describe(ET.Element(p["kind"], identifier=p["identifier"]), self.catalog),
                )
            result.append(item)
        q = args.get("q", "").lower()
        result.sort(key=lambda i: q not in (i["name"].lower(), i["identifier"], i["key"]))
        return page(result, args)

    def _mods(self):
        mods = ModList(self.game, self.workshop)
        loaded = {
            package_key(path): info for path, info in zip(self.catalog.manifests, self.catalog.packages)
        }
        items = {row["key"]: row for row in mods.items}
        enabled = []
        for path in self.catalog.regular_paths:
            key = package_key(path)
            enabled.append(key)
            if key not in items:
                info = loaded.get(key, {})
                items[key] = dict(
                    key=key,
                    name=info.get("name", path.parent.name),
                    path=path.as_posix(),
                    version=info.get("version", ""),
                    workshopId=info.get("workshopId", ""),
                    source="other",
                    error="已不在安装目录中，请移除或重新读取",
                )
        running = False
        if (self.game / "Barotrauma.exe").is_file():
            listing = subprocess.run(
                ["tasklist.exe", "/FI", "IMAGENAME eq Barotrauma.exe", "/FO", "CSV", "/NH"],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            running = b'"barotrauma.exe"' in listing.stdout.lower()
        reason = ""
        if not mods.can_write:
            reason = "请先在游戏中保存一次 Mod 设置，再重新读取。"
        return dict(
            session=self.session,
            revision=self.revision,
            catalogRevision=self.catalog_revision,
            token=mods.token,
            core=self.catalog.packages[0],
            items=[dict(row, count=loaded.get(key, {}).get("count")) for key, row in items.items()],
            enabled=enabled,
            gameEnabled=mods.enabled,
            gameRunning=running,
            autoOrder=mods.auto_order,
            canWrite=mods.can_write,
            writeReason=reason,
            followsGame=self.follow_game,
        )

    def _reload(self, selection=None):
        self.index.result()
        mods = ModList(self.game, self.workshop)
        follow = self.follow_game
        paths = None if follow else self.catalog.regular_paths
        write = False
        if selection is not None:
            if selection.get("token") != mods.token:
                raise Conflict("游戏配置或已安装的 Mod 已更改，请重新读取后再应用。")
            write = selection.get("writeGame", False)
            if not isinstance(write, bool):
                raise ValueError("writeGame 应为布尔值。")
            keys = selection.get("enabled")
            paths = mods.paths(keys)
            follow = write or keys == mods.enabled
        fresh = Catalog(self.game, mods=mods, regular_paths=paths)
        textures = self.textures.reloaded(fresh)
        scene = self._scene(self.root, self.scope, fresh) if self.root is not None else None
        purchase = self.source_purchase
        if self.origin in ("vanilla", "mod") and not self.project and kind_of(self.root) == "OutpostModule":
            purchase = harbor.load(fresh, self.root, self.source, self.origin)
        if write:
            mods.write(keys)
        if purchase is not self.source_purchase:
            for state in (self, *self.undo_list, *self.redo_list):
                if state.purchase is self.source_purchase:
                    state.purchase = purchase
            self.source_purchase = purchase
        self.catalog, self.scene, self.textures = fresh, scene, textures
        self.follow_game = follow
        self.index = self.pool.submit(self.library.refresh, fresh)
        self.catalog_revision += 1
        self.revision += 1
        result = self.status()
        if selection is not None:
            result.update(gameWritten=write, followsGame=follow, enabled=keys)
        return result

    def dispatch(self, args):
        with self.lock:
            return self._dispatch(args)

    def _dispatch(self, args):
        action = args["action"]
        context = dict(session=self.session, revision=self.revision)
        if action == "status":
            state = self.status()
            if args.get("window"):
                state.update(self.collaboration.status(self, args))
                if proposal := self.reviews.current(self):
                    state["proposal"] = proposal["id"]
            return state
        if action == "propose":
            return self.reviews.propose(self, args)
        if action in ("proposal_status", "proposal_review", "proposal_apply", "proposal_reject"):
            return self.reviews.resolve(self, args)
        if action == "history":
            if "session" in args:
                self._guard(args)
            return dict(context, document=self.document, scope=self.scope, **self.history.read(args, self.scene, self.scope))
        if action == "selection":
            return self.collaboration.selection(self, args)
        if action == "annotate":
            return dict(context, **self.collaboration.annotate(self, args))
        if action == "annotations":
            self._guard(args)
            notes = self.collaboration.annotations(self)
            if not notes:
                return context
            return dict(context, handle=notes["handle"], items=notes["items"],
                        remainingMs=max(0, int((notes["until"]-monotonic())*1000)))
        if action == "unpin":
            self._guard(args)
            pin = self.collaboration.pin
            if pin and pin["token"] == args.get("token"):
                self.collaboration.pin = None
            return context
        if action == "save_options":
            return self._save_options(args)
        if action == "settings":
            if "changes" in args:
                self._guard(args)
                values = self.preferences.update(args["changes"])
            else:
                values = self.preferences.read()
            return dict(context, settings=values, settingsDefaults=DEFAULTS, settingsRevision=self.preferences.revision)
        if action == "trace":
            self._require_document()
            if "session" in args or "revision" in args or "operations" in args:
                self._guard(args)
            scene = self.scene
            if "operations" in args:
                context["result"],scene,_ = self._edit(args,False)
            return dict(context, scope=self.scope, name=scene.name, trace=self._trace(scene,args,context.get("result")))
        if action == "survey":
            if "revision" in args or "session" in args:
                self._guard(args)
            if self.scene is None:
                return dict(
                    self.status(),
                    name=None,
                    display=None,
                    kind=None,
                    items=[],
                    rooms=[],
                    systems={},
                    total=0,
                    bounds=union(()),
                    issues={},
                    attached=[],
                    hint=NO_DOCUMENT,
                )
            return dict(
                context,
                hasDocument=True,
                name=self.scene.name,
                display=self.scene.display,
                kind=self.scene.kind,
                scope=self.scope,
                document=self.document,
                dirty=self.saved != self.identity,
                **Survey(self.scene).read(args),
            )
        if action == "overview":
            overview = (
                self.scene.overview()
                if self.scene is not None
                else dict(
                    name=None,
                    display=None,
                    kind=None,
                    bounds=union(()),
                    counts={},
                    rooms=[],
                    layers={},
                    issues=0,
                    meta={},
                    hint=NO_DOCUMENT,
                )
            )
            return dict(
                self.status(),
                **overview,
                camera=self.camera,
                activity=list(self.activity)[:6],
                packages=len(self.catalog.packages),
                prefabs=len(self.catalog.prefabs),
            )
        if action == "view":
            self._guard(args)
            if self.scene is None:
                return context
            camera = {
                key: args[key]
                for key in ("rect", "size", "zoom", "selected", "layers", "tool")
                if key in args
            }
            if "window" in args:
                self.collaboration.update(self, args, camera)
                active = self.collaboration.active()
                self.camera = max(active, key=lambda v: v["reported"])["camera"].copy() if active else {}
                context.update(self.collaboration.status(self, args))
            else:
                self.camera = camera
            return context
        if action == "scene":
            if "operations" in args:
                self._guard(args)
                self._require_document()
            state = self.status()
            scene = self.scene
            if scene is None:
                return dict(
                    state,
                    meta={},
                    display=None,
                    kind=None,
                    counts={},
                    entities=[],
                    bounds=union(()),
                    wireGrid=[0, 0],
                    issues=[],
                    unimportantIssues=[],
                    layers={},
                    attached=[],
                    activity=[],
                )
            scope = args.get("scope", -1 if args.get("main") else self.scope)
            if args.get("main") and scope != -1:
                raise ValueError("请单独指定主艇或关联艇。")
            if type(scope) is not int or scope != self.scope:
                if "operations" in args:
                    raise ValueError("请在当前作用域中预演修改。")
                scene = self._scene(self.root, scope)
                state["scope"] = scope
                state["scopeTextures"] = len(self.textures.used(scene.root))
            if "operations" in args:
                state["result"], scene, textures = self._edit(args, False)
                if textures is not self.textures:
                    state["custom"] = textures.preview_imports(textures.skins.keys() - self.textures.skins.keys())
            if "trace" in args:
                state["trace"] = self._trace(scene, args["trace"], state.get("result"))
            base = self.scene if "operations" in args and args.get("sceneDelta") is True else None
            return dict(state, **scene.data(base), activity=list(self.activity))
        if action == "peek":
            self.index.result()
            path = self.library.path(args["key"])
            root = decode(path.read_bytes())
            preview, custom = self.textures.preview(self.catalog, path, root)
            scene = Scene(root, preview, marks=self._read_marks(args["key"]))
            if "trace" in args:
                context["trace"] = self._trace(scene, args["trace"])
            return dict(
                context,
                catalogRevision=self.catalog_revision,
                custom=custom,
                **scene.data(),
            )
        if action == "capacity":
            if "revision" in args or "session" in args:
                self._guard(args)
            self._require_document()
            return dict(context, **edits.slot_capacity(self.scene.root, self.catalog, args))
        if action == "fabrication":
            import fabrication

            self._guard(args)
            self._require_document()
            return dict(context, **fabrication.preview(self.scene, args))
        if action == "properties":
            from property_info import properties

            self._require_document()
            fields = properties(self.scene, args["id"], args.get("component"), args.get("index"),
                                key=args.get("key"), detail=args.get("detail", False))
            return dict(context, scope=self.scope, **fields)
        if action == "inspect":
            self._require_document()
            ids = args.get("ids") or [args.get("id")]
            if args.get("recipes"):
                import fabrication

                if len(ids) != 1:
                    raise ValueError("查看配方时请选择一台设备。")
                query = {k: args[k] for k in ("q", "offset", "limit", "ready") if k in args}
                if args.get("recipe"):
                    query["key"] = args["recipe"]
                context["fabrication"] = fabrication.preview(self.scene, dict(query, id=ids[0]))
            return dict(
                context, items=[self.scene.inspect(i, args.get("xml"), args.get("depth", 0)) for i in ids]
            )
        if action == "find":
            self._require_document()
            return dict(context, **self.scene.find(args))
        if action == "diagnose":
            return dict(
                context,
                hasDocument=self.scene is not None,
                issues=self.scene.issues if self.scene is not None else [],
                unimportantIssues=self.scene.unimportant_issues if self.scene is not None else [],
                resources=self.catalog.warnings,
                library=self.library.warnings if self.index.done() else [],
            )
        if action == "prefabs":
            return dict(context, **self._catalog_find(args))
        if action == "packages":
            return dict(context, packages=self.catalog.packages, warnings=self.catalog.warnings)
        if action == "mods":
            return self._mods()
        if action == "library":
            self.index.result()
            if args.get("refresh"):
                self.library.refresh(self.catalog)
            rows = [
                d
                for d in self.library.entries.values()
                if all(not args.get(k) or d[k] == args[k] for k in ("kind", "source"))
                and match(args.get("q", ""), d["name"], d["display"], d["file"], d["package"])
            ]
            return dict(context, **page(rows, args), warnings=self.library.warnings)
        if action.startswith("module_"):
            response = self._module(args)
            return dict(session=self.session, revision=self.revision, **response)
        if action == "focus":
            self._guard(args)
            self._require_document()
            if "rect" in args and args["rect"] is not None:
                r = args["rect"]
                if (
                    not isinstance(r, list)
                    or len(r) != 4
                    or not all(type(x) in (int, float) for x in r)
                    or min(r[2:]) <= 0
                ):
                    raise ValueError("聚焦范围必须为 [左,上,宽,高]，宽高须为正数。")
            ids = [int(i) for i in args.get("ids", [])]
            for i in ids:
                self.scene.get(i)
            if "lighting" in args and not isinstance(args["lighting"], bool):
                raise ValueError("lighting 需要布尔值。")
            if args.get("openDevices") and (
                len(ids) not in (1, 2)
                or len(set(ids)) != len(ids)
                or any(
                    self.scene.entities[i]["kind"] != "Item" or self.scene.entities[i].get("wire")
                    for i in ids
                )
            ):
                raise ValueError("打开设备面板时请选择一台或两台设备。")
            self.focus_serial += 1
            self.focus = dict(ids=ids, rect=args.get("rect"), mode=args.get("mode", "agent"))
            if args.get("openDevices"):
                self.focus["openDevices"] = True
            if "lighting" in args:
                self.focus["lighting"] = args["lighting"]
            return self.status()
        self._guard(args)
        if action == "discard":
            return self._discard()
        if action in ("open", "new", "import", "close"):
            if self.saved != self.identity and args.get("discard") is not True:
                raise Conflict("有尚未保存的编辑。请先保存，或明确选择放弃当前修改。")
            if action == "close":
                if self.root is not None:
                    self._open(None)
            elif action == "open":
                self.index.result()
                path = self.library.path(args["key"])
                self._open(decode(path.read_bytes()), path, self.library.entries[args["key"]]["source"])
            elif action == "new":
                self._open(self._new(args["name"], args["kind"]), None, "new")
            else:
                self._open(decode(base64.b64decode(args["data"], validate=True)), None, "import")
            return self.status()
        if action == "reload":
            return self._reload()
        if action == "apply_mods":
            return self._reload(args)
        self._require_document()
        if action == "mark_issue":
            return self._mark_issue(args)
        if action == "copy":
            return self._copy(args["ids"])
        if action == "texture":
            previous_count = len(self.textures.skins)
            info = self.textures.add(self.catalog, args)
            if len(self.textures.skins) != previous_count:
                self.catalog_revision += 1
                if any(skin.identifier == info["key"] for skin in self.textures.used(self.root)):
                    self.scene = self._scene(self.root, self.scope)
                    self.identity = secrets.token_hex(6)
                    self.revision += 1
            return dict(session=self.session, revision=self.revision, catalogRevision=self.catalog_revision, **info)
        if action == "scope":
            scope = args["scope"]
            scene = self._scene(self.root, scope)
            self.scope, self.scene = scope, scene
            self.camera, self.focus = {}, None
            self.revision += 1
            return self.status()
        if action == "replace_linked":
            return self._replace_linked(args)
        if action == "edit":
            if not isinstance(args.get("dryRun", True), bool):
                raise ValueError("dryRun 仅接受 true 或 false。")
            base = self.scene
            commit = args.get("dryRun") is False
            result, scene, _ = self._edit(args, commit)
            if commit and args.get("sceneDelta") is True:
                return dict(self.status(), **self.scene.data(base), activity=list(self.activity), result=result)
            return dict(
                self.status(),
                result=result,
                affected=[
                    summary(scene.entities[i])
                    for i in result["created"] + result["changed"]
                    if i in scene.entities
                ][:100],
            )
        if action in ("undo", "redo"):
            return self._restore(action == "undo", args)
        if action == "export":
            root, purchase, _ = self._export(args)
            skins = self.textures.used(root)
            if args.get("pack") is True:
                return package_zip(root, self.version, skins, purchase if purchase and purchase["enabled"] else None)
            if skins:
                raise ValueError("蓝图包含自定义贴图，请导出完整的 Mod 压缩包或保存为项目。")
            return encode(root)
        if action in ("save", "publish"):
            return self._save(args)
        raise ValueError(f"未知操作 {action}")
