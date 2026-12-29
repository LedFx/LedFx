"""Join the pictures of a folder to one that moves: film.py FOLDER TARGET MS_A_PICTURE."""

import sys
from pathlib import Path

from PIL import Image

folder, target, ms = sys.argv[1:]
first, *others = [Image.open(path) for path in sorted(Path(folder).glob("*.png"))]
first.save(
    target, save_all=True, append_images=others, duration=int(ms), loop=0, quality=80
)
