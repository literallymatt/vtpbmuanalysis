#!/usr/bin/env python3
"""
NESO Balancing Actions (BOAs) vs. Virtual Trading Party (VTP) Activity Analysis.

Pure Python standard-library, reproducible analysis pipeline investigating whether
VTP wholesale turn-down (P415) and direct Balancing Mechanism actions align with
NESO balancing actions across the 31-day autumn window (2026-10-06 + Nov 2026).

Callable both as a CLI:
    python3 scripts/generate_boa_vtp_analysis.py
and as an importable function:
    from scripts.generate_boa_vtp_analysis import run_analysis
    metrics = run_analysis(db_path, out_dir, report_path)
"""

from __future__ import annotations

import argparse
import collections
import datetime
import html
import json
import math
import pathlib
import sqlite3
import statistics
import xml.etree.ElementTree as ET
from typing import Any

# ---------------------------------------------------------------------------
# Paths & Constants
# ---------------------------------------------------------------------------
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = REPO_ROOT / "data" / "vtp_analysis.db"
DEFAULT_OUT_DIR = REPO_ROOT / "reports" / "boa_vtp"
DEFAULT_REPORT_PATH = REPO_ROOT / "reports" / "boa_vtp_analysis.md"

EPS = 1e-9

# 6 autumn Electricity Margin Notice (EMN) dates in the 31-day window
EMN_DATES: dict[str, dict[str, Any]] = {
    "2026-10-06": {
        "category": "tight_margin",
        "label": "Oct 6 (15:00-23:00)",
        "sp_start": 31,
        "sp_end": 46,
    },
    "2026-11-09": {
        "category": "tight_margin",
        "label": "Nov 9 (08:00-11:00)",
        "sp_start": 17,
        "sp_end": 22,
    },
    "2026-11-24": {
        "category": "constraint",
        "label": "Nov 24 (grid constraint)",
        "sp_start": 33,
        "sp_end": 40,
    },
    "2026-11-25": {
        "category": "constraint",
        "label": "Nov 25 (grid constraint)",
        "sp_start": 33,
        "sp_end": 40,
    },
    "2026-11-26": {
        "category": "constraint",
        "label": "Nov 26 (grid constraint)",
        "sp_start": 33,
        "sp_end": 40,
    },
    "2026-11-27": {
        "category": "constraint",
        "label": "Nov 27 (grid constraint)",
        "sp_start": 33,
        "sp_end": 40,
    },
}

CONSTRAINT_EMN_DATES = {"2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"}

GSP_NAMES: dict[str, str] = {
    "A": "Eastern England",
    "B": "East Midlands",
    "C": "London",
    "D": "Merseyside & N Wales",
    "E": "West Midlands",
    "F": "North East England",
    "G": "North West England",
    "H": "Southern England",
    "J": "South East England",
    "K": "South Wales",
    "L": "South West England",
    "M": "Yorkshire",
    "N": "Southern Scotland",
    "P": "Northern Scotland",
}
GSP_ORDER = ["A", "B", "C", "D", "E", "F", "G", "H", "J", "K", "L", "M", "N", "P"]
SCOTLAND_GSPS = {"N", "P"}

# Semantic palette (clean editorial style)
C_NAVY = "#1E3A5F"
C_BLUE = "#2563EB"
C_BLUE_SOFT = "#DBEAFE"
C_TEAL = "#0D9488"
C_TEAL_SOFT = "#CCFBF1"
C_AMBER = "#D97706"
C_AMBER_SOFT = "#FEF3C7"
C_CRIMSON = "#C81E1E"
C_CRIMSON_SOFT = "#FEE2E2"
C_PURPLE = "#6D28D9"
C_INK = "#0F172A"
C_SUB = "#475569"
C_MUTED = "#64748B"
C_GRID = "#E2E8F0"
C_BG = "#FFFFFF"
C_SURFACE = "#F8FAFC"
FONT_SANS = "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"


# ---------------------------------------------------------------------------
# Statistical Helpers (Pure Stdlib)
# ---------------------------------------------------------------------------
def _safe_float(v: Any, default: float = 0.0) -> float:
    if v is None:
        return default
    try:
        f = float(v)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return default


def pearson_r(xs: list[float], ys: list[float]) -> float | None:
    """Compute Pearson correlation coefficient, or None if variance is zero."""
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= EPS or syy <= EPS:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    r = sxy / math.sqrt(sxx * syy)
    return max(-1.0, min(1.0, r))


def _average_ranks(vals: list[float]) -> list[float]:
    """Compute 1-based average ranks handling ties."""
    n = len(vals)
    indexed = sorted(enumerate(vals), key=lambda t: t[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def spearman_rho(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    return pearson_r(_average_ranks(xs), _average_ranks(ys))


def within_sp_pearson_r(
    sps: list[int], xs: list[float], ys: list[float]
) -> dict[str, Any]:
    """
    Compare values at the SAME half-hour across different days.

    Removes each half-hour's average level (stripping out the routine time-of-day
    pattern) and computes:
      - pooled_r: Pearson r on the demeaned residuals across all half-hours
      - mean_sp_r: simple average of individual half-hour Pearson r values
      - valid_sps: number of half-hours where both series had variation
    """
    by_sp_x: dict[int, list[float]] = collections.defaultdict(list)
    by_sp_y: dict[int, list[float]] = collections.defaultdict(list)
    for sp, x, y in zip(sps, xs, ys):
        by_sp_x[sp].append(x)
        by_sp_y[sp].append(y)

    mean_x = {sp: sum(v) / len(v) for sp, v in by_sp_x.items()}
    mean_y = {sp: sum(v) / len(v) for sp, v in by_sp_y.items()}

    dx = [x - mean_x[sp] for sp, x in zip(sps, xs)]
    dy = [y - mean_y[sp] for sp, y in zip(sps, ys)]
    pooled = pearson_r(dx, dy)

    sp_rs = []
    for sp in sorted(by_sp_x):
        r_sp = pearson_r(by_sp_x[sp], by_sp_y[sp])
        if r_sp is not None:
            sp_rs.append(r_sp)

    return {
        "pooled_r": round(pooled, 4) if pooled is not None else None,
        "mean_sp_r": round(sum(sp_rs) / len(sp_rs), 4) if sp_rs else None,
        "valid_sps": len(sp_rs),
        "n": len(xs),
    }


def sp_to_clock(sp: int) -> str:
    """Convert half-hour period (1..48) to HH:MM start time."""
    mins = (sp - 1) * 30
    return f"{(mins // 60) % 24:02d}:{mins % 60:02d}"


def _norm_gsp(g: str | None) -> str:
    if not g:
        return "UNMAPPED"
    g2 = g.strip().lstrip("_").upper()
    return g2 if g2 else "UNMAPPED"


def _round_or_none(v: float | None, digits: int = 2) -> float | None:
    return round(v, digits) if v is not None else None


# ---------------------------------------------------------------------------
# Core Data Extraction & Computation
# ---------------------------------------------------------------------------
def compute_all_metrics(
    con: sqlite3.Connection,
    dates: list[str] | None = None,
) -> dict[str, Any]:
    cur = con.cursor()

    if dates is None:
        date_rows = cur.execute(
            "SELECT DISTINCT settlement_date FROM sp_balancing_summary ORDER BY settlement_date"
        ).fetchall()
        dates = [r[0] for r in date_rows]

    if not dates:
        raise ValueError("No rows found in sp_balancing_summary for the requested window.")

    placeholders = ",".join("?" for _ in dates)

    # 1. Load half-hourly balancing summary + market prices + P415 totals
    sp_bal_rows = cur.execute(
        f"""
        SELECT
            b.settlement_date, b.sp,
            b.offer_mwh, b.bid_mwh, b.net_boa_mwh,
            b.offer_so_mwh, b.offer_energy_mwh,
            b.bid_so_mwh, b.bid_energy_mwh,
            b.offer_vwap, b.bid_vwap,
            b.offer_so_vwap, b.offer_energy_vwap,
            b.bid_so_vwap, b.bid_energy_vwap,
            b.max_offer_price, b.min_bid_price,
            b.offer_cost_gbp, b.bid_cost_gbp,
            b.offer_count, b.bid_count,
            b.bsad_offer_mwh, b.bsad_bid_mwh,
            COALESCE(m.ssc, 0.0) AS ssc,
            COALESCE(m.sbp, 0.0) AS sbp,
            COALESCE(m.ssp, 0.0) AS ssp,
            COALESCE(m.mpj, 0.0) AS mpj,
            COALESCE(m.qcvj, 0.0) AS market_qcvj,
            COALESCE(m.scvj, 0.0) AS market_scvj,
            COALESCE(m.tot_demand, 0.0) AS tot_demand,
            COALESCE(m.nivj, 0.0) AS nivj
        FROM sp_balancing_summary b
        LEFT JOIN sp_market_data m
          ON b.settlement_date = m.settlement_date AND b.sp = m.sp
        WHERE b.settlement_date IN ({placeholders})
        ORDER BY b.settlement_date, b.sp
        """,
        dates,
    ).fetchall()

    # Load optional N2EX Day-Ahead prices if sp_day_ahead_prices table exists
    has_da_table = bool(
        cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sp_day_ahead_prices'"
        ).fetchone()
    )
    da_by_sp: dict[tuple[str, int], float] = {}
    if has_da_table:
        for d, sp, dap in cur.execute(
            f"SELECT settlement_date, sp, da_price_gbp_mwh FROM sp_day_ahead_prices WHERE settlement_date IN ({placeholders})",
            dates,
        ).fetchall():
            da_by_sp[(d, int(sp))] = _safe_float(dap)

    # Load P415 totals per (settlement_date, sp) from sbmu_baseline_sp
    sbmu_sp_rows = cur.execute(
        f"""
        SELECT settlement_date, sp,
               SUM(qcv) AS qcv_mwh,
               SUM(qdei) AS qdei_mwh,
               SUM(qm) AS qm_mwh
        FROM sbmu_baseline_sp
        WHERE settlement_date IN ({placeholders})
        GROUP BY settlement_date, sp
        """,
        dates,
    ).fetchall()
    sbmu_by_sp = {
        (d, sp): (_safe_float(qcv), _safe_float(qdei), _safe_float(qm))
        for d, sp, qcv, qdei, qm in sbmu_sp_rows
    }

    # Check bmu_sp_compensation totals for reconciliation
    comp_check = cur.execute(
        f"""
        SELECT COUNT(*), COALESCE(SUM(qcv), 0.0), COALESCE(SUM(comp_cashflow), 0.0)
        FROM bmu_sp_compensation
        WHERE settlement_date IN ({placeholders})
        """,
        dates,
    ).fetchone()
    comp_rows_n = int(comp_check[0])
    comp_qcv_total = _safe_float(comp_check[1])
    comp_gbp_total = _safe_float(comp_check[2])

    # Build unified half-hour records
    sp_records: list[dict[str, Any]] = []
    for row in sp_bal_rows:
        (
            d, sp,
            offer_mwh, bid_mwh, net_boa_mwh,
            offer_so_mwh, offer_energy_mwh,
            bid_so_mwh, bid_energy_mwh,
            offer_vwap, bid_vwap,
            offer_so_vwap, offer_energy_vwap,
            bid_so_vwap, bid_energy_vwap,
            max_offer_price, min_bid_price,
            offer_cost_gbp, bid_cost_gbp,
            offer_count, bid_count,
            bsad_offer_mwh, bsad_bid_mwh,
            ssc, sbp, ssp, mpj,
            market_qcvj, market_scvj, tot_demand, nivj,
        ) = row
        qcv_mwh, qdei_mwh, qm_mwh = sbmu_by_sp.get((d, sp), (0.0, 0.0, 0.0))
        comp_gbp = qcv_mwh * _safe_float(ssc)
        sp_records.append(
            {
                "date": d,
                "sp": int(sp),
                "offer_mwh": _safe_float(offer_mwh),
                "bid_mwh": _safe_float(bid_mwh),
                "abs_bid_mwh": abs(_safe_float(bid_mwh)),
                "net_boa_mwh": _safe_float(net_boa_mwh),
                "offer_so_mwh": _safe_float(offer_so_mwh),
                "offer_energy_mwh": _safe_float(offer_energy_mwh),
                "bid_so_mwh": _safe_float(bid_so_mwh),
                "abs_bid_so_mwh": abs(_safe_float(bid_so_mwh)),
                "bid_energy_mwh": _safe_float(bid_energy_mwh),
                "abs_bid_energy_mwh": abs(_safe_float(bid_energy_mwh)),
                "offer_vwap": _safe_float(offer_vwap),
                "bid_vwap": _safe_float(bid_vwap),
                "offer_so_vwap": _safe_float(offer_so_vwap),
                "offer_energy_vwap": _safe_float(offer_energy_vwap),
                "bid_so_vwap": _safe_float(bid_so_vwap),
                "bid_energy_vwap": _safe_float(bid_energy_vwap),
                "max_offer_price": _safe_float(max_offer_price),
                "min_bid_price": _safe_float(min_bid_price),
                "offer_cost_gbp": _safe_float(offer_cost_gbp),
                "bid_cost_gbp": _safe_float(bid_cost_gbp),
                "offer_count": int(offer_count or 0),
                "bid_count": int(bid_count or 0),
                "bsad_offer_mwh": _safe_float(bsad_offer_mwh),
                "bsad_bid_mwh": _safe_float(bsad_bid_mwh),
                "ssc": _safe_float(ssc),
                "sbp": _safe_float(sbp),
                "ssp": _safe_float(ssp),
                "mpj": _safe_float(mpj),
                "da_price": da_by_sp.get((d, int(sp))),
                "market_qcvj": _safe_float(market_qcvj),
                "market_scvj": _safe_float(market_scvj),
                "tot_demand": _safe_float(tot_demand),
                "nivj": _safe_float(nivj),
                "qcv_mwh": qcv_mwh,
                "qdei_mwh": qdei_mwh,
                "qm_mwh": qm_mwh,
                "comp_gbp": comp_gbp,
            }
        )

    # Window summary & reconciliation
    tot_qcv = sum(r["qcv_mwh"] for r in sp_records)
    tot_qdei = sum(r["qdei_mwh"] for r in sp_records)
    tot_qm = sum(r["qm_mwh"] for r in sp_records)
    tot_comp_gbp = sum(r["comp_gbp"] for r in sp_records)
    tot_market_qcvj = sum(r["market_qcvj"] for r in sp_records)
    tot_market_scvj = sum(r["market_scvj"] for r in sp_records)

    tot_offer_mwh = sum(r["offer_mwh"] for r in sp_records)
    tot_bid_mwh = sum(r["bid_mwh"] for r in sp_records)
    tot_net_boa_mwh = sum(r["net_boa_mwh"] for r in sp_records)
    tot_offer_so_mwh = sum(r["offer_so_mwh"] for r in sp_records)
    tot_offer_energy_mwh = sum(r["offer_energy_mwh"] for r in sp_records)
    tot_bid_so_mwh = sum(r["bid_so_mwh"] for r in sp_records)
    tot_bid_energy_mwh = sum(r["bid_energy_mwh"] for r in sp_records)
    tot_offer_cost_gbp = sum(r["offer_cost_gbp"] for r in sp_records)
    tot_bid_cost_gbp = sum(r["bid_cost_gbp"] for r in sp_records)
    tot_bsad_offer_mwh = sum(r["bsad_offer_mwh"] for r in sp_records)
    tot_bsad_bid_mwh = sum(r["bsad_bid_mwh"] for r in sp_records)

    mkt_offer_vwap = (tot_offer_cost_gbp / tot_offer_mwh) if tot_offer_mwh > EPS else 0.0
    mkt_bid_vwap = (
        (tot_bid_cost_gbp / tot_bid_mwh) if abs(tot_bid_mwh) > EPS else 0.0
    )  # bid_cost = sum(vol * price) where vol < 0, so cost/vol = weighted price
    avg_sbp = statistics.mean(r["sbp"] for r in sp_records)
    avg_mpj = statistics.mean(r["mpj"] for r in sp_records)
    avg_ssc = statistics.mean(r["ssc"] for r in sp_records)

    summary = {
        "days": len(dates),
        "dates": dates,
        "sp_count": len(sp_records),
        "vtp_qcv_mwh": round(tot_qcv, 4),
        "vtp_qdei_mwh": round(tot_qdei, 4),
        "vtp_qm_mwh": round(tot_qm, 4),
        "vtp_comp_gbp": round(tot_comp_gbp, 2),
        "market_qcvj_mwh": round(tot_market_qcvj, 4),
        "market_scvj_gbp": round(tot_market_scvj, 2),
        "bmu_comp_rows": comp_rows_n,
        "bmu_comp_qcv_mwh": round(comp_qcv_total, 4),
        "bmu_comp_gbp": round(comp_gbp_total, 2),
        "offer_mwh": round(tot_offer_mwh, 2),
        "bid_mwh": round(tot_bid_mwh, 2),
        "net_boa_mwh": round(tot_net_boa_mwh, 2),
        "offer_so_mwh": round(tot_offer_so_mwh, 2),
        "offer_energy_mwh": round(tot_offer_energy_mwh, 2),
        "bid_so_mwh": round(tot_bid_so_mwh, 2),
        "bid_energy_mwh": round(tot_bid_energy_mwh, 2),
        "bsad_offer_mwh": round(tot_bsad_offer_mwh, 2),
        "bsad_bid_mwh": round(tot_bsad_bid_mwh, 2),
        "offer_cost_gbp": round(tot_offer_cost_gbp, 2),
        "bid_cost_gbp": round(tot_bid_cost_gbp, 2),
        "offer_vwap_gbp_mwh": round(mkt_offer_vwap, 2),
        "bid_vwap_gbp_mwh": round(mkt_bid_vwap, 2),
        "avg_sbp_gbp_mwh": round(avg_sbp, 2),
        "avg_mpj_gbp_mwh": round(avg_mpj, 2),
        "avg_ssc_gbp_mwh": round(avg_ssc, 2),
        "offer_so_share_pct": round(
            100.0 * tot_offer_so_mwh / tot_offer_mwh, 2
        ) if tot_offer_mwh > EPS else 0.0,
        "bid_so_share_pct": round(
            100.0 * abs(tot_bid_so_mwh) / abs(tot_bid_mwh), 2
        ) if abs(tot_bid_mwh) > EPS else 0.0,
        "vtp_qcv_pct_of_offers": round(
            100.0 * tot_qcv / tot_offer_mwh, 2
        ) if tot_offer_mwh > EPS else 0.0,
    }

    # -----------------------------------------------------------------------
    # PART 1: Market-wide Balancing Actions vs. VTP P415 Activity
    # -----------------------------------------------------------------------
    balancing_metrics_spec = [
        ("offer_mwh", "NESO turn-up volume (Offers MWh)", None),
        ("offer_energy_mwh", "Energy-shortage Offers (MWh)", None),
        ("offer_so_mwh", "Grid-constraint Offers (SO-flagged MWh)", None),
        ("abs_bid_mwh", "NESO turn-down volume (|Bids| MWh)", None),
        ("abs_bid_so_mwh", "Grid-constraint Bids (|SO Bids| MWh)", None),
        ("net_boa_mwh", "Net balancing volume (Offers + Bids MWh)", None),
        ("offer_vwap", "Average Offer price (£/MWh)", "offer_mwh"),
        ("bid_vwap", "Average Bid price (£/MWh)", "abs_bid_mwh"),
        ("max_offer_price", "Highest Offer price (£/MWh)", "offer_mwh"),
        ("sbp", "System Buy Price (SBP £/MWh)", None),
        ("mpj", "Wholesale Market Price (MPJ £/MWh)", None),
    ]

    vtp_targets = ["qcv_mwh", "qdei_mwh", "qm_mwh", "comp_gbp"]
    market_correlations: dict[str, dict[str, Any]] = {}

    for target in vtp_targets:
        market_correlations[target] = {}
        for col, label, nonzero_filter in balancing_metrics_spec:
            if nonzero_filter:
                sub = [r for r in sp_records if r[nonzero_filter] > EPS]
            else:
                sub = sp_records
            xs = [r[target] for r in sub]
            ys = [r[col] for r in sub]
            sps = [r["sp"] for r in sub]
            raw_r = pearson_r(xs, ys)
            raw_rho = spearman_rho(xs, ys)
            ctrl = within_sp_pearson_r(sps, xs, ys)
            market_correlations[target][col] = {
                "label": label,
                "n": len(sub),
                "raw_r": round(raw_r, 4) if raw_r is not None else None,
                "raw_rho": round(raw_rho, 4) if raw_rho is not None else None,
                "within_sp_r": ctrl["pooled_r"],
                "mean_sp_r": ctrl["mean_sp_r"],
                "valid_sps": ctrl["valid_sps"],
            }

    # Per-VTP breakdown (all active P415 VTPs with qcv > 0)
    party_sp_rows = cur.execute(
        f"""
        SELECT b.sec_party_id, b.settlement_date, b.sp,
               SUM(b.qcv) AS qcv_mwh,
               SUM(b.qdei) AS qdei_mwh,
               SUM(b.qm) AS qm_mwh
        FROM sbmu_baseline_sp b
        WHERE b.settlement_date IN ({placeholders})
        GROUP BY b.sec_party_id, b.settlement_date, b.sp
        """,
        dates,
    ).fetchall()

    party_totals: dict[str, dict[str, float]] = collections.defaultdict(
        lambda: {"qcv_mwh": 0.0, "qdei_mwh": 0.0, "qm_mwh": 0.0, "comp_gbp": 0.0}
    )
    party_sp_map: dict[str, dict[tuple[str, int], float]] = collections.defaultdict(dict)
    sp_ssc_map = {(r["date"], r["sp"]): r["ssc"] for r in sp_records}
    sp_key_list = [(r["date"], r["sp"]) for r in sp_records]

    for party, d, sp, qcv, qdei, qm in party_sp_rows:
        qcv_f = _safe_float(qcv)
        qdei_f = _safe_float(qdei)
        qm_f = _safe_float(qm)
        ssc_f = sp_ssc_map.get((d, int(sp)), 0.0)
        party_totals[party]["qcv_mwh"] += qcv_f
        party_totals[party]["qdei_mwh"] += qdei_f
        party_totals[party]["qm_mwh"] += qm_f
        party_totals[party]["comp_gbp"] += qcv_f * ssc_f
        party_sp_map[party][(d, int(sp))] = qcv_f

    active_parties = sorted(
        [p for p, t in party_totals.items() if abs(t["qcv_mwh"]) > EPS],
        key=lambda p: party_totals[p]["qcv_mwh"],
        reverse=True,
    )

    per_vtp_breakdown: list[dict[str, Any]] = []
    sps_all = [r["sp"] for r in sp_records]
    col_vecs = {
        c: [r[c] for r in sp_records]
        for c in ("offer_mwh", "offer_energy_mwh", "offer_so_mwh", "net_boa_mwh", "offer_vwap", "max_offer_price", "sbp", "mpj")
    }
    offer_pos_idx = [i for i, r in enumerate(sp_records) if r["offer_mwh"] > EPS]

    for party in active_parties:
        pmap = party_sp_map[party]
        vec = [pmap.get(k, 0.0) for k in sp_key_list]
        t = party_totals[party]
        corrs: dict[str, dict[str, float | None]] = {}
        for col in ("offer_mwh", "offer_energy_mwh", "offer_so_mwh", "net_boa_mwh", "sbp", "mpj"):
            raw_r = pearson_r(vec, col_vecs[col])
            ctrl = within_sp_pearson_r(sps_all, vec, col_vecs[col])
            corrs[col] = {
                "raw_r": round(raw_r, 4) if raw_r is not None else None,
                "within_sp_r": ctrl["pooled_r"],
            }
        for col in ("offer_vwap", "max_offer_price"):
            v_sub = [vec[i] for i in offer_pos_idx]
            y_sub = [col_vecs[col][i] for i in offer_pos_idx]
            s_sub = [sps_all[i] for i in offer_pos_idx]
            raw_r = pearson_r(v_sub, y_sub)
            ctrl = within_sp_pearson_r(s_sub, v_sub, y_sub)
            corrs[col] = {
                "raw_r": round(raw_r, 4) if raw_r is not None else None,
                "within_sp_r": ctrl["pooled_r"],
            }

        per_vtp_breakdown.append(
            {
                "party_id": party,
                "qcv_mwh": round(t["qcv_mwh"], 2),
                "qdei_mwh": round(t["qdei_mwh"], 2),
                "comp_gbp": round(t["comp_gbp"], 2),
                "qcv_share_pct": round(100.0 * t["qcv_mwh"] / tot_qcv, 2) if tot_qcv > EPS else 0.0,
                "active_sps": sum(1 for v in vec if v > EPS),
                "correlations": corrs,
            }
        )

    # -----------------------------------------------------------------------
    # PART 2: EMN Days vs. Normal Days & Regional (GSP Group) Alignment
    # -----------------------------------------------------------------------
    emn_present = [d for d in dates if d in EMN_DATES]
    normal_dates = [
        d for d in dates
        if d not in EMN_DATES and datetime.date.fromisoformat(d).weekday() < 5
    ]
    constraint_emn_present = [d for d in dates if d in CONSTRAINT_EMN_DATES]

    by_date: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in sp_records:
        by_date[r["date"]].append(r)

    def _agg_days(day_list: list[str]) -> dict[str, Any]:
        if not day_list:
            return {"days": 0}
        recs = [r for d in day_list for r in by_date[d]]
        nd = len(day_list)
        off = sum(r["offer_mwh"] for r in recs)
        off_so = sum(r["offer_so_mwh"] for r in recs)
        off_en = sum(r["offer_energy_mwh"] for r in recs)
        bid = sum(r["bid_mwh"] for r in recs)
        bid_so = sum(r["bid_so_mwh"] for r in recs)
        net = sum(r["net_boa_mwh"] for r in recs)
        qcv = sum(r["qcv_mwh"] for r in recs)
        qdei = sum(r["qdei_mwh"] for r in recs)
        comp = sum(r["comp_gbp"] for r in recs)
        off_cost = sum(r["offer_cost_gbp"] for r in recs)
        qcv_mid_cost = sum(r["qcv_mwh"] * r["mpj"] for r in recs)
        da_recs = [r for r in recs if r.get("da_price") is not None]
        da_qcv = sum(r["qcv_mwh"] for r in da_recs)
        qcv_da_cost = sum(r["qcv_mwh"] * float(r["da_price"]) for r in da_recs)
        return {
            "days": nd,
            "qcv_mwh_per_day": round(qcv / nd, 2),
            "qdei_mwh_per_day": round(qdei / nd, 2),
            "comp_gbp_per_day": round(comp / nd, 2),
            "offer_mwh_per_day": round(off / nd, 2),
            "offer_so_mwh_per_day": round(off_so / nd, 2),
            "offer_energy_mwh_per_day": round(off_en / nd, 2),
            "bid_mwh_per_day": round(bid / nd, 2),
            "bid_so_mwh_per_day": round(bid_so / nd, 2),
            "net_boa_mwh_per_day": round(net / nd, 2),
            "offer_vwap": round(off_cost / off, 2) if off > EPS else 0.0,
            "vtp_mid_vwap": round(qcv_mid_cost / qcv, 2) if qcv > EPS else 0.0,
            "vtp_da_vwap": round(qcv_da_cost / da_qcv, 2) if da_qcv > EPS else None,
            "avg_ssc": round(statistics.mean(r["ssc"] for r in recs), 2),
            "max_offer_price_peak": round(max((r["max_offer_price"] for r in recs), default=0.0), 2),
            "avg_sbp": round(statistics.mean(r["sbp"] for r in recs), 2),
            "avg_mpj": round(statistics.mean(r["mpj"] for r in recs), 2),
        }

    emn_summary = _agg_days(emn_present)
    normal_summary = _agg_days(normal_dates)
    constraint_emn_summary = _agg_days(constraint_emn_present)

    # Individual EMN day stats + exact EMN window comparison vs normal days at same SPs
    emn_day_details: list[dict[str, Any]] = []
    normal_by_sp: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    for d in normal_dates:
        for r in by_date[d]:
            normal_by_sp[r["sp"]].append(r)

    for d in emn_present:
        info = EMN_DATES[d]
        recs = by_date[d]
        w_recs = [r for r in recs if info["sp_start"] <= r["sp"] <= info["sp_end"]]
        # Normal-day benchmark over the exact same SPs
        norm_w_qcv = sum(
            statistics.mean(x["qcv_mwh"] for x in normal_by_sp[sp])
            for sp in range(info["sp_start"], info["sp_end"] + 1)
            if normal_by_sp[sp]
        )
        norm_w_offer = sum(
            statistics.mean(x["offer_mwh"] for x in normal_by_sp[sp])
            for sp in range(info["sp_start"], info["sp_end"] + 1)
            if normal_by_sp[sp]
        )
        w_qcv = sum(r["qcv_mwh"] for r in w_recs)
        w_offer = sum(r["offer_mwh"] for r in w_recs)
        w_offer_cost = sum(r["offer_cost_gbp"] for r in w_recs)
        w_qcv_mid_cost = sum(r["qcv_mwh"] * r["mpj"] for r in w_recs)
        w_da_recs = [r for r in w_recs if r.get("da_price") is not None]
        w_da_qcv = sum(r["qcv_mwh"] for r in w_da_recs)
        w_qcv_da_cost = sum(r["qcv_mwh"] * float(r["da_price"]) for r in w_da_recs)
        w_max_offer_price = max((r["max_offer_price"] for r in w_recs), default=0.0)
        day_qcv = sum(r["qcv_mwh"] for r in recs)
        day_offer = sum(r["offer_mwh"] for r in recs)
        day_offer_so = sum(r["offer_so_mwh"] for r in recs)
        day_bid_so = sum(r["bid_so_mwh"] for r in recs)
        day_off_cost = sum(r["offer_cost_gbp"] for r in recs)

        emn_day_details.append(
            {
                "date": d,
                "label": info["label"],
                "category": info["category"],
                "window_sp_start": info["sp_start"],
                "window_sp_end": info["sp_end"],
                "day_qcv_mwh": round(day_qcv, 2),
                "day_qcv_vs_normal_pct": round(
                    100.0 * (day_qcv - normal_summary["qcv_mwh_per_day"]) / normal_summary["qcv_mwh_per_day"],
                    2,
                ) if normal_summary.get("qcv_mwh_per_day", 0) > EPS else None,
                "day_offer_mwh": round(day_offer, 2),
                "day_offer_so_mwh": round(day_offer_so, 2),
                "day_bid_so_mwh": round(day_bid_so, 2),
                "day_offer_vwap": round(day_off_cost / day_offer, 2) if day_offer > EPS else 0.0,
                "day_max_offer_price": round(max((r["max_offer_price"] for r in recs), default=0.0), 2),
                "day_avg_sbp": round(statistics.mean(r["sbp"] for r in recs), 2),
                "window_qcv_mwh": round(w_qcv, 2),
                "normal_window_qcv_mwh": round(norm_w_qcv, 2),
                "window_qcv_vs_normal_pct": round(
                    100.0 * (w_qcv - norm_w_qcv) / norm_w_qcv, 2
                ) if norm_w_qcv > EPS else None,
                "window_offer_mwh": round(w_offer, 2),
                "normal_window_offer_mwh": round(norm_w_offer, 2),
                "window_offer_vs_normal_pct": round(
                    100.0 * (w_offer - norm_w_offer) / norm_w_offer, 2
                ) if norm_w_offer > EPS else None,
                "window_boa_offer_vwap": round(w_offer_cost / w_offer, 2) if w_offer > EPS else 0.0,
                "window_vtp_mid_vwap": round(w_qcv_mid_cost / w_qcv, 2) if w_qcv > EPS else 0.0,
                "window_vtp_da_vwap": round(w_qcv_da_cost / w_da_qcv, 2) if w_da_qcv > EPS else None,
                "window_max_offer_price": round(w_max_offer_price, 2),
            }
        )

    # Half-hourly average profiles (SP 1..48): EMN vs Normal weekdays (all EMNs + pure November EMNs)
    sp_profiles: list[dict[str, Any]] = []
    nov_sp_profiles: list[dict[str, Any]] = []
    emn_by_sp: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    nov_emn_present = [d for d in emn_present if d.startswith("2026-11-")]
    nov_emn_summary = _agg_days(nov_emn_present)
    nov_emn_by_sp: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    for d in emn_present:
        for r in by_date[d]:
            emn_by_sp[r["sp"]].append(r)
            if d.startswith("2026-11-"):
                nov_emn_by_sp[r["sp"]].append(r)

    all_sps = sorted({r["sp"] for r in sp_records})
    for sp in all_sps:
        e_list = emn_by_sp.get(sp, [])
        ne_list = nov_emn_by_sp.get(sp, [])
        n_list = normal_by_sp.get(sp, [])
        sp_profiles.append(
            {
                "sp": sp,
                "clock": sp_to_clock(sp),
                "emn_qcv_mwh": round(statistics.mean(r["qcv_mwh"] for r in e_list), 3) if e_list else 0.0,
                "normal_qcv_mwh": round(statistics.mean(r["qcv_mwh"] for r in n_list), 3) if n_list else 0.0,
                "emn_offer_mwh": round(statistics.mean(r["offer_mwh"] for r in e_list), 2) if e_list else 0.0,
                "normal_offer_mwh": round(statistics.mean(r["offer_mwh"] for r in n_list), 2) if n_list else 0.0,
                "emn_sbp": round(statistics.mean(r["sbp"] for r in e_list), 2) if e_list else 0.0,
                "normal_sbp": round(statistics.mean(r["sbp"] for r in n_list), 2) if n_list else 0.0,
            }
        )
        nov_sp_profiles.append(
            {
                "sp": sp,
                "clock": sp_to_clock(sp),
                "emn_qcv_mwh": round(statistics.mean(r["qcv_mwh"] for r in ne_list), 3) if ne_list else 0.0,
                "normal_qcv_mwh": round(statistics.mean(r["qcv_mwh"] for r in n_list), 3) if n_list else 0.0,
            }
        )

    # Regional (GSP Group) alignment
    gsp_bal_rows = cur.execute(
        f"""
        SELECT settlement_date, sp, gsp_group,
               offer_mwh, bid_mwh, offer_so_mwh, bid_so_mwh,
               offer_cost_gbp, bid_cost_gbp, action_count
        FROM gsp_balancing_summary
        WHERE settlement_date IN ({placeholders})
        """,
        dates,
    ).fetchall()

    gsp_vtp_rows = cur.execute(
        f"""
        SELECT settlement_date, sp, gsp_group,
               SUM(qcv) AS qcv_mwh, SUM(qdei) AS qdei_mwh
        FROM sbmu_baseline_sp
        WHERE settlement_date IN ({placeholders})
        GROUP BY settlement_date, sp, gsp_group
        """,
        dates,
    ).fetchall()

    def _init_gsp() -> dict[str, float]:
        return {
            "offer_mwh": 0.0,
            "bid_mwh": 0.0,
            "offer_so_mwh": 0.0,
            "bid_so_mwh": 0.0,
            "offer_cost_gbp": 0.0,
            "bid_cost_gbp": 0.0,
            "action_count": 0,
            "vtp_qcv_mwh": 0.0,
            "vtp_qdei_mwh": 0.0,
            "vtp_comp_gbp": 0.0,
        }

    gsp_all: dict[str, dict[str, Any]] = collections.defaultdict(_init_gsp)
    gsp_constraint: dict[str, dict[str, Any]] = collections.defaultdict(_init_gsp)

    # Track half-hours where Scotland (N/P) had grid-constraint turn-down bids (bid_so_mwh < 0)
    scotland_bid_so_by_sp: dict[tuple[str, int], float] = collections.defaultdict(float)
    eng_wales_offer_so_by_sp: dict[tuple[str, int], float] = collections.defaultdict(float)

    for d, sp, g_raw, off, bid, off_so, bid_so, off_c, bid_c, cnt in gsp_bal_rows:
        g = _norm_gsp(g_raw)
        sp_i = int(sp)
        off_f, bid_f = _safe_float(off), _safe_float(bid)
        off_so_f, bid_so_f = _safe_float(off_so), _safe_float(bid_so)
        off_c_f, bid_c_f = _safe_float(off_c), _safe_float(bid_c)
        cnt_i = int(cnt or 0)

        for bucket in ([gsp_all[g], gsp_constraint[g]] if d in CONSTRAINT_EMN_DATES else [gsp_all[g]]):
            bucket["offer_mwh"] += off_f
            bucket["bid_mwh"] += bid_f
            bucket["offer_so_mwh"] += off_so_f
            bucket["bid_so_mwh"] += bid_so_f
            bucket["offer_cost_gbp"] += off_c_f
            bucket["bid_cost_gbp"] += bid_c_f
            bucket["action_count"] += cnt_i

        if g in SCOTLAND_GSPS and bid_so_f < -EPS:
            scotland_bid_so_by_sp[(d, sp_i)] += bid_so_f
        if g in GSP_NAMES and g not in SCOTLAND_GSPS and off_so_f > EPS:
            eng_wales_offer_so_by_sp[(d, sp_i)] += off_so_f

    scotland_conflict_qcv_mwh = 0.0
    scotland_conflict_comp_gbp = 0.0
    scotland_conflict_sps = set()
    scotland_conflict_constraint_days_qcv_mwh = 0.0
    scotland_conflict_constraint_days_comp_gbp = 0.0

    for d, sp, g_raw, qcv, qdei in gsp_vtp_rows:
        g = _norm_gsp(g_raw)
        sp_i = int(sp)
        qcv_f, qdei_f = _safe_float(qcv), _safe_float(qdei)
        comp_f = qcv_f * sp_ssc_map.get((d, sp_i), 0.0)

        for bucket in ([gsp_all[g], gsp_constraint[g]] if d in CONSTRAINT_EMN_DATES else [gsp_all[g]]):
            bucket["vtp_qcv_mwh"] += qcv_f
            bucket["vtp_qdei_mwh"] += qdei_f
            bucket["vtp_comp_gbp"] += comp_f

        if g in SCOTLAND_GSPS and qcv_f > EPS and scotland_bid_so_by_sp.get((d, sp_i), 0.0) < -EPS:
            scotland_conflict_qcv_mwh += qcv_f
            scotland_conflict_comp_gbp += comp_f
            scotland_conflict_sps.add((d, sp_i))
            if d in CONSTRAINT_EMN_DATES:
                scotland_conflict_constraint_days_qcv_mwh += qcv_f
                scotland_conflict_constraint_days_comp_gbp += comp_f

    def _format_gsp_table(raw_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        tot_vtp = sum(v["vtp_qcv_mwh"] for v in raw_map.values())
        ordered_keys = [g for g in GSP_ORDER if g in raw_map] + sorted(
            g for g in raw_map if g not in GSP_ORDER
        )
        out = []
        for g in ordered_keys:
            v = raw_map[g]
            net_boa = v["offer_mwh"] + v["bid_mwh"]
            out.append(
                {
                    "gsp_group": g,
                    "region_name": GSP_NAMES.get(g, "Unmapped / Transmission"),
                    "is_scotland": g in SCOTLAND_GSPS,
                    "offer_mwh": round(v["offer_mwh"], 2),
                    "bid_mwh": round(v["bid_mwh"], 2),
                    "net_boa_mwh": round(net_boa, 2),
                    "offer_so_mwh": round(v["offer_so_mwh"], 2),
                    "bid_so_mwh": round(v["bid_so_mwh"], 2),
                    "vtp_qcv_mwh": round(v["vtp_qcv_mwh"], 2),
                    "vtp_qcv_share_pct": round(100.0 * v["vtp_qcv_mwh"] / tot_vtp, 2) if tot_vtp > EPS else 0.0,
                    "vtp_comp_gbp": round(v["vtp_comp_gbp"], 2),
                    "action_count": int(v["action_count"]),
                }
            )
        return out

    gsp_all_list = _format_gsp_table(gsp_all)
    gsp_constraint_list = _format_gsp_table(gsp_constraint)

    scot_all_qcv = sum(x["vtp_qcv_mwh"] for x in gsp_all_list if x["is_scotland"])
    scot_all_bid_so = sum(x["bid_so_mwh"] for x in gsp_all_list if x["is_scotland"])
    scot_all_comp = sum(x["vtp_comp_gbp"] for x in gsp_all_list if x["is_scotland"])
    scot_const_qcv = sum(x["vtp_qcv_mwh"] for x in gsp_constraint_list if x["is_scotland"])
    scot_const_bid_so = sum(x["bid_so_mwh"] for x in gsp_constraint_list if x["is_scotland"])
    eng_const_offer_so = sum(
        x["offer_so_mwh"] for x in gsp_constraint_list if (not x["is_scotland"] and x["gsp_group"] in GSP_NAMES)
    )
    tot_const_qcv = sum(x["vtp_qcv_mwh"] for x in gsp_constraint_list)

    regional_alignment = {
        "full_window": gsp_all_list,
        "constraint_emn_days": gsp_constraint_list,
        "scotland_summary": {
            "full_window_vtp_qcv_mwh": round(scot_all_qcv, 2),
            "full_window_vtp_share_pct": round(100.0 * scot_all_qcv / tot_qcv, 2) if tot_qcv > EPS else 0.0,
            "full_window_vtp_comp_gbp": round(scot_all_comp, 2),
            "full_window_bid_so_mwh": round(scot_all_bid_so, 2),
            "scotland_bid_so_sps": len(scotland_bid_so_by_sp),
            "scotland_and_ew_split_sps": sum(
                1 for k in scotland_bid_so_by_sp if eng_wales_offer_so_by_sp.get(k, 0.0) > EPS
            ),
            "conflict_sps_with_vtp_qcv": len(scotland_conflict_sps),
            "conflict_vtp_qcv_mwh": round(scotland_conflict_qcv_mwh, 2),
            "conflict_vtp_pct_of_scotland_qcv": round(
                100.0 * scotland_conflict_qcv_mwh / scot_all_qcv, 2
            ) if scot_all_qcv > EPS else 0.0,
            "conflict_vtp_comp_gbp": round(scotland_conflict_comp_gbp, 2),
            "constraint_emn_vtp_qcv_mwh": round(scot_const_qcv, 2),
            "constraint_emn_vtp_share_pct": round(
                100.0 * scot_const_qcv / tot_const_qcv, 2
            ) if tot_const_qcv > EPS else 0.0,
            "constraint_emn_bid_so_mwh": round(scot_const_bid_so, 2),
            "constraint_emn_ew_offer_so_mwh": round(eng_const_offer_so, 2),
            "constraint_emn_conflict_qcv_mwh": round(scotland_conflict_constraint_days_qcv_mwh, 2),
            "constraint_emn_conflict_comp_gbp": round(scotland_conflict_constraint_days_comp_gbp, 2),
        },
    }

    # -----------------------------------------------------------------------
    # PART 3: Direct VTP Balancing Mechanism Actions (vtp_boa_sp)
    # -----------------------------------------------------------------------
    vtp_boa_rows = cur.execute(
        f"""
        SELECT v.settlement_date, v.sp, v.bid_offer, v.sequence_number,
               v.bmu_id,
               CASE WHEN v.sec_party_id IS NOT NULL AND v.sec_party_id != ''
                    THEN v.sec_party_id
                    ELSE COALESCE(b.lead_party_id, 'UNMAPPED')
               END AS party_id,
               v.gsp_group, v.so_flag, v.cadl_flag, v.stor_flag, v.repriced_flag,
               v.original_price, v.final_price, v.volume,
               v.tlm_adjusted_volume, v.tlm_adjusted_cost
        FROM vtp_boa_sp v
        LEFT JOIN bmus b ON v.bmu_id = b.elexon_bmu_id
        WHERE v.settlement_date IN ({placeholders})
        ORDER BY v.settlement_date, v.sp, v.bmu_id, v.sequence_number
        """,
        dates,
    ).fetchall()

    # Load P415 unit-level and party-level active keys for overlap check
    p415_unit_sps = set(
        cur.execute(
            f"""
            SELECT settlement_date, sp, sec_bmu_id
            FROM sbmu_baseline_sp
            WHERE settlement_date IN ({placeholders}) AND qcv > 1e-9
            """,
            dates,
        ).fetchall()
    )
    p415_unit_set = {u for _, _, u in p415_unit_sps}
    p415_party_sps = set(
        cur.execute(
            f"""
            SELECT settlement_date, sp, sec_party_id
            FROM sbmu_baseline_sp
            WHERE settlement_date IN ({placeholders}) AND qcv > 1e-9
            """,
            dates,
        ).fetchall()
    )
    p415_party_set = {p for _, _, p in p415_party_sps}

    vtp_offer_vol = 0.0
    vtp_offer_so_vol = 0.0
    vtp_offer_cost = 0.0
    vtp_offer_prices: list[float] = []
    vtp_offer_rows_n = 0

    vtp_bid_vol = 0.0
    vtp_bid_so_vol = 0.0
    vtp_bid_cost = 0.0
    vtp_bid_prices: list[float] = []
    vtp_bid_rows_n = 0

    by_party_boa: dict[str, dict[str, Any]] = collections.defaultdict(
        lambda: {
            "units": set(),
            "offer_mwh": 0.0,
            "offer_so_mwh": 0.0,
            "offer_cost_gbp": 0.0,
            "offer_count": 0,
            "bid_mwh": 0.0,
            "bid_so_mwh": 0.0,
            "bid_cost_gbp": 0.0,
            "bid_count": 0,
            "same_sp_p415_unit_overlap_rows": 0,
            "same_sp_p415_party_overlap_rows": 0,
        }
    )
    by_unit_boa: dict[str, dict[str, Any]] = collections.defaultdict(
        lambda: {
            "party_id": "",
            "gsp_group": "",
            "offer_mwh": 0.0,
            "offer_so_mwh": 0.0,
            "offer_cost_gbp": 0.0,
            "offer_count": 0,
            "bid_mwh": 0.0,
            "bid_so_mwh": 0.0,
            "bid_cost_gbp": 0.0,
            "bid_count": 0,
            "same_sp_p415_overlap_rows": 0,
        }
    )

    distinct_units: set[str] = set()
    distinct_parties: set[str] = set()
    same_sp_unit_overlap_rows = 0
    same_sp_party_overlap_rows = 0

    for (
        d, sp, bid_offer, _seq, bmu_id, party_id, gsp_group,
        so_flag, _cadl, _stor, _repriced, _orig_p, final_p, vol, _tlm_v, _tlm_c,
    ) in vtp_boa_rows:
        sp_i = int(sp)
        vol_f = _safe_float(vol)
        price_f = _safe_float(final_p)
        so_i = int(so_flag or 0)
        bo = (bid_offer or "").lower().strip()

        distinct_units.add(bmu_id)
        distinct_parties.add(party_id)

        p_rec = by_party_boa[party_id]
        p_rec["units"].add(bmu_id)
        u_rec = by_unit_boa[bmu_id]
        u_rec["party_id"] = party_id
        u_rec["gsp_group"] = _norm_gsp(gsp_group)

        unit_ov = (d, sp_i, bmu_id) in p415_unit_sps
        party_ov = (d, sp_i, party_id) in p415_party_sps
        if unit_ov:
            same_sp_unit_overlap_rows += 1
            p_rec["same_sp_p415_unit_overlap_rows"] += 1
            u_rec["same_sp_p415_overlap_rows"] += 1
        if party_ov:
            same_sp_party_overlap_rows += 1
            p_rec["same_sp_p415_party_overlap_rows"] += 1

        if bo == "offer":
            vtp_offer_rows_n += 1
            vtp_offer_vol += vol_f
            vtp_offer_cost += vol_f * price_f
            if abs(vol_f) > EPS:
                vtp_offer_prices.append(price_f)
            if so_i:
                vtp_offer_so_vol += vol_f
            p_rec["offer_mwh"] += vol_f
            p_rec["offer_cost_gbp"] += vol_f * price_f
            p_rec["offer_count"] += 1
            if so_i:
                p_rec["offer_so_mwh"] += vol_f
            u_rec["offer_mwh"] += vol_f
            u_rec["offer_cost_gbp"] += vol_f * price_f
            u_rec["offer_count"] += 1
            if so_i:
                u_rec["offer_so_mwh"] += vol_f
        elif bo == "bid":
            vtp_bid_rows_n += 1
            vtp_bid_vol += vol_f
            vtp_bid_cost += vol_f * price_f
            if abs(vol_f) > EPS:
                vtp_bid_prices.append(price_f)
            if so_i:
                vtp_bid_so_vol += vol_f
            p_rec["bid_mwh"] += vol_f
            p_rec["bid_cost_gbp"] += vol_f * price_f
            p_rec["bid_count"] += 1
            if so_i:
                p_rec["bid_so_mwh"] += vol_f
            u_rec["bid_mwh"] += vol_f
            u_rec["bid_cost_gbp"] += vol_f * price_f
            u_rec["bid_count"] += 1
            if so_i:
                u_rec["bid_so_mwh"] += vol_f

    vtp_offer_vwap = (vtp_offer_cost / vtp_offer_vol) if abs(vtp_offer_vol) > EPS else None
    vtp_bid_vwap = (vtp_bid_cost / vtp_bid_vol) if abs(vtp_bid_vol) > EPS else None

    party_boa_list = []
    for party, d_rec in sorted(
        by_party_boa.items(),
        key=lambda kv: kv[1]["offer_mwh"] + abs(kv[1]["bid_mwh"]),
        reverse=True,
    ):
        party_boa_list.append(
            {
                "party_id": party,
                "unit_count": len(d_rec["units"]),
                "offer_mwh": round(d_rec["offer_mwh"], 2),
                "offer_so_mwh": round(d_rec["offer_so_mwh"], 2),
                "offer_vwap": round(d_rec["offer_cost_gbp"] / d_rec["offer_mwh"], 2)
                if abs(d_rec["offer_mwh"]) > EPS else None,
                "offer_cost_gbp": round(d_rec["offer_cost_gbp"], 2),
                "offer_count": d_rec["offer_count"],
                "bid_mwh": round(d_rec["bid_mwh"], 2),
                "bid_so_mwh": round(d_rec["bid_so_mwh"], 2),
                "bid_vwap": round(d_rec["bid_cost_gbp"] / d_rec["bid_mwh"], 2)
                if abs(d_rec["bid_mwh"]) > EPS else None,
                "bid_cost_gbp": round(d_rec["bid_cost_gbp"], 2),
                "bid_count": d_rec["bid_count"],
                "total_abs_mwh": round(d_rec["offer_mwh"] + abs(d_rec["bid_mwh"]), 2),
                "also_in_p415": party in p415_party_set,
                "same_sp_p415_unit_overlap_rows": d_rec["same_sp_p415_unit_overlap_rows"],
                "same_sp_p415_party_overlap_rows": d_rec["same_sp_p415_party_overlap_rows"],
            }
        )

    unit_boa_list = []
    for unit, u_rec in sorted(
        by_unit_boa.items(),
        key=lambda kv: kv[1]["offer_mwh"] + abs(kv[1]["bid_mwh"]),
        reverse=True,
    ):
        unit_boa_list.append(
            {
                "bmu_id": unit,
                "party_id": u_rec["party_id"],
                "gsp_group": u_rec["gsp_group"],
                "offer_mwh": round(u_rec["offer_mwh"], 2),
                "offer_so_mwh": round(u_rec["offer_so_mwh"], 2),
                "offer_vwap": round(u_rec["offer_cost_gbp"] / u_rec["offer_mwh"], 2)
                if abs(u_rec["offer_mwh"]) > EPS else None,
                "bid_mwh": round(u_rec["bid_mwh"], 2),
                "bid_so_mwh": round(u_rec["bid_so_mwh"], 2),
                "bid_vwap": round(u_rec["bid_cost_gbp"] / u_rec["bid_mwh"], 2)
                if abs(u_rec["bid_mwh"]) > EPS else None,
                "total_abs_mwh": round(u_rec["offer_mwh"] + abs(u_rec["bid_mwh"]), 2),
                "also_in_p415": unit in p415_unit_set,
                "same_sp_p415_overlap_rows": u_rec["same_sp_p415_overlap_rows"],
            }
        )

    direct_vtp_boa = {
        "total_rows": len(vtp_boa_rows),
        "distinct_units": len(distinct_units),
        "distinct_parties": len(distinct_parties),
        "offer_rows": vtp_offer_rows_n,
        "offer_mwh": round(vtp_offer_vol, 2),
        "offer_so_mwh": round(vtp_offer_so_vol, 2),
        "offer_energy_mwh": round(vtp_offer_vol - vtp_offer_so_vol, 2),
        "offer_so_share_pct": round(100.0 * vtp_offer_so_vol / vtp_offer_vol, 2)
        if abs(vtp_offer_vol) > EPS else 0.0,
        "offer_cost_gbp": round(vtp_offer_cost, 2),
        "offer_vwap_gbp_mwh": _round_or_none(vtp_offer_vwap, 2),
        "offer_min_price": round(min(vtp_offer_prices), 2) if vtp_offer_prices else None,
        "offer_max_price": round(max(vtp_offer_prices), 2) if vtp_offer_prices else None,
        "bid_rows": vtp_bid_rows_n,
        "bid_mwh": round(vtp_bid_vol, 2),
        "bid_so_mwh": round(vtp_bid_so_vol, 2),
        "bid_energy_mwh": round(vtp_bid_vol - vtp_bid_so_vol, 2),
        "bid_so_share_pct": round(100.0 * abs(vtp_bid_so_vol) / abs(vtp_bid_vol), 2)
        if abs(vtp_bid_vol) > EPS else 0.0,
        "bid_cost_gbp": round(vtp_bid_cost, 2),
        "bid_vwap_gbp_mwh": _round_or_none(vtp_bid_vwap, 2),
        "bid_min_price": round(min(vtp_bid_prices), 2) if vtp_bid_prices else None,
        "bid_max_price": round(max(vtp_bid_prices), 2) if vtp_bid_prices else None,
        "overlap_units_in_p415": len(distinct_units & p415_unit_set),
        "overlap_parties_in_p415": len(distinct_parties & p415_party_set),
        "same_sp_unit_overlap_rows": same_sp_unit_overlap_rows,
        "same_sp_party_overlap_rows": same_sp_party_overlap_rows,
        "by_party": party_boa_list,
        "top_units": unit_boa_list[:20],
    }

    return {
        "summary": summary,
        "part1_market_vs_vtp": {
            "market_correlations": market_correlations,
            "per_vtp": per_vtp_breakdown,
        },
        "part2_emn_and_regional": {
            "emn_dates_present": emn_present,
            "nov_emn_dates_present": nov_emn_present,
            "normal_dates_present": normal_dates,
            "emn_summary": emn_summary,
            "nov_emn_summary": nov_emn_summary,
            "normal_summary": normal_summary,
            "constraint_emn_summary": constraint_emn_summary,
            "emn_day_details": emn_day_details,
            "sp_profiles": sp_profiles,
            "nov_sp_profiles": nov_sp_profiles,
            "regional_alignment": regional_alignment,
        },
        "part3_direct_vtp_boa": direct_vtp_boa,
    }


# ---------------------------------------------------------------------------
# Built-in Reconciliation Assertions
# ---------------------------------------------------------------------------
def run_reconciliation_assertions(metrics: dict[str, Any]) -> None:
    """Verify internal accounting consistency before writing reports."""
    s = metrics["summary"]
    assert s["days"] > 0 and s["sp_count"] > 0, "Empty analysis window"
    assert abs((s["offer_mwh"] + s["bid_mwh"]) - s["net_boa_mwh"]) < 1.0, (
        f"Net BOA mismatch: {s['offer_mwh']} + {s['bid_mwh']} != {s['net_boa_mwh']}"
    )
    # Reconcile VTP P415 qcv with sp_market_data.qcvj when market data is populated
    if s["market_qcvj_mwh"] > EPS:
        assert abs(s["vtp_qcv_mwh"] - s["market_qcvj_mwh"]) < 1.0, (
            f"P415 QCV mismatch: sbmu={s['vtp_qcv_mwh']} vs market={s['market_qcvj_mwh']}"
        )
        assert abs(s["vtp_comp_gbp"] - s["market_scvj_gbp"]) < 5.0, (
            f"P415 cashflow mismatch: sbmu*ssc={s['vtp_comp_gbp']} vs scvj={s['market_scvj_gbp']}"
        )
    if s["bmu_comp_rows"] > 0:
        assert abs(s["vtp_qcv_mwh"] - s["bmu_comp_qcv_mwh"]) < 1.0, (
            f"P415 QCV mismatch vs bmu_sp_compensation: {s['vtp_qcv_mwh']} vs {s['bmu_comp_qcv_mwh']}"
        )

    # Per-VTP shares sum to ~100% when VTP qcv > 0
    per_vtp = metrics["part1_market_vs_vtp"]["per_vtp"]
    if s["vtp_qcv_mwh"] > EPS and per_vtp:
        sum_vtp = sum(p["qcv_mwh"] for p in per_vtp)
        assert abs(sum_vtp - s["vtp_qcv_mwh"]) < 1.0, (
            f"Per-VTP QCV sum {sum_vtp} != total {s['vtp_qcv_mwh']}"
        )

    # Regional VTP qcv sums to total VTP qcv
    gsp_full = metrics["part2_emn_and_regional"]["regional_alignment"]["full_window"]
    if s["vtp_qcv_mwh"] > EPS and gsp_full:
        gsp_vtp_sum = sum(g["vtp_qcv_mwh"] for g in gsp_full)
        assert abs(gsp_vtp_sum - s["vtp_qcv_mwh"]) < 1.0, (
            f"Regional VTP QCV sum {gsp_vtp_sum} != total {s['vtp_qcv_mwh']}"
        )

    # Direct VTP BOA party totals reconcile to overall totals
    d3 = metrics["part3_direct_vtp_boa"]
    if d3["total_rows"] > 0:
        p_off = sum(p["offer_mwh"] for p in d3["by_party"])
        p_bid = sum(p["bid_mwh"] for p in d3["by_party"])
        assert abs(p_off - d3["offer_mwh"]) < 0.5, f"Direct BOA offer mismatch: {p_off} vs {d3['offer_mwh']}"
        assert abs(p_bid - d3["bid_mwh"]) < 0.5, f"Direct BOA bid mismatch: {p_bid} vs {d3['bid_mwh']}"

    # Ensure zero NaNs/Infs anywhere in JSON serialization
    raw_json = json.dumps(metrics, allow_nan=False)
    assert raw_json, "JSON serialization failed"


# ---------------------------------------------------------------------------
# SVG Canvas & Charts (Plain English, Crisp Editorial Vector Graphics)
# ---------------------------------------------------------------------------
def esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


class SVGCanvas:
    def __init__(
        self,
        title: str,
        subtitle: str,
        footer_left: str,
        footer_right: str = "Source: Elexon BMRS (ISPSTACK) & SAA-I014",
        w: int = 1240,
        h: int = 700,
    ) -> None:
        self.w = w
        self.h = h
        self.elems: list[str] = []
        self.rect(0, 0, w, h, fill=C_BG)
        self.rect(0.6, 0.6, w - 1.2, h - 1.2, fill="none", stroke=C_GRID, stroke_width=1.2)
        self.rect(0, 0, w, 4, fill=C_INK)
        self.rect(0, 0, 120, 4, fill=C_BLUE)
        self.text(36, 36, title, size=18.0, weight="700", fill=C_INK)
        self.text(36, 56, subtitle, size=12.0, weight="400", fill=C_SUB)
        self.line(36, 68, w - 36, 68, stroke=C_GRID, stroke_width=1.0)
        self.line(36, h - 36, w - 36, h - 36, stroke=C_GRID, stroke_width=1.0)
        self.text(36, h - 16, footer_left, size=10.2, fill=C_MUTED)
        self.text(w - 36, h - 16, footer_right, size=10.2, weight="600", fill=C_SUB, anchor="end")

    def add(self, raw: str) -> None:
        self.elems.append(raw)

    def rect(
        self, x: float, y: float, w: float, h: float,
        fill: str = "none", stroke: str = "none", stroke_width: float = 1.0,
        rx: float = 0.0, opacity: float = 1.0,
    ) -> None:
        op = f' fill-opacity="{opacity:.2f}"' if opacity < 1.0 else ""
        rxs = f' rx="{rx:.1f}"' if rx > 0 else ""
        st = f' stroke="{stroke}" stroke-width="{stroke_width:.2f}"' if stroke != "none" else ""
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(0.0, w):.1f}" height="{max(0.0, h):.1f}" fill="{fill}"{op}{st}{rxs}/>')

    def line(
        self, x1: float, y1: float, x2: float, y2: float,
        stroke: str = C_GRID, stroke_width: float = 1.0, dash: str = "",
    ) -> None:
        ds = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="{stroke_width:.2f}"{ds}/>')

    def polyline(
        self, pts: list[tuple[float, float]], stroke: str, stroke_width: float = 2.0, dash: str = ""
    ) -> None:
        if len(pts) < 2:
            return
        ds = f' stroke-dasharray="{dash}"' if dash else ""
        p_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        self.add(f'<polyline fill="none" stroke="{stroke}" stroke-width="{stroke_width:.2f}"{ds} points="{p_str}"/>')

    def circle(self, cx: float, cy: float, r: float, fill: str, stroke: str = "none") -> None:
        st = f' stroke="{stroke}" stroke-width="1.2"' if stroke != "none" else ""
        self.add(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{fill}"{st}/>')

    def text(
        self, x: float, y: float, content: str,
        size: float = 11.5, weight: str = "400", fill: str = C_INK,
        anchor: str = "start",
    ) -> None:
        self.add(
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT_SANS}" '
            f'font-size="{size:.1f}" font-weight="{weight}" fill="{fill}" '
            f'text-anchor="{anchor}">{esc(content)}</text>'
        )

    def render(self) -> str:
        header = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
            f'width="{self.w}" height="{self.h}">'
        )
        return "\n".join([header] + self.elems + ["</svg>"])


def build_chart_01(metrics: dict[str, Any]) -> str:
    """Chart 1: Raw vs. Same-Half-Hour Correlations (Market-wide & Per-VTP)."""
    s = metrics["summary"]
    mc = metrics["part1_market_vs_vtp"]["market_correlations"]["qcv_mwh"]
    per_vtp = metrics["part1_market_vs_vtp"]["per_vtp"][:9]

    c = SVGCanvas(
        title="Do VTPs Turn Down More When the Grid Needs Balancing?",
        subtitle="Raw link across all half-hours vs. comparing the same half-hour across different days (removing routine time-of-day schedules)",
        footer_left=f"Window: {s['days']} days ({s['sp_count']:,} half-hours). Correlation ranges from -1.0 (opposite) to +1.0 (perfect match).",
    )

    # Left panel: Market-wide correlations with VTP P415 QCV
    lx, ly, lw, lh = 36, 84, 590, 560
    c.rect(lx, ly, lw, lh, fill=C_SURFACE, stroke=C_GRID, rx=6)
    c.text(lx + 16, ly + 26, "A. Total VTP Turn-Down vs. Balancing & Price Measures", size=13.5, weight="700")
    c.text(lx + 16, ly + 44, "Dark blue = raw link; Teal = same half-hour across different days", size=10.8, fill=C_SUB)

    # Legend
    c.rect(lx + 16, ly + 56, 12, 10, fill=C_NAVY, rx=2)
    c.text(lx + 34, ly + 65, "Raw correlation (all half-hours)", size=10.2, fill=C_INK)
    c.rect(lx + 225, ly + 56, 12, 10, fill=C_TEAL, rx=2)
    c.text(lx + 243, ly + 65, "Same half-hour across days (routine removed)", size=10.2, fill=C_INK)

    keys = [
        ("offer_mwh", "NESO Turn-Up Volume (Offers)"),
        ("offer_energy_mwh", "Energy-Shortage Offers"),
        ("offer_so_mwh", "Grid-Constraint Offers (SO)"),
        ("abs_bid_mwh", "NESO Turn-Down Volume (|Bids|)"),
        ("net_boa_mwh", "Net Balancing (Offers + Bids)"),
        ("offer_vwap", "Average Offer Price (£/MWh)"),
        ("max_offer_price", "Highest Offer Price (£/MWh)"),
        ("sbp", "System Buy Price (SBP)"),
        ("mpj", "Wholesale Market Price (MPJ)"),
    ]
    plot_x0 = lx + 230
    plot_x1 = lx + lw - 42
    zero_x = plot_x0 + (plot_x1 - plot_x0) * 0.45
    scale = (plot_x1 - plot_x0) * 0.45  # maps r in [-1, 1] -> approx [-scale, +scale]

    c.line(zero_x, ly + 78, zero_x, ly + lh - 32, stroke=C_SUB, stroke_width=1.1)
    for tick in (-0.5, 0.0, 0.5, 1.0):
        tx = zero_x + tick * scale
        if plot_x0 <= tx <= plot_x1 + 5:
            c.line(tx, ly + 78, tx, ly + lh - 32, stroke=C_GRID, dash="3,3")
            c.text(tx, ly + lh - 14, f"{tick:+.1f}" if tick != 0 else "0.0", size=9.8, fill=C_MUTED, anchor="middle")

    row_h = 46
    for i, (k, label) in enumerate(keys):
        y_mid = ly + 98 + i * row_h
        c.text(lx + 220, y_mid + 4, label, size=10.6, fill=C_INK, anchor="end")
        item = mc.get(k, {})
        raw_r = item.get("raw_r")
        ctrl_r = item.get("within_sp_r")
        for val, y_off, col in ((raw_r, -12, C_NAVY), (ctrl_r, 3, C_TEAL)):
            if val is None:
                continue
            bx = zero_x if val >= 0 else zero_x + val * scale
            bw = abs(val) * scale
            c.rect(bx, y_mid + y_off, bw, 12, fill=col, rx=2)
            lbl_x = (bx + bw + 4) if val >= 0 else (bx - 4)
            anc = "start" if val >= 0 else "end"
            c.text(lbl_x, y_mid + y_off + 10, f"{val:+.2f}", size=9.4, weight="600", fill=col, anchor=anc)

    # Right panel: Per-VTP same-half-hour correlation with Offers vs Wholesale Price
    rx, ry, rw, rh = 642, 84, 562, 560
    c.rect(rx, ry, rw, rh, fill=C_SURFACE, stroke=C_GRID, rx=6)
    c.text(rx + 16, ry + 26, "B. By VTP Company: Same-Half-Hour Link to Grid Stress", size=13.5, weight="700")
    c.text(rx + 16, ry + 44, "Comparing the same half-hour across days for the largest P415 VTPs", size=10.8, fill=C_SUB)

    c.rect(rx + 16, ry + 56, 12, 10, fill=C_AMBER, rx=2)
    c.text(rx + 34, ry + 65, "Link to NESO Offers (MWh)", size=10.2, fill=C_INK)
    c.rect(rx + 210, ry + 56, 12, 10, fill=C_BLUE, rx=2)
    c.text(rx + 228, ry + 65, "Link to Wholesale Price (MPJ)", size=10.2, fill=C_INK)

    rp_x0 = rx + 145
    rp_x1 = rx + rw - 40
    r_zero = rp_x0 + (rp_x1 - rp_x0) * 0.45
    r_scale = (rp_x1 - rp_x0) * 0.45

    c.line(r_zero, ry + 78, r_zero, ry + rh - 32, stroke=C_SUB, stroke_width=1.1)
    for tick in (-0.5, 0.0, 0.5, 1.0):
        tx = r_zero + tick * r_scale
        if rp_x0 <= tx <= rp_x1 + 5:
            c.line(tx, ry + 78, tx, ry + rh - 32, stroke=C_GRID, dash="3,3")
            c.text(tx, ry + rh - 14, f"{tick:+.1f}" if tick != 0 else "0.0", size=9.8, fill=C_MUTED, anchor="middle")

    for i, p in enumerate(per_vtp):
        y_mid = ry + 98 + i * row_h
        c.text(rx + 135, y_mid + 2, f"{p['party_id']} ({p['qcv_share_pct']:.0f}%)", size=10.4, weight="600", fill=C_INK, anchor="end")
        r_off = p["correlations"]["offer_mwh"]["within_sp_r"]
        r_mpj = p["correlations"]["mpj"]["within_sp_r"]
        for val, y_off, col in ((r_off, -12, C_AMBER), (r_mpj, 3, C_BLUE)):
            if val is None:
                continue
            bx = r_zero if val >= 0 else r_zero + val * r_scale
            bw = abs(val) * r_scale
            c.rect(bx, y_mid + y_off, bw, 12, fill=col, rx=2)
            lbl_x = (bx + bw + 4) if val >= 0 else (bx - 4)
            anc = "start" if val >= 0 else "end"
            c.text(lbl_x, y_mid + y_off + 10, f"{val:+.2f}", size=9.4, weight="600", fill=col, anchor=anc)

    return c.render()


def _nice_axis_max(val: float, target_ticks: int = 5) -> tuple[float, float]:
    """Return a clean human-readable (axis_max, step) pair like (250, 50)."""
    if val <= 0:
        return 100.0, 25.0
    raw_step = val / max(1, target_ticks)
    mag = 10 ** math.floor(math.log10(raw_step))
    norm = raw_step / mag
    if norm <= 1.0:
        step = 1.0 * mag
    elif norm <= 2.0:
        step = 2.0 * mag
    elif norm <= 2.5:
        step = 2.5 * mag
    elif norm <= 5.0:
        step = 5.0 * mag
    else:
        step = 10.0 * mag
    axis_max = math.ceil(val / step) * step
    return axis_max, step


def build_chart_02(metrics: dict[str, Any]) -> str:
    """Chart 2: Clean editorial comparison of November 2026 EMN Days vs. Normal Weekdays (Volume & Pricing)."""
    p2 = metrics["part2_emn_and_regional"]
    use_nov = bool(p2.get("nov_emn_summary", {}).get("days", 0) > 0)
    profs = p2["nov_sp_profiles"] if use_nov else p2["sp_profiles"]
    emn_days = [d for d in p2["emn_day_details"] if d["date"].startswith("2026-11-")] if use_nov else p2["emn_day_details"]
    norm = p2["normal_summary"]
    emn_s = p2["nov_emn_summary"] if use_nov else p2["emn_summary"]
    period_label = "November 2026" if use_nov else "Analysis Window"

    w, h = 1160, 990
    elems: list[str] = []
    font = "'Helvetica Neue', Arial, -apple-system, BlinkMacSystemFont, sans-serif"

    # Editorial palette (restrained, print-inspired)
    ink = "#111827"
    body = "#374151"
    muted = "#6B7280"
    rule = "#E5E7EB"
    axis = "#9CA3AF"
    grid = "#F1F3F5"
    peak_bg = "#F6F7F9"
    col_emn = "#B91C1C"      # brick red
    col_norm = "#334155"     # dark slate
    col_offer = "#C27803"    # muted ochre
    col_vtp = "#1D6F63"      # muted pine/teal
    col_da = "#3B6EA5"       # muted steel blue (N2EX Day-Ahead)
    col_slate_lt = "#94A3B8" # soft slate for normal-day comparison bar

    def add_rect(x: float, y: float, rw: float, rh: float, fill: str, rx: float = 0.0) -> None:
        rxs = f' rx="{rx:.1f}"' if rx > 0 else ""
        elems.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(0.0, rw):.1f}" height="{max(0.0, rh):.1f}" fill="{fill}"{rxs}/>')

    def add_line(x1: float, y1: float, x2: float, y2: float, stroke: str, sw: float = 1.0, dash: str = "") -> None:
        ds = f' stroke-dasharray="{dash}"' if dash else ""
        elems.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="{sw:.2f}"{ds}/>')

    def add_text(x: float, y: float, text: str, size: float = 11.5, weight: str = "400", fill: str = ink, anchor: str = "start") -> None:
        elems.append(
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="{font}" font-size="{size:.1f}" '
            f'font-weight="{weight}" fill="{fill}" text-anchor="{anchor}">{esc(text)}</text>'
        )

    def add_poly(pts: list[tuple[float, float]], stroke: str, sw: float = 2.2) -> None:
        if len(pts) < 2:
            return
        p_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        elems.append(f'<polyline fill="none" stroke="{stroke}" stroke-width="{sw:.2f}" stroke-linejoin="round" stroke-linecap="round" points="{p_str}"/>')

    # Clean white background — no outer card frame or accent bar
    add_rect(0, 0, w, h, "#FFFFFF")

    # Editorial header
    add_text(40, 40, "VTP turn-down & pricing on tight-margin (EMN) days vs. normal weekdays", size=20.0, weight="700", fill=ink)
    add_text(
        40, 62,
        f"Great Britain P415 settled volume, NESO balancing offers, MID APX & N2EX Day-Ahead prices — {period_label} ({emn_s.get('days', 0)} EMN vs. {norm.get('days', 0)} non-EMN weekdays)",
        size=12.0, fill=muted,
    )
    add_line(40, 76, w - 40, 76, rule, 1.0)

    # =======================================================================
    # TOP ROW (VOLUMES): y = 104..470
    # =======================================================================
    lx, lw = 40, 520
    add_text(lx, 104, "Average half-hourly VTP turn-down across the day", size=13.5, weight="600", fill=ink)
    add_line(lx, 123, lx + 20, 123, col_emn, 2.5)
    add_text(lx + 26, 127, f"EMN days ({emn_s.get('qcv_mwh_per_day', 0):,.0f} MWh/day)", size=11.0, weight="600", fill=col_emn)
    add_line(lx + 215, 123, lx + 235, 123, col_norm, 2.3)
    add_text(lx + 241, 127, f"Normal weekdays ({norm.get('qcv_mwh_per_day', 0):,.0f} MWh/day)", size=11.0, weight="500", fill=col_norm)

    px0, py0, px1, py1 = lx + 42, 150, lx + lw - 12, 440
    raw_max = max([max(p["emn_qcv_mwh"], p["normal_qcv_mwh"]) for p in profs] + [1.0])
    axis_max, y_step = _nice_axis_max(raw_max * 1.08, target_ticks=5)
    add_text(lx, py0 - 8, "MWh / half-hour", size=10.0, fill=muted)

    if profs:
        sp_min, sp_max = profs[0]["sp"], max(profs[-1]["sp"], 2)
        span = max(1, sp_max - sp_min)

        def sx(sp: int) -> float:
            return px0 + (sp - sp_min) / span * (px1 - px0)

        def sy(v: float) -> float:
            return py1 - (v / axis_max) * (py1 - py0)

        s33, s40 = sx(max(sp_min, 33)), sx(min(sp_max, 40))
        if s40 > s33:
            add_rect(s33, py0, s40 - s33, py1 - py0, peak_bg)
            add_text((s33 + s40) / 2, py0 + 14, "Evening peak", size=9.8, fill=muted, anchor="middle")

        yv = 0.0
        while yv <= axis_max + 1e-6:
            yy = sy(yv)
            is_zero = abs(yv) < 1e-6
            add_line(px0, yy, px1, yy, axis if is_zero else grid, 1.0 if is_zero else 0.9)
            add_text(px0 - 8, yy + 3.5, f"{yv:,.0f}", size=10.0, fill=muted, anchor="end")
            yv += y_step

        for p in profs:
            if p["sp"] in (1, 9, 17, 25, 33, 41, 48):
                xx = sx(p["sp"])
                add_line(xx, py1, xx, py1 + 4, axis, 0.9)
                add_text(xx, py1 + 19, p["clock"], size=10.0, fill=muted, anchor="middle")

        pts_norm = [(sx(p["sp"]), sy(p["normal_qcv_mwh"])) for p in profs]
        pts_emn = [(sx(p["sp"]), sy(p["emn_qcv_mwh"])) for p in profs]
        add_poly(pts_norm, col_norm, 2.2)
        add_poly(pts_emn, col_emn, 2.5)

    # Top-Right: EMN window volume % changes
    rx, rw = 610, 510
    add_text(rx, 104, "Volume change during each EMN window vs. normal weekdays", size=13.5, weight="600", fill=ink)
    add_rect(rx, 117, 11, 11, col_offer, rx=1.5)
    add_text(rx + 17, 127, "NESO balancing offers (%)", size=11.0, fill=body)
    add_rect(rx + 188, 117, 11, 11, col_vtp, rx=1.5)
    add_text(rx + 205, 127, "VTP P415 turn-down (%)", size=11.0, fill=body)

    if emn_days:
        pos_vals = [
            v for d in emn_days
            for v in (d["window_offer_vs_normal_pct"], d["window_qcv_vs_normal_pct"])
            if v is not None and v > 0
        ]
        neg_vals = [
            abs(v) for d in emn_days
            for v in (d["window_offer_vs_normal_pct"], d["window_qcv_vs_normal_pct"])
            if v is not None and v < 0
        ]
        max_pos, pos_step = _nice_axis_max(max(pos_vals + [50.0]) * 1.12, target_ticks=3)
        max_neg = max(50.0, math.ceil((max(neg_vals + [15.0]) + 20.0) / 50.0) * 50.0)

        bp_x0, bp_x1 = rx + 168, rx + rw - 34
        total_range = max_neg + max_pos
        b_zero = bp_x0 + (max_neg / total_range) * (bp_x1 - bp_x0)

        def bx_pos(pct: float) -> float:
            return b_zero + (pct / total_range) * (bp_x1 - bp_x0)

        ref_ticks = [-50.0, 0.0]
        tv = pos_step
        while tv <= max_pos + 1e-6:
            ref_ticks.append(tv)
            tv += pos_step
        for tick in ref_ticks:
            tx = bx_pos(tick)
            if bp_x0 - 2 <= tx <= bp_x1 + 2:
                is_z = abs(tick) < 1e-6
                add_line(tx, 150, tx, 440, axis if is_z else grid, 1.0 if is_z else 0.9)
                add_text(tx, 459, "0%" if is_z else f"{tick:+.0f}%", size=10.0, fill=muted, anchor="middle")

        row_h = min(54.0, 275.0 / max(1, len(emn_days)))
        start_y = 176.0
        for i, d in enumerate(emn_days):
            y_mid = start_y + i * row_h
            if i > 0:
                add_line(rx, y_mid - row_h / 2, bp_x1, y_mid - row_h / 2, "#F3F4F6", 0.8)
            add_text(rx + 150, y_mid + 3, d["label"], size=10.6, weight="500", fill=ink, anchor="end")
            for pct, y_off, col in (
                (d["window_offer_vs_normal_pct"], -12.0, col_offer),
                (d["window_qcv_vs_normal_pct"], 2.0, col_vtp),
            ):
                if pct is None:
                    continue
                x_end = bx_pos(pct)
                if pct >= 0:
                    add_rect(b_zero, y_mid + y_off, max(1.5, x_end - b_zero), 10.5, col, rx=1.5)
                    add_text(x_end + 5, y_mid + y_off + 9.0, f"{pct:+.0f}%", size=9.6, weight="600", fill=col)
                else:
                    add_rect(x_end, y_mid + y_off, max(1.5, b_zero - x_end), 10.5, col, rx=1.5)
                    add_text(x_end - 5, y_mid + y_off + 9.0, f"{pct:+.0f}%", size=9.6, weight="600", fill=col, anchor="end")

    # =======================================================================
    # BOTTOM ROW (PRICING): y = 496..776
    # =======================================================================
    add_line(40, 484, w - 40, 484, rule, 1.0)

    # Bottom-Left: Full-day average prices (EMN vs Normal Weekdays)
    add_text(lx, 512, "Average full-day prices: EMN days vs. normal weekdays (£/MWh)", size=13.5, weight="600", fill=ink)
    add_rect(lx, 525, 11, 11, col_emn, rx=1.5)
    add_text(lx + 17, 535, "EMN weekdays", size=10.8, weight="600", fill=col_emn)
    add_rect(lx + 130, 525, 11, 11, col_slate_lt, rx=1.5)
    add_text(lx + 147, 535, "Normal weekdays", size=10.8, fill=body)

    boa_emn_p = emn_s.get("offer_vwap", 0.0)
    boa_norm_p = norm.get("offer_vwap", 0.0)
    mid_emn_p = emn_s.get("vtp_mid_vwap", 0.0)
    mid_norm_p = norm.get("vtp_mid_vwap", 0.0)
    da_emn_p = emn_s.get("vtp_da_vwap")
    da_norm_p = norm.get("vtp_da_vwap")
    has_da = da_emn_p is not None and da_norm_p is not None
    ssc_p = emn_s.get("avg_ssc", norm.get("avg_ssc", 106.47))

    bl_rows: list[tuple[str, float, float, bool]] = [
        ("NESO BOA Offer avg", boa_emn_p, boa_norm_p, False),
        ("Est. VTP (MID APX)", mid_emn_p, mid_norm_p, False),
    ]
    if has_da:
        bl_rows.append(("Day-Ahead (N2EX)", float(da_emn_p), float(da_norm_p), False))
    bl_rows.append(("Supplier comp. (SSC)", ssc_p, ssc_p, True))

    bl_max, bl_step = _nice_axis_max(
        max([boa_emn_p, boa_norm_p, mid_emn_p, float(da_emn_p or 0.0), ssc_p, 100.0]) * 1.18,
        target_ticks=4,
    )
    bl_x0, bl_x1 = lx + 150, lx + lw - 46
    bl_y_bot = 796.0

    pv = 0.0
    while pv <= bl_max + 1e-6:
        tx = bl_x0 + (pv / bl_max) * (bl_x1 - bl_x0)
        is_z = abs(pv) < 1e-6
        add_line(tx, 554, tx, bl_y_bot, axis if is_z else grid, 1.0 if is_z else 0.9)
        add_text(tx, bl_y_bot + 18, f"£{pv:,.0f}", size=9.8, fill=muted, anchor="middle")
        pv += bl_step

    bl_row_h = 58.0 if has_da else 72.0
    bl_start_y = 582.0
    for i, (lbl, emn_v, norm_v, is_fixed) in enumerate(bl_rows):
        ym = bl_start_y + i * bl_row_h
        if i > 0:
            add_line(lx, ym - bl_row_h / 2, bl_x1, ym - bl_row_h / 2, "#F3F4F6", 0.8)
        add_text(bl_x0 - 12, ym + 3, lbl, size=10.5, weight="500", fill=ink, anchor="end")
        if not is_fixed:
            w_emn = (emn_v / bl_max) * (bl_x1 - bl_x0)
            w_norm = (norm_v / bl_max) * (bl_x1 - bl_x0)
            add_rect(bl_x0, ym - 12.0, max(1.5, w_emn), 10.5, col_emn, rx=1.5)
            pct_chg = (100.0 * (emn_v - norm_v) / norm_v) if norm_v > EPS else 0.0
            add_text(bl_x0 + w_emn + 6, ym - 3.0, f"£{emn_v:,.0f} ({pct_chg:+.0f}%)", size=9.6, weight="600", fill=col_emn)
            add_rect(bl_x0, ym + 1.5, max(1.5, w_norm), 10.5, col_slate_lt, rx=1.5)
            add_text(bl_x0 + w_norm + 6, ym + 10.5, f"£{norm_v:,.0f}", size=9.6, weight="500", fill=body)
        else:
            w_ssc = (emn_v / bl_max) * (bl_x1 - bl_x0)
            add_rect(bl_x0, ym - 5.5, max(1.5, w_ssc), 10.5, col_norm, rx=1.5)
            add_text(bl_x0 + w_ssc + 6, ym + 3.5, f"£{emn_v:,.0f} (fixed)", size=9.6, weight="500", fill=col_norm)

    # Bottom-Right: Prices during each EMN window (£/MWh)
    add_text(rx, 512, "Prices during each EMN window: BOA vs. MID APX & Day-Ahead (£/MWh)", size=13.2, weight="600", fill=ink)
    add_rect(rx, 525, 10, 10, col_offer, rx=1.5)
    add_text(rx + 15, 534, "BOA Offer avg", size=10.4, fill=body)
    add_rect(rx + 115, 525, 10, 10, col_vtp, rx=1.5)
    add_text(rx + 130, 534, "Est. VTP (MID APX)", size=10.4, fill=body)
    if has_da:
        add_rect(rx + 258, 525, 10, 10, col_da, rx=1.5)
        add_text(rx + 273, 534, "Day-Ahead (N2EX)", size=10.4, fill=body)

    if emn_days:
        w_prices = [
            v for d in emn_days
            for v in (
                d.get("window_boa_offer_vwap", 0.0),
                d.get("window_vtp_mid_vwap", 0.0),
                d.get("window_vtp_da_vwap") or 0.0,
            )
        ]
        br_max, br_step = _nice_axis_max(max(w_prices + [200.0]) * 1.15, target_ticks=4)
        br_x0, br_x1 = rx + 168, rx + rw - 44

        pv = 0.0
        while pv <= br_max + 1e-6:
            tx = br_x0 + (pv / br_max) * (br_x1 - br_x0)
            is_z = abs(pv) < 1e-6
            add_line(tx, 554, tx, bl_y_bot, axis if is_z else grid, 1.0 if is_z else 0.9)
            add_text(tx, bl_y_bot + 18, f"£{pv:,.0f}", size=9.8, fill=muted, anchor="middle")
            pv += br_step

        br_row_h = min(46.0, 234.0 / max(1, len(emn_days)))
        br_start_y = 580.0
        for i, d in enumerate(emn_days):
            ym = br_start_y + i * br_row_h
            if i > 0:
                add_line(rx, ym - br_row_h / 2, br_x1, ym - br_row_h / 2, "#F3F4F6", 0.8)
            add_text(rx + 150, ym + 3, d["label"], size=10.4, weight="500", fill=ink, anchor="end")
            b_p = d.get("window_boa_offer_vwap", 0.0)
            v_p = d.get("window_vtp_mid_vwap", 0.0)
            da_p = d.get("window_vtp_da_vwap")
            bw_b = (b_p / br_max) * (br_x1 - br_x0)
            bw_v = (v_p / br_max) * (br_x1 - br_x0)
            if has_da and da_p is not None:
                bw_da = (float(da_p) / br_max) * (br_x1 - br_x0)
                add_rect(br_x0, ym - 14.5, max(1.5, bw_b), 8.5, col_offer, rx=1.5)
                add_text(br_x0 + bw_b + 5, ym - 7.0, f"£{b_p:,.0f}", size=9.0, weight="600", fill=col_offer)
                add_rect(br_x0, ym - 4.0, max(1.5, bw_v), 8.5, col_vtp, rx=1.5)
                add_text(br_x0 + bw_v + 5, ym + 3.5, f"£{v_p:,.0f}", size=9.0, weight="600", fill=col_vtp)
                add_rect(br_x0, ym + 6.5, max(1.5, bw_da), 8.5, col_da, rx=1.5)
                add_text(br_x0 + bw_da + 5, ym + 14.0, f"£{float(da_p):,.0f}", size=9.0, weight="600", fill=col_da)
            else:
                add_rect(br_x0, ym - 10.5, max(1.5, bw_b), 9.5, col_offer, rx=1.5)
                add_text(br_x0 + bw_b + 5, ym - 2.0, f"£{b_p:,.0f}", size=9.4, weight="600", fill=col_offer)
                add_rect(br_x0, ym + 1.5, max(1.5, bw_v), 9.5, col_vtp, rx=1.5)
                add_text(br_x0 + bw_v + 5, ym + 10.0, f"£{v_p:,.0f}", size=9.4, weight="600", fill=col_vtp)

    # =======================================================================
    # PLAIN-ENGLISH SUMMARY & SOURCE: y = 838..975
    # =======================================================================
    add_line(40, 836, w - 40, 836, rule, 1.0)
    emn_q = emn_s.get("qcv_mwh_per_day", 0.0)
    norm_q = norm.get("qcv_mwh_per_day", 0.0)
    q_diff_pct = (100.0 * (emn_q - norm_q) / norm_q) if norm_q > EPS else 0.0
    emn_o = emn_s.get("offer_mwh_per_day", 0.0)
    norm_o = norm.get("offer_mwh_per_day", 0.0)
    o_ratio = (emn_o / norm_o) if norm_o > EPS else 0.0
    boa_p_pct = (100.0 * (boa_emn_p - boa_norm_p) / boa_norm_p) if boa_norm_p > EPS else 0.0
    mid_p_pct = (100.0 * (mid_emn_p - mid_norm_p) / mid_norm_p) if mid_norm_p > EPS else 0.0
    max_win_boa = max((d.get("window_boa_offer_vwap", 0.0) for d in emn_days), default=0.0)

    dir_word = "lower" if q_diff_pct < 0 else "higher"
    s1 = (
        f"VTP demand turn-down did not increase during {period_label} tight-margin warnings: across the {emn_s.get('days', 0)} EMN weekdays, "
        f"VTPs averaged {emn_q:,.0f} MWh/day"
    )
    s2 = (
        f"({abs(q_diff_pct):.0f}% {dir_word} than normal weekdays at {norm_q:,.0f} MWh/day), even as NESO balancing offers rose {o_ratio:.1f}x "
        f"({emn_o:,.0f} vs. {norm_o:,.0f} MWh/day)."
    )
    s3 = (
        f"Average NESO BOA offer prices jumped {boa_p_pct:+.0f}% on EMN days (£{boa_emn_p:,.0f} vs. £{boa_norm_p:,.0f}/MWh, "
        f"reaching £{max_win_boa:,.0f}/MWh during peak constraint windows),"
    )
    if has_da:
        da_p_pct = (100.0 * (float(da_emn_p) - float(da_norm_p)) / float(da_norm_p)) if float(da_norm_p) > EPS else 0.0
        s4 = (
            f"while both within-day MID APX (£{mid_emn_p:,.0f}, {mid_p_pct:+.0f}%) and Day-Ahead N2EX (£{float(da_emn_p):,.0f}, {da_p_pct:+.0f}%) "
            f"rose modestly — showing VTPs track routine wholesale schedules, not BM stress."
        )
    else:
        s4 = (
            f"while estimated VTP traded prices (volume-weighted MID APX) rose just {mid_p_pct:+.0f}% (£{mid_emn_p:,.0f} vs. £{mid_norm_p:,.0f}/MWh), "
            f"consistent with fixed daily load shifting."
        )

    elems.append(
        f'<text x="40.0" y="862.0" font-family="{font}" font-size="11.6" fill="{body}">'
        f'<tspan font-weight="700" fill="{ink}">Summary: </tspan>{esc(s1)}</text>'
    )
    add_text(40, 881, s2, size=11.6, weight="400", fill=body)
    add_text(40, 903, s3, size=11.6, weight="400", fill=body)
    add_text(40, 922, s4, size=11.6, weight="400", fill=body)

    add_text(
        40, 962,
        f"Source: Elexon BMRS (ISPSTACK), SAA-I014 (MID APX / MPJ), and Nord Pool N2EX UK Day-Ahead ({period_label}, weekends excluded). VTP prices are P415 volume-weighted.",
        size=10.0, fill=muted,
    )

    header = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
    return "\n".join([header] + elems + ["</svg>"])


def build_chart_03(metrics: dict[str, Any]) -> str:
    """Chart 3: Regional (GSP Group) Alignment — Scotland Constraints vs. VTP Turn-Down."""
    reg = metrics["part2_emn_and_regional"]["regional_alignment"]
    scot = reg["scotland_summary"]
    rows = reg["constraint_emn_days"] if reg["constraint_emn_days"] else reg["full_window"]
    rows_mapped = [r for r in rows if r["gsp_group"] in GSP_NAMES]
    period_lbl = "Constraint EMN Days (Nov 24-27)" if reg["constraint_emn_days"] else "Full Analysis Window"

    c = SVGCanvas(
        title=f"Where Were VTPs Turning Down? Regional Alignment ({period_lbl})",
        subtitle="Comparing NESO grid-constraint balancing actions by region against where VTP P415 turn-downs occurred",
        footer_left=f"Across full window, {scot['conflict_vtp_qcv_mwh']:,.0f} MWh (£{scot['conflict_vtp_comp_gbp']:,.0f}) of Scottish VTP turn-down happened while NESO was paying Scottish plants to turn down.",
    )

    # Left panel: NESO SO-flagged Offers (+) vs SO-flagged Bids (-) by GSP
    lx, ly, lw, lh = 36, 84, 595, 560
    c.rect(lx, ly, lw, lh, fill=C_SURFACE, stroke=C_GRID, rx=6)
    c.text(lx + 16, ly + 26, "A. NESO Grid-Constraint Actions by Region (SO-Flagged MWh)", size=13.2, weight="700")
    c.text(lx + 16, ly + 44, "Right (Blue) = paid to turn UP; Left (Crimson) = paid to turn DOWN", size=10.6, fill=C_SUB)

    if rows_mapped:
        max_abs = max([max(r["offer_so_mwh"], abs(r["bid_so_mwh"])) for r in rows_mapped] + [1.0]) * 1.15
        px0, px1 = lx + 185, lx + lw - 42
        zero_x = px0 + (px1 - px0) * 0.50
        half_w = (px1 - px0) * 0.48
        c.line(zero_x, ly + 66, zero_x, ly + lh - 26, stroke=C_SUB, stroke_width=1.1)

        row_h = min(32, int((lh - 105) / max(1, len(rows_mapped))))
        for i, r in enumerate(rows_mapped):
            yy = ly + 78 + i * row_h
            lbl = f"{r['gsp_group']} - {r['region_name']}"
            lbl_col = C_CRIMSON if r["is_scotland"] else C_INK
            c.text(lx + 178, yy + 13, lbl, size=9.8, weight="700" if r["is_scotland"] else "400", fill=lbl_col, anchor="end")
            if r["offer_so_mwh"] > EPS:
                bw = (r["offer_so_mwh"] / max_abs) * half_w
                c.rect(zero_x, yy + 3, bw, 13, fill=C_BLUE, rx=2)
            if r["bid_so_mwh"] < -EPS:
                bw = (abs(r["bid_so_mwh"]) / max_abs) * half_w
                c.rect(zero_x - bw, yy + 3, bw, 13, fill=C_CRIMSON, rx=2)

    # Right panel: VTP P415 QCV by GSP Group
    rx, ry, rw, rh = 647, 84, 557, 560
    c.rect(rx, ry, rw, rh, fill=C_SURFACE, stroke=C_GRID, rx=6)
    c.text(rx + 16, ry + 26, "B. VTP P415 Turn-Down Volume by Region (MWh)", size=13.2, weight="700")
    c.text(rx + 16, ry + 44, "Crimson = Scotland (N & P, export-constrained); Teal = England & Wales", size=10.6, fill=C_SUB)

    if rows_mapped:
        max_q = max([r["vtp_qcv_mwh"] for r in rows_mapped] + [1.0]) * 1.18
        bx0, bx1 = rx + 185, rx + rw - 68
        span_w = bx1 - bx0
        row_h = min(32, int((rh - 105) / max(1, len(rows_mapped))))
        for i, r in enumerate(rows_mapped):
            yy = ry + 78 + i * row_h
            lbl = f"{r['gsp_group']} - {r['region_name']}"
            col = C_CRIMSON if r["is_scotland"] else C_TEAL
            c.text(rx + 178, yy + 13, lbl, size=9.8, weight="700" if r["is_scotland"] else "400", fill=C_CRIMSON if r["is_scotland"] else C_INK, anchor="end")
            bw = (r["vtp_qcv_mwh"] / max_q) * span_w
            c.rect(bx0, yy + 3, bw, 13, fill=col, rx=2)
            c.text(bx0 + bw + 5, yy + 13, f"{r['vtp_qcv_mwh']:,.0f} ({r['vtp_qcv_share_pct']:.1f}%)", size=9.3, weight="600", fill=col)

    return c.render()


def build_chart_04(metrics: dict[str, Any]) -> str:
    """Chart 4: Direct VTP Balancing Mechanism Actions (vtp_boa_sp)."""
    d3 = metrics["part3_direct_vtp_boa"]
    s = metrics["summary"]
    parties = d3["by_party"][:10]

    c = SVGCanvas(
        title="Direct VTP Actions in the Balancing Mechanism (V__* Units)",
        subtitle="Which VTP companies took direct NESO balancing instructions, how much volume, and at what prices?",
        footer_left=f"Total direct VTP actions: {d3['total_rows']:,} rows across {d3['distinct_units']} V__* units and {d3['distinct_parties']} parties ({d3['same_sp_unit_overlap_rows']} same-half-hour P415 unit overlaps).",
    )

    # Left panel: Top VTP parties by direct BOA volume
    lx, ly, lw, lh = 36, 84, 595, 560
    c.rect(lx, ly, lw, lh, fill=C_SURFACE, stroke=C_GRID, rx=6)
    c.text(lx + 16, ly + 26, "A. Direct Balancing Volume by VTP Company (MWh)", size=13.5, weight="700")
    c.text(lx + 16, ly + 44, "Blue = Offers (turn up / reduce demand); Amber = |Bids| (turn down / charge)", size=10.6, fill=C_SUB)

    if parties:
        max_v = max([max(p["offer_mwh"], abs(p["bid_mwh"])) for p in parties] + [1.0]) * 1.2
        bx0, bx1 = lx + 130, lx + lw - 65
        span_w = bx1 - bx0
        row_h = min(44, int((lh - 110) / max(1, len(parties))))
        for i, p in enumerate(parties):
            yy = ly + 82 + i * row_h
            c.text(lx + 122, yy + 14, p["party_id"], size=10.5, weight="600", fill=C_INK, anchor="end")
            ow = (p["offer_mwh"] / max_v) * span_w
            bw = (abs(p["bid_mwh"]) / max_v) * span_w
            c.rect(bx0, yy, ow, 12, fill=C_BLUE, rx=2)
            c.text(bx0 + ow + 5, yy + 10, f"{p['offer_mwh']:,.0f}", size=9.3, fill=C_BLUE, weight="600")
            c.rect(bx0, yy + 14, bw, 12, fill=C_AMBER, rx=2)
            c.text(bx0 + bw + 5, yy + 24, f"{abs(p['bid_mwh']):,.0f}", size=9.3, fill=C_AMBER, weight="600")
    else:
        c.text(lx + lw / 2, ly + lh / 2, "No direct V__* balancing actions recorded", size=12.0, fill=C_MUTED, anchor="middle")

    # Right panel: Price comparison (£/MWh)
    rx, ry, rw, rh = 647, 84, 557, 560
    c.rect(rx, ry, rw, rh, fill=C_SURFACE, stroke=C_GRID, rx=6)
    c.text(rx + 16, ry + 26, "B. Average Price Comparison (£/MWh)", size=13.5, weight="700")
    c.text(rx + 16, ry + 44, "Comparing direct VTP balancing prices against market averages and P415 rates", size=10.6, fill=C_SUB)

    price_items = [
        ("VTP Direct Offer Price", d3["offer_vwap_gbp_mwh"], C_BLUE),
        ("Market-Wide Offer Price", s["offer_vwap_gbp_mwh"], C_NAVY),
        ("Supplier Comp. Rate (SSC)", s["avg_ssc_gbp_mwh"], C_TEAL),
        ("System Buy Price (SBP)", s["avg_sbp_gbp_mwh"], C_PURPLE),
        ("Wholesale Price (MPJ)", s["avg_mpj_gbp_mwh"], C_MUTED),
        ("Market-Wide Bid Price", s["bid_vwap_gbp_mwh"], C_AMBER),
        ("VTP Direct Bid Price", d3["bid_vwap_gbp_mwh"], C_CRIMSON),
    ]
    valid_prices = [abs(v) for _, v, _ in price_items if v is not None]
    max_p = max(valid_prices + [100.0]) * 1.2
    px0, px1 = rx + 195, rx + rw - 55
    p_zero = px0 + (px1 - px0) * 0.28
    pos_w = px1 - p_zero
    neg_w = p_zero - px0

    c.line(p_zero, ry + 78, p_zero, ry + 415, stroke=C_SUB, stroke_width=1.1)
    c.text(p_zero, ry + 432, "£0", size=9.8, fill=C_MUTED, anchor="middle")

    for i, (lbl, val, col) in enumerate(price_items):
        yy = ry + 92 + i * 44
        c.text(rx + 186, yy + 14, lbl, size=10.4, weight="600", fill=C_INK, anchor="end")
        if val is None:
            c.text(p_zero + 8, yy + 14, "No data", size=9.8, fill=C_MUTED)
            continue
        if val >= 0:
            bw = min(pos_w, (val / max_p) * pos_w)
            c.rect(p_zero, yy + 3, bw, 16, fill=col, rx=2)
            c.text(p_zero + bw + 5, yy + 15, f"£{val:,.2f}", size=9.8, weight="700", fill=col)
        else:
            bw = min(neg_w, (abs(val) / max_p) * neg_w)
            c.rect(p_zero - bw, yy + 3, bw, 16, fill=col, rx=2)
            c.text(p_zero - bw - 5, yy + 15, f"£{val:,.2f}", size=9.8, weight="700", fill=col, anchor="end")

    # Overlap summary box
    c.rect(rx + 16, ry + 455, rw - 32, 86, fill=C_BG, stroke=C_GRID, rx=5)
    c.text(rx + 28, ry + 478, "Overlap with P415 Wholesale Turn-Down", size=11.5, weight="700", fill=C_INK)
    c.text(
        rx + 28, ry + 500,
        f"• Units doing both direct BOAs & P415: {d3['overlap_units_in_p415']} of {d3['distinct_units']} V__* units",
        size=10.5, fill=C_SUB,
    )
    c.text(
        rx + 28, ry + 520,
        f"• Same half-hour overlap: {d3['same_sp_unit_overlap_rows']:,} unit-level rows ({d3['same_sp_party_overlap_rows']:,} party-level rows)",
        size=10.5, fill=C_SUB,
    )

    return c.render()


def verify_svg_xml(svg_path: pathlib.Path) -> int:
    """Parse generated SVG XML to confirm well-formedness and return text count."""
    tree = ET.parse(svg_path)
    root = tree.getroot()
    texts = [el for el in root.iter() if el.tag.endswith("text")]
    assert len(texts) > 0, f"SVG {svg_path.name} has no text elements"
    return len(texts)


# ---------------------------------------------------------------------------
# Plain-English Markdown Report Builder
# ---------------------------------------------------------------------------
def _fmt_r(v: float | None) -> str:
    return f"{v:+.3f}" if v is not None else "—"


def _fmt_gbp(v: float | None, decimals: int = 2) -> str:
    if v is None:
        return "—"
    if v < 0:
        return f"-£{abs(v):,.{decimals}f}"
    return f"£{v:,.{decimals}f}"


def build_markdown_report(metrics: dict[str, Any], chart_rel_dir: str = "boa_vtp") -> str:
    s = metrics["summary"]
    p1 = metrics["part1_market_vs_vtp"]
    mc_qcv = p1["market_correlations"]["qcv_mwh"]
    p2 = metrics["part2_emn_and_regional"]
    emn_s = p2["emn_summary"]
    norm_s = p2["normal_summary"]
    reg = p2["regional_alignment"]
    scot = reg["scotland_summary"]
    d3 = metrics["part3_direct_vtp_boa"]

    r_off_raw = mc_qcv["offer_mwh"]["raw_r"]
    r_off_ctrl = mc_qcv["offer_mwh"]["within_sp_r"]
    r_mpj_raw = mc_qcv["mpj"]["raw_r"]
    r_mpj_ctrl = mc_qcv["mpj"]["within_sp_r"]
    r_sbp_ctrl = mc_qcv["sbp"]["within_sp_r"]

    # Plain-English headline verdict based on the actual numbers
    if r_off_ctrl is not None and abs(r_off_ctrl) < 0.20:
        headline_link = (
            f"very weak once routine time-of-day patterns are removed "
            f"(same-half-hour correlation with NESO turn-up volume is **{_fmt_r(r_off_ctrl)}**, "
            f"compared with a raw correlation of **{_fmt_r(r_off_raw)}**)"
        )
    elif r_off_ctrl is not None and r_off_ctrl >= 0.20:
        headline_link = (
            f"positively linked even after removing routine time-of-day patterns "
            f"(same-half-hour correlation with NESO turn-up volume is **{_fmt_r(r_off_ctrl)}**, "
            f"raw **{_fmt_r(r_off_raw)}**)"
        )
    else:
        headline_link = (
            f"weak or negative after removing routine time-of-day patterns "
            f"(same-half-hour correlation with NESO turn-up volume is **{_fmt_r(r_off_ctrl)}**, "
            f"raw **{_fmt_r(r_off_raw)}**)"
        )

    lines: list[str] = [
        "# Do Virtual Trading Parties (VTPs) Follow NESO Grid Balancing Actions?",
        "",
        "## Plain-English Summary",
        "",
        f"Across **{s['days']} days** ({s['dates'][0]} to {s['dates'][-1]}, **{s['sp_count']:,} half-hours**), we compared flexible demand turn-down sold by Virtual Trading Parties (**VTPs**) under Great Britain's **P415** wholesale market rule against real-time balancing instructions (**BOAs**) issued by the National Energy System Operator (**NESO**).",
        "",
        f"- **Key Finding 1 — Routine schedules explain most of the raw link:** Across all half-hours, VTP P415 turn-down (**{s['vtp_qcv_mwh']:,.1f} MWh**, costing **£{s['vtp_comp_gbp']:,.2f}** in supplier compensation) is {headline_link}. Comparing the same half-hour across different days shows whether VTPs respond to day-to-day grid stress rather than simply turning down at the same evening hours every day.",
        f"- **Key Finding 2 — Tight-margin warning (EMN) days & regional bottlenecks:** On the **{emn_s.get('days', 0)} EMN warning days** (all weekdays) in our window, VTPs averaged **{emn_s.get('qcv_mwh_per_day', 0):,.1f} MWh/day** vs. **{norm_s.get('qcv_mwh_per_day', 0):,.1f} MWh/day** on normal weekdays (weekends excluded), while NESO turn-up offers averaged **{emn_s.get('offer_mwh_per_day', 0):,.1f} MWh/day** vs. **{norm_s.get('offer_mwh_per_day', 0):,.1f} MWh/day**. Regionally, **{scot['conflict_vtp_qcv_mwh']:,.1f} MWh** (**£{scot['conflict_vtp_comp_gbp']:,.2f}**) of Scottish VTP turn-down took place during the exact half-hours when NESO was paying Scottish generators to turn *down* due to transmission bottlenecks.",
        f"- **Key Finding 3 — Direct VTP Balancing Mechanism actions:** Separate from P415 wholesale trading, **{d3['distinct_units']} VTP units** (`V__*`) across **{d3['distinct_parties']} companies** received **{d3['total_rows']:,}** direct NESO balancing instructions totalling **{d3['offer_mwh']:,.1f} MWh** of turn-up Offers (average **{_fmt_gbp(d3['offer_vwap_gbp_mwh'])}/MWh**) and **{abs(d3['bid_mwh']):,.1f} MWh** of turn-down Bids (average **{_fmt_gbp(d3['bid_vwap_gbp_mwh'])}/MWh**).",
        "",
        "### Plain-English Guide to Terms Used in This Report",
        "",
        "- **VTP (Virtual Trading Party):** A company that groups together flexible electricity users (such as home EV chargers, batteries, or commercial sites) to trade in the electricity market without owning a traditional power station.",
        "- **P415:** A Great Britain market rule allowing VTPs to sell demand reductions in the wholesale electricity market. Electricity suppliers are paid a fixed **SSC (Supplier Compensation Price)** — averaging **£{:.2f}/MWh** here — for the power their customers did not buy.".format(s["avg_ssc_gbp_mwh"]),
        "- **BOA (Bid-Offer Acceptance):** A real-time instruction from **NESO** (the grid operator) paying a power plant, battery, or flexible unit to turn up (**Offer**, positive MWh) or turn down (**Bid**, negative MWh) to keep electricity supply and demand balanced.",
        "- **SO-flagged (System Operator flagged):** A balancing instruction caused by a local grid bottleneck (for example, too much wind power in Scotland trying to flow south) rather than a nationwide shortage of electricity.",
        "- **EMN (Electricity Margin Notice):** A public warning from NESO that spare power supply is tight and extra generation or demand reduction may be needed.",
        "- **SBP (System Buy Price) & MPJ (Market Price):** `MPJ` is the half-hourly wholesale price agreed ahead of delivery; `SBP` is the imbalance price charged when the grid is short of power.",
        "- **GSP Group (Grid Supply Point Group):** One of Great Britain's 14 regional electricity distribution zones (A to M in England & Wales; N and P in Scotland).",
        "",
        "---",
        "",
        "## 1. Market-Wide Balancing Actions vs. VTP P415 Activity",
        "",
        f"![Raw vs Same-Half-Hour Correlations]({chart_rel_dir}/01_raw_vs_same_half_hour_correlations.svg)",
        "",
        "### Why Comparing the Same Half-Hour Across Days Matters",
        "",
        "Both national electricity demand and VTP turn-down follow a predictable daily routine: activity is quiet overnight and peaks in the late afternoon and early evening. If we simply correlate all half-hours together (a **raw correlation**), two things that both happen at 5:30 PM every day will look strongly linked even if VTPs never change their behaviour when the grid is actually under stress.",
        "",
        "To separate genuine response from routine schedules, we also compute the **same-half-hour correlation**: we compare 5:30 PM on one day against 5:30 PM on other days (and do the same for every other half-hour of the day). A strong positive number here means VTPs genuinely turned down more on days when NESO needed more balancing help at that exact time of day.",
        "",
        "| Balancing or Price Measure | Half-Hours (n) | Raw Link (All Half-Hours) | Same Half-Hour Across Days | Average Across 48 Half-Hours |",
        "|---|---:|---:|---:|---:|",
    ]

    for col in (
        "offer_mwh",
        "offer_energy_mwh",
        "offer_so_mwh",
        "abs_bid_mwh",
        "abs_bid_so_mwh",
        "net_boa_mwh",
        "offer_vwap",
        "bid_vwap",
        "max_offer_price",
        "sbp",
        "mpj",
    ):
        item = mc_qcv[col]
        lines.append(
            f"| {item['label']} | {item['n']:,} | {_fmt_r(item['raw_r'])} | **{_fmt_r(item['within_sp_r'])}** | {_fmt_r(item['mean_sp_r'])} |"
        )

    lines += [
        "",
        f"In plain terms: VTP turn-down volume has a raw link of **{_fmt_r(r_off_raw)}** to NESO turn-up Offers and **{_fmt_r(r_mpj_raw)}** to the wholesale price (`MPJ`). Once we remove the routine time-of-day pattern, the link to NESO Offers is **{_fmt_r(r_off_ctrl)}**, the link to wholesale price (`MPJ`) is **{_fmt_r(r_mpj_ctrl)}**, and the link to the System Buy Price (`SBP`) is **{_fmt_r(r_sbp_ctrl)}**.",
        "",
        "### Breakdown by VTP Company",
        "",
        "| VTP Company | P415 Turn-Down (MWh) | Compensation (£) | Share of P415 | Raw Link to Offers | Same-Half-Hour Link to Offers | Same-Half-Hour Link to MPJ | Same-Half-Hour Link to SBP |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for p in p1["per_vtp"]:
        co = p["correlations"]
        lines.append(
            f"| **{p['party_id']}** | {p['qcv_mwh']:,.1f} | {_fmt_gbp(p['comp_gbp'], 0)} | {p['qcv_share_pct']:.1f}% | "
            f"{_fmt_r(co['offer_mwh']['raw_r'])} | **{_fmt_r(co['offer_mwh']['within_sp_r'])}** | "
            f"{_fmt_r(co['mpj']['within_sp_r'])} | {_fmt_r(co['sbp']['within_sp_r'])} |"
        )

    lines += [
        "",
        "---",
        "",
        "## 2. Tight-Margin Warning (EMN) Days & Regional Grid Alignment",
        "",
        f"![EMN Days vs Normal Days]({chart_rel_dir}/02_emn_days_vs_normal_days.svg)",
        "",
        "### EMN Warning Days vs. Normal Weekdays (Weekends Excluded)",
        "",
        "| Day Group | Days | VTP Turn-Down (MWh/day) | NESO Offers (MWh/day) | Grid-Constraint Offers (MWh/day) | Grid-Constraint Bids (MWh/day) | Average Offer Price (£/MWh) | Average SBP (£/MWh) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]

    if norm_s.get("days", 0) > 0:
        lines.append(
            f"| **Normal Weekdays (Non-EMN)** | {norm_s['days']} | {norm_s['qcv_mwh_per_day']:,.1f} | {norm_s['offer_mwh_per_day']:,.1f} | "
            f"{norm_s['offer_so_mwh_per_day']:,.1f} | {abs(norm_s['bid_so_mwh_per_day']):,.1f} | £{norm_s['offer_vwap']:,.2f} | £{norm_s['avg_sbp']:,.2f} |"
        )
    if emn_s.get("days", 0) > 0:
        lines.append(
            f"| **All EMN Warning Days** | {emn_s['days']} | {emn_s['qcv_mwh_per_day']:,.1f} | {emn_s['offer_mwh_per_day']:,.1f} | "
            f"{emn_s['offer_so_mwh_per_day']:,.1f} | {abs(emn_s['bid_so_mwh_per_day']):,.1f} | £{emn_s['offer_vwap']:,.2f} | £{emn_s['avg_sbp']:,.2f} |"
        )
    c_emn = p2["constraint_emn_summary"]
    if c_emn.get("days", 0) > 0:
        lines.append(
            f"| **Constraint EMN Days (Nov 24–27)** | {c_emn['days']} | {c_emn['qcv_mwh_per_day']:,.1f} | {c_emn['offer_mwh_per_day']:,.1f} | "
            f"{c_emn['offer_so_mwh_per_day']:,.1f} | {abs(c_emn['bid_so_mwh_per_day']):,.1f} | £{c_emn['offer_vwap']:,.2f} | £{c_emn['avg_sbp']:,.2f} |"
        )

    if p2["emn_day_details"]:
        lines += [
            "",
            "| EMN Date & Window | Full-Day VTP Turn-Down (MWh) | Window VTP Turn-Down vs. Normal | Window NESO Offers vs. Normal | Peak Offer Price (£/MWh) |",
            "|---|---:|---:|---:|---:|",
        ]
        for d in p2["emn_day_details"]:
            vq = f"{d['window_qcv_vs_normal_pct']:+.1f}%" if d["window_qcv_vs_normal_pct"] is not None else "—"
            vo = f"{d['window_offer_vs_normal_pct']:+.1f}%" if d["window_offer_vs_normal_pct"] is not None else "—"
            lines.append(
                f"| **{d['label']}** (`{d['date']}`) | {d['day_qcv_mwh']:,.1f} | {vq} ({d['window_qcv_mwh']:,.1f} vs {d['normal_window_qcv_mwh']:,.1f} MWh) | "
                f"{vo} ({d['window_offer_mwh']:,.0f} vs {d['normal_window_offer_mwh']:,.0f} MWh) | £{d['day_max_offer_price']:,.2f} |"
            )

    lines += [
        "",
        "### Regional Alignment by Grid Supply Point (GSP) Group",
        "",
        f"![Regional GSP Alignment]({chart_rel_dir}/03_regional_gsp_alignment.svg)",
        "",
        "Because P415 wholesale trading does not take local grid bottlenecks into account, VTPs can be paid to turn down electricity demand in Scotland (`N` Southern Scotland and `P` Northern Scotland) even when transmission lines heading south are full and NESO is paying Scottish wind farms to switch *off* (SO-flagged Bids).",
        "",
        "> **Regional mapping note:** Large transmission-connected power plants and non-BM trades do not belong to a single regional distribution zone, so they appear in `UNMAPPED` below. Distribution-connected units map directly to GSP groups `A`–`P`, which already clearly shows the north-to-south grid bottleneck.",
        "",
        f"- **Full window ({s['days']} days):** Scotland (`N` + `P`) accounted for **{scot['full_window_vtp_qcv_mwh']:,.1f} MWh** (**{scot['full_window_vtp_share_pct']:.1f}%** of all GB VTP P415 turn-down, **£{scot['full_window_vtp_comp_gbp']:,.2f}**). Of that Scottish VTP volume, **{scot['conflict_vtp_qcv_mwh']:,.1f} MWh** (**{scot['conflict_vtp_pct_of_scotland_qcv']:.1f}%**, costing **£{scot['conflict_vtp_comp_gbp']:,.2f}**) occurred during the **{scot['conflict_sps_with_vtp_qcv']:,}** exact half-hours when NESO was actively paying Scottish plants to turn *down* for grid constraints.",
        f"- **Nov 24–27 constraint EMN days:** NESO paid Scottish generators to turn down **{abs(scot['constraint_emn_bid_so_mwh']):,.0f} MWh** (`SO-flagged Bids`) while paying England & Wales generators to turn up **{scot['constraint_emn_ew_offer_so_mwh']:,.0f} MWh** (`SO-flagged Offers`). During those same 4 days, VTPs turned down **{scot['constraint_emn_vtp_qcv_mwh']:,.1f} MWh** in Scotland (**{scot['constraint_emn_vtp_share_pct']:.1f}%** of GB VTP volume), including **{scot['constraint_emn_conflict_qcv_mwh']:,.1f} MWh** (**£{scot['constraint_emn_conflict_comp_gbp']:,.2f}**) during active Scottish turn-down half-hours.",
        "",
        "| GSP Group | Region | Full-Window NESO Constraint Offers (MWh) | Full-Window NESO Constraint Bids (MWh) | Full-Window VTP Turn-Down (MWh) | Share of VTP Turn-Down |",
        "|---|---|---:|---:|---:|---:|",
    ]

    for g in reg["full_window"]:
        if g["gsp_group"] not in GSP_NAMES and g["vtp_qcv_mwh"] <= EPS and g["offer_so_mwh"] <= EPS and abs(g["bid_so_mwh"]) <= EPS:
            continue
        tag = " **(Scotland)**" if g["is_scotland"] else ""
        lines.append(
            f"| `{g['gsp_group']}` | {g['region_name']}{tag} | {g['offer_so_mwh']:,.1f} | {g['bid_so_mwh']:,.1f} | {g['vtp_qcv_mwh']:,.1f} | {g['vtp_qcv_share_pct']:.1f}% |"
        )

    lines += [
        "",
        "---",
        "",
        "## 3. Direct VTP Balancing Mechanism Actions (`V__*` Units)",
        "",
        f"![Direct VTP Balancing Actions]({chart_rel_dir}/04_direct_vtp_balancing_actions.svg)",
        "",
        "In addition to P415 wholesale trading, some VTP units (`V__*`) participate directly in NESO's Balancing Mechanism and receive real-time Bid-Offer Acceptances (`vtp_boa_sp`).",
        "",
        f"- **Volume & Scope:** **{d3['total_rows']:,}** direct balancing actions across **{d3['distinct_units']} `V__*` units** and **{d3['distinct_parties']} companies**: **{d3['offer_mwh']:,.1f} MWh** of Offers ({d3['offer_so_share_pct']:.1f}% grid-constraint / SO-flagged) and **{abs(d3['bid_mwh']):,.1f} MWh** of Bids ({d3['bid_so_share_pct']:.1f}% grid-constraint / SO-flagged).",
        f"- **Prices:** Direct VTP Offers averaged **{_fmt_gbp(d3['offer_vwap_gbp_mwh'])}/MWh** (vs. market-wide Offer average of **£{s['offer_vwap_gbp_mwh']:,.2f}/MWh**, `SSC` of **£{s['avg_ssc_gbp_mwh']:,.2f}/MWh**, and `SBP` of **£{s['avg_sbp_gbp_mwh']:,.2f}/MWh**). Direct VTP Bids averaged **{_fmt_gbp(d3['bid_vwap_gbp_mwh'])}/MWh** (vs. market-wide Bid average of **£{s['bid_vwap_gbp_mwh']:,.2f}/MWh**).",
        f"- **Overlap with P415 wholesale activity:** **{d3['overlap_units_in_p415']}** of the **{d3['distinct_units']}** `V__*` units (**{d3['overlap_parties_in_p415']}** of **{d3['distinct_parties']}** companies) also had P415 compensated turn-down in this window, with **{d3['same_sp_unit_overlap_rows']:,}** unit-level rows (**{d3['same_sp_party_overlap_rows']:,}** party-level rows) occurring in the exact same half-hour. In other words, the companies receiving direct NESO balancing instructions are largely separate from the biggest P415 wholesale VTPs.",
        "",
    ]

    if d3["by_party"]:
        lines += [
            "| VTP Company | `V__*` Units | Direct Offers (MWh) | Offer Avg Price (£/MWh) | Direct Bids (MWh) | Bid Avg Price (£/MWh) | Also Active in P415? | Same-Half-Hour Unit Overlaps |",
            "|---|---:|---:|---:|---:|---:|:---:|---:|",
        ]
        for p in d3["by_party"][:15]:
            lines.append(
                f"| **{p['party_id']}** | {p['unit_count']} | {p['offer_mwh']:,.1f} | {_fmt_gbp(p['offer_vwap'])} | "
                f"{p['bid_mwh']:,.1f} | {_fmt_gbp(p['bid_vwap'])} | {'Yes' if p['also_in_p415'] else 'No'} | {p['same_sp_p415_unit_overlap_rows']:,} |"
            )

    lines += [
        "",
        "---",
        "",
        f"*Reproducibility: `python3 scripts/generate_boa_vtp_analysis.py` (pure Python standard library, built-in accounting checks passed). Verified metrics JSON: `reports/{chart_rel_dir}/verified_metrics.json`.*",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public Entry Point & CLI
# ---------------------------------------------------------------------------
def run_analysis(
    db_path: pathlib.Path | str = DEFAULT_DB_PATH,
    out_dir: pathlib.Path | str = DEFAULT_OUT_DIR,
    report_path: pathlib.Path | str | None = DEFAULT_REPORT_PATH,
    dates: list[str] | None = None,
) -> dict[str, Any]:
    """Run the full BOA-vs-VTP analysis, assertions, charts, JSON, and Markdown report."""
    db_p = pathlib.Path(db_path)
    out_p = pathlib.Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(f"file:{db_p}?mode=ro", uri=True)
    try:
        metrics = compute_all_metrics(con, dates=dates)
    finally:
        con.close()

    run_reconciliation_assertions(metrics)

    # Write verified_metrics.json
    json_path = out_p / "verified_metrics.json"
    json_path.write_text(json.dumps(metrics, indent=2, allow_nan=False), encoding="utf-8")

    # Build & verify SVG charts
    charts = [
        ("01_raw_vs_same_half_hour_correlations.svg", build_chart_01),
        ("02_emn_days_vs_normal_days.svg", build_chart_02),
        ("03_regional_gsp_alignment.svg", build_chart_03),
        ("04_direct_vtp_balancing_actions.svg", build_chart_04),
    ]
    for fname, builder in charts:
        svg_path = out_p / fname
        svg_path.write_text(builder(metrics), encoding="utf-8")
        verify_svg_xml(svg_path)

    # Write Markdown report
    if report_path is not None:
        rep_p = pathlib.Path(report_path)
        rep_p.parent.mkdir(parents=True, exist_ok=True)
        try:
            rel_dir = out_p.relative_to(rep_p.parent).as_posix()
        except ValueError:
            rel_dir = out_p.name
        rep_p.write_text(build_markdown_report(metrics, chart_rel_dir=rel_dir), encoding="utf-8")

    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze NESO balancing actions (BOAs) vs. VTP P415 and direct BM activity."
    )
    parser.add_argument("--db", type=pathlib.Path, default=DEFAULT_DB_PATH, help="Path to SQLite database")
    parser.add_argument("--out-dir", type=pathlib.Path, default=DEFAULT_OUT_DIR, help="Output directory for JSON and SVGs")
    parser.add_argument("--report", type=pathlib.Path, default=DEFAULT_REPORT_PATH, help="Output path for Markdown report")
    parser.add_argument("--dates", type=str, default=None, help="Optional comma-separated settlement dates")
    args = parser.parse_args()

    date_list = [d.strip() for d in args.dates.split(",") if d.strip()] if args.dates else None
    metrics = run_analysis(
        db_path=args.db,
        out_dir=args.out_dir,
        report_path=args.report,
        dates=date_list,
    )
    s = metrics["summary"]
    print(
        f"[PASS] Analyzed {s['days']} days ({s['sp_count']} half-hours) | "
        f"VTP QCV={s['vtp_qcv_mwh']:,.1f} MWh (£{s['vtp_comp_gbp']:,.2f}) | "
        f"NESO Offers={s['offer_mwh']:,.1f} MWh | Direct VTP BOAs={metrics['part3_direct_vtp_boa']['total_rows']:,}"
    )


if __name__ == "__main__":
    main()
