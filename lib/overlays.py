#!/usr/bin/env python3
"""Shared pycairo RGBA callout & concept diagram overlay builder."""
import argparse
import json
import math
import os
import sys
import cairo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipeline

DEFAULT_ACCENTS = ["#7C8AFF", "#22C58B", "#38BDF8", "#A78BFA", "#F59E0B"]


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def rounded_rect(ctx, x, y, w, h, r):
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    ctx.close_path()


def wrap_text(ctx, text, max_w):
    words = str(text).split()
    lines, cur = [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if ctx.text_extents(test).width <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def load_brand(project_dir):
    cfg = pipeline.load_config(project_dir)
    brand_rel = cfg.get("brand_file", "templates/brand.json")
    brand_path = brand_rel if os.path.isabs(brand_rel) else os.path.join(pipeline.STUDIO_ROOT, brand_rel)
    if os.path.exists(brand_path):
        return json.load(open(brand_path))
    return {
        "colors": {
            "bg": "#0B0D11",
            "panel": "#11141B",
            "border": "#2F364A",
            "text_primary": "#EDF0F7",
            "text_secondary": "#98A2B8",
            "accent": "#7C8AFF",
        },
        "fonts": {"ui": "Roboto", "mono": "JetBrains Mono"},
    }


def render_callout(
    out_path,
    badge,
    title,
    body,
    anchor="bottom-right",
    accent="#7C8AFF",
    width=1920,
    height=1080,
    brand=None,
):
    """Render a 1920x1080 transparent RGBA glassmorphic callout card PNG."""
    brand = brand or {}
    colors = brand.get("colors", {})
    fonts = brand.get("fonts", {})
    ui_font = fonts.get("ui", "Roboto")
    mono_font = fonts.get("mono", "JetBrains Mono")
    text_primary = colors.get("text_primary", "#EDF0F7")

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surf)
    ctx.set_antialias(cairo.ANTIALIAS_BEST)

    card_w = min(560, int(width * 0.30))
    pad_x, pad_y = 26, 20

    ctx.select_font_face(ui_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(20)
    body_lines = wrap_text(ctx, body, card_w - pad_x * 2)
    card_h = 104 + len(body_lines) * 28

    margin_x, margin_y = 44, 48
    if anchor == "bottom-right":
        x, y = width - card_w - margin_x, height - card_h - margin_y
    elif anchor == "bottom-left":
        x, y = margin_x, height - card_h - margin_y
    elif anchor == "top-right":
        x, y = width - card_w - margin_x, margin_y + 52
    else:
        x, y = margin_x, margin_y + 52

    for i, alpha in ((14, 0.14), (8, 0.22), (3, 0.30)):
        rounded_rect(ctx, x - i / 2, y + i / 2, card_w + i, card_h + i, 18)
        ctx.set_source_rgba(0.02, 0.03, 0.05, alpha)
        ctx.fill()

    rounded_rect(ctx, x, y, card_w, card_h, 16)
    ctx.set_source_rgba(0.067, 0.078, 0.11, 0.93)
    ctx.fill_preserve()
    ar, ag, ab = hex_rgb(accent)
    ctx.set_source_rgba(ar, ag, ab, 0.55)
    ctx.set_line_width(1.8)
    ctx.stroke()

    rounded_rect(ctx, x + 2, y + 14, 5, card_h - 28, 3)
    ctx.set_source_rgba(ar, ag, ab, 1.0)
    ctx.fill()

    ctx.select_font_face(mono_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(14)
    ctx.set_source_rgba(ar, ag, ab, 1.0)
    ctx.move_to(x + pad_x, y + pad_y + 13)
    ctx.show_text(str(badge))

    ctx.select_font_face(ui_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(26)
    ctx.set_source_rgba(*hex_rgb(text_primary), 1.0)
    ctx.move_to(x + pad_x, y + pad_y + 48)
    ctx.show_text(str(title))

    ctx.select_font_face(ui_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(20)
    ctx.set_source_rgba(*hex_rgb("#B2BCD2"), 1.0)
    ly = y + pad_y + 82
    for ln in body_lines:
        ctx.move_to(x + pad_x, ly)
        ctx.show_text(ln)
        ly += 28

    surf.write_to_png(out_path)


def render_diagram(out_path, spec, width=1920, height=1080, brand=None):
    """Render a multi-card concept diagram PNG from a structured spec."""
    brand = brand or {}
    colors = brand.get("colors", {})
    fonts = brand.get("fonts", {})
    ui_font = fonts.get("ui", "Roboto")
    mono_font = fonts.get("mono", "JetBrains Mono")
    text_primary = colors.get("text_primary", "#EDF0F7")

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    ctx = cairo.Context(surf)
    ctx.set_antialias(cairo.ANTIALIAS_BEST)

    x, y, w, h = 110, 48, width - 220, min(680, height - 400)
    rounded_rect(ctx, x - 6, y + 10, w + 12, h + 12, 22)
    ctx.set_source_rgba(0.01, 0.02, 0.04, 0.55)
    ctx.fill()

    rounded_rect(ctx, x, y, w, h, 20)
    ctx.set_source_rgba(0.055, 0.068, 0.098, 0.96)
    ctx.fill_preserve()
    ctx.set_source_rgba(*hex_rgb("#35405C"), 0.95)
    ctx.set_line_width(2.0)
    ctx.stroke()

    badge = spec.get("badge", "CONCEPT DIAGRAM")
    title = spec.get("title", "Architecture & Flow")
    subtitle = spec.get("subtitle", "")

    ctx.select_font_face(mono_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(16)
    ctx.set_source_rgba(*hex_rgb(colors.get("positive", "#22C58B")), 1.0)
    ctx.move_to(x + 36, y + 44)
    ctx.show_text(badge)

    ctx.select_font_face(ui_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    ctx.set_font_size(36)
    ctx.set_source_rgba(*hex_rgb(text_primary), 1.0)
    ctx.move_to(x + 36, y + 90)
    ctx.show_text(title)

    if subtitle:
        ctx.select_font_face(ui_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        ctx.set_font_size(20)
        ctx.set_source_rgba(*hex_rgb("#98A2B8"), 1.0)
        ctx.move_to(x + 36, y + 124)
        ctx.show_text(subtitle)

    cards = spec.get("cards") or spec.get("steps") or []
    if cards:
        n = len(cards)
        gap = 24
        area_x = x + 36
        area_w = w - 72
        card_w = (area_w - gap * (n - 1)) / max(1, n)
        card_y = y + 160
        card_h = h - 220

        for idx, card in enumerate(cards):
            cx = area_x + idx * (card_w + gap)
            acc = card.get("accent", DEFAULT_ACCENTS[idx % len(DEFAULT_ACCENTS)])
            ar, ag, ab = hex_rgb(acc)
            rounded_rect(ctx, cx, card_y, card_w, card_h, 14)
            ctx.set_source_rgba(0.09, 0.11, 0.16, 0.95)
            ctx.fill_preserve()
            ctx.set_source_rgba(ar, ag, ab, 0.5)
            ctx.set_line_width(1.6)
            ctx.stroke()

            ctx.select_font_face(mono_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            ctx.set_font_size(14)
            ctx.set_source_rgba(ar, ag, ab, 1.0)
            ctx.move_to(cx + 22, card_y + 34)
            ctx.show_text(card.get("label", f"STEP {idx + 1:02d}"))

            ctx.select_font_face(ui_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            ctx.set_font_size(24)
            ctx.set_source_rgba(*hex_rgb(text_primary), 1.0)
            ctx.move_to(cx + 22, card_y + 72)
            ctx.show_text(card.get("title", ""))

            ctx.select_font_face(ui_font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            ctx.set_font_size(18)
            ctx.set_source_rgba(*hex_rgb("#CBD4E6"), 1.0)
            ly = card_y + 110
            for ln in wrap_text(ctx, card.get("body", ""), card_w - 44):
                ctx.move_to(cx + 22, ly)
                ctx.show_text(ln)
                ly += 26

    surf.write_to_png(out_path)


def build_overlays(project_dir):
    """Generate all callout and diagram overlays declared in storyboard.json."""
    sb = json.load(open(os.path.join(project_dir, "storyboard.json")))
    spec = pipeline.get_target_spec(sb)
    w, h = spec["width"], spec["height"]
    brand = load_brand(project_dir)

    gfx_dir = os.path.join(project_dir, "graphics")
    ver_dir = os.path.join(project_dir, "verify", "graphics")
    os.makedirs(gfx_dir, exist_ok=True)
    os.makedirs(ver_dir, exist_ok=True)

    generated = []
    preview_sources = []
    for ch_idx, ch in enumerate(sb.get("chapters", [])):
        cid = ch["id"]
        acc = ch.get("accent") or DEFAULT_ACCENTS[ch_idx % len(DEFAULT_ACCENTS)]
        for idx, c in enumerate(ch.get("callouts", [])):
            if not isinstance(c, dict):
                continue
            out_path = os.path.join(gfx_dir, f"callout_{cid}_{idx:02d}.png")
            render_callout(
                out_path,
                c["badge"],
                c["title"],
                c["body"],
                anchor=c.get("anchor", "bottom-right"),
                accent=c.get("accent", acc),
                width=w,
                height=h,
                brand=brand,
            )
            generated.append(out_path)
            if idx == 0 and len(preview_sources) < 3:
                preview_sources.append((f"preview_callout_{cid}.png", out_path))

        for dg in ch.get("diagrams", []):
            if not isinstance(dg, dict) or "id" not in dg:
                continue
            dg_path = os.path.join(gfx_dir, f"{dg['id']}.png")
            if dg.get("cards") or dg.get("steps") or not os.path.exists(dg_path):
                render_diagram(dg_path, dg, width=w, height=h, brand=brand)
            generated.append(dg_path)
            preview_sources.append((f"preview_{dg['id']}.png", dg_path))

    bg_hex = brand.get("colors", {}).get("bg", "#0B0D11")
    for name, src in preview_sources:
        bg = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        ctx = cairo.Context(bg)
        ctx.set_source_rgb(*hex_rgb(bg_hex))
        ctx.paint()
        ov = cairo.ImageSurface.create_from_png(src)
        ctx.set_source_surface(ov, 0, 0)
        ctx.paint()
        bg.write_to_png(os.path.join(ver_dir, name))

    return generated


def main():
    parser = argparse.ArgumentParser(description="Build pycairo RGBA callout & diagram overlays.")
    parser.add_argument("--project", required=True, help="Project directory")
    args = parser.parse_args()
    out = build_overlays(os.path.abspath(os.path.expanduser(args.project)))
    print(f"Generated {len(out)} pycairo RGBA overlays.")


if __name__ == "__main__":
    main()
