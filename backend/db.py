"""SQLite schema and connection management for Elexon SAA-I014 VTP analysis."""

from __future__ import annotations

import os
import shutil
import sqlite3
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "vtp_analysis.db"

_db_init_lock = threading.Lock()


def get_db_path() -> Path:
    env_path = os.environ.get("VTP_DB_PATH")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def ensure_db_ready(db_path: Path | None = None) -> Path:
    """Ensure the SQLite database exists (extracting vtp_analysis_db.zip if needed) and is migrated."""
    with _db_init_lock:
        path = Path(db_path) if db_path is not None else get_db_path()
        if not path.exists():
            zip_candidates = [path.parent / "vtp_analysis_db.zip"]
            is_default_target = (
                path.resolve() == DEFAULT_DB_PATH.resolve()
                or (db_path is None and not os.environ.get("VTP_DB_PATH"))
            )
            default_zip = DEFAULT_DB_PATH.parent / "vtp_analysis_db.zip"
            if is_default_target and default_zip not in zip_candidates:
                zip_candidates.append(default_zip)

            for zip_path in zip_candidates:
                if zip_path.is_file():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    tmp_path = path.with_name(f"{path.name}.extracting")
                    extracted = False
                    try:
                        with zipfile.ZipFile(zip_path, "r") as zf:
                            db_members = [
                                m for m in zf.namelist() if m.endswith(".db")
                            ]
                            member = (
                                "vtp_analysis.db"
                                if "vtp_analysis.db" in db_members
                                else (db_members[0] if db_members else None)
                            )
                            if member is not None:
                                with zf.open(member) as src, open(
                                    tmp_path, "wb"
                                ) as dst:
                                    shutil.copyfileobj(src, dst)
                                extracted = True
                        if extracted:
                            tmp_path.replace(path)
                    finally:
                        if tmp_path.exists():
                            tmp_path.unlink(missing_ok=True)
                    break
        init_db(path)
        return path


def init_db(db_path: Path | None = None) -> None:
    path = Path(db_path) if db_path is not None else get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30.0)
    try:
        with conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS parties (
                    party_id TEXT PRIMARY KEY,
                    company_name TEXT NOT NULL,
                    address TEXT DEFAULT '',
                    roles_json TEXT DEFAULT '[]',
                    is_vtp INTEGER DEFAULT 0,
                    is_vlp INTEGER DEFAULT 0,
                    is_amvlp INTEGER DEFAULT 0,
                    is_supplier INTEGER DEFAULT 0,
                    source TEXT DEFAULT 'bsc_signatories',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bmus (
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

                CREATE TABLE IF NOT EXISTS ingested_days (
                    settlement_date TEXT PRIMARY KEY,
                    run_type TEXT NOT NULL,
                    has_bmu_sp INTEGER DEFAULT 0,
                    has_party_level INTEGER DEFAULT 0,
                    has_sp_level INTEGER DEFAULT 0,
                    has_sbmu_baselines INTEGER DEFAULT 0,
                    has_boa INTEGER DEFAULT 0,
                    created_date_time TEXT,
                    ingested_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sbmu_baseline_sp (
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

                CREATE TABLE IF NOT EXISTS sp_market_data (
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

                CREATE TABLE IF NOT EXISTS party_daily_settlement (
                    settlement_date TEXT NOT NULL,
                    party_id TEXT NOT NULL,
                    run_type TEXT NOT NULL,
                    sccp REAL DEFAULT 0,
                    scvp REAL DEFAULT 0,
                    caeip REAL DEFAULT 0,
                    cbmp REAL DEFAULT 0,
                    rcrcp REAL DEFAULT 0,
                    cndp REAL DEFAULT 0,
                    PRIMARY KEY (settlement_date, party_id)
                );

                CREATE TABLE IF NOT EXISTS bmu_sp_compensation (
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

                CREATE TABLE IF NOT EXISTS sp_balancing_summary (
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

                CREATE TABLE IF NOT EXISTS gsp_balancing_summary (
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

                CREATE TABLE IF NOT EXISTS vtp_boa_sp (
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

                CREATE INDEX IF NOT EXISTS idx_bmu_sp_date_sec
                    ON bmu_sp_compensation (settlement_date, sec_party_id);
                CREATE INDEX IF NOT EXISTS idx_bmu_sp_date_pri
                    ON bmu_sp_compensation (settlement_date, pri_party_id);
                CREATE INDEX IF NOT EXISTS idx_bmu_sp_sec_sp
                    ON bmu_sp_compensation (sec_party_id, sp);
                CREATE INDEX IF NOT EXISTS idx_bmu_sp_sec_bmu
                    ON bmu_sp_compensation (sec_bmu_id, settlement_date);
                CREATE INDEX IF NOT EXISTS idx_party_daily_party
                    ON party_daily_settlement (party_id, settlement_date);
                CREATE INDEX IF NOT EXISTS idx_bmus_party
                    ON bmus (lead_party_id);
                CREATE INDEX IF NOT EXISTS idx_sbmu_base_party_date
                    ON sbmu_baseline_sp (sec_party_id, settlement_date);
                CREATE INDEX IF NOT EXISTS idx_sbmu_base_bmu_date
                    ON sbmu_baseline_sp (sec_bmu_id, settlement_date);
                CREATE INDEX IF NOT EXISTS idx_gsp_bal_gsp_date
                    ON gsp_balancing_summary (gsp_group, settlement_date);
                CREATE INDEX IF NOT EXISTS idx_gsp_bal_date_sp
                    ON gsp_balancing_summary (settlement_date, sp);
                CREATE INDEX IF NOT EXISTS idx_vtp_boa_party_date
                    ON vtp_boa_sp (sec_party_id, settlement_date);
                CREATE INDEX IF NOT EXISTS idx_vtp_boa_bmu_date
                    ON vtp_boa_sp (bmu_id, settlement_date);
                CREATE INDEX IF NOT EXISTS idx_vtp_boa_date_sp
                    ON vtp_boa_sp (settlement_date, sp);
                """
            )
            # Safe migrations for existing SQLite databases
            cols = {
                r[1]
                for r in conn.execute("PRAGMA table_info(ingested_days)").fetchall()
            }
            if "has_sbmu_baselines" not in cols:
                conn.execute(
                    "ALTER TABLE ingested_days ADD COLUMN has_sbmu_baselines INTEGER DEFAULT 0"
                )
            if "has_boa" not in cols:
                conn.execute(
                    "ALTER TABLE ingested_days ADD COLUMN has_boa INTEGER DEFAULT 0"
                )
    finally:
        conn.close()


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    path = Path(db_path) if db_path is not None else get_db_path()
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
