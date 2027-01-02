from __future__ import annotations

import base64
import functools
import gzip
import hashlib
import io
import json
import ntpath
import os
import re
import secrets
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from contextlib import ExitStack
from pathlib import Path, PureWindowsPath


def find_game():
    if "BAROTRAUMA_DIR" in os.environ:
        return Path(os.environ["BAROTRAUMA_DIR"])
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except FileNotFoundError:
        steam = Path(os.environ["ProgramFiles(x86)"]) / "Steam"
    libraries = [steam]
    index = steam / "steamapps/libraryfolders.vdf"
    if index.is_file():
        libraries.extend(
            Path(p.replace("\\\\", "\\"))
            for p in re.findall(r'"path"\s+"([^"]+)"', index.read_text(encoding="utf-8"), re.I)
        )
    for library in libraries:
        folder = library / "steamapps/common/Barotrauma"
        if (folder / "Barotrauma.exe").is_file():
            return folder
    return steam / "steamapps/common/Barotrauma"


DEFAULT_GAME = find_game()
FILES = {
    "Player": "Submarine",
    "Outpost": "Outpost",
    "OutpostModule": "OutpostModule",
    "Wreck": "Wreck",
    "BeaconStation": "BeaconStation",
    "AIControlled": "NonPlayerSubmarine",
    "Ruin": "OutpostModule",
}
LIMIT = 512 * 1024 * 1024


def installed_version(game: Path) -> str:
    exe = game / "Barotrauma.exe"
    if not exe.is_file():
        raise ValueError(f"找不到 {exe}，请用 BAROTRAUMA_DIR 指定游戏目录。")
    import win32api

    info = win32api.GetFileVersionInfo(str(exe), "\\")
    major, minor = info["FileVersionMS"], info["FileVersionLS"]
    return f"{major >> 16}.{major & 65535}.{minor >> 16}.{minor & 65535}"


def reserved_name(name: str) -> bool:
    if name.endswith((" ", ".")):
        return True
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def validate_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip() or len(name.encode("utf-16-le")) > 60:
        raise ValueError("名称应为 1 到 30 个字符。")
    if name != name.strip() or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or reserved_name(name):
        raise ValueError("名称不能包含路径分隔符、Windows 保留名、首尾空格或末尾的句点。")
    return name


def kind_of(root: ET.Element) -> str:
    kind = root.get("type", "Player")
    tags = root.get("tags", "0")
    if kind == "Player" and ("shuttle" in tags.lower() or (tags.isdecimal() and int(tags) & 1)):
        return "Shuttle"
    return "AIControlled" if kind == "EnemySubmarine" else kind


def new_design(name: str, kind: str, version: str, core: str) -> ET.Element:
    if kind not in (*FILES, "Shuttle"):
        raise ValueError("未知蓝图类型")
    attrs = dict(
        name=validate_name(name),
        description="",
        type="Player" if kind == "Shuttle" else kind,
        tags="Shuttle" if kind == "Shuttle" else "0",
        tier="1",
        price="1000",
        initialsuppliesspawned="false",
        ismanuallyoutfitted="false",
        dimensions="0,0",
        gameversion=version,
        requiredcontentpackages=core,
        recommendedcrewsizemin="1",
        recommendedcrewsizemax="2",
        recommendedcrewexperience="CrewExperienceLow",
    )
    if kind == "Player":
        attrs["class"] = "Scout"
    elif kind in ("OutpostModule", "Ruin"):
        attrs.update(
            flags="ruin" if kind == "Ruin" else "hallway",
            allowattachto="any",
            MaxCount="1",
            Commonness="10",
            GapPositions="None",
        )
    elif kind in ("Wreck", "BeaconStation", "AIControlled"):
        attrs.update(MinLevelDifficulty="0", MaxLevelDifficulty="100")
        if kind == "BeaconStation":
            attrs.update(
                Placement="Bottom",
                AllowDamagedWalls="True",
                AllowDamagedDevices="True",
                AllowDisconnectedWires="True",
            )
        elif kind == "AIControlled":
            attrs.update(Reward="1000", PreferredDifficulty="10", Commonness="100", MissionTags="")
        else:
            attrs["WreckContainsThalamus"] = "No"
    return ET.Element("Submarine", attrs)


def parse_xml(xml: bytes) -> ET.Element:
    if b"<!DOCTYPE" in xml:
        raise ValueError("蓝图不应包含 DTD 声明。")
    try:
        root = ET.fromstring(
            xml, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
        )
    except ET.ParseError as error:
        raise ValueError(f"无法解析蓝图 XML · {error}") from error
    if root.tag != "Submarine":
        raise ValueError("请选择以 Submarine 为根元素的 .sub 文件。")
    return root


def decode(data: bytes) -> ET.Element:
    try:
        stream = zlib.decompressobj(31)
        xml = stream.decompress(data, LIMIT)
    except zlib.error as error:
        raise ValueError("无法解压 .sub，请检查文件是否完整。") from error
    if not stream.eof:
        raise ValueError("蓝图数据不完整，或已超过游戏的解压大小限制。")
    return parse_xml(xml)


def encode(root: ET.Element) -> bytes:
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if len(xml) > LIMIT:
        raise ValueError("蓝图超过游戏支持的大小。")
    parse_xml(xml)
    return gzip.compress(xml, compresslevel=5, mtime=0)


def header(path: Path) -> dict:
    parser = ET.XMLPullParser(["start"])
    stream = zlib.decompressobj(31)
    with path.open("rb") as src:
        while block := src.read(8192):
            xml = stream.decompress(block)
            while xml:
                part, marker, xml = xml.partition(b">")
                parser.feed(part + marker)
                if not marker and not stream.eof:
                    continue
                parser.flush()
                for _, root in parser.read_events():
                    if root.tag != "Submarine":
                        raise ValueError("缺少 Submarine 元素")
                    return dict(
                        name=root.get("name") or path.stem,
                        kind=kind_of(root),
                        dimensions=root.get("dimensions", ""),
                        tier=root.get("tier", ""),
                        submarineClass=root.get("class", ""),
                        preview=bool(root.get("previewimage")),
                    )
    raise ValueError("缺少根元素")


def file_stamp(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def library_key(path: Path) -> str:
    return hashlib.blake2s(str(path).casefold().encode(), digest_size=10).hexdigest()


def atomic_save(path: Path, data: bytes, replace: bool = False) -> None:
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".substudio-", delete=False)
    tmp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        if replace:
            tmp_path.replace(path)
        else:
            tmp_path.rename(path)
    finally:
        tmp_path.unlink(missing_ok=True)


class Library:
    def __init__(self, game: Path, projects: Path, extracted: Path):
        self.game = game.resolve()
        self.projects = projects.resolve()
        self.extracted = extracted.resolve()
        self.locals = self.game / "LocalMods"
        self.paths: dict[str, Path] = {}
        self.entries: dict[str, dict] = {}
        self.warnings: list[str] = []

    def refresh(self, catalog) -> None:
        self.entries.clear()
        self.paths.clear()
        self.warnings.clear()
        local = self.locals.resolve()
        core = (self.game / "Content").resolve()
        seen = set()

        def register(path: Path, source: str | None, package: str = ""):
            if path in seen:
                return
            path = path.resolve()
            key = library_key(path)
            if key in self.paths:
                return
            try:
                stamp = file_stamp(path)
                entry = self._metadata(path, stamp)
            except FileNotFoundError:
                self.warnings.append(f"找不到蓝图 · {path.name} · {package}")
                return
            except (ValueError, ET.ParseError, OSError, EOFError, zlib.error) as exc:
                self.warnings.append(f"{path.name} · {exc}")
                return
            if source is None:
                source = "local" if path.is_relative_to(local) else "mod"
                if path.is_relative_to(core):
                    source = "vanilla"
            seen.add(path)
            self.paths[key] = path
            self.entries[key] = dict(
                entry,
                key=key,
                source=source,
                package=package,
                file=path.name,
                modified=stamp[0] // 10**6,
                display=catalog.texts.get("submarine.name." + entry["name"].lower(), entry["name"]),
            )

        for top, where in [(self.projects, "project"), (self.extracted, "extracted")]:
            for path in top.glob("*.sub"):
                register(path, where)
        for _, path, package in catalog.files:
            if path.suffix.lower() == ".sub":
                register(path, None, package)
        for path in self.locals.rglob("*.sub"):
            register(path, "local", path.parent.name)
        for path in core.rglob("*.sub"):
            if path.name != "AnimEditor.sub":
                register(path, "vanilla", "Vanilla")

    @staticmethod
    @functools.lru_cache(maxsize=2048)
    def _metadata(path, stamp):
        return header(path)

    def path(self, key: str) -> Path:
        if key not in self.paths:
            raise ValueError("蓝图不在当前文件库中，请刷新后重新选择。")
        return self.paths[key]

    def preview(self, key: str) -> bytes:
        value = decode(self.path(key).read_bytes()).get("previewimage")
        if not value:
            raise ValueError("蓝图未附带预览图。")
        return base64.b64decode(value)

    def _receipt(self, target):
        receipt = self.projects / ".published" / (library_key(target) + ".json")
        if receipt.resolve() != receipt or receipt.is_relative_to(self.locals):
            raise ValueError("导出记录路径不安全。")
        return receipt

    def _read_receipt(self, target):
        receipt = self._receipt(target)
        if not receipt.is_file():
            return None
        try:
            record = json.loads(receipt.read_bytes())
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        tracked = record.get("files") if isinstance(record, dict) else None
        if not isinstance(tracked, dict) or target.name not in tracked or "filelist.xml" not in tracked:
            return None
        return record

    def publication(self, target, owner, files=None):
        record = self._read_receipt(target)
        if not record or record.get("owner") != owner:
            return None
        if files is None:
            files = _package_files(target.parent)
        return record if record["files"].items() <= files.items() else None

    def bind_project(self, project, document, rollback):
        target = self.locals / project.stem / project.name
        if not target.is_file() or target.resolve() != target:
            return
        prior = self._read_receipt(target)
        if not prior:
            return
        receipt = self._receipt(target)
        key = library_key(project)
        if prior.get("owner") == key:
            receipt.unlink()
        elif document and prior.get("owner") == document and prior["files"].items() <= _package_files(target.parent).items():
            atomic_save(receipt, json.dumps(dict(prior, owner=key)).encode(), replace=True)
        else:
            return
        rollback.callback(atomic_save, receipt, json.dumps(prior).encode(), replace=True)

    def publish(self, root, version, skins=(), *, purchase=None, owner=None):
        name = validate_name(root.get("name", ""))
        package = self.locals / name
        target = package / f"{name}.sub"
        self.locals.mkdir(exist_ok=True)
        if self.locals.resolve() != self.locals or package.is_symlink() or package.is_junction():
            raise ValueError("无法导出到链接目录。")
        if package.exists():
            raise ValueError("本地已有同名 Mod，请改用新名称。")
        with tempfile.TemporaryDirectory(dir=self.locals, prefix=".substudio-") as staging:
            stage = Path(staging) / name
            write_package(stage, root, version, skins, purchase)
            receipt = self._receipt(target)
            if owner:
                receipt.parent.mkdir(parents=True, exist_ok=True)
                record = dict(owner=owner, files=_package_files(stage))
            stage.rename(package)
            if owner:
                try:
                    atomic_save(receipt, json.dumps(record).encode(), replace=True)
                except OSError:
                    package.rename(stage)
                    raise
        return target

    def replacement(self, root, version, skins, purchase, *, owner, source, stamp, harbor_stamp,
                    token, expected):
        name = validate_name(root.get("name", ""))
        folder = self.locals / name
        target = folder / f"{name}.sub"
        if self.locals.resolve() != self.locals or folder.resolve() != folder or not folder.is_dir():
            raise ValueError("本地 Mod 路径不安全或已变化，请另取新名称。")
        files = _package_files(folder)
        if source:
            if source != target or not target.is_file() or file_stamp(target) != stamp:
                raise ValueError("磁盘上的本地 Mod 已被修改或删除，请先另存为项目并核对两份改动。")
            if skins:
                from skinpack import check_local_artwork

                check_local_artwork(self.game, folder, skins)
        prior = self.publication(target, owner, files)
        if not source and not prior:
            raise ValueError("同名 Mod 并非此项目导出或文件已变化，请另取新名称。")
        tracked = prior["files"] if prior else {}
        try:
            parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
            manifest = ET.parse(folder / "filelist.xml", parser=parser).getroot()
            previous = decode(target.read_bytes())
        except (OSError, ValueError, ET.ParseError) as exc:
            raise ValueError("无法确认同名 Mod 的内容，请另取新名称。") from exc
        kind = kind_of(root)
        ship_tags = {tag.lower() for tag in FILES.values()} | {"enemysubmarine"}
        ships = [node for node in manifest.iter() if isinstance(node.tag, str) and node.tag.lower() in ship_tags]
        if (manifest.tag.lower() != "contentpackage" or manifest.get("name") != name
                or manifest.get("corepackage", "false").lower() != "false"
                or len(ships) != 1 or ships[0] not in manifest
                or ships[0].tag != FILES.get("Player" if kind == "Shuttle" else kind)
                or ships[0].get("file") != f"%ModDir%/{name}.sub"
                or previous.get("name") != name or kind_of(previous) != kind):
            raise ValueError("本地 Mod 的名称、类型或蓝图声明不匹配，请另取新名称。")
        import harbor

        if source and (folder / harbor.FILE).exists() and not purchase:
            raise ValueError("请保留港口建设选项，或换名导出独立模块。")
        backup = self.projects / ".backups" / f"{name}-{token}"
        if backup.parent.resolve() != backup.parent or backup.is_relative_to(self.locals):
            raise ValueError("备份目录不安全。")
        with tempfile.TemporaryDirectory(dir=self.locals, prefix=".substudio-") as tmp:
            stage = Path(tmp) / name
            if source:
                stage.mkdir()
                changes = {target.name: encode(root)}
                if purchase:
                    changes.update(harbor.package_changes(target, root, purchase, harbor_stamp, previous, manifest))
                for path, data in changes.items():
                    (stage / path).write_bytes(data)
            else:
                write_package(stage, root, version, skins, purchase)
            staged = _package_files(stage)
            if "checkval" in previous.attrib and "checkval" in root.attrib:
                previous.set("checkval", root.get("checkval"))
            if previous.attrib == root.attrib and ET.tostring(previous, "utf-8") == ET.tostring(root, "utf-8"):
                staged[target.name] = files[target.name]
            if not source and files.keys() & (staged.keys() - tracked.keys()):
                raise ValueError("导出将覆盖其他文件，请另取新名称。")
            removed = [] if source else sorted(tracked.keys() - staged.keys())
            changed = [path for path, digest in staged.items() if files.get(path) != digest]
            changed.sort(key=lambda path: (path == "filelist.xml", path == target.name))
            review = dict(name=name, path=str(target), files=sorted(changed), removed=removed, backup=str(backup))
            if expected is not None and expected != (review, files):
                raise ValueError("本地 Mod 已变化，请重新核对后导出。")
            if expected is None or not (changed or removed):
                return review, files
            _backup_package(folder, backup, files)
            with ExitStack() as rollback:
                for path in (*changed, *removed):
                    dest = folder / path
                    if dest.resolve() != dest:
                        raise ValueError("目标路径已改变，已取消替换。")
                    if path not in staged:
                        dest.unlink()
                    elif path in files:
                        (stage / path).replace(dest)
                    else:
                        if not dest.parent.exists():
                            dest.parent.mkdir()
                            rollback.callback(dest.parent.rmdir)
                        (stage / path).rename(dest)
                        rollback.callback(dest.unlink)
                        continue
                    rollback.callback(shutil.copy2, backup / path, dest)
                artwork = folder / "Skins"
                if any(path.startswith("Skins/") for path in removed) and not any(artwork.iterdir()):
                    artwork.rmdir()
                    rollback.callback(artwork.mkdir)
                if prior:
                    prior["files"] = tracked | staged if source else staged
                    atomic_save(self._receipt(target), json.dumps(prior).encode(), replace=True)
                rollback.pop_all()
            return review, files


def _backup_package(folder, backup, files):
    backup.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=backup.parent, prefix=".substudio-") as copying:
        candidate = Path(copying) / folder.name
        for path in files:
            dest = candidate / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / path, dest)
        if folder.resolve() != folder or _package_files(candidate) != files or _package_files(folder) != files:
            raise ValueError("备份或本地 Mod 已变化，未覆盖文件。")
        candidate.rename(backup)


def _package_files(folder):
    files = {}
    for root, directories, names in folder.walk(on_error=_raise_walk_error):
        for name in (*directories, *names):
            path = root / name
            if path.is_symlink() or path.is_junction():
                raise ValueError("本地 Mod 含链接，无法安全覆盖，请另取新名称。")
        for name in names:
            path = root / name
            with path.open("rb") as stream:
                files[path.relative_to(folder).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return files


def _raise_walk_error(error):
    raise error


def write_package(stage, root, version, skins, purchase=None):
    name = validate_name(root.get("name", ""))
    stage.mkdir()
    tag = FILES["Player" if kind_of(root) == "Shuttle" else kind_of(root)]
    manifest = ET.Element(
        "contentpackage", name=name, modversion="1.0", corepackage="False", gameversion=version
    )
    if skins:
        from skinpack import write_pack

        for kind, path in write_pack(stage, skins):
            ET.SubElement(manifest, kind, file=path)
    ET.SubElement(manifest, tag, file=f"%ModDir%/{name}.sub")
    if purchase:
        from harbor import documents, register

        register(manifest)
        for filename, data in documents(root, purchase).items():
            (stage / filename).write_bytes(data)
    (stage / (name + ".sub")).write_bytes(encode(root))
    ET.ElementTree(manifest).write(stage / "filelist.xml", encoding="utf-8", xml_declaration=True)


def package_zip(root, version, skins, purchase=None):
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="SubStudio-zip-") as folder:
        stage = Path(folder) / validate_name(root.get("name", ""))
        write_package(stage, root, version, skins, purchase)
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in stage.rglob("*"):
                if file.is_file():
                    archive.write(file, file.relative_to(folder).as_posix())
    return buf.getvalue()


def prepare_export(root: ET.Element, name: str, version: str, preview: str | None = None):
    root.set("name", validate_name(name))
    root.set("checkval", str(secrets.randbelow(2**31 - 1)))
    root.set("gameversion", version)
    if preview:
        image = base64.b64decode(preview, validate=True)
        if not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("预览图必须是 PNG。")
        root.set("previewimage", preview)
    return root
