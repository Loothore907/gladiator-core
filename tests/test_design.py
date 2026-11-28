"""The design tokens (design/tokens.css) are the home page's look, written out for other pages to copy.

Checked here: every token the home page's stylesheet also defines has the same value in both, light and dark, and
every other colour in the tokens is one the home page really uses. So the tokens cannot drift from the page that is
live without this test saying so."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKENS = ROOT / "design" / "tokens.css"
SITE = ROOT / "website"
DARK = "@media (prefers-color-scheme: dark)"


def variables(css: str) -> tuple[dict[str, str], dict[str, str]]:
    """The custom properties of the first `:root` block (light) and of the `:root` inside the dark-mode query."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    def block(text: str) -> dict[str, str]:
        match = re.search(r":root\s*\{(.*?)\}", text, flags=re.S)
        assert match, "no :root block"
        return {k: v.strip() for k, v in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", match.group(1))}

    light = block(css.split(DARK)[0])
    dark = block(css.split(DARK, 1)[1]) if DARK in css else {}
    return light, dark


class DesignTokenTests(unittest.TestCase):
    def setUp(self):
        self.tokens = variables(TOKENS.read_text(encoding="utf-8"))
        self.page = variables((SITE / "styles.css").read_text(encoding="utf-8"))
        used = (SITE / "styles.css").read_text(encoding="utf-8") + (SITE / "index.html").read_text(encoding="utf-8")
        self.used = used.lower().replace("%23", "#")

    def test_shared_tokens_match_the_home_page(self):
        for mode, tokens, page in (("light", self.tokens[0], self.page[0]), ("dark", self.tokens[1], self.page[1])):
            shared = tokens.keys() & page.keys()
            self.assertTrue(shared, f"no {mode} token in common with the home page")
            for name in sorted(shared):
                self.assertEqual(tokens[name], page[name], f"{mode} {name} differs from website/styles.css")

    def test_every_dark_value_the_home_page_switches_is_in_the_tokens(self):
        self.assertEqual(sorted(self.page[1]), sorted(self.tokens[1]))

    def test_every_colour_is_one_the_home_page_uses(self):
        for mode in self.tokens:
            for name, value in mode.items():
                for colour in re.findall(r"#[0-9a-fA-F]{6}\b", value):
                    self.assertIn(colour.lower(), self.used, f"{name} {colour} is not on the home page")

    def test_fonts_are_the_home_page_files(self):
        for font in re.findall(r'url\("fonts/([^"]+)"\)', TOKENS.read_text(encoding="utf-8")):
            self.assertTrue((SITE / "fonts" / font).is_file(), font)

    def test_the_race_runner_pages_carry_exact_copies(self):
        # The runner's container does not hold website/, so its pages keep their own copies; they must not drift.
        pages = ROOT / "engine" / "pages"
        self.assertEqual((pages / "tokens.css").read_bytes(), TOKENS.read_bytes())
        for font in sorted((SITE / "fonts").iterdir()):
            self.assertEqual((pages / "fonts" / font.name).read_bytes(), font.read_bytes(), font.name)


if __name__ == "__main__":
    unittest.main()
