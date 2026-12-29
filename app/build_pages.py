"""Build the browser demo for GitHub Pages from an explicit public file list."""

import argparse
import json
from pathlib import Path
import shutil


APP = Path(__file__).resolve().parent
ASSETS = (
    "app.css", "app.js", "browser-demo.js", "icon.png", "icon.svg",
    "manifest.webmanifest", "sw.js",
)


def build(output):
    permitted = {*ASSETS, "index.html", "demo_catalog.json", ".nojekyll"}
    if output.is_symlink() or (output.exists() and any(
        path.name not in permitted or path.is_symlink() or not path.is_file()
        for path in output.iterdir()
    )):
        raise ValueError("The Pages output folder has unexpected files. Use an empty output folder.")
    demo = json.loads((APP / "demo_catalog.json").read_text(encoding="utf-8"))
    if demo.get("playlists") or any("spotify_url" in row for row in demo["tracks"] + demo["podcasts"]):
        raise ValueError("Only synthetic catalog records belong in the public demo.")
    output.mkdir(parents=True, exist_ok=True)
    for name in ASSETS:
        shutil.copyfile(APP / "static" / name, output / name)
    html = (APP / "static/index.html").read_text(encoding="utf-8")
    html = html.replace("<head>", '<head>\n  <meta name="playlist-studio-mode" content="browser">', 1)
    (output / "index.html").write_text(html, encoding="utf-8")
    (output / "demo_catalog.json").write_text(json.dumps(demo, ensure_ascii=False), encoding="utf-8")
    (output / ".nojekyll").touch()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist/pages"))
    build(parser.parse_args().output)


if __name__ == "__main__":
    main()
