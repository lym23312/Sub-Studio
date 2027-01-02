import base64
import os
import unittest
from contextlib import chdir
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image

from blueprint import decode, encode, new_design
from studio import Conflict, Studio
from textures import asset_folder


class StartupTests(unittest.TestCase):
    def test_cold_start_indexes_dugong_without_opening_it(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        content = home / "Content"
        (content / "ContentPackages").mkdir(parents=True)
        (content / "ContentPackages/Vanilla.xml").write_text(
            '<contentpackage name="Vanilla"><Item file="Content/Items.xml"/></contentpackage>',
            encoding="utf-8",
        )
        (content / "Items.xml").write_text(
            '<Items><Item identifier="light" category="Electrical"><Sprite sourcerect="0,0,16,16"/></Item></Items>',
            encoding="utf-8",
        )
        (content / "Submarines").mkdir()
        path = content / "Submarines/Dugong.sub"
        path.write_bytes(encode(new_design("Dugong", "Player", "1.0", "Vanilla")))
        editor = Studio(home, home / "Projects", home / "originals", "1.0")
        self.addCleanup(editor.pool.shutdown)

        def call(action, **args):
            return editor.dispatch(
                dict(action=action, session=editor.session, revision=editor.revision, **args)
            )

        for action in ("status", "scene", "survey", "overview"):
            state = call(action)
            self.assertFalse(state["hasDocument"])
            for field in ("document", "mainName", "mainKind", "origin", "project", "focus"):
                self.assertIsNone(state[field])
            for field in ("dirty", "canUndo", "canRedo", "canUpdate"):
                self.assertFalse(state[field])
        scene = call("scene")
        for field in ("entities", "issues", "unimportantIssues", "activity", "linked", "attached"):
            self.assertEqual(scene[field], [])
        for field in ("meta", "counts", "layers"):
            self.assertEqual(scene[field], {})
        self.assertGreater(min(scene["bounds"][2:]), 0)
        self.assertEqual(call("survey", system="lighting")["items"], [])
        self.assertFalse(call("diagnose")["issues"])
        self.assertFalse(call("diagnose")["unimportantIssues"])
        call("view", selected=[1], rect=[0, 0, 80, 48])
        self.assertEqual(call("overview")["camera"], {})
        self.assertFalse(call("reload")["hasDocument"])
        self.assertEqual(call("packages")["packages"][0]["name"], "Vanilla")
        self.assertEqual(call("prefabs", q="light")["total"], 1)
        key = call("library")["items"][0]["key"]
        self.assertEqual(call("peek", key=key)["meta"]["name"], "Dugong")
        self.assertFalse(call("status")["hasDocument"])
        self.assertFalse((home / "Projects").exists())
        loaded = call("open", key=key)
        self.assertTrue(loaded["hasDocument"])
        self.assertEqual(loaded["mainName"], "Dugong")
        self.assertEqual(call("survey")["document"], loaded["document"])


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(chdir(self.home))
        Path("Content").mkdir()
        Path("Content/Vanilla.xml").write_text('<contentpackage name="Vanilla"/>', encoding="utf-8")
        self.configure()
        self.editor = Studio(Path("."), Path("Projects"), Path("originals"), "1.0")
        self.addCleanup(self.editor.pool.shutdown)
        self.call("new", name="主艇", kind="Player", discard=True)

    def configure(self, extra=""):
        Path("config_player.xml").write_text(
            '<config><contentpackages><corepackage path="Content/Vanilla.xml"/>'
            f"<regularpackages>{extra}</regularpackages></contentpackages></config>",
            encoding="utf-8",
        )

    def call(self, action, **args):
        return self.editor.dispatch(
            dict(action=action, session=self.editor.session, revision=self.editor.revision, **args)
        )

    def key(self, name, source="project"):
        entries = self.call("library", source=source)["items"]
        return next(row["key"] for row in entries if row["name"] == name)

    def add_decal(self, name="标牌"):
        out = BytesIO()
        Image.new("RGB", (12, 8), "orange").save(out, "PNG")
        key = self.call("texture", name=name, data=base64.b64encode(out.getvalue()).decode())["key"]
        self.call("edit", dryRun=False, operations=[dict(op="add", identifier=key, x=2, y=8)])
        return key

    def test_restoring_a_missing_texture_refreshes_the_scene(self):
        key = self.add_decal()
        png = self.editor.textures.skins[key].png
        data = base64.b64encode(encode(self.editor.root)).decode()
        before = self.call("import", data=data, discard=True)
        self.assertIn("prefab", {row["code"] for row in self.call("scene")["issues"]})
        args = dict(name="标牌", data=base64.b64encode(png).decode())
        restored = self.call("texture", **args)
        self.assertEqual(restored["key"], key)
        self.assertGreater(restored["revision"], before["revision"])
        self.assertNotIn("prefab", {row["code"] for row in self.call("scene")["issues"]})
        self.assertEqual(self.call("texture", **args), restored)

    def test_docking_links_are_checked_per_port(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        child = ET.SubElement(root, "LinkedSubmarine", name="附艇", pos="0,100")
        for n in (1, 4):
            for sub, port in ((root, n), (child, n + 100)):
                item = ET.SubElement(sub, "Item", ID=str(port), identifier="port", rect=f"{n * 32},0,16,16")
                ET.SubElement(item, "DockingPort")
                if sub is root:
                    item.set("linked", str(n + 100))
        ET.SubElement(root, "Item", ID="8", identifier="lamp", rect="0,0,16,16", linked="108")
        cases = {
            None: [1, 4, 8], "": [1, 4, 8], "4": [1, 8],
            "1,4": [8], "1, 4": [8], "1,4,8": [8], "1,?,4": [8],
        }
        for raw, expected in cases.items():
            with self.subTest(linkedto=raw):
                if raw is None:
                    child.attrib.pop("linkedto", None)
                else:
                    child.set("linkedto", raw)
                self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
                issues = self.call("diagnose")["issues"]
                errors = [i["ids"][0] for i in issues if i["code"] == "link" and i["severity"] == "error"]
                self.assertCountEqual(errors, expected)
                self.assertEqual(self.call("survey")["issues"]["link"], len(expected))

    def test_issue_marks_are_specific_to_a_device_scope_and_document(self):
        root = new_design("双泵", "Player", "1.0", "Vanilla")
        for sub in (root, ET.SubElement(root, "LinkedSubmarine", name="附艇")):
            for n in (1, 2):
                item = ET.SubElement(sub, "Item", ID=str(n), identifier="pump", rect=f"{n * 64},32,32,32")
                ET.SubElement(item, "Pump", PowerConsumption="100")
                ET.SubElement(ET.SubElement(item, "ConnectionPanel"), "input", name="power_in")
        data = base64.b64encode(encode(root)).decode()
        self.call("import", data=data, discard=True)
        before = self.call("diagnose")["issues"]
        pumps = [i for i in before if i["code"] == "power-disconnected"]
        self.assertEqual([i["ids"] for i in pumps], [[1], [2]])
        self.call("mark_issue", index=before.index(pumps[0]), unimportant=True)
        self.assertEqual(self.call("overview")["issues"], len(before) - 1)
        self.assertEqual(self.call("survey")["issues"]["power-disconnected"], 1)
        for action in ("inspect", "survey"):
            issues = self.call(action, ids=[1])["items"][0]["issues"]
            self.assertEqual([i["code"] for i in issues], ["prefab"])
        self.assertEqual(self.call("diagnose")["unimportantIssues"], [pumps[0]])
        self.call("scope", scope=0)
        child = self.call("scene")
        self.assertFalse(child["unimportantIssues"])
        self.call("mark_issue", index=child["issues"].index(pumps[1]), unimportant=True)
        self.call("reload")
        main = self.call("scene", main=True)
        self.assertEqual(main["unimportantIssues"], [pumps[0]])
        self.assertEqual(main["attached"][0]["unimportantIssues"], [pumps[1]])
        self.call("scope", scope=-1)
        self.call("save")
        self.call("mark_issue", index=0, unimportant=False)
        self.assertEqual(self.call("diagnose")["issues"], before)
        self.call("import", data=data)
        self.assertEqual(self.call("diagnose")["unimportantIssues"], [pumps[0]])
        key = self.key("双泵")
        self.assertFalse(self.call("peek", key=key)["unimportantIssues"])
        self.call("open", key=key)
        self.assertFalse(self.call("scene")["unimportantIssues"])
        self.assertEqual(self.call("scene")["attached"][0]["unimportantIssues"], [pumps[1]])

    def test_issue_marks_leave_history_and_sub_untouched(self):
        gap = dict(op="add", kind="Gap", rect=[0, 0, 16, 64])
        self.call("edit", operations=[gap], dryRun=False)
        before = self.call("scene")
        issue = next(i for i in before["issues"] if i["code"] == "gap-outside")
        marked = self.call("mark_issue", index=before["issues"].index(issue), unimportant=True)
        self.assertEqual(marked["revision"], before["revision"] + 1)
        self.assertTrue(marked["dirty"] and marked["canUndo"])
        self.assertEqual(self.call("scene")["activity"], before["activity"])
        self.assertFalse(self.editor.checks_dir.exists())
        self.call("undo")
        self.assertFalse(self.call("diagnose")["unimportantIssues"])
        preview = self.call("scene", operations=[gap])
        self.assertEqual(preview["unimportantIssues"], [issue])
        self.assertNotIn(issue, preview["result"]["newIssues"])
        self.call("redo")
        self.assertEqual(self.call("scene")["unimportantIssues"], [issue])
        path = Path(self.call("save")["path"])
        self.call("save", name="副本")
        self.call("mark_issue", index=0, unimportant=False)
        self.call("open", key=self.key("主艇"))
        self.assertEqual(self.call("diagnose")["unimportantIssues"], [issue])
        stamp = path.stat().st_mtime_ns
        restored = self.call("mark_issue", index=0, unimportant=False)
        self.assertFalse(restored["dirty"] or restored["canUndo"] or restored["canRedo"])
        self.assertEqual(path.stat().st_mtime_ns, stamp)
        self.assertEqual(self.call("scene")["issues"], before["issues"])
        self.assertFalse(list(self.editor.checks_dir.glob("*.json")))
        self.call("open", key=self.key("主艇"))
        self.assertFalse(self.call("diagnose")["unimportantIssues"])

    def test_failed_save_as_does_not_leave_issue_marks(self):
        self.add_decal()
        self.call("mark_issue", index=0, unimportant=True)
        Path("Projects/副本.assets").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "素材目录"):
            self.call("save", name="副本")
        self.assertFalse(list(self.editor.checks_dir.glob("*.json")))
        self.assertEqual(len(self.call("diagnose")["unimportantIssues"]), 1)

    def test_issue_marks_require_current_version_and_valid_index(self):
        state = self.call("status")
        for index, value in ((-1, True), (False, True), (0, False), (0, "false")):
            with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                self.call("mark_issue", index=index, unimportant=value)
        self.assertEqual(self.call("status")["revision"], state["revision"])
        self.call("mark_issue", index=0, unimportant=True)
        with self.assertRaises(Conflict):
            self.editor.dispatch(dict(state, action="mark_issue", index=0, unimportant=False))
        self.call("new", name="主艇", kind="Player", discard=True)
        self.assertFalse(self.call("scene")["unimportantIssues"])

    def test_save_as_undo_and_reopen_relative_project(self):
        key = self.add_decal()
        original = Path(self.call("save")["path"])
        copy = Path(self.call("save", name="副本")["path"])
        self.assertTrue(self.call("undo")["dirty"])
        self.assertEqual(self.call("status")["mainName"], "副本")
        self.call("save")
        self.assertIsNone(decode(copy.read_bytes()).find("Structure"))
        self.assertFalse(asset_folder(copy).exists())
        self.assertEqual(decode(original.read_bytes()).find("Structure").get("identifier"), key)
        self.call("redo")
        self.call("save")
        self.call("open", key=self.key("副本"))
        self.assertEqual(self.call("status")["customTextures"], 1)
        self.assertEqual(self.call("save")["path"], str(copy))
        self.assertTrue((asset_folder(original) / "Skins" / (key + ".png")).is_file())

    def test_save_as_keeps_the_new_name_across_undo_and_redo(self):
        self.call("save", name="已占用")
        original = Path(self.call("save", name="主艇")["path"])
        self.call("edit", operations=[dict(op="meta", attrs={"name": "草稿", "price": 2500})], dryRun=False)
        self.call("edit", operations=[dict(op="meta", attrs={"name": "定稿"})], dryRun=False)
        with self.assertRaises(Conflict):
            self.call("save", name="已占用")
        self.assertEqual(self.call("undo")["mainName"], "草稿")
        copied = self.call("save", name="副本")
        self.assertFalse(copied["canRedo"])
        self.assertEqual(self.call("undo")["mainName"], "副本")
        self.assertEqual(self.call("scene")["meta"]["price"], "1000")
        self.assertFalse(self.call("redo")["dirty"])
        self.assertEqual(self.call("scene")["meta"]["price"], "2500")
        self.assertEqual(self.call("save")["path"], copied["path"])
        self.assertEqual(decode(original.read_bytes()).get("price"), "1000")

    def test_save_updates_metadata_and_keeps_the_saved_preview(self):
        self.call("edit", operations=[dict(op="add", kind="Hull", rect=[0, 0, 120, 80])], dryRun=False)
        png = BytesIO()
        Image.new("RGB", (16, 9), "navy").save(png, "PNG")
        preview = base64.b64encode(png.getvalue()).decode()
        path = Path(self.call("save", preview=preview)["path"])
        self.assertEqual(self.call("scene")["meta"]["dimensions"], "120,80")
        self.assertEqual(decode(self.call("export")).get("previewimage"), preview)
        self.call("open", key=self.key("主艇"))
        for size in (240, 120):
            op = dict(op="set", id=1, attrs={"rect": [0, 0, size, 80]})
            self.call("edit", operations=[op], dryRun=False)
            self.call("save")
            self.assertEqual(self.call("scene")["meta"]["dimensions"], f"{size},80")
            self.assertEqual(decode(path.read_bytes()).get("dimensions"), f"{size},80")

    def test_invalid_property_batch_preserves_history_and_document(self):
        self.call("save")
        self.call("library")
        self.call("edit", operations=[dict(op="meta", attrs={"price": 2500})], dryRun=False)
        before = self.call("undo")
        ops = [dict(op="meta", attrs={"name": "未提交"}), dict(op="meta", attrs={"cargoCapacity": "104; ; ; ;"})]
        for action, params in (("scene", {}), ("edit", {"dryRun": True}), ("edit", {"dryRun": False})):
            with self.subTest(action=action, params=params), self.assertRaisesRegex(ValueError, "货物容量"):
                self.call(action, operations=ops, **params)
            self.assertEqual(self.call("status"), before)
        self.call("redo")
        self.assertEqual(self.call("scene")["meta"]["price"], "2500")

    def test_repair_import_before_saving_main_and_linked_ship(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        root.set("cargocapacity", "104; ; ; ;")
        child = ET.SubElement(root, "LinkedSubmarine", name="附艇", dimensions="0,0")
        ET.SubElement(child, "Structure", ID="7", identifier="wall", rect="0,0,32,32",
                      SpriteColor="255,255,; ;255,255", ModText="1;2")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        with self.assertRaisesRegex(ValueError, "主艇.*货物容量"):
            self.call("save")
        self.call("edit", operations=[dict(op="meta", attrs={"CargoCapacity": 104})], dryRun=False)
        for action, params in (("save", {}), ("publish", {}), ("export", {}), ("export", {"pack": True})):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "附艇.*#7.*贴图颜色"):
                self.call(action, **params)
        self.assertFalse(list(self.home.rglob("*.sub")))
        self.call("scope", scope=0)
        with self.assertRaisesRegex(ValueError, "货物容量"):
            self.call("edit", operations=[dict(op="meta", attrs={"cargocapacity": "1.5"})], dryRun=False)
        self.call("edit", operations=[dict(op="set", id=7, attrs={"spritecolor": [0, 64, 255, 128]})], dryRun=False)
        self.call("scope", scope=-1)
        for data in (self.call("export"), Path(self.call("save")["path"]).read_bytes(),
                     Path(self.call("publish")["path"]).read_bytes()):
            saved = decode(data)
            self.assertEqual(saved.get("cargocapacity"), "104")
            wall = saved.find("LinkedSubmarine/Structure")
            self.assertEqual(wall.get("SpriteColor"), "0,64,255,128")
            self.assertEqual(wall.get("ModText"), "1;2")

    def test_preview_and_commit_recompute_rooms_for_untouched_items(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        ET.SubElement(root, "Hull", ID="1", rect="0,100,100,100")
        ET.SubElement(root, "Item", ID="2", identifier="custom", rect="10,90,20,20")
        ET.SubElement(root, "Item", ID="3", identifier="custom", rect="210,90,20,20")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        move = [dict(op="move", id=1, dx=200, dy=0)]

        def occupants(scene):
            return [e["id"] for e in scene["entities"] if e.get("room") == 1]

        self.assertEqual(occupants(self.call("scene", operations=move)), [3])
        self.assertEqual(occupants(self.call("scene")), [2])
        self.call("edit", operations=move, dryRun=False)
        self.call("edit", operations=[dict(op="meta", attrs={"description": "新位置"})], dryRun=False)
        self.assertEqual(occupants(self.call("scene")), [3])
        self.assertEqual(self.call("inspect", id=1)["items"][0]["occupants"], [3])

    def test_scene_delta_includes_indirect_changes_and_falls_back_on_add(self):
        root = new_design("艇", "Player", "1.0", "Vanilla")
        ET.SubElement(root, "Hull", ID="7", rect="0,100,100,100")
        ET.SubElement(root, "Item", ID="5", identifier="custom", rect="10,90,20,20")
        ET.SubElement(root, "Item", ID="8", identifier="custom", rect="210,90,20,20")
        ET.SubElement(root, "Item", ID="1", identifier="custom", rect="410,90,20,20")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        base = self.call("scene")
        move = [dict(op="move", id=7, dx=200, dy=0)]
        preview = self.call("scene", operations=move, sceneDelta=True)
        self.assertNotIn("entities", preview)
        self.assertEqual([e["id"] for e in preview["entityUpdates"].values()], [7, 5, 8])
        self.assertNotIn("room", preview["entityUpdates"][1])
        self.assertEqual(preview["entityUpdates"][2]["room"], 7)
        self.assertEqual(self.call("scene")["entities"], base["entities"])
        reply = self.call("edit", operations=move, dryRun=False, sceneDelta=True)
        self.assertEqual(reply["entityUpdates"], preview["entityUpdates"])
        with self.assertRaises(Conflict):
            self.editor.dispatch(dict(action="edit", operations=move, dryRun=False, sceneDelta=True,
                                      revision=base["revision"], session=base["session"]))
        reply = self.call("edit", operations=[dict(op="add", kind="WayPoint")], dryRun=False, sceneDelta=True)
        self.assertEqual(reply["entities"], self.call("scene")["entities"])

    def test_geometry_moves_update_rooms_and_preserve_preview_isolation(self):
        root = new_design("艇", "Player", "1.0", "Vanilla")
        ET.SubElement(root, "Hull", ID="1", rect="0,100,100,100")
        ET.SubElement(root, "Hull", ID="2", rect="100,100,100,100")
        ET.SubElement(root, "Item", ID="3", identifier="custom", rect="10,90,20,20")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        before = self.call("scene")
        ops = [dict(op="move", id=3, dx=100, dy=0)]
        trial = self.call("scene", operations=ops, sceneDelta=True)
        self.assertEqual(trial["entityUpdates"][2]["room"], 2)
        self.assertEqual(self.call("scene")["entities"][2]["room"], 1)
        self.call("edit", operations=ops, dryRun=False)
        outside = self.call("edit", operations=ops, dryRun=False, sceneDelta=True)
        self.assertNotIn("room", outside["entityUpdates"][2])
        self.assertEqual(before["entities"][2]["room"], 1)
        self.assertEqual(self.call("inspect", id=2)["items"][0]["occupants"], [])
        self.call("undo")
        self.assertEqual(self.call("inspect", id=2)["items"][0]["occupants"], [3])

    def test_history_isolates_nested_edits_and_reindexed_survivors(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        root.append(ET.Comment("保留"))
        root.append(ET.ProcessingInstruction("owner", "custom"))
        ET.SubElement(root, "Hull", ID="1", rect="0,100,100,100")
        item = ET.SubElement(root, "Item", ID="2", identifier="pump", rect="10,90,20,20", linked="1")
        ET.SubElement(item, "Pump", MaxFlow="80")
        ET.SubElement(root, "Hull", ID="3", rect="100,100,100,100")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        original = ET.tostring(self.editor.root)
        ops = [
            dict(op="remove", id=1),
            dict(op="move", id=3, dx=16, dy=0),
            dict(op="set", id=2, component="Pump", attrs={"MaxFlow": 120}),
            dict(op="meta", attrs={"description": "修改"}),
        ]
        self.call("scene", operations=ops)
        self.assertEqual(ET.tostring(self.editor.root), original)
        with self.assertRaises(ValueError):
            self.call("edit", operations=[*ops, dict(op="remove", id=999)], dryRun=False)
        self.assertEqual(ET.tostring(self.editor.root), original)
        self.call("edit", operations=ops, dryRun=False)
        edited = [ET.tostring(child) for child in self.editor.root]
        self.assertEqual(self.editor.root.find("Hull").get("rect"), "116,100,100,100")
        self.assertIsNone(self.editor.root.find("Item").get("linked"))
        self.assertEqual(self.editor.root.find("Item/Pump").get("MaxFlow"), "120")
        self.call("undo")
        self.assertEqual(ET.tostring(self.editor.root), original)
        self.call("redo")
        self.assertEqual([ET.tostring(child) for child in self.editor.root], edited)
        self.assertEqual(self.editor.root.get("description"), "修改")
        self.assertEqual(self.editor.root.get("dimensions"), "216,100")

    def test_history_across_bulk_edit_save_and_branch(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        ids = list(range(1, 101))
        for n in ids:
            ET.SubElement(root, "WayPoint", ID=str(n), x=str(n), y="0", spawn="Path")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)

        def move(targets, dx):
            self.call("edit", operations=[dict(op="move", ids=targets, dx=dx, dy=0)], dryRun=False)

        move([1], 10)
        move(ids, 100)
        self.call("save", name="副本")
        move([2], 20)
        self.assertFalse(self.call("undo")["dirty"])
        self.assertEqual(self.call("undo")["mainName"], "副本")
        self.assertEqual([e.get("x") for e in self.editor.root[:2]], ["11", "2"])
        self.assertFalse(self.call("redo")["dirty"])
        self.assertEqual([e.get("x") for e in self.editor.root[:2]], ["111", "102"])
        move([1], -10)
        self.assertFalse(self.call("status")["canRedo"])
        self.call("undo")
        self.call("undo")
        self.call("undo")
        self.assertEqual([e.get("x") for e in self.editor.root[:2]], ["1", "2"])

    def test_linked_edits_and_export_do_not_change_previous_ship_dimensions(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        child = ET.SubElement(root, "LinkedSubmarine", name="附艇", dimensions="50,50")
        ET.SubElement(child, "Hull", ID="1", rect="0,0,50,50")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        self.call("scope", scope=0)
        resize = dict(op="set", id=1, attrs={"rect": [0, 0, 80, 50]})
        self.call("edit", operations=[resize], dryRun=False)
        self.call("scope", scope=-1)
        self.call("edit", operations=[dict(op="meta", attrs={"description": "主艇修改"})], dryRun=False)
        exported = decode(self.call("export", name="导出副本"))
        self.assertEqual(exported.find("LinkedSubmarine").get("dimensions"), "80,50")
        self.assertEqual(self.editor.root.find("LinkedSubmarine").get("dimensions"), "50,50")
        self.assertEqual(self.call("undo")["scope"], -1)
        self.assertEqual(self.call("undo")["scope"], 0)
        self.assertEqual(self.call("scene")["meta"]["dimensions"], "50,50")
        self.assertEqual(self.call("redo")["scope"], -1)
        self.assertEqual(self.editor.root.find("LinkedSubmarine").get("dimensions"), "80,50")
        self.assertEqual(self.editor.root.get("name"), "主艇")

    def open_carrier(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        ET.SubElement(root, "Hull", ID="1", rect="0,0,480,320")
        for i, name in enumerate(("甲艇", "乙艇")):
            sub = ET.SubElement(root, "LinkedSubmarine", name=name, type="Player", tags="Shuttle",
                                pos=f"{i * 128},100", price="4200", dimensions="80,50")
            ET.SubElement(sub, "Hull", ID="1", rect="0,0,80,50")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        return self.call("scope", scope=1)

    def test_save_linked_copy_preserves_main_project_and_dirty_state(self):
        self.open_carrier()
        main = Path(self.call("save")["path"])
        self.call("edit", dryRun=False, operations=[dict(op="move", id=1, dx=16)])
        before = self.call("status")
        self.assertEqual(self.call("save_options", scope=1)["ship"]["price"], 4200)
        self.assertEqual(self.call("scene", scope=0)["meta"]["name"], "甲艇")
        self.assertEqual(self.call("scene", scope=-1)["meta"]["name"], "主艇")
        for scope in (False, None, 2, -2):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                self.call("export", scope=scope)
        with self.assertRaises(ValueError):
            self.call("scene", scope=0, operations=[dict(op="move", id=1, dx=16)])
        with self.assertRaises(ValueError):
            self.call("save_options", scope=1, ship={"price": 13000}, dryRun=False)
        with self.assertRaises(Conflict):
            self.call("save", name="主艇", scope=1)
        copy = self.call("save", name="拖船", scope=1, ship={"price": 13000}, description="独立版")
        standalone = decode(Path(copy["path"]).read_bytes())
        self.assertEqual((standalone.tag, standalone.get("name"), standalone.get("tags")), ("Submarine", "拖船", "Shuttle"))
        self.assertEqual((standalone.get("price"), standalone.get("description")), ("13000", "独立版"))
        self.assertEqual(standalone.find("Hull").get("rect"), "16,0,80,50")
        with self.assertRaises(Conflict):
            self.call("save", name="拖船", scope=0)
        now = self.call("status")
        for key in ("session", "document", "revision", "scope", "project", "dirty", "canUndo"):
            self.assertEqual(before[key], now[key])
        self.assertTrue(now["dirty"])
        self.assertEqual(self.editor.project, main)
        self.assertEqual(self.editor.library.path(self.key("拖船")), Path(copy["path"]))
        self.assertEqual(decode(main.read_bytes()).findall("LinkedSubmarine")[1].find("Hull").get("rect"), "0,0,80,50")
        self.call("save")
        child = decode(main.read_bytes()).findall("LinkedSubmarine")[1]
        self.assertEqual((child.get("name"), child.get("price"), child.find("Hull").get("rect")),
                         ("乙艇", "4200", "16,0,80,50"))

    def test_linked_artwork_isolated_across_save_replace_and_undo(self):
        self.open_carrier()
        paint = self.add_decal("子艇贴图")
        self.call("scope", scope=-1)
        main_paint = self.add_decal("主艇贴图")
        main = Path(self.call("save")["path"])
        self.assertEqual(decode(self.call("export", scope=0)).get("name"), "甲艇")
        with self.assertRaisesRegex(ValueError, "自定义贴图"):
            self.call("export", scope=1)
        with ZipFile(BytesIO(self.call("export", scope=1, pack=True))) as pack:
            self.assertIn(f"乙艇/Skins/{paint}.png", pack.namelist())
            self.assertNotIn(f"乙艇/Skins/{main_paint}.png", pack.namelist())
            self.assertEqual([n for n in pack.namelist() if n.endswith(".sub")], ["乙艇/乙艇.sub"])
        project = Path(self.call("save", scope=1)["path"])
        self.call("save")
        self.assertTrue((asset_folder(main) / "Skins" / f"{main_paint}.png").is_file())
        self.open_carrier()
        with self.assertRaisesRegex(ValueError, "贴图"):
            self.call("replace_linked", scope=0, data=base64.b64encode(project.read_bytes()).decode())
        args = dict(scope=0, key=self.key("乙艇"))
        plan = self.call("replace_linked", **args)
        self.assertEqual(self.call("status")["customTextures"], 0)
        self.call("replace_linked", **args, token=plan["token"], dryRun=False)
        self.assertEqual(self.call("status")["customTextures"], 1)
        self.assertEqual(self.call("status")["scopeTextures"], 0)
        self.assertEqual(self.call("undo")["customTextures"], 0)
        self.assertEqual(self.call("redo")["customTextures"], 1)
        self.assertTrue(self.call("export", scope=0, pack=True))

    def test_linked_publish_cannot_overwrite_main_or_sibling(self):
        self.open_carrier()
        main = Path(self.call("publish")["path"])
        with self.assertRaises(ValueError):
            self.call("publish", scope=1, name="主艇", review=True)
        self.assertEqual(len(decode(main.read_bytes()).findall("LinkedSubmarine")), 2)
        path = Path(self.call("publish", scope=1)["path"])
        with self.assertRaises(ValueError):
            self.call("publish", scope=0, name="乙艇", review=True)
        options = dict(scope=1, description="换装", review=True)
        review = self.call("publish", **options)
        self.assertNotEqual(decode(path.read_bytes()).get("description"), "换装")
        self.call("publish", **options, confirmation=review["confirmation"])
        self.assertEqual(decode(path.read_bytes()).get("description"), "换装")
        self.assertFalse(self.call("status")["dirty"])

    def test_linked_project_can_update_its_own_local_mod(self):
        self.open_carrier()
        for scope, actions in enumerate((("save", "publish"), ("publish", "save"))):
            for action in actions:
                self.call(action, scope=scope)
        for name in ("甲艇", "乙艇"):
            self.call("open", key=self.key(name))
            review = self.call("publish", review=True, description="换装")
            self.assertEqual(review["replacement"]["name"], name)

    def test_replace_linked_commits_previewed_source_only(self):
        initial = self.open_carrier()
        replacement = new_design("无人艇", "Shuttle", "1.0", "Vanilla, 扩展包")
        replacement.set("dimensions", "160,70")
        ET.SubElement(replacement, "Hull", ID="1", rect="0,0,160,70")

        def request():
            return dict(scope=1, data=base64.b64encode(encode(replacement)).decode())

        args = request()
        plan = self.call("replace_linked", **args)
        self.assertFalse(plan["committed"])
        self.assertEqual(plan["revision"], initial["revision"])
        replacement.set("price", "2323")
        with self.assertRaises(Conflict):
            self.call("replace_linked", **request(), token=plan["token"], dryRun=False)
        with self.assertRaises(Conflict):
            self.call("replace_linked", **args, dryRun=False)
        self.assertFalse(self.call("status")["canUndo"])
        self.call("focus", ids=[1])
        self.call("view", selected=[1])
        self.call("replace_linked", **args, token=plan["token"], dryRun=False)
        state = self.call("status")
        self.assertEqual(state["linked"], ["甲艇", "无人艇"])
        self.assertEqual(state["scope"], 1)
        self.assertIsNone(state["focus"])
        self.assertNotEqual(state["scopeRevision"], initial["scopeRevision"])
        root = decode(self.call("export"))
        self.assertEqual(root.get("requiredcontentpackages"), "Vanilla, 扩展包")
        self.assertEqual(root.findall("LinkedSubmarine")[1].get("pos"), "128,100")
        self.call("undo")
        self.assertEqual(decode(self.call("export", scope=1)).get("dimensions"), "80,50")
        self.call("redo")
        self.assertEqual(decode(self.call("export", scope=1)).get("dimensions"), "160,70")

    def test_generation_in_empty_linked_sub_leaves_main_packages_unchanged(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        ET.SubElement(root, "LinkedSubmarine", name="附艇", dimensions="0,0", requiredcontentpackages="Vanilla, Extra")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        state = self.call("scope", scope=0)
        after = self.call("edit", operations=[dict(op="generate")], dryRun=False)
        self.assertTrue(after["result"]["noChange"])
        self.assertEqual(state["revision"], after["revision"])
        self.assertEqual(self.editor.root.get("requiredcontentpackages"), "Vanilla")

    def test_note_lifetime_and_invalid_targets(self):
        op = dict(op="add", kind="Hull", rect=[0, 0, 32, 32])
        n = self.call("edit", operations=[op], dryRun=False)["result"]["created"][0]
        item = dict(id=n, label="舱室")
        first = self.call("annotate", items=[item])
        for invalid in ([], [item]*13, [dict(item, id=999)], [dict(item, pin="invalid")],
                        [dict(point=[1, float("inf")], label="x")], [dict(item, label="x"*101)]):
            with self.assertRaises(ValueError):
                self.call("annotate", items=invalid)
        self.assertEqual(self.call("annotations")["handle"], first["handle"])
        second = self.call("annotate", items=[dict(point=[0, 0], label="中心")])
        self.assertFalse(self.call("annotate", clear=first["handle"])["cleared"])
        self.assertEqual(self.call("annotations")["handle"], second["handle"])
        self.editor.collaboration.notes["until"] = 0
        self.assertNotIn("items", self.call("annotations"))
        self.call("annotate", items=[item])
        self.call("edit", operations=[dict(op="remove", ids=[n])], dryRun=False)
        self.assertNotIn("items", self.call("annotations"))
        self.assertEqual(len(self.editor.undo_list), 2)

    def test_review_race_receipts_and_one_undo(self):
        from concurrent.futures import ThreadPoolExecutor
        for window in ("a", "b"):
            self.call("view", window=window, sequence=1, selected=[])
        ops = [dict(op="add", kind="Hull", rect=[0, 0, 32, 32])]
        review = self.call("propose", operations=ops, label="舱室", by="MCP")
        with self.assertRaisesRegex(ValueError, "已有待审"):
            self.call("propose", operations=ops)
        ops[0]["rect"][2] = 99
        before = self.editor.revision
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda w: self.call("proposal_apply", window=w, id=review["id"]), ("a", "b")))
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(replies[0]["state"], "applied")
        self.assertEqual(self.editor.revision, before + 1)
        self.assertEqual(next(iter(self.editor.scene.entities.values()))["rect"][2], 32)
        self.assertEqual(self.call("proposal_reject", window="b", id=review["id"]), replies[0])
        self.assertEqual(self.call("proposal_status", id=review["id"]), replies[0])
        self.assertEqual(self.editor.activity[0]["approvedBy"], "界面")
        self.call("undo", by="ui")
        self.assertFalse(self.editor.scene.entities)
        self.assertFalse(self.editor.undo_list)
        self.call("view", window="a", sequence=2, selected=[])
        review = self.call("propose", operations=ops)
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda op: self.call(op, window="a", id=review["id"]),
                                    ("proposal_apply", "proposal_reject")))
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(len(self.editor.undo_list), int(replies[0]["state"] == "applied"))

    def test_review_invalidates_on_selection_edits_assets_and_expiry(self):
        op = dict(op="add", kind="Hull", rect=[0, 0, 32, 32])
        ids = self.call("edit", operations=[op], dryRun=False)["result"]["created"]
        move = [dict(op="move", ids=ids, dx=1, dy=0)]
        for seq, reason in enumerate(("selection", "edit", "texture", "timeout", "close"), 1):
            window = str(seq)
            self.call("view", window=window, sequence=1, selected=ids, pin=reason!="selection")
            token = self.call("selection")["selectionToken"]
            proposal = self.call("propose", operations=move, selectionToken=token)
            if reason == "edit":
                self.call("edit", operations=[dict(op="meta", attrs={"description": "手工"})], dryRun=False)
            elif reason == "texture":
                out = BytesIO()
                Image.new("RGB", (8, 8), "orange").save(out, "PNG")
                self.call("texture", name="贴图", data=base64.b64encode(out.getvalue()).decode())
            elif reason == "timeout":
                self.editor.reviews.pending["until"] = 0
            else:
                self.call("view", window=window, sequence=2, selected=[], closed=reason=="close")
            if reason == "close":
                for old in range(1, seq):
                    self.call("view", window=str(old), sequence=3, closed=True)
            expected = "expired" if reason in ("timeout", "close") else "stale"
            self.assertEqual(self.call("proposal_apply", id=proposal["id"], window=window)["state"], expected)
            self.assertEqual(self.editor.scene.entities[ids[0]]["rect"][0], 0)

    def test_review_compares_changes_beyond_display_cap(self):
        hulls = [dict(op="add", kind="Hull", rect=[i*20, 0, 20, 20]) for i in range(81)]
        ids = self.call("edit", operations=hulls, dryRun=False)["result"]["created"]
        self.call("view", window="a", sequence=1, selected=ids)
        review = self.call("propose", operations=[dict(op="move", ids=ids, dx=1, dy=0)])
        shown = self.call("proposal_review", window="a", id=review["id"])
        self.assertEqual(shown["details"]["omittedChanges"], 1)
        self.editor.reviews.pending["request"]["operations"].append(dict(op="move", id=ids[-1], dx=1, dy=0))
        self.assertEqual(self.call("proposal_apply", window="a", id=review["id"])["state"], "stale")
        self.assertEqual(self.editor.revision, review["revision"])

    def test_history_details_report_omissions_and_scope(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        ET.SubElement(root, "LinkedSubmarine", name="附艇", dimensions="0,0")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        hulls = [dict(op="add", kind="Hull", rect=[i*20, 0, 20, 20]) for i in range(82)]
        ids = self.call("edit", operations=hulls, dryRun=False)["result"]["created"]
        move = [dict(op="move", ids=ids, dx=1, dy=0)]
        self.call("edit", operations=move, dryRun=False)
        row = self.call("history", ids=ids[-1:], details=True)["items"][0]
        self.assertEqual((row["omittedChanges"], row["omittedObjects"]), (2, 2))
        self.call("scope", scope=0)
        linked = self.call("edit", operations=hulls[:1], dryRun=False)
        old = self.call("history", entry=row["revision"], details=True)["items"][0]
        self.assertFalse(any(obj["available"] for obj in old["objects"]))
        self.assertEqual(linked["result"]["created"], ids[:1])
        self.assertEqual([r["revision"] for r in self.call("history", ids=ids[:1])["items"]], [linked["revision"]])
        self.call("scope", scope=-1)
        self.assertEqual(self.call("undo")["scope"], 0)
        self.assertFalse(self.editor.scene.entities)
        self.assertEqual(self.call("redo")["scope"], -1)
        self.assertEqual(len(self.editor.scene.entities), 82)
        self.assertEqual([r["scope"] for r in self.call("history", ids=ids[:1])["items"]], [-1, -1])
        self.call("scope", scope=0)
        self.assertEqual(len(self.editor.scene.entities), 1)
        self.assertEqual([r["scope"] for r in self.call("history", ids=ids[:1])["items"]], [0, 0, 0])

    def test_history_retention_reuse_and_author(self):
        hull = dict(op="add", kind="Hull", rect=[0, 0, 110, 120])
        change = self.call("edit", by="MCP", operations=[hull], dryRun=False)
        n = change["result"]["created"][0]
        self.call("undo", by="ui")
        self.call("redo", by="CLI")
        rows = self.call("history", ids=[n], details=True)["items"]
        self.assertEqual([row["by"] for row in rows], ["CLI", "界面", "MCP"])
        self.assertEqual(rows[1]["batch"], change["revision"])
        self.assertTrue(rows[-1]["objects"][0]["available"])
        self.call("edit", operations=[dict(op="remove", ids=[n])], dryRun=False)
        again = self.call("edit", operations=[hull], dryRun=False)
        self.assertEqual(again["result"]["created"], [n])
        first = self.call("history", source="MCP", details=True)["items"][0]
        self.assertFalse(first["objects"][0]["available"])
        self.call("undo")
        self.call("undo")
        rows = self.call("history", ids=[n], details=True)["items"]
        self.assertTrue(rows[-1]["objects"][0]["available"])
        self.assertFalse(rows[2]["objects"][0]["available"])
        self.call("redo")
        self.call("redo")
        self.assertNotIn("objects", self.call("scene")["activity"][0])
        for _ in range(40):
            self.call("edit", operations=[dict(op="move", ids=[n], dx=1, dy=0)], dryRun=False)
        report = self.call("history", limit=1, details=True)
        self.assertEqual((report["evicted"], report["omitted"]), (9, 39))
        self.assertTrue(report["items"][0]["objects"][0]["available"])
        for _ in range(40):
            self.call("undo")
        undo = self.call("undo")
        self.assertEqual(self.call("history", ids=[n])["items"][0]["revision"], undo["revision"])
        redo = self.call("redo")
        self.assertEqual(self.call("history", ids=[n])["items"][0]["revision"], redo["revision"])
        self.call("new", name="无记录", kind="Player", discard=True)
        self.assertEqual(self.call("history")["items"], [])

    def test_selection_requires_live_window_and_current_scope(self):
        root = new_design("上下文", "Player", "1.0", "Vanilla")
        ET.SubElement(root, "LinkedSubmarine", name="附艇", dimensions="0,0")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        self.assertEqual(self.call("selection")["state"], "noWindow")
        hull = dict(op="add", kind="Hull", rect=[0, 0, 110, 120])
        ids = self.call("edit", operations=[hull], dryRun=False)["result"]["created"]
        self.call("view", window="first", sequence=2, selected=ids, pin=True)
        token = self.call("selection")["selectionToken"]
        self.call("view", window="first", sequence=1, selected=[])
        self.assertEqual(self.call("selection")["ids"], ids)
        self.call("scope", scope=0)
        self.assertNotIn("selectionToken", self.call("selection"))
        self.call("view", window="first", sequence=3, selected=[])
        self.assertEqual(self.call("selection")["state"], "empty")
        ids = self.call("edit", operations=[hull], dryRun=False)["result"]["created"]
        self.call("view", window="first", sequence=4, selected=ids)
        self.assertNotEqual(token, self.call("selection")["selectionToken"])
        self.call("undo")
        self.assertEqual(self.call("selection")["state"], "missing")
        self.call("view", window="first", sequence=5, selected=[])
        self.editor.collaboration.windows["first"]["seen"] -= 6
        self.assertEqual(self.call("selection")["state"], "delayed")
        self.editor.collaboration.windows["first"]["seen"] -= 7
        self.assertEqual(self.call("selection")["state"], "noWindow")

    def test_undo_in_linked_sub_keeps_geometry_and_clears_deleted_selection(self):
        root = new_design("主艇", "Player", "1.0", "Vanilla")
        ET.SubElement(root, "LinkedSubmarine", name="附艇", dimensions="0,0")
        self.call("import", data=base64.b64encode(encode(root)).decode(), discard=True)
        self.call("scope", scope=0)
        hull = dict(op="add", kind="Hull", rect=[0, 0, 110, 120])
        ids = self.call("edit", operations=[hull], dryRun=False)["result"]["created"]
        self.call("edit", operations=[dict(op="meta", attrs={"description": "泵房"})], dryRun=False)
        path = Path(self.call("save")["path"])
        self.call("focus", ids=ids)
        self.call("view", selected=ids)
        self.assertEqual(self.call("undo")["focus"]["ids"], ids)
        self.call("save")
        self.assertEqual(decode(path.read_bytes()).find("LinkedSubmarine").get("dimensions"), "110,120")
        self.assertIsNone(self.call("undo")["focus"])
        self.assertFalse(self.call("overview")["camera"]["selected"])
        self.assertEqual(self.call("scene")["meta"]["dimensions"], "0,0")

    def test_discard_and_clipboard_are_independent(self):
        skin = self.add_decal()
        source = self.call("scene")["entities"][0]
        clip = self.call("copy", ids=[source["id"]])["clipboard"]
        self.assertEqual(clip["textures"], 1)
        dropped = self.call("discard")
        self.assertFalse(dropped["hasDocument"])
        self.assertFalse(dropped["dirty"])
        self.assertEqual(dropped["clipboard"], clip)
        self.assertFalse(list(self.editor.library.projects.glob("*.sub")))
        self.call("new", name="目的艇", kind="Player", discard=True)
        original = self.call("status")
        ops = [dict(op="paste", x=400, y=300, clipboard=clip["token"])]
        preview = self.call("scene", operations=ops)
        self.assertTrue(preview["custom"][skin]["sprite"]["texture"].startswith("data:image/png;base64,"))
        self.assertEqual(self.call("status"), original)
        with self.assertRaises(ValueError):
            self.call("edit", dryRun=False, operations=ops + [dict(op="remove", ids=[59999])])
        self.assertNotIn(skin, self.editor.catalog.prefabs)
        new = self.call("edit", dryRun=False, operations=ops)
        self.assertEqual(new["customTextures"], 1)
        self.assertEqual(new["catalogRevision"], original["catalogRevision"] + 1)
        dest = Path(self.call("save")["path"])
        self.call("edit", dryRun=False, operations=[dict(op="remove", ids=new["result"]["pasted"])])
        self.assertTrue(self.call("status")["dirty"])
        restored = self.call("discard")
        self.assertFalse(restored["dirty"])
        self.assertFalse(restored["canUndo"])
        self.assertEqual(restored["project"], "目的艇")
        self.assertEqual(restored["customTextures"], 1)
        self.assertEqual(decode(dest.read_bytes()).find("Structure").get("identifier"), skin)
        self.call("copy", ids=new["result"]["pasted"])
        with self.assertRaisesRegex(Conflict, "剪贴板"):
            self.call("edit", dryRun=False, operations=ops)

    def test_close_respects_version_and_preserves_project_and_clipboard(self):
        skin = self.add_decal()
        entity = self.call("scene")["entities"][0]
        clip = self.call("copy", ids=[entity["id"]])["clipboard"]
        saved = self.call("save")
        self.call("edit", operations=[dict(op="meta", attrs={"description": "未保存"})], dryRun=False)
        self.call("focus", ids=[entity["id"]])
        self.call("view", selected=[entity["id"]])
        with self.assertRaises(Conflict):
            self.call("close")
        with self.assertRaises(Conflict):
            self.editor.dispatch(
                dict(action="close", discard=True, session=saved["session"], revision=saved["revision"])
            )
        before = self.call("overview")
        self.assertTrue(before["dirty"])
        self.assertEqual(before["meta"]["description"], "未保存")
        closed = self.call("close", discard=True)
        self.assertEqual(closed["revision"], before["revision"] + 1)
        self.assertEqual(closed["catalogRevision"], before["catalogRevision"] + 1)
        self.assertEqual(closed["clipboard"], clip)
        self.assertFalse(closed["dirty"] or closed["canUndo"] or closed["canRedo"])
        self.assertIsNone(closed["document"])
        self.assertIsNone(self.editor.root)
        self.assertIsNone(self.editor.scene)
        self.assertFalse(self.editor.textures.skins)
        self.assertNotIn(skin, self.editor.catalog.prefabs)
        self.assertIsNone(closed["focus"])
        self.assertFalse(self.call("overview")["activity"])
        self.assertFalse(self.call("overview")["camera"])
        self.assertEqual(self.call("close")["revision"], closed["revision"])
        self.call("open", key=self.key("主艇"))
        self.assertEqual(self.call("scene")["meta"]["description"], "")
        self.assertEqual(self.call("status")["customTextures"], 1)
        self.assertFalse(self.call("close")["hasDocument"])
        self.call("new", name="新艇", kind="Shuttle")
        pasted = self.call("edit", operations=[dict(op="paste", clipboard=clip["token"])], dryRun=False)
        self.assertEqual(pasted["customTextures"], 1)
        self.assertEqual(pasted["affected"][0]["identifier"], skin)

    def test_empty_workspace_has_no_edit_or_export_target(self):
        empty = self.call("close", discard=True)
        for action in (
            "edit",
            "scene",
            "inspect",
            "mark_issue",
            "find",
            "copy",
            "scope",
            "focus",
            "capacity",
            "texture",
            "undo",
            "redo",
            "save",
            "export",
            "publish",
        ):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "先新建或打开蓝图"):
                self.call(action, operations=[dict(op="meta", attrs={"name": "意外保存"})], dryRun=False)
        self.assertEqual(self.call("status")["revision"], empty["revision"])
        self.assertFalse(self.call("status")["hasDocument"])
        self.assertFalse(list(self.home.rglob("*.sub")))

    def test_discard_restores_import_and_never_writes_source(self):
        data = base64.b64encode(encode(new_design("导入原图", "Player", "1.0", "Vanilla"))).decode()
        loaded = self.call("import", data=data, discard=True)
        self.call("edit", operations=[dict(op="meta", attrs={"description": "不保存"})], dryRun=False)
        with self.assertRaises(Conflict):
            self.editor.dispatch(
                dict(action="discard", session=loaded["session"], revision=loaded["revision"])
            )
        restored = self.call("discard")
        self.assertFalse(restored["dirty"])
        self.assertEqual(restored["mainName"], "导入原图")
        self.assertEqual(self.call("scene")["meta"]["description"], "")
        self.assertFalse(list(self.editor.library.projects.glob("*.sub")))

    def test_preview_has_its_own_pixels_and_catalog(self):
        key = self.add_decal()
        project = Path(self.call("save")["path"])
        self.call("save", name="副本")
        Image.new("RGB", (12, 8), "purple").save(asset_folder(project) / "Skins" / (key + ".png"))
        other = self.key("主艇")
        version = self.call("status")["catalogRevision"]
        image = self.call("peek", key=other)["custom"][key]["sprite"]["texture"]
        self.assertTrue(image.startswith("data:image/png;base64,"))
        with Image.open(BytesIO(base64.b64decode(image.split(",")[1]))) as preview:
            self.assertEqual(preview.getpixel((0, 0))[:3], (128, 0, 128))
        with Image.open(BytesIO(self.editor.textures.skins[key].png)) as active:
            self.assertEqual(active.getpixel((0, 0))[:3], (255, 165, 0))
        self.assertEqual(self.call("status")["catalogRevision"], version)
        self.call("new", name="空白", kind="Player")
        self.assertNotIn(key, self.editor.catalog.prefabs)
        self.call("peek", key=other)
        self.assertNotIn(key, self.editor.catalog.prefabs)
        self.assertNotIn(key, self.editor.catalog.definitions)
        self.assertFalse(self.editor.textures.skins)

    def test_failed_open_keeps_active_artwork(self):
        key = self.add_decal()
        self.call("save")
        bad = new_design("破损", "Player", "1.0", "Vanilla")
        ET.SubElement(bad, "Hull", ID="3", rect="not a rectangle")
        (self.editor.library.projects / "破损.sub").write_bytes(encode(bad))
        self.call("library", refresh=True)
        with self.assertRaises(ValueError):
            self.call("open", key=self.key("破损"))
        self.assertEqual(self.call("status")["mainName"], "主艇")
        self.assertEqual(self.call("status")["customTextures"], 1)
        self.assertIn(key, self.editor.catalog.prefabs)

    def test_import_does_not_replace_edited_project_artwork(self):
        key = self.add_decal()
        path = Path(self.call("save")["path"])
        png = asset_folder(path) / "Skins" / (key + ".png")
        original = base64.b64encode(png.read_bytes()).decode()
        Image.new("RGB", (12, 8), "purple").save(png)
        state = self.call("open", key=self.key("主艇"))
        with self.assertRaisesRegex(ValueError, "同标识符"):
            self.call("texture", name="标牌", data=original)
        self.assertEqual(self.call("status"), state)
        self.assertNotEqual(self.call("texture", name="橙色标牌", data=original)["key"], key)
        self.call("save")
        with Image.open(png) as saved:
            self.assertEqual(saved.getpixel((0, 0))[:3], (128, 0, 128))

    def test_external_asset_and_blueprint_conflicts_allow_save_as(self):
        key = self.add_decal()
        path = Path(self.call("save")["path"])
        png = asset_folder(path) / "Skins" / (key + ".png")
        Image.new("RGB", (22, 24), "purple").save(png)
        with self.assertRaisesRegex(ValueError, "外部修改"):
            self.call("save")
        with Image.open(png) as original:
            self.assertEqual(original.size, (22, 24))
        copy = Path(self.call("save", name="副本")["path"])
        with Image.open(asset_folder(copy) / "Skins" / (key + ".png")) as saved:
            self.assertEqual(saved.size, (12, 8))
        copy.write_bytes(encode(new_design("其他设计", "Player", "1.0", "Vanilla")))
        with self.assertRaises(Conflict):
            self.call("save")
        self.assertEqual(decode(copy.read_bytes()).get("name"), "其他设计")

    def test_save_preserves_unrelated_declarations_in_project_folder(self):
        self.add_decal()
        project = Path(self.call("save")["path"])
        unrelated = asset_folder(project) / "Skins/Items.xml"
        unrelated.write_text('<Items><Item identifier="other"/></Items>', encoding="utf-8")
        self.call("open", key=self.key("主艇"))
        self.call("save")
        self.assertEqual(ET.parse(unrelated).find("Item").get("identifier"), "other")

    @unittest.skipUnless(os.name == "nt", "Windows refuses to replace an open .sub")
    def test_locked_blueprint_rolls_back_only_managed_assets(self):
        key = self.add_decal()
        path = Path(self.call("save")["path"])
        folder = asset_folder(path) / "Skins"
        note = folder / "credits.txt"
        note.write_text("作者", encoding="utf-8")
        self.call("undo")
        with path.open("rb"), self.assertRaises(PermissionError):
            self.call("save")
        self.assertTrue(self.call("status")["dirty"])
        self.assertEqual(decode(path.read_bytes()).find("Structure").get("identifier"), key)
        self.assertTrue((folder / (key + ".png")).is_file())
        self.assertTrue((folder / "index.json").is_file())
        self.assertFalse(list(path.parent.glob(".substudio-*")))
        self.call("save")
        self.assertEqual(list(folder.iterdir()), [note])

    def test_project_publish_requires_matching_receipt_and_current_review(self):
        self.call("save")
        target = Path(self.call("publish")["path"])
        other = target.parent / "notes.txt"
        other.write_bytes(b"keep")
        original = target.read_bytes()
        repeat = self.call("publish", review=True)
        self.assertTrue(repeat["unchanged"])
        self.assertNotIn("confirmation", repeat)
        self.assertFalse(Path("Projects/.backups").exists())
        self.assertEqual(target.read_bytes(), original)
        self.call("edit", operations=[dict(op="meta", attrs={"description": "更新"})], dryRun=False)
        plan = self.call("publish", review=True)
        self.assertEqual(plan["replacement"]["files"], [target.name])
        self.assertEqual(plan["replacement"]["path"], str(target))
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(Path(plan["replacement"]["backup"]).exists())
        with self.assertRaises(Conflict):
            self.call("publish", confirmation="unconfirmed")
        plan = self.call("publish", review=True)
        self.call("save")
        with self.assertRaises(Conflict):
            self.call("publish", confirmation=plan["confirmation"])
        plan = self.call("publish", review=True)
        stat = target.stat()
        target.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with self.assertRaises(ValueError):
            self.call("publish", confirmation=plan["confirmation"])
        self.assertNotEqual(target.read_bytes(), original)
        target.write_bytes(original)
        plan = self.call("publish", review=True)
        result = self.call("publish", confirmation=plan["confirmation"])
        backup = Path(result["backup"])
        self.assertFalse(backup.is_relative_to(self.editor.library.locals))
        self.assertEqual((backup / target.name).read_bytes(), original)
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertEqual(decode(target.read_bytes()).get("description"), "更新")
        self.call("new", kind="Player", name="主艇", discard=True)
        with self.assertRaisesRegex(ValueError, "另取新名称"):
            self.call("publish", review=True)
        self.call("open", key=self.key("主艇"), discard=True)
        self.call("publish", review=True)
        root = decode(target.read_bytes())
        root.set("type", "Outpost")
        target.write_bytes(encode(root))
        with self.assertRaises(ValueError):
            self.call("publish", review=True)
        self.assertEqual(decode(target.read_bytes()).get("type"), "Outpost")

    def test_local_publish_does_not_mark_project_saved_or_redirect_discard(self):
        target = Path(self.call("publish")["path"])
        self.call("open", key=self.key("主艇", "local"), discard=True)
        project = Path(self.call("save")["path"])
        for description in ("首次导出", "再次导出"):
            self.call("save_options", description=description, dryRun=False)
            plan = self.call("publish", review=True)
            result = self.call("publish", confirmation=plan["confirmation"])
            self.assertTrue(result["dirty"])
            self.assertEqual(decode(target.read_bytes()).get("description"), description)
            self.assertEqual(decode(project.read_bytes()).get("description"), "")
        self.assertEqual(self.call("discard")["project"], "主艇")
        self.assertEqual(self.call("scene")["meta"]["description"], "")

    def test_first_save_binds_only_this_documents_unchanged_export(self):
        target = Path(self.call("publish")["path"])
        with patch("textures.atomic_save", side_effect=OSError("locked")), self.assertRaisesRegex(OSError, "locked"):
            self.call("save")
        self.assertTrue(self.call("publish", review=True)["unchanged"])
        self.call("save")
        self.call("open", key=self.key("主艇"))
        self.assertTrue(self.call("publish", review=True)["unchanged"])
        self.call("save", name="其他项目")
        self.call("edit", dryRun=False, operations=[dict(op="meta", attrs={"name": "主艇"})])
        with self.assertRaisesRegex(ValueError, "另取新名称"):
            self.call("publish", review=True)
        self.call("new", name="另一艘艇", kind="Player", discard=True)
        other = Path(self.call("publish")["path"])
        original = other.read_bytes()
        other.write_bytes(target.read_bytes())
        self.call("save")
        other.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "另取新名称"):
            self.call("publish", review=True)

    def test_managed_replacement_retires_only_recorded_artwork_and_rolls_back(self):
        key = self.add_decal()
        self.call("save")
        target = Path(self.call("publish")["path"])
        skins = target.parent / "Skins"
        original = {p.name: p.read_bytes() for p in skins.iterdir()}
        self.call("undo")
        self.call("save")
        plan = self.call("publish", review=True)
        self.assertEqual(plan["replacement"]["removed"], sorted("Skins/" + name for name in original))
        self.assertIn(key + ".png", original)
        self.assertTrue(skins.is_dir())
        with patch("blueprint.atomic_save", side_effect=OSError("receipt")), self.assertRaisesRegex(OSError, "receipt"):
            self.call("publish", confirmation=plan["confirmation"])
        self.assertEqual({p.name: p.read_bytes() for p in skins.iterdir()}, original)
        self.assertIsNotNone(decode(target.read_bytes()).find("Structure"))
        note = skins / "玩家说明.txt"
        note.write_bytes(b"keep")
        plan = self.call("publish", review=True)
        result = self.call("publish", confirmation=plan["confirmation"])
        self.assertEqual(list(skins.iterdir()), [note])
        self.assertEqual(note.read_bytes(), b"keep")
        self.assertEqual((Path(result["backup"]) / "Skins" / (key + ".png")).read_bytes(), original[key + ".png"])
        self.assertIsNone(ET.parse(target.parent / "filelist.xml").find("Structure"))
        self.assertTrue(self.call("publish", review=True)["unchanged"])

    def test_reused_project_name_and_damaged_receipt_do_not_grant_replacement(self):
        project = Path(self.call("save")["path"])
        target = Path(self.call("publish")["path"])
        self.call("new", name="主艇", kind="Player")
        self.editor.index.result()
        project.unlink()
        self.call("save", description="独立项目")
        with self.assertRaisesRegex(ValueError, "另取新名称"):
            self.call("publish", review=True)
        self.assertEqual(decode(target.read_bytes()).get("description"), "")
        self.call("new", name="副艇", kind="Player")
        self.call("publish")
        receipt, = Path("Projects/.published").glob("*.json")
        receipt.write_bytes(b"{")
        self.call("save")
        self.assertEqual(receipt.read_bytes(), b"{")
        with self.assertRaisesRegex(ValueError, "另取新名称"):
            self.call("publish", review=True)

    def test_managed_harbor_update_removes_retired_registration(self):
        self.call("new", name="港口", kind="OutpostModule", discard=True)
        self.call("edit", dryRun=False, operations=[
            dict(op="add", kind="Hull", rect=[0, 100, 200, 100]),
            dict(op="add", kind="Gap", rect=[-4, 90, 8, 80]),
        ])
        self.call("save", harbor={"enabled": True})
        target = Path(self.call("publish")["path"])
        self.call("save", harbor={"price": 420})
        plan = self.call("publish", review=True)
        self.call("publish", confirmation=plan["confirmation"])
        self.assertEqual(ET.parse(target.parent / "Harbor.xml").getroot()[0].get("price"), "420")
        self.call("save", harbor={"enabled": False})
        plan = self.call("publish", review=True)
        self.assertEqual(set(plan["replacement"]["removed"]), {"Harbor.xml", "Harbor.zh.xml", "Harbor.en.xml"})
        self.call("publish", confirmation=plan["confirmation"])
        self.assertFalse(list(target.parent.glob("Harbor*.xml")))
        self.assertIsNone(ET.parse(target.parent / "filelist.xml").find("PurchasableOutpostModules"))
        self.call("open", key=self.key("港口", "local"))
        self.assertFalse(self.call("save_options")["harbor"]["enabled"])

    def test_local_replacement_refuses_incompatible_type_and_linked_package(self):
        target = Path(self.call("publish")["path"])
        self.call("open", key=self.key("主艇", "local"), discard=True)
        data = target.read_bytes()
        root = decode(data)
        root.set("tags", "Shuttle")
        target.write_bytes(encode(root))
        self.call("open", key=self.key("主艇", "local"), discard=True)
        self.call("edit", operations=[dict(op="meta", attrs={"tags": "0"})], dryRun=False)
        with self.assertRaisesRegex(ValueError, "类型"):
            self.call("publish", update=True)
        self.assertEqual(decode(target.read_bytes()).get("tags"), "Shuttle")
        self.editor.index.result()
        other = self.home / "external"
        self.assertEqual(target.parent.resolve(), self.home / "LocalMods/主艇")
        target.parent.rename(other)
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(other), str(target.parent))
            self.addCleanup(target.parent.rmdir)
        else:
            target.parent.symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "路径"):
            self.call("publish", update=True)
        self.assertEqual(decode((other / target.name).read_bytes()).get("tags"), "Shuttle")

    def test_local_replacement_detects_legacy_enemy_submarine_entry(self):
        target = Path(self.call("publish")["path"])
        manifest = target.parent / "filelist.xml"
        data = ET.parse(manifest)
        ET.SubElement(data.getroot(), "EnemySubmarine", file="%ModDir%/敌艇.sub")
        data.write(manifest, encoding="utf-8")
        self.call("open", key=self.key("主艇", "local"), discard=True)
        with self.assertRaisesRegex(ValueError, "蓝图声明"):
            self.call("publish", update=True)

    def test_replacement_failure_restores_each_file(self):
        self.call("save")
        target = Path(self.call("publish")["path"])
        self.add_decal()
        def contents():
            return {f.relative_to(target.parent): f.read_bytes() for f in target.parent.rglob("*") if f.is_file()}
        before = contents()
        for failure in ("backup", "write"):
            plan = self.call("publish", review=True)
            original = Path.replace
            def replace(path, destination):
                if destination == target.parent / "filelist.xml":
                    raise OSError("write")
                return original(path, destination)
            fault = patch("blueprint.shutil.copy2", side_effect=OSError("backup")) if failure == "backup" else patch.object(Path, "replace", replace)
            with fault, self.assertRaisesRegex(OSError, failure):
                self.call("publish", confirmation=plan["confirmation"])
            if failure == "backup":
                self.assertFalse(list(Path("Projects/.backups").iterdir()))
            self.assertEqual(contents(), before)
            self.assertFalse((target.parent / "Skins").exists())

    def test_enabled_export_survives_project_switch_and_local_update(self):
        key = self.add_decal()
        self.call("save")
        local = Path(self.call("publish")["path"])
        filelist = local.parent / "filelist.xml"
        manifest = ET.parse(filelist)
        manifest.find("Structure").set("file", "LocalMods/主艇/Skins/Structures.xml")
        manifest.write(filelist, encoding="utf-8")
        self.configure('<package path="LocalMods/主艇/filelist.xml"/>')
        self.call("reload")
        self.assertTrue(self.editor.catalog.prefabs[key]["custom"])
        self.call("new", name="空白", kind="Player")
        self.assertEqual(self.editor.catalog.prefabs[key]["package"], "主艇")
        graphic = self.editor.catalog.prefabs[key]["sprite"]["texture"]
        self.assertEqual(self.editor.catalog.textures[graphic], local.parent / "Skins" / (key + ".png"))
        self.call("open", key=self.key("主艇", "local"), discard=True)
        self.assertTrue(self.call("status")["canUpdate"])
        self.call("edit", operations=[dict(op="meta", attrs={"description": "本地更新"})], dryRun=False)
        plan = self.call("publish", update=True)
        self.call("publish", update=True, confirmation=plan["confirmation"])
        self.assertEqual(decode(local.read_bytes()).get("description"), "本地更新")
        self.add_decal("新增装饰")
        with self.assertRaisesRegex(ValueError, "新增"):
            self.call("publish", update=True)
        with ZipFile(BytesIO(self.call("export", pack=True))) as archive:
            self.assertEqual(len([p for p in archive.namelist() if p.endswith(".png")]), 2)

    def test_local_update_cannot_override_a_renamed_document(self):
        local = Path(self.call("publish")["path"])
        self.call("open", key=self.key("主艇", "local"), discard=True)
        edit = dict(op="meta", attrs={"name": "新艇", "price": 2500})
        renamed = self.call("edit", operations=[edit], dryRun=False)
        self.assertFalse(renamed["canUpdate"])
        with self.assertRaisesRegex(ValueError, "原名"):
            self.call("publish", name="主艇", update=True)
        self.assertTrue(self.call("status")["dirty"])
        self.assertEqual(decode(local.read_bytes()).get("price"), "1000")

    def test_local_update_requires_the_package_declarations(self):
        self.add_decal()
        local = Path(self.call("publish")["path"])
        self.call("open", key=self.key("主艇", "local"), discard=True)
        (local.parent / "Skins/Structures.xml").unlink()
        self.call("edit", operations=[dict(op="meta", attrs={"description": "更新"})], dryRun=False)
        with self.assertRaisesRegex(ValueError, "贴图定义"):
            self.call("publish", update=True)
        self.assertEqual(decode(local.read_bytes()).get("description"), "")

    def test_reload_with_changed_mod_sprite_keeps_id_and_dependencies(self):
        package = Path("LocalMods/基础素材")
        folder = package / "部件"
        folder.mkdir(parents=True)
        (package / "filelist.xml").write_text(
            '<contentpackage name="基础素材"><Item file="%ModDir%/部件/items.xml"/></contentpackage>',
            encoding="utf-8",
        )
        (folder / "items.xml").write_text(
            '<Items><Item identifier="custompump" name="泵"><Sprite texture="source.png"/>'
            '<Pump maxflow="875"/></Item></Items>',
            encoding="utf-8",
        )
        Image.new("RGB", (32, 16), "blue").save(folder / "source.png")
        self.configure('<package path="LocalMods/基础素材/filelist.xml"/>')
        self.call("reload")
        key = self.call("texture", base="custompump", fromPrefab="custompump")["key"]
        self.call("edit", dryRun=False, operations=[dict(op="add", identifier=key, x=0, y=0)])
        saved = Path(self.call("save")["path"])
        Image.new("RGB", (64, 32), "blue").save(folder / "source.png")
        self.call("reload")
        self.assertEqual(list(self.editor.textures.skins), [key])
        self.assertEqual(self.editor.catalog.prefabs[key]["sprite"]["src"], [0, 0, 64, 32])
        self.call("save")
        self.call("open", key=self.key("主艇"))
        self.assertEqual(decode(saved.read_bytes()).get("requiredcontentpackages"), "Vanilla, 基础素材")
        with ZipFile(BytesIO(self.call("export", pack=True))) as archive:
            item = ET.fromstring(archive.read("主艇/Skins/Items.xml")).find("Item")
            self.assertEqual(item.get("identifier"), key)
            self.assertEqual(item.get("variantof"), "custompump")
            self.assertEqual(item.find("Sprite").get("texture"), f"%ModDir%/Skins/{key}.png")
            with Image.open(BytesIO(archive.read(f"主艇/Skins/{key}.png"))) as image:
                self.assertEqual(image.size, (64, 32))
