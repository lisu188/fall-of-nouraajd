"""Checks for readable UI content, shared colors, and font assets; no game window is created."""

import json
import re
import unittest
from pathlib import Path

from PIL import Image, ImageFont

ROOT = Path(__file__).resolve().parents[1]


def luminance(color):
    channels = [value / 255.0 for value in color]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear))


class UiAccessibilityTest(unittest.TestCase):
    def testConfiguredAbilitiesHaveReadableLabelsAndDescriptions(self):
        interactions = json.loads((ROOT / "res/config/interactions.json").read_text(encoding="utf-8"))
        self.assertTrue(interactions)
        for ability_id, definition in interactions.items():
            for field in ("label", "description"):
                with self.subTest(ability=ability_id, field=field):
                    value = definition.get("properties", {}).get(field)
                    self.assertIsInstance(value, str)
                    self.assertTrue(value.strip(), f"{ability_id} needs an authored {field}")
                    if field == "label":
                        self.assertNotRegex(value, r"[a-z][A-Z]|_", "Ability labels must use readable words")

    def testSharedTextColorsMeetBodyContrast(self):
        source = (ROOT / "src/gui/CUiTheme.h").read_text(encoding="utf-8")
        palette = {
            name: tuple(int(channel) for channel in channels)
            for name, *channels in re.findall(r"SDL_Color (\w+)\{(\d+), (\d+), (\d+), 255\}", source)
        }
        for foreground in ("Text", "Muted", "Accent", "Danger", "Success"):
            for background in ("Background", "Panel", "Selection"):
                with self.subTest(foreground=foreground, background=background):
                    light, dark = sorted((luminance(palette[foreground]), luminance(palette[background])), reverse=True)
                    ratio = (light + 0.05) / (dark + 0.05)
                    self.assertGreaterEqual(ratio, 4.5)

    def testInkContrastOnOriginalButtonFacesAndManuscript(self):
        # Bound contrast using each channel's minimum, including the darkest engraved line beneath the writing.
        for name, margin, ink, wash, opacity in (
            ("manuscript", 0.005, (104, 49, 16), (255, 234, 189), 161),
            ("button_off", 0.15, (39, 25, 15), (0, 0, 0), 0),
            ("button_on", 0.15, (39, 25, 15), (241, 223, 184), 123),
            ("button_off", 0.15, (84, 58, 38), (213, 196, 160), 227),
            ("tooltip", 0.1, (104, 49, 16), (241, 223, 184), 199),
        ):
            with self.subTest(asset=name, opacity=opacity), Image.open(ROOT / f"res/images/{name}.png") as texture:
                w, h = texture.size
                x, y = int(w * margin), int(h * margin)
                darkest = [low for low, _ in texture.convert("RGB").crop((x, y, w - x, h - y)).getextrema()]
                background = [(a * (255 - opacity) + b * opacity) // 255 for a, b in zip(darkest, wash)]
                self.assertGreaterEqual((luminance(background) + 0.05) / (luminance(ink) + 0.05), 4.5)

    def testBundledSmallestFontHasReadableGlyphHeight(self):
        # XAG 101 measures the visible ascender-to-descender body, not the nominal font size.
        source = (ROOT / "src/gui/CTextManager.cpp").read_text(encoding="utf-8")
        size = int(re.search(r'role == "small"\s*\?\s*(\d+)', source).group(1))
        for display_scale in (1, 2):
            font = ImageFont.truetype(str(ROOT / "res/fonts/SourceSans3-Regular.ttf"), size * display_scale)
            bounds = font.getbbox("Agpq")
            self.assertGreaterEqual(bounds[3] - bounds[1], 18 * display_scale)
        for license_name in ("SourceSans-LICENSE.md", "SourceSerif-LICENSE.md"):
            self.assertIn("SIL OPEN FONT LICENSE", (ROOT / "res/fonts" / license_name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
