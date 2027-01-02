"""Every award of every pack has its picture, drawn by tools/award_images.py and up to date (tests of the packs: packs.py)."""
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ElementTree
from types import SimpleNamespace

from pulsestats.api.web.packs import _award_image
from pulsestats.api.web.schemas import AwardDefinitionBody
from tests.packs import ALL_PACKS, ROOT, load_pack


class AwardImagesTests(unittest.TestCase):
    def test_every_award_has_a_picture_there_is(self):
        for path in ALL_PACKS:
            for award in load_pack(path).get("awards") or []:
                with self.subTest(pack=path.stem, award=award["award_key"]):
                    image = award.get("image") or ""
                    self.assertTrue(image.startswith("/api/images/"), image)
                    self.assertTrue((ROOT / "pulsestats_images" / image.removeprefix("/api/images/")).is_file(), image)

    def test_they_are_up_to_date(self):
        result = subprocess.run([sys.executable, str(ROOT / "tools" / "award_images.py"), "--check"],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_each_one_is_a_drawing_with_a_name_and_a_credit(self):
        for path in (ROOT / "pulsestats_images" / "awards").glob("*.svg"):
            root = ElementTree.parse(path).getroot()
            self.assertTrue(root.get("aria-label"), path.name)
            self.assertIn("CC BY 3.0", path.read_text(encoding="utf-8"), path.name)

    def test_loading_a_pack_keeps_a_picture_chosen_in_the_panel(self):
        medal, chosen = "/api/images/awards/best_killer.svg", "/api/images/uploads/mine.png"
        body = AwardDefinitionBody(period_kind="map", award_key="best_killer", display_name="Best killer",
                                   entity_type="player", value_expression="kills", image=medal)
        for stored, expected in ((chosen, chosen), (None, medal), ("", medal), (medal, medal)):
            row = {"period_kind": "map", "award_key": "best_killer", "scope_target": None, "image": stored}
            server = SimpleNamespace(period_manager=SimpleNamespace(_award_rows=[row]))
            self.assertEqual(_award_image(server, body), expected)
        self.assertEqual(_award_image(SimpleNamespace(period_manager=SimpleNamespace(_award_rows=[])), body), medal)
