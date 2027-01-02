from __future__ import annotations

import base64
import json
from contextlib import ExitStack
from copy import copy, deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from blueprint import atomic_save, file_stamp


def asset_folder(path: Path):
    return path.with_suffix(".assets")


def _identifiers(root):
    return {
        (node.get("identifier") or node.get("Identifier", "")).lower()
        for node in root.iter()
        if node.tag in ("Item", "Structure")
    }


def _copy_catalog(catalog):
    candidate = copy(catalog)
    candidate.prefabs = catalog.prefabs.copy()
    candidate.definitions = catalog.definitions.copy()
    return candidate


def _matches_export(catalog, skin):
    from skinpack import read_index

    prefab = catalog.prefabs[skin.identifier]
    if prefab["kind"] != skin.prefab["kind"] or not prefab.get("sprite"):
        return False
    path = catalog.textures.get(prefab["sprite"]["texture"])
    if not path or path.name != skin.identifier + ".png" or path.parent.name != "Skins":
        return False
    record = dict(identifier=skin.identifier, base=skin.base_key, name=skin.name)
    return record in read_index(path.parent.parent) and path.read_bytes() == skin.png


def _asset_stamps(directory):
    from skinpack import project_files

    folder = directory / "Skins"
    files = [directory / "Harbor.json"]
    if (folder / "index.json").is_file():
        files.extend(folder / name for name in project_files(directory))
    return {path.relative_to(directory): file_stamp(path) for path in files if path.is_file()}


def source_image(catalog, skins, args):
    if "fromPrefab" in args:
        donor = catalog.prefabs.get(args["fromPrefab"])
        if not donor or not donor.get("sprite"):
            raise ValueError("所选部件没有可读取的主贴图。")
        sprite = donor["sprite"]
        key = sprite["texture"]
        source = BytesIO(skins[key].png) if key in skins else catalog.textures[key]
        with Image.open(source) as image:
            x, y, w, h = sprite["src"]
            result = image.crop((x, y, x + w, y + h)).convert("RGBA")
    else:
        return base64.b64decode(args["data"], validate=True)
    out = BytesIO()
    result.save(out, "PNG")
    return out.getvalue()


class Textures:
    def __init__(self):
        self.skins = {}
        self._originals = {}
        self._saved_files = {}

    def register(self, catalog, skin):
        key = skin.identifier
        if key not in self.skins and key in catalog.prefabs:
            self._originals[key] = catalog.prefabs[key], catalog.definitions[key]
        self.skins[key] = skin
        catalog.prefabs[key] = skin.prefab
        catalog.definitions[key] = skin.definition

    def base_catalog(self, catalog):
        base = _copy_catalog(catalog)
        for key in self.skins:
            if key in self._originals:
                base.prefabs[key], base.definitions[key] = self._originals[key]
            else:
                del base.prefabs[key], base.definitions[key]
        return base

    def capture(self, entities):
        if not self.skins:
            return {}
        keys = {key for node in entities.values() for key in _identifiers(node)}
        return {key: deepcopy(skin) for key, skin in self.skins.items() if key in keys}

    def _needs_import(self, catalog, skin):
        key = skin.identifier
        existing = self.skins.get(key)
        if existing:
            if (existing.base_key, existing.name, existing.png) != (skin.base_key, skin.name, skin.png):
                raise ValueError(f"项目中已有同标识符的贴图「{existing.name}」，内容不同。")
            return False
        if key in catalog.prefabs and not _matches_export(catalog, skin):
            raise ValueError(f"已启用的部件与导入贴图的标识符冲突：{key}")
        return True

    def with_imports(self, catalog, captured):
        from skinpack import rebuild

        additions = [
            rebuild(catalog, skin) for skin in captured.values() if self._needs_import(catalog, skin)
        ]
        if not additions:
            return catalog, self
        candidate = _copy_catalog(catalog)
        textures = Textures()
        textures.skins = self.skins.copy()
        textures._originals = self._originals.copy()
        textures._saved_files = self._saved_files.copy()
        for skin in additions:
            textures.register(candidate, skin)
        return candidate, textures

    def add(self, catalog, args):
        from skinpack import build

        requested = args.get("base") or ""
        base = catalog.prefabs.get(requested, {}).get("skinBase", requested)
        if requested and not base:
            raise ValueError("这是独立装饰。请从原始物品或结构创建外观。")
        if base and base not in catalog.prefabs:
            raise ValueError(f"当前内容包中没有 {base}。")
        name = str(args.get("name") or "").strip()
        if not name and not base:
            name = "自定义装饰"
        png = source_image(catalog, self.skins, args)
        skin = build(catalog, base, png, name=name)
        if self._needs_import(catalog, skin):
            self.register(catalog, skin)
        return dict(
            key=skin.identifier,
            base=base,
            name=skin.name,
            width=skin.prefab["width"],
            height=skin.prefab["height"],
        )

    def restore(self, catalog, path, root):
        if not path:
            return
        folder = asset_folder(path)
        self._saved_files = _asset_stamps(folder)
        if not (folder / "Skins/index.json").is_file():
            folder = path.parent
            if not (folder / "Skins/index.json").is_file():
                return
        from skinpack import read_pack

        for skin in read_pack(folder, catalog, _identifiers(root)):
            self.register(catalog, skin)

    def preview(self, catalog, path, root):
        base = self.base_catalog(catalog)
        preview = Textures()
        preview.restore(base, path, root)
        custom = {key: base.prefabs[key] for key in self._originals.keys() & _identifiers(root)}
        custom.update(preview.preview_imports(preview.skins))
        return base, custom

    def linked_assets(self, catalog, path, root):
        from skinpack import _SKIN_ID

        assets = self
        if path:
            incoming = Textures()
            incoming.restore(self.base_catalog(catalog), path, root)
            catalog, assets = self.with_imports(catalog, incoming.skins)
        if any(_SKIN_ID.fullmatch(key) and key not in catalog.prefabs for key in _identifiers(root)):
            raise ValueError("关联艇缺少自定义贴图，请从蓝图库选择带有素材的项目。")
        return catalog, assets

    def preview_imports(self, captured):
        custom = {}
        for key in captured:
            skin = self.skins[key]
            prefab = deepcopy(skin.prefab)
            uri = "data:image/png;base64," + base64.b64encode(skin.png).decode("ascii")
            for field in ("sprite", "icon", "background", "wire"):
                graphic = prefab.get(field)
                if graphic and graphic["texture"] == key:
                    graphic["texture"] = uri
            custom[key] = prefab
        return custom

    def reloaded(self, catalog):
        from skinpack import rebuild

        fresh = Textures()
        fresh._saved_files = self._saved_files.copy()
        for skin in self.skins.values():
            fresh.register(catalog, rebuild(catalog, skin))
        return fresh

    def used(self, root):
        if not self.skins:
            return []
        keys = _identifiers(root)
        return [skin for key, skin in self.skins.items() if key in keys]

    def save(self, path, root, replace, data, harbor=None):
        target = asset_folder(path)
        skins = self.used(root)
        folder = target / "Skins"
        has_assets = (folder / "index.json").is_file() or (target / "Harbor.json").exists()
        if not skins and not harbor and not (replace and self._saved_files) and not has_assets:
            atomic_save(path, data, replace=replace)
            self._saved_files = {}
            return
        from skinpack import write_pack

        if folder.resolve() != path.parent.resolve() / target.name / "Skins":
            raise ValueError("素材目录不在当前项目中。")
        if target.exists() and not replace:
            raise ValueError(f"项目的素材目录已被占用，请另存为其他名称 · {target.name}")
        existing = _asset_stamps(target)
        if replace and existing != self._saved_files:
            raise ValueError("项目素材已被外部修改或删除，请使用新名称另存。")
        with TemporaryDirectory(prefix=".substudio-", dir=path.parent) as staging:
            stage = Path(staging) / "assets"
            stage.mkdir()
            if skins:
                write_pack(stage, skins)
            if harbor:
                (stage / "Harbor.json").write_text(json.dumps(harbor, ensure_ascii=False, indent=2), encoding="utf-8")
            saved = _asset_stamps(stage)
            for name in saved.keys() - existing.keys():
                if (target / name).exists():
                    raise ValueError(f"项目的素材文件已被占用，请另存为其他名称 · {name}")
            with ExitStack() as rollback:
                for directory in ([target, folder] if skins else [target]):
                    if not directory.exists():
                        directory.mkdir()
                        rollback.callback(directory.rmdir)
                for name in existing:
                    old = Path(staging) / name.name
                    (target / name).rename(old)
                    rollback.callback(old.rename, target / name)
                for name in sorted(saved, key=lambda n: n.name == "index.json"):
                    (stage / name).rename(target / name)
                    rollback.callback((target / name).unlink)
                atomic_save(path, data, replace=replace)
                rollback.pop_all()
            self._saved_files = saved
            if not skins and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
            if not saved and not any(target.iterdir()):
                target.rmdir()
