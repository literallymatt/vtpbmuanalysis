#!/usr/bin/env python3
"""
Executive Report Generator: GB Virtual Trading Party (VTP) Behaviour & Baseline Issues.

Pure Python standard-library pipeline reading verified JSON metrics:
  - reports/vtp_executive_report/sec1_metrics.json
  - reports/vtp_executive_report/sec2_metrics.json

Generates:
  1. 7 publication-grade SVG figures in reports/vtp_executive_report/figures/
  2. reports/vtp_behaviour_and_baselines_report.md
  3. reports/vtp_behaviour_and_baselines_report.html
  4. reports/vtp_behaviour_and_baselines_report.pdf (via Headless Chrome)

Includes built-in reconciliation assertions and automated SVG bounding-box / text-overlap
verification before writing final outputs.
"""

from __future__ import annotations

import html
import json
import math
import pathlib
import subprocess
import sys
import xml.etree.ElementTree as ET
from typing import Any

# ---------------------------------------------------------------------------
# Paths & Palette (FT / Economist Editorial Aesthetic — Colorblind-Safe)
# ---------------------------------------------------------------------------
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
REPORTS_DIR = REPO_ROOT / "reports"
DATA_DIR = REPORTS_DIR / "vtp_executive_report"
FIG_DIR = DATA_DIR / "figures"

SEC1_JSON = DATA_DIR / "sec1_metrics.json"
SEC2_JSON = DATA_DIR / "sec2_metrics.json"

MD_OUT = REPORTS_DIR / "vtp_behaviour_and_baselines_report.md"
HTML_OUT = REPORTS_DIR / "vtp_behaviour_and_baselines_report.html"
PDF_OUT = REPORTS_DIR / "vtp_behaviour_and_baselines_report.pdf"

CHROME_BIN = pathlib.Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# Colorblind-safe restrained palette
C_NAVY = "#1B365D"        # Primary dark navy
C_NAVY_MID = "#2B548B"    # Mid navy
C_TEAL = "#0D9488"        # Teal (controls, winners, secondary series)
C_TEAL_SOFT = "#CCFBF1"
C_AMBER = "#D97706"       # Burnt amber (Mode B, prices, C&I)
C_AMBER_SOFT = "#FEF3C7"
C_CRIMSON = "#DC2626"     # Crimson/coral (Mode A, payers, alerts, rebound)
C_CRIMSON_SOFT = "#FEE2E2"
C_PURPLE = "#6D28D9"      # Slate purple (Mode C, Octopus line)
C_PURPLE_SOFT = "#EDE9FE"
C_BLUE = "#2563EB"        # Steel blue (EDF line, active turn-down fill)
C_BLUE_SOFT = "#DBEAFE"
C_INK = "#0F172A"         # Near-black body ink
C_SUB = "#475569"         # Secondary slate
C_MUTED = "#64748B"       # Muted captions/axes
C_SLATE_LT = "#CBD5E1"    # Light slate bars (GMTR / neutral)
C_GRID = "#E2E8F0"        # Subtle gridlines
C_SURF = "#F8FAFC"        # Card surface
C_BG = "#FFFFFF"

FONT_SANS = "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


# ---------------------------------------------------------------------------
# SVG Drawing Helpers
# ---------------------------------------------------------------------------
class SvgCanvas:
    def __init__(self, width: int, height: int, title: str, subtitle: str) -> None:
        self.w = width
        self.h = height
        self.elems: list[str] = []
        self.defs: list[str] = []
        self.add_rect(0, 0, width, height, fill=C_BG)
        # Subtle top editorial rule
        self.add_rect(0, 0, width, 4, fill=C_NAVY)
        # Header title & subtitle
        self.add_text(28, 32, title, size=17.5, weight="700", fill=C_INK)
        self.add_text(28, 52, subtitle, size=12.0, weight="400", fill=C_SUB)
        self.add_line(28, 63, width - 28, 63, stroke=C_GRID, width=1.0)

    def add_def(self, raw: str) -> None:
        self.defs.append(raw)

    def add_raw(self, raw: str) -> None:
        self.elems.append(raw)

    def add_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: str = "none",
        stroke: str = "none",
        stroke_width: float = 1.0,
        rx: float = 0.0,
        opacity: float = 1.0,
    ) -> None:
        attrs = [
            f'x="{x:.2f}"',
            f'y="{y:.2f}"',
            f'width="{max(w, 0.0):.2f}"',
            f'height="{max(h, 0.0):.2f}"',
            f'fill="{fill}"',
        ]
        if stroke != "none":
            attrs.append(f'stroke="{stroke}" stroke-width="{stroke_width:.2f}"')
        if rx > 0:
            attrs.append(f'rx="{rx:.1f}"')
        if opacity < 1.0:
            attrs.append(f'opacity="{opacity:.2f}"')
        self.elems.append(f'<rect {" ".join(attrs)} />')

    def add_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        stroke: str = C_GRID,
        width: float = 1.0,
        dash: str = "",
        opacity: float = 1.0,
    ) -> None:
        attrs = [
            f'x1="{x1:.2f}"',
            f'y1="{y1:.2f}"',
            f'x2="{x2:.2f}"',
            f'y2="{y2:.2f}"',
            f'stroke="{stroke}"',
            f'stroke-width="{width:.2f}"',
        ]
        if dash:
            attrs.append(f'stroke-dasharray="{dash}"')
        if opacity < 1.0:
            attrs.append(f'opacity="{opacity:.2f}"')
        self.elems.append(f'<line {" ".join(attrs)} />')

    def add_polyline(
        self,
        pts: list[tuple[float, float]],
        stroke: str,
        width: float = 2.0,
        dash: str = "",
        opacity: float = 1.0,
    ) -> None:
        if len(pts) < 2:
            return
        pt_str = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
        attrs = [
            f'points="{pt_str}"',
            'fill="none"',
            f'stroke="{stroke}"',
            f'stroke-width="{width:.2f}"',
            'stroke-linejoin="round"',
            'stroke-linecap="round"',
        ]
        if dash:
            attrs.append(f'stroke-dasharray="{dash}"')
        if opacity < 1.0:
            attrs.append(f'opacity="{opacity:.2f}"')
        self.elems.append(f'<polyline {" ".join(attrs)} />')

    def add_polygon(
        self,
        pts: list[tuple[float, float]],
        fill: str,
        opacity: float = 1.0,
        stroke: str = "none",
    ) -> None:
        if len(pts) < 3:
            return
        pt_str = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
        attrs = [f'points="{pt_str}"', f'fill="{fill}"', f'opacity="{opacity:.2f}"']
        if stroke != "none":
            attrs.append(f'stroke="{stroke}"')
        self.elems.append(f'<polygon {" ".join(attrs)} />')

    def add_circle(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: str,
        stroke: str = C_BG,
        stroke_width: float = 1.2,
    ) -> None:
        self.elems.append(
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{stroke_width:.2f}" />'
        )

    def add_text(
        self,
        x: float,
        y: float,
        text: str,
        size: float = 11.5,
        weight: str = "400",
        fill: str = C_INK,
        anchor: str = "start",
        rotate: float = 0.0,
        italic: bool = False,
    ) -> None:
        style_parts = [f"font-family:{FONT_SANS}", f"font-size:{size:.1f}px", f"font-weight:{weight}"]
        if italic:
            style_parts.append("font-style:italic")
        attrs = [
            f'x="{x:.2f}"',
            f'y="{y:.2f}"',
            f'fill="{fill}"',
            f'text-anchor="{anchor}"',
            f'style="{";".join(style_parts)}"',
        ]
        if abs(rotate) > 1e-6:
            attrs.append(f'transform="rotate({rotate:.1f} {x:.2f} {y:.2f})"')
        self.elems.append(f'<text {" ".join(attrs)}>{esc(text)}</text>')

    def add_pill(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        text: str,
        bg: str,
        fg: str,
        border: str = "none",
        size: float = 11.0,
        weight: str = "600",
    ) -> None:
        self.add_rect(x, y, w, h, fill=bg, stroke=border, stroke_width=1.0, rx=4.0)
        self.add_text(x + w / 2.0, y + h / 2.0 + size * 0.35, text, size=size, weight=weight, fill=fg, anchor="middle")

    def render(self) -> str:
        defs_block = f"<defs>{''.join(self.defs)}</defs>" if self.defs else ""
        return (
            f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
            f'width="{self.w}" height="{self.h}">\n'
            f"{defs_block}\n"
            + "\n".join(self.elems)
            + "\n</svg>\n"
        )


def verify_svg_layout(svg_text: str, filename: str) -> dict[str, Any]:
    """Check every SVG for out-of-bounds text or overlapping text bounding boxes."""
    root = ET.fromstring(svg_text)
    w = float(root.attrib["width"])
    h = float(root.attrib["height"])
    boxes: list[tuple[str, float, float, float, float]] = []
    oob: list[str] = []

    for elem in root.iter():
        if not elem.tag.endswith("text"):
            continue
        txt = (elem.text or "").strip()
        if not txt:
            continue
        if "transform" in elem.attrib and "rotate(" in elem.attrib["transform"]:
            # Skip rotated y-axis titles from standard horizontal box collision
            continue
        x = float(elem.attrib["x"])
        y = float(elem.attrib["y"])
        anchor = elem.attrib.get("text-anchor", "start")
        style = elem.attrib.get("style", "")
        size = 11.5
        weight = "400"
        for part in style.split(";"):
            if part.startswith("font-size:"):
                size = float(part.split(":")[1].replace("px", ""))
            elif part.startswith("font-weight:"):
                weight = part.split(":")[1]
        # Approximate character width conservatively (Helvetica/Arial sans)
        cw = size * (0.56 if weight in ("700", "800") else 0.52)
        tw = len(txt) * cw
        th = size * 0.92
        if anchor == "middle":
            x1, x2 = x - tw / 2.0, x + tw / 2.0
        elif anchor == "end":
            x1, x2 = x - tw, x
        else:
            x1, x2 = x, x + tw
        y1, y2 = y - th * 0.82, y + th * 0.18
        if x1 < 2.0 or x2 > w - 2.0 or y1 < 2.0 or y2 > h - 2.0:
            oob.append(f"{txt!r} -> [{x1:.1f},{y1:.1f},{x2:.1f},{y2:.1f}]")
        boxes.append((txt, x1, y1, x2, y2))

    overlaps: list[str] = []
    for i in range(len(boxes)):
        t1, ax1, ay1, ax2, ay2 = boxes[i]
        for j in range(i + 1, len(boxes)):
            t2, bx1, by1, bx2, by2 = boxes[j]
            ox = min(ax2, bx2) - max(ax1, bx1)
            oy = min(ay2, by2) - max(ay1, by1)
            if ox > 2.0 and oy > 2.0:
                overlaps.append(f"{t1!r} vs {t2!r} (ox={ox:.1f}, oy={oy:.1f})")

    assert not oob, f"{filename} OOB text: {oob}"
    assert not overlaps, f"{filename} overlapping text: {overlaps}"
    return {"file": filename, "text_count": len(boxes), "oob": 0, "overlaps": 0}


# ---------------------------------------------------------------------------
# Figure 1: Scale, History & Actors
# ---------------------------------------------------------------------------
def make_fig1(s1: dict[str, Any]) -> str:
    f1 = s1["figure1_scale_history_actors"]
    timeline = f1["monthly_timeline_p511_split"]
    shares = f1["vtp_shares_56d_settled"]

    svg = SvgCanvas(
        1120,
        475,
        "Figure 1: P415 Compensation Reached £122M/yr After P511 — 97% Driven by Domestic EV Aggregators",
        "Left: Daily P415 compensation (£k/day & annualised £M/yr), Nov 2024–Dec 2026 (Dec 1–10 provisional II). Right: VTP share over 56 settled days (Oct 1–Nov 25).",
    )
    svg.add_def(
        '<pattern id="hatchII" width="6" height="6" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">'
        '<line x1="0" y1="0" x2="0" y2="6" stroke="#FFFFFF" stroke-width="2.2" opacity="0.55" />'
        "</pattern>"
    )

    # Panel headers
    svg.add_text(30, 86, "A. Monthly P415 Spend & P511 Structural Break", size=13.5, weight="700", fill=C_NAVY)
    svg.add_text(690, 86, "B. VTP Market Share (56d Settled: £18.64M)", size=13.5, weight="700", fill=C_NAVY)

    # --- Panel A: Stacked Bar Chart ---
    px1, px2 = 66, 608
    py1, py2 = 122, 408
    ymax = 580.0  # £k/day (≈ £212M/yr)

    # Legend for Panel A (horizontal above bars)
    leg_items = [
        (30, C_NAVY, "EV-5 Domestic Suppliers"),
        (195, C_TEAL, "Other Suppliers"),
        (318, C_SLATE_LT, "GMTR (Large Gen — removed by P511)"),
    ]
    for lx, col, lbl in leg_items:
        svg.add_rect(lx, 96, 11, 11, fill=col, stroke=C_MUTED if col == C_SLATE_LT else "none", stroke_width=0.6, rx=2)
        svg.add_text(lx + 16, 105.5, lbl, size=10.5, weight="600", fill=C_SUB)

    def y_pos(val: float) -> float:
        return py2 - (val / ymax) * (py2 - py1)

    # Gridlines & Left/Right axes
    for tick in (0, 100, 200, 300, 400, 500):
        yy = y_pos(tick)
        svg.add_line(px1, yy, px2, yy, stroke=C_GRID if tick > 0 else C_MUTED, width=1.0)
        svg.add_text(px1 - 8, yy + 4, f"£{tick}k", size=10.5, fill=C_MUTED, anchor="end")

    # Right axis: Annualised £M/yr (0, 50, 100, 150, 200)
    for m_tick in (0, 50, 100, 150, 200):
        k_equiv = (m_tick * 1000.0) / 365.0
        yy = y_pos(k_equiv)
        svg.add_line(px2, yy, px2 + 5, yy, stroke=C_MUTED, width=1.0)
        svg.add_text(px2 + 9, yy + 4, f"£{m_tick}M/yr", size=10.0, fill=C_SUB, anchor="start")

    svg.add_text(18, (py1 + py2) / 2.0, "Daily P415 Spend (£k/day)", size=11.0, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

    n_bars = len(timeline)
    step = (px2 - px1) / n_bars
    bw = step * 0.72

    p511_x = 0.0
    i127_x = 0.0
    for idx, row in enumerate(timeline):
        cx = px1 + (idx + 0.5) * step
        bx = cx - bw / 2.0
        ev5 = max(0.0, float(row["stack_ev5_k_day"]))
        oth = max(0.0, float(row["stack_other_k_day"]))
        gmtr = max(0.0, float(row["stack_gmtr_k_day"]))

        y_ev5 = y_pos(ev5)
        y_oth = y_pos(ev5 + oth)
        y_top = y_pos(ev5 + oth + gmtr)

        if ev5 > 0.1:
            svg.add_rect(bx, y_ev5, bw, py2 - y_ev5, fill=C_NAVY)
        if oth > 0.1:
            svg.add_rect(bx, y_oth, bw, y_ev5 - y_oth, fill=C_TEAL)
        if gmtr > 0.1:
            svg.add_rect(bx, y_top, bw, y_oth - y_top, fill=C_SLATE_LT, stroke="#94A3B8", stroke_width=0.5)

        if row.get("is_partial_ii"):
            svg.add_rect(bx, y_top, bw, py2 - y_top, fill="url(#hatchII)", stroke=C_NAVY, stroke_width=0.8)

        lbl = row["label"]
        if lbl == "Aug 24-31 (Post-P511)":
            p511_x = bx - 2.0
        if lbl == "2026-11":
            i127_x = bx - 2.0

        # Crisp x-axis ticks (quarterly + key months)
        tick_map = {
            "2024-11": "Nov 24",
            "2025-03": "Mar 25",
            "2025-07": "Jul 25",
            "2025-11": "Nov 25",
            "2026-03": "Mar 26",
            "2026-07": "Jul 26",
            "2026-10": "Oct",
            "2026-12": "Dec*",
        }
        if lbl in tick_map:
            svg.add_line(cx, py2, cx, py2 + 4, stroke=C_MUTED, width=1.0)
            svg.add_text(cx, py2 + 17, tick_map[lbl], size=10.0, fill=C_SUB, anchor="middle")

    # Vertical markers: P511 (24 Aug) and Issue 127 (30 Oct) — placed in pure white space
    svg.add_line(p511_x, py1 + 2, p511_x, py2, stroke=C_CRIMSON, width=1.6, dash="4,3")
    svg.add_text(p511_x - 6, py1 + 11, "P511 (24 Aug)", size=10.4, weight="700", fill=C_CRIMSON, anchor="end")
    svg.add_text(p511_x - 6, py1 + 24, "GMTR out (−40% vol)", size=9.6, fill=C_CRIMSON, anchor="end")

    svg.add_line(i127_x, y_pos(475), i127_x, py2, stroke=C_AMBER, width=1.6, dash="4,3")
    svg.add_text(i127_x + 4, y_pos(462), "Issue 127", size=10.0, weight="700", fill=C_AMBER, anchor="start")
    svg.add_text(i127_x + 4, y_pos(435), "(30 Oct)", size=9.4, weight="600", fill=C_AMBER, anchor="start")

    # Highlight Nov & Dec* note
    svg.add_text(px1, py2 + 36, "*Dec 1–10 (2026-12) is provisional II data (£373k/d avg; Dec 7–10 peak £454k/d). Nov includes 5 II days.", size=9.8, fill=C_MUTED, italic=True)

    # --- Panel B: Horizontal Bar Chart of VTP Market Share (56d Settled) ---
    # Aggregate top 6 + Others (6)
    top6 = shares[:6]
    others = shares[6:]
    others_gbp = sum(r["comp_gbp"] for r in others)
    others_share = sum(r["share_pct"] for r in others)

    bar_rows = []
    name_map = {
        "AXLEENER": "Axle Energy",
        "REFLEXI": "Reflexi",
        "LONDELEC": "EDF (LONDELEC)",
        "POWONTEC": "Joulen (POWONTEC)",
        "PWRVERSE": "Powerverse",
        "ZENOBER1": "Zenobe",
    }
    for r in top6:
        bar_rows.append(
            {
                "label": name_map.get(r["party_id"], r["friendly_name"]),
                "share": float(r["share_pct"]),
                "gbp_m": float(r["comp_gbp"]) / 1e6,
                "cls": r["classification"],
                "hrs": f"{r['avg_active_hours_per_day']:.0f}h/d" if r["avg_active_hours_per_day"] >= 1 else "",
            }
        )
    bar_rows.append(
        {
            "label": f"Others ({len(others)} VTPs)",
            "share": others_share,
            "gbp_m": others_gbp / 1e6,
            "cls": "Mixed",
            "hrs": "",
        }
    )

    # Legend for Panel B
    svg.add_rect(690, 96, 11, 11, fill=C_NAVY, rx=2)
    svg.add_text(706, 105.5, f"Domestic EV ({f1['concentration_56d']['domestic_ev_share_pct']:.1f}%)", size=10.5, weight="600", fill=C_SUB)
    svg.add_rect(858, 96, 11, 11, fill=C_AMBER, rx=2)
    svg.add_text(874, 105.5, f"C&I / Fleet ({f1['concentration_56d']['ci_fleet_share_pct']:.1f}%)", size=10.5, weight="600", fill=C_SUB)

    bx1, bx2 = 815, 1018
    by1, by2 = 132, 386
    row_h = (by2 - by1) / len(bar_rows)
    bar_thick = 22.0
    max_share = 62.0

    # Vertical gridlines for Panel B
    for st in (0, 20, 40, 60):
        xx = bx1 + (st / max_share) * (bx2 - bx1)
        svg.add_line(xx, by1 - 6, xx, by2 + 4, stroke=C_GRID if st > 0 else C_MUTED, width=1.0)
        svg.add_text(xx, by2 + 18, f"{st}%", size=10.0, fill=C_MUTED, anchor="middle")

    for i, item in enumerate(bar_rows):
        yc = by1 + (i + 0.5) * row_h
        bw_val = max(2.0, (item["share"] / max_share) * (bx2 - bx1))
        if item["cls"] == "Domestic EV":
            col = C_NAVY
        elif item["cls"] == "C&I / Fleet":
            col = C_AMBER
        else:
            col = C_MUTED
        svg.add_text(bx1 - 8, yc + 4, item["label"], size=11.0, weight="600" if i < 3 else "400", fill=C_INK, anchor="end")
        svg.add_rect(bx1, yc - bar_thick / 2.0, bw_val, bar_thick, fill=col, rx=3.0)
        val_lbl = f"{item['share']:.1f}% (£{item['gbp_m']:.2f}M)" if item["gbp_m"] < 1.0 else f"{item['share']:.1f}% (£{item['gbp_m']:.1f}M)"
        svg.add_text(bx1 + bw_val + 6, yc + 4, val_lbl, size=10.2, weight="700" if i < 3 else "500", fill=C_INK, anchor="start")

    # Summary pill below Panel B
    svg.add_pill(
        690,
        420,
        402,
        34,
        f"Top 2 VTPs = {f1['concentration_56d']['top2_share_pct']:.1f}%  |  Top 4 = {f1['concentration_56d']['top4_share_pct']:.1f}%  |  98.8% one-sided turn-down",
        bg=C_SURF,
        fg=C_NAVY,
        border=C_GRID,
        size=10.5,
        weight="700",
    )

    return svg.render()


# ---------------------------------------------------------------------------
# Figure 2: Clockwork Timing & Retail EV Tariff-Clock Fingerprint
# ---------------------------------------------------------------------------
def make_fig2(s1: dict[str, Any]) -> str:
    f2 = s1["figure2_clockwork_timing_and_tariff_clocks"]
    diurnal = f2["diurnal_48sp_56d"]
    peaks = f2["peaks_56d"]
    blocks = {b["window"]: b for b in f2["intraday_blocks_56d"]}
    fp = f2["tariff_clock_fingerprint_axleener_56d"]["series_2200_to_0630"]

    svg = SvgCanvas(
        1120,
        480,
        "Figure 2: VTPs Follow Retail EV Tariff Timers — Peaking 2.5 Hours After GB Demand & Prices",
        "56 settled days (Oct 1–Nov 25). Left: 24-hour VTP turn-down vs GB demand & price (MPJ). Right: AXLEENER stepping at each supplier's EV tariff clock.",
    )

    svg.add_text(30, 86, "A. 24-Hour Profile: VTP Turn-Down vs Grid Peak", size=13.5, weight="700", fill=C_NAVY)
    svg.add_text(618, 86, "B. Retail EV Tariff-Clock Fingerprint (AXLEENER)", size=13.5, weight="700", fill=C_NAVY)

    # --- Panel A ---
    px1, px2 = 64, 526
    py1, py2 = 128, 410
    mw_max = 420.0

    # Legend Panel A
    svg.add_rect(30, 97, 14, 10, fill=C_NAVY, opacity=0.85, rx=2)
    svg.add_text(49, 106, "VTP Turn-Down (MW, left)", size=10.3, weight="600", fill=C_NAVY)
    svg.add_line(208, 102, 226, 102, stroke=C_TEAL, width=2.2, dash="5,3")
    svg.add_text(231, 106, "GB Demand (% peak, right)", size=10.3, weight="600", fill=C_TEAL)
    svg.add_line(392, 102, 410, 102, stroke=C_AMBER, width=2.2)
    svg.add_text(415, 106, "Price MPJ (% peak, right)", size=10.3, weight="600", fill=C_AMBER)

    def x_sp(sp_idx: int) -> float:
        return px1 + (sp_idx / 47.0) * (px2 - px1)

    def y_mw(mw: float) -> float:
        return py2 - (mw / mw_max) * (py2 - py1)

    # Right axis: 50% to 105% of daily peak
    pct_min, pct_max = 45.0, 108.0

    def y_pct(p: float) -> float:
        return py2 - ((p - pct_min) / (pct_max - pct_min)) * (py2 - py1)

    # Shaded windows: 00:00–05:30 (SP 1..11, idx 0..10) & 20:00–23:30 (SP 41..47, idx 40..46)
    off_x2 = x_sp(11)
    svg.add_rect(px1, py1, off_x2 - px1, py2 - py1, fill="#F1F5F9", opacity=0.9)
    svg.add_text((px1 + off_x2) / 2.0, py2 - 14, f"Off-peak: {blocks['00:00-05:30']['share_pct']:.1f}%", size=9.8, weight="700", fill=C_SUB, anchor="middle")

    late_x1 = x_sp(40)
    late_x2 = x_sp(47)
    svg.add_rect(late_x1, py1, late_x2 - late_x1, py2 - py1, fill=C_CRIMSON_SOFT, opacity=0.65)
    svg.add_text((late_x1 + late_x2) / 2.0 - 4, py2 - 36, "20–23:30:", size=9.4, weight="700", fill=C_CRIMSON, anchor="middle")
    svg.add_text((late_x1 + late_x2) / 2.0 - 4, py2 - 23, f"{blocks['20:00-23:30']['share_pct']:.1f}%", size=9.8, weight="700", fill=C_CRIMSON, anchor="middle")

    # Gridlines & Left axis
    for tick in (0, 100, 200, 300, 400):
        yy = y_mw(tick)
        svg.add_line(px1, yy, px2, yy, stroke=C_GRID if tick > 0 else C_MUTED, width=1.0)
        svg.add_text(px1 - 7, yy + 4, f"{tick}", size=10.2, fill=C_MUTED, anchor="end")
    svg.add_text(20, (py1 + py2) / 2.0, "VTP Turn-Down (MW)", size=10.8, weight="600", fill=C_NAVY, anchor="middle", rotate=-90)

    # Right axis ticks (% of peak)
    for pt in (50, 75, 100):
        yy = y_pct(pt)
        svg.add_line(px2, yy, px2 + 4, yy, stroke=C_MUTED, width=1.0)
        svg.add_text(px2 + 8, yy + 4, f"{pt}%", size=10.0, fill=C_SUB, anchor="start")

    # Plot curves
    max_dem = max(r["gb_demand_gw"] for r in diurnal)
    max_mpj = max(r["mpj_gbp_mwh"] for r in diurnal)

    vtp_pts = [(x_sp(i), y_mw(r["vtp_pos_mw"])) for i, r in enumerate(diurnal)]
    dem_pts = [(x_sp(i), y_pct(100.0 * r["gb_demand_gw"] / max_dem)) for i, r in enumerate(diurnal)]
    mpj_pts = [(x_sp(i), y_pct(100.0 * r["mpj_gbp_mwh"] / max_mpj)) for i, r in enumerate(diurnal)]

    # Area under VTP turn-down
    svg.add_polygon([(px1, py2)] + vtp_pts + [(px2, py2)], fill=C_BLUE_SOFT, opacity=0.65)
    svg.add_polyline(dem_pts, stroke=C_TEAL, width=2.1, dash="5,3")
    svg.add_polyline(mpj_pts, stroke=C_AMBER, width=2.1)
    svg.add_polyline(vtp_pts, stroke=C_NAVY, width=2.7)

    # Peak dots & crisp non-overlapping annotations
    p_mpj_idx = peaks["mpj"]["sp"] - 1
    p_dem_idx = peaks["gb_demand"]["sp"] - 1
    p_vtp_idx = peaks["vtp_turn_down"]["sp"] - 1

    svg.add_circle(*mpj_pts[p_mpj_idx], 4.2, fill=C_AMBER)
    svg.add_circle(*dem_pts[p_dem_idx], 4.2, fill=C_TEAL)
    svg.add_circle(*vtp_pts[p_vtp_idx], 4.6, fill=C_NAVY)

    # Peak callouts carefully spaced in clean white space
    svg.add_text(mpj_pts[p_mpj_idx][0] - 28, mpj_pts[p_mpj_idx][1] - 8, f"MPJ peak 17:30 (£{peaks['mpj']['gbp_mwh']:.0f})", size=9.8, weight="700", fill=C_AMBER, anchor="end")
    svg.add_text(dem_pts[p_dem_idx][0] - 46, dem_pts[p_dem_idx][1] + 22, f"Demand peak 18:00 ({peaks['gb_demand']['gw']:.1f} GW)", size=9.8, weight="700", fill=C_TEAL, anchor="end")
    svg.add_text(px2 + 2, vtp_pts[p_vtp_idx][1] - 22, f"VTP peak 20:30 ({peaks['vtp_turn_down']['mw']:.0f} MW)", size=10.0, weight="700", fill=C_NAVY, anchor="end")

    # X-axis ticks Panel A
    for sp_idx, lbl in ((0, "00:00"), (11, "05:30"), (24, "12:00"), (36, "18:00"), (41, "20:30"), (47, "23:30")):
        xx = x_sp(sp_idx)
        svg.add_line(xx, py2, xx, py2 + 4, stroke=C_MUTED, width=1.0)
        svg.add_text(xx, py2 + 17, lbl, size=10.0, fill=C_SUB, anchor="middle")

    svg.add_text(px1, py2 + 37, f"Weekday: {f2['weekday_vs_weekend_56d']['weekday_avg_mwh_day']:,.0f} MWh/d  |  Weekend: {f2['weekday_vs_weekend_56d']['weekend_avg_mwh_day']:,.0f} MWh/d ({f2['weekday_vs_weekend_56d']['weekend_vs_weekday_pct']:+.1f}%)", size=10.0, fill=C_SUB)

    # --- Panel B: Tariff-Clock Fingerprint (22:00 -> 06:30) ---
    qx1, qx2 = 648, 1088
    qy1, qy2 = 128, 410

    # Legend Panel B
    fp_series = [
        ("LENCO_pct", "EDF (23:00–06:00)", C_BLUE),
        ("MERCURY_pct", "Octopus (23:30–05:30)", C_PURPLE),
        ("NITTWO01_pct", "E.ON Next (00:00–06:00)", C_CRIMSON),
        ("BRITGAS_pct", "British Gas (00:00–05:00)", C_TEAL),
    ]
    leg_b = [
        (618, C_BLUE, "EDF (23:00)"),
        (718, C_PURPLE, "Octopus (23:30)"),
        (838, C_CRIMSON, "E.ON (00:00)"),
        (945, C_TEAL, "British Gas (05:00 on)"),
    ]
    for lx, col, lbl in leg_b:
        svg.add_line(lx, 102, lx + 14, 102, stroke=col, width=2.6)
        svg.add_text(lx + 19, 106, lbl, size=10.0, weight="600", fill=col)

    def x_fp(i: int) -> float:
        return qx1 + (i / (len(fp) - 1)) * (qx2 - qx1)

    def y_fp(val: float) -> float:
        return qy2 - (val / 100.0) * (qy2 - qy1)

    # Gridlines & Y-axis Panel B
    for tick in (0, 25, 50, 75, 100):
        yy = y_fp(tick)
        svg.add_line(qx1, yy, qx2, yy, stroke=C_GRID if tick > 0 else C_MUTED, width=1.0)
        svg.add_text(qx1 - 7, yy + 4, f"{tick}%", size=10.0, fill=C_MUTED, anchor="end")
    svg.add_text(603, (qy1 + qy2) / 2.0, "% of Supplier Peak SP", size=10.5, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

    # Vertical dashed lines for tariff transitions
    # Indices in fp: 0=22:00, 1=22:30, 2=23:00(EDF), 3=23:30(Oct), 4=00:00(E.ON), ..., 14=05:00(BG), 15=05:30(Oct), 16=06:00(E.ON/EDF)
    for tidx, tcol in ((2, C_BLUE), (3, C_PURPLE), (4, C_CRIMSON), (14, C_TEAL), (15, C_PURPLE), (16, C_CRIMSON)):
        xx = x_fp(tidx)
        svg.add_line(xx, qy1 + 18, xx, qy2, stroke=tcol, width=1.0, dash="2,3", opacity=0.55)

    # Draw 4 supplier lines
    for key, _, col in fp_series:
        pts = [(x_fp(i), y_fp(r[key])) for i, r in enumerate(fp)]
        svg.add_polyline(pts, stroke=col, width=2.4)
        for pt in pts:
            svg.add_circle(pt[0], pt[1], 3.0, fill=col, stroke=C_BG, stroke_width=0.9)

    # Clean non-overlapping transition callouts in open white space
    svg.add_text(x_fp(2) + 5, qy1 + 12, "23:00 EDF off", size=9.6, weight="700", fill=C_BLUE, anchor="start")
    svg.add_text(x_fp(3) + 5, qy1 + 27, "23:30 Oct off", size=9.6, weight="700", fill=C_PURPLE, anchor="start")
    svg.add_text(x_fp(4) + 6, qy1 + 42, "00:00 E.ON off", size=9.6, weight="700", fill=C_CRIMSON, anchor="start")

    svg.add_text(x_fp(13.2), qy1 + 115, "05:00 BG on", size=9.6, weight="700", fill=C_TEAL, anchor="end")
    svg.add_text(x_fp(13.2), qy1 + 135, "05:30 Oct on", size=9.6, weight="700", fill=C_PURPLE, anchor="end")
    svg.add_text(x_fp(13.2), qy1 + 155, "06:00 E.ON on", size=9.6, weight="700", fill=C_CRIMSON, anchor="end")

    # Overnight zero floor callout
    svg.add_pill(x_fp(6.2), qy2 - 42, 130, 26, "01:00–04:30: ~0% active", bg=C_SURF, fg=C_SUB, border=C_GRID, size=9.8, weight="600")

    # X-axis labels Panel B (hourly even indices so 06:00 and 06:30 never collide)
    for i, r in enumerate(fp):
        if i % 2 == 0:
            xx = x_fp(i)
            svg.add_line(xx, qy2, xx, qy2 + 4, stroke=C_MUTED, width=1.0)
            svg.add_text(xx, qy2 + 17, r["time"], size=9.8, fill=C_SUB, anchor="middle")

    svg.add_text(qx1, qy2 + 37, "Exact 30-minute steps match each supplier's published retail EV off-peak timer.", size=10.0, fill=C_SUB, italic=True)

    return svg.render()


# ---------------------------------------------------------------------------
# Figure 3: Market Price Floor, EMN Tight Margins & Scottish Wind Clash
# ---------------------------------------------------------------------------
def make_fig3(s1: dict[str, Any]) -> str:
    f3 = s1["figure3_system_and_market_reaction"]
    pa = f3["panel_a_price_floor_56d"]
    pb = f3["panel_b_and_c_boa_emn_scotland_31d"]
    bins = pa["daytime_sp12_32_by_mpj_bin"]
    cond = pa["system_market_conditions_56d"]
    emn = pb["emn_vs_normal_weekdays"]
    scot = pb["scottish_bottleneck_clash"]

    svg = SvgCanvas(
        1120,
        490,
        "Figure 3: Unmoved by Prices Above £50/MWh, Tight-Margin Warnings, or Scottish Wind Constraints",
        "Panel A: Daytime VTP MW across wholesale price bands (56d settled). Panels B & C: System stress & Scottish wind curtailment (31d BOA window, Oct 6 & Nov 1–30).",
    )

    # Panel Titles (3 spacious columns)
    svg.add_text(28, 86, "A. Daytime Turn-Down vs Wholesale Price", size=13.0, weight="700", fill=C_NAVY)
    svg.add_text(452, 86, "B. Tight-Margin Days (6 EMNs vs Normal)", size=13.0, weight="700", fill=C_NAVY)
    svg.add_text(786, 86, "C. Scottish Turn-Down vs Wind Curtailment", size=13.0, weight="700", fill=C_NAVY)

    # Subtle vertical panel dividers
    svg.add_line(432, 74, 432, 468, stroke=C_GRID, width=1.0)
    svg.add_line(766, 74, 766, 468, stroke=C_GRID, width=1.0)

    # --- Panel A: Daytime MW across MPJ bins ---
    ax1, ax2 = 66, 412
    ay1, ay2 = 126, 376
    ymax_a = 120.0

    def ya(v: float) -> float:
        return ay2 - (v / ymax_a) * (ay2 - ay1)

    for tick in (0, 30, 60, 90, 120):
        yy = ya(tick)
        svg.add_line(ax1, yy, ax2, yy, stroke=C_GRID if tick > 0 else C_MUTED, width=1.0)
        svg.add_text(ax1 - 7, yy + 4, f"{tick}", size=10.0, fill=C_MUTED, anchor="end")
    svg.add_text(20, (ay1 + ay2) / 2.0, "Avg Daytime MW (05:30–16:00)", size=10.5, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

    bin_labels = ["<£50", "£50–106", "£106–150", "£150–200", "£200–250", ">£250"]
    step_a = (ax2 - ax1) / len(bins)
    bw_a = step_a * 0.62

    # Flat plateau band across £50-£250 (text cleanly right of red SSC line & clear of >£250 bar)
    plat_y = ya(88.4)
    svg.add_line(ax1 + step_a * 1.0, plat_y, ax1 + step_a * 5.0, plat_y, stroke=C_NAVY, width=1.3, dash="4,3", opacity=0.7)
    svg.add_text(ax1 + step_a * 3.65, plat_y - 34, "Flat ~88 MW plateau (>£50)", size=9.8, weight="700", fill=C_NAVY, anchor="middle")

    for i, row in enumerate(bins):
        cx = ax1 + (i + 0.5) * step_a
        val = float(row["all_vtp_avg_mw"])
        yy = ya(val)
        col = C_AMBER if i < 2 else C_NAVY
        svg.add_rect(cx - bw_a / 2.0, yy, bw_a, ay2 - yy, fill=col, rx=3.0)
        svg.add_text(cx, yy - 6, f"{val:.0f}", size=10.2, weight="700", fill=col, anchor="middle")
        svg.add_text(cx, ay2 + 16, bin_labels[i], size=9.6, fill=C_SUB, anchor="middle")
        svg.add_text(cx, ay2 + 29, f"n={row['sp_count']}", size=8.8, fill=C_MUTED, anchor="middle")

    # SSC £106.47 divider line between bin 1 (£50-106) and bin 2 (£106-150)
    ssc_x = ax1 + 2.0 * step_a
    svg.add_line(ssc_x, ay1 - 4, ssc_x, ay2, stroke=C_CRIMSON, width=1.7, dash="4,3")
    svg.add_text(ssc_x - 4, ay1 + 8, "SSC £106.47", size=10.0, weight="700", fill=C_CRIMSON, anchor="end")

    # Callout pill below Panel A
    svg.add_pill(
        28,
        420,
        388,
        44,
        f"{cond['niv_long_lt_0']['share_of_pos_qcv_pct']:.1f}% (£{cond['niv_long_lt_0']['comp_m_gbp']:.2f}M) on surplus grid (NIV < 0)  |  ~5.2% at MPJ < SSC",
        bg=C_SURF,
        fg=C_INK,
        border=C_GRID,
        size=9.9,
        weight="600",
    )

    # --- Panel B: EMN Tight-Margin Warning Days vs Normal Weekdays ---
    bx1, bx2 = 486, 742
    by1, by2 = 126, 376
    # Y-range: -30% to +120%
    ymin_b, ymax_b = -30.0, 120.0

    def yb(v: float) -> float:
        return by2 - ((v - ymin_b) / (ymax_b - ymin_b)) * (by2 - by1)

    for tick in (-20, 0, 20, 40, 60, 80, 100):
        yy = yb(tick)
        svg.add_line(bx1, yy, bx2, yy, stroke=C_INK if tick == 0 else C_GRID, width=1.3 if tick == 0 else 1.0)
        svg.add_text(bx1 - 7, yy + 4, f"{tick:+d}%" if tick != 0 else "0%", size=9.8, fill=C_MUTED, anchor="end")

    y0 = yb(0.0)
    # Two prominent bars: NESO BM Offers (+95.9%) vs VTP P415 (-8.0%)
    neso_pct = float(emn["neso_offers_emn_vs_normal_pct"])
    vtp_pct = float(emn["vtp_emn_vs_normal_pct"])

    bar_w_b = 74.0
    c1 = bx1 + 72.0
    c2 = bx1 + 188.0

    # NESO bar
    y_neso = yb(neso_pct)
    svg.add_rect(c1 - bar_w_b / 2.0, y_neso, bar_w_b, y0 - y_neso, fill=C_TEAL, rx=4.0)
    svg.add_text(c1, y_neso - 8, f"+{neso_pct:.1f}%", size=13.0, weight="700", fill=C_TEAL, anchor="middle")
    svg.add_text(c1, y0 + 18, "NESO Offers", size=10.8, weight="700", fill=C_INK, anchor="middle")
    svg.add_text(c1, y0 + 32, f"{emn['normal_neso_offers_mwh_day']/1e3:.1f}→{emn['emn_neso_offers_mwh_day']/1e3:.1f} GWh/d", size=9.4, fill=C_SUB, anchor="middle")

    # VTP bar (negative)
    y_vtp = yb(vtp_pct)
    svg.add_rect(c2 - bar_w_b / 2.0, y0, bar_w_b, y_vtp - y0, fill=C_CRIMSON, rx=4.0)
    svg.add_text(c2, y_vtp + 16, f"{vtp_pct:+.1f}%", size=13.0, weight="700", fill=C_CRIMSON, anchor="middle")
    svg.add_text(c2, y0 - 24, "VTP P415", size=10.8, weight="700", fill=C_INK, anchor="middle")
    svg.add_text(c2, y0 - 10, f"{emn['normal_vtp_qcv_mwh_day']/1e3:.2f}→{emn['emn_vtp_qcv_mwh_day']/1e3:.2f} GWh/d", size=9.4, fill=C_SUB, anchor="middle")

    # Extra context at top right of Panel B
    svg.add_text(c2, ay1 + 14, "Constraint EMNs (4d):", size=9.5, weight="600", fill=C_SUB, anchor="middle")
    svg.add_text(c2, ay1 + 28, "Offers +146% | VTP −6%", size=9.5, weight="700", fill=C_NAVY, anchor="middle")

    svg.add_pill(
        452,
        420,
        296,
        44,
        f"Within-SP correlation with NESO offers: r = {pb['market_correlations_qcv']['offer_mwh']['within_sp_r']:+.3f}",
        bg=C_SURF,
        fg=C_INK,
        border=C_GRID,
        size=10.0,
        weight="600",
    )

    # --- Panel C: Scottish Bottleneck Clash (10.4 GWh total) ---
    cx1, cx2 = 815, 1085
    cy1, cy2 = 126, 376

    tot_sc = float(scot["full_window_scotland_vtp_mwh"]) / 1e3  # 10.38 GWh
    opp_sc = float(scot["opposing_curtailment_mwh"]) / 1e3      # 5.53 GWh
    non_sc = tot_sc - opp_sc                                    # 4.85 GWh
    opp_pct = float(scot["opposing_curtailment_share_of_scotland_pct"])
    non_pct = 100.0 - opp_pct

    # Clean single tall stacked column on left of Panel C + callout cards on right
    col_x = 816.0
    col_w = 88.0
    col_y1, col_y2 = 148.0, 368.0
    col_h = col_y2 - col_y1
    h_opp = col_h * (opp_pct / 100.0)
    h_non = col_h - h_opp

    svg.add_text(col_x + col_w / 2.0, col_y1 - 10, f"Total: {tot_sc:.1f} GWh", size=11.0, weight="700", fill=C_NAVY, anchor="middle")
    # Top segment: non-curtailment
    svg.add_rect(col_x, col_y1, col_w, h_non, fill=C_SLATE_LT, stroke="#94A3B8", stroke_width=0.8)
    svg.add_text(col_x + col_w / 2.0, col_y1 + h_non / 2.0 + 4, f"{non_pct:.1f}%", size=12.5, weight="700", fill=C_SUB, anchor="middle")
    # Bottom segment: opposing wind curtailment
    svg.add_rect(col_x, col_y1 + h_non, col_w, h_opp, fill=C_CRIMSON)
    svg.add_text(col_x + col_w / 2.0, col_y1 + h_non + h_opp / 2.0 + 5, f"{opp_pct:.1f}%", size=14.0, weight="700", fill=C_BG, anchor="middle")

    # Right explanatory blocks in Panel C
    rx = 922.0
    svg.add_rect(rx, 152, 168, 72, fill=C_SURF, stroke=C_GRID, rx=5)
    svg.add_text(rx + 10, 172, "No Active Curtailment", size=10.5, weight="700", fill=C_SUB)
    svg.add_text(rx + 10, 190, f"{non_sc:.1f} GWh ({non_pct:.1f}%)", size=11.5, weight="700", fill=C_INK)
    svg.add_text(rx + 10, 208, "Scottish GSPs N & P", size=9.6, fill=C_MUTED)

    svg.add_rect(rx, 240, 168, 126, fill=C_CRIMSON_SOFT, stroke=C_CRIMSON, stroke_width=1.2, rx=5)
    svg.add_text(rx + 10, 260, "Opposing Wind Curtailment", size=10.5, weight="700", fill=C_CRIMSON)
    svg.add_text(rx + 10, 281, f"{opp_sc:.1f} GWh / £{scot['opposing_curtailment_comp_gbp']/1e3:.0f}k", size=12.0, weight="700", fill=C_INK)
    svg.add_text(rx + 10, 300, f"Across {scot['opposing_curtailment_sps']} half-hours", size=9.8, fill=C_SUB)
    svg.add_text(rx + 10, 319, "VTPs cut Scottish demand", size=9.6, fill=C_SUB)
    svg.add_text(rx + 10, 334, "while NESO paid wind", size=9.6, fill=C_SUB)
    svg.add_text(rx + 10, 349, "farms to switch off.", size=9.6, fill=C_SUB)

    nov24_pct = 100.0 * scot["nov24_27_opposing_curtailment_mwh"] / scot["nov24_27_scotland_vtp_mwh"]
    svg.add_pill(
        786,
        420,
        306,
        44,
        f"Nov 24–27 constraint crisis: {nov24_pct:.0f}% ({scot['nov24_27_opposing_curtailment_mwh']:.0f} MWh) clashed",
        bg=C_SURF,
        fg=C_CRIMSON,
        border=C_CRIMSON_SOFT,
        size=10.0,
        weight="700",
    )

    return svg.render()


# ---------------------------------------------------------------------------
# Figure 4: Direct Falsification — Sat 10 Oct Pause & Inactive Error (WAPE)
# ---------------------------------------------------------------------------
def make_fig4(s2: dict[str, Any]) -> str:
    f4 = s2["figure_4_falsification"]
    o10 = f4["oct10_natural_experiment"]
    sp_ser = o10["sp_series"]
    ia = f4["inactive_accuracy_56d"]

    svg = SvgCanvas(
        1120,
        485,
        "Figure 4: The Smoking Gun — Demand Stays Flat When VTPs Pause; Inactive Baselines Miss by 169%–189%",
        "Left: Sat 10 Oct 2026 zero-PV AXLE001 (SEV baseline vs actual load QM) during 10:00–16:00 pause. Right: 56-day truly inactive baseline error (WAPE %).",
    )

    svg.add_text(30, 86, "A. Sat 10 Oct Pause (Zero-PV AXLE001, 14 SBMUs)", size=13.5, weight="700", fill=C_NAVY)
    svg.add_text(612, 86, "B. Truly Inactive Baseline Error (56d WAPE %)", size=13.5, weight="700", fill=C_NAVY)

    # --- Panel A: Sat 10 Oct 24h profile ---
    px1, px2 = 64, 558
    py1, py2 = 128, 412
    ymax_a = 185.0

    # Legend Panel A
    svg.add_line(30, 102, 48, 102, stroke=C_CRIMSON, width=2.4, dash="6,3")
    svg.add_text(53, 106, "SEV Baseline (MW)", size=10.3, weight="700", fill=C_CRIMSON)
    svg.add_line(186, 102, 204, 102, stroke=C_NAVY, width=2.6)
    svg.add_text(209, 106, "Actual Load QM (MW)", size=10.3, weight="700", fill=C_NAVY)
    svg.add_line(348, 102, 366, 102, stroke=C_MUTED, width=1.6, dash="2,3")
    svg.add_text(371, 106, "Active Sats Oct 3 & 17 QM", size=10.0, fill=C_SUB)

    def xa(idx: int) -> float:
        return px1 + (idx / 47.0) * (px2 - px1)

    def ya(v: float) -> float:
        return py2 - (v / ymax_a) * (py2 - py1)

    # Shaded pause window SP 21-32 (indices 20..31 -> span 20..32)
    p_x1 = xa(20)
    p_x2 = xa(31)
    svg.add_rect(p_x1, py1, p_x2 - p_x1, py2 - py1, fill=C_AMBER_SOFT, opacity=0.75)
    svg.add_line(p_x1, py1, p_x1, py2, stroke=C_AMBER, width=1.2, dash="3,3")
    svg.add_line(p_x2, py1, p_x2, py2, stroke=C_AMBER, width=1.2, dash="3,3")
    svg.add_text((p_x1 + p_x2) / 2.0, py1 + 22, "10:00–16:00 Pause", size=10.2, weight="700", fill=C_AMBER, anchor="middle")
    svg.add_text((p_x1 + p_x2) / 2.0, py1 + 35, "(wmi=0, MPJ £5–£44)", size=9.4, fill=C_SUB, anchor="middle")

    for tick in (0, 30, 60, 90, 120, 150, 180):
        yy = ya(tick)
        svg.add_line(px1, yy, px2, yy, stroke=C_GRID if tick > 0 else C_MUTED, width=1.0)
        svg.add_text(px1 - 7, yy + 4, f"{tick}", size=10.0, fill=C_MUTED, anchor="end")
    svg.add_text(20, (py1 + py2) / 2.0, "Power (MW)", size=10.8, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

    sev_pts = [(xa(i), ya(r["axle001_sev_mw"])) for i, r in enumerate(sp_ser)]
    qm_pts = [(xa(i), ya(r["axle001_qm_mw"])) for i, r in enumerate(sp_ser)]
    ref_pts = [(xa(i), ya(r["ref_active_sats_oct03_17_axle001_qm_mw"])) for i, r in enumerate(sp_ser)]

    # Shade phantom gap inside pause window
    gap_poly = sev_pts[20:32] + list(reversed(qm_pts[20:32]))
    svg.add_polygon(gap_poly, fill=C_CRIMSON_SOFT, opacity=0.8)

    svg.add_polyline(ref_pts, stroke=C_MUTED, width=1.6, dash="2,3")
    svg.add_polyline(sev_pts, stroke=C_CRIMSON, width=2.5, dash="6,3")
    svg.add_polyline(qm_pts, stroke=C_NAVY, width=2.7)

    # Clear callout inside pause gap
    mid_x = (p_x1 + p_x2) / 2.0
    svg.add_text(mid_x, ya(74), f"{o10['axle001_pause_ratio']:.2f}× actual load", size=11.5, weight="700", fill=C_CRIMSON, anchor="middle")
    svg.add_text(mid_x, ya(60), f"{o10['axle001_pause_sev_mwh']:.1f} vs {o10['axle001_pause_qm_mwh']:.1f} MWh", size=9.8, weight="600", fill=C_INK, anchor="middle")
    svg.add_text(mid_x, ya(46), "Zero demand recovery", size=9.6, fill=C_SUB, anchor="middle", italic=True)

    for sp_idx, lbl in ((0, "00:00"), (12, "06:00"), (20, "10:00"), (32, "16:00"), (40, "20:00"), (47, "23:30")):
        xx = xa(sp_idx)
        svg.add_line(xx, py2, xx, py2 + 4, stroke=C_MUTED, width=1.0)
        svg.add_text(xx, py2 + 17, lbl, size=10.0, fill=C_SUB, anchor="middle")

    svg.add_text(px1, py2 + 39, "All 29 AXLEENER SBMUs paused (3.92× gap). AXLE001 has zero solar export rows across all 56 days.", size=9.8, fill=C_SUB, italic=True)

    # --- Panel B: Horizontal Bar Chart of Truly Inactive WAPE % ---
    bx1, bx2 = 768, 1022
    by1, by2 = 124, 412
    wape_max = 210.0

    # Legend Panel B
    svg.add_rect(612, 96, 11, 11, fill=C_TEAL, rx=2)
    svg.add_text(628, 105.5, "Credible Controls (9–14%)", size=10.2, weight="600", fill=C_TEAL)
    svg.add_rect(795, 96, 11, 11, fill=C_CRIMSON, rx=2)
    svg.add_text(811, 105.5, "Active VTP Daytime (06:00–22:00)", size=10.2, weight="600", fill=C_CRIMSON)

    rows_b = [
        ("VOLTALIS (Pilot)", ia["VOLTALIS_all"]["wape_pct"], C_TEAL, False, f"R²={ia['VOLTALIS_all']['r2']:.2f}"),
        ("AXLE001 (Overnight)", ia["AXLE001_ov"]["wape_pct"], C_TEAL, False, f"R²={ia['AXLE001_ov']['r2']:.2f}"),
        ("ENOC (BL01 Control)", ia["ENOC_all"]["wape_pct"], C_TEAL, False, f"R²={ia['ENOC_all']['r2']:.2f}"),
        ("POWONTEC (Day)", ia["POWONTEC_day_13_44"]["wape_pct"], C_AMBER, False, ""),
        ("AXLE001 (Day)", ia["AXLE001_day_13_44"]["wape_pct"], C_CRIMSON, False, ""),
        ("AXLEENER (Day)", ia["AXLEENER_day_13_44"]["wape_pct"], C_CRIMSON, False, ""),
        ("PWRVERSE (Day)", ia["PWRVERSE_day_13_44"]["wape_pct"], C_CRIMSON, False, ""),
        ("ZENOBER1 (Sparse)", ia["ZENOBER1_day_13_44"]["wape_pct"], C_PURPLE, True, ""),
    ]

    for tick in (0, 50, 100, 150, 200):
        xx = bx1 + (tick / wape_max) * (bx2 - bx1)
        svg.add_line(xx, by1 - 4, xx, by2 + 2, stroke=C_GRID if tick > 0 else C_MUTED, width=1.0)
        svg.add_text(xx, by2 + 16, f"{tick}%", size=9.8, fill=C_MUTED, anchor="middle")

    n_b = len(rows_b)
    rh = (by2 - by1) / n_b
    bh = 20.0

    # Divider between controls (first 3) and active VTPs
    div_y = by1 + 3.0 * rh
    svg.add_line(612, div_y, 1088, div_y, stroke=C_MUTED, width=1.0, dash="3,3")

    for i, (lbl, val, col, is_broken, extra) in enumerate(rows_b):
        yc = by1 + (i + 0.5) * rh
        svg.add_text(bx1 - 8, yc + 4, lbl, size=10.5, weight="600" if i < 3 or i >= 4 else "500", fill=C_INK, anchor="end")
        if not is_broken:
            bw = max(3.0, (val / wape_max) * (bx2 - bx1))
            svg.add_rect(bx1, yc - bh / 2.0, bw, bh, fill=col, rx=3.0)
            txt = f"{val:.1f}% ({extra})" if extra else f"{val:.1f}%"
            svg.add_text(bx1 + bw + 6, yc + 4, txt, size=10.2, weight="700", fill=col, anchor="start")
        else:
            # Broken bar for ZENOBER1 (7,790% off-scale)
            bw_full = (195.0 / wape_max) * (bx2 - bx1)
            svg.add_rect(bx1, yc - bh / 2.0, bw_full, bh, fill=col, rx=3.0, opacity=0.85)
            # White zig-zag break slash near 72% of bar
            zx = bx1 + bw_full * 0.72
            svg.add_polygon(
                [
                    (zx - 4, yc - bh / 2.0 - 1),
                    (zx + 3, yc - bh / 2.0 - 1),
                    (zx - 1, yc + bh / 2.0 + 1),
                    (zx - 8, yc + bh / 2.0 + 1),
                ],
                fill=C_BG,
            )
            svg.add_line(zx - 4, yc - bh / 2.0, zx - 8, yc + bh / 2.0, stroke=C_PURPLE, width=1.2)
            svg.add_line(zx + 3, yc - bh / 2.0, zx - 1, yc + bh / 2.0, stroke=C_PURPLE, width=1.2)
            svg.add_text(bx1 + bw_full + 6, yc + 4, f"{val:,.0f}%*", size=10.5, weight="700", fill=C_PURPLE, anchor="start")

    svg.add_text(612, by2 + 39, "*ZENOBER1 off-scale (sparse near-zero load). Matched test: 84.5%–85.8% gap when wmi=0.", size=9.5, fill=C_SUB, italic=True)

    return svg.render()


# ---------------------------------------------------------------------------
# Figure 5: Two Broken Baseline Shapes (Mode A vs Mode B + Mode C strip)
# ---------------------------------------------------------------------------
def make_fig5(s2: dict[str, Any]) -> str:
    f5 = s2["figure_5_broken_shapes"]
    prof_axle = f5["diurnal_profiles_56d"]["AXLEENER"]
    prof_refl = f5["diurnal_profiles_56d"]["REFLEXI"]
    ec = f5["energy_conservation_56d"]
    rd = f5["reflexi_diagnostics_56d"]
    bs = f5["sparse_blind_spot_56d"]
    m56 = s2["market_decomposition_56d"]["modes_56d"]

    svg = SvgCanvas(
        1120,
        505,
        "Figure 5: Two Broken Baseline Shapes — Phantom Daytime Energy vs. Hidden Overnight Rebound",
        "56 settled days (Oct 1–Nov 25) 24-hour averages: SEV baseline (dashed) vs actual load QM (solid). Blue = compensated turn-down; Red = un-notified rebound.",
    )

    svg.add_text(30, 86, f"A. AXLEENER — Mode A: Static/Inflated Template ({m56['mode_a']['pct']:.1f}% of market)", size=13.0, weight="700", fill=C_CRIMSON)
    svg.add_text(580, 86, f"B. REFLEXI — Mode B: Hidden Overnight Rebound ({m56['mode_b']['pct']:.1f}% of market)", size=13.0, weight="700", fill=C_AMBER)

    # Shared Legend
    svg.add_line(30, 105, 50, 105, stroke=C_CRIMSON, width=2.4, dash="6,3")
    svg.add_text(55, 109, "SEV Baseline (MW)", size=10.3, weight="700", fill=C_CRIMSON)
    svg.add_line(190, 105, 210, 105, stroke=C_NAVY, width=2.6)
    svg.add_text(215, 109, "Actual Load QM (MW)", size=10.3, weight="700", fill=C_NAVY)
    svg.add_rect(368, 99, 13, 11, fill=C_BLUE_SOFT, stroke=C_BLUE, stroke_width=0.7, rx=2)
    svg.add_text(386, 109, "Compensated Turn-Down (SEV > QM)", size=10.3, fill=C_BLUE)
    svg.add_rect(612, 99, 13, 11, fill=C_CRIMSON_SOFT, stroke=C_CRIMSON, stroke_width=0.7, rx=2)
    svg.add_text(630, 109, "Un-Notified Rebound (QM > SEV, unsettled)", size=10.3, fill=C_CRIMSON)

    def draw_diurnal_panel(
        prof: list[dict[str, Any]],
        x1: float,
        x2: float,
        y1: float,
        y2: float,
        ymax: float,
        ticks: tuple[int, ...],
        y_label: str,
    ) -> None:
        def xp(i: int) -> float:
            return x1 + (i / 47.0) * (x2 - x1)

        def yp(v: float) -> float:
            return y2 - (v / ymax) * (y2 - y1)

        for t in ticks:
            yy = yp(t)
            svg.add_line(x1, yy, x2, yy, stroke=C_GRID if t > 0 else C_MUTED, width=1.0)
            svg.add_text(x1 - 7, yy + 4, f"{t}", size=10.0, fill=C_MUTED, anchor="end")
        if y_label:
            svg.add_text(x1 - 44, (y1 + y2) / 2.0, y_label, size=10.5, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

        # Segment-by-segment fill so blue vs red transitions cleanly at every crossover
        for i in range(47):
            s0, q0 = prof[i]["sev_mw"], prof[i]["qm_mw"]
            s1_v, q1_v = prof[i + 1]["sev_mw"], prof[i + 1]["qm_mw"]
            xa0, xa1 = xp(i), xp(i + 1)
            d0, d1 = s0 - q0, s1_v - q1_v
            if (d0 >= 0 and d1 >= 0) or (d0 <= 0 and d1 <= 0):
                col = C_BLUE_SOFT if (d0 + d1) >= 0 else C_CRIMSON_SOFT
                svg.add_polygon(
                    [(xa0, yp(s0)), (xa1, yp(s1_v)), (xa1, yp(q1_v)), (xa0, yp(q0))],
                    fill=col,
                    opacity=0.82,
                )
            else:
                frac = abs(d0) / (abs(d0) + abs(d1))
                xm = xa0 + frac * (xa1 - xa0)
                ym = s0 + frac * (s1_v - s0)
                c_first = C_BLUE_SOFT if d0 >= 0 else C_CRIMSON_SOFT
                c_second = C_BLUE_SOFT if d1 >= 0 else C_CRIMSON_SOFT
                svg.add_polygon([(xa0, yp(s0)), (xm, yp(ym)), (xa0, yp(q0))], fill=c_first, opacity=0.82)
                svg.add_polygon([(xm, yp(ym)), (xa1, yp(s1_v)), (xa1, yp(q1_v))], fill=c_second, opacity=0.82)

        sev_pts = [(xp(i), yp(r["sev_mw"])) for i, r in enumerate(prof)]
        qm_pts = [(xp(i), yp(r["qm_mw"])) for i, r in enumerate(prof)]
        svg.add_polyline(sev_pts, stroke=C_CRIMSON, width=2.4, dash="6,3")
        svg.add_polyline(qm_pts, stroke=C_NAVY, width=2.6)

        for sp_idx, lbl in ((0, "00:00"), (11, "05:30"), (24, "12:00"), (36, "18:00"), (47, "23:30")):
            xx = xp(sp_idx)
            svg.add_line(xx, y2, xx, y2 + 4, stroke=C_MUTED, width=1.0)
            svg.add_text(xx, y2 + 17, lbl, size=10.0, fill=C_SUB, anchor="middle")

    # Left: AXLEENER (max ~240 MW)
    draw_diurnal_panel(prof_axle, 64, 534, 134, 404, 250.0, (0, 50, 100, 150, 200, 250), "Average Power (MW)")
    # Annotations Panel A
    svg.add_pill(
        205,
        142,
        318,
        24,
        f"24h |SEV|/|QM| = {ec['AXLEENER']['sev_to_qm_ratio']:.2f}×  |  +{ec['AXLEENER']['net_24h_mwh']/1e3:.1f} GWh phantom",
        bg=C_CRIMSON_SOFT,
        fg=C_CRIMSON,
        border=C_CRIMSON,
        size=10.2,
        weight="700",
    )
    svg.add_text(340, 304, "Static Sat=Sun 4dp template", size=10.2, weight="700", fill=C_BLUE, anchor="middle")
    svg.add_text(340, 319, f"Active turn-down: +{ec['AXLEENER']['active_total_mwh']/1e3:.1f} GWh", size=9.8, fill=C_SUB, anchor="middle")

    # Right: REFLEXI (max ~320 MW)
    draw_diurnal_panel(prof_refl, 614, 1086, 134, 404, 340.0, (0, 80, 160, 240, 320), "")
    # Annotations Panel B
    svg.add_pill(
        762,
        142,
        314,
        24,
        f"24h |SEV|/|QM| = {ec['REFLEXI']['sev_to_qm_ratio']:.2f}× (conserved)  |  {rd['nights_negative_of_56']}/{rd['total_nights']} nights",
        bg=C_AMBER_SOFT,
        fg="#92400E",
        border=C_AMBER,
        size=10.2,
        weight="700",
    )
    # Clean leader-linked callout in pure white space (07:30-11:30) pointing to red overnight bulge
    svg.add_line(702, 224, 738, 224, stroke=C_CRIMSON, width=1.2)
    svg.add_circle(702, 224, 2.8, fill=C_CRIMSON, stroke=C_BG, stroke_width=0.6)
    svg.add_text(744, 214, "Un-notified overnight surge", size=10.0, weight="700", fill=C_CRIMSON, anchor="start")
    svg.add_text(744, 229, f"{rd['total_ov_sp1_11_mwh']/1e3:.1f} GWh (£{rd['implied_unsettled_ov_ssc_gbp']/1e6:.2f}M SSC)", size=9.8, weight="700", fill=C_INK, anchor="start")
    svg.add_text(744, 243, f"Rebounds on {rd['nights_negative_of_56']}/{rd['total_nights']} nights", size=9.4, fill=C_SUB, anchor="start")

    svg.add_text(986, 330, "Evening claim", size=10.0, weight="700", fill=C_BLUE, anchor="middle")
    svg.add_text(986, 344, f"+{ec['REFLEXI']['active_total_mwh']/1e3:.1f} GWh", size=9.8, fill=C_SUB, anchor="middle")

    # Bottom Mode C Strip
    svg.add_rect(28, 444, 1064, 44, fill=C_PURPLE_SOFT, stroke=C_PURPLE, stroke_width=1.0, rx=5)
    svg.add_text(
        44,
        463,
        f"Mode C — Sparse Self-Nominated Blind Spot ({m56['mode_c']['pct']:.1f}% / £{m56['mode_c']['gbp']/1e6:.2f}M of 56d spend):",
        size=10.8,
        weight="700",
        fill=C_PURPLE,
    )
    svg.add_text(
        44,
        479,
        f"POWONTEC ({bs['POWONTEC']['missing_sev_pct']:.1f}% missing inactive SEV; {bs['POWONTEC']['two_dp_quantised_pct']:.1f}% 2dp-quantised), "
        f"ZENOBER1 ({bs['ZENOBER1']['missing_sev_pct']:.1f}% missing), and CAPTURE ({bs['CAPTURE']['missing_sev_pct']:.1f}% missing) omit baselines when not claiming.",
        size=10.1,
        fill=C_INK,
    )

    return svg.render()


# ---------------------------------------------------------------------------
# Figure 6: Post-Issue-127 Daily Acceleration (61 Days Oct 1 – Nov 30)
# ---------------------------------------------------------------------------
def make_fig6(s2: dict[str, Any]) -> str:
    f6 = s2["figure_6_post_issue127"]
    daily = f6["daily_series_61d"]
    pc = f6["period_comparisons"]
    dec = s2["dec_2026_ii_macro"]

    svg = SvgCanvas(
        1120,
        470,
        "Figure 6: No Remediation After Elexon Issue 127 — Daily Compensation Accelerated +36% in November",
        "Daily P415 compensation (£k/day), Oct 1–Nov 30, 2026. Settled R1/SF through Nov 25 (56d); provisional II Nov 26–30 (5d, shaded).",
    )
    svg.add_def(
        '<pattern id="hatchII6" width="6" height="6" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">'
        '<line x1="0" y1="0" x2="0" y2="6" stroke="#FFFFFF" stroke-width="2.0" opacity="0.45" />'
        "</pattern>"
    )

    # Legend across top
    leg = [
        (30, C_NAVY, f"AXLEENER ({pc['AXLEENER']['pct_change_oct_to_nov_sf']:+.1f}%/d Nov SF)"),
        (258, C_AMBER, f"REFLEXI ({pc['REFLEXI']['pct_change_oct_to_nov_sf']:+.1f}%/d)"),
        (428, C_TEAL, "LONDELEC (ON Oct 30)"),
        (602, C_SLATE_LT, "Other VTPs (POWONTEC, PWRVERSE, etc.)"),
    ]
    for lx, col, lbl in leg:
        svg.add_rect(lx, 78, 12, 11, fill=col, stroke=C_MUTED if col == C_SLATE_LT else "none", stroke_width=0.6, rx=2)
        svg.add_text(lx + 17, 87.5, lbl, size=10.5, weight="600", fill=C_SUB)

    px1, px2 = 68, 1082
    py1, py2 = 114, 396
    ymax = 550.0

    def yp(v: float) -> float:
        return py2 - (v / ymax) * (py2 - py1)

    n = len(daily)
    step = (px2 - px1) / n
    bw = step * 0.76

    # Shaded provisional II region (last 5 bars: indices 56..60)
    ii_x1 = px1 + 56 * step
    svg.add_rect(ii_x1, py1, px2 - ii_x1, py2 - py1, fill="#F1F5F9", opacity=0.95)

    # Gridlines
    for tick in (0, 100, 200, 300, 400, 500):
        yy = yp(tick)
        svg.add_line(px1, yy, px2, yy, stroke=C_GRID if tick > 0 else C_MUTED, width=1.0)
        svg.add_text(px1 - 8, yy + 4, f"£{tick}k", size=10.2, fill=C_MUTED, anchor="end")
    svg.add_text(20, (py1 + py2) / 2.0, "Daily P415 Spend (£k/day)", size=10.8, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

    issue_x = 0.0
    for i, row in enumerate(daily):
        cx = px1 + (i + 0.5) * step
        bx = cx - bw / 2.0
        v_ax = max(0.0, float(row["axleener_k_gbp"]))
        v_rf = max(0.0, float(row["reflexi_k_gbp"]))
        v_lo = max(0.0, float(row["londelec_k_gbp"]))
        v_ot = max(0.0, float(row["powontec_k_gbp"]) + float(row["other_k_gbp"]))

        y1_b = yp(v_ax)
        y2_b = yp(v_ax + v_rf)
        y3_b = yp(v_ax + v_rf + v_lo)
        y4_b = yp(v_ax + v_rf + v_lo + v_ot)

        svg.add_rect(bx, y1_b, bw, py2 - y1_b, fill=C_NAVY)
        svg.add_rect(bx, y2_b, bw, y1_b - y2_b, fill=C_AMBER)
        if v_lo > 0.2:
            svg.add_rect(bx, y3_b, bw, y2_b - y3_b, fill=C_TEAL)
        if v_ot > 0.2:
            svg.add_rect(bx, y4_b, bw, y3_b - y4_b, fill=C_SLATE_LT)

        if not row["is_settled"]:
            svg.add_rect(bx, y4_b, bw, py2 - y4_b, fill="url(#hatchII6)")

        if row["date"] == "2026-10-30":
            issue_x = bx - 1.5

        if row["date"] in ("2026-10-01", "2026-10-10", "2026-10-20", "2026-10-30", "2026-11-08", "2026-11-16", "2026-11-25", "2026-11-30"):
            d_lbl = row["date"][5:].replace("10-", "Oct ").replace("11-", "Nov ")
            svg.add_line(cx, py2, cx, py2 + 4, stroke=C_MUTED, width=1.0)
            svg.add_text(cx, py2 + 17, d_lbl, size=9.8, fill=C_SUB, anchor="middle")

    # Oct avg & Nov SF avg horizontal dashed reference lines
    oct_avg = pc["TOTAL"]["oct_31d_avg_gbp_day"] / 1e3
    nov_avg = pc["TOTAL"]["nov_25d_sf_avg_gbp_day"] / 1e3
    oct_end_x = px1 + 31 * step
    nov_end_x = px1 + 56 * step

    svg.add_line(px1, yp(oct_avg), oct_end_x, yp(oct_avg), stroke=C_INK, width=1.8, dash="5,3")
    svg.add_pill(px1 + 10, yp(oct_avg) - 29, 152, 22, f"Oct avg: £{oct_avg:.0f}k/d", bg=C_BG, fg=C_INK, border=C_MUTED, size=10.0, weight="700")

    svg.add_line(oct_end_x, yp(nov_avg), nov_end_x, yp(nov_avg), stroke=C_CRIMSON, width=1.8, dash="5,3")
    svg.add_pill(oct_end_x + 150, yp(nov_avg) - 42, 212, 24, f"Nov SF avg: £{nov_avg:.0f}k/d (+{pc['TOTAL']['pct_change_oct_to_nov_sf']:.1f}%)", bg=C_CRIMSON_SOFT, fg=C_CRIMSON, border=C_CRIMSON, size=10.3, weight="700")

    # Vertical Issue 127 line (Oct 30) & Provisional II pill above bars
    svg.add_line(issue_x, py1 - 4, issue_x, py2, stroke=C_CRIMSON, width=2.0, dash="5,3")
    svg.add_text(issue_x - 8, py1 + 12, "30 Oct: Elexon Issue 127 Raised", size=11.0, weight="700", fill=C_CRIMSON, anchor="end")
    svg.add_text(issue_x + 8, py1 + 12, "LONDELEC switches ON daily (17d run)", size=10.2, weight="700", fill=C_TEAL, anchor="start")
    svg.add_pill(ii_x1 + 3, py1 + 29, (px2 - ii_x1) - 6, 22, "Prov. II (5d)", bg=C_BG, fg=C_SUB, border=C_MUTED, size=9.0, weight="700")

    # Bottom summary strip noting early Dec continuation
    svg.add_pill(
        28,
        425,
        1064,
        30,
        f"Post-Issue-127 trend continued into December (provisional II): Dec 1–10 avg £{dec['avg_daily_gbp']/1e3:.0f}k/d (£{dec['annualised_m_gbp']:.0f}M/yr); Dec 7–10 peak £{dec['dec_7_10_avg_daily_gbp']/1e3:.0f}k/d (£166M/yr).",
        bg=C_SURF,
        fg=C_NAVY,
        border=C_GRID,
        size=10.3,
        weight="600",
    )

    return svg.render()


# ---------------------------------------------------------------------------
# Figure 7: Supplier Mutualisation Cost Shift + Mode Breakdown Strip
# ---------------------------------------------------------------------------
def make_fig7(s2: dict[str, Any]) -> str:
    f7 = s2["figure_7_mutualisation"]
    ms = f7["mode_strip_56d"]
    winners = f7["top_5_winners"][:3]   # Octopus, E.ON Next, British Gas
    payers = f7["top_7_payers"]         # EDF, TotalEnergies, Npower, Drax, Smartest, ENGIE, OVO

    svg = SvgCanvas(
        1120,
        545,
        "Figure 7: Who Pays? £18.64M (56d) Redistributed From Industrial & Non-EV Suppliers to Top 3 EV Suppliers",
        "56 settled days (Oct 1–Nov 25; £121.5M/yr; £0.00 variance). Top: Spend by baseline failure mode. Bottom: Net P415 transfer (received − levy paid).",
    )

    # --- Top Strip: 100% Stacked Bar of Baseline Failure Modes ---
    svg.add_text(30, 84, f"P415 Compensation Pot by Baseline Failure Mode (56d Settled: £{f7['total_p415_pot_gbp']/1e6:.2f}M)", size=12.0, weight="700", fill=C_NAVY)

    sx1, sx2 = 30.0, 1090.0
    sy1, sh = 94.0, 30.0
    sw = sx2 - sx1
    w_a = sw * (ms["mode_a_pct"] / 100.0)
    w_b = sw * (ms["mode_b_pct"] / 100.0)
    w_c = sw - w_a - w_b

    svg.add_rect(sx1, sy1, w_a, sh, fill=C_CRIMSON)
    svg.add_rect(sx1 + w_a, sy1, w_b, sh, fill=C_AMBER)
    svg.add_rect(sx1 + w_a + w_b, sy1, w_c, sh, fill=C_PURPLE)

    svg.add_text(sx1 + w_a / 2.0, sy1 + 19, f"Mode A: Static / Inflated — {ms['mode_a_pct']:.1f}% (£{ms['mode_a_gbp']/1e6:.2f}M)", size=11.0, weight="700", fill=C_BG, anchor="middle")
    svg.add_text(sx1 + w_a + w_b / 2.0, sy1 + 19, f"Mode B: Rebound — {ms['mode_b_pct']:.1f}% (£{ms['mode_b_gbp']/1e6:.2f}M)", size=11.0, weight="700", fill=C_BG, anchor="middle")
    svg.add_text(sx1 + w_a + w_b + w_c / 2.0, sy1 + 19, f"{ms['mode_c_pct']:.1f}%", size=10.5, weight="700", fill=C_BG, anchor="middle")
    svg.add_text(sx2, sy1 + 43, f"Mode C: Sparse Blind Spot ({ms['mode_c_pct']:.1f}% / £{ms['mode_c_gbp']/1e6:.2f}M)", size=9.8, weight="600", fill=C_PURPLE, anchor="end")

    # --- Main Panel: Diverging Horizontal Bar Chart ---
    svg.add_text(30, 152, "Net P415 Mutualisation Transfer by Supplier (56d Settled, £M)", size=13.0, weight="700", fill=C_NAVY)

    # Coordinate scale: -£1.6M to +£6.8M across x=345..1075 (zero at x=484)
    # Wait: give generous left room for labels & negative bars!
    # Supplier labels at x=195 (end-aligned); plot area x=210..1070
    # Let's map -£1.5M..+£6.6M -> span 8.1M across 860px = 106.2 px/£M -> zero at x = 210 + 1.5*106.2 = 369!
    # Check: EDF -1.15M -> 122px bar to left of 369 -> x=247, label to left? Better: put supplier names cleanly at x=192 (always left column) AND value labels directly outside bar tips!
    # If EDF tip is at 369 - 122 = 247, value label "-£1.15M" needs ~65px -> reaches 182, which might touch name at 192!
    # Solution: Name column at x=165 (end), plot area x=270..1078 (808px), scale -£1.4M..+£6.4M (7.8M -> 103.6 px/£M), zero at x = 270 + 1.4*103.6 = 415.
    # Then EDF (-1.15M) bar goes from 415 left to 296; its value label "-£1.15M (-£7.5M/yr)"? Even simpler: put value labels for payers on the RIGHT of zero (x=423) so zero collision ever occurs with names, OR give left margin!
    # Putting payer value labels cleanly to the right of the £0 axis (`x=424`, start-aligned) while the red bar extends left of £0 is a classic FT/Economist diverging bar pattern — super readable and guarantees ZERO text crowding!
    px1, px2 = 230.0, 1078.0
    py1, py2 = 166.0, 476.0
    v_min, v_max = -1.4, 6.6

    def x_val(m_gbp: float) -> float:
        return px1 + ((m_gbp - v_min) / (v_max - v_min)) * (px2 - px1)

    x0 = x_val(0.0)

    # Vertical gridlines
    for tick in (-1, 0, 1, 2, 3, 4, 5, 6):
        xx = x_val(float(tick))
        svg.add_line(xx, py1 - 4, xx, py2 + 4, stroke=C_INK if tick == 0 else C_GRID, width=1.4 if tick == 0 else 1.0)
        lbl = "£0" if tick == 0 else (f"+£{tick}M" if tick > 0 else f"−£{abs(tick)}M")
        svg.add_text(xx, py2 + 19, lbl, size=10.0, weight="700" if tick == 0 else "400", fill=C_INK if tick == 0 else C_MUTED, anchor="middle")

    # Combine rows: 3 winners + gap/divider + 7 payers = 10 bars
    all_rows = []
    short_names = {
        "MERCURY": "Octopus Energy",
        "NITTWO01": "E.ON Next",
        "BRITGAS": "British Gas",
        "LENCO": "EDF Energy",
        "TFEGP": "TotalEnergies",
        "NPOWER02": "Npower Commercial",
        "HAVEN": "Drax Energy",
        "SMARTEST": "SmartestEnergy",
        "RWETDL": "ENGIE Power",
        "OVOE": "OVO Energy",
    }
    for r in winners:
        all_rows.append(("winner", short_names[r["party_id"]], r))
    for r in payers:
        all_rows.append(("payer", short_names[r["party_id"]], r))

    # Y positions with a 22px divider band between winners (0..2) and payers (3..9)
    bar_h = 20.0
    step_y = 28.0
    y_positions = []
    for i in range(len(all_rows)):
        extra = 22.0 if i >= 3 else 0.0
        y_positions.append(py1 + 14.0 + i * step_y + extra)

    # Divider line between winners & payers + spacious callout pill in open right space
    div_y = py1 + 14.0 + 3 * step_y - 3.0
    svg.add_line(30, div_y, 1082, div_y, stroke=C_MUTED, width=1.0, dash="3,3")
    svg.add_pill(
        696,
        222,
        384,
        26,
        f"Top 3 EV suppliers receive {f7['top3_ev_suppliers_share_pct']:.1f}% (£{f7['top3_ev_suppliers_rec_gbp']/1e6:.2f}M) of all P415 payouts",
        bg=C_TEAL_SOFT,
        fg=C_NAVY,
        border=C_TEAL,
        size=10.0,
        weight="700",
    )

    for (kind, name, r), yc in zip(all_rows, y_positions):
        net_m = float(r["net_transfer_gbp"]) / 1e6
        ann_m = float(r["annualised_net_m_gbp"])
        oi = float(r["over_index_ratio"])

        svg.add_text(218, yc + 4, name, size=11.0, weight="700" if kind == "winner" or r["party_id"] == "LENCO" else "500", fill=C_INK, anchor="end")

        if kind == "winner":
            x_end = x_val(net_m)
            svg.add_rect(x0, yc - bar_h / 2.0, x_end - x0, bar_h, fill=C_TEAL, rx=3.0)
            lbl = f"+£{net_m:.2f}M  (+£{ann_m:.1f}M/yr | {oi:.2f}×)"
            if net_m > 4.5:
                # Place cleanly inside the tall Octopus bar in white so it never clips right edge
                svg.add_text(x_end - 10, yc + 4, lbl, size=10.5, weight="700", fill=C_BG, anchor="end")
            else:
                svg.add_text(x_end + 8, yc + 4, lbl, size=10.3, weight="700", fill=C_TEAL, anchor="start")
        else:
            x_start = x_val(net_m)
            svg.add_rect(x_start, yc - bar_h / 2.0, x0 - x_start, bar_h, fill=C_CRIMSON, rx=3.0)
            lbl = f"−£{abs(net_m):.2f}M  (−£{abs(ann_m):.1f}M/yr | {oi:.2f}× share)"
            svg.add_text(x0 + 10, yc + 4, lbl, size=10.1, weight="600", fill=C_CRIMSON, anchor="start")

    # Footnote explaining pure P415 vs COULOMB BM qsd
    svg.add_text(
        30,
        516,
        "Note: Pure P415 transfers (bmu_sp_compensation minus scvp levy) sum to £0.00 variance across all 41 suppliers. Excludes non-P415 Balancing Mechanism (qsd)",
        size=9.5,
        fill=C_MUTED,
        italic=True,
    )
    svg.add_text(
        30,
        531,
        "supplier adjustments — chiefly Coulomb Energy's −£1.06M clawback from Habitat BM battery charging (and +£80k on British Gas). Over-index = P415 share ÷ GB demand share.",
        size=9.5,
        fill=C_MUTED,
        italic=True,
    )

    return svg.render()


# ---------------------------------------------------------------------------
# Markdown Executive Report
# ---------------------------------------------------------------------------
def build_markdown(s1: dict[str, Any], s2: dict[str, Any]) -> str:
    r56 = s1["metadata"]["reconciliation_56d_settled"]
    r61 = s1["metadata"]["sensitivity_61d_incl_5ii"]
    roct = s1["metadata"]["oct_31d_settled"]
    rnov = s1["metadata"]["nov_25d_settled"]
    f1 = s1["figure1_scale_history_actors"]
    f2 = s1["figure2_clockwork_timing_and_tariff_clocks"]
    f3 = s1["figure3_system_and_market_reaction"]
    pa = f3["panel_a_price_floor_56d"]
    pb = f3["panel_b_and_c_boa_emn_scotland_31d"]
    ue = f3["unit_economics_56d"]

    m56 = s2["market_decomposition_56d"]["modes_56d"]
    f4 = s2["figure_4_falsification"]
    o10 = f4["oct10_natural_experiment"]
    ia = f4["inactive_accuracy_56d"]
    mt = f4["matched_daytime_test_56d"]["sp_13_44"]
    asym = f4["asymmetric_selection_56d"]
    tp = f4["template_proof_56d"]
    f5 = s2["figure_5_broken_shapes"]
    ec = f5["energy_conservation_56d"]
    rd = f5["reflexi_diagnostics_56d"]
    mr = f5["market_unsettled_rebound_56d"]
    bs = f5["sparse_blind_spot_56d"]
    cf = f5["confounders_56d"]
    f6 = s2["figure_6_post_issue127"]
    pc = f6["period_comparisons"]
    dec = s2["dec_2026_ii_macro"]
    f7 = s2["figure_7_mutualisation"]
    coul = f7["coulomb_bm_footnote"]
    blocks = {b["window"]: b for b in f2["intraday_blocks_56d"]}
    bm = pb["direct_vtp_bm_vs_p415"]
    emn = pb["emn_vs_normal_weekdays"]
    scot = pb["scottish_bottleneck_clash"]

    lines = [
        "# Great Britain Virtual Trading Parties (VTPs): Behaviour, Market Impact, and Baseline Issues",
        "",
        "**Executive Report** · Primary Window: **56 Settled Days (`2026-10-01` to `2026-11-25`, `R1`/`SF`)** · Sources: Elexon SAA-I014 Settlement Data & BMRS Balancing Mechanism Data",
        "",
        "---",
        "",
        "## Executive Summary",
        "",
        "Under Great Britain's **BSC Modification P415**, independent aggregators known as **Virtual Trading Parties (VTPs)** can sell reductions in household and business electricity demand directly into the wholesale power market. Because the customer's own energy supplier still bought power expecting normal use, P415 compensates that supplier at a fixed rate (**£106.47/MWh** in Q4 2026) and recovers the cost through a mutualised levy on **all GB electricity suppliers**.",
        "",
        "Using 56 continuous days of settled Elexon data (reconciling to **£0.00** variance) alongside 31 days of National Energy System Operator (NESO) balancing data, this report examines **when and why VTPs act** and **whether their baselines accurately measure real demand reductions**:",
        "",
        f"- **A £122M/year domestic EV market:** Even after BSC Modification **P511** removed large generators in August 2026 (cutting volumes by **39.6%**), P415 supplier compensation reached **£{r56['comp_gbp']/1e6:.2f}M** over 56 settled days (**£{r56['daily_avg_comp_gbp']/1e3:.1f}k/day**, or **£{r56['annualised_comp_m_gbp']:.1f}M/year**). **97.4%** comes from domestic electric-vehicle (EV) aggregators, and **98.8%** is one-sided turn-down.",
        f"- **Clockwork tariff timers, not grid stress:** VTP turn-down peaks at **20:30 ({f2['peaks_56d']['vtp_turn_down']['mw']:.0f} MW)** — **2.5 hours after** GB electricity demand (**18:00**) and wholesale prices (**17:30**) — and switches off/on at the exact half-hour start and end of retail EV off-peak tariffs (`EDF 23:00`, `Octopus 23:30`, `E.ON Next 00:00`; morning `British Gas 05:00`, `Octopus 05:30`, `E.ON Next 06:00`).",
        f"- **Unmoved by market signals or emergencies:** Daytime turn-down sits on a flat **~88 MW plateau** at every wholesale price above £50/MWh; **44.0%** (**£{pa['system_market_conditions_56d']['niv_long_lt_0']['comp_m_gbp']:.2f}M**) occurs when the grid already has surplus power (`NIV < 0`); VTP volumes **fell 8.0%** on tight-margin warning days while NESO balancing offers rose **+95.9%**; and **53.3%** (**£{scot['opposing_curtailment_comp_gbp']/1e3:.0f}k**) of Scottish turn-down directly opposed active wind curtailment.",
        f"- **Baselines are systematically broken across three modes:** On Saturday **10 October**, when low wholesale prices caused `AXLEENER` to pause for 6 hours (`10:00–16:00`), actual load stayed completely flat while its baseline remained **3.25× higher** (`661.8` vs `203.5 MWh`). Across 56 days, **58.9%** of payouts sit on static/inflated daytime templates (**Mode A**), **33.2%** shift evening load into un-notified overnight charging (**Mode B**, rebounding **56/56 nights** on `REFLEXI`), and **7.9%** omit inactive baselines (**Mode C**).",
        f"- **Accelerating after Issue 127 — paid by non-EV suppliers:** After Elexon raised **Issue 127** on 30 October 2026 to review VTP baselines, daily P415 payouts did not fall — they jumped **+36.1%** in November (**£{roct['daily_avg_comp_gbp']/1e3:.0f}k/d → £{rnov['daily_avg_comp_gbp']/1e3:.0f}k/d**, **£{rnov['annualised_comp_m_gbp']:.0f}M/yr**). The mutualised levy transfers tens of millions annually from industrial and non-EV suppliers (**EDF −£1.15M**, **TotalEnergies −£0.97M**, **Npower −£0.90M**, **Drax −£0.73M**) to the top three EV suppliers (**Octopus +£5.80M**, **E.ON Next +£2.18M**, **British Gas +£0.98M**).",
        "",
        "| 56d Settled P415 Spend | Domestic EV Share | Matched Inactive Daytime Gap | Post-Issue-127 Nov Surge | Top 3 EV Suppliers' Payout Share |",
        "|:---:|:---:|:---:|:---:|:---:|",
        f"| **£{r56['comp_gbp']/1e6:.2f}M** (`£{r56['annualised_comp_m_gbp']:.1f}M/yr`) | **{f1['concentration_56d']['domestic_ev_share_pct']:.1f}%** (98.8% turn-down) | **{mt['AXLEENER']['inactive_to_active_pct']:.1f}%–{mt['AXLE001']['inactive_to_active_pct']:.1f}%** present when paused | **+{pc['TOTAL']['pct_change_oct_to_nov_sf']:.1f}%/d** (`£{rnov['daily_avg_comp_gbp']/1e3:.0f}k/d`) | **{f7['top3_ev_suppliers_share_pct']:.1f}%** (`£{f7['top3_ev_suppliers_rec_gbp']/1e6:.2f}M` of £18.64M) |",
        "",
        "> **Plain-English Key Terms:** **VTP** = Virtual Trading Party (an aggregator selling consumer demand cuts in the wholesale market). **P415** = GB market rule enabling VTP wholesale trading and supplier compensation. **SSC** = Supplier Settlement Compensation (£106.47/MWh paid to the customer's supplier, recovered from all GB suppliers by demand share). **SEV** = Settlement Expected Volume (the VTP's baseline estimate of what customers *would* have used). **QM** = actual metered electricity use. **MPJ** = wholesale market price; **SBP** = real-time imbalance price; **NIV** = Net Imbalance Volume (negative = surplus grid).",
        "",
        "---",
        "",
        "## Section 1: When VTPs Act, Why They Do So, and Their Reaction to System and Market Conditions",
        "",
        "### 1.1 Scale, History, and Who Is Acting",
        "",
        "P415 began quietly in late 2024 but grew rapidly through 2025–2026, reaching **£458k/day (£167M/year)** in July–August 2026 before **BSC Modification P511** took effect on **24 August 2026**. P511 barred large generators (>10 MW and net-exporting 2–10 MW sites) from P415, immediately removing large-generator VTP `GMTR` (£197k/day → £0.2k/day) and cutting daily volumes by **39.6%**.",
        "",
        f"Yet the drop was short-lived. Rapid expansion in domestic smart-EV aggregation lifted settled P415 spend back to **£{roct['daily_avg_comp_gbp']/1e3:.0f}k/day** in October, **£{rnov['daily_avg_comp_gbp']/1e3:.0f}k/day (£{rnov['annualised_comp_m_gbp']:.0f}M/year)** in settled November, and **£{dec['avg_daily_gbp']/1e3:.0f}k/day** across provisional early December (`Dec 1–10 II`, peaking at **£{dec['dec_7_10_avg_daily_gbp']/1e3:.0f}k/day** on Dec 7–10). The market is overwhelmingly concentrated in four domestic EV aggregators (**{f1['concentration_56d']['top4_share_pct']:.1f}%** of all spend): **Axle Energy (`AXLEENER`, 56.0%)**, **Reflexi (`REFLEXI`, 21.5%)**, **EDF Energy P415 (`LONDELEC`, 11.3%)**, and **Joulen (`POWONTEC`, 5.8%)**. Commercial and industrial (C&I) / fleet sites represent just **2.6%**.",
        "",
        "![Figure 1: P415 Compensation History and VTP Market Share](vtp_executive_report/figures/01_scale_history_and_actors.svg)",
        "",
        "### 1.2 When They Act: Retail EV Tariff Clocks, Not Grid Peaks",
        "",
        f"If VTPs were responding to power-system peaks, turn-down would concentrate around the **17:30–18:00** winter evening peak when GB electricity demand (**{f2['peaks_56d']['gb_demand']['gw']:.1f} GW** at 18:00) and wholesale prices (**£{f2['peaks_56d']['mpj']['gbp_mwh']:.0f}/MWh** at 17:30) are highest. Instead, VTP turn-down peaks **2.5 hours later at 20:30 ({f2['peaks_56d']['vtp_turn_down']['mw']:.0f} MW)**. The largest power block of the entire day is late evening (**20:00–23:30**: **36.3%** of daily volume, averaging **328 MW**), while overnight **00:00–05:30** drops to a near-zero cliff (**1.4%**, **7.8 MW**). Weekends are almost identical to weekdays (**−9.4%**).",
        "",
        "Figure 2B reveals why: VTP dispatch follows **household retail EV tariff timers** down to the exact half-hour. Within `AXLEENER`'s own portfolio, turn-down collapses at **23:00** for EDF customers (`82.4% → 13.3%`), **23:30** for Octopus Intelligent Go customers (`47.9% → 16.8%`), and **00:00** for E.ON Next customers (`64.6% → 4.5%`). In the morning, it switches back on at **05:00** for British Gas (`1.2% → 43.2%`), **05:30** for Octopus (`9.8% → 28.5%`), and **06:00** for E.ON Next (`13.4% → 33.1%`). These steps reflect when smart EV chargers are already programmed to stop and start cheap overnight charging.",
        "",
        "![Figure 2: 24-Hour Timing Paradox and Retail EV Tariff-Clock Fingerprint](vtp_executive_report/figures/02_clockwork_and_tariff_timers.svg)",
        "",
        "### 1.3 Why It Pays: The Incentive Stack & Separate Markets (P415 vs Direct BM)",
        "",
        "Two structural features explain why domestic EV aggregators notify turn-down almost continuously during daytime and evening hours — and why their activity looks completely different from batteries and generators participating directly in the Balancing Mechanism (BM):",
        "",
        "| Economic / Structural Layer | Observed Value (56d Settled / 31d BM) | Plain-English Meaning |",
        "|---|---|---|",
        f"| **1. Retail EV Tariff Spread** | **~£180–£230/MWh** (~7p vs 25–30p/kWh) | EV households *already* avoid daytime/evening charging to get cheap overnight electricity — even with no VTP action. |",
        f"| **2. VTP Wholesale Revenue** | **£{ue['avg_realised_mpj_gbp_mwh']:.0f}/MWh** avg (`£{ue['est_gross_vtp_wholesale_rev_mpj_m_gbp']:.2f}M` gross) | VTPs sell notified turn-down into the wholesale market at day-ahead/intraday prices (profitable above ~£45–£50/MWh). |",
        f"| **3. Mutualised Supplier Comp (SSC)** | **£{ue['ssc_q4_2026_gbp_mwh']:.2f}/MWh** (`£{r56['comp_gbp']/1e6:.2f}M` total) | **VTPs do NOT pay SSC.** It is funded by a levy on all GB suppliers, so VTPs still profit even when wholesale prices fall below SSC. |",
        f"| **4. Separate Markets: P415 vs Direct BM** | **49 BM units (9 firms)** vs **7 overlapping (2 firms)** | Direct BM Virtual Lead Parties (`HABITAT`, `FORSA`, `CENDEPUK`) run two-way batteries (`+4.9 GWh` offers / `−13.5 GWh` bids); P415 VTPs are a separate, 98.8% one-way domestic EV market. |",
        "",
        "### 1.4 Reaction to Wholesale Prices, Grid Emergencies, and Wind Constraints",
        "",
        "Because VTPs do not bear the £106.47/MWh SSC cost and primarily monetise existing EV tariff schedules, their dispatch shows minimal sensitivity to real-time system needs:",
        "",
        f"- **Flat price plateau above £50/MWh (Figure 3A):** Daytime (`05:30–16:00`) turn-down steps up from **59.0 MW** below £50/MWh to **87.0 MW** at £50–£106/MWh and then stays completely flat across £106–£150 (**89.7 MW**), £150–£200 (**88.2 MW**), and £200–£250 (**88.6 MW**). Across the 56-day settled window, **~5.2% (£976k net / £986k gross; 9,256 MWh)** occurred when ex-ante wholesale prices (`MPJ`) were **below the £106.47/MWh SSC rate** (including **11.0%** in October, before November winter prices rose above £106/MWh) — and **44.0% (£8.31M)** occurred when the GB grid already had **surplus power** (`NIV < 0`, within-SP correlation `r = −0.065`).",
        f"- **No surge during tight-margin warnings (Figure 3B):** Across the 6 weekdays with NESO Electricity Margin Notices (EMNs) in the 31-day BM window, NESO increased balancing offers by **+95.9%** (`+145.5%` on the 4 grid-constraint EMN days). Over the same days, VTP P415 turn-down **fell −8.0%** (`3.62 → 3.33 GWh/day`; within-half-hour correlation with NESO offers `r = +0.033`).",
        f"- **Opposing Scottish wind curtailment (Figure 3C):** Because P415 is a national wholesale mechanism with no locational price signal, **53.3% (5.5 GWh / £589k across 764 half-hours)** of Scottish (`N`+`P`) VTP turn-down occurred while NESO was actively paying Scottish wind farms to switch off behind transmission bottlenecks — rising to **71% (948 MWh)** during the Nov 24–27 constraint crisis.",
        "",
        "![Figure 3: Market Price Plateau, Tight-Margin Warning Days, and Scottish Wind Clash](vtp_executive_report/figures/03_market_price_and_grid_stress.svg)",
        "",
        "---",
        "",
        "## Section 2: Baselines and Their Issues",
        "",
        "### 2.1 How P415 Baselines Work — and Why They Break",
        "",
        "To calculate how much electricity a VTP saved, settlement compares **actual metered load (`QM`)** against an estimate of what customers *would* have used (**`SEV`**, the Settlement Expected Volume). If the baseline (`SEV`) is overstated during the day, or fails to account for EV charging simply shifting into the night, settlement pays for **phantom reductions** — energy that was never actually saved.",
        "",
        f"Across our 56-day settled window, **92.1% (£{m56['continuous_auditable_gbp']/1e6:.2f}M)** of P415 spend comes from VTPs that publish continuous 48-half-hour baselines every day. That allows a direct, clean audit: whenever a VTP is **truly inactive** (zero wholesale notification, zero delivery, zero BM action, zero compensation), its baseline `SEV` should closely match actual electricity use `QM`. The remaining **7.9% (£{m56['sparse_blind_spot_gbp']/1e6:.2f}M)** omit baselines whenever they are not claiming — creating a direct audit blind spot.",
        "",
        "### 2.2 Direct Proof: The Sat 10 Oct Pause & Inactive Baseline Error",
        "",
        f"The clearest natural test occurred on settled **Saturday 10 October 2026**, when wholesale prices dropped to **£5.31–£43.59/MWh** between **10:00 and 16:00 (`SP 21–32`)** and all 29 `AXLEENER` units paused turn-down (zero wholesale notification, `wmi = 0`). Looking specifically at `AXLE001` (14 pure-demand units with **zero rooftop solar export** across all 56 days), actual electricity use **never rose** when the VTP stepped back — remaining completely flat at **{o10['axle001_pause_qm_mwh']:.1f} MWh**, virtually identical to active Saturdays 3 & 17 October. Meanwhile, `AXLE001`'s baseline stayed frozen at **{o10['axle001_pause_sev_mwh']:.1f} MWh** — **{o10['axle001_pause_ratio']:.2f}× actual load** (and **{o10['axle_all_pause_ratio']:.2f}×** across all 29 `AXLEENER` units).",
        "",
        f"Figure 4B confirms this is not a one-day glitch. On truly inactive half-hours across all 56 days, credible controls achieve **9.5%–13.9% WAPE** (Weighted Absolute Percentage Error): domestic pilot **`VOLTALIS` (9.5%, R²=0.94)**, **`AXLE001`'s own overnight hours (12.5%, R²=0.91)**, and passive standard-baseline control **`ENOC` (13.9%, R²=0.80)**. By contrast, active VTP daytime baselines fail by an order of magnitude: **`AXLE001` 168.8%**, **`AXLEENER` 174.9%**, and **`PWRVERSE` 188.7%** (`ZENOBER1` hits **7,790%** on sparse near-zero load). Matching identical units, day-types, and half-hours proves **84.5% (`AXLEENER`) to 85.8% (`AXLE001`, 92.5% excl. DST)** of claimed daytime turn-down is **already present when the VTP does nothing** (`wmi = 0`). Even more strikingly, `AXLEENER` and `LONDELEC` are not using Elexon's standard rolling lookback (`BL01`) — forensic shape checks prove both submit **static P0328 templates** (`V__AAXLE001` had **48/48 half-hours identical to 4 decimal places** across Saturday and Sunday weekends in both October and November).",
        "",
        "![Figure 4: Sat 10 Oct Pause Natural Experiment and Truly Inactive Baseline Error](vtp_executive_report/figures/04_sat10oct_pause_and_inactive_error.svg)",
        "",
        "### 2.3 Three Baseline Failure Modes — and Why Common Excuses Fail",
        "",
        "Every pound of the £18.64M 56-day settled pot maps cleanly into one of three distinct baseline failures (Figure 5):",
        "",
        f"1. **Mode A — Inflated / Static Daytime Templates ({m56['mode_a']['pct']:.1f}% / £{m56['mode_a']['gbp']/1e6:.2f}M: `AXLEENER`, `PWRVERSE`, `FLXVL824`):** Actual EV load drops sharply when off-peak tariffs end at 05:00–06:00, while static daytime baselines remain artificially high. Over 24 hours, `AXLEENER`'s baseline implies **1.89×** more total electricity than its households actually use (**+{ec['AXLEENER']['net_24h_mwh']/1e3:.1f} GWh** of phantom energy over 56 days; `PWRVERSE` implies **2.29×**).",
        f"2. **Mode B — Hidden Overnight Rebound ({m56['mode_b']['pct']:.1f}% / £{m56['mode_b']['gbp']/1e6:.2f}M: `REFLEXI`, `LONDELEC`, `OPTIMO`):** Here, 24-hour energy is conserved (`REFLEXI` ratio **0.98×**): evening turn-down is shifted straight into **un-notified overnight EV charging** between 00:00 and 05:30. `REFLEXI` rebounded on **56 out of 56 nights**, creating **−35.9 GWh** of un-settled overnight charging (**£3.83M** in implied unsettled SSC, alongside **−52.2 GWh / £5.57M** on `LONDELEC`). Market-wide, un-notified overnight rebound reached **92.6 GWh (£9.86M implied SSC)** over 56 days — because VTPs claim credit for evening reductions (`95.0%` positive when active) while switching notifications off overnight when charging rebounds (`38.2%` positive when inactive — a **+56.8 pp asymmetric selection gap**).",
        f"3. **Mode C — Sparse Self-Nominated Blind Spot ({m56['mode_c']['pct']:.1f}% / £{m56['mode_c']['gbp']/1e6:.2f}M: `POWONTEC`, `ZENOBER1`, `CAPTURE`, `EONEMUK`, `VOLTALIS`):** These VTPs leave `SEV = 0` during **73.8% (`POWONTEC`)**, **78.5% (`CAPTURE`)**, and **95.2% (`ZENOBER1`)** of inactive half-hours (`POWONTEC`'s submitted baselines are also **98.3%** rounded to 2 decimal places), preventing independent verification.",
        "",
        "![Figure 5: Two Broken Baseline Shapes — Mode A Phantom Energy vs Mode B Overnight Rebound](vtp_executive_report/figures/05_two_broken_baseline_shapes.svg)",
        "",
        "**Four common counter-arguments were directly tested on the 56-day data — and all four fail:**",
        "",
        "| Possible Alternative Explanation | Empirical Test Result (56d Settled) | Verdict |",
        "|---|---|---|",
        f"| **\"Customer fleets shrank, making load fall below baseline.\"** | Every major VTP fleet **grew rapidly** from Oct 1–7 to Nov 19–25: `AXLEENER` **+83%**, `LONDELEC` **+81%**, `REFLEXI` **+111%**, `PWRVERSE` **+1,399%**. | **Refuted** (growth should push actual load *above* baseline) |",
        f"| **\"Autumn cooling changed normal electricity demand.\"** | Passive control `ENOC` showed only **−2.8%** bias across the exact same 56 days (colder weather raises demand, not lowers it). | **Refuted** (wrong direction & tiny magnitude) |",
        f"| **\"Daytime rooftop solar PV made net load look lower.\"** | `AXLE001` has **0 export rows** in 56d yet still has **168.8%** inactive WAPE; after dark (`18:30–23:00`), `AXLE001` (+67.4% bias) and `PWRVERSE` (+72.5%) are just as inflated. | **Refuted** (persists with zero PV and after sunset) |",
        f"| **\"Fast fleet growth explains REFLEXI's overnight lag.\"** | A 10-day trailing average of `REFLEXI`'s own growing load explains only **−8.4%** overnight lag — one-tenth of its actual **−84.4%** overnight deficit. | **Refuted** (caused by diurnal load-shifting, not lag) |",
        "",
        "### 2.4 No Remediation After Elexon Issue 127",
        "",
        f"On **30 October 2026**, Elexon raised **Issue 127** to investigate VTP baseline accuracy and supplier compensation impacts. As Figure 6 shows, **no baseline remediation followed**. Settled daily P415 payouts rose **+{pc['TOTAL']['pct_change_oct_to_nov_sf']:.1f}%** from **£{pc['TOTAL']['oct_31d_avg_gbp_day']/1e3:.0f}k/day** in October to **£{pc['TOTAL']['nov_25d_sf_avg_gbp_day']/1e3:.0f}k/day (£{rnov['annualised_comp_m_gbp']:.0f}M/year)** in November:",
        "",
        f"- **`LONDELEC` (EDF P415) switched ON on Issue 127 day itself:** After settling P415 compensation on just one day in October prior to Oct 30, `LONDELEC` trimmed its `V__AFEEL001` template by `−537 MWh` on 30 October and immediately turned P415 payouts ON for **17 consecutive days** (`Oct 30–Nov 15`, plus `Nov 24–25`) at ~£100k/day (**+470%** daily average in Nov SF).",
        f"- **`REFLEXI` surged +57.2%/day** (`£57k → £89k/day` in Nov SF, reaching `£133k/day` in provisional `Nov 26–30 II`), with un-notified overnight charging deepening from **−508 to −807 MWh/night**.",
        f"- **`AXLEENER` grew +5.6%/day** (`£182k → £192k/day` in Nov SF, `£201k/day` in late Nov `II`), keeping its daytime baseline at **2.74× actual load** (`3.71×` in Oct) and retaining its static Saturday=Sunday 4dp template through late November. Early provisional December (`Dec 1–10 II`) averaged **£{dec['avg_daily_gbp']/1e3:.0f}k/day**, hitting a post-P511 high of **£{dec['dec_7_10_avg_daily_gbp']/1e3:.0f}k/day (£166M/year)** on Dec 7–10.",
        "",
        "![Figure 6: Post-Issue-127 Daily P415 Compensation Acceleration](vtp_executive_report/figures/06_post_issue127_daily_acceleration.svg)",
        "",
        "### 2.5 Who Pays? The Supplier Mutualisation Cost Shift",
        "",
        f"Because P415 supplier compensation is a **zero-sum mutualised pot** (`£{f7['total_p415_pot_gbp']/1e6:.2f}M` over 56 settled days, reconciling to **£0.00** variance across all 41 suppliers), every pound paid out on inflated or rebounding EV baselines is funded by **all GB electricity suppliers in proportion to their total GB demand share** — including commercial, industrial, and non-EV domestic suppliers whose customers have no VTP-enrolled EV chargers.",
        "",
        f"The result (Figure 7) is a large, structural wealth transfer across the retail electricity market. The **top three EV-tariff suppliers capture {f7['top3_ev_suppliers_share_pct']:.1f}% (£{f7['top3_ev_suppliers_rec_gbp']/1e6:.2f}M)** of all P415 compensation despite holding only a third of GB demand: **Octopus Energy** nets **+£5.80M (+£37.8M/year, 3.22× demand share)**, **E.ON Next** nets **+£2.18M (+£14.2M/year, 2.59×)**, and **British Gas** nets **+£0.98M (+£6.4M/year, 1.44×)**. On the paying side, **EDF Energy (−£1.15M / −£7.5M/yr)**, **TotalEnergies (−£0.97M / −£6.3M/yr)**, **Npower Commercial (−£0.90M / −£5.8M/yr)**, **Drax Energy Solutions (−£0.73M / −£4.8M/yr)**, **SmartestEnergy (−£0.72M / −£4.7M/yr)**, **ENGIE (−£0.46M)**, and **OVO Energy (−£0.46M)** carry the bill — with industrial suppliers like TotalEnergies, Drax, and ENGIE recovering just **0%–5%** of what they pay in (Drax alone has paid **£4.00M** over two years while recovering **0.46%**).",
        "",
        "![Figure 7: Supplier Mutualisation Cost Shift and Baseline Failure Mode Breakdown](vtp_executive_report/figures/07_supplier_mutualisation_cost_shift.svg)",
        "",
        "---",
        "",
        "## Data, Methodology & Scope Note",
        "",
        f"- **Unified Primary Window (56 Settled Days):** `2026-10-01` to `2026-11-25` (`2 R1` + `54 SF` settlement runs): **{r56['net_qcv_mwh']:,.2f} MWh** and **£{r56['comp_gbp']:,.2f}** (**£{r56['daily_avg_comp_gbp']:,.0f}/day**, **£{r56['annualised_comp_m_gbp']:.2f}M/year**). Exact **£0.00** reconciliation across `bmu_sp_compensation`, `sbmu_baseline_sp` (`qcv × ssc`), and `party_daily_settlement.scvp` (`sp_market_data.scvj` differs by `−£0.13` per-SP Elexon rounding).",
        f"- **Sensitivity & Provisional `II` Windows:** Including the 5 provisional `II` days (`Nov 26–30`, 61 days total) gives **£{r61['comp_gbp']/1e6:.2f}M** (**£{r61['daily_avg_comp_gbp']/1e3:.1f}k/d**, **£{r61['annualised_comp_m_gbp']:.1f}M/yr**); excluding the Oct 25 DST clock-change day (55 settled days) gives **£335.0k/d**. Early December (`Dec 1–10`, 10 `II` days) is clearly labelled as provisional macro data.",
        "- **Balancing Mechanism & System Stress Sub-Window (31 Days):** Figures 3B, 3C, and the Direct BM VLP comparison use BMRS Bid-Offer Acceptance (BOA) data covering **Oct 6 & Nov 1–30, 2026** (31 days, 6 EMN warning days).",
        f"- **Definition Consistency:** Across the 56-day settled window, ex-ante `MPJ < SSC` is **~5.2% (£976k net settled compensation / £986k gross positive turn-down; 9,256 MWh)**, compared with **11.0%** in October when prices occasionally dipped below £106.47/MWh. Figure 7 reports pure zero-sum P415 supplier transfers (`bmu_sp_compensation − scvp`); it excludes non-P415 Balancing Mechanism (`qsd`) supplier adjustments included in raw `party_daily_settlement.sccp` — chiefly **{coul['company_name']} (`{coul['party_id']}`)'s −£1.06M clawback** from Habitat BM battery charging (and **+£80.0k** on British Gas).",
        "- **What Public Data Can and Cannot Prove:** Elexon settlement data directly proves inactive baseline inflation, static templates, 24-hour energy non-conservation, overnight rebound, and supplier cost shifts across **92.1%** of the market. It cannot observe meter-level customer churn, retail tariff enrollment directly, or unsubmitted periods on sparse **Mode C** VTPs (**7.9%**). Three straightforward reforms under **Elexon Issue 127** would close these gaps: **(1)** mandate continuous 48-half-hour baseline disclosure for all P415 units, **(2)** account for full-day/overnight rebound symmetrically rather than one-sided claims, and **(3)** validate EV baselines against audited randomised control groups.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# HTML + PDF Executive Report
# ---------------------------------------------------------------------------
def build_html(s1: dict[str, Any], s2: dict[str, Any], svgs: dict[str, str]) -> str:
    r56 = s1["metadata"]["reconciliation_56d_settled"]
    r61 = s1["metadata"]["sensitivity_61d_incl_5ii"]
    roct = s1["metadata"]["oct_31d_settled"]
    rnov = s1["metadata"]["nov_25d_settled"]
    f1 = s1["figure1_scale_history_actors"]
    f2 = s1["figure2_clockwork_timing_and_tariff_clocks"]
    f3 = s1["figure3_system_and_market_reaction"]
    pa = f3["panel_a_price_floor_56d"]
    pb = f3["panel_b_and_c_boa_emn_scotland_31d"]
    ue = f3["unit_economics_56d"]

    m56 = s2["market_decomposition_56d"]["modes_56d"]
    f4 = s2["figure_4_falsification"]
    o10 = f4["oct10_natural_experiment"]
    mt = f4["matched_daytime_test_56d"]["sp_13_44"]
    f5 = s2["figure_5_broken_shapes"]
    ec = f5["energy_conservation_56d"]
    rd = f5["reflexi_diagnostics_56d"]
    bs = f5["sparse_blind_spot_56d"]
    f6 = s2["figure_6_post_issue127"]
    pc = f6["period_comparisons"]
    dec = s2["dec_2026_ii_macro"]
    f7 = s2["figure_7_mutualisation"]
    coul = f7["coulomb_bm_footnote"]
    scot = pb["scottish_bottleneck_clash"]

    def inline_svg(key: str) -> str:
        raw = svgs[key]
        if raw.startswith("<?xml"):
            raw = raw.split("?>", 1)[1].lstrip()
        return raw

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Great Britain VTP Behaviour, Market Impact, and Baseline Issues</title>
<style>
  @page {{
    size: A4 portrait;
    margin: 13mm 14mm 14mm 14mm;
    @top-left {{
      content: "GB Virtual Trading Parties (VTPs) — Executive Report";
      font-family: {FONT_SANS};
      font-size: 8.5pt;
      color: #64748B;
    }}
    @top-right {{
      content: "Elexon SAA-I014 & BMRS Audit (Oct–Nov 2026)";
      font-family: {FONT_SANS};
      font-size: 8.5pt;
      color: #64748B;
    }}
    @bottom-left {{
      content: "Primary Window: 56 Settled R1/SF Days (2026-10-01 to 2026-11-25) · £0.00 Variance";
      font-family: {FONT_SANS};
      font-size: 8pt;
      color: #94A3B8;
    }}
    @bottom-right {{
      content: "Page " counter(page) " of " counter(pages);
      font-family: {FONT_SANS};
      font-size: 8.5pt;
      font-weight: 600;
      color: #475569;
    }}
  }}
  @page :first {{
    @top-left {{ content: none; }}
    @top-right {{ content: none; }}
  }}
  :root {{
    --navy: {C_NAVY};
    --teal: {C_TEAL};
    --amber: {C_AMBER};
    --crimson: {C_CRIMSON};
    --purple: {C_PURPLE};
    --ink: {C_INK};
    --sub: {C_SUB};
    --muted: {C_MUTED};
    --grid: {C_GRID};
    --surf: {C_SURF};
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: {FONT_SANS};
    color: var(--ink);
    background: #F1F5F9;
    margin: 0;
    padding: 20px 14px;
    line-height: 1.48;
    font-size: 10.2pt;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }}
  .doc {{
    max-width: 960px;
    margin: 0 auto;
    background: #FFFFFF;
    padding: 28px 34px;
    border-top: 6px solid var(--navy);
    box-shadow: 0 2px 14px rgba(15, 23, 42, 0.08);
  }}
  .kicker {{
    font-size: 8.5pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.09em;
    color: var(--teal);
    margin-bottom: 5px;
  }}
  h1 {{
    font-size: 20pt;
    line-height: 1.18;
    margin: 0 0 8px 0;
    color: var(--navy);
    letter-spacing: -0.01em;
  }}
  .deck {{
    font-size: 10.6pt;
    color: var(--sub);
    margin: 0 0 12px 0;
  }}
  .meta {{
    font-size: 8.8pt;
    color: var(--muted);
    padding-bottom: 12px;
    border-bottom: 1.5px solid var(--grid);
    margin-bottom: 14px;
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
  }}
  .kpi-strip {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 10px;
    margin: 12px 0 14px 0;
    break-inside: avoid;
  }}
  .kpi {{
    background: var(--surf);
    border: 1px solid var(--grid);
    border-top: 3px solid var(--navy);
    border-radius: 5px;
    padding: 9px 11px;
  }}
  .kpi.teal {{ border-top-color: var(--teal); }}
  .kpi.crimson {{ border-top-color: var(--crimson); }}
  .kpi.amber {{ border-top-color: var(--amber); }}
  .kpi-lbl {{
    font-size: 7.8pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
  }}
  .kpi-val {{
    font-size: 14.5pt;
    font-weight: 800;
    margin: 2px 0 2px 0;
    color: var(--ink);
    white-space: nowrap;
  }}
  .kpi.crimson .kpi-val {{ color: var(--crimson); }}
  .kpi.teal .kpi-val {{ color: var(--teal); }}
  .kpi.amber .kpi-val {{ color: var(--amber); }}
  .kpi-sub {{
    font-size: 8.2pt;
    color: var(--sub);
    line-height: 1.3;
  }}
  .exec-box {{
    background: #F8FAFC;
    border-left: 4px solid var(--navy);
    border-radius: 0 5px 5px 0;
    padding: 11px 15px;
    margin: 10px 0 14px 0;
    break-inside: avoid;
  }}
  .exec-box h2 {{
    font-size: 11.5pt;
    margin: 0 0 6px 0;
    padding: 0;
    border: none;
    color: var(--navy);
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }}
  .exec-box ul {{
    margin: 0;
    padding-left: 16px;
  }}
  .exec-box li {{
    margin-bottom: 5px;
    font-size: 9.6pt;
  }}
  .glossary {{
    background: #EFF6FF;
    border: 1px solid #BFDBFE;
    border-radius: 5px;
    padding: 8px 12px;
    font-size: 8.8pt;
    color: #1E3A5F;
    margin-bottom: 14px;
    break-inside: avoid;
  }}
  .sec-banner {{
    margin: 18px 0 10px 0;
    padding: 8px 13px;
    background: var(--navy);
    color: #FFFFFF;
    border-radius: 4px;
    font-size: 12.5pt;
    font-weight: 700;
    break-after: avoid;
    page-break-after: avoid;
  }}
  .sec-banner.break-before {{
    break-before: page;
    page-break-before: always;
    margin-top: 0;
  }}
  h3 {{
    font-size: 11pt;
    color: var(--navy);
    margin: 13px 0 5px 0;
    padding-bottom: 3px;
    border-bottom: 1px solid var(--grid);
    break-after: avoid;
    page-break-after: avoid;
  }}
  p {{
    margin: 0 0 8px 0;
    font-size: 9.8pt;
    color: #1E293B;
  }}
  ul.clean {{
    margin: 4px 0 9px 0;
    padding-left: 17px;
  }}
  ul.clean li {{
    margin-bottom: 5px;
    font-size: 9.6pt;
    color: #1E293B;
  }}
  .fig-card {{
    margin: 10px 0 14px 0;
    border: 1px solid var(--grid);
    border-radius: 6px;
    overflow: hidden;
    background: #FFFFFF;
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  .fig-card svg {{
    width: 100%;
    height: auto;
    display: block;
  }}
  .table-block {{
    break-inside: avoid;
    page-break-inside: avoid;
    margin: 8px 0 12px 0;
  }}
  .table-lead {{
    font-size: 9.6pt;
    font-weight: 700;
    color: var(--navy);
    margin: 0 0 5px 0;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 8px 0 12px 0;
    font-size: 9.1pt;
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  th, td {{
    padding: 6px 8px;
    border-bottom: 1px solid var(--grid);
    text-align: left;
    vertical-align: top;
  }}
  th {{
    background: var(--surf);
    color: var(--navy);
    font-weight: 700;
    font-size: 8.4pt;
    text-transform: uppercase;
    letter-spacing: 0.03em;
  }}
  .badge {{
    display: inline-block;
    padding: 1.5px 6px;
    border-radius: 3px;
    font-size: 8.2pt;
    font-weight: 700;
  }}
  .b-red {{ background: {C_CRIMSON_SOFT}; color: {C_CRIMSON}; }}
  .b-amber {{ background: {C_AMBER_SOFT}; color: #92400E; }}
  .b-purple {{ background: {C_PURPLE_SOFT}; color: {C_PURPLE}; }}
  .scope-box {{
    margin-top: 14px;
    padding: 11px 14px;
    background: var(--surf);
    border: 1px solid var(--grid);
    border-radius: 5px;
    font-size: 8.9pt;
    color: var(--sub);
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  .scope-box h3 {{
    margin-top: 0;
    font-size: 10pt;
    border-bottom: 1px solid var(--grid);
  }}
  .scope-box ul {{
    margin: 4px 0 0 0;
    padding-left: 16px;
  }}
  .scope-box li {{
    margin-bottom: 4px;
  }}
  code {{
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 8.8pt;
    background: #F1F5F9;
    padding: 0.5px 3.5px;
    border-radius: 3px;
    color: var(--navy);
  }}
  @media print {{
    body {{
      background: #FFFFFF;
      padding: 0;
    }}
    .doc {{
      max-width: none;
      padding: 0;
      box-shadow: none;
      border-top: 5px solid var(--navy);
      padding-top: 12px;
    }}
  }}
</style>
</head>
<body>
<div class="doc">
  <div class="kicker">Great Britain Electricity Market · BSC P415 / P511 Executive Briefing</div>
  <h1>Virtual Trading Parties (VTPs): Behaviour, Market Impact, and Baseline Issues</h1>
  <p class="deck">A plain-English empirical review of when GB Virtual Trading Parties act, why their business model pays, how they respond to grid stress, and why broken baselines are shifting over £120M/year across energy suppliers.</p>
  <div class="meta">
    <span><strong>Primary Window:</strong> 56 settled <code>R1</code>/<code>SF</code> days (2026-10-01 to 2026-11-25)</span>
    <span><strong>Reconciliation:</strong> £{r56['comp_gbp']:,.2f} (£0.00 variance)</span>
    <span><strong>Balancing Data:</strong> 31d BMRS BOA (Oct 6 &amp; Nov 1–30)</span>
  </div>

  <div class="kpi-strip">
    <div class="kpi">
      <div class="kpi-lbl">Annualised P415 Spend</div>
      <div class="kpi-val">£{r56['annualised_comp_m_gbp']:.1f}M/yr</div>
      <div class="kpi-sub">£{r56['comp_gbp']/1e6:.2f}M over 56d (£{r56['daily_avg_comp_gbp']/1e3:.1f}k/d); 97.4% domestic EV</div>
    </div>
    <div class="kpi amber">
      <div class="kpi-lbl">VTP vs Grid Peak Lag</div>
      <div class="kpi-val">+2.5 hrs</div>
      <div class="kpi-sub">Peaks at 20:30 (364 MW) vs GB demand at 18:00 &amp; price at 17:30</div>
    </div>
    <div class="kpi crimson">
      <div class="kpi-lbl">Inactive Daytime Gap</div>
      <div class="kpi-val">{mt['AXLEENER']['inactive_to_active_pct']:.1f}%–{mt['AXLE001']['inactive_to_active_pct']:.1f}%</div>
      <div class="kpi-sub">Of claimed AXLEENER turn-down already exists when paused (inactive)</div>
    </div>
    <div class="kpi teal">
      <div class="kpi-lbl">Post-Issue-127 Surge</div>
      <div class="kpi-val">+{pc['TOTAL']['pct_change_oct_to_nov_sf']:.1f}%/d</div>
      <div class="kpi-sub">Oct £{roct['daily_avg_comp_gbp']/1e3:.0f}k/d → Nov SF £{rnov['daily_avg_comp_gbp']/1e3:.0f}k/d (£142M/yr)</div>
    </div>
  </div>

  <div class="exec-box">
    <h2>Executive Summary — Five Key Takeaways</h2>
    <ul>
      <li><strong>A £122M/year domestic EV market:</strong> After BSC Modification <strong>P511</strong> removed large generators in August 2026 (−39.6% volume), domestic electric-vehicle (EV) aggregators rapidly refilled P415 to <strong>£{r56['comp_gbp']/1e6:.2f}M over 56 settled days</strong> (£{r56['annualised_comp_m_gbp']:.1f}M/yr). <strong>97.4%</strong> of spend is domestic EVs and <strong>98.8%</strong> is one-sided turn-down.</li>
      <li><strong>Clockwork tariff timers, not grid need:</strong> VTP turn-down peaks at <strong>20:30 (364 MW)</strong> — 2.5 hours after GB demand (18:00) and wholesale prices (17:30) — and steps off/on at the exact half-hour start and end of retail EV off-peak tariffs (EDF 23:00, Octopus 23:30, E.ON Next 00:00; morning British Gas 05:00, Octopus 05:30, E.ON Next 06:00).</li>
      <li><strong>Unmoved by prices or grid emergencies:</strong> Daytime turn-down sits on a flat <strong>~88 MW plateau</strong> above £50/MWh; <strong>44.0% (£8.31M)</strong> occurs on a surplus grid (<code>NIV &lt; 0</code>); volumes <strong>fell 8.0%</strong> on tight-margin warning days while NESO balancing offers rose <strong>+95.9%</strong>; and <strong>53.3% (£589k)</strong> of Scottish turn-down directly opposed wind curtailment.</li>
      <li><strong>Baselines fail across three modes:</strong> When low prices caused <code>AXLEENER</code> to pause for 6 hours on Sat 10 Oct, actual load stayed flat while its baseline stayed <strong>3.25× higher</strong>. Across 56 days, <strong>58.9%</strong> of payouts sit on static/inflated daytime templates (<strong>Mode A</strong>), <strong>33.2%</strong> shift evening load into un-notified overnight charging (<strong>Mode B</strong>, 56/56 nights on <code>REFLEXI</code>), and <strong>7.9%</strong> omit inactive baselines (<strong>Mode C</strong>).</li>
      <li><strong>Accelerating after Issue 127 — paid by non-EV suppliers:</strong> Following Elexon's <strong>Issue 127</strong> review (30 Oct), daily spend jumped <strong>+36.1%</strong> in November. The zero-sum levy shifts millions from industrial and non-EV suppliers (<strong>EDF −£1.15M, TotalEnergies −£0.97M, Npower −£0.90M, Drax −£0.73M</strong>) to the top three EV suppliers (<strong>Octopus +£5.80M, E.ON Next +£2.18M, British Gas +£0.98M</strong>).</li>
    </ul>
  </div>

  <div class="glossary">
    <strong>Plain-English Key Terms:</strong> <strong>VTP</strong> (Virtual Trading Party) = aggregator selling consumer demand cuts in the wholesale market without being the household's supplier. <strong>P415</strong> = GB rule enabling VTP wholesale trading and compensating suppliers via a mutualised levy on all GB suppliers at <strong>SSC</strong> (£106.47/MWh in Q4 2026). <strong>SEV</strong> (Settlement Expected Volume) = baseline estimate of what customers <em>would</em> have used; <strong>QM</strong> = actual metered load. <strong>MPJ</strong> = wholesale market price; <strong>SBP</strong> = real-time imbalance price; <strong>NIV</strong> = Net Imbalance Volume (negative = surplus grid).
  </div>

  <!-- SECTION 1 -->
  <div class="sec-banner break-before">Section 1: When VTPs Act, Why They Do So, and Their Reaction to System and Market Conditions</div>

  <h3>1.1 Scale, History, and Who Is Acting</h3>
  <p>P415 started modestly in late 2024 before surging to <strong>£458k/day (£167M/year)</strong> in summer 2026. On <strong>24 August 2026</strong>, BSC Modification <strong>P511</strong> barred large generators (&gt;10 MW and net-exporting 2–10 MW sites), immediately eliminating large-generator VTP <code>GMTR</code> (£197k/d → £0.2k/d) and cutting daily volumes by <strong>39.6%</strong>. Yet rapid domestic EV growth quickly rebuilt the market to <strong>£{roct['daily_avg_comp_gbp']/1e3:.0f}k/day</strong> in October, <strong>£{rnov['daily_avg_comp_gbp']/1e3:.0f}k/day (£{rnov['annualised_comp_m_gbp']:.0f}M/yr)</strong> in settled November, and <strong>£{dec['avg_daily_gbp']/1e3:.0f}k/day</strong> in provisional early December (peaking at £{dec['dec_7_10_avg_daily_gbp']/1e3:.0f}k/d on Dec 7–10). Four domestic EV aggregators account for <strong>{f1['concentration_56d']['top4_share_pct']:.1f}%</strong> of settled spend — <strong>Axle Energy (56.0%)</strong>, <strong>Reflexi (21.5%)</strong>, <strong>EDF P415 (11.3%)</strong>, and <strong>Joulen (5.8%)</strong> — while C&amp;I / fleet sites represent just <strong>2.6%</strong>.</p>
  <div class="fig-card">{inline_svg("01_scale_history_and_actors.svg")}</div>

  <h3>1.2 When They Act: Retail EV Tariff Timers, Not Grid Peaks</h3>
  <p>Rather than tracking GB system peaks — demand peaks at <strong>18:00 (40.9 GW)</strong> and wholesale prices peak at <strong>17:30 (£225/MWh)</strong> — VTP turn-down peaks <strong>2.5 hours later at 20:30 (364 MW)</strong>. Late evening (<strong>20:00–23:30</strong>) delivers <strong>36.3%</strong> of daily volume (averaging 328 MW), whereas overnight <strong>00:00–05:30</strong> plunges to <strong>1.4%</strong> (7.8 MW), with weekends nearly matching weekdays (−9.4%). Panel B proves why: within <code>AXLEENER</code>'s own portfolio, turn-down steps off at the exact half-hour start of each supplier's cheap EV off-peak window (<strong>EDF 23:00</strong>, <strong>Octopus 23:30</strong>, <strong>E.ON Next 00:00</strong>) and turns back on the moment each tariff ends (<strong>British Gas 05:00</strong>, <strong>Octopus 05:30</strong>, <strong>E.ON Next 06:00</strong>).</p>
  <div class="fig-card">{inline_svg("02_clockwork_and_tariff_timers.svg")}</div>

  <h3>1.3 Why It Pays: The Incentive Stack &amp; Separate Markets (P415 vs Direct BM)</h3>
  <p>VTPs run these schedules almost continuously during daytime and evening hours because the commercial stack rewards any turn-down above ~£45–£50/MWh while passing the £106.47/MWh supplier compensation cost to the wider market — making P415 wholly distinct from direct Balancing Mechanism (BM) flexibility:</p>
  <table>
    <thead>
      <tr>
        <th style="width:24%;">Economic / Market Layer</th>
        <th style="width:26%;">Observed Scale (56d / 31d BM)</th>
        <th>Plain-English Mechanism</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td><strong>1. Retail EV Tariff Spread</strong></td>
        <td><strong>~£180–£230/MWh</strong> (~7p vs 25–30p/kWh)</td>
        <td>Households on EV tariffs <em>already</em> schedule charging overnight to save on retail bills, independent of any VTP wholesale trade.</td>
      </tr>
      <tr>
        <td><strong>2. VTP Wholesale Revenue</strong></td>
        <td><strong>£{ue['avg_realised_mpj_gbp_mwh']:.0f}/MWh</strong> avg (£{ue['est_gross_vtp_wholesale_rev_mpj_m_gbp']:.2f}M gross)</td>
        <td>VTPs sell notified turn-down into the wholesale market at day-ahead/intraday prices, earning margin whenever prices exceed ~£45–£50/MWh.</td>
      </tr>
      <tr>
        <td><strong>3. Mutualised SSC Cost</strong></td>
        <td><strong>£{ue['ssc_q4_2026_gbp_mwh']:.2f}/MWh</strong> (£{r56['comp_gbp']/1e6:.2f}M total)</td>
        <td><strong>VTPs do not pay SSC.</strong> It is mutualised across all GB suppliers by demand share — so VTPs still profit even when wholesale prices sit below SSC.</td>
      </tr>
      <tr>
        <td><strong>4. P415 vs Direct BM VLPs</strong></td>
        <td><strong>49 BM units (9 firms)</strong> vs <strong>7 overlap (2 firms)</strong></td>
        <td>Direct BM Virtual Lead Parties (<code>HABITAT</code>, <code>FORSA</code>, <code>CENDEPUK</code>) run two-way batteries (+4.9 GWh offers / −13.5 GWh bids); P415 is a separate, 98.8% one-way domestic EV market.</td>
      </tr>
    </tbody>
  </table>

  <h3>1.4 Reaction to Wholesale Prices, Grid Emergencies, and Wind Constraints</h3>
  <p>Because dispatch tracks fixed EV tariff windows rather than real-time system balance, VTP volumes show little reaction to market stress. Daytime turn-down sits on a flat <strong>~88 MW plateau</strong> across every price band above £50/MWh (Panel A): <strong>~5.2% (£976k net / £986k gross; 9,256 MWh)</strong> settled at ex-ante <code>MPJ &lt; SSC</code> across 56 days (<strong>11.0%</strong> in October before winter prices rose above £106.47/MWh), and <strong>44.0% (£8.31M)</strong> occurred when the grid already had <strong>surplus power</strong> (<code>NIV &lt; 0</code>). Across 6 tight-margin Electricity Margin Notice (EMN) days (Panel B), NESO balancing offers jumped <strong>+95.9%</strong> while VTP P415 volumes <strong>fell −8.0%</strong> (within-SP correlation <code>r = +0.033</code>). Worse, because P415 has no locational signal, <strong>53.3% (5.5 GWh / £{scot['opposing_curtailment_comp_gbp']/1e3:.0f}k)</strong> of Scottish turn-down directly opposed active wind curtailment (Panel C), rising to <strong>71%</strong> during the Nov 24–27 constraint crisis.</p>
  <div class="fig-card">{inline_svg("03_market_price_and_grid_stress.svg")}</div>

  <!-- SECTION 2 -->
  <div class="sec-banner">Section 2: Baselines and Their Issues</div>

  <h3>2.1 How P415 Baselines Work — and Why They Break</h3>
  <p>P415 pays for the gap between a VTP's baseline estimate of expected demand (<strong><code>SEV</code></strong>) and actual metered consumption (<strong><code>QM</code></strong>). If daytime baselines are overstated — or if EV charging is simply shifted into un-notified overnight hours — settlement pays for phantom demand reductions. Because <strong>92.1% (£{m56['continuous_auditable_gbp']/1e6:.2f}M)</strong> of 56-day spend comes from VTPs that publish continuous 48-half-hour baselines every day, we can audit accuracy directly whenever a VTP is <strong>truly inactive</strong> (zero notification, delivery, BM action, or compensation) and <code>SEV</code> should match actual load <code>QM</code>.</p>

  <h3>2.2 Direct Proof: The Sat 10 Oct Pause &amp; Inactive Baseline Error</h3>
  <p>On settled <strong>Saturday 10 October 2026</strong>, wholesale prices fell to £5.31–£43.59/MWh from <strong>10:00 to 16:00</strong>, causing all 29 <code>AXLEENER</code> units to pause turn-down (zero wholesale notification, <code>wmi = 0</code>). On zero-PV <code>AXLE001</code> (14 pure-demand units), actual load <strong>never rose</strong> — staying flat at <strong>{o10['axle001_pause_qm_mwh']:.1f} MWh</strong> (matching active Saturdays Oct 3 &amp; 17) while its baseline remained <strong>{o10['axle001_pause_ratio']:.2f}× higher ({o10['axle001_pause_sev_mwh']:.1f} MWh</strong>; 3.92× across all 29 units). Across all 56 days (Panel B), credible controls achieve <strong>9.5%–13.9% WAPE</strong> (<code>VOLTALIS</code> 9.5%, <code>AXLE001</code> own overnight 12.5%, <code>ENOC</code> 13.9%), whereas active VTP daytime baselines miss by <strong>168.8%–188.7%</strong> (<code>ZENOBER1</code> 7,790% on sparse near-zero load). Matched cell comparisons show <strong>84.5% (<code>AXLEENER</code>) to 85.8% (<code>AXLE001</code>, 92.5% excl. DST)</strong> of claimed daytime turn-down already exists when paused (<code>wmi = 0</code>) — driven by <strong>static P0328 templates</strong> (<code>V__AAXLE001</code> stayed identical to 4 decimal places across all 48 half-hours on Sat=Sun weekends in both October and November).</p>
  <div class="fig-card">{inline_svg("04_sat10oct_pause_and_inactive_error.svg")}</div>

  <h3>2.3 Three Baseline Failure Modes — and Why Common Counter-Arguments Fail</h3>
  <p>The entire £18.64M settled pot splits cleanly into three failure modes (Figure 5):</p>
  <ul class="clean">
    <li><span class="badge b-red">Mode A · {m56['mode_a']['pct']:.1f}% (£{m56['mode_a']['gbp']/1e6:.2f}M)</span> <strong>Static / Inflated Templates</strong> (<code>AXLEENER</code>, <code>PWRVERSE</code>, <code>FLXVL824</code>): Actual EV load drops sharply at 05:00–06:00 while static daytime baselines stay flat, implying <strong>1.89×</strong> more 24-hour energy than <code>AXLEENER</code> households use (<strong>+{ec['AXLEENER']['net_24h_mwh']/1e3:.1f} GWh</strong> phantom surplus; <code>PWRVERSE</code> 2.29×).</li>
    <li><span class="badge b-amber">Mode B · {m56['mode_b']['pct']:.1f}% (£{m56['mode_b']['gbp']/1e6:.2f}M)</span> <strong>Hidden Overnight Rebound</strong> (<code>REFLEXI</code>, <code>LONDELEC</code>, <code>OPTIMO</code>): 24-hour energy is conserved (<code>REFLEXI</code> <strong>0.98×</strong>), shifting evening turn-down directly into un-notified overnight charging on <strong>56/56 nights</strong> (<strong>−35.9 GWh / £3.83M</strong> implied unsettled SSC on <code>REFLEXI</code>; <strong>92.6 GWh / £9.86M</strong> market-wide overnight). VTPs claim 95.0% positive when active vs 38.2% when inactive (+56.8 pp asymmetric selection).</li>
    <li><span class="badge b-purple">Mode C · {m56['mode_c']['pct']:.1f}% (£{m56['mode_c']['gbp']/1e6:.2f}M)</span> <strong>Sparse Self-Nominated Blind Spot</strong> (<code>POWONTEC</code>, <code>ZENOBER1</code>, <code>CAPTURE</code>, <code>EONEMUK</code>, <code>VOLTALIS</code>): Baselines are omitted (<code>SEV = 0</code>) on <strong>{bs['POWONTEC']['missing_sev_pct']:.1f}%–{bs['ZENOBER1']['missing_sev_pct']:.1f}%</strong> of inactive periods (and <code>POWONTEC</code> is 98.3% 2dp-quantised), preventing independent audit.</li>
  </ul>
  <div class="fig-card">{inline_svg("05_two_broken_baseline_shapes.svg")}</div>

  <div class="table-block">
    <p class="table-lead">Four common counter-arguments were directly tested on the 56-day data — and all four fail:</p>
    <table style="margin-top:0;">
      <thead>
        <tr>
          <th style="width:29%;">Common Counter-Argument</th>
          <th style="width:53%;">56-Day Empirical Test Result</th>
          <th style="width:18%;">Verdict</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><strong>Shrinking customer fleets</strong></td>
          <td>Every major fleet <em>grew</em> rapidly (Oct 1–7 → Nov 19–25): <code>AXLEENER</code> +83%, <code>LONDELEC</code> +81%, <code>REFLEXI</code> +111%, <code>PWRVERSE</code> +1,399%.</td>
          <td><span class="badge b-red">Refuted</span></td>
        </tr>
        <tr>
          <td><strong>Autumn cooling / weather</strong></td>
          <td>Passive control <code>ENOC</code> had only −2.8% bias across the exact same 56 days (colder weather raises demand).</td>
          <td><span class="badge b-red">Refuted</span></td>
        </tr>
        <tr>
          <td><strong>Rooftop solar PV export</strong></td>
          <td>Zero-PV <code>AXLE001</code> (0 export rows) still shows 168.8% WAPE; after sunset (18:30–23:00), bias remains +67.4%–72.5%.</td>
          <td><span class="badge b-red">Refuted</span></td>
        </tr>
        <tr>
          <td><strong>10-day lookback lag on growth</strong></td>
          <td>A 10-day trailing average of <code>REFLEXI</code>'s own load explains only −8.4% overnight lag vs −84.4% actual deficit.</td>
          <td><span class="badge b-red">Refuted</span></td>
        </tr>
      </tbody>
    </table>
  </div>

  <h3>2.4 No Remediation After Elexon Issue 127</h3>
  <p>Following Elexon raising <strong>Issue 127</strong> on <strong>30 October 2026</strong>, settled daily compensation did not fall — it jumped <strong>+{pc['TOTAL']['pct_change_oct_to_nov_sf']:.1f}%</strong> from <strong>£{pc['TOTAL']['oct_31d_avg_gbp_day']/1e3:.0f}k/day</strong> in October to <strong>£{pc['TOTAL']['nov_25d_sf_avg_gbp_day']/1e3:.0f}k/day (£{rnov['annualised_comp_m_gbp']:.0f}M/yr)</strong> in settled November. <code>LONDELEC</code> edited its template downward on Oct 30 and immediately turned P415 payouts ON for <strong>17 straight days</strong> (~£100k/day; +470% Nov SF avg), <code>REFLEXI</code> jumped <strong>+57.2%/day</strong> (deepening overnight rebound from −508 to −807 MWh/night), and <code>AXLEENER</code> grew <strong>+5.6%/day</strong> while keeping its daytime baseline at 2.74× actual load. Provisional early December (<code>Dec 1–10 II</code>) averaged £{dec['avg_daily_gbp']/1e3:.0f}k/day, hitting £{dec['dec_7_10_avg_daily_gbp']/1e3:.0f}k/day (£166M/yr) on Dec 7–10.</p>
  <div class="fig-card">{inline_svg("06_post_issue127_daily_acceleration.svg")}</div>

  <h3>2.5 Who Pays? The Supplier Mutualisation Cost Shift</h3>
  <p>Because P415 supplier compensation is a <strong>zero-sum mutualised pot</strong> (£{f7['total_p415_pot_gbp']/1e6:.2f}M over 56 days; £0.00 variance across 41 suppliers), inflated and rebounding EV baselines create a major cross-subsidy from commercial, industrial, and non-EV suppliers to the top three EV-tariff suppliers. <strong>Octopus Energy (+£5.80M / +£37.8M/yr, 3.22× demand share)</strong>, <strong>E.ON Next (+£2.18M / +£14.2M/yr, 2.59×)</strong>, and <strong>British Gas (+£0.98M / +£6.4M/yr, 1.44×)</strong> capture <strong>{f7['top3_ev_suppliers_share_pct']:.1f}%</strong> of all P415 payouts. Meanwhile, <strong>EDF Energy (−£1.15M)</strong>, <strong>TotalEnergies (−£0.97M)</strong>, <strong>Npower Commercial (−£0.90M)</strong>, <strong>Drax Energy Solutions (−£0.73M)</strong>, <strong>SmartestEnergy (−£0.72M)</strong>, <strong>ENGIE (−£0.46M)</strong>, and <strong>OVO Energy (−£0.46M)</strong> foot the bill — with industrial suppliers recovering just 0%–5% of their levy contributions (Drax has paid £4.00M over two years while recovering 0.46%).</p>
  <div class="fig-card">{inline_svg("07_supplier_mutualisation_cost_shift.svg")}</div>

  <div class="scope-box">
    <h3>Data, Methodology &amp; Policy Scope Note</h3>
    <ul>
      <li><strong>Unified 56-Day Settled Window:</strong> <code>2026-10-01</code> to <code>2026-11-25</code> (2 <code>R1</code> + 54 <code>SF</code> runs; {r56['net_qcv_mwh']:,.2f} MWh / £{r56['comp_gbp']:,.2f}), reconciling to <strong>£0.00</strong> across <code>bmu_sp_compensation</code>, <code>sbmu_baseline_sp</code>, and <code>party_daily_settlement.scvp</code>. Full 61-day sensitivity incl. 5 provisional <code>II</code> days (Nov 26–30) = £{r61['comp_gbp']/1e6:.2f}M (£{r61['daily_avg_comp_gbp']/1e3:.1f}k/d); 55 non-DST days = £335.0k/d. Early December (Dec 1–10) is provisional <code>II</code> macro data.</li>
      <li><strong>Sub-Window &amp; Definition Notes:</strong> Figures 3B–3C and direct BM VLP comparisons use 31 days of BMRS BOA data (Oct 6 &amp; Nov 1–30). Ex-ante <code>MPJ &lt; SSC</code> is consistently ~5.2% (£976k net / £986k gross; 9,256 MWh) across 56d (11.0% in Oct). Figure 7 shows pure P415 zero-sum transfers, excluding non-P415 Balancing Mechanism (<code>qsd</code>) clawbacks in raw <code>sccp</code> — chiefly {esc(coul['company_name'])} (<code>{coul['party_id']}</code>)'s −£1.06M Habitat BM battery charging adjustment (and +£80.0k on British Gas).</li>
      <li><strong>Public-Data Limits &amp; Issue 127 Priorities:</strong> Settlement data audits 92.1% of spend directly but cannot observe meter-level churn or unsubmitted periods on sparse Mode C VTPs (7.9%). Three targeted fixes under Elexon Issue 127 would address these defects: (1) mandate continuous 48-SP baseline disclosure for all P415 units, (2) account symmetrically for full-day/overnight rebound, and (3) validate EV baselines against audited randomised control groups.</li>
    </ul>
  </div>
</div>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------
def main() -> None:
    if not SEC1_JSON.exists() or not SEC2_JSON.exists():
        raise FileNotFoundError(f"Missing required JSON metrics: {SEC1_JSON} / {SEC2_JSON}")

    with open(SEC1_JSON, "r", encoding="utf-8") as f:
        s1 = json.load(f)
    with open(SEC2_JSON, "r", encoding="utf-8") as f:
        s2 = json.load(f)

    # Cross-JSON single-source-of-truth assertions
    r1 = s1["metadata"]["reconciliation_56d_settled"]
    r2 = s2["reconciliation"]["settled_56d"]
    assert abs(r1["comp_gbp"] - r2["comp_cashflow_gbp"]) < 1e-6, "56d comp_gbp mismatch between sec1 and sec2!"
    assert abs(r1["comp_gbp"] - 18642616.0) < 1e-6, "Unexpected 56d settled total!"
    assert abs(r1["recon_diff_bmu_vs_scvp_gbp"]) < 1e-6, "Non-zero reconciliation variance in sec1!"
    assert abs(r2["bmu_minus_scvp_gbp"]) < 1e-6, "Non-zero reconciliation variance in sec2!"
    assert abs(s2["figure_7_mutualisation"]["zero_sum_variance_gbp"]) < 1e-6, "Non-zero mutualisation variance!"

    FIG_DIR.mkdir(parents=True, exist_ok=True)

    builders = [
        ("01_scale_history_and_actors.svg", lambda: make_fig1(s1)),
        ("02_clockwork_and_tariff_timers.svg", lambda: make_fig2(s1)),
        ("03_market_price_and_grid_stress.svg", lambda: make_fig3(s1)),
        ("04_sat10oct_pause_and_inactive_error.svg", lambda: make_fig4(s2)),
        ("05_two_broken_baseline_shapes.svg", lambda: make_fig5(s2)),
        ("06_post_issue127_daily_acceleration.svg", lambda: make_fig6(s2)),
        ("07_supplier_mutualisation_cost_shift.svg", lambda: make_fig7(s2)),
    ]

    svgs: dict[str, str] = {}
    for fname, fn in builders:
        content = fn()
        stats = verify_svg_layout(content, fname)
        out_path = FIG_DIR / fname
        out_path.write_text(content, encoding="utf-8")
        svgs[fname] = content
        print(f"[OK] {out_path.relative_to(REPO_ROOT)} ({stats['text_count']} text nodes, 0 OOB, 0 overlaps)")

    md_text = build_markdown(s1, s2)
    MD_OUT.write_text(md_text, encoding="utf-8")
    print(f"[OK] {MD_OUT.relative_to(REPO_ROOT)} ({len(md_text):,} chars)")

    html_text = build_html(s1, s2, svgs)
    HTML_OUT.write_text(html_text, encoding="utf-8")
    print(f"[OK] {HTML_OUT.relative_to(REPO_ROOT)} ({len(html_text):,} chars)")

    if not CHROME_BIN.exists():
        raise FileNotFoundError(f"Headless Chrome not found at {CHROME_BIN}")

    cmd = [
        str(CHROME_BIN),
        "--headless=new",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={PDF_OUT}",
        HTML_OUT.resolve().as_uri(),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not PDF_OUT.exists():
        print(res.stdout, res.stderr, file=sys.stderr)
        raise RuntimeError(f"Chrome PDF rendering failed (exit {res.returncode})")

    print(f"[OK] {PDF_OUT.relative_to(REPO_ROOT)} ({PDF_OUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
