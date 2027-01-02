import gzip
import re
import struct
import zlib
from pathlib import Path
from typing import BinaryIO
from xml.etree import ElementTree as ET

from blueprint import LIMIT, decode, reserved_name

_BAD_ARCHIVE = "无法解压这份存档，请选择完整的《潜渊症》战役存档。"
_BAD_SESSION = "存档中的 gamesession.xml 缺失或无法读取。"
_BAD_SHIP = "无法读取当前主艇「{}」，请检查存档中的潜艇文件。"


def valid_filename(name: str, extension: str = "") -> bool:
    if not name.strip(" .") or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        return False
    return not reserved_name(name + extension)


def decode_player(ship: bytes) -> ET.Element:
    root = decode(ship)
    if root.get("type", "Player").casefold() != "player":
        raise ValueError("战役主艇必须是玩家潜艇。")
    if "type" in root.attrib:
        root.set("type", "Player")
    return root


class _Session:
    def __init__(self):
        self.depth = 0
        self.mode = "unknown"
        self.name = ""

    def doctype(self, name, pubid, system):
        raise ValueError(_BAD_SESSION)

    def start(self, tag, attrs):
        if self.depth == 0:
            if tag.rsplit("}", 1)[-1].lower() != "gamesession":
                raise ValueError(_BAD_SESSION)
            self.name = attrs.get("submarine", "")
            flag = attrs.get("ismultiplayer", "").lower()
            self.mode = {"true": "multiplayer", "false": "singleplayer"}.get(flag, "unknown")
        elif self.depth == 1 and self.mode == "unknown":
            tag = tag.rsplit("}", 1)[-1].lower()
            if tag == "multiplayercampaign":
                self.mode = "multiplayer"
            elif tag in ("singleplayercampaign", "gamemode"):
                self.mode = "singleplayer"
        self.depth += 1

    def end(self, tag):
        self.depth -= 1


def _read(archive, size):
    data = archive.read(size)
    if len(data) != size:
        raise ValueError(_BAD_ARCHIVE)
    return data


def _session(archive, size):
    session = _Session()
    parser = ET.XMLParser(target=session)
    try:
        while size:
            chunk = _read(archive, min(size, 65536))
            parser.feed(chunk)
            size -= len(chunk)
        parser.close()
    except (ET.ParseError, LookupError, UnicodeError):
        raise ValueError(_BAD_SESSION) from None
    if not valid_filename(session.name, ".sub"):
        raise ValueError("存档中的主艇名称无效")
    return session


def _main_ship(archive):
    entries = {}
    session = None
    ship = None
    while header := archive.read(4):
        if len(header) != 4 or len(entries) >= 10000:
            raise ValueError(_BAD_ARCHIVE)
        (units,) = struct.unpack("<i", header)
        if not 1 <= units <= 255:
            raise ValueError(_BAD_ARCHIVE)
        name = _read(archive, units * 2).decode("utf-16-le").replace("\\", "/")
        (size,) = struct.unpack("<i", _read(archive, 4))
        start = archive.tell()
        if size < 0 or start + size > LIMIT:
            raise ValueError(_BAD_ARCHIVE)
        if not all(valid_filename(part) for part in name.split("/")):
            raise ValueError(f"存档包含不安全的条目名称「{name}」。")
        key = name.lower()
        if key in entries:
            raise ValueError(f"存档中存在重复条目「{name}」。")
        entries[key] = (start, size)
        if key == "gamesession.xml":
            session = _session(archive, size)
        elif session and key == session.name.lower() + ".sub":
            ship = _read(archive, size)
        elif archive.seek(start + size) != start + size:
            raise ValueError(_BAD_ARCHIVE)
    if not entries:
        raise ValueError(_BAD_ARCHIVE)
    if session is None:
        raise ValueError(_BAD_SESSION)
    name = session.name
    if ship is None:
        entry = entries.get(name.lower() + ".sub")
        if entry is None:
            raise ValueError(f"存档中找不到当前主艇「{name}」。")
        start, size = entry
        archive.seek(start)
        ship = _read(archive, size)
    try:
        root = decode_player(ship)
    except (ValueError, LookupError):
        raise ValueError(_BAD_SHIP.format(name)) from None
    if root.get("name") != name:
        raise ValueError(_BAD_SHIP.format(name))
    return session.mode, ship


def read_save(source: Path | BinaryIO) -> tuple[str, bytes]:
    try:
        with gzip.open(source, "rb") as archive:
            return _main_ship(archive)
    except (gzip.BadGzipFile, EOFError, zlib.error, UnicodeError) as error:
        raise ValueError(_BAD_ARCHIVE) from error
    except OSError as error:
        raise ValueError(f"无法读取战役存档 · {error}") from error
