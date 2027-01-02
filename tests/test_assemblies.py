import base64
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from assemblies import library_name
from blueprint import DEFAULT_GAME, decode
import edits
from mod_loader import package_key
from modules import SUFFIX
from studio import Conflict, Studio

GAME = Path(os.environ.get("BAROTRAUMA_DIR", DEFAULT_GAME))
ASSEMBLY = """<ItemAssembly name="Water alarm" identifier="wateralarm" description="Water signal">
  <Item ID="5" identifier="sensor" rect="-33,8,16,16" linked="8,31" Layer="报警">
    <ConnectionPanel><output name="signal_out"><link w="9" i="0"/><link w="30" i="1"/></output></ConnectionPanel>
  </Item>
  <Item ID="8" identifier="buzzer" rect="10,8,16,16" linked="5">
    <ConnectionPanel><input name="set_state"><link w="9" i="1"/></input></ConnectionPanel>
  </Item>
  <Item ID="9" identifier="wire" rect="-49999,-11111,16,16" hideinassemblypreview="true">
    <Wire nodes="-25;0;0;16;18;0"/>
  </Item>
</ItemAssembly>"""


def encoded(text):
    return base64.b64encode(text.encode("utf8")).decode()


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.mods = self.base / "LocalMods"
        self.workshop = self.base / "Workshop"
        self.library = self.base / "Projects/.modules"
        content = self.base / "Content"
        content.mkdir()
        self.config = self.base / "config_player.xml"
        self.config.write_text(
            '<config><contentpackages><corepackage path="Content/Vanilla.xml"/>'
            '<regularpackages/></contentpackages></config>', encoding="utf8"
        )
        (content / "Vanilla.xml").write_text(
            '<contentpackage name="Vanilla"><Item file="Content/items.xml"/><Text file="Content/zh.xml"/>'
            '<ItemAssembly file="Content/alarms.xml"/></contentpackage>', encoding="utf8"
        )
        (content / "items.xml").write_text(
            '<Items><Item identifier="sensor"><Sprite sourcerect="0,0,16,16"/>'
            '<ConnectionPanel><output name="signal_out"/></ConnectionPanel></Item>'
            '<Item identifier="buzzer"><ConnectionPanel><input name="set_state"/></ConnectionPanel></Item>'
            '<Item identifier="wire"><Wire/></Item><Item identifier="case"><ItemContainer capacity="2"/></Item></Items>',
            encoding="utf8",
        )
        (content / "zh.xml").write_text(
            '<infotexts language="Simplified Chinese"><entityname.wateralarm>进水报警</entityname.wateralarm>'
            '<entitydescription.wateralarm>检测进水。</entitydescription.wateralarm></infotexts>', encoding="utf8"
        )
        self.alarm = content / "alarms.xml"
        self.alarm.write_text(ASSEMBLY, encoding="utf8")
        self.studio = Studio(self.base, self.base / "Projects", self.base / "Save", "1.0", workshop=self.workshop)
        self.addCleanup(self.studio.pool.shutdown)

    def call(self, action, **args):
        return self.studio.dispatch(dict(action=action, session=self.studio.session, revision=self.studio.revision, **args))

    def package(self, folder, name, xml, extra=""):
        path = folder / name / "filelist.xml"
        path.parent.mkdir(parents=True)
        path.write_text(
            f'<contentpackage name="{name}"><ItemAssembly file="%ModDir%/{name}.xml"/>{extra}</contentpackage>',
            encoding="utf8",
        )
        (path.parent / f"{name}.xml").write_text(xml, encoding="utf8")
        return package_key(path)

    def test_preview_and_insert_on_native_grid_with_history(self):
        row, = self.call("module_list", source="game")["items"]
        self.assertEqual(self.call("module_list", source="game", q="Alarm 进水 VANILLA 检测")["items"], [row])
        self.assertEqual(self.call("module_list", source="game", q="水泵")["items"], [])
        self.assertEqual((row["origin"], row["name"], row["description"]), ("vanilla", "进水报警", "检测进水。"))
        self.assertEqual((row["count"], row["total"], row["wires"], row["anchor"]), (2, 3, 1, [0, 0]))
        source = dict(assemblyKey=row["key"], token=row["token"])
        self.assertEqual(len(self.call("module_get", scene=True, **source)["entities"]), 3)
        self.assertFalse(self.call("status")["hasDocument"])
        self.call("new", kind="Player", name="测试艇", discard=True)
        self.call("edit", operations=[dict(op="add", identifier="sensor", x=20, y=20)], dryRun=False)
        clipboard = self.call("copy", ids=[1])["clipboard"]
        before = self.call("status")
        preview = self.call("module_insert", x=64, y=96, **source)
        self.assertFalse(preview["committed"])
        self.assertEqual(self.call("status"), before)
        result = self.call("edit", operations=[dict(op="paste", x=64, y=96, **source)], dryRun=False)["result"]
        self.assertEqual(result["created"], preview["result"]["created"])
        self.assertEqual(result["pasted"], [2, 3])
        sensor, alarm, wire = list(self.studio.root)[-3:]
        self.assertEqual(sensor.get("rect"), "31,104,16,16")
        self.assertEqual(sensor.get("Layer"), "报警")
        self.assertEqual((sensor.get("linked"), alarm.get("linked")), ("3", "2"))
        self.assertEqual([link.get("w") for link in sensor.findall(".//link")], ["4"])
        self.assertEqual(wire.find("Wire").get("nodes"), "39;96;64;112;82;96")
        self.assertIsNone(wire.get("hideinassemblypreview"))
        self.assertEqual(self.call("undo")["clipboard"], clipboard)
        self.assertEqual(len(self.studio.root), 1)
        self.call("redo")
        self.assertEqual(len(self.studio.root), 4)
        self.assertFalse(self.library.exists())

    def test_review_binds_game_assembly_and_keeps_uploaded_xml_independent_of_clipboard(self):
        self.call("new", kind="Player", name="主艇")
        self.call("view", window="editor", sequence=1, selected=[])
        row, = self.call("module_list", source="game")["items"]
        op = dict(op="paste", assemblyKey=row["key"], x=64, y=96)
        proposal = self.call("propose", operations=[op])
        self.assertEqual(proposal["created"], 3)
        self.alarm.write_text(ASSEMBLY.replace("Water signal", "Alarm"), encoding="utf8")
        self.assertEqual(self.call("proposal_apply", window="editor", id=proposal["id"])["state"], "stale")
        self.assertFalse(self.studio.undo_list)
        self.assertFalse(self.studio.scene.entities)

        proposal = self.call("propose", operations=[op])
        self.assertEqual(self.call("proposal_apply", window="editor", id=proposal["id"])["state"], "applied")
        self.call("view", window="editor", sequence=2, selected=[1])
        self.call("copy", ids=[1])
        upload = dict(op="paste", data=encoded(ASSEMBLY), filename="报警.xml", x=96, y=64)
        proposal = self.call("propose", operations=[upload], by="MCP")
        clipboard = self.call("copy", ids=[2])["clipboard"]
        review = self.call("proposal_review", window="editor", id=proposal["id"])
        self.assertEqual(review["source"], "MCP")
        self.assertEqual(self.call("proposal_apply", window="editor", id=proposal["id"])["state"], "applied")
        self.assertEqual(self.studio.root[-1].find("Wire").get("nodes"), "71;64;96;80;114;64")
        self.assertEqual(self.call("undo")["clipboard"], clipboard)
        self.assertEqual(len(self.studio.root), 3)

    def test_local_group_found_without_enabling_or_rewriting_game(self):
        before = self.config.read_bytes()
        name = "玩家预设"
        self.package(self.mods, name, ASSEMBLY.replace("wateralarm", "custom").replace("Water alarm", name))
        path = self.mods / name / (name + ".xml")
        original = path.read_bytes()
        loaded = self.call("module_list", source="game")
        item = next(v for v in loaded["items"] if v["origin"] == "local")
        self.assertEqual((item["source"], item["enabled"]), (name, False))
        args = dict(assemblyKey=item["key"], token=item["token"])
        self.assertFalse(self.call("module_import", **args)["committed"])
        self.assertFalse(self.library.exists())
        stored = self.call("module_import", dryRun=False, **args)
        self.assertEqual(stored["module"]["name"], name)
        self.assertFalse(self.call("status")["hasDocument"])
        with self.assertRaisesRegex(ValueError, "同名"):
            self.call("module_import", dryRun=False, **args)
        saved = self.library / (name + SUFFIX)
        self.assertTrue(saved.is_file())
        self.assertEqual(self.call("module_list", source="game")["items"][0]["suggestedName"], name + " (2)")
        with self.assertRaisesRegex(ValueError, "只读"):
            self.call("module_delete", dryRun=False, name=name, **args)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.config.read_bytes(), before)
        path.write_bytes(original.replace(b'signal_out', b'new_output'))
        with self.assertRaises(Conflict):
            self.call("module_import", name="改名", dryRun=False, **args)
        path.unlink()
        self.call("new", kind="Shuttle", name="异艇")
        self.assertTrue(self.call("module_insert", name=name, x=0, y=0, dryRun=False)["committed"])

    def test_active_override_and_missing_parts_follow_mod_selection(self):
        xml = ASSEMBLY.replace('identifier="sensor"', 'identifier="modded"')
        mod = self.package(self.workshop, "传感器", '<Override>' + xml + '</Override>', '<Item file="%ModDir%/modded.xml"/>')
        (self.workshop / "传感器/modded.xml").write_text('<Item identifier="modded"/>', encoding="utf8")
        self.assertEqual(len(self.call("module_list", source="game")["items"]), 1)
        item, = self.call("module_list", data=encoded(xml))["items"]
        self.assertEqual(item["missing"], ["modded"])
        self.call("module_import", data=encoded(xml), filename=None, name=None, dryRun=False)
        self.assertEqual(self.call("module_list", q="进水")["items"][0]["source"], "XML 文件")
        self.call("new", name="子艇", kind="Shuttle")
        with self.assertRaisesRegex(ValueError, "modded"):
            self.call("module_insert", name="进水报警", dryRun=False)
        self.assertEqual(len(self.studio.root), 0)
        self.call("apply_mods", enabled=[mod], token=self.call("mods")["token"])
        row, = self.call("module_list", source="game")["items"]
        self.assertEqual((row["origin"], row["missing"], row["source"]), ("mod", [], "传感器"))
        self.call("module_insert", name="进水报警", dryRun=False)
        self.assertIn("传感器", self.studio.root.get("requiredcontentpackages"))
        self.call("undo")
        self.call("module_insert", assemblyKey=row["key"], dryRun=False)
        self.assertIn("传感器", self.studio.root.get("requiredcontentpackages"))
        self.assertEqual(self.studio.root[0].get("identifier"), "modded")
        self.call("apply_mods", enabled=[], token=self.call("mods")["token"])
        self.assertEqual(self.call("module_list", source="game")["items"][0]["origin"], "vanilla")

    def test_suggested_names_avoid_reserved_devices(self):
        self.assertEqual(library_name("进水报警"), "进水报警")
        self.assertEqual(library_name("CON"), "_CON")
        self.assertEqual(library_name("aux.xml", {"_aux.xml"}), "_aux.xml (2)")

    def test_xml_collection_has_independent_keys_and_safe_names(self):
        name = "长名字" * 12 + "/组合"
        first = ASSEMBLY.replace("wateralarm", "first").replace("Water alarm", name)
        second = first.replace("first", "second").replace('ID="5"', 'ID="31"')
        data = encoded(f'<ItemAssemblies>{first}<Override>{second}</Override><ItemAssembly/></ItemAssemblies>')
        result = self.call("module_list", data=data, filename="组合.xml")
        a, b = result["items"]
        self.assertEqual(a["name"], b["name"])
        self.assertEqual(b["source"], "组合.xml")
        self.assertNotEqual(a["key"], b["key"])
        self.assertEqual(len(result["warnings"]), 1)
        with self.assertRaisesRegex(ValueError, "选择"):
            self.call("module_import", data=data, dryRun=False)
        self.assertLessEqual(len(a["suggestedName"]), 30)
        scene = self.call("module_get", data=data, assemblyKey=b["key"], scene=True)
        self.assertEqual(scene["module"]["selected"], [31, 8])
        self.assertEqual(scene["module"]["name"], name)
        imported = self.call("module_import", data=data, assemblyKey=a["key"], token=a["token"], dryRun=False)
        self.assertEqual(imported["module"]["name"], a["suggestedName"])

    def test_legacy_item_and_mixed_wire_coordinates(self):
        xml = ASSEMBLY.replace('identifier="sensor"', 'name="sensor"').replace("18;0", "18,0")
        self.call("new", kind="Player", name="旧组合")
        self.call("module_insert", data=encoded(xml), x=16, y=-8, dryRun=False)
        self.assertEqual(self.studio.root[0].get("identifier"), "sensor")
        self.assertEqual(self.studio.root[2].find("Wire").get("nodes"), "-9;-8;16;8;34;-8")

    def test_container_stacks_and_cycles(self):
        xml = """<ItemAssembly name="物资">
          <Item ID="46" identifier="case" rect="0,0,12,12"><ItemContainer contained="6;7,"></ItemContainer></Item>
          <Item ID="6" identifier="sensor" rect="-50000,-14000,16,16"/>
          <Item ID="7" identifier="sensor" rect="-50000,-14000,16,16"/>
        </ItemAssembly>"""
        self.call("new", kind="Player", name="库存")
        result = self.call("module_insert", data=encoded(xml), x=240, y=20, dryRun=False)
        self.assertEqual(result["result"]["pasted"], [1])
        self.assertEqual(self.studio.root[0].find("ItemContainer").get("contained"), "2;3,")
        self.assertEqual(self.studio.root[0].get("rect"), "240,20,12,12")
        for invalid in ["46;6", "6;6"]:
            with self.assertRaisesRegex(ValueError, "库存"):
                self.call("module_insert", data=encoded(xml.replace("6;7", invalid)), dryRun=False)
        self.assertEqual(len(self.studio.root), 3)

    def test_file_rejects_malformed_data_without_creating_modules(self):
        for text in (
            "<Submarine/>", "<Items/>", "<ItemAssembly", "<ItemAssembly name='空'/>",
            ASSEMBLY.replace('ID="5"', 'ID="9"'), ASSEMBLY.replace("rect=", "badrect="),
            ASSEMBLY.replace('identifier="sensor"', 'identifier=""'),
            '<!DOCTYPE ItemAssembly>' + ASSEMBLY, ASSEMBLY.replace("0;16;18;0", "0;NaN;18;0"),
        ):
            with self.subTest(text=text[:20]), self.assertRaises(ValueError):
                self.call("module_import", data=encoded(text), dryRun=False)
        with self.assertRaises(ValueError):
            self.call("module_list", data="^^")
        with self.assertRaises(ValueError):
            self.call("module_list", data=base64.b64encode(('<!DOCTYPE ItemAssembly>' + ASSEMBLY).encode('utf-16')).decode())
        self.assertFalse(self.library.exists())


@unittest.skipUnless((GAME / "Content/Items/Assemblies/DockingHatchDelayed.xml").is_file(), "需要原版组件组合")
class GameAssemblyTests(unittest.TestCase):
    def test_docking_hatch_and_locker_survive_new_ship_and_save(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        studio = Studio(GAME, folder / "Projects", folder / "Save")
        self.addCleanup(studio.pool.shutdown)

        def call(action, **args):
            return studio.dispatch(dict(action=action, session=studio.session, revision=studio.revision, **args))

        call("apply_mods", enabled=[], token=call("mods")["token"])
        catalog = call("module_list", source="game")
        items = {item["identifier"]: item for item in catalog["items"] if item["origin"] == "vanilla"}
        docking = items["delayeddockinghatch"]
        self.assertFalse(docking["missing"])
        call("module_import", assemblyKey=docking["key"], name="对接", dryRun=False)
        call("new", kind="Player", name="对接艇")
        for x in (200, 500):
            call("module_insert", name="对接", x=x, y=400, dryRun=False)
        locker = items["filleddivingsuitlocker"]
        call("module_insert", assemblyKey=locker["key"], x=0, y=0, dryRun=False)
        path = Path(call("save")["path"])
        root = decode(path.read_bytes())
        self.assertEqual(len(root), docking["total"] * 2 + locker["total"])
        call("import", data=base64.b64encode(path.read_bytes()).decode(), discard=True)
        boxes = root.findall("./Item/CircuitBox")
        self.assertEqual(len(boxes), 2)
        for box in root.findall("./Item[@identifier='circuitbox']"):
            n = int(box.get("ID"))
            wires = studio.scene.circuit(n)["wires"]
            self.assertEqual(len(wires), len(box.findall("./CircuitBox/Wire")))
            for wire in wires:
                if wire["wire"]:
                    self.assertEqual(studio.scene.get(wire["wire"])["parent"], n)
        for e in root:
            for child in edits._contents(e):
                self.assertEqual(studio.scene.get(child)["parent"], int(e.get("ID")))
