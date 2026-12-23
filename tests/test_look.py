"""The Casa look of the camera page and the login page.

Both pages are neutral cards on a paper background with one blue, the system
font and no yellow, orange or cream. Source checks always run; the computed
checks (token colours in light and dark, contrast, focus ring, no gradient or
animation on the page background) run when Playwright can launch a browser:

    uv run --no-project --with flask --with python-dotenv --with playwright \\
        python -m unittest tests.test_look -v
"""

import colorsys
import os
import re
import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mobile_ui import (  # noqa: E402
    ENV, FEED_SVG, MEASURE, SERVO_JSON, SYSTEM_CHROME, SIMULATE_POLLS,
    _load_app, _QuietHandler, _ThreadedWSGI,
)

try:  # pragma: no cover - depends on the developer machine
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

TEMPLATES = {name: (ROOT / "templates" / f"{name}.html").read_text() for name in ("index", "login")}

TOKENS = {
    "light": {
        "--paper": "#f2f2f7", "--surface": "#ffffff", "--surface-2": "#eef1f5", "--ink": "#111317",
        "--muted": "#55595f", "--line": "#d3d7de", "--accent": "#0a60d0", "--accent-fill": "#0a60d0",
        "--off": "#c2121a", "--off-soft": "#fdecec",
    },
    "dark": {
        "--paper": "#0a0c0f", "--surface": "#16191f", "--surface-2": "#1f242c", "--ink": "#f1f3f6",
        "--muted": "#a9adb3", "--line": "#363d48", "--accent": "#4c9aff", "--accent-fill": "#0a60d0",
        "--off": "#ff8593", "--off-soft": "#321719",
    },
}
# Tokens each page must carry (the login page has no hairlines or overlays).
REQUIRED = {
    "index": ["--paper", "--surface", "--surface-2", "--ink", "--muted", "--accent", "--accent-fill", "--off"],
    "login": ["--paper", "--surface", "--surface-2", "--ink", "--muted", "--line", "--accent",
              "--accent-fill", "--off", "--off-soft"],
}
FONT = '-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif'
OLD_LOOK = ["ffd650", "fcbe28", "fff0b4", "b8900e", "8a6a10", "3a2e0c", "ffd24a", "fff3c4",
            "255, 214, 80", "252, 190, 40", "255, 165, 0", "76, 175, 80", "4caf50", "667eea", "764ba2",
            "nunito", "fonts.googleapis", "linear-gradient", "radial-gradient", "conic-gradient",
            "@keyframes", "animation:", "animation-name"]
# Colour emoji that read yellow or orange, or stand in for an icon we draw ourselves.
YELLOW_EMOJI = ["☀", "🌙", "⏳", "🟡", "🐶", "🏠", "🔄", "🌡", "💧", "⭐", "💡", "🔆", "🟠", "🟨", "📷"]

# The picture the old page (origin/main ecedfc8) actually showed: the <img> filled the
# window with object-fit: contain and the stream is 4:3, so it was the largest 4:3 box
# in the window. The new page must reach this in BOTH dimensions (1px tolerance).
# size -> (old shown width, old shown height)
OLD_PICTURE = {
    (320, 568): (320, 240),
    (390, 844): (390, 292.5),
    (568, 320): (426.7, 320),
    (852, 393): (524, 393),
    (768, 1024): (768, 576),
    (1024, 768): (1024, 768),
    (1440, 900): (1200, 900),
    (1920, 1080): (1440, 1080),
}
# Windows where the overlay layout must not overlap or cut anything off.
OVERLAY_SIZES = ((568, 320), (640, 480), (852, 393), (1024, 768), (1440, 900), (1920, 1080))
# The longest text the server sends for the status pill.
LONGEST_STATUS = "🟡 Stream Stalled — reconnecting…"
SCRIM = (17, 19, 23, 0.72)
BUTTONS = ["Home", "Logout", "Camera settings", "Toggle fullscreen"]

HEX = re.compile(r"(?<![\w&#-])#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})(?![\w-])")
RGB = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)")


def hue_problem(r, g, b):
    """Yellow, gold, amber, orange, peach, cream or brown: say which, else ''."""
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    h *= 360
    if 15 <= h <= 70 and ((s >= 0.2 and v >= 0.25) or (s >= 0.06 and v >= 0.85)):
        return f"hue {h:.0f} sat {s:.2f} val {v:.2f}"
    return ""


def literal_colours(text):
    found = []
    for m in HEX.finditer(text):
        raw = m.group(1)
        if len(raw) in (3, 4):
            raw = "".join(c * 2 for c in raw)
        found.append((m.group(0), tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))))
    for m in RGB.finditer(text):
        found.append((m.group(0), tuple(int(m.group(i)) for i in (1, 2, 3))))
    return found


def block(css, opener):
    """Body of the first `opener { ... }` rule, with nested braces balanced."""
    start = css.index(opener) + len(opener)
    start = css.index("{", start) + 1
    depth, i = 1, start
    while depth:
        depth += {"{": 1, "}": -1}.get(css[i], 0)
        i += 1
    return css[start:i - 1]


def declarations(body):
    return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body))


class SourceLookTest(unittest.TestCase):
    def test_tokens_in_light_and_dark(self):
        for page, html in TEMPLATES.items():
            css = html.split("<style>", 1)[1].split("</style>", 1)[0]
            light = declarations(block(css, ":root"))
            dark = declarations(block(block(css, "@media (prefers-color-scheme: dark)"), ":root"))
            for name in REQUIRED[page]:
                with self.subTest(page=page, token=name):
                    self.assertEqual(light.get(name, "").lower(), TOKENS["light"][name])
                    # A token that does not change in dark (--accent-fill) is only in :root.
                    self.assertEqual((dark.get(name) or light.get(name, "")).lower(), TOKENS["dark"][name])

    def test_system_font_only(self):
        for page, html in TEMPLATES.items():
            with self.subTest(page=page):
                self.assertIn(f"--font: {FONT};", html)
                self.assertNotIn("Nunito", html)
                self.assertNotIn("fonts.googleapis", html)
                self.assertNotIn("@font-face", html)
                # Every font-family reads the token or inherits.
                for family in re.findall(r"font-family:\s*([^;]+);", html):
                    self.assertIn(family.strip(), ("var(--font)", "inherit",
                                                   "ui-monospace, SFMono-Regular, Menlo, monospace"))

    def test_no_yellow_orange_or_cream_in_the_pages_own_colours(self):
        for page, html in TEMPLATES.items():
            for literal, (r, g, b) in literal_colours(html):
                with self.subTest(page=page, colour=literal):
                    self.assertEqual(hue_problem(r, g, b), "")

    def test_old_look_is_gone(self):
        for page, html in TEMPLATES.items():
            lower = html.lower()
            for needle in OLD_LOOK:
                with self.subTest(page=page, needle=needle):
                    self.assertNotIn(needle.lower(), lower)
            for word in ("glow", "orb", "lip"):
                with self.subTest(page=page, word=word):
                    self.assertIsNone(re.search(rf"\b{word}\b", lower))
            for emoji in YELLOW_EMOJI:
                with self.subTest(page=page, emoji=emoji):
                    self.assertNotIn(emoji, html)

    def test_no_lip_shadow_and_no_all_caps_or_wide_tracking(self):
        for page, html in TEMPLATES.items():
            with self.subTest(page=page):
                self.assertIsNone(re.search(r"box-shadow:\s*0\s+\d+px\s+0\s", html), "a solid bottom edge")
                self.assertNotIn("text-transform: uppercase", html)
                self.assertIsNone(re.search(r"letter-spacing:\s*0?\.0[3-9]", html))

    def test_focus_ring_and_reduced_motion_are_declared(self):
        for page, html in TEMPLATES.items():
            with self.subTest(page=page):
                self.assertIn(":focus-visible", html)
                self.assertIn("outline: 2px solid var(--accent)", html)
                self.assertIn("prefers-reduced-motion: reduce", html)
                self.assertIsNone(re.search(r"transition:\s*all\b", html))

    def test_no_gradient_or_animation_on_the_page_background(self):
        for page, html in TEMPLATES.items():
            css = html.split("<style>", 1)[1].split("</style>", 1)[0]
            for rule in re.findall(r"(?:^|\})\s*((?:html|body)[^{]*)\{([^}]*)\}", css):
                with self.subTest(page=page, selector=rule[0].strip()):
                    self.assertNotIn("gradient", rule[1])
                    self.assertNotIn("animation", rule[1])
                    self.assertNotIn("url(", rule[1])


# --------------------------------------------------------------------------
# Computed checks in a browser
# --------------------------------------------------------------------------

def _wrap(app):
    """SSO identity for the camera page only: /login must render signed out."""
    def wrapped(environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path != "/login":
            environ["HTTP_REMOTE_USER"] = "test"
            environ["HTTP_REMOTE_GROUPS"] = "admins"
        if path == "/video_feed":
            start_response("200 OK", [("Content-Type", "image/svg+xml")])
            return [FEED_SVG]
        if path.startswith("/servo/"):
            start_response("200 OK", [("Content-Type", "application/json")])
            return [SERVO_JSON]
        return app(environ, start_response)
    return wrapped


def _rgb(value):
    m = re.match(r"rgba?\((\d+), (\d+), (\d+)(?:, ([\d.]+))?\)", value)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(4) or 1)) if m else None


def _hex(value):
    r, g, b, _ = _rgb(value)
    return f"#{r:02x}{g:02x}{b:02x}"


PAGE_COLOURS = r"""
() => {
  const out = new Set();
  for (const el of document.querySelectorAll('body, body *')) {
    if (el.tagName === 'IMG' || el.tagName === 'SCRIPT' || el.tagName === 'STYLE') continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none') continue;
    out.add(cs.color); out.add(cs.backgroundColor);
    for (const side of ['Top', 'Right', 'Bottom', 'Left'])
      if (parseFloat(cs['border' + side + 'Width']) > 0) out.add(cs['border' + side + 'Color']);
    if (cs.boxShadow !== 'none') (cs.boxShadow.match(/rgba?\([^)]*\)/g) || []).forEach(c => out.add(c));
  }
  out.add(getComputedStyle(document.documentElement).backgroundColor);
  return [...out];
}
"""

# Every visible text element against what is behind it. Over the picture the
# worst case is a white frame, so an overlay's translucent fill is mixed on white.
CONTRAST = r"""
() => {
  const parse = (c) => { const m = c.match(/rgba?\(([\d.]+), ([\d.]+), ([\d.]+)(?:, ([\d.]+))?\)/);
    return m ? [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : +m[4]] : [0, 0, 0, 0]; };
  const over = (top, bottom) => { const a = top[3];
    return [0, 1, 2].map(i => top[i] * a + bottom[i] * (1 - a)).concat([1]); };
  const lum = ([r, g, b]) => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  const backdrop = (el) => {
    const chain = [];
    for (let n = el; n; n = n.parentElement) {
      const bg = parse(getComputedStyle(n).backgroundColor);
      if (bg[3] > 0) chain.push(bg);
      if (n.id === 'video-container') { chain.pop(); chain.push([255, 255, 255, 1]); break; }
      if (bg[3] === 1) break;
    }
    let base = chain.length && chain[chain.length - 1][3] === 1 ? chain.pop() : [255, 255, 255, 1];
    while (chain.length) base = over(chain.pop(), base);
    return base;
  };
  const failures = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    if (!t.textContent.trim()) continue;
    const el = t.parentElement;
    if (seen.has(el) || el.closest('script, style, [disabled]')) continue;
    seen.add(el);
    const cs = getComputedStyle(el), r = el.getBoundingClientRect();
    if (cs.display === 'none' || cs.visibility === 'hidden' || r.width <= 1 || r.height <= 1) continue;
    if (el.closest('[aria-hidden="true"]') && r.width <= 1) continue;
    const fg = over(parse(cs.color), backdrop(el));
    const size = parseFloat(cs.fontSize), bold = parseInt(cs.fontWeight) >= 700;
    const need = (size >= 24 || (size >= 18.66 && bold)) ? 3 : 4.5;
    const got = ratio(fg, backdrop(el));
    if (got < need) failures.push(`${el.id || el.className || el.tagName} "${t.textContent.trim().slice(0, 24)}" ${got.toFixed(2)} < ${need}`);
  }
  return failures;
}
"""


class LookBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require = bool(os.getenv("DOGCAM_REQUIRE_BROWSER"))
        if sync_playwright is None:
            if require:
                raise RuntimeError("DOGCAM_REQUIRE_BROWSER is set but Playwright is not installed")
            raise unittest.SkipTest("Playwright is not installed")
        cls.environ = patch.dict(os.environ, ENV, clear=False)
        cls.environ.start()
        cls.mod = _load_app()
        cls.flags = patch.multiple(cls.mod, servo_available=True)
        cls.flags.start()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        cls.port = sock.getsockname()[1]
        sock.close()
        cls.server = make_server("127.0.0.1", cls.port, _wrap(cls.mod.app),
                                 server_class=_ThreadedWSGI, handler_class=_QuietHandler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.pw = sync_playwright().start()
        try:
            cls.browser = (cls.pw.chromium.launch(executable_path=SYSTEM_CHROME)
                           if os.path.exists(SYSTEM_CHROME) else cls.pw.chromium.launch())
        except Exception as error:  # pragma: no cover - engine not installed
            cls.tearDownClass()
            if require:
                raise RuntimeError(f"DOGCAM_REQUIRE_BROWSER is set but Chromium did not launch: {error}")
            raise unittest.SkipTest("Chromium could not launch")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "browser", None):
            cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.flags.stop()
        cls.mod.cleanup()
        cls.environ.stop()

    def _open(self, path, scheme, width=1280, height=800, touch=False, polls=True):
        context = self.browser.new_context(viewport={"width": width, "height": height},
                                           color_scheme=scheme, has_touch=touch)
        context.route("**/*", lambda route: route.abort()
                      if not route.request.url.startswith(self.base) else route.continue_())
        page = context.new_page()
        page.goto(self.base + path, wait_until="load")
        if polls and path == "/":
            page.evaluate(SIMULATE_POLLS)
        return context, page

    def test_page_and_card_use_the_tokens_in_light_and_dark(self):
        for scheme in ("light", "dark"):
            tokens = TOKENS[scheme]
            for path, card, radius in (("/", "#video-container", "0px"), ("/login", ".login-container", "22px")):
                with self.subTest(scheme=scheme, path=path):
                    # The camera page is measured stacked (390x844), where the title sits on the header bar.
                    context, page = self._open(path, scheme, *((390, 844) if path == "/" else (1280, 800)),
                                               touch=path == "/")
                    try:
                        got = page.evaluate("""(card) => {
                          const cs = (n) => getComputedStyle(n);
                          const c = document.querySelector(card);
                          return {
                            paper: cs(document.body).backgroundColor, paperImage: cs(document.body).backgroundImage,
                            htmlImage: cs(document.documentElement).backgroundImage,
                            animation: [cs(document.body).animationName, cs(document.documentElement).animationName],
                            surface: cs(c).backgroundColor, radius: cs(c).borderTopLeftRadius,
                            ink: cs(document.querySelector('h1')).color,
                            font: cs(document.body).fontFamily, weight: cs(document.querySelector('h1')).fontWeight,
                            tracking: cs(document.querySelector('h1')).letterSpacing,
                            scheme: cs(document.documentElement).colorScheme,
                          };
                        }""", card)
                        self.assertEqual(_hex(got["paper"]), tokens["--paper"])
                        self.assertEqual(_hex(got["surface"]), tokens["--surface"])
                        self.assertEqual(_hex(got["ink"]), tokens["--ink"])
                        self.assertEqual(got["radius"], radius)
                        self.assertEqual(got["paperImage"], "none")
                        self.assertEqual(got["htmlImage"], "none")
                        self.assertEqual(got["animation"], ["none", "none"])
                        self.assertTrue(got["font"].startswith("-apple-system"), got["font"])
                        self.assertEqual(got["weight"], "700")
                        self.assertNotEqual(got["tracking"], "normal")
                        self.assertIn("light dark", got["scheme"])
                    finally:
                        context.close()

    def test_picture_fills_its_box_with_no_radius_border_or_shadow(self):
        for scheme in ("light", "dark"):
            for width, height in ((390, 844), (1440, 900)):
                with self.subTest(scheme=scheme, size=f"{width}x{height}"):
                    context, page = self._open("/", scheme, width, height, touch=width < 500)
                    try:
                        page.wait_for_function("document.getElementById('video-feed').getAttribute('src') !== null")
                        page.wait_for_function("document.getElementById('video-feed').complete")
                        m = page.evaluate("""() => {
                          const c = document.getElementById('video-container'), f = document.getElementById('video-feed');
                          const cr = c.getBoundingClientRect(), fr = f.getBoundingClientRect(), cs = getComputedStyle(c);
                          return {card: [cr.left, cr.top, cr.right, cr.bottom], feed: [fr.left, fr.top, fr.right, fr.bottom],
                                  overflow: cs.overflow, radius: cs.borderTopLeftRadius, bg: cs.backgroundColor,
                                  shadow: cs.boxShadow, border: cs.borderTopWidth,
                                  fits: document.documentElement.scrollWidth <= innerWidth};
                        }""")
                        for a, b in zip(m["card"], m["feed"]):
                            self.assertAlmostEqual(a, b, delta=1, msg=m)
                        self.assertEqual(m["overflow"], "hidden")
                        self.assertEqual((m["radius"], m["border"], m["shadow"]), ("0px", "0px", "none"))
                        self.assertEqual(_hex(m["bg"]), TOKENS[scheme]["--surface"])
                        self.assertTrue(m["fits"])
                    finally:
                        context.close()

    def _open_title(self, scheme, width, height, title):
        context = self.browser.new_context(viewport={"width": width, "height": height},
                                           color_scheme=scheme, has_touch=width < 900 and height < 900)
        context.route("**/*", lambda route: route.abort()
                      if not route.request.url.startswith(self.base) else route.continue_())
        if not title:
            context.add_init_script("localStorage.setItem('dogcam.showTitle', '0')")
        page = context.new_page()
        page.goto(self.base + "/", wait_until="load")
        page.evaluate(SIMULATE_POLLS)
        return context, page

    def test_picture_is_not_smaller_than_the_old_page_allows(self):
        for (width, height), (old_w, old_h) in OLD_PICTURE.items():
            for title in (True, False):
                with self.subTest(size=f"{width}x{height}", title=title):
                    context, page = self._open_title("light", width, height, title)
                    try:
                        m = page.evaluate("""() => { const b = (id) => { const r = document.getElementById(id).getBoundingClientRect();
                              return {x: r.left, y: r.top, w: r.width, h: r.height, right: r.right, bottom: r.bottom}; };
                            return {feed: b('video-feed'), card: b('video-container'),
                                    scrollH: document.documentElement.scrollHeight, scrollW: document.documentElement.scrollWidth}; }""")
                        feed, card = m["feed"], m["card"]
                        shown = f"picture {feed['w']:.1f}x{feed['h']:.1f} vs old {old_w}x{old_h}"
                        # No share factor: at least the old size in both dimensions.
                        self.assertGreaterEqual(feed["w"], old_w - 1, shown)
                        self.assertGreaterEqual(feed["h"], old_h - 1, shown)
                        self.assertAlmostEqual(feed["w"] / feed["h"], 4 / 3, delta=0.02, msg=shown)
                        for a, b in ((feed["x"], card["x"]), (feed["w"], card["w"]), (feed["h"], card["h"])):
                            self.assertAlmostEqual(a, b, delta=1)
                        self.assertLessEqual(m["scrollW"], width, "sideways scroll")
                        if width > height:
                            # Overlay: the largest 4:3 box, centred both ways, no bar and no padding.
                            self.assertLessEqual(m["scrollH"], height, "page scrolls")
                            self.assertAlmostEqual(feed["x"], (width - feed["w"]) / 2, delta=1)
                            self.assertAlmostEqual(feed["y"], (height - feed["h"]) / 2, delta=1)
                            self.assertTrue(abs(feed["w"] - width) <= 1 or abs(feed["h"] - height) <= 1, shown)
                        else:
                            # Stacked: edge to edge under the header bar (none with the title off).
                            self.assertAlmostEqual(feed["x"], 0, delta=1)
                            self.assertAlmostEqual(feed["w"], width, delta=1)
                            if not title:
                                self.assertAlmostEqual(feed["y"], 0, delta=1)
                            if (width, height) in ((390, 844), (768, 1024)):
                                self.assertLessEqual(m["scrollH"], height, "page scrolls")
                    finally:
                        context.close()

    def test_fullscreen_picture_is_the_old_size(self):
        # body.mobile-fullscreen is untouched: the picture fills the window and shows the same
        # largest 4:3 box as the old page.
        for (width, height), (old_w, old_h) in OLD_PICTURE.items():
            with self.subTest(size=f"{width}x{height}"):
                context, page = self._open_title("light", width, height, True)
                try:
                    page.evaluate("enterMobileFullscreen()")
                    m = page.evaluate("""() => { const r = document.getElementById('video-feed').getBoundingClientRect();
                        return {w: r.width, h: r.height, fit: getComputedStyle(document.getElementById('video-feed')).objectFit}; }""")
                    self.assertEqual(m["fit"], "contain")
                    self.assertEqual((round(m["w"]), round(m["h"])), (width, height))
                    scale = min(m["w"] / 4, m["h"] / 3)
                    self.assertAlmostEqual(scale * 4, old_w, delta=1)
                    self.assertAlmostEqual(scale * 3, old_h, delta=1)
                finally:
                    context.close()

    def test_fullscreen_keeps_the_title_clear_of_the_other_pieces(self):
        # The old page showed the title in fullscreen (not in the phone's own fullscreen, and not when it is
        # switched off). It must still be there, inside the window, and touch neither the status, a button nor
        # the temperature.
        sizes = list(OLD_PICTURE) + [(640, 360), (900, 450), (900, 600), (1100, 700), (1280, 480)]
        read = """() => { const b = (n) => { if (!n || !n.getClientRects().length) return null; const r = n.getBoundingClientRect();
                const cs = getComputedStyle(n); if (cs.visibility === 'hidden' || !r.width) return null;
                return {x: r.left, y: r.top, right: r.right, bottom: r.bottom, w: r.width, bg: cs.backgroundColor, color: cs.color}; };
            const h1 = document.getElementById('stream-title');
            const mid = h1.getBoundingClientRect();
            const under = document.elementFromPoint(mid.left + mid.width / 2, mid.top + mid.height / 2);
            return {fs: !!document.fullscreenElement, cut: h1.scrollWidth > h1.clientWidth, dragsThrough: !under || !h1.contains(under),
                    title: b(h1), others: [...document.querySelectorAll('#stream-status, #temp, #top-actions > *')].map(b).filter(Boolean)}; }"""
        for width, height in sizes:
            for how, title in (("button", True), ("button", False), ("phone", True)):
                with self.subTest(size=f"{width}x{height}", how=how, title=title):
                    context, page = self._open_title("light", width, height, title)
                    try:
                        if how == "button":
                            page.click("#fullscreen-btn")
                            page.wait_for_function("document.body.classList.contains('is-fullscreen')")
                        else:
                            page.evaluate("enterMobileFullscreen()")
                        m = page.evaluate(read)
                        self.assertEqual(m["fs"], how == "button", "which fullscreen this is")
                        if how == "phone" or not title:
                            self.assertIsNone(m["title"], "the title is not shown here")
                            continue
                        t = m["title"]
                        self.assertIsNotNone(t, "the title is missing in fullscreen")
                        self.assertFalse(m["cut"], "a normal title shows in full")
                        self.assertTrue(m["dragsThrough"], "a drag on the title still moves the camera")
                        self.assertTrue(0 <= t["x"] and t["right"] <= width and 0 <= t["y"] and t["bottom"] <= height, t)
                        self.assertAlmostEqual((t["x"] + t["right"]) / 2, width / 2, delta=1)
                        self.assertEqual((_rgb(t["bg"]), _hex(t["color"])), (SCRIM, "#ffffff"))
                        self.assertGreaterEqual(len(m["others"]), 5)
                        for o in m["others"]:
                            self.assertTrue(o["right"] <= t["x"] or o["x"] >= t["right"] or o["bottom"] <= t["y"] or o["y"] >= t["bottom"],
                                            f"the title {t} runs into {o}")
                    finally:
                        context.close()

    def test_four_buttons_are_real_buttons_in_the_same_order_with_title_on_and_off(self):
        for scheme in ("light", "dark"):
            for (width, height) in OLD_PICTURE:
                overlay = width > height
                for title in (True, False):
                    with self.subTest(scheme=scheme, size=f"{width}x{height}", title=title):
                        context, page = self._open_title(scheme, width, height, title)
                        try:
                            m = page.evaluate("""() => {
                              const label = (n) => (n.getAttribute('aria-label') || n.textContent).trim();
                              const all = [...document.querySelectorAll('#top-actions > a, #top-actions > button')];
                              const card = document.getElementById('video-container').getBoundingClientRect();
                              const items = all.map(n => { const r = n.getBoundingClientRect(), cs = getComputedStyle(n);
                                const mid = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                                return {name: label(n), x: r.left, y: r.top, w: r.width, h: r.height, right: r.right, bottom: r.bottom,
                                        opacity: cs.opacity, visibility: cs.visibility, display: cs.display, color: cs.color,
                                        onTop: !!mid && (mid === n || n.contains(mid)),
                                        bg: cs.backgroundColor, border: cs.borderTopColor, borderW: cs.borderTopWidth, radius: cs.borderTopLeftRadius}; });
                              const h1 = document.getElementById('stream-title');
                              const t = h1.getBoundingClientRect(), tcs = getComputedStyle(h1);
                              return {items, card: {x: card.left, y: card.top, right: card.right, top: card.top, bottom: card.bottom},
                                      title: tcs.display === 'none' || !h1.getClientRects().length ? null
                                             : {x: t.left, right: t.right, bottom: t.bottom, bg: tcs.backgroundColor, color: tcs.color},
                                      ids: ['settings-btn', 'fullscreen-btn'].map(id => document.querySelectorAll('#' + id).length),
                                      count: document.querySelectorAll('#top-actions').length,
                                      paper: getComputedStyle(document.body).backgroundColor};
                            }""")
                            self.assertEqual([i["name"] for i in m["items"]], BUTTONS)
                            self.assertEqual((m["ids"], m["count"]), ([1, 1], 1), "one set of buttons in the DOM")
                            for i in m["items"]:
                                self.assertGreaterEqual(i["w"], 43.5, i)
                                self.assertGreaterEqual(i["h"], 43.5, i)
                                self.assertEqual((i["opacity"], i["visibility"]), ("1", "visible"), i)
                                self.assertTrue(i["onTop"], f"{i['name']} is covered by something else")
                                self.assertTrue(0 <= i["x"] and i["right"] <= width and 0 <= i["y"] and i["bottom"] <= height, i)
                                self.assertEqual(i["radius"], "12px")
                            # One row, left to right in DOM order, not touching each other.
                            for a, b in zip(m["items"], m["items"][1:]):
                                self.assertLessEqual(a["right"], b["x"] + 0.5)
                                self.assertAlmostEqual(a["y"] + a["h"] / 2, b["y"] + b["h"] / 2, delta=2)
                            tokens = TOKENS[scheme]
                            card = m["card"]
                            if overlay:
                                for i in m["items"]:
                                    # Inside the picture's top right corner, dark translucent, white, no border.
                                    self.assertTrue(card["x"] <= i["x"] and i["right"] <= card["right"]
                                                    and card["top"] <= i["y"] and i["bottom"] <= card["bottom"],
                                                    f"{i['name']} is not inside the picture")
                                    self.assertLess(i["y"] - card["top"], 24, i)
                                    self.assertEqual(_rgb(i["bg"]), SCRIM, i)
                                    self.assertEqual(_hex(i["color"]), "#ffffff")
                                    self.assertEqual(_rgb(i["border"])[3], 0, i)
                                self.assertLess(card["right"] - m["items"][-1]["right"], 24)
                                if m["title"]:
                                    self.assertLessEqual(m["title"]["right"], m["items"][0]["x"] + 0.5, "title runs under the buttons")
                                    self.assertEqual(_rgb(m["title"]["bg"]), SCRIM)
                                    self.assertEqual(_hex(m["title"]["color"]), "#ffffff")
                                self.assertEqual(_hex(m["paper"]), tokens["--paper"])
                            else:
                                for i in m["items"]:
                                    self.assertGreaterEqual(i["y"], card["bottom"], f"{i['name']} is not under the picture")
                                    # --surface with a 1px --line border, so they read as buttons on --paper.
                                    self.assertEqual(_hex(i["bg"]), tokens["--surface"])
                                    self.assertEqual((i["borderW"], _hex(i["border"])), ("1px", tokens["--line"]))
                                if m["title"]:
                                    self.assertLessEqual(m["title"]["bottom"], card["top"] + 0.5, "title is above the picture")
                                    self.assertEqual(_hex(m["title"]["color"]), tokens["--ink"])
                                self.assertEqual(_hex(m["paper"]), tokens["--paper"])
                            # Same keyboard order whatever the layout and the title.
                            order = []
                            for _ in range(4):
                                page.keyboard.press("Tab")
                                order.append(page.evaluate("(() => { const n = document.activeElement;"
                                                           " return (n.getAttribute('aria-label') || n.textContent).trim(); })()"))
                            self.assertEqual(order, BUTTONS)
                        finally:
                            context.close()

    def _overlay_problems(self, width, height, title, camera):
        """Overlap, cut-off and drag checks of one window; a list of problem strings."""
        context, page = self._open_title("light", width, height, title)
        try:
            page.evaluate(SIMULATE_POLLS.replace("⚪ Stream Cooling Down", LONGEST_STATUS))
            m = page.evaluate(MEASURE)
            problems = [f"overlap: {o}" for o in m["overlaps"]]
            card = m["card"]
            inside = lambda b: card["x"] - 0.5 <= b["x"] and b["right"] <= card["right"] + 0.5 \
                and card["y"] - 0.5 <= b["y"] and b["bottom"] <= card["bottom"] + 0.5
            pieces = {"status": m["status"], "temp": m["temp"], **{a["name"]: a for a in m["actions"]}}
            if m["h1"]:
                pieces["title"] = m["h1"]
            if m["panel"]:
                pieces["message"] = m["panel"]
            problems += [f"{k} is outside the picture" for k, b in pieces.items() if not inside(b)]
            problems += [f"{k} is outside the window" for k, b in pieces.items()
                         if b["x"] < 0 or b["right"] > width or b["y"] < 0 or b["bottom"] > height]
            if m["clipped"] > 1:
                problems.append(f"the picture box cuts off {m['clipped']}px of its content")
            if m["h1"] and (m["h1Overflow"] > 1 or m["h1"]["lines"] != 1):
                problems.append("title is cut off or wraps")
            if m["temp"]["lines"] != 1:
                problems.append("temperature wraps")
            # Corners: title top left with the status under it (status alone when the title is off),
            # buttons top right, temperature bottom centre.
            status = m["status"]
            if m["h1"]:
                problems += [] if status["y"] >= m["h1"]["bottom"] - 0.5 else ["status is not under the title"]
                problems += [] if abs(status["x"] - m["h1"]["x"]) < 1 else ["status is not aligned with the title"]
            temp = m["temp"]
            problems += [] if abs((temp["x"] + temp["right"]) / 2 - (card["x"] + card["right"]) / 2) < 2 else ["temperature is not centred"]
            problems += [] if card["bottom"] - temp["bottom"] < 40 else ["temperature is not at the bottom"]
            # A drag on the free picture area must reach the picture: no piece's container may cover
            # the middle of the picture or the empty top and bottom edge strips.
            hits = page.evaluate("""() => { const c = document.getElementById('video-container').getBoundingClientRect();
                const at = (fx, fy) => { const n = document.elementFromPoint(c.left + c.width * fx, c.top + c.height * fy);
                    return n ? (n.closest('#video-container') ? 'picture' : (n.id || n.tagName)) : 'none'; };
                return [at(0.5, 0.5), at(0.5, 0.06), at(0.3, 0.93), at(0.7, 0.93), at(0.95, 0.5), at(0.05, 0.5)]; }""")
            for point, hit in zip(("centre", "top middle", "bottom left", "bottom right", "right middle", "left middle"), hits):
                if hit != "picture":
                    problems.append(f"{point} of the picture is covered by {hit}")
            return problems
        finally:
            context.close()

    def test_nothing_overlaps_or_is_cut_off_on_the_picture(self):
        for camera in (True, False):
            with patch.multiple(self.mod, camera_available=camera):
                for width, height in OVERLAY_SIZES:
                    for title in (True, False):
                        with self.subTest(camera=camera, size=f"{width}x{height}", title=title):
                            self.assertEqual(self._overlay_problems(width, height, title, camera), [])

    def test_a_drag_on_the_free_picture_area_still_moves_the_camera(self):
        # The pan/tilt handler lives on the picture: pressing a free spot must start a hold.
        for width, height in ((852, 393), (1440, 900)):
            with self.subTest(size=f"{width}x{height}"):
                context, page = self._open_title("light", width, height, True)
                try:
                    page.evaluate("""() => { window.__moves = []; const real = window.fetch;
                        window.fetch = (url, opts) => { window.__moves.push(String(url)); return real(url, opts); }; }""")
                    box = page.locator("#video-container").bounding_box()
                    page.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.12)
                    page.mouse.down()
                    page.wait_for_timeout(250)
                    page.mouse.up()
                    self.assertTrue(any("/servo/move" in u for u in page.evaluate("window.__moves")),
                                    "a press on the free picture area did not move the camera")
                finally:
                    context.close()

    def test_dialog_title_has_no_stray_icon(self):
        self.assertNotIn("⚙ Camera Controls", TEMPLATES["index"])
        context, page = self._open("/", "light")
        try:
            page.click("#settings-btn")
            page.wait_for_selector("#servo-controls-modal.active")
            self.assertEqual(page.evaluate("document.getElementById('servo-controls-title').textContent.trim()"),
                             "Camera Controls")
        finally:
            context.close()

    def test_focus_ring_buttons_and_chosen_piece(self):
        for scheme in ("light", "dark"):
            with self.subTest(scheme=scheme):
                context, page = self._open("/", scheme)
                try:
                    accent = TOKENS[scheme]["--accent"]
                    page.keyboard.press("Tab")
                    ring = page.evaluate("""() => { const s = getComputedStyle(document.activeElement);
                        return [s.outlineStyle, s.outlineWidth, s.outlineColor, s.outlineOffset]; }""")
                    self.assertEqual((ring[0], ring[1], ring[3]), ("solid", "2px", "2px"))
                    # On the picture (overlay layout) the ring is white, as in fullscreen.
                    self.assertEqual(_hex(ring[2]), "#ffffff")
                    # Under the picture (stacked) it is the accent.
                    stacked_ctx, stacked = self._open("/", scheme, 390, 844, touch=True)
                    try:
                        stacked.keyboard.press("Tab")
                        stacked_ring = stacked.evaluate("""() => { const s = getComputedStyle(document.activeElement);
                            return [s.outlineStyle, s.outlineWidth, s.outlineColor, s.outlineOffset]; }""")
                        self.assertEqual((stacked_ring[0], stacked_ring[1], stacked_ring[3]), ("solid", "2px", "2px"))
                        self.assertEqual(_hex(stacked_ring[2]), accent)
                    finally:
                        stacked_ctx.close()
                    page.click("#settings-btn")
                    page.wait_for_selector("#servo-controls-modal.active")
                    m = page.evaluate("""() => {
                      const s = (sel) => getComputedStyle(document.querySelector(sel));
                      const pressed = [...document.querySelectorAll('#panel-daynight .daynight-btn')]
                          .map(b => b.getAttribute('aria-pressed'));
                      return {track: s('.daynight-buttons').backgroundColor, trackRadius: s('.daynight-buttons').borderTopLeftRadius,
                              piece: s('.daynight-btn.active').backgroundColor, pieceRadius: s('.daynight-btn.active').borderTopLeftRadius,
                              pieceWeight: s('.daynight-btn.active').fontWeight, other: s('#dn-day').fontWeight,
                              dialog: s('#servo-controls').backgroundColor, dialogRadius: s('#servo-controls').borderTopLeftRadius,
                              resetBg: s('#btn-reset').backgroundColor, resetRadius: s('#btn-reset').borderTopLeftRadius,
                              resetHeight: parseFloat(s('#btn-reset').minHeight),
                              switchOn: s('#toggle-title').backgroundColor, pressed};
                    }""")
                    tokens = TOKENS[scheme]
                    self.assertEqual(_hex(m["track"]), tokens["--surface-2"])
                    self.assertEqual((m["trackRadius"], m["pieceRadius"], m["dialogRadius"], m["resetRadius"]),
                                     ("12px", "9px", "22px", "12px"))
                    self.assertEqual(_hex(m["piece"]), tokens["--line"] if scheme == "dark" else tokens["--surface"])
                    self.assertEqual((m["pieceWeight"], m["other"]), ("600", "400"))
                    self.assertEqual(_hex(m["dialog"]), tokens["--surface"])
                    self.assertEqual(_hex(m["resetBg"]), tokens["--surface-2"])
                    self.assertGreaterEqual(m["resetHeight"], 44)
                    self.assertEqual(_hex(m["switchOn"]), tokens["--accent-fill"])
                    self.assertEqual(sorted(m["pressed"]), ["false", "false", "true"])
                finally:
                    context.close()

    def test_status_dot_is_green_for_live_with_a_word(self):
        context, page = self._open("/", "light", polls=False)
        try:
            page.evaluate(SIMULATE_POLLS.replace("Stream Cooling Down", "Stream Active"))
            m = page.evaluate("""() => { const s = document.getElementById('stream-status');
                const dot = getComputedStyle(s, '::before');
                return {state: s.dataset.state, dot: dot.backgroundColor, text: s.innerText.trim()}; }""")
            self.assertEqual(m["state"], "live")
            self.assertEqual(_hex(m["dot"]), "#5fd07f")
            self.assertIn("Active", m["text"])
            page.evaluate(SIMULATE_POLLS.replace("Stream Cooling Down", "Stream Idle"))
            self.assertEqual(page.evaluate("document.getElementById('stream-status').dataset.state"), "idle")
            page.evaluate(SIMULATE_POLLS.replace("⚪ Stream Cooling Down", "⚠️ Camera Not Connected"))
            self.assertEqual(page.evaluate("document.getElementById('stream-status').dataset.state"), "off")
        finally:
            context.close()

    def test_no_yellow_orange_or_cream_in_the_running_page(self):
        for scheme in ("light", "dark"):
            for path in ("/", "/login"):
                with self.subTest(scheme=scheme, path=path):
                    context, page = self._open(path, scheme, 390, 844, touch=True)
                    try:
                        if path == "/":
                            page.tap("#settings-btn")
                            page.wait_for_selector("#servo-controls-modal.active")
                        for value in page.evaluate(PAGE_COLOURS):
                            r, g, b, a = _rgb(value)
                            if a == 0:
                                continue
                            self.assertEqual(hue_problem(r, g, b), "", value)
                    finally:
                        context.close()

    def test_text_pairs_meet_contrast_in_light_and_dark(self):
        for scheme in ("light", "dark"):
            for path in ("/", "/login"):
                for width, height in ((390, 844), (1440, 900)):
                    with self.subTest(scheme=scheme, path=path, size=f"{width}x{height}"):
                        context, page = self._open(path, scheme, width, height, touch=width < 500)
                        try:
                            self.assertEqual(page.evaluate(CONTRAST), [])
                            if path == "/":
                                page.click("#settings-btn")
                                page.wait_for_selector("#servo-controls-modal.active")
                                self.assertEqual(page.evaluate(CONTRAST), [])
                        finally:
                            context.close()

    def test_no_sideways_scroll_from_320_up_even_without_a_camera(self):
        widths = ((320, 568), (390, 844), (768, 1024), (1024, 768), (1440, 900))
        for camera in (True, False):
            with patch.multiple(self.mod, camera_available=camera):
                for path in ("/", "/login"):
                    for width, height in widths:
                        for scheme in ("light", "dark"):
                            with self.subTest(camera=camera, path=path, size=f"{width}x{height}", scheme=scheme):
                                context, page = self._open(path, scheme, width, height, touch=width < 500)
                                try:
                                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                                    if path == "/":
                                        # Nothing of the picture card is clipped when the camera is missing.
                                        clipped = page.evaluate("""() => { const c = document.getElementById('video-container');
                                            return c.scrollHeight - c.clientHeight; }""")
                                        self.assertLessEqual(clipped, 1)
                                        page.click("#settings-btn")
                                        page.wait_for_selector("#servo-controls-modal.active")
                                        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                                finally:
                                    context.close()

    def test_the_whole_remember_row_is_one_44px_target(self):
        for width, height, touch in ((390, 844, True), (1280, 800, False)):
            with self.subTest(size=f"{width}x{height}"):
                context, page = self._open("/login", "light", width, height, touch=touch)
                try:
                    m = page.evaluate("""() => { const row = document.querySelector('.remember-me').getBoundingClientRect();
                        const label = document.querySelector('.remember-me label').getBoundingClientRect();
                        const box = document.getElementById('remember').getBoundingClientRect();
                        return {rowH: row.height, labelH: label.height, rowL: row.left, rowR: row.right,
                                labelL: label.left, labelR: label.right, box: [box.left, box.top, box.right, box.bottom]}; }""")
                    self.assertGreaterEqual(m["rowH"], 44)
                    self.assertGreaterEqual(m["labelH"], 44)
                    # The label covers the row from the checkbox's column to the right edge.
                    self.assertLessEqual(m["labelL"], m["box"][0] + 0.5)
                    self.assertAlmostEqual(m["labelR"], m["rowR"], delta=1)
                    start = page.is_checked("#remember")
                    # A press on the label text, and on the empty part of the row to its right and
                    # above the checkbox, toggles the box; so does the box itself.
                    for x, y in ((m["labelR"] - 8, m["box"][1] - 8), (m["labelR"] - 8, (m["box"][1] + m["box"][3]) / 2),
                                 ((m["box"][0] + m["box"][2]) / 2, (m["box"][1] + m["box"][3]) / 2)):
                        before = page.is_checked("#remember")
                        page.mouse.click(x, y)
                        self.assertNotEqual(page.is_checked("#remember"), before, f"click at {x:.0f},{y:.0f}")
                    self.assertNotEqual(page.is_checked("#remember"), start)
                finally:
                    context.close()

    def test_login_form_keeps_its_fields_and_a_wrong_login_shows_a_red_message(self):
        context, page = self._open("/login", "light")
        try:
            names = page.evaluate("""() => [...document.querySelectorAll('form input, form button')]
                .map(n => [n.tagName, n.type, n.id, n.name, n.required, n.autocomplete])""")
            self.assertEqual(names, [["INPUT", "text", "username", "username", True, "username"],
                                     ["INPUT", "password", "password", "password", True, "current-password"],
                                     ["INPUT", "checkbox", "remember", "remember", False, ""],
                                     ["BUTTON", "submit", "", "", None, None]])
            self.assertEqual(page.evaluate("document.querySelector('form').getAttribute('action')"), "/login")
            button = page.evaluate("""() => { const s = getComputedStyle(document.querySelector('.login-button'));
                return [s.backgroundColor, s.color, s.borderTopLeftRadius, parseFloat(s.minHeight), s.fontWeight]; }""")
            self.assertEqual((_hex(button[0]), _hex(button[1]), button[2], button[4]),
                             ("#0a60d0", "#ffffff", "12px", "600"))
            self.assertGreaterEqual(button[3], 44)
            field = page.evaluate("""() => { const s = getComputedStyle(document.getElementById('password'));
                return [s.borderTopLeftRadius, parseFloat(s.minHeight), parseFloat(s.fontSize), s.borderTopWidth]; }""")
            self.assertEqual((field[0], field[2], field[3]), ("12px", 16.0, "1px"))
            self.assertGreaterEqual(field[1], 44)
            page.fill("#username", "nobody")
            page.fill("#password", "wrong")
            page.click(".login-button")
            page.wait_for_selector(".error-message")
            error = page.evaluate("""() => { const e = document.querySelector('.error-message'), s = getComputedStyle(e);
                return [e.innerText.trim(), s.color, s.backgroundColor, e.getAttribute('role')]; }""")
            self.assertIn("Invalid username or password", error[0])
            self.assertEqual((_hex(error[1]), _hex(error[2]), error[3]), ("#c2121a", "#fdecec", "alert"))
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main()
