"""Generate the browser swatches from the Spyder Checkr Photo Lab values."""

import json
from pathlib import Path


XYZ_D50_TO_SRGB = (
    (3.1338561, -1.6168667, -0.4906146),
    (-0.9787684, 1.9161415, 0.0334540),
    (0.0719453, -0.2289914, 1.4052427),
)


def lab_to_srgb(lab):
    lightness, a, b = lab
    y = (lightness + 16) / 116
    delta = 6 / 29
    xyz = [
        white * (value**3 if value > delta else 3 * delta**2 * (value - 4 / 29))
        for value, white in zip((y + a / 500, y, y - b / 200), (0.96422, 1.0, 0.82521))
    ]
    linear = [min(1, max(0, sum(w * x for w, x in zip(row, xyz)))) for row in XYZ_D50_TO_SRGB]
    encoded = [12.92 * c if c <= 0.0031308 else 1.055 * c**(1 / 2.4) - 0.055 for c in linear]
    return "#" + "".join(f"{round(c * 255):02x}" for c in encoded)


if __name__ == "__main__":
    directory = Path(__file__).resolve().parent
    patches = json.loads((directory / "spyder-photo.json").read_text(encoding="utf-8"))
    swatches = [[patch["id"], lab_to_srgb(patch["lab"])] for patch in patches]
    (directory.parent / "ui" / "reference.js").write_text(
        "// Preview swatches derived from engine/spyder-photo.json.\n"
        + "window.photoReference = " + json.dumps(swatches) + ";\n",
        encoding="utf-8",
    )
