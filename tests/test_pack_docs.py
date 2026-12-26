"""docs/packs/<pack>.md is written from the packs (tools/pack_docs.py): every pack has its page, up to date and in the menu."""
import unittest

from tools import pack_docs


class PackDocsTests(unittest.TestCase):
    def test_every_packs_page_says_what_the_pack_does(self):
        menu = (pack_docs.ROOT / "mkdocs.yml").read_text(encoding="utf-8")
        for path, wanted in pack_docs.pages().items():
            with self.subTest(page=path.name):
                self.assertTrue(path.exists(), "run python tools/pack_docs.py")
                self.assertEqual(path.read_text(encoding="utf-8"), wanted, "out of date: run python tools/pack_docs.py")
                self.assertIn(f"packs/{path.name}", menu)


if __name__ == "__main__":
    unittest.main()
