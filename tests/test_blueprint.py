import base64
import gzip
import os
import random
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

from blueprint import (
    DEFAULT_GAME,
    FILES,
    Library,
    decode,
    encode,
    file_stamp,
    header,
    installed_version,
    new_design,
    prepare_export,
    validate_name,
)
from catalog import Catalog
from installation import BASE
from edits import apply
from scene import Scene

GAME = Path(os.environ.get("BAROTRAUMA_DIR", DEFAULT_GAME))


class FileTests(unittest.TestCase):
    def test_file_round_trip_and_paths(self):
        root = new_design("中文蓝图", "Shuttle", "1.0", "Vanilla")
        ET.SubElement(root, "CustomModField", value="舱室 & <燃料>")
        data = encode(root)
        self.assertEqual(decode(data + b"old bytes").find("CustomModField").get("value"), "舱室 & <燃料>")
        for name in ["CON", r"..\escape", "目录/名称", "no.", ".", "..", "", "x" * 31]:
            with self.assertRaises(ValueError):
                validate_name(name)
        with self.assertRaises(ValueError):
            decode(data[:-5])

    def test_header_reads_across_chunks_and_skips_xml_prolog(self):
        preview = base64.b64encode(random.Random(5).randbytes(24000)).decode("ascii")
        xml = (
            '<?xml version="1.0" encoding="utf-8"?><!-- A > B -->'
            f'<Submarine description="A > B" previewimage="{preview}" name="中文蓝图" '
            'type="Player" tags="Shuttle" dimensions="320,160"><Hull ID="1"/></Submarine>'
        )
        with TemporaryDirectory() as folder:
            path = Path(folder) / "蓝图.sub"
            path.write_bytes(gzip.compress(xml.encode()))
            entry = header(path)
            self.assertEqual(
                (entry["name"], entry["kind"], entry["dimensions"]), ("中文蓝图", "Shuttle", "320,160")
            )
            self.assertTrue(entry["preview"])

    def test_local_update_checks_latest_disk_version(self):
        with TemporaryDirectory() as folder:
            home = Path(folder)
            lib = Library(home, home / "Projects", home / "originals")
            root = new_design("船坞", "Outpost", "1.0", "Vanilla")
            path = lib.publish(root, "1.0")
            options = dict(owner=None, source=path, stamp=file_stamp(path), harbor_stamp=None, token="test")
            root.set("description", "工作中")
            plan = lib.replacement(root, "1.0", [], None, expected=None, **options)
            lib.replacement(root, "1.0", [], None, expected=plan, **options)
            with self.assertRaisesRegex(ValueError, "已被修改"):
                lib.replacement(root, "1.0", [], None, expected=plan, **options)
            with self.assertRaisesRegex(ValueError, "同名"):
                lib.publish(root, "1.0")
            self.assertEqual(decode(path.read_bytes()).get("description"), "工作中")

    @unittest.skipUnless(
        (GAME / "Barotrauma.dll").is_file() and shutil.which("pwsh"), "需要游戏和 PowerShell 7"
    )
    def test_installed_game_loads_all_types(self):
        version = installed_version(GAME)
        catalog = Catalog(GAME)
        with TemporaryDirectory() as folder:
            home = Path(folder)
            lib = Library(home, home / "Projects", home / "originals")
            for kind in (*FILES, "Shuttle"):
                name = "SubStudio 验证 " + kind
                root = new_design(name, kind, version, catalog.packages[0]["name"])
                batch = [
                    dict(op="add", kind="Hull", rect=[-288, 160, 576, 320], attrs={"RoomName": "设备间"}),
                    dict(op="add", identifier="shella0deg", rect=[-288, 192, 576, 96]),
                    dict(op="add", identifier="battery", x=-128, y=64, **{"as": "source"}),
                    dict(op="add", identifier="smallpump", x=128, y=32, **{"as": "pump"}),
                    {"op": "connect", "from": ["source", "power_out"], "to": ["pump", "power_in"]},
                    dict(op="add", kind="WayPoint", x=0, y=0, attrs={"spawn": "Human"}),
                    dict(op="add", kind="WayPoint", x=-128, y=0, **{"as": "left"}),
                    dict(op="add", kind="WayPoint", x=128, y=0, **{"as": "right"}),
                    {"op": "link", "from": "left", "to": "right"},
                ]
                result = apply(root, catalog, batch)
                path = lib.publish(prepare_export(root, name, version), version)
                self.assertEqual(header(path)["kind"], kind)
                scene = Scene(decode(path.read_bytes()), catalog)
                self.assertEqual(scene.issues, [])
                pump = result["aliases"]["pump"]
                self.assertEqual(len(scene.inspect(pump, depth=2)["network"]["nodes"]), 2)
            process = subprocess.run(
                [
                    "pwsh",
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(BASE / "tests/Test-GameFiles.ps1"),
                    "-GameDir",
                    str(GAME),
                    "-PackageRoot",
                    str(home / "LocalMods"),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            self.assertIn("Shuttle Player SubmarineFile", process.stdout)
