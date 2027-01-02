import unittest
from unittest.mock import patch
from zipfile import ZipFile

from blueprint import decode, kind_of
from tests import test_editor as editor


@unittest.skipUnless((editor.GAME / "Content/Submarines/Kastrull.sub").is_file(), "需要本机游戏。")
class LinkedShipUI(unittest.TestCase):
    setUpClass = classmethod(editor.EditorTests.setUpClass.__func__)
    wait_for_workspace = editor.EditorTests.wait_for_workspace
    window = editor.EditorTests.window
    state = editor.EditorTests.state
    call = editor.EditorTests.call
    wait_state = editor.EditorTests.wait_state
    edit = editor.EditorTests.edit

    def setUp(self):
        editor.EditorTests.setUp(self)
        self.page.emulate_media(reduced_motion="reduce")
        self.page.set_default_timeout(16000)
        library = self.editor.studio.library
        self.enterContext(patch.object(library, "locals", library.projects.parent / "LocalMods"))
        source = next(row for row in self.call("library", source="vanilla", q="Kastrull")["items"]
                      if row["file"] == "Kastrull.sub")
        self.call("open", key=source["key"], discard=True)
        self.page.evaluate("SubStudio.ready()")
        self.page.locator('[data-scope="0"]').click()
        self.wait_state(name="KastrullDrone", scope=0)
        self.assertIn("Kastrull.sub › KastrullDrone", self.page.locator("#doc-title").text_content())

    def menu(self, command):
        self.page.locator('[data-action="export"]').click()
        self.page.locator(f'[data-menu="{command}"]').click()

    def download(self):
        with self.page.expect_download(timeout=30000) as event:
            self.page.locator("#confirm").click()
        return event.value

    def test_export_current_shuttle_and_save_whole_ship(self):
        p = self.page
        with self.edit():
            self.call("edit", operations=[dict(op="move", id=2, dx=16, dy=0)], dryRun=False)
        revision = self.state()["revision"]
        self.menu("linked-export")
        self.assertEqual(p.locator("#save-name").input_value(), "KastrullDrone")
        self.assertEqual(p.locator("#save-class").input_value(), "Shuttle")
        self.assertTrue(p.locator("#save-hideinmenus").is_checked())
        p.locator("#save-hideinmenus").uncheck()
        p.locator("#save-price").fill("12000")
        file = self.download()
        self.assertEqual(file.suggested_filename, "KastrullDrone.sub")
        child = decode(file.path().read_bytes())
        self.assertEqual(kind_of(child), "Shuttle")
        self.assertEqual(child.get("price"), "12000")
        self.assertNotIn("HideInMenus", child.get("tags"))
        self.assertNotIn("linkedto", child.attrib)
        self.assertTrue(child.get("previewimage"))
        self.assertTrue(child.find("Item[@ID='2']").get("rect").startswith("48,"))
        self.wait_state(scope=0, dirty=True, revision=revision)
        self.menu("linked-export")
        p.locator('[data-format="pack"]').click()
        file = self.download()
        with ZipFile(file.path()) as archive:
            sub, = [name for name in archive.namelist() if name.endswith(".sub")]
            self.assertEqual(kind_of(decode(archive.read(sub))), "Shuttle")
        self.board.focus()
        p.keyboard.press("Control+s")
        self.assertEqual(p.locator("#save-name").input_value(), "Kastrull")
        self.assertEqual(p.locator("#save-price").input_value(), "31000")
        p.locator("#save-name").fill("整艇")
        p.locator("#confirm").click()
        p.locator("#publish-saved").wait_for()
        root = decode((self.editor.studio.library.projects / "整艇.sub").read_bytes())
        drone = root.find("LinkedSubmarine")
        self.assertEqual(root.get("name"), "整艇")
        self.assertEqual(drone.get("price"), "1000")
        self.assertIn("HideInMenus", drone.get("tags"))
        self.assertEqual(drone.find("Item[@ID='2']").get("rect"), child.find("Item[@ID='2']").get("rect"))
        self.wait_state(scope=0, dirty=False)

    def test_shuttle_project_publish_and_reuse(self):
        p = self.page
        p.locator("#theme-toggle").click()
        self.menu("linked-save")
        p.locator("#save-name").fill("穿梭艇甲")
        p.locator("#save-price").fill("15000")
        p.locator("#save-hideinmenus").uncheck()
        p.locator("#confirm").click()
        p.locator("#publish-saved").click()
        self.assertEqual(p.locator("#save-name").input_value(), "穿梭艇甲")
        self.assertEqual(p.locator("#save-price").input_value(), "15000")
        self.assertFalse(p.locator("#save-hideinmenus").is_checked())
        p.locator("#confirm").click()
        p.locator("#modal").wait_for(state="hidden")
        self.wait_state(scope=0, dirty=False, name="KastrullDrone")
        library = self.editor.studio.library
        for path in [library.projects / "穿梭艇甲.sub", library.locals / "穿梭艇甲/穿梭艇甲.sub"]:
            ship = decode(path.read_bytes())
            self.assertEqual(kind_of(ship), "Shuttle")
            self.assertEqual(ship.get("price"), "15000")
            self.assertNotIn("HideInMenus", ship.get("tags"))
        self.menu("linked-replace")
        p.locator("#lib-source").select_option("project")
        p.locator(".library-entry").filter(has_text="穿梭艇甲").first.click()
        self.assertIn("穿梭艇甲", p.locator(".linked-names").inner_text())
        with self.edit():
            p.locator("#confirm").click()
        self.wait_state(scope=0, name="穿梭艇甲", dirty=True)
        p.keyboard.press("Control+z")
        self.wait_state(scope=0, name="KastrullDrone", dirty=False)

    def test_replace_shuttle_from_file_select_port_and_undo(self):
        p = self.page
        ships = editor.GAME / "Content/Submarines"
        p.keyboard.press("Control+f")
        p.locator("#obj-search").fill("#2")
        p.locator("#obj-search").press("Enter")
        self.wait_state(selected=[2])
        before = self.state()["revision"]
        self.menu("linked-replace")
        p.locator("#linked-file").set_input_files(ships / "RemoraDrone.sub")
        p.locator(".dialog-error").wait_for()
        self.wait_state(scope=0, revision=before, selected=[2])
        p.locator("#linked-file").set_input_files(ships / "Selkie.sub")
        port = p.locator("#linked-port")
        choices = port.locator("option")
        choices.first.wait_for(state="attached")
        self.assertIn("Selkie", p.locator(".linked-names").inner_text())
        self.assertGreater(choices.count(), 1)
        second = choices.nth(1).get_attribute("value")

        def reject_port(route):
            if route.request.method == "POST" and route.request.post_data_json.get("port") == int(second):
                route.fulfill(status=409, json={"error": "请重新选择对接口"})
            else:
                route.continue_()

        p.route("**/api", reject_port)
        port.select_option(second)
        p.locator(".dialog-error").wait_for()
        self.assertTrue(p.locator("#confirm").is_disabled())
        self.assertTrue(port.is_enabled())
        p.unroute("**/api", reject_port)
        first = choices.first.get_attribute("value")
        with p.expect_response(lambda r: r.request.method == "POST" and
                               r.request.post_data_json.get("port") == int(first)):
            port.select_option(first)
        self.wait_state(scope=0, revision=before)
        with self.edit():
            p.locator("#confirm").click()
        self.wait_state(scope=0, name="Selkie", selected=[])
        child = self.editor.studio.root.find("LinkedSubmarine")
        self.assertEqual(child.get("linkedto"), "523")
        self.assertEqual(child.get("originalmyport"), first)
        p.keyboard.press("Control+z")
        self.wait_state(scope=0, name="KastrullDrone", selected=[])
        p.keyboard.press("Control+y")
        self.wait_state(scope=0, name="Selkie", selected=[])
