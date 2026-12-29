from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from app.build_pages import ASSETS, build


class PagesBuildTests(unittest.TestCase):
    def test_existing_private_file_blocks_build_and_is_preserved(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            private_file = output / "song_memory.json"
            private_file.write_text("private catalog sentinel")
            with self.assertRaisesRegex(ValueError, "unexpected files"):
                build(output)
            self.assertEqual(private_file.read_text(), "private catalog sentinel")
            self.assertEqual(list(output.iterdir()), [private_file])

    def test_pages_contains_only_public_browser_files(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "project-site"
            build(output)
            names = {path.name for path in output.iterdir()}
            self.assertEqual(names, {*ASSETS, "index.html", "demo_catalog.json", ".nojekyll"})
            index = (output / "index.html").read_text()
            self.assertIn('content="browser"', index)
            self.assertIn('src="./app.js"', index)
            manifest = json.loads((output / "manifest.webmanifest").read_text())
            self.assertEqual(manifest["start_url"], "./")
            catalog = json.loads((output / "demo_catalog.json").read_text())
            self.assertEqual(catalog["playlists"], [])
            self.assertTrue(catalog["tracks"])
            self.assertTrue(catalog["podcasts"])
            self.assertTrue(all("spotify_url" not in item for item in catalog["tracks"] + catalog["podcasts"]))


if __name__ == "__main__":
    unittest.main()
