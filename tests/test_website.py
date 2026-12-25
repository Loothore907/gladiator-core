"""The home page (website/, published at gladiatorbench.com by .github/workflows/pages.yml).

It is one static page and a not-found page. Checked here: every address on them leads somewhere that exists, they
run no script and load nothing from anywhere else (the fonts and pictures are in website/), a link within the page
names a part of it that is there, the command the home page prints is one CI plays, and what search engines and
link previews read (the head's tags, the structured data, robots.txt, sitemap.xml, llms.txt) is complete and true."""

import json
import re
import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "website"
# The only places these pages send anyone: the project's own pages (the home page, Ledger, and the Gladiator Bench
# app's results, plans and sign-in pages) and its own two repositories.
OWN = (
    "https://gladiatorbench.com/",
    "https://ledger.gladiatorbench.com/",
    "https://results.gladiatorbench.com/",
    "https://app.gladiatorbench.com/plans",
    "https://app.gladiatorbench.com/start",
    "https://app.gladiatorbench.com/signin",
    "https://app.gladiatorbench.com/terms",
    "https://app.gladiatorbench.com/privacy",
    "mailto:support@gladiatorbench.com",
    "https://github.com/Loothore907/gladiator-core",
    "https://github.com/Loothore907/gladiator-ledger",
)
IN_THIS_REPO = "https://github.com/Loothore907/gladiator-core/"


class Read(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.loaded, self.tags, self.code, self.meta, self._in = [], [], [], [], {}, []
        self.ids, self.canonical, self.data = set(), None, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        # Structured data for search engines is a script element the browser never runs: it is read as data,
        # and it may load nothing.
        if tag == "script" and attrs.get("type") == "application/ld+json" and "src" not in attrs:
            tag = "ld+json"
            self.data.append("")
        self.tags.append(tag)
        self._in.append(tag)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if tag == "a":
            self.links.append(attrs.get("href") or "")
        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonical = attrs.get("href")
        elif tag == "link":
            self.loaded.append(attrs.get("href") or "")
        if tag in ("img", "script", "iframe", "source", "video", "audio", "object", "embed"):
            self.loaded.append(attrs.get("src") or attrs.get("data") or "")
        if tag == "meta" and (attrs.get("name") or attrs.get("property")):
            self.meta[attrs.get("name") or attrs["property"]] = attrs.get("content") or ""

    def handle_endtag(self, tag):
        if tag == "script" and self._in and self._in[-1] == "ld+json":
            tag = "ld+json"
        while self._in and self._in.pop() != tag:
            pass

    def handle_data(self, data):
        if self._in and self._in[-1] == "code":
            self.code.append(data.strip())
        if self._in and self._in[-1] == "ld+json":
            self.data[-1] += data


def read(name: str) -> Read:
    page = Read()
    page.feed((SITE / name).read_text(encoding="utf-8"))
    return page


def read_footer(html: str) -> list[str]:
    page = Read()
    page.feed("<footer" + html)
    return page.links


class HomePageTests(unittest.TestCase):
    def test_there_is_a_home_page_and_a_not_found_page(self):
        self.assertEqual(sorted(p.name for p in SITE.glob("*.html")), ["404.html", "index.html"])

    def test_every_link_goes_to_the_projects_own_pages_and_to_something_that_exists(self):
        for name in ("index.html", "404.html"):
            page = read(name)
            links = page.links
            self.assertTrue(links, name)
            for link in links:
                # a link within the page (the bar along the top) names a part of the page that is there
                if link.startswith("#"):
                    self.assertIn(link[1:], page.ids, f"{name}: {link}")
                    continue
                self.assertTrue(any(link == own or link.startswith(own) for own in OWN), f"{name}: {link}")
                # a link into this repository names a file or folder that is in it
                if link.startswith(IN_THIS_REPO):
                    kind, branch, path = link[len(IN_THIS_REPO) :].split("/", 2)
                    self.assertIn(kind, ("blob", "tree"), link)
                    self.assertEqual(branch, "main", link)
                    there = ROOT / path
                    self.assertTrue(there.is_file() if kind == "blob" else there.is_dir(), f"{name}: {link}")

    def test_it_sends_visitors_to_ledger_and_to_the_engine(self):
        links = read("index.html").links
        self.assertIn("https://ledger.gladiatorbench.com/", links)
        self.assertIn("https://github.com/Loothore907/gladiator-core", links)

    def test_neither_page_offers_a_live_race_on_ledger(self):
        # The hosted runner takes no visitor's key (since December 2026): Ledger is a record to read, and the
        # commands for a race on one's own machine are in the READMEs, under their note on provider rules.
        for name in ("index.html", "404.html"):
            text = " ".join((SITE / name).read_text(encoding="utf-8").split())
            for offer in ("paste a key", "race live", "raced live", "Race two models live", "#race-two-models-live"):
                self.assertNotIn(offer, text, name)

    def test_the_pages_call_ledger_a_public_record_and_say_own_key_races_are_paused(self):
        # legal, 2026-12-22: a race cut off partway leaves no record, so Ledger is not "the record of every match"
        for name in ("index.html", "404.html"):
            text = " ".join((SITE / name).read_text(encoding="utf-8").split())
            self.assertIn("Ledger is a public record of matches", text, name)
        for name in ("index.html", "404.html", "llms.txt"):
            text = " ".join((SITE / name).read_text(encoding="utf-8").split())
            for claim in ("record of every match", "keeps every match"):
                self.assertNotIn(claim, text, name)
        self.assertIn("): a public record of matches; pick", (SITE / "llms.txt").read_text(encoding="utf-8"))
        home = " ".join((SITE / "index.html").read_text(encoding="utf-8").split())
        self.assertIn("Ledger keeps its matches in a graph", home)
        # its answer keys are published for the matches Ledger holds, not for every match anyone plays
        self.assertIn("These four hold for every match in Ledger's public record, live races included.", home)
        self.assertNotIn("guarantees hold for every match", home)
        self.assertIn("see the plans</a>. Races on your own provider key are paused for now.</p>", home)

    def test_the_readme_puts_the_note_on_provider_rules_above_the_live_race_commands(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        section = text.split("## A live race, with your own key\n", 1)[1].split("\n## ", 1)[0]
        before = " ".join(section.split("```bash", 1)[0].split())
        self.assertIn("Before you run it: many of these tests have levels with notes hidden", before)
        self.assertIn("your provider can suspend your account.", before)

    def test_the_footer_links_the_terms_the_privacy_policy_and_a_contact_address(self):
        # A payment provider looks for these on the main site before paid plans go live.
        foot = (SITE / "index.html").read_text(encoding="utf-8").split("<footer", 1)[1]
        links = read_footer(foot)
        self.assertIn("https://app.gladiatorbench.com/terms", links)
        self.assertIn("https://app.gladiatorbench.com/privacy", links)
        self.assertIn("mailto:support@gladiatorbench.com", links)

    def test_the_menu_calls_ledger_by_its_name(self):
        # It read "Hackathon entry" until the owner changed it (2026-12-22): once in the bar, once in the Menu.
        page = (SITE / "index.html").read_text(encoding="utf-8")
        bar = page.split('<nav class="nav"')[1].split("</nav>")[0]
        self.assertNotIn("Hackathon", bar)
        links = re.findall(r'<a href="https://ledger\.gladiatorbench\.com/"[^>]*>([^<]*)<', bar)
        self.assertEqual(links, ["Ledger", "Ledger"])

    def test_the_top_bar_stays_in_view_and_nothing_lands_under_it(self):
        # Owner, 2026-12-16 (first on the app's signed-in pages, gladiator-platform PR 329) and again on 2026-12-22:
        # a slim bar fixed at the top. No browser runs here, so this holds the parts it is made of.
        styles = (SITE / "styles.css").read_text(encoding="utf-8")

        def rule(selector):
            return re.search(rf"^{re.escape(selector)} \{{([^}}]*)\}}", styles, re.M).group(1)

        self.assertIn("position: sticky; top: 0;", rule(".nav"))
        self.assertIn("min-height: var(--bar);", rule(".nav .wrap"))
        self.assertIn("scroll-padding-top: calc(var(--bar) + 16px);", rule("html"))
        # sticky holds only inside its parent, so the bar stands straight in the body
        page = (SITE / "index.html").read_text(encoding="utf-8")
        before = page.split("<body>")[1].split('<nav class="nav"')[0]
        for tag in ("header", "div", "main", "section"):
            self.assertNotIn(f"<{tag}", before)
        # the open Menu scrolls by itself in a short window, since the bar it hangs from does not move
        self.assertIn("max-height: calc(100vh - var(--bar));", rule(".menu .list"))
        self.assertIn("overflow-y: auto;", rule(".menu .list"))

    def test_nothing_is_run_and_nothing_is_loaded_from_anywhere_else(self):
        for name in ("index.html", "404.html"):
            page = read(name)
            self.assertNotIn("script", page.tags, name)
            for address in page.loaded:
                if address.startswith("data:"):  # the icon, written into the page itself
                    continue
                self.assertNotIn("//", address, f"{name} loads {address}")
                self.assertTrue((SITE / address).is_file(), f"{name} loads {address}, which is not in website/")

    def test_the_style_sheet_loads_only_files_that_are_here(self):
        sheet = (SITE / "styles.css").read_text(encoding="utf-8")
        loaded = re.findall(r"url\(\s*[\"']?([^\"')]+)", sheet)
        self.assertTrue(loaded)  # the fonts
        for address in loaded:
            self.assertNotIn("//", address, f"styles.css loads {address}")
            self.assertTrue((SITE / address).is_file(), f"styles.css loads {address}, which is not in website/")
        self.assertNotIn("@import", sheet)

    def test_the_not_found_page_names_only_fonts_that_are_here(self):
        # It is shown at any address, however deep, so it names its fonts from the site's root.
        page = (SITE / "404.html").read_text(encoding="utf-8")
        loaded = re.findall(r"url\(\s*[\"']?([^\"')]+)", page)
        self.assertTrue(loaded)
        for address in loaded:
            self.assertTrue(address.startswith("/") and not address.startswith("//"), f"404.html loads {address}")
            self.assertTrue(
                (SITE / address.lstrip("/")).is_file(), f"404.html loads {address}, which is not in website/"
            )

    def test_the_pictures_are_sized_for_the_web(self):
        # Each picture is a compressed copy, never the full-size original: a visitor on a phone downloads them all.
        pictures = sorted((SITE / "img").glob("*"))
        self.assertTrue(pictures)
        for picture in pictures:
            self.assertEqual(picture.suffix, ".jpg", picture.name)
            self.assertLess(picture.stat().st_size, 250_000, picture.name)

    def test_the_home_page_says_what_it_is(self):
        page = read("index.html")
        self.assertIn("title", page.tags)
        self.assertGreater(len(page.meta.get("description", "")), 60)

    def test_the_command_it_prints_is_one_ci_plays_on_every_push(self):
        commands = [c for c in read("index.html").code if c.startswith("uv run gladiator match")]
        self.assertEqual(len(commands), 1)
        played = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn(commands[0], played)

    def test_search_engines_and_link_previews_are_told_what_the_page_is(self):
        page = read("index.html")
        home = "https://gladiatorbench.com/"
        self.assertEqual(page.canonical, home)
        self.assertEqual(page.meta["og:url"], home)
        title = (SITE / "index.html").read_text(encoding="utf-8").split("<title>")[1].split("</title>")[0]
        # the name a search for the site uses: "Gladiator" alone is a film's
        self.assertIn("Gladiator Bench", title)
        self.assertEqual(page.meta["og:title"], title)
        self.assertEqual(page.meta["twitter:title"], title)
        self.assertEqual(page.meta["og:site_name"], "Gladiator Bench")
        # long enough to say what it is, short enough that a search result shows it whole
        self.assertLessEqual(len(page.meta["description"]), 155)
        for name in ("og:description", "twitter:description"):
            self.assertGreater(len(page.meta[name]), 60, name)
        self.assertEqual(page.meta["twitter:card"], "summary_large_image")
        # the picture a shared link shows is one of the site's own, at the size the previews ask for
        for name in ("og:image", "twitter:image"):
            self.assertTrue(page.meta[name].startswith(home + "img/"), name)
            self.assertTrue((SITE / page.meta[name][len(home) :]).is_file(), page.meta[name])
        self.assertEqual((page.meta["og:image:width"], page.meta["og:image:height"]), ("1200", "630"))
        self.assertTrue(page.meta["og:image:alt"])

    def test_the_structured_data_is_well_formed_and_names_only_the_projects_own_addresses(self):
        page = read("index.html")
        self.assertEqual(len(page.data), 1)
        data = json.loads(page.data[0])
        self.assertEqual(data["@context"], "https://schema.org")
        kinds = {thing["@type"] for thing in data["@graph"]}
        self.assertEqual(kinds, {"Organization", "WebSite", "SoftwareSourceCode"})
        addresses = re.findall(r'"(https://[^"]+)"', page.data[0])
        for address in addresses:
            if address.startswith(("https://schema.org", "https://www.apache.org/licenses/")):
                continue
            self.assertTrue(any(address.startswith(own) for own in OWN), address)

    def test_robots_txt_lets_crawlers_in_and_names_the_sitemap(self):
        robots = (SITE / "robots.txt").read_text(encoding="utf-8")
        rules = [line.strip() for line in robots.splitlines() if line.strip() and not line.startswith("#")]
        self.assertIn("User-agent: *", rules)
        self.assertNotIn("Disallow: /", rules)
        self.assertIn("Sitemap: https://gladiatorbench.com/sitemap.xml", rules)

    def test_the_sitemap_lists_every_page_by_its_canonical_address(self):
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        listed = [loc.text for loc in ET.parse(SITE / "sitemap.xml").getroot().findall("s:url/s:loc", ns)]
        # every page but the not-found page, which no one should land on from a search
        pages = sorted(p.name for p in SITE.glob("*.html") if p.name != "404.html")
        self.assertEqual(sorted(listed), sorted(read(name).canonical for name in pages))

    def test_the_not_found_page_is_kept_out_of_search(self):
        self.assertIn("noindex", read("404.html").meta.get("robots", ""))

    def test_llms_txt_links_only_to_the_projects_own_pages_and_files_that_exist(self):
        text = (SITE / "llms.txt").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Gladiator Bench\n"))
        links = re.findall(r"\]\((https://[^)]+)\)", text)
        self.assertTrue(links)
        for link in links:
            self.assertTrue(any(link == own or link.startswith(own) for own in OWN), link)
            if link.startswith(IN_THIS_REPO):
                kind, branch, path = link[len(IN_THIS_REPO) :].split("/", 2)
                self.assertEqual((kind, branch), ("blob", "main"), link)
                self.assertTrue((ROOT / path).is_file(), link)


# Every page a visitor can open on gladiatorbench.com and race.gladiatorbench.com (Ledger's page is checked in
# gladiator-ledger). The rule is design/DESIGN.md, "The name".
PAGES = (SITE / "index.html", SITE / "404.html", ROOT / "engine/pages/front.html", ROOT / "engine/pages/build.html")


class Words(HTMLParser):
    """The words a visitor reads (no style, script or comment), the title, and the wordmark next to the helmet."""

    def __init__(self):
        super().__init__()
        self.text, self.title, self.brands, self._in, self._brand = [], "", [], [], None

    def handle_starttag(self, tag, attrs):
        self._in.append(tag)
        if "brand" in (dict(attrs).get("class") or "").split():
            self._brand = len(self._in)
            self.brands.append("")

    def handle_endtag(self, tag):
        if self._brand == len(self._in):
            self._brand = None
        while self._in and self._in.pop() != tag:
            pass

    def handle_data(self, data):
        if any(t in ("style", "script") for t in self._in):
            return
        if self._in and self._in[-1] == "title":
            self.title += data
            return
        self.text.append(data)
        if self._brand is not None:
            self.brands[-1] += data.strip()


def words(path: Path) -> Words:
    page = Words()
    page.feed(path.read_text(encoding="utf-8"))
    return page


class NameTests(unittest.TestCase):
    def test_every_wordmark_reads_gladiator_bench(self):
        for path in PAGES:
            brands = words(path).brands
            self.assertTrue(brands, path.name)
            self.assertEqual(set(brands), {"Gladiator Bench"}, path.name)

    def test_every_title_names_the_page_then_the_brand(self):
        self.assertTrue(words(SITE / "index.html").title.startswith("Gladiator Bench: "))
        for path in PAGES[1:]:
            title = words(path).title
            self.assertTrue(title.endswith(" · Gladiator Bench"), (path.name, title))

    def test_no_page_calls_the_site_or_ledger_by_another_name(self):
        for path in PAGES:
            text = " ".join(" ".join(words(path).text).split())
            # "Gladiator" alone is a film's name; Ledger is Ledger, not "Gladiator Ledger"
            self.assertNotRegex(text, r"\bGladiator\b(?! Bench)", path.name)
        llms = (SITE / "llms.txt").read_text(encoding="utf-8")
        self.assertNotIn("Gladiator Ledger", llms)


if __name__ == "__main__":
    unittest.main()
