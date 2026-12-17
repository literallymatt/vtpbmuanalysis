"""Synthetic-DB test suite for scripts/generate_boa_vtp_analysis.py."""

from __future__ import annotations

import json
import math
import pathlib
import sqlite3
import xml.etree.ElementTree as ET

import pytest

from scripts.generate_boa_vtp_analysis import (
    pearson_r,
    run_analysis,
    within_sp_pearson_r,
)

FORBIDDEN_JARGON = [
    "diurnal",
    "heteroskedastic",
    "endogeneity",
    "attenuation",
    "exogenous",
    "counterfactual",
    "autocorrelation",
    "homoskedastic",
    "stochastic",
]


def _create_schema(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        CREATE TABLE bmus (
            elexon_bmu_id TEXT PRIMARY KEY,
            national_grid_bmu_id TEXT,
            bmu_name TEXT,
            bmu_type TEXT,
            lead_party_id TEXT,
            lead_party_name TEXT,
            fuel_type TEXT,
            gsp_group_id TEXT,
            gsp_group_name TEXT,
            demand_capacity REAL DEFAULT 0,
            generation_capacity REAL DEFAULT 0,
            pc_flag TEXT
        );
        CREATE TABLE sp_market_data (
            settlement_date TEXT NOT NULL,
            sp INTEGER NOT NULL,
            run_type TEXT NOT NULL,
            ssc REAL DEFAULT 0,
            sbp REAL DEFAULT 0,
            ssp REAL DEFAULT 0,
            mpj REAL DEFAULT 0,
            tot_demand REAL DEFAULT 0,
            tot_gen REAL DEFAULT 0,
            nivj REAL DEFAULT 0,
            qcvj REAL DEFAULT 0,
            sccj REAL DEFAULT 0,
            scvj REAL DEFAULT 0,
            sdcj REAL DEFAULT 0,
            cmpj REAL DEFAULT 0,
            PRIMARY KEY (settlement_date, sp)
        );
        CREATE TABLE bmu_sp_compensation (
            settlement_date TEXT NOT NULL,
            sp INTEGER NOT NULL,
            pri_bmu_id TEXT NOT NULL,
            sec_bmu_id TEXT NOT NULL,
            run_type TEXT NOT NULL,
            pri_party_id TEXT NOT NULL,
            sec_party_id TEXT NOT NULL,
            gsp_group TEXT DEFAULT '',
            vbmusdv REAL DEFAULT 0,
            sp_proportion REAL DEFAULT 0,
            qsd REAL DEFAULT 0,
            qcv REAL DEFAULT 0,
            ssc REAL DEFAULT 0,
            comp_cashflow REAL DEFAULT 0,
            PRIMARY KEY (settlement_date, sp, pri_bmu_id, sec_bmu_id)
        );
        CREATE TABLE sbmu_baseline_sp (
            settlement_date TEXT NOT NULL,
            sp INTEGER NOT NULL,
            sec_bmu_id TEXT NOT NULL,
            run_type TEXT NOT NULL,
            sec_party_id TEXT NOT NULL,
            gsp_group TEXT DEFAULT '',
            pc_flag TEXT DEFAULT '',
            fpn REAL DEFAULT 0,
            qme REAL DEFAULT 0,
            sev REAL DEFAULT 0,
            qm REAL DEFAULT 0,
            qdei REAL DEFAULT 0,
            qsd REAL DEFAULT 0,
            qcv REAL DEFAULT 0,
            wmi REAL DEFAULT 0,
            wmi_flag INTEGER DEFAULT 0,
            PRIMARY KEY (settlement_date, sp, sec_bmu_id)
        );
        CREATE TABLE sp_balancing_summary (
            settlement_date TEXT NOT NULL,
            sp INTEGER NOT NULL,
            offer_mwh REAL DEFAULT 0,
            bid_mwh REAL DEFAULT 0,
            net_boa_mwh REAL DEFAULT 0,
            offer_so_mwh REAL DEFAULT 0,
            offer_energy_mwh REAL DEFAULT 0,
            bid_so_mwh REAL DEFAULT 0,
            bid_energy_mwh REAL DEFAULT 0,
            offer_vwap REAL DEFAULT 0,
            bid_vwap REAL DEFAULT 0,
            offer_so_vwap REAL DEFAULT 0,
            offer_energy_vwap REAL DEFAULT 0,
            bid_so_vwap REAL DEFAULT 0,
            bid_energy_vwap REAL DEFAULT 0,
            max_offer_price REAL DEFAULT 0,
            min_bid_price REAL DEFAULT 0,
            offer_cost_gbp REAL DEFAULT 0,
            bid_cost_gbp REAL DEFAULT 0,
            offer_count INTEGER DEFAULT 0,
            bid_count INTEGER DEFAULT 0,
            bsad_offer_mwh REAL DEFAULT 0,
            bsad_bid_mwh REAL DEFAULT 0,
            PRIMARY KEY (settlement_date, sp)
        );
        CREATE TABLE gsp_balancing_summary (
            settlement_date TEXT NOT NULL,
            sp INTEGER NOT NULL,
            gsp_group TEXT NOT NULL,
            offer_mwh REAL DEFAULT 0,
            bid_mwh REAL DEFAULT 0,
            offer_so_mwh REAL DEFAULT 0,
            bid_so_mwh REAL DEFAULT 0,
            offer_vwap REAL DEFAULT 0,
            bid_vwap REAL DEFAULT 0,
            offer_cost_gbp REAL DEFAULT 0,
            bid_cost_gbp REAL DEFAULT 0,
            action_count INTEGER DEFAULT 0,
            PRIMARY KEY (settlement_date, sp, gsp_group)
        );
        CREATE TABLE vtp_boa_sp (
            settlement_date TEXT NOT NULL,
            sp INTEGER NOT NULL,
            bid_offer TEXT NOT NULL,
            sequence_number INTEGER NOT NULL,
            bmu_id TEXT NOT NULL,
            sec_party_id TEXT DEFAULT '',
            gsp_group TEXT DEFAULT '',
            acceptance_id INTEGER,
            bid_offer_pair_id INTEGER,
            so_flag INTEGER DEFAULT 0,
            cadl_flag INTEGER DEFAULT 0,
            stor_flag INTEGER DEFAULT 0,
            repriced_flag INTEGER DEFAULT 0,
            original_price REAL DEFAULT 0,
            final_price REAL DEFAULT 0,
            volume REAL DEFAULT 0,
            tlm_adjusted_volume REAL,
            tlm_adjusted_cost REAL,
            PRIMARY KEY (settlement_date, sp, bid_offer, sequence_number, bmu_id)
        );
        """
    )


def _seed_synthetic_db(db_path: pathlib.Path) -> None:
    con = sqlite3.connect(db_path)
    _create_schema(con)

    # BMU metadata for direct VTP BOA lookup
    con.executemany(
        "INSERT INTO bmus (elexon_bmu_id, lead_party_id, gsp_group_id) VALUES (?, ?, ?)",
        [
            ("V__ALOND001", "LONDELEC", "_A"),
            ("V__ALOND002", "LONDELEC", "_A"),
            ("V__HZENO001", "ZENOBER1", "_H"),
        ],
    )

    # 8 days: 4 normal days + 4 EMN days (Oct 6, Nov 9, Nov 24, Nov 25)
    dates = [
        "2026-10-06",  # EMN 15:00-23:00 (SP 31-46)
        "2026-11-01",  # Normal
        "2026-11-02",  # Normal
        "2026-11-03",  # Normal
        "2026-11-04",  # Normal
        "2026-11-09",  # EMN 08:00-11:00 (SP 17-22)
        "2026-11-24",  # Constraint EMN
        "2026-11-25",  # Constraint EMN
    ]
    ssc = 100.0  # Clean £100/MWh for exact mental math

    # Day-level offer shock so within-SP variation is large and clean
    day_shocks = {
        "2026-10-06": 250.0,
        "2026-11-01": -60.0,
        "2026-11-02": 10.0,
        "2026-11-03": -30.0,
        "2026-11-04": 40.0,
        "2026-11-09": 180.0,
        "2026-11-24": 300.0,
        "2026-11-25": 320.0,
    }

    for d_idx, d in enumerate(dates):
        is_constraint = d in ("2026-11-24", "2026-11-25")
        shock = day_shocks[d]
        for sp in range(1, 49):
            # Routine time-of-day shape: peaks in evening (SP 33..40), low overnight
            evening_bump = 1.0 if 33 <= sp <= 40 else (0.45 if 17 <= sp <= 32 else 0.1)
            extra_emn = 0.0
            if d == "2026-10-06" and 31 <= sp <= 46:
                extra_emn = 400.0
            elif d == "2026-11-09" and 17 <= sp <= 22:
                extra_emn = 350.0
            elif is_constraint and 33 <= sp <= 40:
                extra_emn = 500.0

            offer_mwh = max(50.0, 200.0 + 400.0 * evening_bump + shock + extra_emn)
            offer_so = offer_mwh * (0.65 if is_constraint else 0.25)
            offer_en = offer_mwh - offer_so

            bid_mwh = -(300.0 if is_constraint else 100.0)
            bid_so = bid_mwh * (0.80 if is_constraint else 0.30)
            bid_en = bid_mwh - bid_so
            net_boa = offer_mwh + bid_mwh

            offer_vwap = 120.0 + 0.1 * offer_mwh
            bid_vwap = -40.0 if is_constraint else 20.0
            max_offer = offer_vwap + 80.0
            sbp = 90.0 + 0.08 * offer_mwh
            mpj = 80.0 + 60.0 * evening_bump + 0.05 * shock

            # VTP 1: AXLEENER — PURE ROUTINE schedule (same every day at each SP!)
            # Tiny deterministic noise orthogonal to day_shocks so variance is non-zero
            axle_a = 10.0 + 40.0 * evening_bump + (0.01 if (d_idx + sp) % 2 == 0 else -0.01)
            axle_n = 5.0  # Constant 5 MWh in Scotland (GSP N) every half-hour

            # VTP 2: REFLEXI — GENUINELY RESPONSIVE to day-to-day offer volume!
            reflexi_h = max(1.0, 5.0 + 15.0 * evening_bump + 0.04 * (shock + extra_emn))

            # VTP 3: LONDELEC — small P415 unit on SP 35 only
            lond_a = 4.0 if sp == 35 else 0.0

            tot_qcv = axle_a + axle_n + reflexi_h + lond_a
            tot_scvj = tot_qcv * ssc

            con.execute(
                """
                INSERT INTO sp_market_data
                (settlement_date, sp, run_type, ssc, sbp, ssp, mpj, qcvj, scvj)
                VALUES (?, ?, 'SF', ?, ?, ?, ?, ?, ?)
                """,
                (d, sp, ssc, sbp, sbp - 10.0, mpj, tot_qcv, tot_scvj),
            )
            con.execute(
                """
                INSERT INTO sp_balancing_summary
                (settlement_date, sp, offer_mwh, bid_mwh, net_boa_mwh,
                 offer_so_mwh, offer_energy_mwh, bid_so_mwh, bid_energy_mwh,
                 offer_vwap, bid_vwap, max_offer_price, min_bid_price,
                 offer_cost_gbp, bid_cost_gbp, offer_count, bid_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 10, 5)
                """,
                (
                    d, sp, offer_mwh, bid_mwh, net_boa,
                    offer_so, offer_en, bid_so, bid_en,
                    offer_vwap, bid_vwap, max_offer, bid_vwap - 10.0,
                    offer_mwh * offer_vwap, bid_mwh * bid_vwap,
                ),
            )

            # SBMU rows
            sbmu_rows = [
                (d, sp, "V__AAXLE001", "SF", "AXLEENER", "A", -100.0, axle_a, axle_a),
                (d, sp, "V__NAXLE001", "SF", "AXLEENER", "N", -20.0, axle_n, axle_n),
                (d, sp, "V__HREFL001", "SF", "REFLEXI", "H", -60.0, reflexi_h, reflexi_h),
            ]
            if lond_a > 0:
                sbmu_rows.append(
                    (d, sp, "V__ALOND001", "SF", "LONDELEC", "A", -15.0, lond_a, lond_a)
                )
            con.executemany(
                """
                INSERT INTO sbmu_baseline_sp
                (settlement_date, sp, sec_bmu_id, run_type, sec_party_id, gsp_group, qm, qdei, qcv)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                sbmu_rows,
            )
            # Mirror in bmu_sp_compensation for reconciliation test
            for r in sbmu_rows:
                con.execute(
                    """
                    INSERT INTO bmu_sp_compensation
                    (settlement_date, sp, pri_bmu_id, sec_bmu_id, run_type,
                     pri_party_id, sec_party_id, gsp_group, qcv, ssc, comp_cashflow)
                    VALUES (?, ?, 'PRI_TEST', ?, 'SF', 'SUPPLIER1', ?, ?, ?, ?, ?)
                    """,
                    (r[0], r[1], r[2], r[4], r[5], r[8], ssc, r[8] * ssc),
                )

            # Regional GSP balancing summary:
            # On constraint days (Nov 24-25), Scotland (N) has SO bids (-240 MWh/SP)
            # while England (A, H) has SO offers (+offer_so/2 each).
            if is_constraint:
                gsp_rows = [
                    (d, sp, "A", offer_mwh * 0.5, 0.0, offer_so * 0.5, 0.0, offer_vwap, 0.0, offer_mwh * 0.5 * offer_vwap, 0.0, 5),
                    (d, sp, "H", offer_mwh * 0.5, 0.0, offer_so * 0.5, 0.0, offer_vwap, 0.0, offer_mwh * 0.5 * offer_vwap, 0.0, 5),
                    (d, sp, "N", 0.0, bid_mwh, 0.0, bid_so, 0.0, bid_vwap, 0.0, bid_mwh * bid_vwap, 5),
                ]
            else:
                gsp_rows = [
                    (d, sp, "A", offer_mwh * 0.5, bid_mwh * 0.5, offer_so * 0.5, bid_so * 0.5, offer_vwap, bid_vwap, offer_mwh * 0.5 * offer_vwap, bid_mwh * 0.5 * bid_vwap, 5),
                    (d, sp, "H", offer_mwh * 0.5, bid_mwh * 0.5, offer_so * 0.5, bid_so * 0.5, offer_vwap, bid_vwap, offer_mwh * 0.5 * offer_vwap, bid_mwh * 0.5 * bid_vwap, 5),
                ]
            con.executemany(
                """
                INSERT INTO gsp_balancing_summary
                (settlement_date, sp, gsp_group, offer_mwh, bid_mwh,
                 offer_so_mwh, bid_so_mwh, offer_vwap, bid_vwap,
                 offer_cost_gbp, bid_cost_gbp, action_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                gsp_rows,
            )

    # Seed direct VTP BOAs (vtp_boa_sp):
    # 1. LONDELEC V__ALOND001 at 2026-11-24 SP 35 -> overlaps with P415 unit & party!
    # 2. LONDELEC V__ALOND002 at 2026-11-24 SP 36 -> BM-only BESS offer (no unit overlap)
    # 3. ZENOBER1 V__HZENO001 at 2026-11-25 SP 10 -> Bid (turn-down/charging, SO-flagged)
    con.executemany(
        """
        INSERT INTO vtp_boa_sp
        (settlement_date, sp, bid_offer, sequence_number, bmu_id, sec_party_id,
         gsp_group, so_flag, original_price, final_price, volume)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            ("2026-11-24", 35, "offer", 1, "V__ALOND001", "LONDELEC", "A", 0, 180.0, 180.0, 10.0),
            ("2026-11-24", 36, "offer", 2, "V__ALOND002", "", "A", 1, 220.0, 220.0, 30.0),
            ("2026-11-25", 10, "bid", 1, "V__HZENO001", "ZENOBER1", "H", 1, -25.0, -25.0, -20.0),
        ],
    )
    con.commit()
    con.close()


def test_within_sp_correlation_separates_routine_from_response() -> None:
    """Verify helper separates routine time-of-day pattern from day-to-day response."""
    sps = [1, 2, 1, 2, 1, 2]
    # Pure time-of-day routine: x is identical across days at each SP, y varies by day + SP
    x_routine = [10.0, 50.0, 10.01, 49.99, 9.99, 50.01]
    y_stress = [100.0, 200.0, 150.0, 250.0, 50.0, 150.0]
    raw = pearson_r(x_routine, y_stress)
    ctrl = within_sp_pearson_r(sps, x_routine, y_stress)
    assert raw is not None and raw > 0.70
    assert ctrl["pooled_r"] is not None and abs(ctrl["pooled_r"]) < 0.25


def test_full_analysis_on_synthetic_db(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "synthetic.db"
    out_dir = tmp_path / "out_charts"
    report_path = tmp_path / "boa_vtp_analysis.md"
    _seed_synthetic_db(db_path)

    metrics = run_analysis(db_path=db_path, out_dir=out_dir, report_path=report_path)

    # 1. Summary & accounting checks
    s = metrics["summary"]
    assert s["days"] == 8
    assert s["sp_count"] == 8 * 48
    assert abs(s["vtp_qcv_mwh"] - s["market_qcvj_mwh"]) < 1e-3
    assert abs(s["vtp_comp_gbp"] - s["market_scvj_gbp"]) < 1e-2

    # 2. Part 1: Routine VTP (AXLEENER) vs Responsive VTP (REFLEXI)
    by_party = {p["party_id"]: p for p in metrics["part1_market_vs_vtp"]["per_vtp"]}
    axle_corr = by_party["AXLEENER"]["correlations"]["offer_mwh"]
    refl_corr = by_party["REFLEXI"]["correlations"]["offer_mwh"]

    # AXLEENER has strong raw correlation (evening schedule), near-zero same-half-hour correlation
    assert axle_corr["raw_r"] > 0.50
    assert abs(axle_corr["within_sp_r"]) < 0.15

    # REFLEXI genuinely responds to day-to-day offers -> strong same-half-hour correlation
    assert refl_corr["within_sp_r"] > 0.85

    # 3. Part 2: EMN vs Normal weekdays (weekends excluded: 2026-11-01 is Sunday) & Scotland constraint conflict
    p2 = metrics["part2_emn_and_regional"]
    assert len(p2["emn_dates_present"]) == 4
    assert len(p2["normal_dates_present"]) == 3
    assert "2026-11-01" not in p2["normal_dates_present"]
    assert p2["emn_summary"]["offer_mwh_per_day"] > p2["normal_summary"]["offer_mwh_per_day"]

    scot = p2["regional_alignment"]["scotland_summary"]
    # On Nov 24 & 25 (2 days * 48 SPs = 96 SPs), Scotland has SO bids AND AXLEENER has 5 MWh/SP in N
    # Exact conflict = 96 * 5 = 480 MWh, £48,000
    assert scot["conflict_sps_with_vtp_qcv"] == 96
    assert math.isclose(scot["conflict_vtp_qcv_mwh"], 480.0, abs_tol=1e-2)
    assert math.isclose(scot["conflict_vtp_comp_gbp"], 48000.0, abs_tol=1e-2)
    assert math.isclose(scot["constraint_emn_conflict_qcv_mwh"], 480.0, abs_tol=1e-2)

    # 4. Part 3: Direct VTP BOAs & P415 overlap
    d3 = metrics["part3_direct_vtp_boa"]
    assert d3["total_rows"] == 3
    assert d3["distinct_units"] == 3
    assert d3["distinct_parties"] == 2
    assert math.isclose(d3["offer_mwh"], 40.0, abs_tol=1e-2)
    # Offer VWAP = (10*180 + 30*220) / 40 = 8400 / 40 = £210.00/MWh
    assert math.isclose(d3["offer_vwap_gbp_mwh"], 210.0, abs_tol=1e-2)
    assert math.isclose(d3["offer_so_share_pct"], 75.0, abs_tol=1e-2)
    assert math.isclose(d3["bid_mwh"], -20.0, abs_tol=1e-2)
    assert math.isclose(d3["bid_vwap_gbp_mwh"], -25.0, abs_tol=1e-2)
    assert d3["overlap_units_in_p415"] == 1
    assert d3["same_sp_unit_overlap_rows"] == 1

    # 5. Outputs exist, valid JSON & XML, and pass plain-English jargon check
    json_path = out_dir / "verified_metrics.json"
    assert json_path.exists()
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["summary"]["days"] == 8

    expected_svgs = [
        "01_raw_vs_same_half_hour_correlations.svg",
        "02_emn_days_vs_normal_days.svg",
        "03_regional_gsp_alignment.svg",
        "04_direct_vtp_balancing_actions.svg",
    ]
    for fname in expected_svgs:
        svg_p = out_dir / fname
        assert svg_p.exists() and svg_p.stat().st_size > 1000
        svg_txt = svg_p.read_text(encoding="utf-8")
        root = ET.fromstring(svg_txt)
        assert root.tag.endswith("svg")
        low_svg = svg_txt.lower()
        for word in FORBIDDEN_JARGON:
            assert word not in low_svg, f"Forbidden jargon '{word}' found in {fname}"

    assert report_path.exists()
    md_text = report_path.read_text(encoding="utf-8")
    assert "## 1. Market-Wide Balancing Actions vs. VTP P415 Activity" in md_text
    assert "## 2. Tight-Margin Warning (EMN) Days & Regional Grid Alignment" in md_text
    assert "## 3. Direct VTP Balancing Mechanism Actions" in md_text
    assert "480.0 MWh" in md_text
    assert "£210.00" in md_text

    low_md = md_text.lower()
    for word in FORBIDDEN_JARGON:
        assert word not in low_md, f"Forbidden jargon '{word}' found in Markdown report"
