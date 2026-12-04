"""1920 × 1080 broadcast layout, speaker gates, and compositing."""
from bisect import bisect_right
from functools import lru_cache
import math
import subprocess

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from .model import FPS
from .typography import Typography

W, H = 1920, 1080
LEFT, RIGHT = 96, 1824
CHANNEL_Y, CHANNEL_H = 148, 124
NOTE_X, NOTE_Y, NOTE_H, NOTE_SHIFT = 140, 356, 108, 10
STAGE_TOP, SAFE_Y = 448, 892
SINGLE_TOP, SINGLE_BOTTOM = 468, 840
BAR_COUNT = 26
SPEAKER_FADE, NOTE_FADE = .150, .200
SECONDARY_LEVEL = .75
MIN_BACKDROP_CONTRAST = 13.0
SRGB = np.arange(256) / 255
LINEAR = np.where(SRGB <= .04045, SRGB / 12.92, ((SRGB + .055) / 1.055) ** 2.4)
LUMA_WEIGHTS = (.2126, .7152, .0722)
LABELS = {"theme": "THEME · 片头主题曲", "neutral": "现场对白", "tail": "OUTRO · 片尾音乐"}


def mix(a, b, f):
    return tuple(round(x + (y - x) * f) for x, y in zip(a, b))


def ease(f):
    return 1 - (1 - min(1., max(0., f))) ** 3


def channel_grid(count):
    gap = 32
    free = RIGHT - LEFT - (count - 1) * gap
    edges = [LEFT + round(i * free / count) + i * gap for i in range(count + 1)]
    return [(edges[i], edges[i + 1] - gap) for i in range(count)]


class Audio:
    def __init__(self, path):
        rate, win = 16000, 2048
        raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0",
                                       "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"])
        signal = np.frombuffer(raw, np.float32)
        self.duration = len(signal) / rate
        self.frames = math.ceil(self.duration * FPS)
        if not self.frames:
            raise ValueError(f"No audio samples: {path}")
        pad = win // 2
        padded = np.pad(signal, (pad, pad + rate // FPS))
        offsets = np.arange(win)
        window = np.hanning(win)
        edges = np.rint(np.geomspace(55, 7300, num=BAR_COUNT + 1) * win / rate).astype(int)
        for i in range(1, len(edges)):
            edges[i] = max(edges[i], edges[i - 1] + 1)
        bands = []
        for i in range(0, self.frames, 256):
            centers = np.rint((np.arange(i, min(self.frames, i + 256)) + .5) * rate / FPS).astype(int)
            batch = padded[centers[:, None] + offsets]
            rms = np.sqrt(np.mean(batch ** 2, axis=1))
            spectrum = np.abs(np.fft.rfft(batch * window))
            values = np.column_stack([np.sqrt(np.mean(spectrum[:, a:b] ** 2, axis=1))
                                      for a, b in zip(edges, edges[1:])])
            bands.append((rms, values))
        rms = np.concatenate([v[0] for v in bands])
        values = np.concatenate([v[1] for v in bands])
        gain = np.clip(rms / max(.013, np.percentile(rms, 88)), 0., 1.) ** .67
        # Normalize each band to its own recording floor, then drive it with frame RMS.
        response = np.clip(values / np.maximum(.24, np.percentile(values, 94, axis=0)), 0., 1.) ** .62
        levels = gain[:, None] * (.17 + .83 * response)
        for i in range(1, self.frames):
            levels[i] = np.maximum(levels[i], levels[i - 1] * .77)
        self.levels = levels


class Panel:
    def __init__(self, episode):
        self.ep = episode
        self.show_header_meta = bool(episode.config.get("header_meta", episode.show.get("header_meta", False)))
        self.type = Typography(episode.show.get("fonts"), relative_to=episode.show_path.parent)
        self.palette = episode.show["palette"]
        self.p = {k: ImageColor.getrgb(v) for k, v in self.palette.items() if isinstance(v, str)}
        self.labels = LABELS | episode.show.get("labels", {})
        self.ids = list(self.ep.speakers)
        self.slots = channel_grid(len(self.ids))
        self.colors = {key: self.color(speaker["color"]) for key, speaker in episode.speakers.items()}
        self.slot_widths = {k: b - a for k, (a, b) in zip(self.ids, self.slots)}
        self.preflight = self.validate_text()
        self.note_sprites = [self.note_sprite(note) for note in self.ep.notes]
        self.base = self.background()
        # Pre-warm and validate all static and dynamic channel sprites.
        self.channel_sprites = [self.channel_sprite_cached(k, *self.ep.slot_info(k, -1.0)[:3]) for k in self.ids]
        for k, (_, rows) in self.ep.slot_segments.items():
            for row in rows:
                base = self.ep.speakers[k]
                name = row.get("name", base["name"])
                label = row.get("channel_label", base["channel_label"])
                initial = row.get("initial", name[0] if name else base.get("initial", "?"))
                self.channel_sprite_cached(k, name, label, initial)
        self.preflight["layout"] = self.validate_layout()
        self.audio = Audio(episode.audio)
        self.transitions = self.speaker_transitions()

    def validate_text(self):
        t = self.type
        srt = [(style, text) for c in self.ep.cues for style, text in (("zh", c.zh), ("en", c.en))]
        srt_missing = t.scan(srt)
        show, ep = self.ep.show, self.ep.config
        extras = [("display", show["name_en"]), ("zh", show["name_zh"]),
                  ("mono", show["radio_subtitle"])]
        if self.show_header_meta:
            extras += [("mono", f'{ep["episode_code"]} {ep["title_en"]}  ·  01/01'), ("zh", ep["title_zh"])]
            extras += [("zh", row["title"]) for row in self.ep.chapters]
        extras += [("mono", label) for label in self.labels.values()]
        extras += [("zh", "注")] + [(style, row[field]) for row in self.ep.notes
                                    for field, style in (("title", "zh"), ("text", "body"))]
        extras += [(style, s[field]) for s in self.ep.speakers.values()
                   for field, style in (("name", "display"), ("channel_label", "mono"))]
        extras += [("display", s.get("initial", s["name"][0])) for s in self.ep.speakers.values()
                   if s["portrait"] is None]
        for _, (_, rows) in self.ep.slot_segments.items():
            for row in rows:
                if "name" in row:
                    extras += [("display", row["name"]), ("mono", row["name"])]
                if "channel_label" in row:
                    extras.append(("mono", row["channel_label"]))
                if "initial" in row:
                    extras.append(("display", row["initial"]))
                if "dialogue_label" in row:
                    extras.append(("mono", row["dialogue_label"]))
        if badge := show.get("station_badge"):
            for line in badge.get("lines", []):
                extras.append(("display", line))
            if badge.get("sub"):
                extras.append(("mono", badge["sub"]))
        missing = srt_missing + t.scan(extras)
        if missing:
            raise ValueError(f"Preflight missing glyphs: {missing}")
        music = {ch: t.face_for(ch, "en")[0] for ch in "♪♫♩♬"
                 if any(ch in text for _, text in srt)}
        return {"cues": len(self.ep.cues), "unique_characters": len(set("".join(text for _, text in srt)) - set("\n\r\t")),
                "missing_glyphs": srt_missing, "music_symbol_fonts": music,
                "fonts": {name: [path, index] for name, (path, index) in t.faces.items()}}

    def artwork(self, ref, size):
        p = self.ep.show_path.parent / ref
        with Image.open(p) as source:
            return ImageOps.contain(ImageOps.exif_transpose(source).convert("RGBA"), size, Image.Resampling.LANCZOS)

    def station_badge(self, cfg):
        """Render a crisp 2x vector broadcast callsign badge (Scheme A, no fabricated art)."""
        t = self.type
        lines = cfg.get("lines", [])
        sub = cfg.get("sub", "")
        accent = self.color(cfg.get("accent", "speaker_1"))
        bg = self.color(cfg.get("bg", "board"))
        border = self.color(cfg.get("border", "ruler"))
        h = 56
        two_line = len(lines) >= 2
        main_size = 22 if two_line else 29
        text_w = max((t.length(s, "display", main_size) for s in lines), default=40)
        sub_w = t.length(sub, "mono", 10) if sub else 0
        w = max(84, min(124, math.ceil(max(text_w, sub_w)) + 28))
        badge = Image.new("RGBA", (w, h), (*bg[:3], 242))
        dr = ImageDraw.Draw(badge, "RGBA")
        dr.rectangle((0, 0, w - 1, h - 1), outline=border if len(border) == 4 else (*border[:3], 130), width=1)
        dr.rectangle((0, 0, 4, h - 1), fill=(*accent[:3], 255))
        # Subtle broadcast ON-AIR indicator dot in top-right corner
        dr.ellipse((w - 12, 7, w - 7, 12), fill=(*accent[:3], 235))
        if two_line:
            for i, line in enumerate(lines[:2]):
                t.top_supersampled(badge, 13, 6 + i * 21, line, "display", main_size, self.p["ivory"])
        elif lines:
            y_main = 8 if sub else 14
            t.top_supersampled(badge, 13, y_main, lines[0], "display", main_size, self.p["ivory"])
            if sub:
                t.top_supersampled(badge, 13, 39, sub, "mono", 10, accent)
        return badge

    def color(self, token):
        return self.p[token] if token in self.p else ImageColor.getrgb(token)

    def gradient(self, name, positions):
        stops, tokens = zip(*self.palette[name])
        channels = zip(*(self.color(token) for token in tokens))
        return np.stack([np.interp(positions, stops, values) for values in channels], axis=-1)

    def vertical_fill(self, name, size):
        rows = self.gradient(name, np.linspace(0, 1, size[1]))
        return Image.fromarray(np.rint(rows).astype(np.uint8)[:, None, :]).resize(size, Image.Resampling.NEAREST)

    def blend_backdrop(self, sky, ref, *, blur_sigma, image_opacity, veil_opacity, vignette):
        for field, value in (("blur_sigma", blur_sigma), ("image_opacity", image_opacity),
                             ("veil_opacity", veil_opacity), ("vignette", vignette)):
            if type(value) not in (int, float) or not 0 <= value <= (min(W, H) if field == "blur_sigma" else 1):
                raise ValueError(f"Invalid backdrop.{field}: {value!r}")
        source_path = (self.ep.show_path.parent / ref).resolve()
        with Image.open(source_path) as source:
            fitted = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"), (W, H), Image.Resampling.LANCZOS)
        if blur_sigma:
            fitted = fitted.filter(ImageFilter.GaussianBlur(blur_sigma))
        # Mix into the v2.2 sky, then lay the same Vice twilight over the footage.
        mixed = sky + (np.asarray(fitted) - sky) * (image_opacity * (1 - veil_opacity))
        if vignette:
            y = np.arange(H)
            onset = np.clip((y - (CHANNEL_Y + CHANNEL_H)) / (STAGE_TOP + 48 - CHANNEL_Y - CHANNEL_H), 0, 1)
            release = np.clip((y - SINGLE_BOTTOM) / (H - 1 - SINGLE_BOTTOM), 0, 1)
            strength = .5 * (1 - np.cos(np.pi * onset)) * (1 - .45 * (.5 - .5 * np.cos(np.pi * release)))
            mixed *= (1 - vignette * strength)[:, None, None]
        return mixed

    def check_backdrop_contrast(self, background, ref):
        # Full width, the entire dialogue zone, including grain and any bright spots.
        rgb = np.asarray(background)[STAGE_TOP:SAFE_Y]
        lum = LINEAR[rgb] @ LUMA_WEIGHTS
        y, x = np.unravel_index(lum.argmax(), lum.shape)
        text_lum = float(LINEAR[list(self.p["ivory"])] @ LUMA_WEIGHTS)
        contrast = (text_lum + .05) / (float(lum[y, x]) + .05)
        if ref is not None and contrast < MIN_BACKDROP_CONTRAST:
            raise ValueError(f"Backdrop {ref!r}: Chinese contrast {contrast:.3f}:1 is below {MIN_BACKDROP_CONTRAST:g}:1; "
                             "increase the veil/vignette or reduce image_opacity")
        return {"image": ref, "dialogue_region_xyxy": [0, STAGE_TOP, W, SAFE_Y],
                "minimum_zh_contrast": contrast, "brightest_xy": [int(x), int(y + STAGE_TOP)]}

    def background(self):
        p, t, show = self.p, self.type, self.ep.show
        yy, xx = np.ogrid[:H, :W]
        gradient = .62 * xx / (W - 1) + .38 * yy / (H - 1)
        sky = self.gradient("background_gradient", gradient)
        halo = self.palette["header_halo"]
        if height := halo["height"]:
            fade = .5 * (1 + np.cos(np.pi * yy[:height] / height))
            top = sky[:height]
            top += (np.array(self.color(halo["color"])) - top) * (halo["opacity"] * fade[:, :, None])
        backdrop = show.get("backdrop")
        ref = None
        if backdrop is not None:
            if not isinstance(backdrop, dict):
                raise ValueError("backdrop must be an object or null")
            ref = backdrop.get("image")
            if ref is not None:
                if not isinstance(ref, str) or not ref:
                    raise ValueError("backdrop.image must be a path or null")
                sky = self.blend_backdrop(sky, ref, blur_sigma=backdrop.get("blur_sigma", 8),
                                          image_opacity=backdrop.get("image_opacity", .30),
                                          veil_opacity=backdrop.get("veil_opacity", .28),
                                          vignette=backdrop.get("vignette", .52))
        half_grain = 127.5 * self.palette["grain_peak_to_peak"]
        grain = np.random.default_rng(402).uniform(-half_grain, half_grain, (H, W, 1))
        im = Image.fromarray(np.rint(sky + grain).clip(0, 255).astype(np.uint8))
        self.preflight["backdrop"] = self.check_backdrop_contrast(im, ref)
        ramp = self.gradient("sunset_gradient", np.linspace(0, 1, W))
        band = Image.fromarray(np.rint(ramp).astype(np.uint8)[None, :, :])
        im.paste(band.resize((W, self.palette["sunset_band_height"]), Image.Resampling.NEAREST), (0, 0))
        dr = ImageDraw.Draw(im, "RGBA")
        dr.line((LEFT, 124, RIGHT - 1, 124), fill=p["ruler"])
        title_x = LEFT
        self.header_logo_box = None
        if ref := show.get("show_artwork"):
            logo = self.artwork(ref, (56, 56))
            y = 84 - logo.height // 2
            im.paste(logo, (LEFT, y), logo)
            self.header_logo_box = (LEFT, y, LEFT + logo.width, y + logo.height)
            title_x += logo.width + 16
        elif badge_cfg := show.get("station_badge"):
            logo = self.station_badge(badge_cfg)
            y = 84 - logo.height // 2
            im.paste(logo, (LEFT, y), logo)
            self.header_logo_box = (LEFT, y, LEFT + logo.width, y + logo.height)
            title_x += logo.width + 18
        self.header_title_x = title_x
        title = show["name_en"]
        title_w = math.ceil(t.length(title, "display", 54))
        mask_hi = Image.new("L", ((title_w + 6) * 2, 64 * 2), 0)
        up_t, _ = t.bounds(title, "display", 54)
        cx_t, cy_t = 2.0, -up_t * 2
        dr_t = ImageDraw.Draw(mask_hi)
        for part, font in t.runs(title, "display", 108):
            dr_t.text((cx_t, cy_t), part, font=font, fill=255, anchor="ls")
            cx_t += font.getlength(part)
        box_hi = mask_hi.getbbox()
        mask_hi = mask_hi.crop(box_hi)
        mw = max(1, round(mask_hi.width / 2))
        mh = max(1, round(mask_hi.height / 2))
        mask = mask_hi.resize((mw, mh), Image.Resampling.LANCZOS)
        im.paste(self.vertical_fill("headline_gradient", mask.size), (title_x, 62), mask)
        separator = title_x + title_w + 25
        dr.line((separator, 63, separator, 97), fill=p["ruler"])
        zh_x = separator + 25
        t.top_supersampled(im, zh_x, 68, show["name_zh"], "zh", 28, p["ivory"])
        self.header_left_end = zh_x + math.ceil(t.length(show["name_zh"], "zh", 28))
        sub = show["radio_subtitle"]
        if sub:
            t.top_supersampled(im, RIGHT - t.length(sub, "mono", 16), 1036, sub, "mono", 16, (*p["muted"], 71))
        return im

    def portrait(self, speaker):
        ref = speaker["portrait"]   # Only explicit null opts into a letter stamp.
        if ref is None:
            return None
        with Image.open(self.ep.show_path.parent / ref) as source:
            source = ImageOps.exif_transpose(source).convert("RGB")
            w, h = source.size
            fx, fy = speaker["crop_focus"]
            scale = speaker.get("crop_scale", 1)
            if not (0 <= fx <= 1 and 0 <= fy <= 1 and 0 < scale <= 1):
                raise ValueError(f"Invalid crop parameters for {speaker['id']}")
            side = max(1, round(min(w, h) * scale))
            x = round(min(w - side, max(0, w * fx - side / 2)))
            y = round(min(h - side, max(0, h * fy - side / 2)))
            source = source.crop((x, y, x + side, y + side)).resize(
                (CHANNEL_H, CHANNEL_H), Image.Resampling.LANCZOS)
        source = ImageEnhance.Contrast(source).enhance(1.055)
        coords = np.linspace(-1, 1, CHANNEL_H)
        vignette = 1 - .027 * (coords[None, :] ** 2 + coords[:, None] ** 2)
        grain = np.random.default_rng(124).uniform(-2.55, 2.55, (CHANNEL_H, CHANNEL_H, 1))
        rgb = np.asarray(source) * vignette[:, :, None] + grain
        return Image.fromarray(np.rint(rgb).clip(0, 255).astype(np.uint8))

    @lru_cache(maxsize=64)
    def channel_sprite_cached(self, role, name, label, initial):
        speaker = self.ep.speakers[role]
        return self.channel_sprite(speaker, self.slot_widths[role], self.colors[role],
                                   name_override=name, label_override=label, initial_override=initial)

    def channel_sprite(self, speaker, width, color, *, name_override=None, label_override=None, initial_override=None):
        p, t = self.p, self.type
        portrait = self.portrait(speaker)
        slot = self.color(speaker["slot_color"]) if "slot_color" in speaker else None
        label = speaker["channel_label"] if label_override is None else label_override
        name = speaker["name"] if name_override is None else name_override
        meter_w = min(270, max(96, round(width * .32)))
        meter_x = width - meter_w - 24
        avail_name = meter_x - 148 - 20
        name_size = 46
        while name_size > 24 and t.length(name, "display", name_size) > avail_name:
            name_size -= 1
        if t.length(name, "display", name_size) > avail_name:
            raise ValueError(f"Speaker name too wide for {width}px: {name}")
        sprites = []
        for active in (False, True):
            strip = Image.new("RGB", (width, CHANNEL_H), p["board"])
            dr = ImageDraw.Draw(strip, "RGBA")
            if portrait:
                pic = portrait if active else ImageEnhance.Brightness(
                    ImageEnhance.Color(portrait).enhance(.18)).enhance(.42)
                strip.paste(pic, (0, 0))
            else:
                # An engraved channel tile, not a substitute face.
                dr.rectangle((0, 0, 123, 123), fill=slot or mix(p["board"], color, .16 if active else .035))
                initial = speaker.get("initial", name[0]) if initial_override is None else initial_override
                tone = color if active else mix(p["board"], p["muted"], .31)
                for word, y, font, size in ((label, 23, "mono", 15), (initial, 51, "display", 53)):
                    t.top_supersampled(strip, (124 - t.length(word, font, size)) / 2, y, word, font, size, tone)
            dr.rectangle((0, 0, width - 1, 3), fill=color if active else p["idle_strip"])
            if portrait:
                t.top_supersampled(strip, 148, 24, label, "mono", 18, color if active else mix(p["board"], p["muted"], .48))
            t.top_supersampled(strip, 148, 53 if portrait else 46, name, "display", name_size,
                               p["ivory"] if active else mix(p["board"], p["ivory"], .35))
            dr.line((meter_x, 100, meter_x + meter_w - 1, 100), fill=p["ruler"])
            sprites.append(strip)
        board = Image.new("RGB", (width, CHANNEL_H), p["board"])
        return *sprites, board, meter_x, meter_w

    @lru_cache(maxsize=64)
    def heading(self, index):
        if not self.show_header_meta:
            return None
        t, p, ep = self.type, self.p, self.ep
        cfg = ep.config
        text = f'{cfg["episode_code"]} {cfg["title_en"]}'
        if index >= 0:
            text += f"  ·  {index + 1:02}/{len(ep.chapters):02}"
        name = ep.chapters[index]["title"] if index >= 0 else ""
        name_w = math.ceil(t.length(name, "zh", 24)) if name else 0
        text_w = math.ceil(t.length(text, "mono", 22))
        w = text_w + (12 + name_w if name else 0) + 2
        if RIGHT - w < self.header_left_end + 30:
            raise ValueError("Header strings collide; shorten episode/series titles")
        sprite = Image.new("RGBA", (w, 38))
        dr = ImageDraw.Draw(sprite)
        t.draw(dr, 1, 30, text, "mono", 22, p["muted"])
        if name:
            t.draw(dr, 1 + text_w + 12, 30, name, "zh", 24, p["ivory"])
        return sprite

    def note_sprite(self, note):
        t, p = self.type, self.p
        title, text = note["title"], note["text"]
        rows = t.wrap(text, "body", 28, 1112, min_last=3)
        if not rows or (len(rows) > 1 and any(t.visible_count(row) < 3 for row in rows)):
            raise ValueError(f"Note {title!r} has a one- or two-character orphan: {rows}")
        w = math.ceil(max(52 + t.length(title, "zh", 30), *(t.length(row, "body", 28) for row in rows))) + 48
        text_y = max(47, 18 + t.bounds(title, "zh", 30)[1] - t.bounds(title, "zh", 30)[0] + 3)
        body_ascent = -min(t.bounds(row, "body", 28)[0] for row in rows)
        body_descent = max(t.bounds(row, "body", 28)[1] for row in rows)
        leading = max(27, body_ascent + body_descent)
        h = text_y + body_ascent + body_descent + (len(rows) - 1) * leading + 18
        if h > NOTE_H or w > 1160:
            raise ValueError(f"Note {title!r} exceeds the note zone; shorten the annotation")
        im = Image.new("RGB", (w, h), p["board"])
        im.paste(self.vertical_fill("note_rail_gradient", (4, h)), (0, 0))
        dr = ImageDraw.Draw(im)
        dr.rectangle((24, 18, 53, 44), fill=p["note_stamp"])
        t.top_supersampled(im, 29, 22, "注", "zh", 21, p["theme"])
        t.top_supersampled(im, 74, 18, title, "zh", 30, p["theme"])
        for i, row in enumerate(rows):
            t.draw_supersampled(im, 24, text_y + body_ascent + leading * i, row, "body", 28, p["note_text"])
        return im, rows

    def dialogue(self, turn, x, bar_x, width, *, top=None, display_label=None):
        t, p = self.type, self.p
        color = self.colors.get(turn.role, p["muted"] if turn.role == "neutral" else p["theme"])
        if display_label is not None:
            label = display_label
        else:
            label = self.ep.speakers[turn.role]["name"] if turn.role in self.ids else self.labels[turn.role]
        single = top is None
        en_size = 36 if single else 28
        for zh_size in range(70 if single else 52, 57 if single else 51, -1):
            zh = t.wrap(turn.zh, "zh", zh_size, width)
            en = t.wrap(turn.en, "en", en_size, width)
            rows = []
            y = 0
            for text, style, size, leading in (([label], "mono", 22, 0), (zh, "zh", zh_size, 1.32),
                                               (en, "en", en_size, 1.35)):
                b = y - t.bounds(text[0], style, size)[0]
                for row_n, value in enumerate(text):
                    baseline = b + row_n * round(leading * size)
                    rows.append((value, style, size, baseline))
                y = baseline + t.bounds(text[-1], style, size)[1] + (10 if style == "mono" else 16)
            end = y - 16
            if single:
                extra_lines = max(len(zh), len(en)) - 1
                preferred = max(SINGLE_TOP, 550 - 40 * extra_lines)
                origin = min(preferred, SINGLE_BOTTOM - end)
            else:
                origin = top
            if (origin >= (SINGLE_TOP if single else STAGE_TOP) and origin + end <= SAFE_Y
                    and (not single or len(zh) <= 2 or zh_size == 58)):
                break
        else:
            raise ValueError(f"Dialogue does not fit the stage: {turn.zh!r}")
        body_y = rows[1][3] + t.bounds(rows[1][0], "zh", zh_size)[0]
        rect = (bar_x, origin, x + width + 4, origin + end + 1)
        im = Image.new("RGBA", (rect[2] - rect[0], rect[3] - rect[1]))
        dr = ImageDraw.Draw(im)
        dr.rectangle((0, body_y, 5, end - 1), fill=color)
        for i, (value, style, size, baseline) in enumerate(rows):
            tone = color if i == 0 else p["ivory" if style == "zh" else "muted"]
            t.draw_supersampled(im, x - bar_x, baseline, value, style, size, tone)
        stats = {"speaker": turn.role, "label_y": origin, "body_top": origin + body_y, "bottom": origin + end,
                 "x": x, "bar_x": bar_x, "zh_px": zh_size, "en_px": en_size, "zh_lines": len(zh), "en_lines": len(en)}
        return im, rect[:2], stats

    def turn_labels(self, turns, time):
        return tuple(self.ep.slot_info(turn.role, time)[3] if turn.role in self.ids else self.labels[turn.role]
                     for turn in turns)

    @lru_cache(maxsize=64)
    def subtitling(self, turns, display_labels=None):
        labels = display_labels if display_labels is not None else tuple(None for _ in turns)
        if len(turns) == 1:
            return (self.dialogue(turns[0], 140, 110, 1640, display_label=labels[0]),)
        positions = {role: i for i, role in enumerate(sorted((v.role for v in turns), key=self.ids.index))}
        layers = []
        for order, (turn, dlabel) in enumerate(zip(turns, labels)):
            bar = (96, 1000)[positions[turn.role]]
            layers.append(self.dialogue(turn, bar + 26, bar, 798, top=(470, 542)[order], display_label=dlabel))
        return tuple(layers)

    def validate_layout(self):
        for i in range(-1, len(self.ep.chapters)):
            self.heading(i)
        longest = max(self.ep.cues, key=lambda c: self.type.visible_count(c.zh + c.en))
        dual = {}
        latest_y = single_bottom = 0
        for cue in self.ep.cues:
            sample_t = cue.start + min(0.05, (cue.end - cue.start) / 2)
            layers = self.subtitling(cue.turns, self.turn_labels(cue.turns, sample_t))
            latest_y = max(latest_y, *(s["bottom"] for _, _, s in layers))
            if len(cue.turns) == 2:
                dual[cue.number] = [s for _, _, s in layers]
            else:
                single_bottom = max(single_bottom, layers[0][2]["bottom"])
        longest_time = longest.start + .65 * (longest.end - longest.start)
        return {"channel_slots": self.slots, "subtitles_bottom_max_y": latest_y,
                "single_subtitles_bottom_max_y": single_bottom, "single_stage_y": [SINGLE_TOP, SINGLE_BOTTOM],
                "header_logo_box": self.header_logo_box, "header_title_x": self.header_title_x,
                "note_slot_y": [NOTE_Y, NOTE_Y + NOTE_H],
                "longest_cue": longest.number, "longest_time": longest_time,
                "longest_metric": "visible letters, numbers and symbols in Chinese and English together",
                "longest_count": self.type.visible_count(longest.zh + longest.en), "dual_cues": dual,
                "notes": [{"title": note["title"], "rows": rows,
                           "visible_characters": [self.type.visible_count(row) for row in rows], "orphan_rows": 0}
                          for note, (_, rows) in zip(self.ep.notes, self.note_sprites)]}

    def speaker_transitions(self):
        marks = sorted({0., *(t for c in self.ep.cues for t in (c.start, c.end, c.switch))})
        events = {k: [(0., 0., 0.)] for k in self.ids}
        last_dual = ()
        for time in marks:
            turns, latest, cue_ids = self.ep.scene(time)
            paired = {turn.role for turn in turns} if len(turns) == 2 else set()
            entering_dual = bool(paired) and cue_ids != last_dual
            for key in self.ids:
                history = events[key]
                value = 1. if key == latest else SECONDARY_LEVEL if key in paired else 0.
                if entering_dual and key in paired:
                    # The two visible turns enter together on the subtitle cut.
                    history.append((time, value, value))
                elif value != history[-1][2]:
                    previous = self.interpolated(history[-1], time)
                    history.append((time, previous, value))
            last_dual = cue_ids if paired else ()
        return {k: ([a for a, _, _ in v], v) for k, v in events.items()}

    @staticmethod
    def interpolated(event, time):
        start, initial, target = event
        return initial + (target - initial) * ease((time - start) / SPEAKER_FADE)

    def activity(self, role, time):
        starts, events = self.transitions[role]
        return self.interpolated(events[bisect_right(starts, time) - 1], time)

    def note_at(self, time):
        i = bisect_right(self.ep.note_starts, time) - 1
        if i < 0:
            return -1, 0.
        note = self.ep.notes[i]
        if time >= note["end"] + NOTE_FADE:
            return -1, 0.
        strength = ease((time - note["start"]) / NOTE_FADE) if time < note["end"] else (
            1 - ease((time - note["end"]) / NOTE_FADE))
        return i, strength

    def frame(self, time):
        im = self.base.copy()
        dr = ImageDraw.Draw(im)
        turns, _, _ = self.ep.scene(time)
        paired = {turn.role for turn in turns} if len(turns) == 2 else set()
        activity = {role: self.activity(role, time) for role in self.ids}
        heading = self.heading(bisect_right(self.ep.chapter_starts, time) - 1)
        if heading is not None:
            im.paste(heading, (RIGHT - heading.width, 59), heading)
        band = self.audio.levels[min(self.audio.frames - 1, max(0, round(time * FPS)))]
        for role, (left, _) in zip(self.ids, self.slots):
            idle, active, board, meter, w = self.channel_sprite_cached(role, *self.ep.slot_info(role, time)[:3])
            amt = activity[role]
            fade_from = board if role in paired else idle
            strip = idle if amt == 0 else active if amt == 1 else Image.blend(fade_from, active, amt)
            im.paste(strip, (left, CHANNEL_Y))
            x = left + meter
            baseline = CHANNEL_Y + 98
            color = self.colors[role]
            meter_gain = (.25 + .75 * (amt - SECONDARY_LEVEL) / (1 - SECONDARY_LEVEL)
                          if role in paired else .055 + .945 * amt)
            for i, value in enumerate(band):
                start = x + round(i * w / BAR_COUNT)
                bar_w = max(2, round(w / BAR_COUNT) - 3)
                height = 3 + round(64 * value * meter_gain)
                ink = mix(self.p["board"], color, .095 + amt * (.47 + .38 * value))
                dr.rectangle((start, baseline - height + 1, start + bar_w - 1, baseline), fill=ink)
        idx, shown = self.note_at(time)
        if shown > 0.:
            note = self.note_sprites[idx][0]
            room = NOTE_H - note.height
            where = (NOTE_X, NOTE_Y + room - round(min(NOTE_SHIFT, room) * (1 - shown)))
            mask = None if shown == 1. else Image.new("L", note.size, round(255 * shown))
            im.paste(note, where, mask)
        if turns:
            for sprite, where, stats in self.subtitling(turns, self.turn_labels(turns, time)):
                amt = activity[stats["speaker"]] if paired else 1.
                mask = sprite if amt == 1. else sprite.getchannel("A").point(lambda alpha: round(alpha * amt))
                im.paste(sprite, where, mask)
        return im
