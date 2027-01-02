import asyncio
import base64
import os
import socket
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image

from agent import Client, _campaign_save, _prepare_transfer, schema
from blueprint import DEFAULT_GAME, decode, kind_of
from edits import apply
from installation import BASE
from scene import Scene

GAME = Path(os.environ.get("BAROTRAUMA_DIR", DEFAULT_GAME))


def stamp(state):
    return {"session": state["session"], "revision": state["revision"]}


class AgentTests(unittest.TestCase):
    def test_local_port_shared_by_canvas_and_client(self):
        with patch.dict(os.environ, SUBSTUDIO_PORT="21841"):
            self.assertEqual(schema()["canvas"], Client().origin + "/?agent=1")
            self.assertEqual(Client(port=21842).port, 21842)
        for port in ("wrong", "0", "65536"):
            with self.subTest(port=port), patch.dict(os.environ, SUBSTUDIO_PORT=port):
                with self.assertRaisesRegex(ValueError, "SUBSTUDIO_PORT"):
                    Client()

    def test_guards_before_connecting(self):
        async def exercise():
            client = Client(port=65535)
            for request in (
                {"action": "save", "revision": 1},
                {"action": "undo", "session": "s"},
                {"action": "texture", "path": "图案.png"},
                {"action": "texture", "path": "project.xml", "session": "s", "revision": 1},
                {"action": "snapshot", "operations": []},
                {"action": "snapshot", "mode": "palette", "keys": []},
                {"action": "snapshot", "mode": "palette", "key": "ship", "keys": ["pump"]},
                {"action": "snapshot", "key": "ship", "operations": []},
                {"action": "snapshot", "scope": 0, "key": "ship"},
                {"action": "save_options", "scope": 0, "description": "子艇", "session": "s", "revision": 1},
                {"action": "replace_linked", "scope": 0, "key": "ship", "path": "a.sub", "session": "s", "revision": 1},
                {"action": "replace_linked", "key": "ship", "session": "s", "revision": 1},
                {"action": "replace_linked", "scope": 0, "key": "ship", "dryRun": False, "session": "s", "revision": 1},
                {"action": "edit", "session": "s", "revision": 1, "dryRun": "true"},
                {"action": "extract_submarine", "path": ["a.save", "b.save"]},
                {"action": "extract_submarine", "path": "a.save", "destination": "custom"},
            ):
                with self.assertRaises(ValueError):
                    await client.call(request)

        asyncio.run(exercise())

    def test_campaign_folder_requires_one_save(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        directory = root / "联机"
        directory.mkdir()
        (directory / "战役.save.bk0").touch()
        (directory / "战役_CharacterData.xml").touch()
        with self.assertRaisesRegex(ValueError, "^请选中一份存档$"):
            _campaign_save(str(root))
        save = directory / "战役.SAVE"
        save.touch()
        self.assertEqual(_campaign_save(str(root)), save)
        (root / "单人.save").touch()
        with self.assertRaisesRegex(ValueError, "^请选中一份存档$"):
            _campaign_save(str(root))
        self.assertEqual(_campaign_save(str(save)), save)

    def test_campaign_upload_keeps_paths_local_and_releases_preview_or_failure(self):
        source = Path(self.enterContext(TemporaryDirectory())) / "联机 #1+测试.save"
        source.write_bytes(b"input")
        client = Client()
        info = dict(save=source.name, name="原鲸级", mode="multiplayer")

        def request(method, path, body=None):
            if path.startswith("/api/campaign?"):
                self.assertEqual(method, "POST")
                self.assertEqual(parse_qs(urlsplit(path).query), {"name": [source.name]})
                self.assertEqual(body.read(), b"input")
                return dict(info, token="sample")
            self.assertEqual(path, "/api/campaign/sample")
            if method == "POST":
                self.assertEqual(body, {"destination": "local"})
                raise ValueError("名称冲突")

        with patch.object(client, "_send", side_effect=request) as send:
            self.assertEqual(client._extract_submarine(source, None), info)
            send.assert_called_with("DELETE", "/api/campaign/sample")
            send.reset_mock()
            with self.assertRaisesRegex(ValueError, "名称冲突"):
                client._extract_submarine(source, "local")
            send.assert_called_with("DELETE", "/api/campaign/sample")

    def test_texture_and_archive_requests(self):
        with TemporaryDirectory() as folder:
            image = Path(folder) / "水泵 外观.PNG"
            Image.new("RGBA", (80, 32), (32, 128, 225, 190)).save(image)
            data = dict(action="texture", path=str(image), base="pump", name="水泵外观")
            self.assertIsNone(_prepare_transfer(data))
            self.assertNotIn("path", data)
            self.assertEqual(data["base"], "pump")
            with Image.open(BytesIO(base64.b64decode(data["data"]))) as decoded:
                self.assertEqual(decoded.size, (80, 32))
                self.assertEqual(decoded.getpixel((0, 0))[-1], 190)
            for extension, packed in ((".ZIP", True), (".sub", False)):
                target = Path(folder) / ("导出" + extension)
                args = dict(action="export", path=str(target))
                self.assertEqual(_prepare_transfer(args), target.resolve())
                self.assertEqual(args, dict(action="export", pack=packed))
                self.assertFalse(target.exists())

    def test_hull_example_connects_both_rooms(self):
        root = ET.Element("Submarine", type="Outpost")
        empty = SimpleNamespace(texts={}, prefabs={}, key=lambda kind, identifier: identifier)
        left, right, gap = apply(root, empty, schema()["hull"]["operations"])["created"]
        scene = Scene(root, empty)
        self.assertEqual(scene.get(gap)["sides"], [left, right])
        self.assertEqual(scene.overview()["rooms"][0]["adjacent"], [right])

    def test_assembly_xml_transfer(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "组合.xml"
            path.write_bytes(b"<ItemAssembly/>")
            operation = {"op": "paste", "assemblyPath": str(path), "x": 8, "y": 0}
            args = dict(action="edit", operations=[operation])
            _prepare_transfer(args)
            self.assertIn("assemblyPath", operation)
            self.assertNotIn("assemblyPath", args["operations"][0])
            self.assertEqual(base64.b64decode(args["operations"][0]["data"]), path.read_bytes())
            with self.assertRaises(ValueError):
                _prepare_transfer(dict(action="module_import", path="config.txt"))
            with self.assertRaises(ValueError):
                _prepare_transfer(dict(action="module_delete", path=str(path)))

    @unittest.skipUnless(
        (GAME / "Content/Submarines/Dugong.sub").is_file(),
        "需要本机游戏。",
    )
    def test_stdio_snapshot_edit_and_save(self):
        from server import LocalEditor

        async def exercise():
            with TemporaryDirectory() as folder, socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
                editor = LocalEditor(GAME, port, Path(folder))
                editor.create_server()
                service = asyncio.create_task(editor.server.serve(sockets=[listener]))
                try:
                    while not editor.server.started:
                        if service.done():
                            await service
                            self.fail("未能启动独立测试服务。")
                        await asyncio.sleep(0.05)
                    await self._session(port, Path(folder))
                finally:
                    editor.server.should_exit = True
                    await service

        asyncio.run(exercise())

    async def _turret_trial(self, call, before):
        example = schema()["turret"]["preview"]
        ids = example["ids"]
        original = (await call("survey", ids=ids, system="weapons", image=False))["items"][0]["turret"]
        preview = await call(
            "snapshot", ids=ids, mode=example["mode"], operations=example["operations"], **stamp(before)
        )
        self.assertFalse(preview["result"]["committed"])
        arc = preview["turretArc"]
        self.assertEqual((arc["id"], arc["limits"], arc["span"], arc["center"]), (4, [315, 405], 90, 360))
        for actual, expected in zip(arc["pivot"], original["pivot"], strict=True):
            self.assertAlmostEqual(actual, expected, delta=0.01)
        for handle in ("min", "center", "max"):
            x, y = arc["handles"][handle]
            self.assertTrue(0 <= x < preview["width"] and 0 <= y < preview["height"])
        self.assertLess(arc["handles"]["min"][1], arc["handles"]["center"][1])
        self.assertLess(arc["handles"]["center"][1], arc["handles"]["max"][1])
        self.assertEqual((await call("inspect", ids=ids))["items"][0]["turret"]["limits"], original["limits"])
        changed = await call("edit", operations=example["operations"], dryRun=False, **stamp(before))
        saved = await call("snapshot", ids=ids, mode="design", **stamp(changed))
        self.assertEqual(saved["turretArc"]["limits"], arc["limits"])
        self.assertFalse((await call("snapshot", ids=ids, mode="clean")).get("turretArc"))
        restored = await call("document", action="undo", **stamp(changed))
        self.assertEqual((await call("inspect", ids=ids))["items"][0]["turret"]["limits"], original["limits"])
        return restored

    async def _linked_trial(self, call, mcp, directory, edited, main):
        status = await call("document", action="scope", scope=-1, **stamp(edited))
        child = main.find("LinkedSubmarine")
        view = await call("snapshot", scope=0, mode="clean", **stamp(status))
        self.assertEqual((view["scope"], view["name"], view["kind"]), (0, child.get("name"), "Shuttle"))
        options = await call("save_options", scope=0, **stamp(status))
        self.assertEqual(options["description"], child.get("description"))
        invalid = await mcp.call_tool("document", dict(action="save", scope=False, name="误选", **stamp(status)))
        self.assertTrue(invalid.isError)
        invalid = await mcp.call_tool("snapshot", dict(
            scope=0, operations=[dict(op="meta", attrs={"description": "预演"})], **stamp(status)
        ))
        self.assertTrue(invalid.isError)
        path = directory / "独立穿梭艇.sub"
        result = await call("document", action="export", scope=0, path=str(path), name=path.stem, **stamp(status))
        self.assertEqual(result["savedScope"], 0)
        single = decode(path.read_bytes())
        self.assertEqual((single.tag, kind_of(single), single.get("name")), ("Submarine", "Shuttle", path.stem))
        self.assertEqual(single.get("description"), child.get("description"))
        self.assertNotEqual(single.get("previewimage"), main.get("previewimage"))
        self.assertTrue(single.get("previewimage"))
        self.assertEqual(len(single), len(child))
        self.assertFalse({"linkedto", "originalmyport", "filepath", "pos"} & single.attrib.keys())
        project = await call("document", action="save", scope=0, name="备用艇", ship={"price": 98765}, **stamp(status))
        self.assertEqual((project["scope"], project["savedScope"], stamp(project)), (-1, 0, stamp(status)))
        self.assertTrue(project["dirty"])
        self.assertEqual(decode(Path(project["path"]).read_bytes()).get("price"), "98765")
        choices = await call("search", source="library", origin="project", kind="Shuttle", q="备用艇")
        for source, name in ((dict(path=str(path)), path.stem), (dict(key=choices["items"][0]["key"]), "备用艇")):
            args = dict(action="replace_linked", scope=0, port=1, **source, **stamp(status))
            preview = await call("document", **args)
            self.assertEqual((preview["oldName"], preview["name"], preview["childPort"]), (child.get("name"), name, 1))
            self.assertFalse(preview["committed"])
            changed = await call("document", **args, token=preview["token"], dryRun=False)
            self.assertTrue(changed["committed"])
            self.assertEqual((await call("overview", section="status"))["linked"][0], name)
            self.assertEqual((await call("history", limit=1))["items"][0]["by"], "MCP")
            status = await call("document", action="undo", **stamp(changed))
            self.assertEqual((status["scope"], status["linked"][0]), (-1, child.get("name")))

    async def _session(self, port, directory):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command="cmd.exe",
            args=["/d", "/c", str(BASE / "Agent.cmd"), "mcp"],
            env={"SUBSTUDIO_PORT": str(port)},
            cwd=directory,
        )
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as mcp:
            await mcp.initialize()
            self.assertIn("extract_submarine", [tool.name for tool in (await mcp.list_tools()).tools])

            async def call(tool, **kwargs):
                response = await mcp.call_tool(tool, kwargs)
                self.assertFalse(response.isError, response.content[-1])
                if tool == "snapshot":
                    self.assertEqual(response.content[0].mimeType, "image/png")
                    self.assertEqual(response.structuredContent["failed"], [])
                if tool == "survey" and kwargs.get("image", True):
                    self.assertEqual(response.content[0].mimeType, "image/png")
                    self.assertEqual(response.structuredContent["picture"]["failed"], [])
                return response.structuredContent

            initial = await call("overview")
            self.assertEqual((await call("selection"))["state"], "noDocument")
            self.assertFalse(initial["hasDocument"])
            self.assertIsNone(initial["name"])
            mods = await call("overview", section="mods")
            self.assertEqual(mods["enabled"], mods["gameEnabled"])
            self.assertTrue(mods["core"]["core"])
            rejected = await mcp.call_tool("apply_mods", dict(**stamp(mods), token="stale", enabled=[]))
            self.assertTrue(rejected.isError)
            self.assertEqual(stamp(initial), stamp(await call("overview", section="status")))
            self.assertFalse((await call("survey", image=False))["hasDocument"])
            empty_shot = await mcp.call_tool("snapshot", dict(mode="clean"))
            self.assertTrue(empty_shot.isError)
            self.assertIn("没有打开", empty_shot.content[-1].text)
            game_file = GAME / "Content/Items/Assemblies/AirlockPump.xml"
            if game_file.exists():
                result = await call("module", action="list", source="game", q="airlockpump")
                row = next(item for item in result["items"] if item["identifier"] == "airlockpump")
                assembly = dict(assemblyKey=row["key"], token=row["token"])
                self.assertGreater(row["wires"], 0)
                await call("snapshot", mode="wires", **assembly)
                await call("snapshot", mode="design", assemblyPath=str(game_file))
                args = dict(action="import", path=str(game_file), name="气闸排水", **stamp(initial))
                self.assertFalse((await call("module", **args))["committed"])
                self.assertTrue((await call("module", **args, dryRun=False))["committed"])
                self.assertEqual(len((await call("module", action="list", q="气闸排水"))["items"]), 1)
                self.assertFalse((await call("overview", section="status"))["hasDocument"])
                active = await call("document", action="new", name="组合放置", kind="Player", **stamp(initial))
                paste = dict(op="paste", x=152, y=32, **assembly)
                await call("snapshot", mode="wires", operations=[paste], **stamp(active))
                inserted = await call("module", action="insert", x=152, y=32, dryRun=False, **assembly, **stamp(active))
                self.assertEqual(len(inserted["result"]["pasted"]), row["count"])
                initial = await call("document", action="close", discard=True, **stamp(inserted))
            ships = await call("search", source="library", origin="vanilla", kind="Player", q="Dugong")
            source = next(s for s in ships["items"] if s["file"] == "Dugong.sub")
            preview = await call("snapshot", key=source["key"], mode="clean", lighting=True, lightTime=0.25)
            self.assertTrue(preview["lighting"])
            self.assertEqual(preview["lightTime"], 0.25)
            self.assertEqual(stamp(await call("overview")), stamp(initial))
            before = await call("document", action="open", key=source["key"], **stamp(initial))
            self.assertEqual((await call("selection", image=True))["state"], "noWindow")
            self.assertEqual((await call("help", query="改接电线"))["items"][0]["operation"], "rewire")
            rewire = await call("help", operation="rewire")
            self.assertEqual(rewire["example"]["op"], "rewire")
            field = await call("properties", id=274, component="Pump", key="MaxFlow", detail=True)
            flow = field["components"][0]["fields"]["MaxFlow"]
            self.assertEqual(flow["value"], "600")
            self.assertTrue(flow["writable"])
            self.assertEqual(stamp(field), stamp(before))
            removal = await call("edit", operations=[dict(op="remove", ids=[328])], impact=True, **stamp(before))
            self.assertEqual(removal["result"]["impact"]["collateral"]["count"], 10)
            self.assertFalse(removal["result"]["committed"])
            for op, message in (
                (dict(op="meta", attrs={"cargoCapacity": "104; ; ; ;"}), "货物容量"),
                (dict(op="set", id=240, attrs={"SpriteColor": "255,255,; ;255,255"}), "贴图颜色"),
            ):
                for dry_run in (True, False):
                    response = await mcp.call_tool("edit", dict(**stamp(before), operations=[op], dryRun=dry_run))
                    self.assertTrue(response.isError)
                    self.assertIn(message, response.content[-1].text)
                    self.assertEqual(stamp(before), stamp(await call("overview", section="status")))
            settings = await call("save_options")
            self.assertGreaterEqual(settings["ship"]["minPrice"], 1000)
            proposal = await call("save_options", ship={"price": 98765}, **stamp(before))
            self.assertEqual(proposal["ship"]["price"], 98765)
            self.assertFalse(proposal["committed"])
            unavailable = await call("propose", operations=[dict(op="remove", ids=[328])],
                                     label="核对拆线", **stamp(before))
            self.assertEqual(unavailable["state"], "unavailable")
            self.assertEqual((await call("proposal_status", id="unknown"))["state"], "expired")
            note = await call("annotate", **stamp(before), items=[dict(id=274, pin="power_in", label="供电")])
            self.assertTrue((await call("annotate", **stamp(before), clear=note["handle"]))["cleared"])
            self.assertEqual(stamp(before), stamp(await call("overview")))
            before = await self._turret_trial(call, before)
            records = await call("history", source="MCP", details=True)
            self.assertTrue(any(row.get("changes") for row in records["items"]))
            cabinets = await call("search", q="mediumwindowedsteelcabinet", contained=False)
            cabinet = cabinets["items"][0]["id"]
            container = (await call("inspect", ids=[cabinet]))["items"][0]["containers"][0]
            slot = next(i for i, ids in enumerate(container["slots"]) if not ids)
            request = dict(container=cabinet, slot=slot, identifier="steel")
            capacity = await call("slot_capacity", **request)
            self.assertEqual(stamp(capacity), stamp(before))
            self.assertEqual(capacity["used"], 0)
            self.assertEqual(capacity["remaining"], capacity["limit"])
            self.assertGreaterEqual(capacity["limit"], 2)
            trial = await call("edit", operations=[dict(op="stock", count=2, **request)], **stamp(capacity))
            self.assertEqual(len(trial["result"]["created"]), 2)
            self.assertEqual(stamp(trial), stamp(before))
            pump_report = await call("survey", room="ballasttank", side="right", system="pumps")
            self.assertEqual(stamp(pump_report), stamp(before))
            self.assertEqual(pump_report["items"][0]["id"], 274)
            self.assertEqual(len(pump_report["picture"]["panels"]), 2)
            for panel in pump_report["picture"]["panels"]:
                label = next(l for l in panel["labels"] if l["id"] == 274)
                x, y = label["point"]
                self.assertAlmostEqual((x - panel["x"]) / panel["zoom"] + panel["rect"][0], 1159, delta=1.1)
                self.assertAlmostEqual(panel["rect"][1] - (y - panel["y"]) / panel["zoom"], -344, delta=1.1)
            labeled = await call("snapshot", mode="wires", ids=[154, 274, 328], annotate=[154, 274, 328, 575])
            self.assertEqual({l["id"] for l in labeled["labels"]}, {154, 274, 328, 575})
            self.assertFalse(labeled["unlabeled"])
            self.assertEqual(next(l for l in labeled["labels"] if l["id"] == 575)["world"][1], -160)
            self.assertNotIn("picture", await call("survey", q="#274", image=False))
            held = await call("snapshot", mode="agent", ids=[655], annotate=[655])
            self.assertEqual(held["unlabeled"], [dict(id=655, reason="contained", owner=267)])
            self.assertEqual(held["labels"][0]["id"], 267)
            ships = await call("search", source="library", origin="vanilla", kind="Shuttle", limit=1)
            shuttle = ships["items"][0]
            view = await call("snapshot", mode="clean", key=shuttle["key"], width=640, height=360)
            self.assertEqual((view["name"], view["kind"], view["scope"]), (shuttle["name"], "Shuttle", -1))
            self.assertEqual(stamp(await call("overview", section="status")), stamp(before))
            keys = ["pump", "junctionbox", "reactor1"]
            palette = await call("snapshot", mode="palette", keys=keys)
            self.assertNotIn("pixelToWorld", palette)
            self.assertEqual([label["key"] for label in palette["labels"]], keys)
            batch = schema()["edit"]["operations"]
            preview = await call(
                "snapshot",
                operations=batch,
                width=800,
                height=450,
                rect=schema()["preview"]["rect"],
                **stamp(before),
            )
            self.assertGreater(preview["pixelToWorld"]["unitsPerPixel"], 0)
            dry = await call("edit", operations=batch, **stamp(before))
            self.assertFalse(dry["result"]["committed"])
            self.assertEqual(stamp(dry), stamp(before))
            self.assertEqual(preview["result"]["created"], dry["result"]["created"])
            after = await call("edit", operations=batch, dryRun=False, **stamp(before))
            self.assertTrue(after["result"]["committed"])
            self.assertEqual(after["result"]["aliases"], dry["result"]["aliases"])
            pump = after["result"]["aliases"]["pump"]
            inspected = await call("inspect", ids=[pump], depth=1)
            self.assertTrue(inspected["items"][0]["network"]["edges"])
            stale = await mcp.call_tool("document", dict(action="undo", **stamp(before)))
            self.assertTrue(stale.isError)
            saved = await call("document", action="save", name="临时蓝图", ship={"price": 98765}, **stamp(after))
            entry = (await call("history", entry=saved["revision"], details=True))["items"][0]
            self.assertEqual(entry["by"], "MCP")
            self.assertTrue(any(field["path"] == "ship.price" for field in entry["changes"]))
            path = Path(saved["path"])
            self.assertEqual(path.parent, directory)
            root = decode(path.read_bytes())
            with Image.open(BytesIO(base64.b64decode(root.get("previewimage")))) as image:
                self.assertEqual(image.size, (640, 360))
                self.assertEqual(image.getpixel((0, 0))[-1], 0)
                self.assertIsNotNone(image.getbbox())
            texture = directory / "图案.png"
            Image.new("RGBA", (16, 16), (255, 170, 0, 180)).save(texture)
            skin = await call("import_texture", path=str(texture), base="pump", **stamp(saved))
            decal = await call("import_texture", fromPrefab="button", name="自定义标牌", **stamp(saved))
            operations = [
                {"op": "skin", "id": pump, "key": skin["key"]},
                {"op": "add", "identifier": decal["key"], "x": 400, "y": 200},
            ]
            preview = await call("snapshot", operations=operations, ids=[pump], **stamp(saved))
            self.assertFalse(preview["result"]["committed"])
            changed = await call("edit", operations=operations, dryRun=False, **stamp(saved))
            updated = (await call("inspect", ids=[pump]))["items"][0]
            self.assertEqual(updated["identifier"], skin["key"])
            self.assertEqual(updated["pins"], inspected["items"][0]["pins"])
            zip_path = directory / "带贴图蓝图.zip"
            await call("document", action="export", path=str(zip_path), **stamp(changed))
            with ZipFile(zip_path) as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn("临时蓝图/Skins/Structures.xml", archive.namelist())
                self.assertIn("临时蓝图/Skins/Items.xml", archive.namelist())
                self.assertIn("临时蓝图/Skins/" + skin["key"] + ".png", archive.namelist())
            await call(
                "edit", operations=[{"op": "skin", "id": pump, "key": None}], dryRun=False, **stamp(changed)
            )
            self.assertEqual((await call("inspect", ids=[pump]))["items"][0]["identifier"], "pump")
            state = await call("overview", section="status")
            clip = await call(
                "copy_selection", ids=[pump, after["result"]["aliases"]["switch"]], **stamp(state)
            )
            self.assertEqual(stamp(clip), stamp(state))
            self.assertEqual(clip["clipboard"]["wires"], 1)
            main = next(
                e
                for e in (await call("search", source="library", origin="vanilla", q="Kastrull"))["items"]
                if e["file"] == "Kastrull.sub"
            )
            loaded = await call("document", action="open", discard=True, key=main["key"], **stamp(state))
            child = await call("document", action="scope", scope=0, **stamp(loaded))
            self.assertEqual(child["scope"], 0)
            paste = [dict(op="paste", clipboard=clip["clipboard"]["token"], x=352, y=80)]
            pasted = await call("snapshot", operations=paste, mode="wires", **stamp(child))
            self.assertEqual(len(pasted["result"]["pasted"]), 2)
            self.assertFalse(pasted["result"]["committed"])
            edited = await call(
                "edit",
                operations=[dict(op="meta", attrs={"description": "关联艇验证"})],
                dryRun=False,
                **stamp(child),
            )
            output = directory / "关联主艇.sub"
            await call("document", action="export", path=str(output), **stamp(edited))
            restored = decode(output.read_bytes())
            self.assertEqual(restored.get("name"), "Kastrull")
            self.assertEqual(restored.find("LinkedSubmarine").get("description"), "关联艇验证")
            self.assertEqual(
                Image.open(BytesIO(base64.b64decode(restored.get("previewimage")))).size, (640, 360)
            )
            self.assertEqual((await call("overview", section="status"))["scope"], 0)
            await self._linked_trial(call, mcp, directory, edited, restored)
