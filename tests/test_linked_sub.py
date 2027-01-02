import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from blueprint import DEFAULT_GAME, decode, encode, kind_of
from catalog import Catalog
from linked_sub import replace, standalone


SHIPS = Path(os.environ.get("BAROTRAUMA_DIR", DEFAULT_GAME)) / "Content/Submarines"


class LinkedSubTests(unittest.TestCase):
    def setUp(self):
        self.catalog = SimpleNamespace(
            key=lambda kind, key: key,
            prefabs={},
            definitions={
                "hatch": ET.fromstring('<Item><DockingPort IsHorizontal="false"/></Item>'),
                "side": ET.fromstring('<Item><DockingPort IsHorizontal="true"/></Item>'),
            },
        )
        self.parent = ET.fromstring("""
        <Submarine name="主艇">
          <Item ID="1" identifier="loader"/>
          <Item ID="4" identifier="hatch" rect="0,8,16,16">
            <DockingPort ForceDockingDirection="Bottom"/>
          </Item>
          <LinkedSubmarine name="旧艇" type="Player" tags="Shuttle, HideInMenus" price="3210"
            filepath="Content/旧艇.sub" linkedto="1,4" pos="8,-140" originalmyport="1" originallinkedto="4"
            location="level" worldpos="1,2" posrelativetomainsub="0,-140" purchasedlostshuttle="true">
            <Hull ID="3" rect="-40,40,80,80" linked="2,4"/>
            <Item ID="1" identifier="hatch" rect="-8,48,16,16" linked="2,4"><DockingPort/></Item>
            <Item ID="2" identifier="sensor" linked="1">
              <ConnectionPanel><output name="signal"><link w="5" i="0"/></output></ConnectionPanel>
              <ItemContainer contained="6;7,,"/>
            </Item>
            <Structure ID="8" linked="4"/>
            <Item ID="5" identifier="wire"><Wire nodes="1;2;3;4"/></Item>
            <Item ID="6" identifier="steel"/>
            <Item ID="7" identifier="steel"/>
          </LinkedSubmarine>
        </Submarine>""")
        self.child = self.parent.find("LinkedSubmarine")
        self.replacement = ET.fromstring("""
        <Submarine name="巡逻艇" type="Player" tags="Shuttle" previewimage="abc">
          <Hull ID="1" rect="-100,100,200,200"/>
          <Item ID="9" identifier="hatch" rect="-8,160,16,16"><DockingPort ForceDockingDirection="Bottom"/></Item>
          <Item ID="10" identifier="side" rect="-8,148,16,16"><DockingPort/></Item>
          <Item ID="11" identifier="hatch" rect="-8,-100,16,16"><DockingPort/></Item>
          <Item ID="12" identifier="hatch" rect="-8,100,16,16"><DockingPort ForceDockingDirection="Top"/></Item>
        </Submarine>""")

    def test_standalone_keeps_internal_links_and_item_data(self):
        ET.SubElement(self.child, "LinkedSubmarine", name="附艇", pos="56,-20", filepath="X:/private/source.sub")
        original = ET.tostring(self.parent)
        root = decode(encode(standalone(self.child)))
        self.assertEqual(root.attrib, dict(name="旧艇", type="Player", tags="Shuttle, HideInMenus", price="3210"))
        self.assertEqual(root.find("Hull").get("linked"), "2")
        self.assertEqual(root.find("Item").get("linked"), "2")
        self.assertEqual(root.find("Item[@ID='2']").get("linked"), "1")
        self.assertNotIn("linked", root.find("Structure").attrib)
        self.assertEqual(root.find("Item/ConnectionPanel/output/link").get("w"), "5")
        self.assertEqual(root.find("Item/ItemContainer").get("contained"), "6;7,,")
        self.assertEqual(root.find("Item/Wire").get("nodes"), "1;2;3;4")
        self.assertEqual(root.find("LinkedSubmarine").attrib, dict(name="附艇", pos="56,-20"))
        self.assertEqual(ET.tostring(self.parent), original)

    def test_replace_keeps_slot_and_selects_nearest_compatible_port(self):
        original = ET.tostring(self.parent), ET.tostring(self.replacement)
        child, info = replace(self.parent, 0, self.replacement, self.catalog)
        self.assertEqual(info, dict(mainPort=4, childPort=12, ports=[11, 12]))
        self.assertEqual(child.tag, "LinkedSubmarine")
        self.assertEqual(child.get("originalmyport"), "12")
        self.assertEqual(child.get("name"), "巡逻艇")
        self.assertNotIn("filepath", child.attrib)
        self.assertNotIn("previewimage", child.attrib)
        for name in ("pos", "linkedto", "originallinkedto", "location", "worldpos",
                     "posrelativetomainsub", "purchasedlostshuttle"):
            self.assertEqual(child.get(name), self.child.get(name))
        child.find("Hull").set("name", "新舱室")
        self.assertEqual((ET.tostring(self.parent), ET.tostring(self.replacement)), original)
        selected, _ = replace(self.parent, 0, self.replacement, self.catalog, port=11)
        self.assertEqual(selected.get("originalmyport"), "11")
        for rejected in (1, 9, 10, True, 123):
            with self.assertRaisesRegex(ValueError, "对接口"):
                replace(self.parent, 0, self.replacement, self.catalog, port=rejected)

    def test_center_offset_and_prefab_docking_port(self):
        self.replacement.find("Hull").set("rect", "-100,-210,200,200")
        lower = self.replacement.find("Item[@ID='11']")
        lower.remove(lower.find("DockingPort"))
        child, info = replace(self.parent, 0, self.replacement, self.catalog)
        self.assertEqual(info["childPort"], 11)
        self.assertEqual(child.get("originalmyport"), "11")

    def test_existing_port_on_same_ship_and_id_reuse(self):
        self.child.set("originalmyport", "11")
        old_port = self.child.find("Item")
        old_port.set("ID", "11")

        def chosen(**args):
            return replace(self.parent, 0, self.replacement, self.catalog, **args)[1]["childPort"]

        self.assertEqual(chosen(), 12)
        self.replacement.set("name", self.child.get("name"))
        self.assertEqual(chosen(), 11)
        self.assertEqual(chosen(port=12), 12)
        self.replacement.set("name", "旧艇改")
        new_port = self.replacement.find("Item[@ID='11']")
        new_port.set("rect", old_port.get("rect"))
        self.assertEqual(chosen(), 11)
        new_port.find("DockingPort").set("ForceDockingDirection", "Bottom")
        self.assertEqual(chosen(), 12)

    def test_mod_override_uses_current_port_definition(self):
        self.catalog.prefabs["side"] = dict(isOverride=True, scale=1, resizeX=False, resizeY=False)
        self.catalog.definitions["side"].find("DockingPort").set("IsHorizontal", "false")
        item = self.replacement.find("Item[@ID='10']")
        item.find("DockingPort").set("IsHorizontal", "true")
        _, info = replace(self.parent, 0, self.replacement, self.catalog)
        self.assertEqual(info["childPort"], 10)
        item.set("isoverride", "true")
        _, info = replace(self.parent, 0, self.replacement, self.catalog)
        self.assertNotIn(10, info["ports"])

    def test_unconnected_slot_retains_position(self):
        self.child.attrib.pop("linkedto")
        self.child.set("originallinkedto", "0")
        child, info = replace(self.parent, 0, self.replacement, self.catalog)
        self.assertEqual(info, dict(mainPort=None, childPort=None, ports=[]))
        self.assertNotIn("originalmyport", child.attrib)
        self.assertEqual(child.get("pos"), self.child.get("pos"))
        with self.assertRaisesRegex(ValueError, "未连接"):
            replace(self.parent, 0, self.replacement, self.catalog, port=12)

    def test_recovered_boat_uses_original_port_and_keeps_ammo_link(self):
        self.child.set("linkedto", "1")
        child, info = replace(self.parent, 0, self.replacement, self.catalog)
        self.assertEqual(info["mainPort"], 4)
        self.assertEqual(child.get("linkedto"), "1")
        self.child.set("originallinkedto", "56")
        with self.assertRaisesRegex(ValueError, "主艇对接口"):
            replace(self.parent, 0, self.replacement, self.catalog)

    def test_reject_invalid_replacements(self):
        for index in (-1, 1, False):
            with self.assertRaisesRegex(ValueError, "关联潜艇"):
                replace(self.parent, index, self.replacement, self.catalog)
        for data, error in (
            ('<Submarine type="Outpost"><Hull/></Submarine>', "请选择"),
            ('<Submarine><Item/></Submarine>', "舱室"),
            ('<Submarine><Hull/><LinkedSubmarine/></Submarine>', "关联艇"),
            ('<Submarine><Hull/><Item identifier="side" ID="1"/></Submarine>', "垂直"),
        ):
            with self.assertRaisesRegex(ValueError, error):
                replace(self.parent, 0, ET.fromstring(data), self.catalog)
        with self.assertRaisesRegex(ValueError, "没有可导出"):
            standalone(ET.Element("LinkedSubmarine"))


@unittest.skipUnless((SHIPS / "Kastrull.sub").is_file() and (SHIPS / "Remora.sub").is_file(), "需要原版潜艇")
class VanillaLinkedSubTests(unittest.TestCase):
    def test_drone_round_trip(self):
        catalog = Catalog(SHIPS.parents[1], regular_paths=[])
        for name, main, port, other in (("Kastrull", 523, 1, "Remora"), ("Remora", 223, 26, "Kastrull")):
            parent = decode((SHIPS / f"{name}.sub").read_bytes())
            old = parent.find("LinkedSubmarine")
            child = decode(encode(standalone(old)))
            self.assertEqual(kind_of(child), "Shuttle")
            self.assertEqual(child.get("name"), name + "Drone")
            self.assertEqual([ET.tostring(e) for e in child], [ET.tostring(e) for e in old])
            linked, info = replace(parent, 0, child, catalog)
            self.assertEqual((info["mainPort"], info["childPort"]), (main, port))
            self.assertEqual(linked.get("linkedto"), old.get("linkedto"))
            with self.assertRaisesRegex(ValueError, "对接口"):
                replace(parent, 0, decode((SHIPS / f"{other}Drone.sub").read_bytes()), catalog)
