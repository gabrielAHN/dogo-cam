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
    ENV, FEED_SVG, SERVO_JSON, SYSTEM_CHROME, SIMULATE_POLLS,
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
YELLOW_EMOJI = ["☀", "🌙", "⏳", "🟡", "🐶", "🏠", "🔄", "🌡", "💧", "⭐", "💡", "🔆", "🟠", "🟨"]

# The old page's picture box (#video-feed, measured on origin/main ecedfc8 at
# these window sizes): the picture filled the whole window, so w x h = window.
# size -> (old w, old h, least share of old h, least share of old w, bar max, pad max, wide layout)
OLD_PICTURE = {
    (1440, 900): (1440, 900, 0.88, None, 60, 16, True),
    (1024, 768): (1024, 768, 0.88, None, 60, 16, True),
    (852, 393): (852, 393, 0.82, None, 48, 8, True),
    (390, 844): (390, 844, None, 0.95, None, 8, False),
}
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
            for path, card in (("/", "#video-container"), ("/login", ".login-container")):
                with self.subTest(scheme=scheme, path=path):
                    context, page = self._open(path, scheme)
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
                        self.assertEqual(got["radius"], "22px")
                        self.assertEqual(got["paperImage"], "none")
                        self.assertEqual(got["htmlImage"], "none")
                        self.assertEqual(got["animation"], ["none", "none"])
                        self.assertTrue(got["font"].startswith("-apple-system"), got["font"])
                        self.assertEqual(got["weight"], "700")
                        self.assertNotEqual(got["tracking"], "normal")
                        self.assertIn("light dark", got["scheme"])
                    finally:
                        context.close()

    def test_picture_fills_a_rounded_white_card(self):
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
                        self.assertEqual(m["radius"], "22px")
                        self.assertEqual(m["border"], "0px")
                        self.assertEqual(_hex(m["bg"]), TOKENS[scheme]["--surface"])
                        if scheme == "dark":
                            self.assertEqual(m["shadow"], "none")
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
        for (width, height), (old_w, old_h, min_h, min_w, bar_max, pad_max, wide) in OLD_PICTURE.items():
            for title in (True, False):
                with self.subTest(size=f"{width}x{height}", title=title):
                    context, page = self._open_title("light", width, height, title)
                    try:
                        m = page.evaluate("""() => { const b = (id) => { const n = document.getElementById(id), r = n.getBoundingClientRect();
                              return {x: r.left, y: r.top, w: r.width, h: r.height, right: r.right, bottom: r.bottom,
                                      shown: getComputedStyle(n).display !== 'none' && r.height > 0}; };
                            return {feed: b('video-feed'), card: b('video-container'), bar: b('app-bar'),
                                    scrollH: document.documentElement.scrollHeight, scrollW: document.documentElement.scrollWidth}; }""")
                        feed, card, bar = m["feed"], m["card"], m["bar"]
                        # The picture fills its card, and the page does not scroll.
                        for a, b in ((feed["x"], card["x"]), (feed["w"], card["w"]), (feed["h"], card["h"])):
                            self.assertAlmostEqual(a, b, delta=1)
                        self.assertLessEqual(m["scrollH"], height, m)
                        self.assertLessEqual(m["scrollW"], width, m)
                        if min_h:
                            self.assertGreaterEqual(feed["h"], min_h * old_h, f"picture {feed['w']:.0f}x{feed['h']:.0f} vs old {old_w}x{old_h}")
                        if min_w:
                            self.assertGreaterEqual(feed["w"], min_w * old_w, f"picture {feed['w']:.0f}x{feed['h']:.0f} vs old {old_w}x{old_h}")
                        # Never wider than the old picture either, and still 4:3.
                        self.assertLessEqual(feed["w"], old_w + 1)
                        self.assertAlmostEqual(feed["w"] / feed["h"], 4 / 3, delta=0.02 if wide else 0.6)
                        if wide:
                            # The header bar stays (it carries the buttons), with or without the title.
                            self.assertTrue(bar["shown"], bar)
                            self.assertLessEqual(bar["h"], bar_max, bar)
                            self.assertLessEqual(card["y"] - bar["bottom"], pad_max + 0.5, "gap above the card")
                            self.assertLessEqual(height - card["bottom"], pad_max + 0.5, "gap below the card")
                            self.assertLessEqual(card["x"], pad_max + (width - card["w"]) / 2 + 0.5)
                        else:
                            self.assertLessEqual(card["x"], pad_max + 0.5, "side padding")
                            self.assertLessEqual(width - card["right"], pad_max + 0.5, "side padding")
                            if title:
                                self.assertTrue(bar["shown"], bar)
                                self.assertLessEqual(card["y"] - bar["bottom"], pad_max + 0.5)
                            else:
                                # No header at all: the picture moves up to the page padding.
                                self.assertFalse(bar["shown"], bar)
                                self.assertLessEqual(card["y"], pad_max + 0.5)
                    finally:
                        context.close()

    def test_four_buttons_are_real_buttons_in_the_same_order_with_title_on_and_off(self):
        for scheme in ("light", "dark"):
            for (width, height), spec in OLD_PICTURE.items():
                wide = spec[6]
                for title in (True, False):
                    with self.subTest(scheme=scheme, size=f"{width}x{height}", title=title):
                        context, page = self._open_title(scheme, width, height, title)
                        try:
                            m = page.evaluate("""() => {
                              const label = (n) => (n.getAttribute('aria-label') || n.textContent).trim();
                              const all = [...document.querySelectorAll('#top-actions > a, #top-actions > button')];
                              const bar = document.getElementById('app-bar').getBoundingClientRect();
                              const card = document.getElementById('video-container').getBoundingClientRect();
                              const items = all.map(n => { const r = n.getBoundingClientRect(), cs = getComputedStyle(n);
                                const mid = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                                return {name: label(n), x: r.left, y: r.top, w: r.width, h: r.height, right: r.right, bottom: r.bottom,
                                        opacity: cs.opacity, visibility: cs.visibility, display: cs.display,
                                        onTop: !!mid && (mid === n || n.contains(mid)),
                                        bg: cs.backgroundColor, border: cs.borderTopColor, borderW: cs.borderTopWidth, radius: cs.borderTopLeftRadius}; });
                              const h1 = document.getElementById('stream-title');
                              const t = h1.getBoundingClientRect(), tcs = getComputedStyle(h1);
                              return {items, bar: {top: bar.top, bottom: bar.bottom, h: bar.height}, card: {top: card.top, bottom: card.bottom},
                                      title: tcs.display === 'none' ? null : {right: t.left + t.width - parseFloat(tcs.paddingRight), h: t.height},
                                      ids: ['settings-btn', 'fullscreen-btn'].map(id => document.querySelectorAll('#' + id).length),
                                      count: document.querySelectorAll('#top-actions').length,
                                      barBg: getComputedStyle(document.getElementById('app-bar')).backgroundColor,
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
                            if wide:
                                bar = m["bar"]
                                for i in m["items"]:
                                    self.assertTrue(bar["top"] <= i["y"] and i["bottom"] <= bar["bottom"], f"{i['name']} is not in the header bar")
                                    # --surface-2 on the header's --surface.
                                    self.assertEqual(_hex(i["bg"]), tokens["--surface-2"])
                                self.assertEqual(_hex(m["barBg"]), tokens["--surface"])
                                if m["title"]:
                                    self.assertLessEqual(m["title"]["right"], m["items"][0]["x"] + 0.5, "title runs under the buttons")
                            else:
                                for i in m["items"]:
                                    self.assertGreaterEqual(i["y"], m["card"]["bottom"], f"{i['name']} is not under the card")
                                    # --surface with a 1px --line border, so they read as buttons on --paper.
                                    self.assertEqual(_hex(i["bg"]), tokens["--surface"])
                                    self.assertEqual((i["borderW"], _hex(i["border"])), ("1px", tokens["--line"]))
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
                    self.assertEqual(_hex(ring[2]), accent)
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
