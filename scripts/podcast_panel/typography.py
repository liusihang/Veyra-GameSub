"""Measured font fallback and Chinese/English wrapping for the broadcast panel."""
from functools import cache
import math
from pathlib import Path
import re
import subprocess
import unicodedata

from fontTools.ttLib import TTFont
from PIL import ImageFont

FAMILIES = {
    "display": "DIN Condensed:style=Bold",
    "mono": "Menlo:style=Regular",
    "zh": "PingFang SC:style=Semibold",
    "body": "PingFang SC:style=Regular",
    "en": "Avenir:style=Medium",
    "symbol": "Apple Symbols",
    "unicode": "Arial Unicode MS",
}
SYSTEM_FALLBACKS = {
    "display": ("DejaVu Sans:style=Condensed Bold", "Liberation Sans:style=Bold"),
    "mono": ("DejaVu Sans Mono:style=Book", "Liberation Mono:style=Regular"),
    "zh": ("Hiragino Sans GB:style=W6", "Noto Sans CJK SC:style=Bold"),
    "body": ("Hiragino Sans GB:style=W3", "Noto Sans CJK SC:style=Regular"),
    "en": ("DejaVu Sans:style=Book", "Liberation Sans:style=Regular"),
    "symbol": ("DejaVu Sans:style=Book",),
    "unicode": (),
}
BUNDLED_FONTS = Path(__file__).resolve().parents[2] / "data/podcast-panel/fonts"
BUNDLED_CJK = {"zh": "Bold", "body": "Regular"}
NO_LINE_START = frozenset("，。？！；：、）］】》〉」』…％,.!?;:%)]}”’")
NO_LINE_END = frozenset("（［【《〈「『([{“")


@cache
def family_face(pattern):
    family, _, style = pattern.partition(":style=")
    families, styles, path, index = subprocess.check_output(
        ["fc-match", "-f", "%{family}|%{style}|%{file}|%{index}", pattern], text=True).rsplit("|", 3)
    # Fontconfig returns an unrelated face even if the requested family is absent.
    if (family.casefold() in families.casefold().split(",")
            and (not style or style.casefold() in styles.casefold().split(","))):
        return path, int(index)
    return None


@cache
def glyphs(face):
    with TTFont(face[0], fontNumber=face[1], lazy=True) as font:
        return frozenset(cp for cp, name in font.getBestCmap().items()
                         if name != ".notdef" and font.getGlyphID(name) != 0)


class Typography:
    def __init__(self, config=None, *, relative_to=Path(".")):
        config = {} if config is None else config
        if not isinstance(config, dict) or config.keys() - FAMILIES.keys():
            raise ValueError(f"fonts must map roles from {', '.join(FAMILIES)} to font references")
        self.faces = {}
        for style, family in FAMILIES.items():
            preferred = config.get(style, [])
            candidates = (preferred if isinstance(preferred, list) else [preferred]) + [family, *SYSTEM_FALLBACKS[style]]
            for ref in candidates:
                if isinstance(ref, str):
                    if face := family_face(ref):
                        self.faces[style] = face
                        break
                elif isinstance(ref, dict) and isinstance(ref.get("file"), str):
                    index = ref.get("index", 0)
                    if type(index) is not int or index < 0:
                        raise ValueError(f"Invalid font face index for {style}: {index!r}")
                    path = (relative_to / ref["file"]).resolve()
                    self.faces[style] = (str(path), index)
                    break
                else:
                    raise ValueError(f"Invalid font reference for {style}: {ref!r}")
            else:
                if style in BUNDLED_CJK:
                    path = BUNDLED_FONTS / f"NotoSansCJKsc-{BUNDLED_CJK[style]}.otf"
                    if path.is_file():
                        self.faces[style] = (str(path), 0)
        if "body" not in self.faces:
            raise ValueError("No Chinese body font; configure fonts.body with an available font")
        self.cmaps = {face: glyphs(face) for face in set(self.faces.values())}

    @cache
    def face_for(self, char, style):
        order = ("symbol", style, "body", "unicode") if char in "♪♫♩♬" else (style, "body", "symbol", "unicode")
        return next((self.faces[f] for f in order if f in self.faces and ord(char) in self.cmaps[self.faces[f]]), None)

    def scan(self, texts):
        found = {}
        for style, text in texts:
            for ch in set(text):
                if ch not in "\r\n\t" and self.face_for(ch, style) is None:
                    found[ch] = {"character": ch, "codepoint": f"U+{ord(ch):04X}", "style": style}
        return sorted(found.values(), key=lambda item: item["codepoint"])

    @staticmethod
    @cache
    def font(face, size):
        return ImageFont.truetype(face[0], size, index=face[1])

    @cache
    def runs(self, text, style, size):
        runs = []
        for char in text:
            face = self.face_for(char, style)
            if face is None:
                raise ValueError(f"Missing glyph {char!r} U+{ord(char):04X} ({style})")
            if runs and runs[-1][0] == face:
                runs[-1][1].append(char)
            else:
                runs.append((face, [char]))
        return tuple(("".join(chars), self.font(face, size)) for face, chars in runs)

    @cache
    def length(self, text, style, size):
        offset = 0.
        extent = 0.
        for part, font in self.runs(text, style, size):
            extent = max(extent, offset + font.getbbox(part, anchor="ls")[2])
            offset += font.getlength(part)
        return max(extent, offset)

    @cache
    def bounds(self, text, style, size):
        boxes = [font.getbbox(part, anchor="ls") for part, font in self.runs(text, style, size)]
        return min(b[1] for b in boxes), max(b[3] for b in boxes)

    def draw(self, dr, x, baseline, text, style, size, fill):
        for part, font in self.runs(text, style, size):
            dr.text((x, baseline), part, font=font, fill=fill, anchor="ls")
            x += font.getlength(part)

    def draw_supersampled(self, target, x, baseline, text, style, size, fill, *, scale=2):
        """Render vector text onto an isolated Nx grayscale mask, downsample with Lanczos, and composite."""
        from PIL import Image, ImageDraw
        if not text:
            return
        w, h = target.size
        pad = max(8, round(size * 0.4))
        up, down = self.bounds(text, style, size)
        text_w = math.ceil(self.length(text, style, size))
        x0 = max(0, math.floor(x) - pad)
        y0 = max(0, math.floor(baseline + up) - pad)
        x1 = min(w, math.ceil(x + text_w) + pad)
        y1 = min(h, math.ceil(baseline + down) + pad)
        if x1 <= x0 or y1 <= y0:
            return
        bw, bh = x1 - x0, y1 - y0
        mask_hi = Image.new("L", (bw * scale, bh * scale), 0)
        dr_hi = ImageDraw.Draw(mask_hi)
        cx = (x - x0) * scale
        cy = (baseline - y0) * scale
        for part, font in self.runs(text, style, size * scale):
            dr_hi.text((cx, cy), part, font=font, fill=255, anchor="ls")
            cx += font.getlength(part)
        mask = mask_hi.resize((bw, bh), Image.Resampling.LANCZOS)
        if len(fill) == 4:
            rgb = fill[:3]
            alpha_scale = fill[3] / 255.0
            if alpha_scale < 1.0:
                mask = mask.point(lambda a: round(a * alpha_scale))
        else:
            rgb = fill
        if target.mode == "RGBA":
            ink = Image.new("RGBA", (bw, bh), (*rgb, 255))
            ink.putalpha(mask)
            target.alpha_composite(ink, (x0, y0))
        else:
            ink = Image.new("RGB", (bw, bh), rgb)
            target.paste(ink, (x0, y0), mask)

    def top(self, dr, x, y, text, style, size, fill):
        up, down = self.bounds(text, style, size)
        self.draw(dr, x, y - up, text, style, size, fill)
        return y + down - up

    def top_supersampled(self, target, x, y, text, style, size, fill, *, scale=2):
        up, down = self.bounds(text, style, size)
        self.draw_supersampled(target, x, y - up, text, style, size, fill, scale=scale)
        return y + down - up

    @staticmethod
    def boundary(text, i):
        left, right = text[i - 1], text[i]
        if right in NO_LINE_START or left in NO_LINE_END:
            return False
        # Keep Latin words and their internal apostrophes together.
        word = lambda c: (c.isascii() and c.isalnum()) or c in "’'"
        return not (word(left) and word(right))

    def wrap(self, text, style, size, width, *, min_last=0):
        text = re.sub(r"\s+", " ", text).strip()
        rows = []
        tails, cuts = [], []
        while text:
            tails.append(text)
            if self.length(text, style, size) <= width:
                rows.append(text)
                break
            last_fit, legal_fit = 0, 0
            for i in range(1, len(text)):
                if self.length(text[:i].rstrip(), style, size) > width:
                    break
                last_fit = i
                if self.boundary(text, i):
                    legal_fit = i
            cut = legal_fit or last_fit
            if not cut:
                raise ValueError(f"Glyph wider than column: {text[0]!r}")
            rows.append(text[:cut].rstrip())
            cuts.append(cut)
            text = text[cut:].lstrip()
        if len(rows) > 1 and self.visible_count(rows[-1]) < min_last:
            combined = tails[-2]
            for i in range(cuts[-1] - 1, 0, -1):
                left, right = combined[:i].rstrip(), combined[i:].lstrip()
                if (self.boundary(combined, i) and min(map(self.visible_count, (left, right))) >= min_last
                        and self.length(right, style, size) <= width):
                    rows[-2:] = [left, right]
                    break
        return rows

    @staticmethod
    def visible_count(text):
        return sum(unicodedata.category(ch).startswith(("L", "N", "S")) for ch in text)
