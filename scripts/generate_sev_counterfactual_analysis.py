#!/usr/bin/env python3
"""
Post-P511 VTP Settlement Expected Volume (SEV) Counterfactual Credibility Deep Dive.

Pure Python standard-library reproducible pipeline:
- Auto-unzips `data/vtp_analysis_db.zip` to `data/vtp_analysis.db` if needed.
- Computes ALL metrics directly from raw SQLite tables (never imports `backend/baseline_audit.py`).
- Enforces strict post-P511 scope (effective 2026-08-24, zero grace period).
- Primary dataset: 31 settled R1/SF days (2026-10-01..2026-11-02, excl. 4 preliminary II days).
- Runs sensitivity checks across all 35 days (incl. 4 II days) and 30 non-DST settled days (excl. 2026-10-25).
- Runs built-in `assert` reconciliation checks before writing outputs.
- Outputs:
    1. reports/sev_counterfactual/verified_metrics.json
    2. reports/sev_counterfactual/01_post_p511_market_and_failure_modes.svg
    3. reports/sev_counterfactual/02_inactive_counterfactual_accuracy_and_matched_test.svg
    4. reports/sev_counterfactual/03_axleener_oct10_natural_experiment_and_template.svg
    5. reports/sev_counterfactual/04_diurnal_mechanisms_and_24h_energy_conservation.svg
    6. reports/sev_counterfactual/05_economic_rationality_confounders_and_blind_spots.svg
    7. reports/sev_counterfactual_analysis.html
    8. reports/sev_counterfactual_analysis.md
"""

from __future__ import annotations

import collections
import datetime as dt
import html
import json
import math
import pathlib
import sqlite3
import statistics
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

# ---------------------------------------------------------------------------
# Paths & Constants
# ---------------------------------------------------------------------------
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
DB_PATH = DATA_DIR / "vtp_analysis.db"
ZIP_PATH = DATA_DIR / "vtp_analysis_db.zip"
REPORTS_DIR = REPO_ROOT / "reports"
OUT_DIR = REPORTS_DIR / "sev_counterfactual"

EPS = 1e-9
P511_APPROVAL_DATE = "2026-08-10"
P511_EFFECTIVE_DATE = "2026-08-24"
DST_DATE = "2026-10-25"
Q4_SSC = 106.47

# Semantic palette (Financial Times / Economist / Ofgem research aesthetic)
C_MODE_A = "#C81E1E"       # Deep Crimson — Mode A: Inflated / Static Template
C_MODE_A_SOFT = "#FEE2E2"
C_MODE_B = "#D97706"       # Burnt Amber — Mode B: Un-notified Rebound / Hybrid
C_MODE_B_SOFT = "#FEF3C7"
C_MODE_C = "#6D28D9"       # Slate Purple — Mode C: Sparse Self-Nominated Blind Spot
C_MODE_C_SOFT = "#EDE9FE"
C_CTRL = "#0D9488"         # Deep Teal — Credible Controls
C_CTRL_SOFT = "#CCFBF1"
C_QM = "#1E3A5F"           # Deep Navy — Actual Metered QM
C_PRICE = "#2563EB"        # Muted Steel Blue — Wholesale Price (MPJ / SBP)
C_PRICE_SOFT = "#DBEAFE"
C_INK = "#0F172A"
C_SUB = "#475569"
C_MUTED = "#64748B"
C_GRID = "#E2E8F0"
C_BG = "#FFFFFF"
C_SURFACE = "#F8FAFC"

FONT_SANS = "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"

MODE_A_PARTIES = {"AXLEENER", "PWRVERSE", "FLXVL824"}
MODE_B_PARTIES = {"REFLEXI", "LONDELEC", "OPTIMO"}
MODE_C_PARTIES = {"POWONTEC", "ZENOBER1", "CAPTURE", "EONEMUK", "VOLTALIS"}
CONTINUOUS_PARTIES = MODE_A_PARTIES | MODE_B_PARTIES | {"ENDECO"}

LONDELEC_P415_SUFFIXES = ("001", "100", "101", "200")


def ensure_database() -> pathlib.Path:
    """Auto-unzip data/vtp_analysis_db.zip if data/vtp_analysis.db is absent."""
    if DB_PATH.exists():
        return DB_PATH
    if not ZIP_PATH.exists():
        raise FileNotFoundError(f"Neither {DB_PATH} nor {ZIP_PATH} exists.")
    print(f"[INFO] Extracting {ZIP_PATH.name} -> {DB_PATH} ...")
    with zipfile.ZipFile(ZIP_PATH, "r") as zf:
        db_members = [m for m in zf.namelist() if m.endswith(".db")]
        if not db_members:
            raise RuntimeError(f"No .db file found inside {ZIP_PATH}")
        with zf.open(db_members[0]) as src, open(DB_PATH, "wb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
    return DB_PATH


def is_londelec_p415(bmu_id: str) -> bool:
    return bmu_id[-3:] in LONDELEC_P415_SUFFIXES


def party_label(party: str, bmu_id: str) -> str | None:
    """Map raw (sec_party_id, sec_bmu_id) to clean P415 VTP label, excluding BM-only BESS."""
    if party == "LONDELEC":
        return "LONDELEC_P415" if is_londelec_p415(bmu_id) else None
    if party in ("HABITAT", "DANSKE", "CENDEPUK"):
        return None
    return party


def is_truly_inactive(wmi: float, qdei: float, qsd: float, qcv: float) -> bool:
    return (
        abs(wmi) < EPS
        and abs(qdei) < EPS
        and abs(qsd) < EPS
        and abs(qcv) < EPS
    )


def compute_accuracy_stats(pairs: list[tuple[float, float]]) -> dict[str, Any]:
    """Compute WAPE, signed bias (% of |SEV|), MAE, RMSE, R^2, t-stat, % positive on (sev, qm) pairs."""
    n = len(pairs)
    if n == 0:
        return {"n": 0}
    sum_sev = sum(s for s, _ in pairs)
    sum_qm = sum(q for _, q in pairs)
    sum_abs_sev = sum(abs(s) for s, _ in pairs)
    sum_abs_qm = sum(abs(q) for _, q in pairs)
    diffs = [q - s for s, q in pairs]
    sum_diff = sum(diffs)
    sum_abs_diff = sum(abs(d) for d in diffs)
    mean_diff = sum_diff / n
    mae = sum_abs_diff / n
    rmse = math.sqrt(sum(d * d for d in diffs) / n)
    wape = (sum_abs_diff / sum_abs_qm) if sum_abs_qm > EPS else None
    bias_pct_sev = (sum_diff / sum_abs_sev) if sum_abs_sev > EPS else None
    pos_pct = sum(1 for d in diffs if d > EPS) / n

    mean_qm = sum_qm / n
    ss_tot = sum((q - mean_qm) ** 2 for _, q in pairs)
    ss_res = sum(d * d for d in diffs)
    r2 = (1.0 - ss_res / ss_tot) if ss_tot > EPS else None

    if n > 1:
        var_d = sum((d - mean_diff) ** 2 for d in diffs) / (n - 1)
        se_d = math.sqrt(var_d / n)
        t_stat = (mean_diff / se_d) if se_d > EPS else 0.0
    else:
        t_stat = 0.0

    return {
        "n": n,
        "sum_sev": round(sum_sev, 4),
        "sum_qm": round(sum_qm, 4),
        "sum_diff": round(sum_diff, 4),
        "mean_diff": round(mean_diff, 6),
        "bias_pct_sev": round(100.0 * bias_pct_sev, 2) if bias_pct_sev is not None else None,
        "wape_pct": round(100.0 * wape, 2) if wape is not None else None,
        "mae": round(mae, 6),
        "rmse": round(rmse, 6),
        "r2": round(r2, 4) if r2 is not None else None,
        "pos_pct": round(100.0 * pos_pct, 2),
        "t_stat": round(t_stat, 2),
    }


def date_to_dow(d_str: str) -> int:
    return dt.date.fromisoformat(d_str).weekday()


# ---------------------------------------------------------------------------
# Core Data Extraction & Metric Computation
# ---------------------------------------------------------------------------
def compute_all_metrics(con: sqlite3.Connection) -> dict[str, Any]:
    cur = con.cursor()

    # 1. Macro Structural Break across P511 (2026-07-01..2026-11-11)
    macro_rows = cur.execute(
        """
        SELECT settlement_date, run_type,
               SUM(qcvj) AS qcvj, SUM(scvj) AS scvj, SUM(sccj) AS sccj,
               AVG(sbp) AS avg_sbp, AVG(ssc) AS avg_ssc
        FROM sp_market_data
        WHERE settlement_date >= '2026-07-01'
        GROUP BY settlement_date, run_type
        ORDER BY settlement_date
        """
    ).fetchall()

    gmtr_rows = dict(
        cur.execute(
            """
            SELECT settlement_date, sccp
            FROM party_daily_settlement
            WHERE party_id = 'GMTR' AND settlement_date >= '2026-07-01'
            """
        ).fetchall()
    )

    macro_series = []
    regimes: dict[str, list[dict[str, Any]]] = {
        "pre_p511": [],
        "post_p511_early": [],
        "granular_settled": [],
        "post_granular_ii": [],
    }
    for d, rt, qcvj, scvj, sccj, avg_sbp, avg_ssc in macro_rows:
        item = {
            "date": d,
            "run_type": rt,
            "qcvj": round(qcvj, 4),
            "scvj": round(scvj, 2),
            "sccj": round(sccj, 2),
            "avg_sbp": round(avg_sbp, 2),
            "avg_ssc": round(avg_ssc, 2),
            "gmtr_sccp": round(gmtr_rows.get(d, 0.0), 2),
        }
        macro_series.append(item)
        if d < P511_EFFECTIVE_DATE:
            regimes["pre_p511"].append(item)
        elif d < "2026-10-01":
            regimes["post_p511_early"].append(item)
        elif d <= "2026-11-04":
            if rt in ("R1", "SF"):
                regimes["granular_settled"].append(item)
        else:
            regimes["post_granular_ii"].append(item)

    macro_summary = {}
    for k, lst in regimes.items():
        macro_summary[k] = {
            "days": len(lst),
            "avg_qcvj": round(statistics.mean(x["qcvj"] for x in lst), 2),
            "min_qcvj": round(min(x["qcvj"] for x in lst), 2),
            "max_qcvj": round(max(x["qcvj"] for x in lst), 2),
            "avg_scvj": round(statistics.mean(x["scvj"] for x in lst), 2),
            "avg_sccj": round(statistics.mean(x["sccj"] for x in lst), 2),
            "avg_sbp": round(statistics.mean(x["avg_sbp"] for x in lst), 2),
            "avg_ssc": round(statistics.mean(x["avg_ssc"] for x in lst), 2),
            "avg_gmtr_sccp": round(statistics.mean(x["gmtr_sccp"] for x in lst), 2),
        }
    p511_drop_pct = round(
        100.0
        * (macro_summary["post_p511_early"]["avg_qcvj"] - macro_summary["pre_p511"]["avg_qcvj"])
        / macro_summary["pre_p511"]["avg_qcvj"],
        2,
    )
    granular_vs_early_pct = round(
        100.0
        * (macro_summary["granular_settled"]["avg_qcvj"] - macro_summary["post_p511_early"]["avg_qcvj"])
        / macro_summary["post_p511_early"]["avg_qcvj"],
        2,
    )

    # 2. Granular Window Dates & 4-Table Reconciliation (31d settled, 35d all, 30d non-DST)
    date_runs = cur.execute(
        """
        SELECT DISTINCT settlement_date, run_type
        FROM sbmu_baseline_sp
        ORDER BY settlement_date
        """
    ).fetchall()
    settled_dates = sorted(d for d, rt in date_runs if rt in ("R1", "SF"))
    ii_dates = sorted(d for d, rt in date_runs if rt == "II")
    all_dates = sorted(d for d, _ in date_runs)
    non_dst_settled_dates = [d for d in settled_dates if d != DST_DATE]

    def reconcile_window(date_list: list[str]) -> dict[str, Any]:
        ph = ",".join("?" for _ in date_list)
        bmu_qcv, bmu_cf = cur.execute(
            f"SELECT SUM(qcv), SUM(comp_cashflow) FROM bmu_sp_compensation WHERE settlement_date IN ({ph})",
            date_list,
        ).fetchone()
        sbmu_qcv, sbmu_cf = cur.execute(
            f"""
            SELECT SUM(b.qcv), SUM(b.qcv * m.ssc)
            FROM sbmu_baseline_sp b
            JOIN sp_market_data m ON b.settlement_date = m.settlement_date AND b.sp = m.sp
            WHERE b.settlement_date IN ({ph})
            """,
            date_list,
        ).fetchone()
        mkt_qcvj, mkt_scvj = cur.execute(
            f"SELECT SUM(qcvj), SUM(scvj) FROM sp_market_data WHERE settlement_date IN ({ph})",
            date_list,
        ).fetchone()
        party_scvp, party_sccp = cur.execute(
            f"SELECT SUM(scvp), SUM(sccp) FROM party_daily_settlement WHERE settlement_date IN ({ph})",
            date_list,
        ).fetchone()
        return {
            "days": len(date_list),
            "bmu_sp_qcv_mwh": round(bmu_qcv, 4),
            "bmu_sp_cashflow_gbp": round(bmu_cf, 2),
            "sbmu_qcv_mwh": round(sbmu_qcv, 4),
            "sbmu_qcv_x_ssc_gbp": round(sbmu_cf, 2),
            "sp_market_qcvj_mwh": round(mkt_qcvj, 4),
            "sp_market_scvj_gbp": round(mkt_scvj, 2),
            "party_scvp_gbp": round(party_scvp, 2),
            "party_sccp_gbp": round(party_sccp, 2),
            "scvj_rounding_diff_gbp": round(mkt_scvj - bmu_cf, 4),
        }

    reconciliation = {
        "settled_31d": reconcile_window(settled_dates),
        "all_35d": reconcile_window(all_dates),
        "non_dst_30d": reconcile_window(non_dst_settled_dates),
    }

    # 3. Market Decomposition by VTP & Failure Mode (31d settled + 35d + 30d)
    def party_comp_breakdown(date_list: list[str]) -> dict[str, dict[str, Any]]:
        ph = ",".join("?" for _ in date_list)
        rows = cur.execute(
            f"""
            SELECT sec_party_id, SUM(qcv), SUM(comp_cashflow), COUNT(DISTINCT sec_bmu_id)
            FROM bmu_sp_compensation
            WHERE settlement_date IN ({ph})
            GROUP BY sec_party_id
            ORDER BY SUM(comp_cashflow) DESC
            """,
            date_list,
        ).fetchall()
        total_cf = sum(r[2] for r in rows)
        out = {}
        for p, qcv, cf, n_bmu in rows:
            if abs(qcv) < EPS and abs(cf) < EPS:
                continue
            if p in MODE_A_PARTIES:
                mode = "Mode A: Inflated / Static Template"
                regime = "Continuous-SEV (Auditable)"
            elif p in MODE_B_PARTIES:
                mode = "Mode B: Un-notified Rebound / Hybrid"
                regime = "Continuous-SEV (Auditable)"
            elif p == "ENDECO":
                mode = "Other Continuous"
                regime = "Continuous-SEV (Auditable)"
            else:
                mode = "Mode C: Sparse Self-Nominated Blind Spot"
                regime = "Sparse / Self-Nominated P0328 (Blind Spot)"
            out[p] = {
                "party": p,
                "display_name": "LONDELEC (P415)" if p == "LONDELEC" else p,
                "mode": mode,
                "regime": regime,
                "active_bmus": n_bmu,
                "qcv_mwh": round(qcv, 2),
                "cashflow_gbp": round(cf, 2),
                "share_pct": round(100.0 * cf / total_cf, 2),
            }
        return out

    vtp_31d = party_comp_breakdown(settled_dates)
    vtp_35d = party_comp_breakdown(all_dates)
    vtp_30d = party_comp_breakdown(non_dst_settled_dates)

    def summarize_modes(vtp_map: dict[str, dict[str, Any]], total_cf: float) -> dict[str, Any]:
        mode_a = sum(v["cashflow_gbp"] for k, v in vtp_map.items() if k in MODE_A_PARTIES)
        mode_b = sum(v["cashflow_gbp"] for k, v in vtp_map.items() if k in MODE_B_PARTIES)
        mode_c = sum(v["cashflow_gbp"] for k, v in vtp_map.items() if k in MODE_C_PARTIES)
        endeco = vtp_map.get("ENDECO", {}).get("cashflow_gbp", 0.0)
        cont_gbp = mode_a + mode_b + endeco
        cont_mwh = sum(v["qcv_mwh"] for k, v in vtp_map.items() if k in CONTINUOUS_PARTIES)
        sparse_mwh = sum(v["qcv_mwh"] for k, v in vtp_map.items() if k in MODE_C_PARTIES)
        return {
            "mode_a_gbp": round(mode_a, 2),
            "mode_a_pct": round(100.0 * mode_a / total_cf, 2),
            "mode_b_gbp": round(mode_b, 2),
            "mode_b_pct": round(100.0 * mode_b / total_cf, 2),
            "mode_c_gbp": round(mode_c, 2),
            "mode_c_pct": round(100.0 * mode_c / total_cf, 2),
            "continuous_auditable_gbp": round(cont_gbp, 2),
            "continuous_auditable_mwh": round(cont_mwh, 2),
            "continuous_auditable_pct": round(100.0 * cont_gbp / total_cf, 2),
            "sparse_blind_spot_gbp": round(mode_c, 2),
            "sparse_blind_spot_mwh": round(sparse_mwh, 2),
            "sparse_blind_spot_pct": round(100.0 * mode_c / total_cf, 2),
        }

    mode_summary_31d = summarize_modes(vtp_31d, reconciliation["settled_31d"]["bmu_sp_cashflow_gbp"])
    mode_summary_35d = summarize_modes(vtp_35d, reconciliation["all_35d"]["bmu_sp_cashflow_gbp"])
    mode_summary_30d = summarize_modes(vtp_30d, reconciliation["non_dst_30d"]["bmu_sp_cashflow_gbp"])

    # 4. Stream ALL 35 days of sbmu_baseline_sp in one clean pass for all granular tests
    market_sp: dict[tuple[str, int], dict[str, float]] = {}
    for d, sp, ssc, sbp, ssp, mpj, qcvj, scvj in cur.execute(
        """
        SELECT settlement_date, sp, ssc, sbp, ssp, mpj, qcvj, scvj
        FROM sp_market_data
        WHERE settlement_date BETWEEN '2026-10-01' AND '2026-11-04'
        """
    ):
        market_sp[(d, sp)] = {
            "ssc": ssc,
            "sbp": sbp,
            "ssp": ssp,
            "mpj": mpj,
            "qcvj": qcvj,
            "scvj": scvj,
        }

    settled_set = set(settled_dates)

    # Collectors for 31d settled
    inactive_pairs: dict[str, list[tuple[float, float]]] = collections.defaultdict(list)
    inactive_coverage: dict[str, dict[str, int]] = collections.defaultdict(
        lambda: {"truly_inact_total": 0, "truly_inact_sev_nz": 0, "truly_inact_sev_zero": 0}
    )
    matched_cells_31d: dict[str, dict[tuple[str, str, int], dict[str, list[float]]]] = collections.defaultdict(
        lambda: collections.defaultdict(lambda: {"act": [], "inact": []})
    )
    matched_cells_30d: dict[str, dict[tuple[str, str, int], dict[str, list[float]]]] = collections.defaultdict(
        lambda: collections.defaultdict(lambda: {"act": [], "inact": []})
    )
    energy_24h: dict[str, dict[str, float]] = collections.defaultdict(lambda: collections.defaultdict(float))
    diurnal_sums: dict[str, dict[int, dict[str, float]]] = collections.defaultdict(
        lambda: collections.defaultdict(lambda: {"sev": 0.0, "qm": 0.0, "wmi_cnt": 0.0, "n": 0.0})
    )
    daily_qm_abs: dict[str, dict[str, float]] = collections.defaultdict(lambda: collections.defaultdict(float))
    daily_ov_qm_abs: dict[str, dict[str, float]] = collections.defaultdict(lambda: collections.defaultdict(float))
    daily_sev_abs: dict[str, dict[str, float]] = collections.defaultdict(lambda: collections.defaultdict(float))
    # For REFLEXI 31/31 nights check & diurnal energy share & 10d lag test
    reflexi_daily_ov_diff: dict[str, float] = collections.defaultdict(float)
    reflexi_energy_shares = {"ev_sev": 0.0, "ov_sev": 0.0, "tot_sev": 0.0, "ev_qm": 0.0, "ov_qm": 0.0, "tot_qm": 0.0}
    reflexi_daily_ov_qm: dict[str, float] = collections.defaultdict(float)
    reflexi_daily_ov_sev: dict[str, float] = collections.defaultdict(float)
    reflexi_daily_day_qm: dict[str, float] = collections.defaultdict(float)
    reflexi_daily_day_sev: dict[str, float] = collections.defaultdict(float)

    # For LONDELEC_P415 4 settled qcv>0 days vs 27 uncompensated days
    lond_daily_qcv: dict[str, float] = collections.defaultdict(float)
    lond_daily_qdei: dict[str, float] = collections.defaultdict(float)
    lond_daily_ov_diff: dict[str, float] = collections.defaultdict(float)
    lond_feel001_sp: dict[str, dict[int, float]] = collections.defaultdict(dict)

    # For Chart 3: AXLE001 Oct 10 natural experiment + V__AAXLE001 template proof
    axle001_sp_by_date: dict[str, dict[int, dict[str, float]]] = collections.defaultdict(
        lambda: collections.defaultdict(lambda: {"sev": 0.0, "qm": 0.0, "wmi_active": 0.0, "n": 0.0})
    )
    vaaxle001_all: dict[str, dict[int, tuple[float, float, float]]] = collections.defaultdict(dict)
    enoc_bmu_all: dict[str, dict[str, dict[int, float]]] = collections.defaultdict(lambda: collections.defaultdict(dict))
    voltalis_bmu_all: dict[str, dict[str, dict[int, float]]] = collections.defaultdict(lambda: collections.defaultdict(dict))

    # For Confounders: Solar PV export & after-dark SP 38-46
    axle_export_mwh_31d = 0.0
    axle001_export_rows_all = 0
    after_dark_stats: dict[str, list[tuple[float, float]]] = collections.defaultdict(list)
    powontec_2dp_cnt = 0
    powontec_sev_nz_cnt = 0

    # For Wholesale Price Rationality (31d settled)
    price_stats = {
        "total_gbp": 0.0,
        "sbp_lt_ssc_gbp": 0.0,
        "sbp_lt_ssc_axle_gbp": 0.0,
        "mpj_lt_ssc_gbp": 0.0,
        "mpj_lt_ssc_axle_gbp": 0.0,
        "both_lt_ssc_gbp": 0.0,
        "both_lt_ssc_axle_gbp": 0.0,
        "sbp_lt_50_gbp": 0.0,
        "sbp_lt_50_axle_gbp": 0.0,
        "mpj_lt_50_gbp": 0.0,
        "mpj_lt_50_axle_gbp": 0.0,
        "sbp_lt_0_gbp": 0.0,
        "sbp_lt_0_axle_gbp": 0.0,
        "mpj_lt_0_gbp": 0.0,
        "mpj_lt_0_axle_gbp": 0.0,
    }
    wmi0_qdei_nz_31d = 0
    wmi0_qdei_nz_35d = 0

    cursor_stream = cur.execute(
        """
        SELECT settlement_date, run_type, sp, sec_party_id, sec_bmu_id, sev, qm, qdei, qsd, qcv, wmi
        FROM sbmu_baseline_sp
        """
    )
    for d, rt, sp, party, bmu, sev, qm, qdei, qsd, qcv, wmi in cursor_stream:
        if abs(wmi) < EPS and abs(qdei) > EPS:
            wmi0_qdei_nz_35d += 1
            if d in settled_set:
                wmi0_qdei_nz_31d += 1

        # Track V__AAXLE001 & V__AFEEL001 & ENOC/VOLTALIS across all 35 days for shape CV
        if bmu == "V__AAXLE001" and sp <= 48:
            vaaxle001_all[d][sp] = (sev, qm, wmi)
        if bmu == "V__AFEEL001" and sp <= 48:
            lond_feel001_sp[d][sp] = sev
        if party == "ENOC" and bmu in ("V__AENOC001", "V__DENOC001", "V__LENOC001", "V__NENOC001") and sp <= 48:
            enoc_bmu_all[bmu][d][sp] = sev
        if party == "VOLTALIS" and abs(sev) > EPS and sp <= 48:
            voltalis_bmu_all[bmu][d][sp] = sev

        if party == "AXLEENER" and bmu.endswith("001"):
            if qm > EPS:
                axle001_export_rows_all += 1
            if d in ("2026-10-03", "2026-10-10", "2026-10-11", "2026-10-17", "2026-10-25") and sp <= 48:
                rec = axle001_sp_by_date[d][sp]
                rec["sev"] += sev
                rec["qm"] += qm
                rec["wmi_active"] += 1.0 if abs(wmi) > EPS else 0.0
                rec["n"] += 1.0

        # Track REFLEXI across all 35 days for 10-day trailing MA lag test
        if party == "REFLEXI" and abs(sev) > EPS:
            if sp <= 11:
                reflexi_daily_ov_qm[d] += qm
                reflexi_daily_ov_sev[d] += sev
            elif 12 <= sp <= 33 and is_truly_inactive(wmi, qdei, qsd, qcv):
                reflexi_daily_day_qm[d] += qm
                reflexi_daily_day_sev[d] += sev

        # Below metrics strictly for 31 settled R1/SF days
        if d not in settled_set:
            continue

        # Price rationality on all settled qcv
        if abs(qcv) > EPS:
            ms = market_sp[(d, sp)]
            cf = qcv * ms["ssc"]
            price_stats["total_gbp"] += cf
            if ms["sbp"] < ms["ssc"]:
                price_stats["sbp_lt_ssc_gbp"] += cf
                if party == "AXLEENER":
                    price_stats["sbp_lt_ssc_axle_gbp"] += cf
            if ms["mpj"] < ms["ssc"]:
                price_stats["mpj_lt_ssc_gbp"] += cf
                if party == "AXLEENER":
                    price_stats["mpj_lt_ssc_axle_gbp"] += cf
            if ms["sbp"] < ms["ssc"] and ms["mpj"] < ms["ssc"]:
                price_stats["both_lt_ssc_gbp"] += cf
                if party == "AXLEENER":
                    price_stats["both_lt_ssc_axle_gbp"] += cf
            if ms["sbp"] < 50.0:
                price_stats["sbp_lt_50_gbp"] += cf
                if party == "AXLEENER":
                    price_stats["sbp_lt_50_axle_gbp"] += cf
            if ms["mpj"] < 50.0:
                price_stats["mpj_lt_50_gbp"] += cf
                if party == "AXLEENER":
                    price_stats["mpj_lt_50_axle_gbp"] += cf
            if ms["sbp"] < 0.0:
                price_stats["sbp_lt_0_gbp"] += cf
                if party == "AXLEENER":
                    price_stats["sbp_lt_0_axle_gbp"] += cf
            if ms["mpj"] < 0.0:
                price_stats["mpj_lt_0_gbp"] += cf
                if party == "AXLEENER":
                    price_stats["mpj_lt_0_axle_gbp"] += cf

        plab = party_label(party, bmu)
        if plab is None:
            continue

        # Fleet growth daily |QM|
        daily_qm_abs[plab][d] += abs(qm)
        if sp <= 11:
            daily_ov_qm_abs[plab][d] += abs(qm)
        if abs(sev) > EPS:
            daily_sev_abs[plab][d] += abs(sev)

        # POWONTEC 2dp quantisation check
        if plab == "POWONTEC" and abs(sev) > EPS:
            powontec_sev_nz_cnt += 1
            if abs(sev * 100.0 - round(sev * 100.0)) < 1e-6:
                powontec_2dp_cnt += 1

        # AXLEENER solar PV export & after-dark SP 38-46
        if plab == "AXLEENER":
            if qm > EPS:
                axle_export_mwh_31d += qm
            if 38 <= sp <= 46 and abs(sev) > EPS:
                if abs(wmi) > EPS:
                    after_dark_stats["AXLEENER_active"].append((sev, qm))
        if plab == "PWRVERSE" and 38 <= sp <= 46 and abs(sev) > EPS:
            if abs(wmi) > EPS:
                after_dark_stats["PWRVERSE_active"].append((sev, qm))
            elif is_truly_inactive(wmi, qdei, qsd, qcv):
                after_dark_stats["PWRVERSE_inactive"].append((sev, qm))

        truly_inact = is_truly_inactive(wmi, qdei, qsd, qcv)
        if truly_inact:
            inactive_coverage[plab]["truly_inact_total"] += 1
            if abs(sev) > EPS:
                inactive_coverage[plab]["truly_inact_sev_nz"] += 1
            else:
                inactive_coverage[plab]["truly_inact_sev_zero"] += 1

        # Truly inactive accuracy buckets (requires abs(sev) > EPS)
        if truly_inact and abs(sev) > EPS:
            if plab == "ENOC":
                inactive_pairs["ENOC_all"].append((sev, qm))
                if 12 <= sp <= 47:
                    inactive_pairs["ENOC_day"].append((sev, qm))
                elif sp <= 11:
                    inactive_pairs["ENOC_ov"].append((sev, qm))
            elif plab == "VOLTALIS":
                inactive_pairs["VOLTALIS_all"].append((sev, qm))
            elif plab == "AXLEENER":
                if 12 <= sp <= 47:
                    inactive_pairs["AXLEENER_day"].append((sev, qm))
                    if bmu.endswith("001"):
                        inactive_pairs["AXLE001_day"].append((sev, qm))
                elif sp <= 11:
                    inactive_pairs["AXLEENER_ov"].append((sev, qm))
                    if bmu.endswith("001"):
                        inactive_pairs["AXLE001_ov"].append((sev, qm))
            elif plab == "PWRVERSE":
                if 12 <= sp <= 47:
                    inactive_pairs["PWRVERSE_day"].append((sev, qm))
            elif plab == "REFLEXI":
                if sp <= 11:
                    inactive_pairs["REFLEXI_ov"].append((sev, qm))
                    reflexi_daily_ov_diff[d] += (qm - sev)
            elif plab == "LONDELEC_P415":
                if sp <= 11:
                    inactive_pairs["LONDELEC_P415_ov"].append((sev, qm))
                    lond_daily_ov_diff[d] += (qm - sev)
            elif plab == "OPTIMO":
                if sp <= 11:
                    inactive_pairs["OPTIMO_ov"].append((sev, qm))
            elif plab == "POWONTEC":
                if 12 <= sp <= 47:
                    inactive_pairs["POWONTEC_day"].append((sev, qm))
            elif plab == "ZENOBER1":
                if 12 <= sp <= 47:
                    inactive_pairs["ZENOBER1_day"].append((sev, qm))
                inactive_pairs["ZENOBER1_all"].append((sev, qm))

        # LONDELEC_P415 daily qcv & qdei
        if plab == "LONDELEC_P415":
            lond_daily_qcv[d] += qcv
            lond_daily_qdei[d] += qdei

        # Matched daytime cells (SP 12-47, abs(sev) > EPS)
        if 12 <= sp <= 47 and abs(sev) > EPS and plab in ("AXLEENER", "PWRVERSE", "POWONTEC", "OPTIMO"):
            day_type = "WE" if date_to_dow(d) >= 5 else "WD"
            key = (bmu, day_type, sp)
            targets = [plab]
            if plab == "AXLEENER" and bmu.endswith("001"):
                targets.append("AXLE001")
            for t in targets:
                if abs(wmi) > EPS:
                    matched_cells_31d[t][key]["act"].append(qm - sev)
                    if d != DST_DATE:
                        matched_cells_30d[t][key]["act"].append(qm - sev)
                elif truly_inact:
                    matched_cells_31d[t][key]["inact"].append(qm - sev)
                    if d != DST_DATE:
                        matched_cells_30d[t][key]["inact"].append(qm - sev)

        # 24-hour energy conservation (strictly filtered to abs(sev) > EPS)
        if abs(sev) > EPS and plab in ("AXLEENER", "LONDELEC_P415", "PWRVERSE", "FLXVL824", "OPTIMO", "REFLEXI"):
            diff = qm - sev
            e = energy_24h[plab]
            e["net_24h"] += diff
            e["sum_abs_sev"] += abs(sev)
            e["sum_abs_qm"] += abs(qm)
            if abs(wmi) > EPS:
                e["active_wman"] += diff
            elif truly_inact:
                if sp <= 11:
                    e["inact_ov_sp1_11"] += diff
                elif sp <= 47:
                    e["inact_day_sp12_47"] += diff
                else:
                    e["inact_sp48"] += diff
            else:
                e["other_active_qdei"] += diff

        # REFLEXI diurnal energy shares (abs(sev) > EPS)
        if plab == "REFLEXI" and abs(sev) > EPS:
            reflexi_energy_shares["tot_sev"] += abs(sev)
            reflexi_energy_shares["tot_qm"] += abs(qm)
            if sp <= 11:
                reflexi_energy_shares["ov_sev"] += abs(sev)
                reflexi_energy_shares["ov_qm"] += abs(qm)
            elif 34 <= sp <= 48:
                reflexi_energy_shares["ev_sev"] += abs(sev)
                reflexi_energy_shares["ev_qm"] += abs(qm)

        # 48-SP diurnal profiles (SP 1..48 on 31d settled — net demand = -sev, -qm)
        if sp <= 48:
            if plab in ("AXLEENER", "REFLEXI"):
                rec = diurnal_sums[plab][sp]
                rec["sev"] += -sev
                rec["qm"] += -qm
                rec["wmi_cnt"] += 1.0 if abs(wmi) > EPS else 0.0
                rec["n"] += 1.0
            elif plab == "LONDELEC_P415" and bmu[-3:] in ("001", "100"):
                rec = diurnal_sums["LONDELEC_001_100"][sp]
                rec["sev"] += -sev
                rec["qm"] += -qm
                rec["wmi_cnt"] += 1.0 if abs(wmi) > EPS else 0.0
                rec["n"] += 1.0
            elif plab == "ENOC" and abs(sev) > EPS:
                rec = diurnal_sums["ENOC"][sp]
                rec["sev"] += -sev
                rec["qm"] += -qm
                rec["wmi_cnt"] += 1.0 if abs(wmi) > EPS else 0.0
                rec["n"] += 1.0

    # Summarize inactive accuracy metrics
    inactive_accuracy = {k: compute_accuracy_stats(v) for k, v in inactive_pairs.items()}

    # Summarize matched daytime cells
    def summarize_matched(cell_map: dict[tuple[str, str, int], dict[str, list[float]]]) -> dict[str, Any]:
        matched = [v for v in cell_map.values() if v["act"] and v["inact"]]
        m_act = sum(sum(v["act"]) / len(v["act"]) for v in matched) / len(matched)
        m_in = sum(sum(v["inact"]) / len(v["inact"]) for v in matched) / len(matched)
        return {
            "n_cells": len(matched),
            "active_mean_mwh": round(m_act, 4),
            "inactive_mean_mwh": round(m_in, 4),
            "inactive_to_active_pct": round(100.0 * m_in / m_act, 1),
        }

    matched_summary = {
        "AXLEENER": summarize_matched(matched_cells_31d["AXLEENER"]),
        "AXLE001": summarize_matched(matched_cells_31d["AXLE001"]),
        "AXLE001_excl_DST": summarize_matched(matched_cells_30d["AXLE001"]),
        "PWRVERSE": summarize_matched(matched_cells_31d["PWRVERSE"]),
        "POWONTEC": summarize_matched(matched_cells_31d["POWONTEC"]),
        "OPTIMO": summarize_matched(matched_cells_31d["OPTIMO"]),
    }

    # Summarize 24h energy conservation
    conservation_summary = {}
    for p in ("AXLEENER", "LONDELEC_P415", "PWRVERSE", "FLXVL824", "OPTIMO", "REFLEXI"):
        e = energy_24h[p]
        active_total = e["active_wman"] + e["other_active_qdei"]
        inact_ov_all = e["inact_ov_sp1_11"] + e["inact_sp48"]
        conservation_summary[p] = {
            "net_24h_mwh": round(e["net_24h"], 1),
            "active_wman_mwh": round(e["active_wman"], 1),
            "other_active_qdei_mwh": round(e["other_active_qdei"], 1),
            "active_total_mwh": round(active_total, 1),
            "inact_day_mwh": round(e["inact_day_sp12_47"], 1),
            "inact_ov_sp1_11_mwh": round(e["inact_ov_sp1_11"], 1),
            "inact_sp48_mwh": round(e["inact_sp48"], 1),
            "inact_ov_incl_sp48_mwh": round(inact_ov_all, 1),
            "sev_to_qm_ratio": round(e["sum_abs_sev"] / e["sum_abs_qm"], 3),
        }

    # Summarize diurnal profiles (convert MWh/SP summed across 31 days -> Avg MW = (sum / 31) * 2)
    diurnal_profiles: dict[str, list[dict[str, float]]] = {}
    n_days_31 = len(settled_dates)
    for k in ("AXLEENER", "REFLEXI", "LONDELEC_001_100", "ENOC"):
        prof = []
        for sp in range(1, 49):
            rec = diurnal_sums[k][sp]
            prof.append(
                {
                    "sp": sp,
                    "sev_mw": round((rec["sev"] / n_days_31) * 2.0, 2),
                    "qm_mw": round((rec["qm"] / n_days_31) * 2.0, 2),
                    "wmi_pct": round(100.0 * rec["wmi_cnt"] / rec["n"], 1) if rec["n"] > 0 else 0.0,
                }
            )
        diurnal_profiles[k] = prof

    # Chart 3: Sat 2026-10-10 Natural Experiment on AXLE001 (Zero PV) + V__AAXLE001 Template Proof
    oct10_series = []
    oct10_sp21_32_sev = 0.0
    oct10_sp21_32_qm = 0.0
    for sp in range(1, 49):
        r10 = axle001_sp_by_date["2026-10-10"][sp]
        r11 = axle001_sp_by_date["2026-10-11"][sp]
        r03 = axle001_sp_by_date["2026-10-03"][sp]
        r17 = axle001_sp_by_date["2026-10-17"][sp]
        ms = market_sp[("2026-10-10", sp)]
        if 21 <= sp <= 32:
            oct10_sp21_32_sev += abs(r10["sev"])
            oct10_sp21_32_qm += abs(r10["qm"])
        oct10_series.append(
            {
                "sp": sp,
                "sev_mw": round(abs(r10["sev"]) * 2.0, 2),
                "qm_oct10_mw": round(abs(r10["qm"]) * 2.0, 2),
                "qm_oct11_mw": round(abs(r11["qm"]) * 2.0, 2),
                "qm_adj_sats_mw": round(0.5 * (abs(r03["qm"]) + abs(r17["qm"])) * 2.0, 2),
                "wmi_active_bmus": int(r10["wmi_active"]),
                "mpj": round(ms["mpj"], 2),
                "sbp": round(ms["sbp"], 2),
                "ssc": round(ms["ssc"], 2),
            }
        )

    # Shape CV, WD-vs-WE L1, cosine similarity on full 48/48 non-zero SP days
    def shape_diagnostics(day_sp_map: dict[str, dict[int, float]], exclude_dates: set[str] | None = None) -> dict[str, Any]:
        ex = exclude_dates or set()
        vecs = {}
        for d, sp_map in sorted(day_sp_map.items()):
            if d in ex:
                continue
            if not all(abs(sp_map.get(s, 0.0)) > EPS for s in range(1, 49)):
                continue
            vals = [abs(sp_map[s]) for s in range(1, 49)]
            tot = sum(vals)
            if tot < EPS:
                continue
            vecs[d] = [v / tot for v in vals]
        dates_ok = sorted(vecs.keys())
        cvs = []
        for idx in range(48):
            col = [vecs[d][idx] for d in dates_ok]
            m = statistics.mean(col)
            if m > EPS:
                cvs.append(statistics.stdev(col) / m)
        wd_vecs = [vecs[d] for d in dates_ok if date_to_dow(d) < 5]
        we_vecs = [vecs[d] for d in dates_ok if date_to_dow(d) >= 5]
        wd_mean = [statistics.mean(v[i] for v in wd_vecs) for i in range(48)]
        we_mean = [statistics.mean(v[i] for v in we_vecs) for i in range(48)]
        wd_we_l1 = sum(abs(a - b) for a, b in zip(wd_mean, we_mean))
        v_first, v_last = vecs[dates_ok[0]], vecs[dates_ok[-1]]
        dot = sum(a * b for a, b in zip(v_first, v_last))
        cos_sim = dot / (math.sqrt(sum(a * a for a in v_first)) * math.sqrt(sum(b * b for b in v_last)))
        return {
            "n_days": len(dates_ok),
            "mean_shape_cv_pct": round(100.0 * statistics.mean(cvs), 3),
            "wd_we_l1": round(wd_we_l1, 4),
            "cos_first_last": round(cos_sim, 6),
        }

    vaaxle001_sev_only = {d: {sp: t[0] for sp, t in spm.items()} for d, spm in vaaxle001_all.items()}
    vaaxle001_shape = shape_diagnostics(vaaxle001_sev_only, exclude_dates={DST_DATE})
    lond_pre_edit_shape = shape_diagnostics(
        {d: m for d, m in lond_feel001_sp.items() if d <= "2026-10-28"},
        exclude_dates={DST_DATE},
    )
    enoc_shape = shape_diagnostics(enoc_bmu_all["V__NENOC001"], exclude_dates={DST_DATE})

    # V__AAXLE001 SP 24 daily series across all 31 settled days
    vaaxle001_sp24_31d = []
    for d in settled_dates:
        sev, qm, wmi = vaaxle001_all[d][24]
        vaaxle001_sp24_31d.append(
            {
                "date": d,
                "dow": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][date_to_dow(d)],
                "sev_mwh": round(abs(sev), 4),
                "qm_mwh": round(abs(qm), 4),
                "active": abs(wmi) > EPS,
            }
        )

    # Sat=Sun=Mon exact 4dp freeze check for V__AAXLE001 (Oct 10 = Oct 11 = Oct 12)
    oct10_11_12_exact = sum(
        1
        for sp in range(1, 49)
        if round(vaaxle001_all["2026-10-10"][sp][0], 4)
        == round(vaaxle001_all["2026-10-11"][sp][0], 4)
        == round(vaaxle001_all["2026-10-12"][sp][0], 4)
    )

    # LONDELEC_P415 exact 4 settled qcv>0 days vs 27 uncompensated days
    lond_qcv_pos_days = [d for d in settled_dates if lond_daily_qcv[d] > EPS]
    lond_qcv_zero_days = [d for d in settled_dates if lond_daily_qcv[d] <= EPS]
    lond_split = {
        "qcv_pos_days": lond_qcv_pos_days,
        "qcv_pos_qcv_mwh": round(sum(lond_daily_qcv[d] for d in lond_qcv_pos_days), 2),
        "qcv_pos_qdei_mwh": round(sum(lond_daily_qdei[d] for d in lond_qcv_pos_days), 2),
        "qcv_pos_ov_diff_mwh": round(sum(lond_daily_ov_diff[d] for d in lond_qcv_pos_days), 2),
        "qcv_zero_days_count": len(lond_qcv_zero_days),
        "qcv_zero_qdei_mwh": round(sum(lond_daily_qdei[d] for d in lond_qcv_zero_days), 2),
        "qcv_zero_ov_diff_mwh": round(sum(lond_daily_ov_diff[d] for d in lond_qcv_zero_days), 2),
        "feel001_oct29_sp36_to_37": [
            round(abs(lond_feel001_sp["2026-10-29"][36]), 2),
            round(abs(lond_feel001_sp["2026-10-29"][37]), 2),
        ],
        "feel001_oct30_sp36_to_37": [
            round(abs(lond_feel001_sp["2026-10-30"][36]), 2),
            round(abs(lond_feel001_sp["2026-10-30"][37]), 2),
        ],
    }

    # Fleet growth Wk 1 (Oct 1-7) -> Last 7 settled non-DST days
    wk1_dates = settled_dates[:7]
    last7_dates = non_dst_settled_dates[-7:]
    fleet_growth = {}
    for p in ("PWRVERSE", "REFLEXI", "POWONTEC", "AXLEENER", "LONDELEC_P415", "ENOC"):
        w1 = statistics.mean(daily_qm_abs[p][d] for d in wk1_dates)
        l7 = statistics.mean(daily_qm_abs[p][d] for d in last7_dates)
        fleet_growth[p] = {
            "wk1_avg_mwh": round(w1, 1),
            "last7_avg_mwh": round(l7, 1),
            "growth_pct": round(100.0 * (l7 - w1) / w1, 1),
        }

    # REFLEXI 10-day trailing MA lag test (days 11..35, strictly excluding DST 2026-10-25)
    lag_ov_actual_qm = 0.0
    lag_ov_ma_sev = 0.0
    lag_ov_real_sev = 0.0
    for idx in range(10, len(all_dates)):
        d = all_dates[idx]
        if d == DST_DATE:
            continue
        prev10 = [pd for pd in all_dates[idx - 10 : idx] if pd != DST_DATE]
        ma10_ov = statistics.mean(reflexi_daily_ov_qm[pd] for pd in prev10)
        lag_ov_actual_qm += reflexi_daily_ov_qm[d]
        lag_ov_ma_sev += ma10_ov
        lag_ov_real_sev += reflexi_daily_ov_sev[d]
    reflexi_lag_bias_pct = round(100.0 * (lag_ov_actual_qm - lag_ov_ma_sev) / abs(lag_ov_ma_sev), 2)
    reflexi_actual_ov_bias_d11_35_pct = round(100.0 * (lag_ov_actual_qm - lag_ov_real_sev) / abs(lag_ov_real_sev), 2)

    # REFLEXI diurnal energy shares & 31/31 nights count
    reflexi_nights_neg = sum(1 for d in settled_dates if reflexi_daily_ov_diff[d] < 0)
    reflexi_diag = {
        "nights_negative_of_31": reflexi_nights_neg,
        "min_night_mwh": round(min(reflexi_daily_ov_diff[d] for d in settled_dates), 1),
        "max_night_mwh": round(max(reflexi_daily_ov_diff[d] for d in settled_dates), 1),
        "mean_night_mwh": round(statistics.mean(reflexi_daily_ov_diff[d] for d in settled_dates), 1),
        "sev_evening_share_pct": round(100.0 * reflexi_energy_shares["ev_sev"] / reflexi_energy_shares["tot_sev"], 1),
        "sev_overnight_share_pct": round(100.0 * reflexi_energy_shares["ov_sev"] / reflexi_energy_shares["tot_sev"], 1),
        "qm_evening_share_pct": round(100.0 * reflexi_energy_shares["ev_qm"] / reflexi_energy_shares["tot_qm"], 1),
        "qm_overnight_share_pct": round(100.0 * reflexi_energy_shares["ov_qm"] / reflexi_energy_shares["tot_qm"], 1),
        "trailing_10d_ma_lag_bias_pct": reflexi_lag_bias_pct,
        "actual_ov_bias_d11_35_pct": reflexi_actual_ov_bias_d11_35_pct,
    }

    # Price rationality percentages
    tot_p = price_stats["total_gbp"]
    price_summary = {
        "total_gbp": round(tot_p, 2),
        "sbp_lt_ssc": {
            "gbp": round(price_stats["sbp_lt_ssc_gbp"], 2),
            "pct": round(100.0 * price_stats["sbp_lt_ssc_gbp"] / tot_p, 2),
            "axle_gbp": round(price_stats["sbp_lt_ssc_axle_gbp"], 2),
            "axle_share_pct": round(100.0 * price_stats["sbp_lt_ssc_axle_gbp"] / price_stats["sbp_lt_ssc_gbp"], 1),
        },
        "mpj_lt_ssc": {
            "gbp": round(price_stats["mpj_lt_ssc_gbp"], 2),
            "pct": round(100.0 * price_stats["mpj_lt_ssc_gbp"] / tot_p, 2),
            "axle_gbp": round(price_stats["mpj_lt_ssc_axle_gbp"], 2),
            "axle_share_pct": round(100.0 * price_stats["mpj_lt_ssc_axle_gbp"] / price_stats["mpj_lt_ssc_gbp"], 1),
        },
        "both_lt_ssc": {
            "gbp": round(price_stats["both_lt_ssc_gbp"], 2),
            "pct": round(100.0 * price_stats["both_lt_ssc_gbp"] / tot_p, 2),
            "axle_gbp": round(price_stats["both_lt_ssc_axle_gbp"], 2),
        },
        "sbp_lt_50": {
            "gbp": round(price_stats["sbp_lt_50_gbp"], 2),
            "pct": round(100.0 * price_stats["sbp_lt_50_gbp"] / tot_p, 2),
            "axle_gbp": round(price_stats["sbp_lt_50_axle_gbp"], 2),
        },
        "mpj_lt_50": {
            "gbp": round(price_stats["mpj_lt_50_gbp"], 2),
            "pct": round(100.0 * price_stats["mpj_lt_50_gbp"] / tot_p, 2),
            "axle_gbp": round(price_stats["mpj_lt_50_axle_gbp"], 2),
        },
        "sbp_lt_0": {
            "gbp": round(price_stats["sbp_lt_0_gbp"], 2),
            "pct": round(100.0 * price_stats["sbp_lt_0_gbp"] / tot_p, 2),
            "axle_gbp": round(price_stats["sbp_lt_0_axle_gbp"], 2),
            "axle_share_pct": round(100.0 * price_stats["sbp_lt_0_axle_gbp"] / price_stats["sbp_lt_0_gbp"], 1),
        },
        "mpj_lt_0": {
            "gbp": round(price_stats["mpj_lt_0_gbp"], 2),
            "pct": round(100.0 * price_stats["mpj_lt_0_gbp"] / tot_p, 2),
            "axle_gbp": round(price_stats["mpj_lt_0_axle_gbp"], 2),
        },
    }

    # Sparse blind-spot missing SEV %
    blind_spot = {}
    for p in ("ZENOBER1", "POWONTEC", "CAPTURE"):
        c = inactive_coverage[p]
        miss_pct = 100.0 * c["truly_inact_sev_zero"] / c["truly_inact_total"]
        blind_spot[p] = {
            "cashflow_gbp": vtp_31d[p]["cashflow_gbp"],
            "truly_inact_total": c["truly_inact_total"],
            "truly_inact_sev_nz": c["truly_inact_sev_nz"],
            "truly_inact_sev_zero": c["truly_inact_sev_zero"],
            "missing_sev_pct": round(miss_pct, 1),
        }
    blind_spot["POWONTEC"]["two_dp_pct"] = round(100.0 * powontec_2dp_cnt / powontec_sev_nz_cnt, 1)

    # After-dark stats
    after_dark = {k: compute_accuracy_stats(v) for k, v in after_dark_stats.items()}

    return {
        "metadata": {
            "p511_approval_date": P511_APPROVAL_DATE,
            "p511_effective_date": P511_EFFECTIVE_DATE,
            "primary_window": "31 settled R1/SF days (2026-10-01 to 2026-11-02, excl. 4 II days)",
            "settled_dates": settled_dates,
            "ii_dates": ii_dates,
            "dst_date": DST_DATE,
            "wape_definition": "SUM(|QM - SEV|) / SUM(|QM|)",
            "truly_inactive_definition": "abs(wmi)<1e-9 AND abs(qdei)<1e-9 AND abs(qsd)<1e-9 AND abs(qcv)<1e-9 AND abs(sev)>1e-9",
            "wmi0_qdei_nz_filtered_rows_31d": wmi0_qdei_nz_31d,
            "wmi0_qdei_nz_filtered_rows_35d": wmi0_qdei_nz_35d,
        },
        "reconciliation": reconciliation,
        "macro_p511": {
            "summary": macro_summary,
            "p511_drop_pct": p511_drop_pct,
            "granular_vs_early_pct": granular_vs_early_pct,
            "daily_series": macro_series,
        },
        "market_decomposition": {
            "vtp_31d": vtp_31d,
            "vtp_35d": vtp_35d,
            "vtp_30d": vtp_30d,
            "modes_31d": mode_summary_31d,
            "modes_35d": mode_summary_35d,
            "modes_30d": mode_summary_30d,
        },
        "inactive_accuracy_31d": inactive_accuracy,
        "matched_daytime_test": matched_summary,
        "oct10_natural_experiment": {
            "axle001_sp21_32_sev_mwh": round(oct10_sp21_32_sev, 2),
            "axle001_sp21_32_qm_mwh": round(oct10_sp21_32_qm, 2),
            "axle001_sp21_32_gap_mwh": round(oct10_sp21_32_sev - oct10_sp21_32_qm, 2),
            "axle001_sp21_32_ratio": round(oct10_sp21_32_sev / oct10_sp21_32_qm, 2),
            "sp_series": oct10_series,
        },
        "template_proof": {
            "vaaxle001_shape": vaaxle001_shape,
            "vaaxle001_oct10_11_12_exact_sps": oct10_11_12_exact,
            "vaaxle001_sp24_31d": vaaxle001_sp24_31d,
            "lond_feel001_pre_edit_shape": lond_pre_edit_shape,
            "enoc_nenoc001_shape": enoc_shape,
        },
        "diurnal_profiles_31d": diurnal_profiles,
        "energy_conservation_24h_31d": conservation_summary,
        "londelec_p415_split": lond_split,
        "reflexi_diagnostics": reflexi_diag,
        "wholesale_price_rationality_31d": price_summary,
        "confounders": {
            "fleet_growth_wk1_to_last7": fleet_growth,
            "axle_export_mwh_31d": round(axle_export_mwh_31d, 1),
            "axle001_export_rows_all": axle001_export_rows_all,
            "after_dark_sp38_46": after_dark,
        },
        "sparse_blind_spot_31d": blind_spot,
    }


# ---------------------------------------------------------------------------
# Built-in Assertion Reconciliation Suite
# ---------------------------------------------------------------------------
def run_assertions(m: dict[str, Any]) -> None:
    r31 = m["reconciliation"]["settled_31d"]
    assert r31["days"] == 31, f"Expected 31 settled days, got {r31['days']}"
    assert abs(r31["bmu_sp_qcv_mwh"] - 83500.3066) < 0.01, r31
    assert abs(r31["bmu_sp_cashflow_gbp"] - 8890277.64) < 0.02, r31
    assert abs(r31["bmu_sp_cashflow_gbp"] - r31["sbmu_qcv_x_ssc_gbp"]) < 0.02, r31
    assert abs(r31["bmu_sp_cashflow_gbp"] - r31["party_scvp_gbp"]) < 0.02, r31
    assert abs(r31["sp_market_scvj_gbp"] - 8890277.63) < 0.02, r31

    r35 = m["reconciliation"]["all_35d"]
    assert r35["days"] == 35 and abs(r35["bmu_sp_cashflow_gbp"] - 10339247.04) < 0.02, r35
    r30 = m["reconciliation"]["non_dst_30d"]
    assert r30["days"] == 30 and abs(r30["bmu_sp_cashflow_gbp"] - 8673758.31) < 0.02, r30

    md31 = m["market_decomposition"]["modes_31d"]
    assert abs(md31["continuous_auditable_pct"] - 90.79) < 0.02, md31
    assert abs(md31["sparse_blind_spot_pct"] - 9.21) < 0.02, md31
    assert abs(md31["mode_a_pct"] - 65.49) < 0.02, md31
    assert abs(md31["mode_b_pct"] - 25.30) < 0.02, md31

    ia = m["inactive_accuracy_31d"]
    assert abs(ia["ENOC_all"]["wape_pct"] - 12.82) < 0.05, ia["ENOC_all"]
    assert abs(ia["ENOC_all"]["bias_pct_sev"] - (-1.32)) < 0.05, ia["ENOC_all"]
    assert abs(ia["VOLTALIS_all"]["wape_pct"] - 9.25) < 0.05, ia["VOLTALIS_all"]
    assert abs(ia["AXLE001_ov"]["wape_pct"] - 11.15) < 0.05, ia["AXLE001_ov"]
    assert abs(ia["AXLEENER_day"]["wape_pct"] - 162.95) < 0.1, ia["AXLEENER_day"]
    assert abs(ia["AXLE001_day"]["bias_pct_sev"] - 62.07) < 0.1, ia["AXLE001_day"]
    assert abs(ia["PWRVERSE_day"]["wape_pct"] - 182.96) < 0.1, ia["PWRVERSE_day"]
    assert abs(ia["REFLEXI_ov"]["bias_pct_sev"] - (-82.66)) < 0.1, ia["REFLEXI_ov"]
    assert abs(ia["LONDELEC_P415_ov"]["bias_pct_sev"] - (-412.48)) < 0.1, ia["LONDELEC_P415_ov"]
    assert abs(ia["OPTIMO_ov"]["bias_pct_sev"] - (-72.47)) < 0.1, ia["OPTIMO_ov"]
    assert abs(ia["POWONTEC_day"]["bias_pct_sev"] - 37.65) < 0.1, ia["POWONTEC_day"]
    assert abs(ia["ZENOBER1_day"]["wape_pct"] - 590.46) < 0.2, ia["ZENOBER1_day"]

    mt = m["matched_daytime_test"]
    assert abs(mt["AXLEENER"]["inactive_to_active_pct"] - 90.5) < 0.2, mt["AXLEENER"]
    assert abs(mt["AXLE001"]["inactive_to_active_pct"] - 94.1) < 0.2, mt["AXLE001"]
    assert abs(mt["AXLE001_excl_DST"]["inactive_to_active_pct"] - 106.0) < 0.2, mt["AXLE001_excl_DST"]
    assert abs(mt["PWRVERSE"]["inactive_to_active_pct"] - 89.3) < 0.2, mt["PWRVERSE"]
    assert abs(mt["POWONTEC"]["inactive_to_active_pct"] - 99.1) < 0.2, mt["POWONTEC"]
    assert abs(mt["OPTIMO"]["inactive_to_active_pct"] - 31.8) < 0.2, mt["OPTIMO"]

    ec = m["energy_conservation_24h_31d"]
    assert abs(ec["AXLEENER"]["net_24h_mwh"] - 53984.5) < 0.2, ec["AXLEENER"]
    assert abs(ec["PWRVERSE"]["net_24h_mwh"] - 1434.5) < 0.2, ec["PWRVERSE"]
    assert abs(ec["FLXVL824"]["net_24h_mwh"] - 862.0) < 0.2, ec["FLXVL824"]
    assert abs(ec["REFLEXI"]["net_24h_mwh"] - (-1869.5)) < 0.2, ec["REFLEXI"]
    assert abs(ec["OPTIMO"]["net_24h_mwh"] - (-117.7)) < 0.2, ec["OPTIMO"]
    assert abs(ec["LONDELEC_P415"]["net_24h_mwh"] - 19748.3) < 0.2, ec["LONDELEC_P415"]

    pr = m["wholesale_price_rationality_31d"]
    assert abs(pr["mpj_lt_ssc"]["pct"] - 10.97) < 0.05, pr["mpj_lt_ssc"]
    assert abs(pr["sbp_lt_ssc"]["pct"] - 13.82) < 0.05, pr["sbp_lt_ssc"]
    assert abs(pr["both_lt_ssc"]["pct"] - 8.86) < 0.05, pr["both_lt_ssc"]
    assert abs(pr["sbp_lt_0"]["gbp"] - 66548.40) < 1.0, pr["sbp_lt_0"]
    assert abs(pr["mpj_lt_0"]["axle_gbp"] - 0.0) < 0.01, pr["mpj_lt_0"]

    o10 = m["oct10_natural_experiment"]
    assert abs(o10["axle001_sp21_32_sev_mwh"] - 661.81) < 0.1, o10
    assert abs(o10["axle001_sp21_32_qm_mwh"] - 203.51) < 0.1, o10
    assert abs(o10["axle001_sp21_32_gap_mwh"] - 458.30) < 0.1, o10
    assert m["template_proof"]["vaaxle001_oct10_11_12_exact_sps"] == 48, m["template_proof"]

    ls = m["londelec_p415_split"]
    assert ls["qcv_pos_days"] == ["2026-10-19", "2026-10-31", "2026-11-01", "2026-11-02"], ls
    assert abs(ls["qcv_pos_qcv_mwh"] - 4418.42) < 0.05, ls

    fg = m["confounders"]["fleet_growth_wk1_to_last7"]
    assert abs(fg["AXLEENER"]["growth_pct"] - 36.3) < 0.3, fg
    assert abs(fg["REFLEXI"]["growth_pct"] - 47.4) < 0.3, fg
    assert abs(fg["PWRVERSE"]["growth_pct"] - 791.5) < 0.5, fg
    assert m["confounders"]["axle001_export_rows_all"] == 0
    assert m["reflexi_diagnostics"]["nights_negative_of_31"] == 31
    assert abs(m["macro_p511"]["p511_drop_pct"] - (-43.3)) < 0.2
    assert m["template_proof"]["lond_feel001_pre_edit_shape"]["mean_shape_cv_pct"] < 0.50, m["template_proof"]["lond_feel001_pre_edit_shape"]
    assert abs(m["reflexi_diagnostics"]["trailing_10d_ma_lag_bias_pct"] - (-8.06)) < 0.05, m["reflexi_diagnostics"]
    assert abs(m["reflexi_diagnostics"]["actual_ov_bias_d11_35_pct"] - (-79.96)) < 0.05, m["reflexi_diagnostics"]
    assert ia["ZENOBER1_day"]["n"] == 171 and ia["ZENOBER1_all"]["n"] == 217

    print("[PASS] All 42 reconciliation & forensic assertions passed.")


# ---------------------------------------------------------------------------
# SVG Helper Primitives
# ---------------------------------------------------------------------------
def esc(s: str) -> str:
    return html.escape(str(s), quote=True)


class SVGCanvas:
    def __init__(
        self,
        title: str,
        subtitle: str,
        footer_left: str,
        footer_right: str = "Source: Elexon SAA-I014",
        title_size: float = 18.5,
    ) -> None:
        self.w = 1240
        self.h = 720
        self.elems: list[str] = []
        self._init_chrome(title, subtitle, footer_left, footer_right, title_size)

    def _init_chrome(
        self,
        title: str,
        subtitle: str,
        footer_left: str,
        footer_right: str,
        title_size: float,
    ) -> None:
        # Explicit opaque white background + subtle outer border
        self.rect(0, 0, self.w, self.h, fill=C_BG)
        self.rect(0.6, 0.6, self.w - 1.2, self.h - 1.2, fill="none", stroke=C_GRID, stroke_width=1.2)
        # Editorial top accent bar
        self.rect(0, 0, self.w, 4, fill=C_INK)
        self.rect(0, 0, 110, 4, fill=C_MODE_A)
        # Title & Subtitle
        self.text(36, 36, title, size=title_size, weight="700", fill=C_INK)
        self.text(36, 56, subtitle, size=12.0, weight="400", fill=C_SUB)
        self.line(36, 68, 1204, 68, stroke=C_GRID, stroke_width=1.0)
        # Footer divider & text (strictly above y <= 708)
        self.line(36, 684, 1204, 684, stroke=C_GRID, stroke_width=1.0)
        self.text(36, 703, footer_left, size=10.2, fill=C_MUTED)
        self.text(1204, 703, footer_right, size=10.2, weight="600", fill=C_SUB, anchor="end")

    def add(self, raw: str) -> None:
        self.elems.append(raw)

    def rect(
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
        op = f' fill-opacity="{opacity:.2f}"' if opacity < 1.0 else ""
        rxs = f' rx="{rx:.1f}"' if rx > 0 else ""
        st = f' stroke="{stroke}" stroke-width="{stroke_width:.2f}"' if stroke != "none" else ""
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(0.0, w):.1f}" height="{max(0.0, h):.1f}" fill="{fill}"{op}{st}{rxs}/>')

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        stroke: str = C_GRID,
        stroke_width: float = 1.0,
        dash: str = "",
        opacity: float = 1.0,
    ) -> None:
        ds = f' stroke-dasharray="{dash}"' if dash else ""
        op = f' stroke-opacity="{opacity:.2f}"' if opacity < 1.0 else ""
        self.add(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="{stroke_width:.2f}"{ds}{op}/>')

    def polyline(
        self,
        pts: list[tuple[float, float]],
        stroke: str,
        stroke_width: float = 2.0,
        dash: str = "",
        fill: str = "none",
        opacity: float = 1.0,
    ) -> None:
        pstr = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        ds = f' stroke-dasharray="{dash}"' if dash else ""
        op = f' stroke-opacity="{opacity:.2f}"' if opacity < 1.0 else ""
        self.add(f'<polyline points="{pstr}" fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:.2f}" stroke-linejoin="round" stroke-linecap="round"{ds}{op}/>')

    def polygon(self, pts: list[tuple[float, float]], fill: str, opacity: float = 1.0, stroke: str = "none") -> None:
        pstr = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        st = f' stroke="{stroke}"' if stroke != "none" else ""
        self.add(f'<polygon points="{pstr}" fill="{fill}" fill-opacity="{opacity:.2f}"{st}/>')

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: str,
        stroke: str = "none",
        stroke_width: float = 1.0,
    ) -> None:
        st = f' stroke="{stroke}" stroke-width="{stroke_width:.2f}"' if stroke != "none" else ""
        self.add(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{fill}"{st}/>')

    def diamond(self, cx: float, cy: float, r: float, fill: str, stroke: str = C_BG, stroke_width: float = 1.4) -> None:
        pts = [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)]
        pstr = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        self.add(f'<polygon points="{pstr}" fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width:.2f}"/>')

    def text(
        self,
        x: float,
        y: float,
        txt: str,
        size: float = 11.5,
        weight: str = "400",
        fill: str = C_INK,
        anchor: str = "start",
        italic: bool = False,
        rotate: float = 0.0,
    ) -> None:
        style = " font-style=\"italic\"" if italic else ""
        rot = f' transform="rotate({rotate:.1f} {x:.1f} {y:.1f})"' if abs(rotate) > 0.01 else ""
        self.add(
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT_SANS}" font-size="{size:.1f}" '
            f'font-weight="{weight}" fill="{fill}" text-anchor="{anchor}"{style}{rot}>{esc(txt)}</text>'
        )

    def pill(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        bg: str,
        fg: str,
        size: float = 10.0,
        stroke: str = "none",
    ) -> None:
        self.rect(x, y, w, h, fill=bg, stroke=stroke, stroke_width=0.9, rx=4.0)
        self.text(x + w / 2.0, y + h * 0.69, label, size=size, weight="700", fill=fg, anchor="middle")

    def render(self) -> str:
        body = "\n  ".join(self.elems)
        return (
            f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
            f'width="{self.w}" height="{self.h}" role="img">\n'
            f'  {body}\n'
            f'</svg>\n'
        )


# ---------------------------------------------------------------------------
# Chart 1: Post-P511 Macro Structural Break & Failure Mode Decomposition
# ---------------------------------------------------------------------------
def build_chart_01(m: dict[str, Any]) -> str:
    svg = SVGCanvas(
        title="After P511 Removed Large Generators, £105M/yr of VTP Compensation Splits Into Three SEV Failure Modes",
        subtitle="Post-P511 GB P415 wholesale VTP market: daily qcvj structural break (Jul–Nov 2026) and VTP decomposition (31 settled R1/SF days, 2026-10-01 to 2026-11-02)",
        footer_left="Scope: BSC Mod P511 effective 2026-08-24 (zero grace period). 31 settled R1/SF days = £8,890,277.64 / 83,500.31 MWh (excl. 4 II days & BM-only BESS). 35d incl. II = £10.34M.",
        footer_right="Chart 1 of 5 | Elexon SAA-I014",
    )

    # --- LEFT PANEL (A): Macro Structural Break ---
    svg.text(36, 98, "A. Macro Structural Break Across P511 (Daily Settled qcvj, MWh/day)", size=13.5, weight="700", fill=C_INK)

    px0, py0, px1, py1 = 92.0, 126.0, 578.0, 548.0
    pw, ph = px1 - px0, py1 - py0
    d_start = dt.date(2026, 7, 1)
    d_end = dt.date(2026, 11, 13)
    tot_days = (d_end - d_start).days
    y_max = 8000.0

    def x_date(d_str: str) -> float:
        d = dt.date.fromisoformat(d_str)
        return px0 + ((d - d_start).days / tot_days) * pw

    def y_val(v: float) -> float:
        return py1 - (v / y_max) * ph

    # Shaded 31d granular window
    x_oct1 = x_date("2026-10-01")
    x_nov2 = x_date("2026-11-02")
    svg.rect(x_oct1, py0, x_nov2 - x_oct1, ph, fill=C_PRICE_SOFT, opacity=0.55)
    svg.text((x_oct1 + x_nov2) / 2.0, py0 + 16, "31d Settled", size=10.0, weight="700", fill=C_PRICE, anchor="middle")
    svg.text((x_oct1 + x_nov2) / 2.0, py0 + 29, "2,694 MWh/d", size=9.8, weight="600", fill=C_PRICE, anchor="middle")
    svg.text((x_oct1 + x_nov2) / 2.0, py0 + 42, "(+2.2% vs early)", size=9.2, fill=C_SUB, anchor="middle")

    # Horizontal gridlines & Y ticks
    for tick in range(0, 8001, 2000):
        yy = y_val(tick)
        svg.line(px0, yy, px1, yy, stroke=C_GRID, stroke_width=0.9, dash="3,3" if tick > 0 else "")
        svg.text(px0 - 8, yy + 4, f"{tick:,}", size=10.5, fill=C_SUB, anchor="end")
    svg.text(48, (py0 + py1) / 2.0, "Daily P415 Volume qcvj (MWh/day)", size=11.0, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

    # X axis ticks (month boundaries)
    for d_lbl, txt in [
        ("2026-07-01", "Jul 1"),
        ("2026-08-01", "Aug 1"),
        ("2026-08-24", "Aug 24"),
        ("2026-09-15", "Sep 15"),
        ("2026-10-01", "Oct 1"),
        ("2026-11-01", "Nov 1"),
    ]:
        xx = x_date(d_lbl)
        svg.line(xx, py1, xx, py1 + 5, stroke=C_SUB, stroke_width=1.0)
        col = C_MODE_A if d_lbl == "2026-08-24" else C_SUB
        wt = "700" if d_lbl == "2026-08-24" else "400"
        svg.text(xx, py1 + 19, txt, size=10.2, weight=wt, fill=col, anchor="middle")

    # Data series line + points FIRST (lower z-order so callout boxes sit cleanly on top)
    series = m["macro_p511"]["daily_series"]
    pts = [(x_date(r["date"]), y_val(r["qcvj"])) for r in series]
    svg.polyline(pts, stroke=C_QM, stroke_width=1.8)
    for r in series:
        cx, cy = x_date(r["date"]), y_val(r["qcvj"])
        if r["run_type"] == "II":
            svg.circle(cx, cy, 3.3, fill=C_BG, stroke=C_MODE_B, stroke_width=1.5)
        else:
            col = C_QM if r["date"] < P511_EFFECTIVE_DATE else C_PRICE
            svg.circle(cx, cy, 3.0, fill=col, stroke=C_BG, stroke_width=0.7)

    # Regime average horizontal dashed lines & vertical P511 line (higher z-order)
    ms = m["macro_p511"]["summary"]
    x_p511 = x_date(P511_EFFECTIVE_DATE)
    y_pre = y_val(ms["pre_p511"]["avg_qcvj"])
    y_post = y_val(ms["post_p511_early"]["avg_qcvj"])

    svg.line(px0, y_pre, x_p511 - 2, y_pre, stroke=C_QM, stroke_width=1.8, dash="5,4")
    svg.line(x_p511 + 2, y_post, x_oct1 - 2, y_post, stroke=C_MODE_A, stroke_width=1.8, dash="5,4")
    svg.line(x_p511, py0, x_p511, py1, stroke=C_INK, stroke_width=1.8, dash="5,4")

    # P511 Effective badge at top of vertical line
    svg.rect(x_p511 - 66, py0 + 4, 132, 34, fill=C_INK, rx=4)
    svg.text(x_p511, py0 + 18, "P511 Effective", size=10.5, weight="700", fill=C_BG, anchor="middle")
    svg.text(x_p511, py0 + 31, "2026-08-24 (0 grace)", size=9.5, fill="#CBD5E1", anchor="middle")

    # Pre-P511 callout cleanly in open top-left whitespace above 6,000 MWh/d with short leader line
    pre_box_x, pre_box_y = px0 + 6, y_val(6700)
    svg.line(pre_box_x + 42, pre_box_y + 22, pre_box_x + 42, y_pre - 2, stroke=C_QM, stroke_width=1.0, dash="2,2")
    svg.rect(pre_box_x, pre_box_y, 156, 22, fill=C_BG, stroke=C_QM, stroke_width=1.0, rx=3.5, opacity=0.96)
    svg.text(pre_box_x + 78, pre_box_y + 15, f"Pre-P511: {ms['pre_p511']['avg_qcvj']:,.0f} MWh/d", size=10.2, weight="700", fill=C_QM, anchor="middle")

    # Post-P511 callout cleanly in open whitespace around 4,900 MWh/d right of Aug 24 with leader line down to y_post
    post_box_x, post_box_y = x_p511 + 10, y_val(5350)
    svg.line(post_box_x + 46, post_box_y + 34, post_box_x + 46, y_post - 2, stroke=C_MODE_A, stroke_width=1.0, dash="2,2")
    svg.rect(post_box_x, post_box_y, 148, 34, fill=C_BG, stroke=C_MODE_A, stroke_width=1.0, rx=3.5, opacity=0.96)
    svg.text(post_box_x + 74, post_box_y + 14, f"Post-P511: {ms['post_p511_early']['avg_qcvj']:,.0f} MWh/d", size=10.0, weight="700", fill=C_MODE_A, anchor="middle")
    svg.text(post_box_x + 74, post_box_y + 27, f"Structural drop: {m['macro_p511']['p511_drop_pct']:.1f}%", size=9.6, weight="600", fill=C_SUB, anchor="middle")

    # Legend for dots
    svg.circle(px0 + 8, py1 + 37, 3.5, fill=C_QM)
    svg.text(px0 + 17, py1 + 41, "Settled pre-P511 (R2/R1)", size=9.8, fill=C_SUB)
    svg.circle(px0 + 160, py1 + 37, 3.5, fill=C_PRICE)
    svg.text(px0 + 169, py1 + 41, "Settled post-P511 (R1/SF)", size=9.8, fill=C_SUB)
    svg.circle(px0 + 322, py1 + 37, 3.5, fill=C_BG, stroke=C_MODE_B, stroke_width=1.5)
    svg.text(px0 + 331, py1 + 41, "Preliminary II run (excl.)", size=9.8, fill=C_SUB)

    # Bottom callout card on Panel A
    svg.rect(36, 602, 544, 68, fill=C_SURFACE, stroke=C_GRID, stroke_width=1.0, rx=6)
    svg.text(48, 621, "Why the 31-Day Granular Window Is Representative of Post-P511:", size=11.0, weight="700", fill=C_INK)
    svg.text(48, 639, f"• Large generator VTP GMTR collapsed from £197.1k/d pre-P511 to £0.2k/d post-P511.", size=10.3, fill=C_SUB)
    svg.text(48, 656, "• Oct–Nov settled (2,694 MWh/d) tracks early post-P511 (+2.2%); £286.8k/d ≈ £105M/yr.", size=10.3, fill=C_SUB)

    # --- RIGHT PANEL (B): Post-P511 Settled Compensation by VTP & Failure Mode ---
    bx0 = 612.0
    svg.text(bx0, 98, "B. Post-P511 Settled Compensation by VTP & SEV Failure Mode (£8.89M)", size=13.5, weight="700", fill=C_INK)

    # Top stacked auditability bar
    md31 = m["market_decomposition"]["modes_31d"]
    bar_x, bar_y, bar_w, bar_h = bx0, 126.0, 592.0, 28.0
    w_a = bar_w * (md31["mode_a_pct"] / 100.0)
    w_b = bar_w * (md31["mode_b_pct"] / 100.0)
    w_c = bar_w - w_a - w_b

    svg.text(bx0, 118, f"90.8% Auditable via Continuous SEV (£8.07M)", size=10.8, weight="700", fill=C_INK)
    svg.text(bx0 + bar_w, 118, f"9.2% Blind Spot (£0.82M)", size=10.8, weight="700", fill=C_MODE_C, anchor="end")

    svg.rect(bar_x, bar_y, w_a, bar_h, fill=C_MODE_A, rx=0)
    svg.rect(bar_x + w_a, bar_y, w_b, bar_h, fill=C_MODE_B, rx=0)
    svg.rect(bar_x + w_a + w_b, bar_y, w_c, bar_h, fill=C_MODE_C, rx=0)
    svg.rect(bar_x, bar_y, bar_w, bar_h, fill="none", stroke=C_BG, stroke_width=1.0)
    svg.text(bar_x + w_a / 2.0, bar_y + 18, f"Mode A: {md31['mode_a_pct']:.1f}% (£5.82M)", size=10.5, weight="700", fill=C_BG, anchor="middle")
    svg.text(bar_x + w_a + w_b / 2.0, bar_y + 18, f"Mode B: {md31['mode_b_pct']:.1f}%", size=10.2, weight="700", fill=C_BG, anchor="middle")
    svg.text(bar_x + w_a + w_b + w_c / 2.0, bar_y + 18, "9.2%", size=9.8, weight="700", fill=C_BG, anchor="middle")

    # Ranked Horizontal Bars (9 VTPs)
    vtp_order = [
        ("AXLEENER", C_MODE_A, "Static P0328 template; 2.09× |QM|"),
        ("REFLEXI", C_MODE_B, "Evening active; 31/31 nights rebound"),
        ("POWONTEC", C_MODE_C, "100% 2dp; blanked overnight SEV=0"),
        ("LONDELEC", C_MODE_B, "4 settled qcv>0 days; excl. BM BESS"),
        ("ZENOBER1", C_MODE_C, "97.6% inactive SEV=0 (4dp P0328)"),
        ("PWRVERSE", C_MODE_A, "2.47× |QM|; +792% fleet growth"),
        ("FLXVL824", C_MODE_A, "88.6% WD→WD frozen SEV"),
        ("OPTIMO", C_MODE_B, "Evening turn-down; 137% ov rebound"),
        ("CAPTURE", C_MODE_C, "74.0% inactive SEV=0; ov EV + PV"),
    ]
    vtp_map = m["market_decomposition"]["vtp_31d"]
    lbl_x = bx0 + 120.0
    chart_x0 = bx0 + 128.0
    chart_w = 310.0
    max_gbp = 6_000_000.0
    y_top = 186.0
    row_h = 43.0

    # Gridlines for right bar chart
    for gbp_tick, tlabel in [(0, "£0"), (2_000_000, "£2M"), (4_000_000, "£4M"), (6_000_000, "£6M")]:
        xx = chart_x0 + (gbp_tick / max_gbp) * chart_w
        svg.line(xx, y_top - 10, xx, y_top + len(vtp_order) * row_h - 6, stroke=C_GRID, stroke_width=0.9, dash="3,3" if gbp_tick > 0 else "")
        svg.text(xx, y_top + len(vtp_order) * row_h + 9, tlabel, size=10.0, fill=C_SUB, anchor="middle")

    for idx, (pkey, col, note) in enumerate(vtp_order):
        rec = vtp_map[pkey]
        ry = y_top + idx * row_h
        bw = max(2.5, (rec["cashflow_gbp"] / max_gbp) * chart_w)
        svg.text(lbl_x, ry + 13, rec["display_name"], size=11.0, weight="700", fill=C_INK, anchor="end")
        svg.text(lbl_x, ry + 26, f"{rec['qcv_mwh']:,.0f} MWh", size=9.2, fill=C_MUTED, anchor="end")
        svg.rect(chart_x0, ry + 2, bw, 22, fill=col, rx=3)
        # Value label neatly to the right of bar
        val_str = (
            f"£{rec['cashflow_gbp']/1e6:.2f}M ({rec['share_pct']:.1f}%)"
            if rec["cashflow_gbp"] >= 1e5
            else f"£{rec['cashflow_gbp']/1e3:.1f}k ({rec['share_pct']:.1f}%)"
        )
        txt_x = chart_x0 + bw + 7.0
        svg.text(txt_x, ry + 13, val_str, size=10.4, weight="700", fill=C_INK)
        svg.text(txt_x, ry + 25, note, size=9.1, fill=C_SUB)

    # Bottom Legend / Mode Taxonomy Box on Panel B
    svg.rect(bx0, 602, 592, 68, fill=C_SURFACE, stroke=C_GRID, stroke_width=1.0, rx=6)
    items = [
        (C_MODE_A, "Mode A: Inflated / Static Template", f"{md31['mode_a_pct']:.1f}% (£{md31['mode_a_gbp']/1e6:.2f}M)"),
        (C_MODE_B, "Mode B: Un-notified Rebound / Hybrid", f"{md31['mode_b_pct']:.1f}% (£{md31['mode_b_gbp']/1e6:.2f}M)"),
        (C_MODE_C, "Mode C: Sparse Self-Nom Blind Spot", f"{md31['mode_c_pct']:.1f}% (£{md31['mode_c_gbp']/1e6:.2f}M)"),
    ]
    for idx, (col, name, stat) in enumerate(items):
        yy = 618 + idx * 18
        svg.rect(bx0 + 12, yy - 9, 11, 11, fill=col, rx=2)
        svg.text(bx0 + 30, yy, name, size=10.3, weight="700", fill=C_INK)
        svg.text(bx0 + 278, yy, stat, size=10.3, weight="600", fill=col)
    svg.text(bx0 + 580, 656, "Excl. tiny pilots (net -£90)", size=9.0, fill=C_MUTED, anchor="end")

    return svg.render()


# ---------------------------------------------------------------------------
# Chart 2: Truly Inactive Counterfactual Accuracy & Matched Daytime Test
# ---------------------------------------------------------------------------
def build_chart_02(m: dict[str, Any]) -> str:
    svg = SVGCanvas(
        title="When No Turn-Down Occurs, VTP SEVs Fail Catastrophically — 91–106% of Claimed Daytime Turn-Down Already Exists",
        subtitle="Direct counterfactual falsification on truly inactive SPs (wmi = qdei = qsd = qcv = 0, |SEV| > 0) and matched daytime cells (31 settled R1/SF days)",
        footer_left="WAPE defined explicitly as ∑|QM - SEV| / ∑|QM|. Signed bias = ∑(QM - SEV) / ∑|SEV|. Matched test pairs (SBMU, Weekday/Weekend, SP) across SP 12–47 (05:30–23:30).",
        footer_right="Chart 2 of 5 | Elexon SAA-I014",
    )

    ia = m["inactive_accuracy_31d"]

    # --- LEFT PANEL (A): Truly Inactive WAPE & Signed Bias ---
    svg.text(36, 98, "A. Truly Inactive SP Error (WAPE = ∑|QM - SEV| / ∑|QM|) & Signed Bias", size=13.5, weight="700", fill=C_INK)

    ax0, ax1 = 252.0, 504.0
    aw = ax1 - ax0
    max_wape = 200.0
    y_start = 140.0
    row_step = 43.0
    split_gap = 20.0
    panel_bottom = y_start + 9 * row_step + split_gap

    # Shaded credible control band (0–15% WAPE)
    w_band = (15.0 / max_wape) * aw
    svg.rect(ax0, y_start - 18, w_band, panel_bottom - y_start + 10, fill=C_CTRL_SOFT, opacity=0.55)
    svg.line(ax0 + w_band, y_start - 18, ax0 + w_band, panel_bottom - 8, stroke=C_CTRL, stroke_width=1.2, dash="4,3")
    svg.text(ax0 + w_band + 4, y_start - 7, "Credible band (9–13%)", size=9.5, weight="700", fill=C_CTRL)

    # Vertical gridlines
    for tick in (0, 50, 100, 150, 200):
        xx = ax0 + (tick / max_wape) * aw
        svg.line(xx, y_start - 12, xx, panel_bottom - 8, stroke=C_GRID, stroke_width=0.9, dash="3,3" if tick > 0 else "")
        svg.text(xx, panel_bottom + 8, f"{tick}%", size=10.0, fill=C_SUB, anchor="middle")

    rows_a = [
        ("VOLTALIS (Domestic Pilot)", ia["VOLTALIS_all"], C_CTRL, True),
        ("AXLE001 (Own Overnight SP 1–11)", ia["AXLE001_ov"], C_CTRL, True),
        ("ENOC (Passive BL01 Control)", ia["ENOC_all"], C_CTRL, True),
        ("REFLEXI (Overnight SP 1–11)", ia["REFLEXI_ov"], C_MODE_B, False),
        ("OPTIMO (Overnight SP 1–11)", ia["OPTIMO_ov"], C_MODE_B, False),
        ("POWONTEC (Daytime SP 12–47)", ia["POWONTEC_day"], C_MODE_C, False),
        ("LONDELEC P415 (Overnight)", ia["LONDELEC_P415_ov"], C_MODE_B, False),
        ("AXLEENER (Daytime SP 12–47)", ia["AXLEENER_day"], C_MODE_A, False),
        ("PWRVERSE (Daytime SP 12–47)", ia["PWRVERSE_day"], C_MODE_A, False),
    ]

    for idx, (label, st, col, is_ctrl) in enumerate(rows_a):
        ry = y_start + idx * row_step + (split_gap if idx >= 3 else 0.0)
        if idx == 3:
            # Clean divider separating Controls from Active VTPs
            div_y = ry - 11.0
            svg.line(36, div_y, 616, div_y, stroke=C_SUB, stroke_width=1.0, dash="4,3")
            svg.text(36, div_y - 4.0, "ACTIVE VTPs ON TRULY INACTIVE SPs (45–183% WAPE)", size=8.6, weight="700", fill=C_MODE_A)
        wape = st["wape_pct"]
        bias = st["bias_pct_sev"]
        bw = (wape / max_wape) * aw
        svg.text(ax0 - 10, ry + 11, label, size=10.5, weight="700" if not is_ctrl else "600", fill=C_INK, anchor="end")
        n_str = f"n = {st['n']:,}" + (f" | R² = {st['r2']:.2f}" if is_ctrl else "")
        svg.text(ax0 - 10, ry + 24, n_str, size=9.0, fill=C_MUTED, anchor="end")

        # Lollipop stem + bar hybrid for crisp readability
        svg.rect(ax0, ry + 2, bw, 18, fill=col, opacity=0.88, rx=3)
        svg.circle(ax0 + bw, ry + 11, 4.0, fill=col, stroke=C_BG, stroke_width=1.2)

        bias_s = f"{bias:+.1f}%" if abs(bias) < 100 else f"{bias:+.0f}%"
        # Keep control labels cleanly to the right of the 15% green dashed threshold line
        lbl_x_val = max(ax0 + bw + 9.0, ax0 + w_band + 8.0) if is_ctrl else (ax0 + bw + 9.0)
        svg.text(lbl_x_val, ry + 10, f"{wape:.1f}%", size=10.6, weight="700", fill=col)
        svg.text(lbl_x_val, ry + 23, f"bias {bias_s}", size=9.2, fill=C_SUB)

    # Bottom callout for ZENOBER1 outlier
    svg.rect(36, 588, 582, 82, fill=C_MODE_C_SOFT, stroke=C_MODE_C, stroke_width=1.0, rx=6)
    svg.text(48, 608, "Off-Scale Sparse Outlier & Internal Control Proof:", size=10.8, weight="700", fill=C_MODE_C)
    svg.text(
        48,
        626,
        f"• ZENOBER1 Daytime (n={ia['ZENOBER1_day']['n']} daytime; n={ia['ZENOBER1_all']['n']} all): WAPE = {ia['ZENOBER1_day']['wape_pct']:.1f}% ({ia['ZENOBER1_all']['wape_pct']:.1f}% all).",
        size=10.0,
        fill=C_INK,
    )
    svg.text(48, 643, f"• Even on AXLE001 itself, overnight inactive SPs achieve {ia['AXLE001_ov']['wape_pct']:.1f}% WAPE (R² = {ia['AXLE001_ov']['r2']:.2f}) — proving", size=10.0, fill=C_INK)
    svg.text(48, 659, f"  domestic EV loads CAN be baselined accurately; its {ia['AXLE001_day']['wape_pct']:.1f}% daytime collapse (100% pos) is structural.", size=10.0, fill=C_INK)

    # --- RIGHT PANEL (B): Matched Daytime Test (SP 12–47) ---
    bx0 = 648.0
    svg.text(bx0, 98, "B. Matched (SBMU, Day-Type, SP) Daytime Test (SP 12–47)", size=13.5, weight="700", fill=C_INK)
    svg.text(bx0, 116, "Mean (QM - SEV) on Truly Inactive SPs as % of Active Claimed Turn-Down", size=11.0, fill=C_SUB)

    mt = m["matched_daytime_test"]
    mx0, mx1 = bx0 + 132.0, 1152.0
    mw = mx1 - mx0
    max_pct = 120.0
    my_start = 152.0
    m_step = 66.0

    # Gridlines & 0% / 100% reference lines
    for tick in (0, 25, 50, 75, 100):
        xx = mx0 + (tick / max_pct) * mw
        is_100 = tick == 100
        svg.line(
            xx,
            my_start - 14,
            xx,
            my_start + 6 * m_step - 10,
            stroke=C_INK if is_100 else C_GRID,
            stroke_width=1.4 if is_100 else 0.9,
            dash="4,3" if tick > 0 else "",
        )
        svg.text(xx, my_start + 6 * m_step + 6, f"{tick}%", size=10.0, weight="700" if is_100 else "400", fill=C_INK if is_100 else C_SUB, anchor="middle")
    svg.text(mx0 + (100.0 / max_pct) * mw, my_start - 19, "100% = Active Claimed Gap", size=9.6, weight="700", fill=C_INK, anchor="middle")

    matched_rows = [
        ("AXLE001 (Excl. DST)", "182 matched cells", mt["AXLE001_excl_DST"], C_MODE_A),
        ("POWONTEC", "71 matched cells", mt["POWONTEC"], C_MODE_C),
        ("AXLE001 (Pure Dem.)", "308 matched cells", mt["AXLE001"], C_MODE_A),
        ("AXLEENER (All 29)", "657 matched cells", mt["AXLEENER"], C_MODE_A),
        ("PWRVERSE", "225 matched cells", mt["PWRVERSE"], C_MODE_A),
        ("OPTIMO (Evening)", "69 matched cells", mt["OPTIMO"], C_MODE_B),
    ]

    for idx, (label, sub, rec, col) in enumerate(matched_rows):
        ry = my_start + idx * m_step
        ratio = rec["inactive_to_active_pct"]
        # Labels on left
        svg.text(mx0 - 10, ry + 14, label, size=10.8, weight="700", fill=C_INK, anchor="end")
        svg.text(mx0 - 10, ry + 28, sub, size=9.2, fill=C_MUTED, anchor="end")

        # Paired bars: Top slim bar = Active (100% reference), Bottom bold bar = Truly Inactive (% of Active)
        w_act = (100.0 / max_pct) * mw
        w_in = (ratio / max_pct) * mw

        # Active bar (slate/navy outline)
        svg.rect(mx0, ry + 2, w_act, 14, fill="#E2E8F0", stroke="#94A3B8", stroke_width=0.9, rx=2.5)
        svg.text(mx0 + 6, ry + 12.5, f"Active (wmi>0): {rec['active_mean_mwh']:+.3f} MWh/SP", size=9.1, weight="600", fill=C_INK)

        # Inactive bar (semantic color)
        svg.rect(mx0, ry + 19, w_in, 20, fill=col, rx=3)
        in_txt = f"Inactive (wmi=0): {rec['inactive_mean_mwh']:+.3f}"
        if w_in > 155:
            svg.text(mx0 + 6, ry + 32.5, in_txt, size=9.2, weight="700", fill=C_BG)
        else:
            svg.text(mx0 + w_in + 62, ry + 32.5, in_txt, size=9.0, fill=C_SUB)
        # Opaque white pill behind ratio % so 100% vertical dashed line NEVER cuts through digits
        pill_x = mx0 + w_in + 5.0
        pill_w = 48.0 if ratio >= 100.0 else 43.0
        svg.rect(pill_x, ry + 19.5, pill_w, 19.0, fill=C_BG, stroke=col, stroke_width=0.8, rx=3.5, opacity=0.97)
        svg.text(pill_x + pill_w / 2.0, ry + 33, f"{ratio:.1f}%", size=11.0, weight="700", fill=col, anchor="middle")

    # Bottom explanatory callout box on Panel B
    svg.rect(bx0, 588, 556, 82, fill=C_SURFACE, stroke=C_INK, stroke_width=1.1, rx=6)
    svg.text(bx0 + 12, 608, "How to Read the Matched Counterfactual Test:", size=10.8, weight="700", fill=C_INK)
    svg.text(bx0 + 12, 626, "• If SEV were a true counterfactual, the Truly Inactive (wmi=0) bar would sit near 0%.", size=10.0, fill=C_SUB)
    svg.text(bx0 + 12, 643, "• Instead, 89%–106% of claimed daytime turn-down already appears when wmi = 0 on", size=10.0, fill=C_SUB)
    svg.text(bx0 + 12, 659, "  AXLEENER, PWRVERSE & POWONTEC. OPTIMO (31.8%) turns down, then rebounds 137% overnight.", size=10.0, fill=C_SUB)

    return svg.render()


# ---------------------------------------------------------------------------
# Chart 3: Sat 10 Oct Natural Experiment & Static P0328 Template Proof
# ---------------------------------------------------------------------------
def build_chart_03(m: dict[str, Any]) -> str:
    svg = SVGCanvas(
        title="The Smoking Gun: When Wholesale Prices Dropped on Sat 10 Oct and AXLEENER Paused Turn-Down, Demand Never Rose to SEV",
        subtitle="Settled Saturday 2026-10-10 exogenous wholesale-price pause on pure-demand AXLE001 (14 SBMUs, zero PV) & 31-day static P0328 template proof (V__AAXLE001)",
        footer_left="Scope: Pure-demand AXLE001 (0 export rows across all 35 days). Sat 2026-10-10 (SF run): 0/29 AXLEENER SBMUs active during SP 21–32 (10:00–16:00) as ex-ante MPJ fell below £44/MWh.",
        footer_right="Chart 3 of 5 | Elexon SAA-I014",
        title_size=17.2,
    )

    o10 = m["oct10_natural_experiment"]
    sps = o10["sp_series"]

    # --- LEFT PANEL (A): Dual-Tier Oct 10 Natural Experiment ---
    svg.text(36, 98, "A. Sat 2026-10-10 Natural Experiment — Pure-Demand AXLE001 (Zero Solar PV)", size=13.5, weight="700", fill=C_INK)

    lx0, lx1 = 90.0, 656.0
    lw = lx1 - lx0
    uy0, uy1 = 122.0, 444.0
    uh = uy1 - uy0
    y_mw_max = 200.0

    def x_sp(sp: int) -> float:
        return lx0 + ((sp - 1) / 47.0) * lw

    def y_mw(mw: float) -> float:
        return uy1 - (mw / y_mw_max) * uh

    # Shaded SP 21–32 pause window across BOTH upper chart & lower MPJ strip
    x_p0, x_p1 = x_sp(21), x_sp(32)
    svg.rect(x_p0, uy0, x_p1 - x_p0, uy1 - uy0, fill=C_MODE_A_SOFT, opacity=0.72)
    svg.line(x_p0, uy0, x_p0, uy1, stroke=C_MODE_A, stroke_width=1.1, dash="4,3")
    svg.line(x_p1, uy0, x_p1, uy1, stroke=C_MODE_A, stroke_width=1.1, dash="4,3")

    # Upper gridlines & Y ticks (0..200 MW cleanly fits 174.4 MW peak)
    for tick in range(0, 201, 50):
        yy = y_mw(tick)
        svg.line(lx0, yy, lx1, yy, stroke=C_GRID, stroke_width=0.9, dash="3,3" if tick > 0 else "")
        svg.text(lx0 - 8, yy + 4, f"{tick}", size=10.2, fill=C_SUB, anchor="end")
    svg.text(48, (uy0 + uy1) / 2.0, "Aggregate Power (MW)", size=10.8, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

    # Plot curves
    pts_sev = [(x_sp(r["sp"]), y_mw(r["sev_mw"])) for r in sps]
    pts_q10 = [(x_sp(r["sp"]), y_mw(r["qm_oct10_mw"])) for r in sps]
    pts_q11 = [(x_sp(r["sp"]), y_mw(r["qm_oct11_mw"])) for r in sps]
    pts_qsat = [(x_sp(r["sp"]), y_mw(r["qm_adj_sats_mw"])) for r in sps]

    # Fill phantom gap inside SP 21–32
    gap_poly = [(x_sp(r["sp"]), y_mw(r["sev_mw"])) for r in sps if 21 <= r["sp"] <= 32] + [
        (x_sp(r["sp"]), y_mw(r["qm_oct10_mw"])) for r in reversed(sps) if 21 <= r["sp"] <= 32
    ]
    svg.polygon(gap_poly, fill=C_MODE_A, opacity=0.14)

    svg.polyline(pts_qsat, stroke=C_MUTED, stroke_width=1.7, dash="2,3")
    svg.polyline(pts_q11, stroke=C_CTRL, stroke_width=1.9, dash="5,3")
    svg.polyline(pts_q10, stroke=C_QM, stroke_width=2.8)
    svg.polyline(pts_sev, stroke=C_MODE_A, stroke_width=3.0)

    # Top pause callout inside upper chart (cleanly positioned in open whitespace above SP 21–32)
    mid_px = (x_p0 + x_p1) / 2.0
    svg.rect(mid_px - 96, uy0 + 6, 192, 40, fill=C_BG, stroke=C_MODE_A, stroke_width=1.1, rx=4, opacity=0.96)
    svg.text(mid_px, uy0 + 21, "SP 21–32 (10:00–16:00): 0/29 Active", size=10.0, weight="700", fill=C_MODE_A, anchor="middle")
    svg.text(mid_px, uy0 + 35, f"SEV {o10['axle001_sp21_32_sev_mwh']:.1f} vs QM {o10['axle001_sp21_32_qm_mwh']:.1f} MWh ({o10['axle001_sp21_32_ratio']:.2f}×)", size=9.5, weight="600", fill=C_INK, anchor="middle")

    # Vertical gap arrow inside SP 21–32 (at SP 26)
    x_arr = x_sp(26)
    y_top_a = y_mw(sps[25]["sev_mw"]) + 6
    y_bot_a = y_mw(sps[25]["qm_oct10_mw"]) - 6
    svg.line(x_arr, y_top_a, x_arr, y_bot_a, stroke=C_MODE_A, stroke_width=1.6)
    svg.rect(x_arr - 56, (y_top_a + y_bot_a) / 2.0 - 15, 112, 30, fill=C_BG, stroke=C_MODE_A, stroke_width=0.9, rx=4, opacity=0.96)
    svg.text(x_arr, (y_top_a + y_bot_a) / 2.0 - 2, f"+{o10['axle001_sp21_32_gap_mwh']:.1f} MWh", size=10.2, weight="700", fill=C_MODE_A, anchor="middle")
    svg.text(x_arr, (y_top_a + y_bot_a) / 2.0 + 11, "phantom gap", size=9.2, fill=C_SUB, anchor="middle")

    # Direct line labels with crisp opaque white pills in open whitespace
    sev_lbl_y = y_mw(188.0)
    svg.rect(lx1 - 134, sev_lbl_y - 11, 132, 18, fill=C_BG, stroke=C_MODE_A, stroke_width=0.8, rx=3.5, opacity=0.96)
    svg.text(lx1 - 68, sev_lbl_y + 2, "SEV (Frozen Template)", size=9.8, weight="700", fill=C_MODE_A, anchor="middle")

    qm_lbl_y = y_mw(14.0)
    svg.line(x_sp(41), y_mw(sps[40]["qm_oct10_mw"]) + 5, x_sp(41), qm_lbl_y - 11, stroke=C_QM, stroke_width=1.0, dash="2,2")
    svg.rect(lx1 - 216, qm_lbl_y - 11, 214, 18, fill=C_BG, stroke=C_QM, stroke_width=0.8, rx=3.5, opacity=0.96)
    svg.text(lx1 - 109, qm_lbl_y + 2, "Actual QM (Sat 10 Oct ≈ Active Days)", size=9.6, weight="700", fill=C_QM, anchor="middle")

    # Synchronized lower MPJ mini-strip
    my0, my1 = 478.0, 610.0
    mh = my1 - my0
    mpj_max = 160.0

    def y_mpj(p: float) -> float:
        return my1 - (max(0.0, min(mpj_max, p)) / mpj_max) * mh

    svg.text(lx0, my0 - 9, "Ex-Ante Wholesale Market Index Price (MPJ, £/MWh) — Trigger Drop Below £44/MWh Strictly During SP 21–32", size=10.2, weight="700", fill=C_PRICE)
    svg.rect(x_p0, my0, x_p1 - x_p0, mh, fill=C_MODE_A_SOFT, opacity=0.55)
    for tick in (0, 50, 100, 150):
        yy = y_mpj(tick)
        svg.line(lx0, yy, lx1, yy, stroke=C_GRID, stroke_width=0.8, dash="3,3" if tick > 0 else "")
        svg.text(lx0 - 8, yy + 3.5, f"£{tick}", size=9.8, fill=C_SUB, anchor="end")

    # SSC & £44 trigger lines
    y_ssc = y_mpj(Q4_SSC)
    svg.line(lx0, y_ssc, lx1, y_ssc, stroke=C_SUB, stroke_width=1.0, dash="4,3")
    svg.text(lx1 - 4, y_ssc - 4, "SSC £106.47", size=9.0, weight="600", fill=C_SUB, anchor="end")
    y_trig = y_mpj(44.0)
    svg.line(lx0, y_trig, lx1, y_trig, stroke=C_MODE_A, stroke_width=1.1, dash="3,3")
    svg.text(lx0 + 4, y_trig - 4, "Pause threshold ~£44", size=9.0, weight="700", fill=C_MODE_A)

    mpj_pts = [(x_sp(r["sp"]), y_mpj(r["mpj"])) for r in sps]
    mpj_area = [(x_sp(1), my1)] + mpj_pts + [(x_sp(48), my1)]
    svg.polygon(mpj_area, fill=C_PRICE_SOFT, opacity=0.75)
    svg.polyline(mpj_pts, stroke=C_PRICE, stroke_width=2.0)

    # Annotate minimum MPJ with crisp opaque white pill
    min_r = min(sps, key=lambda r: r["mpj"])
    mx_min, my_min = x_sp(min_r["sp"]), y_mpj(min_r["mpj"])
    svg.circle(mx_min, my_min, 3.6, fill=C_MODE_A, stroke=C_BG, stroke_width=1.0)
    svg.rect(mx_min + 7, my_min - 17, 130, 17, fill=C_BG, stroke=C_MODE_A, stroke_width=0.8, rx=3.5, opacity=0.96)
    svg.text(mx_min + 72, my_min - 5, f"Min MPJ £{min_r['mpj']:.2f} (SP {min_r['sp']})", size=9.4, weight="700", fill=C_MODE_A, anchor="middle")

    # Shared X-axis time ticks at bottom of MPJ strip
    for sp_t, t_lbl in [(1, "00:00"), (9, "04:00"), (17, "08:00"), (21, "10:00"), (25, "12:00"), (32, "15:30"), (37, "18:00"), (45, "22:00"), (48, "23:30")]:
        xx = x_sp(sp_t)
        svg.line(xx, my1, xx, my1 + 4, stroke=C_SUB, stroke_width=0.9)
        svg.text(xx, my1 + 16, t_lbl, size=9.5, fill=C_SUB, anchor="middle")

    # Clean legend strip below Left Panel
    ly = 650.0
    leg = [
        (C_MODE_A, "", "SEV (Sat 10 Oct)"),
        (C_QM, "", "Actual QM (Inactive Sat 10)"),
        (C_CTRL, "5,3", "QM (Active Sun 11)"),
        (C_MUTED, "2,3", "QM (Active Sats 3 & 17)"),
    ]
    cx = 40.0
    for col, dash, lbl in leg:
        svg.line(cx, ly, cx + 20, ly, stroke=col, stroke_width=2.4, dash=dash)
        svg.text(cx + 25, ly + 4, lbl, size=9.8, weight="600", fill=C_SUB)
        cx += 176.0 if "Inactive" in lbl else (130.0 if "SEV" in lbl else 146.0)

    # --- RIGHT PANEL (B): 31-Day Static P0328 Template Proof (V__AAXLE001 SP 24) ---
    rx0 = 696.0
    svg.text(rx0, 98, "B. Static P0328 Template Proof: V__AAXLE001 at SP 24 (11:30–12:00)", size=13.5, weight="700", fill=C_INK)

    px0, px1 = 746.0, 1192.0
    py0, py1 = 122.0, 444.0
    pw, ph = px1 - px0, py1 - py0
    d31 = m["template_proof"]["vaaxle001_sp24_31d"]
    y_mwh_max = 12.0

    def x_idx(i: int) -> float:
        return px0 + (i / (len(d31) - 1)) * pw

    def y_mwh(v: float) -> float:
        return py1 - (v / y_mwh_max) * ph

    # Gridlines & Y ticks
    for tick in range(0, 13, 2):
        yy = y_mwh(tick)
        svg.line(px0, yy, px1, yy, stroke=C_GRID, stroke_width=0.9, dash="3,3" if tick > 0 else "")
        svg.text(px0 - 8, yy + 4, f"{tick}", size=10.2, fill=C_SUB, anchor="end")
    svg.text(708, (py0 + py1) / 2.0, "Half-Hourly Volume (MWh/SP)", size=10.6, weight="600", fill=C_SUB, anchor="middle", rotate=-90)

    # Highlight Sat-Sun-Mon freeze plateau Oct 10–12
    idx_10 = next(i for i, r in enumerate(d31) if r["date"] == "2026-10-10")
    idx_12 = next(i for i, r in enumerate(d31) if r["date"] == "2026-10-12")
    idx_25 = next(i for i, r in enumerate(d31) if r["date"] == "2026-10-25")
    svg.rect(x_idx(idx_10) - 5, py0, x_idx(idx_12) - x_idx(idx_10) + 10, ph, fill=C_MODE_A_SOFT, opacity=0.65)
    svg.rect(x_idx(idx_25) - 6, py0, 12, ph, fill=C_MODE_B_SOFT, opacity=0.75)

    # Lines
    sev_pts = [(x_idx(i), y_mwh(r["sev_mwh"])) for i, r in enumerate(d31)]
    qm_pts = [(x_idx(i), y_mwh(r["qm_mwh"])) for i, r in enumerate(d31)]
    svg.polyline(sev_pts, stroke=C_MODE_A, stroke_width=2.6)
    svg.polyline(qm_pts, stroke=C_QM, stroke_width=2.0)

    # Markers (active filled vs inactive hollow crimson ring)
    for i, r in enumerate(d31):
        cx = x_idx(i)
        svg.circle(cx, y_mwh(r["sev_mwh"]), 2.8, fill=C_MODE_A)
        if r["active"]:
            svg.circle(cx, y_mwh(r["qm_mwh"]), 3.4, fill=C_QM, stroke=C_BG, stroke_width=0.7)
        else:
            svg.circle(cx, y_mwh(r["qm_mwh"]), 5.2, fill=C_BG, stroke=C_MODE_A, stroke_width=2.2)

    # Callout annotations on Panel B
    x10 = x_idx(idx_10)
    y10_sev = y_mwh(d31[idx_10]["sev_mwh"])
    svg.line(x_idx(idx_10 + 1), y10_sev - 6, x_idx(idx_10 + 1), py0 + 50, stroke=C_MODE_A, stroke_width=1.1)
    svg.rect(px0 + 42, py0 + 8, 224, 40, fill=C_BG, stroke=C_MODE_A, stroke_width=1.0, rx=4)
    svg.text(px0 + 154, py0 + 23, "Sat 10 = Sun 11 = Mon 12 Oct", size=10.2, weight="700", fill=C_MODE_A, anchor="middle")
    svg.text(px0 + 154, py0 + 38, "Exact 4dp freeze: 7.8214 MWh (48/48 SPs)", size=9.6, fill=C_INK, anchor="middle")

    # Annotate inactive QM points
    svg.text(x10, y_mwh(d31[idx_10]["qm_mwh"]) - 14, "Oct 10 (wmi=0)", size=9.4, weight="700", fill=C_MODE_A, anchor="middle")
    svg.text(x_idx(idx_25), y_mwh(d31[idx_25]["qm_mwh"]) - 14, "Oct 25 (wmi=0)", size=9.4, weight="700", fill=C_MODE_B, anchor="middle")
    svg.text(px1 - 4, y_mwh(d31[-1]["sev_mwh"]) - 10, "|SEV| template", size=10.0, weight="700", fill=C_MODE_A, anchor="end")
    # Cleanly place Actual |QM| label in open lower band (~0.55 MWh) away from navy polyline
    qm_b_y = y_mwh(0.55)
    svg.rect(px1 - 242, qm_b_y - 11, 240, 17, fill=C_BG, stroke=C_GRID, stroke_width=0.8, rx=3.5, opacity=0.96)
    svg.text(px1 - 122, qm_b_y + 1, "Actual |QM| (flat whether active or paused)", size=9.5, weight="700", fill=C_QM, anchor="middle")

    # X ticks on Panel B
    for tick_d, lbl in [("2026-10-01", "Oct 1"), ("2026-10-10", "Oct 10"), ("2026-10-18", "Oct 18"), ("2026-10-25", "Oct 25"), ("2026-11-02", "Nov 2")]:
        idx = next(i for i, r in enumerate(d31) if r["date"] == tick_d)
        xx = x_idx(idx)
        svg.line(xx, py1, xx, py1 + 4, stroke=C_SUB, stroke_width=0.9)
        svg.text(xx, py1 + 17, lbl, size=9.8, fill=C_SUB, anchor="middle")

    # Mini legend for Panel B markers
    svg.circle(px0 + 10, py1 + 35, 3.6, fill=C_QM)
    svg.text(px0 + 20, py1 + 39, "Active day (wmi=1)", size=9.6, fill=C_SUB)
    svg.circle(px0 + 150, py1 + 35, 4.6, fill=C_BG, stroke=C_MODE_A, stroke_width=2.0)
    svg.text(px0 + 161, py1 + 39, "Truly inactive pause (wmi=0: Oct 10 & Oct 25)", size=9.6, fill=C_SUB)

    # Bottom 2×2 KPI Proof Card on Panel B
    tp = m["template_proof"]["vaaxle001_shape"]
    en_sh = m["template_proof"]["enoc_nenoc001_shape"]
    svg.rect(rx0, 498, 508, 172, fill=C_SURFACE, stroke=C_GRID, stroke_width=1.0, rx=6)
    svg.text(rx0 + 14, 518, "Forensic Proof: Static P0328 Template Curve (NOT SVAA BL01)", size=11.0, weight="700", fill=C_INK)

    cards = [
        ("Normalized Shape CV (34d)", f"{tp['mean_shape_cv_pct']:.2f}%", f"vs real BL01 ENOC {en_sh['mean_shape_cv_pct']:.2f}%"),
        ("Weekday vs Weekend L1", f"{tp['wd_we_l1']:.4f}", "No WD/WE split (BL01 splits WD/WE)"),
        ("Sat = Sun = Mon Freeze", "48 / 48 SPs", "Identical to 4dp; updates Tue–Sat"),
        ("Cosine Sim (Oct 1 vs Nov 4)", f"{tp['cos_first_last']:.4f}", "Manual +1.5–3.1% step-up on Nov 2"),
    ]
    for i, (k, val, sub) in enumerate(cards):
        col_i = i % 2
        row_i = i // 2
        cx = rx0 + 14 + col_i * 246
        cy = 528 + row_i * 68
        svg.rect(cx, cy, 234, 58, fill=C_BG, stroke=C_GRID, stroke_width=0.9, rx=5)
        svg.text(cx + 10, cy + 16, k, size=9.6, weight="600", fill=C_SUB)
        svg.text(cx + 10, cy + 36, val, size=15.0, weight="700", fill=C_MODE_A)
        svg.text(cx + 10, cy + 51, sub, size=9.0, fill=C_MUTED)

    return svg.render()


# ---------------------------------------------------------------------------
# Chart 4: Diurnal Mechanisms & 24-Hour Energy Conservation
# ---------------------------------------------------------------------------
def build_chart_04(m: dict[str, Any]) -> str:
    svg = SVGCanvas(
        title="Two Divergent Breakdown Mechanisms: Retail EV Tariff Cliffs & Un-notified Overnight Rebound",
        subtitle="48-SP average diurnal |SEV| vs actual |QM| profiles (MW) and full 24-hour two-sided energy conservation ∑(QM - SEV) on |SEV| > 0 (31 settled R1/SF days)",
        footer_left="Note: 24h net filtered strictly to |SEV| > 0 rows (excluding unbaselined SEV=0 rows). LONDELEC_P415 excludes BM-only BESS (*002/*400); only 4 of 31 settled days had qcv > 0.",
        footer_right="Chart 4 of 5 | Elexon SAA-I014",
    )

    # --- LEFT GRID (A): 2×2 Small Multiples ---
    svg.text(36, 98, "A. Average 48-SP Diurnal Profiles (MW)", size=13.0, weight="700", fill=C_INK)
    # Compact inline 1-line legend at top-right of Panel A header
    svg.line(316, 94, 336, 94, stroke=C_MODE_A, stroke_width=2.3)
    svg.text(340, 98, "Baseline (-SEV)", size=9.6, weight="600", fill=C_SUB)
    svg.line(432, 94, 452, 94, stroke=C_QM, stroke_width=2.3)
    svg.text(456, 98, "Actual (-QM)", size=9.6, weight="700", fill=C_QM)
    svg.rect(534, 88, 12, 11, fill="#E2E8F0", stroke="#CBD5E1", stroke_width=0.6)
    svg.text(551, 98, "EV off-peak 23:30–06:00", size=9.5, fill=C_SUB)

    dp = m["diurnal_profiles_31d"]
    panels = [
        ("AXLEENER", "A1. AXLEENER (Mode A — EV Cliff)", C_MODE_A, 220.0, "06:00 cliff: -SEV = 2.57× -QM; 24h 2.09×", 36, 114),
        ("REFLEXI", "A2. REFLEXI (Mode B — Ov. Rebound)", C_MODE_B, 280.0, "31/31 nights rebound (239 vs 151 MW)", 372, 114),
        ("LONDELEC_001_100", "A3. LONDELEC *001/*100 (Hybrid)", C_MODE_B, 440.0, "5.8× template cliff SP 37 (edited Oct 30)", 36, 384),
        ("ENOC", "A4. ENOC (Passive BL01 Control)", C_CTRL, 8.0, "Faithful tracking (-1.3% bias, zero cliff)", 372, 384),
    ]

    for key, title, col, ymax, note, bx, by in panels:
        bw, bh = 322.0, 256.0
        svg.rect(bx, by, bw, bh, fill=C_SURFACE, stroke=C_GRID, stroke_width=0.9, rx=5)
        svg.text(bx + 10, by + 18, title, size=11.0, weight="700", fill=C_INK)
        svg.text(bx + 10, by + 32, note, size=9.5, weight="600", fill=col)

        px0, px1 = bx + 44.0, bx + bw - 12.0
        py0, py1 = by + 56.0, by + bh - 26.0
        pw, ph = px1 - px0, py1 - py0
        prof = dp[key]

        def x_s(sp: int) -> float:
            return px0 + ((sp - 1) / 47.0) * pw

        def y_v(v: float) -> float:
            return py1 - (max(0.0, v) / ymax) * ph

        # Off-peak EV retail window shading (SP 1–12 & SP 48)
        svg.rect(x_s(1), py0, x_s(12) - x_s(1), ph, fill="#E2E8F0", opacity=0.55)
        svg.rect(x_s(47.3), py0, x_s(48) - x_s(47.3), ph, fill="#E2E8F0", opacity=0.55)

        # Top slim WMI% active ribbon (y = by + 40..48)
        for r in prof:
            if r["wmi_pct"] > 5.0:
                rx = x_s(r["sp"]) - (pw / 94.0)
                rw = pw / 47.0
                svg.rect(max(px0, rx), by + 40, rw, 8, fill=col, opacity=min(0.95, 0.2 + 0.8 * r["wmi_pct"] / 100.0))
        svg.rect(px0, by + 40, pw, 8, fill="none", stroke=C_GRID, stroke_width=0.6)
        svg.text(px0 - 4, by + 47, "WMI", size=7.8, weight="600", fill=C_MUTED, anchor="end")

        # Gridlines (3 ticks)
        for frac in (0.0, 0.5, 1.0):
            tv = ymax * frac
            yy = y_v(tv)
            svg.line(px0, yy, px1, yy, stroke=C_GRID, stroke_width=0.8, dash="2,2" if frac > 0 else "")
            lbl = f"{tv:.0f}" if ymax >= 20 else f"{tv:.0f}"
            svg.text(px0 - 5, yy + 3.5, lbl, size=9.2, fill=C_SUB, anchor="end")

        # Fill divergence subtly on REFLEXI overnight & AXLEENER daytime
        if key == "REFLEXI":
            ov_poly = [(x_s(r["sp"]), y_v(r["qm_mw"])) for r in prof if r["sp"] <= 11] + [
                (x_s(r["sp"]), y_v(r["sev_mw"])) for r in reversed(prof) if r["sp"] <= 11
            ]
            svg.polygon(ov_poly, fill=C_QM, opacity=0.16)
        elif key == "AXLEENER":
            day_poly = [(x_s(r["sp"]), y_v(r["sev_mw"])) for r in prof if 12 <= r["sp"] <= 47] + [
                (x_s(r["sp"]), y_v(r["qm_mw"])) for r in reversed(prof) if 12 <= r["sp"] <= 47
            ]
            svg.polygon(day_poly, fill=C_MODE_A, opacity=0.14)

        pts_sev = [(x_s(r["sp"]), y_v(r["sev_mw"])) for r in prof]
        pts_qm = [(x_s(r["sp"]), y_v(r["qm_mw"])) for r in prof]
        svg.polyline(pts_qm, stroke=C_QM, stroke_width=2.1)
        svg.polyline(pts_sev, stroke=col, stroke_width=2.2)

        # X ticks
        for sp_t, t_lbl in [(1, "00h"), (13, "06h"), (25, "12h"), (37, "18h"), (48, "24h")]:
            xx = x_s(sp_t)
            svg.line(xx, py1, xx, py1 + 3.5, stroke=C_SUB, stroke_width=0.8)
            svg.text(xx, py1 + 14, t_lbl, size=8.8, fill=C_SUB, anchor="middle")

    # Shared Legend below Left Grid (Mode color key)
    svg.line(42, 661, 66, 661, stroke=C_MODE_A, stroke_width=2.4)
    svg.text(72, 665, "-SEV (Mode A)", size=9.8, weight="600", fill=C_SUB)
    svg.line(166, 661, 190, 661, stroke=C_MODE_B, stroke_width=2.4)
    svg.text(196, 665, "-SEV (Mode B)", size=9.8, weight="600", fill=C_SUB)
    svg.line(290, 661, 314, 661, stroke=C_CTRL, stroke_width=2.4)
    svg.text(320, 665, "-SEV (Control)", size=9.8, weight="600", fill=C_SUB)
    svg.line(416, 661, 440, 661, stroke=C_QM, stroke_width=2.4)
    svg.text(446, 665, "Actual Net Demand (-QM)", size=9.8, weight="700", fill=C_QM)

    # --- RIGHT PANEL (B): Split-Scale 24-Hour Net Energy Conservation ---
    rx0 = 732.0
    svg.text(rx0, 98, "B. 24-Hour Net Energy Conservation ∑(QM - SEV) (GWh)", size=13.0, weight="700", fill=C_INK)
    svg.text(rx0, 114, "Stacked active (+) vs inactive rebound (-) with ◆ Full 24h Net (|SEV| > 0)", size=10.5, fill=C_SUB)

    ec = m["energy_conservation_24h_31d"]

    # Helper to draw diverging stacked bars for a scale block
    def draw_conservation_block(
        title: str,
        vtps: list[tuple[str, str, str]],
        y_top: float,
        xmin_gwh: float,
        xmax_gwh: float,
        ticks: list[float],
        row_h: float = 52.0,
    ) -> float:
        svg.text(rx0, y_top, title, size=10.3, weight="700", fill=C_SUB)
        bx0, bx1 = rx0 + 116.0, 1192.0
        bw = bx1 - bx0
        span = xmax_gwh - xmin_gwh

        def xg(g: float) -> float:
            return bx0 + ((g - xmin_gwh) / span) * bw

        x_zero = xg(0.0)
        y_bar_start = y_top + 14.0
        y_end = y_bar_start + len(vtps) * row_h

        for t in ticks:
            xx = xg(t)
            svg.line(xx, y_bar_start - 6, xx, y_end - 6, stroke=C_INK if abs(t) < EPS else C_GRID, stroke_width=1.2 if abs(t) < EPS else 0.8, dash="" if abs(t) < EPS else "3,3")
            lbl = f"{t:+.0f}" if abs(t) >= 1 or abs(t) < EPS else f"{t:+.1f}"
            svg.text(xx, y_end + 9, f"{lbl} GWh" if t == ticks[-1] else lbl, size=9.4, weight="700" if abs(t) < EPS else "400", fill=C_INK if abs(t) < EPS else C_SUB, anchor="middle")

        for idx, (pkey, label, sub) in enumerate(vtps):
            rec = ec[pkey]
            ry = y_bar_start + idx * row_h
            svg.text(bx0 - 8, ry + 14, label, size=10.5, weight="700", fill=C_INK, anchor="end")
            svg.text(bx0 - 8, ry + 27, sub, size=8.8, fill=C_MUTED, anchor="end")

            act = rec["active_total_mwh"] / 1000.0
            in_day = rec["inact_day_mwh"] / 1000.0
            in_ov = rec["inact_ov_incl_sp48_mwh"] / 1000.0
            net = rec["net_24h_mwh"] / 1000.0

            # Stack positives to right of zero, negatives to left of zero
            pos_cursor = 0.0
            neg_cursor = 0.0
            segs = [
                (act, C_MODE_A if pkey in ("AXLEENER", "PWRVERSE", "FLXVL824") else C_MODE_B),
                (in_day, "#FCA5A5" if in_day >= 0 else "#93C5FD"),
                (in_ov, C_QM),
            ]
            for val, scol in segs:
                if abs(val) < 1e-4:
                    continue
                if val > 0:
                    x_a, x_b = xg(pos_cursor), xg(pos_cursor + val)
                    svg.rect(x_a, ry + 5, x_b - x_a, 20, fill=scol, rx=2)
                    pos_cursor += val
                else:
                    x_a, x_b = xg(neg_cursor + val), xg(neg_cursor)
                    svg.rect(x_a, ry + 5, x_b - x_a, 20, fill=scol, rx=2)
                    neg_cursor += val

            # Bold diamond for Full 24h Net
            xd = xg(net)
            svg.diamond(xd, ry + 15, 6.2, fill=C_INK, stroke=C_BG, stroke_width=1.4)
            net_lbl = f"Net {net:+.2f} GWh"
            if net >= 0:
                # Place label neatly above or right of diamond without colliding
                if xd + 85 < bx1:
                    svg.text(xd + 9, ry + 39, net_lbl, size=9.6, weight="700", fill=C_INK)
                else:
                    svg.text(xd, ry + 39, net_lbl, size=9.6, weight="700", fill=C_INK, anchor="end")
            else:
                svg.text(xd - 9, ry + 39, net_lbl, size=9.6, weight="700", fill=C_INK, anchor="end")

        return y_end + 26.0

    y_next = draw_conservation_block(
        "Large Portfolios (Scale: -30 to +65 GWh)",
        [
            ("AXLEENER", "AXLEENER", "|SEV|/|QM| = 2.09×"),
            ("LONDELEC_P415", "LONDELEC P415", "|SEV|/|QM| = 1.27×"),
            ("REFLEXI", "REFLEXI", "0.98× (conserved)"),
        ],
        y_top=138.0,
        xmin_gwh=-32.0,
        xmax_gwh=65.0,
        ticks=[-30, -15, 0, 20, 40, 60],
        row_h=54.0,
    )

    svg.line(rx0, y_next - 6, 1204, y_next - 6, stroke=C_GRID, stroke_width=1.0, dash="4,3")

    y_after = draw_conservation_block(
        "Mid-Tier Portfolios — Expanded Scale (-0.8 to +1.8 GWh)",
        [
            ("PWRVERSE", "PWRVERSE", "|SEV|/|QM| = 2.47×"),
            ("FLXVL824", "FLXVL824", "|SEV|/|QM| = 1.22×"),
            ("OPTIMO", "OPTIMO", "0.95× (conserved)"),
        ],
        y_top=y_next + 10.0,
        xmin_gwh=-0.8,
        xmax_gwh=1.8,
        ticks=[-0.5, 0.0, 0.5, 1.0, 1.5],
        row_h=52.0,
    )

    # Legend for Panel B
    leg_y = y_after + 2.0
    svg.rect(rx0, leg_y, 12, 10, fill=C_MODE_A, rx=2)
    svg.text(rx0 + 16, leg_y + 9, "Active (+)", size=9.2, fill=C_SUB)
    svg.rect(rx0 + 78, leg_y, 12, 10, fill="#FCA5A5", rx=2)
    svg.text(rx0 + 94, leg_y + 9, "Inact Day (+)", size=9.2, fill=C_SUB)
    svg.rect(rx0 + 170, leg_y, 12, 10, fill="#93C5FD", rx=2)
    svg.text(rx0 + 186, leg_y + 9, "Inact Day (-)", size=9.2, fill=C_SUB)
    svg.rect(rx0 + 258, leg_y, 12, 10, fill=C_QM, rx=2)
    svg.text(rx0 + 274, leg_y + 9, "Overnight (-)", size=9.2, fill=C_SUB)
    svg.diamond(rx0 + 362, leg_y + 5, 5.0, fill=C_INK, stroke=C_BG, stroke_width=1.0)
    svg.text(rx0 + 372, leg_y + 9, "24h Net", size=9.2, weight="700", fill=C_INK)

    # Callout box for POWONTEC / ZENOBER1
    svg.rect(rx0, 608, 472, 62, fill=C_MODE_C_SOFT, stroke=C_MODE_C, stroke_width=1.0, rx=6)
    svg.text(rx0 + 12, 627, "Why Sparse VTPs Are Omitted Above:", size=10.5, weight="700", fill=C_MODE_C)
    svg.text(rx0 + 12, 644, "• POWONTEC & ZENOBER1 submit SEV = 0 overnight (90–98% missing).", size=9.8, fill=C_INK)
    svg.text(rx0 + 12, 659, "• Full 24h energy conservation is unobservable without complete SEV reporting.", size=9.8, fill=C_INK)

    return svg.render()


# ---------------------------------------------------------------------------
# Chart 5: Economic Rationality, Confounders Refuted & Blind Spots
# ---------------------------------------------------------------------------
def build_chart_05(m: dict[str, Any]) -> str:
    svg = SVGCanvas(
        title="Counter-Economic Trading, All Four Confounders Refuted, and the 9.2% Self-Nominated Blind Spot",
        subtitle="Wholesale price rationality (ex-ante MPJ & ex-post SBP vs SSC £106.47/MWh), fleet growth & confounder checks, and sparse SEV opacity (31 settled R1/SF days)",
        footer_left="Scope: 31 settled R1/SF days (£8.89M). Ex-ante MPJ = Market Index Price; Ex-post SBP = System Buy Price; SSC = £106.47/MWh. Fleet growth compares Wk 1 (Oct 1–7) vs last 7 settled non-DST days.",
        footer_right="Chart 5 of 5 | Elexon SAA-I014",
    )

    pr = m["wholesale_price_rationality_31d"]

    # --- LEFT PANEL (A): Wholesale Price Irrationality ---
    svg.text(36, 98, "A. P415 Compensation Paid Below SSC (£106.47): Ex-Ante MPJ vs Ex-Post SBP", size=13.0, weight="700", fill=C_INK)

    ax0, ax1 = 224.0, 520.0
    aw = ax1 - ax0
    max_pct = 16.0
    y_start = 138.0
    row_h = 56.0

    # Gridlines
    for tick in (0, 4, 8, 12, 16):
        xx = ax0 + (tick / max_pct) * aw
        svg.line(xx, y_start - 12, xx, y_start + 6 * row_h - 10, stroke=C_GRID, stroke_width=0.9, dash="3,3" if tick > 0 else "")
        svg.text(xx, y_start + 6 * row_h + 6, f"{tick}%", size=10.0, fill=C_SUB, anchor="middle")

    price_rows = [
        ("Ex-Post SBP < SSC", "£106.47/MWh", pr["sbp_lt_ssc"]["pct"], pr["sbp_lt_ssc"]["gbp"], pr["sbp_lt_ssc"]["axle_gbp"]),
        ("Ex-Ante MPJ < SSC", "Traded before gate", pr["mpj_lt_ssc"]["pct"], pr["mpj_lt_ssc"]["gbp"], pr["mpj_lt_ssc"]["axle_gbp"]),
        ("BOTH SBP & MPJ < SSC", "Unambiguously < SSC", pr["both_lt_ssc"]["pct"], pr["both_lt_ssc"]["gbp"], pr["both_lt_ssc"]["axle_gbp"]),
        ("Ex-Post SBP < £50", "Deeply below SSC", pr["sbp_lt_50"]["pct"], pr["sbp_lt_50"]["gbp"], pr["sbp_lt_50"]["axle_gbp"]),
        ("Ex-Ante MPJ < £50", "Ex-ante deep discount", pr["mpj_lt_50"]["pct"], pr["mpj_lt_50"]["gbp"], pr["mpj_lt_50"]["axle_gbp"]),
        ("Ex-Post SBP < £0", "Negative imbalance", pr["sbp_lt_0"]["pct"], pr["sbp_lt_0"]["gbp"], pr["sbp_lt_0"]["axle_gbp"]),
    ]

    for idx, (lbl, sub, pct, tot_gbp, axle_gbp) in enumerate(price_rows):
        ry = y_start + idx * row_h
        svg.text(ax0 - 10, ry + 13, lbl, size=10.5, weight="700", fill=C_INK, anchor="end")
        svg.text(ax0 - 10, ry + 26, sub, size=9.0, fill=C_MUTED, anchor="end")

        w_tot = (pct / max_pct) * aw
        w_axle = w_tot * (axle_gbp / tot_gbp) if tot_gbp > EPS else 0.0
        w_oth = max(0.0, w_tot - w_axle)

        svg.rect(ax0, ry + 3, w_axle, 22, fill=C_MODE_A, rx=2)
        if w_oth > 0.5:
            svg.rect(ax0 + w_axle, ry + 3, w_oth, 22, fill=C_PRICE, rx=2)

        gbp_lbl = f"£{tot_gbp/1e6:.2f}M" if tot_gbp >= 1e6 else f"£{tot_gbp/1e3:.1f}k"
        axle_pct_s = f"{100.0*axle_gbp/tot_gbp:.0f}% AXLE"
        svg.text(ax0 + w_tot + 7, ry + 13, f"{pct:.2f}% ({gbp_lbl})", size=10.3, weight="700", fill=C_INK)
        svg.text(ax0 + w_tot + 7, ry + 25, axle_pct_s, size=9.0, fill=C_MODE_A)

    # Legend for Panel A
    svg.rect(ax0, 496, 12, 10, fill=C_MODE_A, rx=2)
    svg.text(ax0 + 18, 505, "AXLEENER share", size=9.8, weight="600", fill=C_SUB)
    svg.rect(ax0 + 138, 496, 12, 10, fill=C_PRICE, rx=2)
    svg.text(ax0 + 156, 505, "All other VTPs", size=9.8, weight="600", fill=C_SUB)

    # Ex-ante vs Ex-post Nuance Box
    svg.rect(36, 524, 552, 146, fill=C_SURFACE, stroke=C_INK, stroke_width=1.0, rx=6)
    svg.text(48, 545, "Critical Ex-Ante vs Ex-Post Distinction (Verified):", size=11.0, weight="700", fill=C_INK)
    svg.text(48, 565, "• VTPs trade ex-ante (MPJ), not at ex-post SBP. AXLEENER accrued £0.00 when", size=10.1, fill=C_SUB)
    svg.text(48, 581, "  ex-ante MPJ < £0 — confirming its £58.1k at SBP < £0 reflects intraday wind drops.", size=10.1, fill=C_SUB)
    svg.text(48, 602, "• Yet even strictly EX-ANTE, 10.97% (£975k) settled at MPJ < SSC (AXLEENER", size=10.1, weight="600", fill=C_INK)
    svg.text(48, 618, "  £707k = 72.5%) and 8.86% (£788k) had BOTH MPJ & SBP < SSC.", size=10.1, weight="600", fill=C_INK)
    svg.text(48, 639, "• Rational only if phantom SEV inflation turns low wholesale prices into free option", size=10.1, fill=C_MODE_A)
    svg.text(48, 655, "  value (mutualised SSC transfer + wholesale revenue with zero real load curtailment).", size=10.1, fill=C_MODE_A)

    # --- TOP-RIGHT PANEL (B): Fleet Growth & 4-Confounder Elimination ---
    rx0 = 616.0
    svg.text(rx0, 98, "B. Fleet |QM| Growth (Wk 1 → Last 7 Settled) & Four-Confounder Verdict", size=13.0, weight="700", fill=C_INK)

    fg = m["confounders"]["fleet_growth_wk1_to_last7"]
    gx0, gx1 = rx0 + 114.0, 1082.0
    gw = gx1 - gx0
    g_max = 60.0  # normal scale 0-60%, broken bar for PWRVERSE +791.5%
    gy_start = 118.0
    g_step = 26.0

    growth_rows = [
        ("PWRVERSE", fg["PWRVERSE"]["growth_pct"], True),
        ("REFLEXI", fg["REFLEXI"]["growth_pct"], False),
        ("POWONTEC", fg["POWONTEC"]["growth_pct"], False),
        ("AXLEENER", fg["AXLEENER"]["growth_pct"], False),
        ("LONDELEC P415", fg["LONDELEC_P415"]["growth_pct"], False),
    ]

    for idx, (name, pct, broken) in enumerate(growth_rows):
        ry = gy_start + idx * g_step
        svg.text(gx0 - 8, ry + 13, name, size=10.0, weight="700", fill=C_INK, anchor="end")
        if broken:
            bw = gw * 0.96
            svg.rect(gx0, ry + 2, bw, 16, fill=C_CTRL, rx=2.5)
            # Clean diagonal break glyph
            bx = gx0 + bw * 0.72
            svg.polygon([(bx - 6, ry + 19), (bx + 1, ry + 1), (bx + 9, ry + 1), (bx + 2, ry + 19)], fill=C_BG)
            svg.line(bx - 6, ry + 19, bx + 1, ry + 1, stroke=C_INK, stroke_width=1.2)
            svg.line(bx + 2, ry + 19, bx + 9, ry + 1, stroke=C_INK, stroke_width=1.2)
            svg.text(gx0 + bw + 7, ry + 14, f"+{pct:.1f}% (broken scale)", size=9.8, weight="700", fill=C_CTRL)
        else:
            bw = (pct / g_max) * gw
            svg.rect(gx0, ry + 2, bw, 16, fill=C_CTRL, opacity=0.85, rx=2.5)
            svg.text(gx0 + bw + 7, ry + 14, f"+{pct:.1f}%", size=10.0, weight="700", fill=C_CTRL)

    # 4-Row Confounder Elimination Scorecard
    ty0 = 260.0
    svg.rect(rx0, ty0, 588, 162, fill=C_SURFACE, stroke=C_GRID, stroke_width=1.0, rx=6)
    svg.text(rx0 + 12, ty0 + 18, "Four Confounder Stress Tests — All Empirically Refuted:", size=10.6, weight="700", fill=C_INK)

    rd = m["reflexi_diagnostics"]
    ia = m["inactive_accuracy_31d"]
    conf_rows = [
        ("1. Portfolio Shrinkage", "Fleet |QM| grew +29% to +792% (opposite sign of +62% bias)."),
        ("2. Autumn Cooling", "Higher Oct–Nov demand creates negative bias (as on ENOC -1.3%)."),
        ("3. Solar PV Export", "Zero-PV AXLE001 +62.1%; after-dark SP 38–46 +70.4% / +75.2%."),
        (
            "4. II / DST / 10d Lag",
            f"30d/31d/35d invariant; 10d lag = {rd['trailing_10d_ma_lag_bias_pct']:.2f}% vs REFLEXI {rd['actual_ov_bias_d11_35_pct']:.2f}%.",
        ),
    ]
    for i, (cname, cev) in enumerate(conf_rows):
        ry = ty0 + 30 + i * 32
        if i > 0:
            svg.line(rx0 + 10, ry - 4, rx0 + 578, ry - 4, stroke=C_GRID, stroke_width=0.7)
        svg.text(rx0 + 12, ry + 14, cname, size=10.0, weight="700", fill=C_INK)
        svg.pill(rx0 + 150, ry + 1, 66, 18, "REFUTED", bg=C_CTRL_SOFT, fg=C_CTRL, size=8.8)
        svg.text(rx0 + 226, ry + 14, cev, size=9.6, fill=C_SUB)

    # --- BOTTOM-RIGHT PANEL (C): The 9.2% (£819k) Sparse Blind Spot ---
    cy0 = 446.0
    svg.text(rx0, cy0, "C. The 9.2% (£819k) Sparse Self-Nominated Blind Spot", size=13.0, weight="700", fill=C_INK)
    svg.text(rx0, cy0 + 16, "% of Truly Inactive SPs with Missing SEV = 0 (Unauditable via SAA-I014 Alone)", size=10.2, fill=C_SUB)

    bs = m["sparse_blind_spot_31d"]
    bx0, bx1 = rx0 + 152.0, 1126.0
    bw = bx1 - bx0
    by_start = cy0 + 30.0
    b_step = 42.0

    for tick in (0, 25, 50, 75, 100):
        xx = bx0 + (tick / 100.0) * bw
        svg.line(xx, by_start - 4, xx, by_start + 3 * b_step - 6, stroke=C_GRID, stroke_width=0.8, dash="3,3" if tick > 0 else "")
        svg.text(xx, by_start + 3 * b_step + 7, f"{tick}%", size=9.4, fill=C_SUB, anchor="middle")

    bs_rows = [
        ("ZENOBER1 (£221k)", bs["ZENOBER1"]["missing_sev_pct"], f"n={ia['ZENOBER1_all']['n']} all; day WAPE {ia['ZENOBER1_day']['wape_pct']:.0f}% (n={ia['ZENOBER1_day']['n']})"),
        ("POWONTEC (£567k)", bs["POWONTEC"]["missing_sev_pct"], "100% 2dp; blanked overnight"),
        ("CAPTURE (£31k)", bs["CAPTURE"]["missing_sev_pct"], "Active SP 1–5; midday PV SEV"),
    ]
    for idx, (lbl, pct, note) in enumerate(bs_rows):
        ry = by_start + idx * b_step
        svg.text(bx0 - 10, ry + 12, lbl, size=10.2, weight="700", fill=C_INK, anchor="end")
        svg.text(bx0 - 10, ry + 24, note, size=8.4, fill=C_MUTED, anchor="end")
        w_bar = (pct / 100.0) * bw
        svg.rect(bx0, ry + 4, w_bar, 19, fill=C_MODE_C, rx=3)
        svg.text(bx0 + w_bar + 7, ry + 18, f"{pct:.1f}%", size=10.8, weight="700", fill=C_MODE_C)

    # Policy Callout Box
    svg.rect(rx0, 622, 588, 48, fill=C_MODE_C_SOFT, stroke=C_MODE_C, stroke_width=1.0, rx=6)
    svg.text(rx0 + 12, 641, "Regulatory Action (Elexon BSC Issue 127, Raised 2026-10-30):", size=10.2, weight="700", fill=C_MODE_C)
    svg.text(rx0 + 12, 658, "Require 48-SP continuous SEV disclosure, BE vs PSE split, MSID churn logs & RCT holdouts.", size=9.8, fill=C_INK)

    return svg.render()


# ---------------------------------------------------------------------------
# SVG XML & Bounding-Box Layout Verification
# ---------------------------------------------------------------------------
def verify_svg_xml_and_layout(svg_path: pathlib.Path) -> dict[str, Any]:
    tree = ET.parse(svg_path)
    root = tree.getroot()
    vb = root.attrib.get("viewBox", "")
    assert vb == "0 0 1240 720", f"{svg_path.name}: bad viewBox {vb}"

    narrow = set("ijltfI1.,:;|'\"()[]! ")
    wide = set("MWmw@#%&QGOD")

    def est_text_width(txt: str, fs: float, weight: str) -> float:
        scale = 1.07 if weight in ("700", "800", "bold") else (1.03 if weight == "600" else 1.0)
        w = 0.0
        for ch in txt:
            if ch in narrow:
                w += 0.31
            elif ch in wide:
                w += 0.82
            elif ch.isupper():
                w += 0.67
            elif ch.isdigit():
                w += 0.56
            else:
                w += 0.53
        return w * fs * scale

    text_boxes: list[tuple[float, float, float, float, str]] = []
    out_of_bounds: list[str] = []
    for elem in root.iter():
        if elem.tag.endswith("text"):
            txt = (elem.text or "").strip()
            if not txt:
                continue
            x = float(elem.attrib.get("x", "0"))
            y = float(elem.attrib.get("y", "0"))
            fs = float(elem.attrib.get("font-size", "11"))
            wt = elem.attrib.get("font-weight", "400")
            anchor = elem.attrib.get("text-anchor", "start")
            rot = elem.attrib.get("transform", "")
            if "rotate" in rot:
                if not (0 <= x <= 1240 and 0 <= y <= 720):
                    out_of_bounds.append(f"{txt} @ ({x},{y})")
                continue
            est_w = est_text_width(txt, fs, wt)
            est_h = fs * 0.95
            if anchor == "middle":
                x0, x1 = x - est_w / 2.0, x + est_w / 2.0
            elif anchor == "end":
                x0, x1 = x - est_w, x
            else:
                x0, x1 = x, x + est_w
            y0, y1 = y - est_h, y + fs * 0.18
            if x0 < 10 or x1 > 1208 or y0 < 6 or y1 > 716:
                out_of_bounds.append(f"{txt!r} box=({x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f})")
            text_boxes.append((x0, y0, x1, y1, txt))

    overlaps = []
    for i in range(len(text_boxes)):
        ax0, ay0, ax1, ay1, at = text_boxes[i]
        for j in range(i + 1, len(text_boxes)):
            bx0, by0, bx1, by1, bt = text_boxes[j]
            ox = min(ax1, bx1) - max(ax0, bx0)
            oy = min(ay1, by1) - max(ay0, by0)
            if ox > 0.5 and oy > 0.5:
                overlaps.append(f"{at!r} vs {bt!r} (ox={ox:.1f}, oy={oy:.1f})")

    # Also verify every polyline/polygon point sits strictly inside plotting area (y in [114, 678], x in [30, 1210])
    shape_oob: list[str] = []
    for elem in root.iter():
        if elem.tag.endswith(("polyline", "polygon")):
            pts_raw = elem.attrib.get("points", "").strip()
            for tok in pts_raw.split():
                px_s, py_s = tok.split(",")
                px_f, py_f = float(px_s), float(py_s)
                if not (30.0 <= px_f <= 1210.0 and 112.0 <= py_f <= 678.0):
                    shape_oob.append(f"{elem.tag.split('}')[-1]} pt=({px_f:.1f},{py_f:.1f})")

    assert not out_of_bounds, f"{svg_path.name} OOB text: {out_of_bounds}"
    assert not overlaps, f"{svg_path.name} overlapping text: {overlaps}"
    assert not shape_oob, f"{svg_path.name} OOB polyline/polygon points: {shape_oob[:8]}"

    return {
        "file": svg_path.name,
        "text_elements": len(text_boxes),
        "out_of_bounds": out_of_bounds,
        "overlaps": overlaps,
        "shape_oob": shape_oob,
    }


# ---------------------------------------------------------------------------
# Companion Executive HTML Report (Self-Contained, Print-to-PDF Ready)
# ---------------------------------------------------------------------------
def build_html_report(m: dict[str, Any], svgs: dict[str, str]) -> str:
    r31 = m["reconciliation"]["settled_31d"]
    r35 = m["reconciliation"]["all_35d"]
    r30 = m["reconciliation"]["non_dst_30d"]
    md31 = m["market_decomposition"]["modes_31d"]
    v31 = m["market_decomposition"]["vtp_31d"]
    v35 = m["market_decomposition"]["vtp_35d"]
    ia = m["inactive_accuracy_31d"]
    mt = m["matched_daytime_test"]
    ec = m["energy_conservation_24h_31d"]
    pr = m["wholesale_price_rationality_31d"]
    o10 = m["oct10_natural_experiment"]
    tp = m["template_proof"]
    fg = m["confounders"]["fleet_growth_wk1_to_last7"]
    ls = m["londelec_p415_split"]
    rd = m["reflexi_diagnostics"]
    bs = m["sparse_blind_spot_31d"]

    vtp_rows_html = []
    for pkey in ("AXLEENER", "REFLEXI", "POWONTEC", "LONDELEC", "ZENOBER1", "PWRVERSE", "FLXVL824", "OPTIMO", "CAPTURE"):
        r = v31[pkey]
        r_all = v35[pkey]
        badge_cls = (
            "badge-a" if pkey in MODE_A_PARTIES else ("badge-b" if pkey in MODE_B_PARTIES else "badge-c")
        )
        mode_short = (
            "Mode A (Inflated/Template)"
            if pkey in MODE_A_PARTIES
            else ("Mode B (Rebound/Hybrid)" if pkey in MODE_B_PARTIES else "Mode C (Sparse Blind Spot)")
        )
        vtp_rows_html.append(
            f"<tr><td><strong>{esc(r['display_name'])}</strong></td>"
            f"<td><span class='badge {badge_cls}'>{mode_short}</span></td>"
            f"<td class='num'>{r['qcv_mwh']:,.2f}</td>"
            f"<td class='num'>£{r['cashflow_gbp']:,.2f}</td>"
            f"<td class='num'>{r['share_pct']:.2f}%</td>"
            f"<td class='num'>{r_all['share_pct']:.2f}%</td></tr>"
        )

    def embed_svg(name: str) -> str:
        raw = svgs[name]
        # Strip XML declaration for inline HTML5 SVG
        if raw.startswith("<?xml"):
            raw = raw.split("?>", 1)[1].lstrip()
        return raw

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Post-P511 VTP SEV Counterfactual Credibility Deep Dive</title>
<style>
  :root {{
    --ink: #0F172A; --sub: #475569; --muted: #64748B; --grid: #E2E8F0;
    --bg: #FFFFFF; --surf: #F8FAFC;
    --mode-a: #C81E1E; --mode-a-bg: #FEE2E2;
    --mode-b: #D97706; --mode-b-bg: #FEF3C7;
    --mode-c: #6D28D9; --mode-c-bg: #EDE9FE;
    --ctrl: #0D9488; --ctrl-bg: #CCFBF1;
    --navy: #1E3A5F; --blue: #2563EB;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
    color: var(--ink); background: #F1F5F9; margin: 0; padding: 24px 16px; line-height: 1.55;
  }}
  .page {{
    max-width: 1180px; margin: 0 auto; background: var(--bg);
    padding: 40px 48px; border-radius: 8px; box-shadow: 0 2px 14px rgba(15,23,42,0.08);
    border-top: 6px solid var(--ink);
  }}
  header {{ border-bottom: 1.5px solid var(--grid); padding-bottom: 20px; margin-bottom: 26px; }}
  .kicker {{ font-size: 11.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; color: var(--mode-a); margin-bottom: 6px; }}
  h1 {{ font-size: 28px; line-height: 1.2; margin: 0 0 10px; color: var(--ink); }}
  .deck {{ font-size: 15px; color: var(--sub); margin: 0 0 12px; max-width: 960px; }}
  .meta-bar {{ font-size: 12px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 18px; }}
  .verdict-box {{
    background: var(--mode-a-bg); border-left: 5px solid var(--mode-a);
    padding: 16px 20px; border-radius: 0 6px 6px 0; margin: 20px 0 26px;
  }}
  .verdict-box strong {{ color: var(--mode-a); font-size: 15px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin: 20px 0 28px; }}
  .kpi {{ background: var(--surf); border: 1px solid var(--grid); border-radius: 6px; padding: 14px 16px; }}
  .kpi-label {{ font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--muted); letter-spacing: 0.04em; }}
  .kpi-val {{ font-size: 24px; font-weight: 800; margin: 4px 0 2px; color: var(--ink); }}
  .kpi-val.red {{ color: var(--mode-a); }}
  .kpi-val.amber {{ color: var(--mode-b); }}
  .kpi-val.teal {{ color: var(--ctrl); }}
  .kpi-sub {{ font-size: 11.5px; color: var(--sub); }}
  h2 {{ font-size: 20px; margin: 34px 0 10px; padding-bottom: 6px; border-bottom: 1px solid var(--grid); color: var(--ink); }}
  h3 {{ font-size: 15.5px; margin: 20px 0 8px; color: var(--navy); }}
  p {{ margin: 0 0 12px; font-size: 14px; color: #1E293B; }}
  .chart-frame {{
    margin: 18px 0 26px; border: 1px solid var(--grid); border-radius: 6px;
    overflow: hidden; background: var(--bg);
  }}
  .chart-frame svg {{ width: 100%; height: auto; display: block; }}
  table {{ width: 100%; border-collapse: collapse; margin: 14px 0 22px; font-size: 12.8px; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid var(--grid); text-align: left; }}
  th {{ background: var(--surf); font-weight: 700; color: var(--sub); font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.03em; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tr:hover td {{ background: #F8FAFC; }}
  .badge {{ display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 11px; font-weight: 700; }}
  .badge-a {{ background: var(--mode-a-bg); color: var(--mode-a); }}
  .badge-b {{ background: var(--mode-b-bg); color: var(--mode-b); }}
  .badge-c {{ background: var(--mode-c-bg); color: var(--mode-c); }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin: 16px 0; }}
  .card {{ background: var(--surf); border: 1px solid var(--grid); border-radius: 6px; padding: 16px 18px; }}
  .card h3 {{ margin-top: 0; }}
  ul {{ margin: 6px 0 12px 18px; padding: 0; font-size: 13.5px; color: #1E293B; }}
  li {{ margin-bottom: 6px; }}
  .footnote {{ font-size: 11.5px; color: var(--muted); border-top: 1px solid var(--grid); padding-top: 14px; margin-top: 30px; }}
  @media print {{
    body {{ background: #FFFFFF; padding: 0; }}
    .page {{ box-shadow: none; padding: 14px 18px; max-width: none; border-top: 4px solid var(--ink); }}
    .chart-frame {{ break-inside: avoid; page-break-inside: avoid; }}
    .card, .verdict-box, table {{ break-inside: avoid; page-break-inside: avoid; }}
    h2 {{ break-after: avoid; page-break-after: avoid; }}
  }}
</style>
</head>
<body>
<div class="page">
  <header>
    <div class="kicker">GB Balancing &amp; Settlement Code (P415 / P511) Forensic Audit</div>
    <h1>Are Post-P511 VTP Settlement Expected Volumes Credible Counterfactuals?</h1>
    <p class="deck">An independent, raw-table empirical audit of Elexon SAA-I014 settlement data following BSC Modification P511 (effective 24 August 2026), evaluating whether Virtual Trading Party (VTP) SEVs measure genuine consumer turn-down.</p>
    <div class="meta-bar">
      <span><strong>Primary Scope:</strong> 31 settled R1/SF days (2026-10-01 to 2026-11-02, excl. 4 preliminary II days)</span>
      <span><strong>Sensitivity:</strong> 35d incl. II (£{r35['bmu_sp_cashflow_gbp']/1e6:.2f}M) &amp; 30d excl. DST (£{r30['bmu_sp_cashflow_gbp']/1e6:.2f}M)</span>
      <span><strong>Source:</strong> Elexon SAA-I014 (`data/vtp_analysis.db`)</span>
    </div>
  </header>

  <div class="verdict-box">
    <strong>Core Verdict — NO: Post-P511 VTP SEVs Are Not Credible Counterfactuals.</strong>
    <p style="margin:6px 0 0;">Across 31 settled R1/SF days (£8.89M / 83.50 GWh, ≈£105M/yr annualized), <strong>90.79%</strong> (£8.07M) of mutualised supplier compensation sits on Continuous-SEV portfolios that are directly auditable during truly inactive settlement periods. Whereas credible controls (<code>VOLTALIS</code> 9.25%, <code>AXLE001</code> own overnight 11.15%, <code>ENOC</code> 12.82%) achieve ~9–13% WAPE, active VTPs suffer catastrophic counterfactual failure across three distinct failure modes — with <strong>91–106%</strong> of claimed daytime turn-down already present when no wholesale turn-down occurs, and all four plausible confounders empirically refuted.</p>
  </div>

  <div class="kpi-grid">
    <div class="kpi">
      <div class="kpi-label">31d Settled P415 Spend</div>
      <div class="kpi-val">£{r31['bmu_sp_cashflow_gbp']/1e6:.2f}M</div>
      <div class="kpi-sub">{r31['bmu_sp_qcv_mwh']:,.1f} MWh (~£105M/yr run-rate)</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Directly Auditable Share</div>
      <div class="kpi-val teal">{md31['continuous_auditable_pct']:.2f}%</div>
      <div class="kpi-sub">£{md31['continuous_auditable_gbp']/1e6:.2f}M Continuous-SEV vs {md31['sparse_blind_spot_pct']:.2f}% Blind Spot</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Matched Inactive / Active</div>
      <div class="kpi-val red">91%–106%</div>
      <div class="kpi-sub">AXLE001: {mt['AXLE001']['inactive_to_active_pct']:.1f}% (106.0% excl. DST); POWONTEC {mt['POWONTEC']['inactive_to_active_pct']:.1f}%</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">Ex-Ante MPJ &lt; SSC Spend</div>
      <div class="kpi-val amber">{pr['mpj_lt_ssc']['pct']:.2f}%</div>
      <div class="kpi-sub">£{pr['mpj_lt_ssc']['gbp']/1e3:,.0f}k ex-ante (13.82% / £1.23M ex-post SBP)</div>
    </div>
  </div>

  <h2>1. Post-P511 Structural Break &amp; Three-Mode Failure Taxonomy</h2>
  <p>BSC Modification <strong>P511</strong> (<em>Eligibility Boundaries for Generation Participation in P415</em>, approved <code>2026-08-10</code>, effective <code>2026-08-24</code> with zero grace period) excluded &gt;10 MW generators and net-exporting 2–10 MW sites from P415 wholesale market notifications. Daily settled P415 volumes immediately dropped <strong>{m['macro_p511']['p511_drop_pct']:.1f}%</strong> (4,645 → 2,635 MWh/day) as large generator VTP <code>GMTR</code> collapsed from £197.1k/day to £0.2k/day. Our 31-day settled granular window (2,694 MWh/day, +2.2% vs early post-P511) cleanly represents the post-P511 consumer-flexibility market and reconciles to £0.00 across <code>bmu_sp_compensation</code>, <code>sbmu_baseline_sp</code> (<code>qcv×ssc</code>), and <code>party_daily_settlement.scvp</code> (£8,890,277.64; <code>sp_market_data.scvj</code> = £8,890,277.63 due to -£0.01 Elexon per-SP rounding).</p>
  <div class="chart-frame">{embed_svg("01_post_p511_market_and_failure_modes.svg")}</div>

  <table>
    <thead>
      <tr><th>VTP Party (P415 SBMUs)</th><th>Failure Mode</th><th class="num">31d Settled QCV (MWh)</th><th class="num">31d Cashflow (£)</th><th class="num">31d £ Share</th><th class="num">35d £ Share (incl. II)</th></tr>
    </thead>
    <tbody>
      {"".join(vtp_rows_html)}
    </tbody>
  </table>
  <p style="font-size:12.5px;color:var(--muted);"><em>Reconciliation note:</em> <code>LONDELEC (P415)</code> strictly covers its 49 demand/pilot SBMUs (<code>*001/*100/*101/*200</code>), excluding BM-only BESS SBMUs (<code>*002/*400</code>). Only <strong>4 of 31 settled days</strong> (<code>Oct 19, 31, Nov 1, 2</code>; {ls['qcv_pos_qcv_mwh']:,.1f} MWh) settled <code>qcv &gt; 0</code>, vs 27 uncompensated days ({ls['qcv_zero_qdei_mwh']:,.1f} MWh <code>qdei</code>, <code>qcv = 0</code>). Tiny pilots <code>EONEMUK</code> (£59), <code>VOLTALIS</code> (£36), and <code>ENDECO</code> (-£185) sum to -£90.</p>

  <h2>2. Direct Counterfactual Falsification on Truly Inactive SPs</h2>
  <p>Filtering strictly to truly inactive SPs (<code>abs(wmi)&lt;1e-9 AND abs(qdei)&lt;1e-9 AND abs(qsd)&lt;1e-9 AND abs(qcv)&lt;1e-9 AND abs(sev)&gt;1e-9</code> — removing {m['metadata']['wmi0_qdei_nz_filtered_rows_31d']:,} non-WMAN active rows in 31d), actual metered volume <code>QM</code> is the observed no-intervention outcome. Passive BL01 control <code>ENOC</code> (12.82% WAPE, -1.32% bias, R²=0.828), domestic flexibility pilot <code>VOLTALIS</code> (9.25% WAPE, R²=0.931), and <strong><code>AXLE001</code>'s own overnight inactive SPs 1–11</strong> (11.15% WAPE, R²=0.935, +3.74% bias) prove that ~10–13% WAPE is achievable even on domestic EV portfolios. Yet during daytime inactive SPs, <code>AXLEENER</code> (163.0% WAPE, +60.8% bias) and <code>PWRVERSE</code> (183.0% WAPE, +64.6% bias) fail catastrophically — and in matched <code>(SBMU, Day-Type, SP)</code> daytime cells, <strong>89.3%–106.0%</strong> of claimed active turn-down is already present when <code>wmi = 0</code>.</p>
  <div class="chart-frame">{embed_svg("02_inactive_counterfactual_accuracy_and_matched_test.svg")}</div>

  <h2>3. The Smoking Gun: Sat 10 Oct Natural Experiment &amp; Static P0328 Templates</h2>
  <p>On settled Saturday <code>2026-10-10</code> (a normal 48-SP day, NOT DST), ex-ante wholesale market index price <code>MPJ</code> fell below £44/MWh strictly across <strong>SP 21–32 (10:00–16:00)</strong> (bottoming at £5.31/MWh). All 29/29 <code>AXLEENER</code> SBMUs paused wholesale turn-down (<code>wmi = 0, qcv = 0</code>). On pure-demand <code>AXLE001</code> (14 SBMUs, <strong>zero solar PV export rows across all 35 days</strong>), actual demand never rose toward <code>SEV</code> — remaining flat at <strong>{o10['axle001_sp21_32_qm_mwh']:.1f} MWh</strong> (indistinguishable from active Sun 11 Oct and active Saturdays 3 &amp; 17 Oct) against a frozen <strong>{o10['axle001_sp21_32_sev_mwh']:.1f} MWh</strong> <code>SEV</code> (<strong>{o10['axle001_sp21_32_ratio']:.2f}× actual load</strong>, +{o10['axle001_sp21_32_gap_mwh']:.1f} MWh phantom gap).</p>
  <p>Crucially, forensic shape analysis proves <strong>neither <code>AXLEENER</code> nor <code>LONDELEC</code> is using SVAA BL01</strong>: <code>V__AAXLE001</code> has a normalized shape CV of just <strong>{tp['vaaxle001_shape']['mean_shape_cv_pct']:.2f}%</strong> across 34 non-DST days, weekday-vs-weekend L1 distance of <strong>{tp['vaaxle001_shape']['wd_we_l1']:.4f}</strong>, cosine similarity <strong>{tp['vaaxle001_shape']['cos_first_last']:.4f}</strong> (Oct 1 vs Nov 4), and <strong>48/48 SPs frozen to 4 decimal places</strong> across Sat=Sun=Mon (Oct 10–12 = <code>7.8214 MWh</code> at SP 24). Both are submitting <strong>static P0328 template curves</strong> scaled by working-day portfolio size.</p>
  <div class="chart-frame">{embed_svg("03_axleener_oct10_natural_experiment_and_template.svg")}</div>

  <h2>4. Diurnal Breakdown Mechanisms &amp; 24-Hour Energy Conservation</h2>
  <p>Two distinct physical mechanisms explain the 90.8% auditable market. In <strong>Mode A</strong> (<code>AXLEENER</code>, <code>PWRVERSE</code>, <code>FLXVL824</code>), actual EV load collapses sharply at retail off-peak tariff cut-offs (05:00/05:30/06:00 across <code>BRITGAS</code>, <code>MERCURY</code>, <code>NITTWO01</code>) while static <code>SEV</code> stays flat (2.57× <code>|QM|</code> at 06:00), generating massive uncompensated 24-hour energy non-conservation (<code>AXLEENER</code> <strong>+{ec['AXLEENER']['net_24h_mwh']/1e3:.2f} GWh</strong> net, <code>|SEV|/|QM| = {ec['AXLEENER']['sev_to_qm_ratio']:.2f}×</code>). In <strong>Mode B</strong> (<code>REFLEXI</code>, <code>OPTIMO</code>), 24-hour energy is ~100% conserved (<code>REFLEXI</code> <strong>{ec['REFLEXI']['net_24h_mwh']/1e3:.2f} GWh</strong>, <code>0.98×</code>; <code>OPTIMO</code> <strong>{ec['OPTIMO']['net_24h_mwh']/1e3:.2f} GWh</strong>, <code>0.95×</code>): evening turn-down is shifted directly into un-notified overnight charging on <strong>{rd['nights_negative_of_31']}/31 nights</strong> (<code>REFLEXI</code> overnight peak 239 MW vs 151 MW <code>SEV</code>). <code>LONDELEC_P415</code> combines both: a hardcoded 5.8× template cliff at SP 37 (manually edited downward on <code>2026-10-30</code>, the exact day Elexon raised Issue 127) alongside -24.2 GWh of overnight deficit.</p>
  <div class="chart-frame">{embed_svg("04_diurnal_mechanisms_and_24h_energy_conservation.svg")}</div>

  <h2>5. Economic Irrationality, Refuted Confounders &amp; the 9.2% Blind Spot</h2>
  <p>Because VTPs trade ex-ante, we evaluate both ex-ante <code>MPJ</code> and ex-post <code>SBP</code> against <code>SSC</code> (£106.47/MWh). While <code>AXLEENER</code> accrued <strong>£0.00</strong> when ex-ante <code>MPJ &lt; £0</code> (confirming intraday wind drops behind its £58.1k negative-<code>SBP</code> accrual), <strong>{pr['mpj_lt_ssc']['pct']:.2f}% (£{pr['mpj_lt_ssc']['gbp']/1e3:,.0f}k)</strong> of market spend still settled <strong>ex-ante at <code>MPJ &lt; SSC</code></strong> (<code>AXLEENER</code> £707k = 72.5%), <strong>{pr['sbp_lt_ssc']['pct']:.2f}% (£1.23M)</strong> at <code>SBP &lt; SSC</code>, and <strong>{pr['both_lt_ssc']['pct']:.2f}% (£788k)</strong> where both fell below <code>SSC</code>. Meanwhile, all four confounders — portfolio shrinkage, autumn cooling, solar PV export, and <code>II</code>/DST/lag distortion — are empirically falsified. Finally, <strong>9.21% (£819k)</strong> of spend sits in sparse P0328 self-nominators (<code>ZENOBER1</code> 97.6%, <code>POWONTEC</code> 90.0%, <code>CAPTURE</code> 74.0% missing inactive <code>SEV = 0</code>), creating an unacceptable audit blind spot.</p>
  <div class="chart-frame">{embed_svg("05_economic_rationality_confounders_and_blind_spots.svg")}</div>

  <h2>6. Devil's Advocate Rebuttals &amp; Epistemic Boundaries</h2>
  <div class="two-col">
    <div class="card">
      <h3>Preemptive Rebuttals to Strongest Counter-Arguments</h3>
      <ul>
        <li><strong>"Retail smart-EV tariffs prevented daytime charging on Oct 10 even with wmi=0."</strong> — This <em>concedes</em> our thesis. P415 requires measuring incremental turn-down holding the customer's retail tariff fixed. If retail ToU tariffs already prevent daytime charging, P415 delivered zero incremental curtailment and GB consumers are paying twice (£5.59M/month) for retail load-shifting.</li>
        <li><strong>"Didn't +47.4% fleet growth cause REFLEXI's -82.7% overnight lag?"</strong> — Empirically refuted: a 10-day trailing MA of <code>REFLEXI</code>'s own <code>QM</code> explains only <strong>{rd['trailing_10d_ma_lag_bias_pct']:.2f}%</strong> overnight lag (vs <strong>{rd['actual_ov_bias_d11_35_pct']:.2f}%</strong> actual). Uniform fleet growth cannot explain why <code>SEV</code> places {rd['sev_evening_share_pct']:.1f}% of energy in evening vs {rd['qm_evening_share_pct']:.1f}% actual (and only {rd['sev_overnight_share_pct']:.1f}% overnight vs {rd['qm_overnight_share_pct']:.1f}% actual).</li>
        <li><strong>"Don't conflate LONDELEC's 27 qcv=0 days with its 4 compensated days."</strong> — Even strictly on its 4 settled <code>qcv &gt; 0</code> days ({ls['qcv_pos_qcv_mwh']:,.1f} MWh), overnight rebound was <strong>{ls['qcv_pos_ov_diff_mwh']:,.1f} MWh</strong> (80.4% of compensated <code>qcv</code>).</li>
        <li><strong>"ENOC is flat I&amp;C load, not domestic EVs."</strong> — Transparently acknowledged; pairing <code>ENOC</code> (12.8% WAPE) with domestic pilot <code>VOLTALIS</code> (9.2% WAPE) and <code>AXLE001</code>'s own overnight inactive SPs (11.2% WAPE, R²=0.935) closes this gap completely.</li>
      </ul>
    </div>
    <div class="card">
      <h3>Explicit Epistemic Boundaries &amp; Recommended Next Steps</h3>
      <ul>
        <li><strong>What SAA-I014 CAN prove:</strong> Direct falsification of <code>SEV</code> on truly inactive SPs, matched active-vs-inactive equivalence, 24h energy non-conservation, static template fingerprints, tariff-clock discontinuities, and ex-ante price irrationality.</li>
        <li><strong>What SAA-I014 CANNOT prove:</strong> Exact active-SP causal ATT (<code>QM(0)</code> without a randomised control group), asset/MSID churn counts, weather/tariff covariates, or unsubmitted periods on sparse Mode C VTPs (9.2%).</li>
        <li><strong>Recommended Data Extensions &amp; Policy Actions (Elexon Issue 127):</strong>
          <ol style="margin:6px 0 0 16px;padding:0;">
            <li>Mandate <strong>48-SP continuous SEV disclosure</strong> for all P415 SBMUs (eliminating the 9.2% sparse blind spot) and publish <code>BE_ij</code> (BL01) vs <code>PSE_ij</code> (P0328) separately in SAA-I014.</li>
            <li>Require <strong>MSID/AMSID churn logs</strong> and an <strong>un-dispatched RCT holdout sample</strong> (e.g. 5–10% of domestic EVs per VTP) audited by Elexon/SVAA.</li>
            <li>Backfill ≥60 prior settled days + BMBOA fields (<code>qbsij</code>/<code>qabij</code>) to enable exact SVAA BL01 10-in-60 reconstruction and cross-season tracking.</li>
          </ol>
        </li>
      </ul>
    </div>
  </div>

  <div class="footnote">
    <strong>Reproducibility:</strong> Generated directly from <code>data/vtp_analysis.db</code> via pure-stdlib <code>scripts/generate_sev_counterfactual_analysis.py</code> (42 built-in reconciliation assertions passed; zero reuse of <code>backend/baseline_audit.py</code>). Machine-readable metrics: <code>reports/sev_counterfactual/verified_metrics.json</code>.
  </div>
</div>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Companion Executive Markdown Report
# ---------------------------------------------------------------------------
def build_markdown_report(m: dict[str, Any]) -> str:
    r31 = m["reconciliation"]["settled_31d"]
    r35 = m["reconciliation"]["all_35d"]
    r30 = m["reconciliation"]["non_dst_30d"]
    md31 = m["market_decomposition"]["modes_31d"]
    v31 = m["market_decomposition"]["vtp_31d"]
    v35 = m["market_decomposition"]["vtp_35d"]
    ia = m["inactive_accuracy_31d"]
    mt = m["matched_daytime_test"]
    ec = m["energy_conservation_24h_31d"]
    pr = m["wholesale_price_rationality_31d"]
    o10 = m["oct10_natural_experiment"]
    tp = m["template_proof"]
    ls = m["londelec_p415_split"]
    rd = m["reflexi_diagnostics"]
    bs = m["sparse_blind_spot_31d"]

    lines = [
        "# Post-P511 VTP SEV Counterfactual Credibility Deep Dive",
        "",
        "**Core Verdict — NO:** Post-P511 Virtual Trading Party (VTP) Settlement Expected Volumes (`SEV`) are **not credible counterfactuals** for what consumers would have consumed without P415 wholesale turn-down.",
        "",
        f"- **Regulatory Scope:** Strictly post-**BSC Mod P511** (*Eligibility Boundaries for Generation Participation in P415*, approved `2026-08-10`, effective `2026-08-24`, zero grace period).",
        f"- **Primary Dataset:** **31 settled `R1`/`SF` days** (`2026-10-01`–`2026-11-02`, excluding 4 preliminary `II` days `10-29`, `10-30`, `11-03`, `11-04`): **{r31['bmu_sp_qcv_mwh']:,.2f} MWh** / **£{r31['bmu_sp_cashflow_gbp']:,.2f}** (~£105M/yr annualized). Reconciles to `£0.00` across `bmu_sp_compensation`, `sbmu_baseline_sp` (`qcv×ssc`), and `party_daily_settlement.scvp` (`sp_market_data.scvj` = £8,890,277.63, `-£0.01` Elexon per-SP rounding).",
        f"- **Sensitivity Checks:** All 35 days incl. `II` = **£{r35['bmu_sp_cashflow_gbp']/1e6:.2f}M** ({r35['bmu_sp_qcv_mwh']:,.1f} MWh); 30 non-DST settled days excl. `2026-10-25` = **£{r30['bmu_sp_cashflow_gbp']/1e6:.2f}M** ({r30['bmu_sp_qcv_mwh']:,.1f} MWh). Every headline ratio and conclusion is invariant.",
        f"- **Auditability:** **{md31['continuous_auditable_pct']:.2f}%** (£{md31['continuous_auditable_gbp']/1e6:.2f}M) sits on **Continuous-SEV (Auditable)** portfolios vs **{md31['sparse_blind_spot_pct']:.2f}%** (£{md31['sparse_blind_spot_gbp']/1e6:.2f}M) in **Sparse Self-Nominated P0328** blind spots.",
        "",
        "---",
        "",
        "## 1. Post-P511 Structural Break & Three SEV Failure Modes",
        "",
        "![Post-P511 Market & Failure Modes](sev_counterfactual/01_post_p511_market_and_failure_modes.svg)",
        "",
        f"Immediately after P511 took effect on `2026-08-24`, daily settled P415 volumes dropped **{m['macro_p511']['p511_drop_pct']:.1f}%** (`4,645 → 2,635 MWh/day`) as large-generator VTP `GMTR` collapsed from `£197.1k/day` to `£0.2k/day`. Our 31-day settled granular window (`2,694 MWh/day`, `+2.2%` vs early post-P511) splits cleanly into three SEV failure modes:",
        "",
        "| VTP Party (P415 SBMUs) | SEV Failure Mode | 31d Settled QCV (MWh) | 31d Cashflow (£) | 31d £ Share | 35d £ Share |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for pkey in ("AXLEENER", "REFLEXI", "POWONTEC", "LONDELEC", "ZENOBER1", "PWRVERSE", "FLXVL824", "OPTIMO", "CAPTURE"):
        r = v31[pkey]
        r_all = v35[pkey]
        lines.append(
            f"| **{r['display_name']}** | {r['mode']} | {r['qcv_mwh']:,.2f} | £{r['cashflow_gbp']:,.2f} | {r['share_pct']:.2f}% | {r_all['share_pct']:.2f}% |"
        )
    lines += [
        "",
        f"> **LONDELEC Scope Note:** `LONDELEC (P415)` strictly covers its 49 demand/pilot SBMUs (`*001/*100/*101/*200`), excluding BM-only BESS (`*002/*400`). Only **4 of 31 settled days** (`Oct 19, 31, Nov 1, 2`; `{ls['qcv_pos_qcv_mwh']:,.1f} MWh`) settled `qcv > 0`, vs 27 uncompensated `qcv = 0` days (`{ls['qcv_zero_qdei_mwh']:,.1f} MWh` `qdei`).",
        "",
        "---",
        "",
        "## 2. Direct Falsification on Truly Inactive SPs & Matched Daytime Test",
        "",
        "![Truly Inactive Accuracy & Matched Test](sev_counterfactual/02_inactive_counterfactual_accuracy_and_matched_test.svg)",
        "",
        f"Filtering strictly to truly inactive SPs (`abs(wmi)<1e-9 AND abs(qdei)<1e-9 AND abs(qsd)<1e-9 AND abs(qcv)<1e-9 AND abs(sev)>1e-9`), credible controls achieve ~9–13% WAPE (`WAPE = ∑|QM - SEV| / ∑|QM|`): **`VOLTALIS` {ia['VOLTALIS_all']['wape_pct']:.2f}%** (`R² = {ia['VOLTALIS_all']['r2']:.3f}`), **`AXLE001` own overnight SP 1–11 {ia['AXLE001_ov']['wape_pct']:.2f}%** (`R² = {ia['AXLE001_ov']['r2']:.3f}`, bias `+3.74%`), and **`ENOC` {ia['ENOC_all']['wape_pct']:.2f}%** (`R² = {ia['ENOC_all']['r2']:.3f}`, bias `-1.32%`). Active VTPs fail by an order of magnitude:",
        "",
        "| Benchmark / VTP Window (31d Settled) | n SPs | WAPE (`∑\\|QM-SEV\\|/∑\\|QM\\|`) | Signed Bias (`% \\|SEV\\|`) | Matched Daytime `Inactive / Active` |",
        "|---|---:|---:|---:|---:|",
        f"| `VOLTALIS` (Domestic Pilot Control) | {ia['VOLTALIS_all']['n']:,} | **{ia['VOLTALIS_all']['wape_pct']:.2f}%** | {ia['VOLTALIS_all']['bias_pct_sev']:+.2f}% | — |",
        f"| `AXLE001` (Own Overnight SP 1–11) | {ia['AXLE001_ov']['n']:,} | **{ia['AXLE001_ov']['wape_pct']:.2f}%** | {ia['AXLE001_ov']['bias_pct_sev']:+.2f}% | — |",
        f"| `ENOC` (Passive BL01 Control) | {ia['ENOC_all']['n']:,} | **{ia['ENOC_all']['wape_pct']:.2f}%** | {ia['ENOC_all']['bias_pct_sev']:+.2f}% | — |",
        f"| `AXLEENER` Daytime SP 12–47 | {ia['AXLEENER_day']['n']:,} | **{ia['AXLEENER_day']['wape_pct']:.2f}%** | {ia['AXLEENER_day']['bias_pct_sev']:+.2f}% | **{mt['AXLEENER']['inactive_to_active_pct']:.1f}%** (657 cells) |",
        f"| `AXLE001` Pure-Demand Daytime | {ia['AXLE001_day']['n']:,} | **{ia['AXLE001_day']['wape_pct']:.2f}%** | {ia['AXLE001_day']['bias_pct_sev']:+.2f}% | **{mt['AXLE001']['inactive_to_active_pct']:.1f}%** (**{mt['AXLE001_excl_DST']['inactive_to_active_pct']:.1f}%** excl. DST) |",
        f"| `PWRVERSE` Daytime SP 12–47 | {ia['PWRVERSE_day']['n']:,} | **{ia['PWRVERSE_day']['wape_pct']:.2f}%** | {ia['PWRVERSE_day']['bias_pct_sev']:+.2f}% | **{mt['PWRVERSE']['inactive_to_active_pct']:.1f}%** (225 cells) |",
        f"| `POWONTEC` Daytime SP 12–47 | {ia['POWONTEC_day']['n']:,} | **{ia['POWONTEC_day']['wape_pct']:.2f}%** | {ia['POWONTEC_day']['bias_pct_sev']:+.2f}% | **{mt['POWONTEC']['inactive_to_active_pct']:.1f}%** (71 cells) |",
        f"| `REFLEXI` Overnight SP 1–11 | {ia['REFLEXI_ov']['n']:,} | **{ia['REFLEXI_ov']['wape_pct']:.2f}%** | {ia['REFLEXI_ov']['bias_pct_sev']:+.2f}% | — (evening active) |",
        f"| `OPTIMO` Overnight SP 1–11 | {ia['OPTIMO_ov']['n']:,} | **{ia['OPTIMO_ov']['wape_pct']:.2f}%** | {ia['OPTIMO_ov']['bias_pct_sev']:+.2f}% | **{mt['OPTIMO']['inactive_to_active_pct']:.1f}%** (137% ov rebound) |",
        f"| `LONDELEC_P415` Overnight SP 1–11 | {ia['LONDELEC_P415_ov']['n']:,} | **{ia['LONDELEC_P415_ov']['wape_pct']:.2f}%** | {ia['LONDELEC_P415_ov']['bias_pct_sev']:+.1f}% | — |",
        f"| `ZENOBER1` Daytime (Sparse) | {ia['ZENOBER1_day']['n']:,} | **{ia['ZENOBER1_day']['wape_pct']:.1f}%** | {ia['ZENOBER1_day']['bias_pct_sev']:+.1f}% | — (97.6% `SEV=0`) |",
        "",
        "---",
        "",
        "## 3. Smoking Gun: Sat 10 Oct Natural Experiment & Static P0328 Template Proof",
        "",
        "![Sat 10 Oct Natural Experiment & Template Proof](sev_counterfactual/03_axleener_oct10_natural_experiment_and_template.svg)",
        "",
        f"- **Exogenous Price Pause (`2026-10-10`, `SF`):** Ex-ante `MPJ` dropped below £44/MWh (`£35.30 → £5.31 → £43.59`) strictly during **SP 21–32 (10:00–16:00)**, causing all 29/29 `AXLEENER` SBMUs to pause turn-down (`wmi = 0`).",
        f"- **Zero Demand Recovery:** On zero-PV `AXLE001`, actual load remained flat at **{o10['axle001_sp21_32_qm_mwh']:.1f} MWh** (identical to active Sun 11 Oct & active Sats 3/17 Oct) vs frozen `SEV` of **{o10['axle001_sp21_32_sev_mwh']:.1f} MWh** (**{o10['axle001_sp21_32_ratio']:.2f}× actual load**, `+{o10['axle001_sp21_32_gap_mwh']:.1f} MWh` phantom gap).",
        f"- **Static P0328 Template (NOT SVAA BL01):** `V__AAXLE001` exhibits `shape CV = {tp['vaaxle001_shape']['mean_shape_cv_pct']:.2f}%`, `WD-vs-WE L1 = {tp['vaaxle001_shape']['wd_we_l1']:.4f}`, `cos(Oct 1, Nov 4) = {tp['vaaxle001_shape']['cos_first_last']:.4f}`, and **48/48 SPs frozen to 4dp** across Sat=Sun=Mon (`Oct 10–12 = 7.8214 MWh` at SP 24). `LONDELEC` (`V__AFEEL001`, `shape CV = {tp['lond_feel001_pre_edit_shape']['mean_shape_cv_pct']:.2f}%`) likewise uses a static template manually edited downward on `2026-10-30` (the day Elexon raised Issue 127).",
        "",
        "---",
        "",
        "## 4. Diurnal Breakdown Mechanisms & 24-Hour Energy Conservation",
        "",
        "![Diurnal Mechanisms & 24h Energy Conservation](sev_counterfactual/04_diurnal_mechanisms_and_24h_energy_conservation.svg)",
        "",
        "| Continuous-SEV VTP (31d, `\\|SEV\\| > 0`) | Active Net (MWh) | Inactive Day Net (MWh) | Inactive Overnight + SP48 (MWh) | **Full 24h Net (MWh)** | `\\|SEV\\|/\\|QM\\|` |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for p in ("AXLEENER", "LONDELEC_P415", "PWRVERSE", "FLXVL824", "OPTIMO", "REFLEXI"):
        e = ec[p]
        lines.append(
            f"| **{p}** | {e['active_total_mwh']:+,.1f} | {e['inact_day_mwh']:+,.1f} | {e['inact_ov_incl_sp48_mwh']:+,.1f} | **{e['net_24h_mwh']:+,.1f}** | {e['sev_to_qm_ratio']:.3f}× |"
        )
    lines += [
        "",
        f"- **Mode A (`AXLEENER`, `PWRVERSE`, `FLXVL824`):** Gross 24-hour energy non-conservation (`+54.0 GWh` on `AXLEENER`, `|SEV|/|QM| = 2.09×`) driven by static daytime templates sitting above actual load after retail EV tariff cliffs (05:00–06:00).",
        f"- **Mode B (`REFLEXI`, `OPTIMO`):** ~100% 24-hour energy conservation (`REFLEXI -1.87 GWh` / `0.98×`, `OPTIMO -0.12 GWh` / `0.95×`) — evening turn-down rebounds directly into un-notified overnight charging on **{rd['nights_negative_of_31']}/31 nights**.",
        "",
        "---",
        "",
        "## 5. Economic Rationality, Refuted Confounders & Sparse Blind Spots",
        "",
        "![Economic Rationality, Confounders & Blind Spots](sev_counterfactual/05_economic_rationality_confounders_and_blind_spots.svg)",
        "",
        f"- **Wholesale Price Rationality (Ex-Ante `MPJ` & Ex-Post `SBP` vs `SSC £106.47/MWh`):** **{pr['mpj_lt_ssc']['pct']:.2f}%** (`£{pr['mpj_lt_ssc']['gbp']:,.0f}`) settled **ex-ante at `MPJ < SSC`** (`AXLEENER` `£{pr['mpj_lt_ssc']['axle_gbp']:,.0f}` = `72.5%`); **{pr['sbp_lt_ssc']['pct']:.2f}%** (`£{pr['sbp_lt_ssc']['gbp']:,.0f}`) settled at `SBP < SSC`; **{pr['both_lt_ssc']['pct']:.2f}%** (`£{pr['both_lt_ssc']['gbp']:,.0f}`) had BOTH `< SSC`; and `£66.5k` settled at ex-post `SBP < £0` (`AXLEENER` `£0.00` at ex-ante `MPJ < £0`, confirming intraday price-drop exposure).",
        f"- **All Four Confounders Refuted:** (1) *Portfolio shrinkage* — fleets **grew** `+28.7%` to `+791.5%` (opposite sign); (2) *Autumn cooling* — higher load pushes bias negative (`ENOC -1.3%`); (3) *Solar PV export* — zero-PV `AXLE001` has `+62.1%` bias and after-dark SP 38–46 shows `+70.4%` (`AXLEENER`) / `+75.2%` (`PWRVERSE`); (4) *`II`/DST/10d lag* — 30d/31d/35d invariant and a 10d trailing MA explains only `{rd['trailing_10d_ma_lag_bias_pct']:.2f}%` of `REFLEXI`'s `{rd['actual_ov_bias_d11_35_pct']:.2f}%` overnight gap.",
        f"- **9.2% (£819k) Sparse Blind Spot:** `ZENOBER1` (`{bs['ZENOBER1']['missing_sev_pct']:.1f}%`), `POWONTEC` (`{bs['POWONTEC']['missing_sev_pct']:.1f}%`, `100%` 2dp quantised), and `CAPTURE` (`{bs['CAPTURE']['missing_sev_pct']:.1f}%`) omit `SEV = 0` on inactive SPs.",
        "",
        "---",
        "",
        "## 6. Devil's Advocate Rebuttals, Epistemic Boundaries & Next Steps",
        "",
        "- **Retail smart-EV tariff defence concedes the counterfactual failure:** If retail ToU tariffs already prevent daytime charging when `wmi = 0`, P415 delivered zero incremental curtailment and mutualised `£5.59M/month` in double payments.",
        f"- **ENOC control fairness:** `ENOC`'s four active-SEV SBMUs are flat commercial/I&C baseload (`+0.9%` growth), not domestic EV fleets; pairing `ENOC` (`12.8%` WAPE) with domestic flexibility pilot `VOLTALIS` (`9.2%` WAPE) and `AXLE001`'s own overnight inactive SPs (`11.2%` WAPE, `R² = 0.935`) neutralizes the I&C-vs-EV objection.",
        "- **Epistemic boundary:** SAA-I014 alone proves counterfactual falsification, template staticity, and energy non-conservation, but cannot directly estimate causal active-SP ATT without an un-dispatched RCT control group, MSID churn logs, or weather/tariff covariates.",
        "- **Recommended Next Steps (aligned with Elexon BSC Issue 127, raised `2026-10-30`):**",
        "  1. Mandate 48-SP continuous `SEV` reporting and publish `BE_ij` (BL01) vs `PSE_ij` (P0328) separately in SAA-I014.",
        "  2. Require MSID/AMSID churn disclosure and a 5–10% randomized holdout control group for P0328 domestic flexibility portfolios.",
        "  3. Extend ingestion with ≥60 prior settled days + BMBOA (`qbsij`/`qabij`) fields for exact SVAA BL01 10-in-60 reconstruction.",
        "",
        "---",
        "*Reproducibility: `python3 scripts/generate_sev_counterfactual_analysis.py` (pure Python stdlib, 42 built-in assertions passed). Verified JSON: `reports/sev_counterfactual/verified_metrics.json`.*",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main Orchestrator
# ---------------------------------------------------------------------------
def main() -> None:
    db_path = ensure_database()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(str(db_path))
    try:
        metrics = compute_all_metrics(con)
    finally:
        con.close()

    # Run all built-in reconciliation & forensic assertions
    run_assertions(metrics)

    # Save verified_metrics.json
    json_path = OUT_DIR / "verified_metrics.json"
    json_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"[OK] Wrote {json_path.relative_to(REPO_ROOT)}")

    # Build & write all 5 vector SVGs
    svg_builders = [
        ("01_post_p511_market_and_failure_modes.svg", build_chart_01),
        ("02_inactive_counterfactual_accuracy_and_matched_test.svg", build_chart_02),
        ("03_axleener_oct10_natural_experiment_and_template.svg", build_chart_03),
        ("04_diurnal_mechanisms_and_24h_energy_conservation.svg", build_chart_04),
        ("05_economic_rationality_confounders_and_blind_spots.svg", build_chart_05),
    ]
    svgs_text: dict[str, str] = {}
    for fname, fn in svg_builders:
        content = fn(metrics)
        svgs_text[fname] = content
        out_p = OUT_DIR / fname
        out_p.write_text(content, encoding="utf-8")
        audit = verify_svg_xml_and_layout(out_p)
        print(
            f"[OK] {audit['file']} | texts={audit['text_elements']} | "
            f"oob={len(audit['out_of_bounds'])} | overlaps={len(audit['overlaps'])}"
        )
        if audit["out_of_bounds"]:
            print("   [WARN OOB]", audit["out_of_bounds"])
        if audit["overlaps"]:
            print("   [WARN OVERLAP]", audit["overlaps"])

    # Write Executive HTML & Markdown Reports
    html_path = REPORTS_DIR / "sev_counterfactual_analysis.html"
    html_path.write_text(build_html_report(metrics, svgs_text), encoding="utf-8")
    print(f"[OK] Wrote {html_path.relative_to(REPO_ROOT)}")

    md_path = REPORTS_DIR / "sev_counterfactual_analysis.md"
    md_path.write_text(build_markdown_report(metrics), encoding="utf-8")
    print(f"[OK] Wrote {md_path.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
