"""Boundary tests for BMRS Settlement Stack (ISPSTACK) BOA ingestion."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.db import get_conn, init_db
from backend.elexon import fetch_ispstack_sp, normalize_gsp_group
from backend.ingest import ingest_boa_day, ingest_day


def _seed_bmus_and_sp_market(db_path: Path, settlement_date: str, sps: list[int]) -> None:
    with get_conn(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO bmus (
                elexon_bmu_id, national_grid_bmu_id, bmu_name, bmu_type,
                lead_party_id, lead_party_name, fuel_type, gsp_group_id, gsp_group_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                ("T_WIND-1", "WIND-1", "Scottish Wind", "T", "WINDCO", "Wind Co", "WIND", "_N", "South Scotland"),
                ("T_GAS-1", "GAS-1", "Southern Gas", "T", "GASCO", "Gas Co", "CCGT", "_H", "Southern"),
                ("V__HAXLE001", "VHAXLE1", "Axle South", "V", "AXLEENER", "Axle Energy", None, "_H", "Southern"),
                ("V__NZENO001", "VNZENO1", "Zenobe Scot", "V", "ZENOBER1", "Zenobe", None, "_N", "South Scotland"),
            ],
        )
        conn.executemany(
            """
            INSERT INTO sp_market_data (settlement_date, sp, run_type, ssc, sbp, ssp)
            VALUES (?, ?, 'SF', 100.0, 120.0, 120.0)
            """,
            [(settlement_date, sp) for sp in sps],
        )


def test_db_migration_adds_has_boa_and_tables(tmp_path: Path) -> None:
    """init_db safely migrates a pre-BOA SQLite database without losing existing rows."""
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE ingested_days (
                settlement_date TEXT PRIMARY KEY,
                run_type TEXT NOT NULL,
                has_bmu_sp INTEGER DEFAULT 0,
                has_party_level INTEGER DEFAULT 0,
                has_sp_level INTEGER DEFAULT 0,
                has_sbmu_baselines INTEGER DEFAULT 0,
                created_date_time TEXT,
                ingested_at TEXT NOT NULL
            );
            INSERT INTO ingested_days (
                settlement_date, run_type, has_bmu_sp, has_party_level,
                has_sp_level, has_sbmu_baselines, created_date_time, ingested_at
            ) VALUES ('2026-11-01', 'SF', 1, 1, 1, 1, '2026-11-25T00:00:00Z', '2026-11-26T00:00:00Z');
            """
        )
        conn.commit()
    finally:
        conn.close()

    init_db(db_path)

    with get_conn(db_path) as migrated:
        cols = {
            r[1]
            for r in migrated.execute("PRAGMA table_info(ingested_days)").fetchall()
        }
        assert "has_boa" in cols
        row = migrated.execute(
            "SELECT run_type, has_boa FROM ingested_days WHERE settlement_date = '2026-11-01'"
        ).fetchone()
        assert row is not None
        assert row["run_type"] == "SF"
        assert row["has_boa"] == 0

        tables = {
            r[0]
            for r in migrated.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {
            "sp_balancing_summary",
            "gsp_balancing_summary",
            "vtp_boa_sp",
        }.issubset(tables)


def test_normalize_gsp_group() -> None:
    assert normalize_gsp_group("_A") == "A"
    assert normalize_gsp_group(" _n ") == "N"
    assert normalize_gsp_group("P") == "P"
    assert normalize_gsp_group("_Z") == ""
    assert normalize_gsp_group(None) == ""


def test_boa_ingestion_aggregation_gsp_vtp_and_idempotency(tmp_path: Path) -> None:
    """End-to-end test of BOA fast-path ingestion, VWAP/SO/BSAD math, GSP mapping, V__* extraction, and skip."""
    db_path = tmp_path / "boa_test.db"
    init_db(db_path)
    date = "2026-11-25"
    _seed_bmus_and_sp_market(db_path, date, sps=[1, 2])

    # Mark day as already ingested for SAA-I014 (has_boa = 0) to verify fast-path
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO ingested_days (
                settlement_date, run_type, has_bmu_sp, has_party_level,
                has_sp_level, has_sbmu_baselines, has_boa, created_date_time, ingested_at
            ) VALUES (?, 'SF', 1, 1, 1, 1, 0, '2026-12-16T00:00:00Z', '2026-12-16T00:00:00Z')
            """,
            (date,),
        )
        # Seed a fallback V__* party in sbmu_baseline_sp that is NOT in bmus
        conn.execute(
            """
            INSERT INTO sbmu_baseline_sp (
                settlement_date, sp, sec_bmu_id, run_type, sec_party_id, gsp_group
            ) VALUES (?, 1, 'V__AREFL001', 'SF', 'REFLEXI', 'A')
            """,
            (date,),
        )

    # Synthetic ISPSTACK fixtures for SP 1 and SP 2
    fixtures: dict[tuple[str, int], list[dict[str, Any]]] = {
        ("offer", 1): [
            # Energy offer from Southern gas (mapped via bmus._H -> H)
            {
                "sequenceNumber": 1,
                "id": "T_GAS-1",
                "acceptanceId": 1001,
                "bidOfferPairId": 1,
                "soFlag": False,
                "cadlFlag": None,
                "storProviderFlag": False,
                "repricedIndicator": False,
                "originalPrice": 150.0,
                "finalPrice": 150.0,
                "volume": 40.0,
                "tlmAdjustedVolume": 39.6,
                "tlmAdjustedCost": 5940.0,
            },
            # SO-flagged offer from VTP unit V__HAXLE001 (mapped via bmus._H -> H)
            {
                "sequenceNumber": 2,
                "id": "V__HAXLE001",
                "acceptanceId": 1002,
                "bidOfferPairId": 1,
                "soFlag": True,
                "cadlFlag": True,
                "storProviderFlag": False,
                "repricedIndicator": True,
                "originalPrice": 200.0,
                "finalPrice": 220.0,
                "volume": 10.0,
                "tlmAdjustedVolume": 9.9,
                "tlmAdjustedCost": 2178.0,
            },
            # BSAD non-BM offer (acceptanceId=None -> UNMAPPED)
            {
                "sequenceNumber": 3,
                "id": "1",
                "acceptanceId": None,
                "bidOfferPairId": None,
                "soFlag": True,
                "cadlFlag": None,
                "storProviderFlag": False,
                "repricedIndicator": False,
                "originalPrice": 300.0,
                "finalPrice": 300.0,
                "volume": 20.0,
                "tlmAdjustedVolume": None,
                "tlmAdjustedCost": None,
            },
        ],
        ("bid", 1): [
            # SO-flagged negative-price wind curtailment bid in South Scotland (_N -> N)
            {
                "sequenceNumber": 1,
                "id": "T_WIND-1",
                "acceptanceId": 2001,
                "bidOfferPairId": -1,
                "soFlag": True,
                "cadlFlag": False,
                "storProviderFlag": False,
                "repricedIndicator": False,
                "originalPrice": -75.0,
                "finalPrice": -75.0,
                "volume": -60.0,
                "tlmAdjustedVolume": -60.1,
                "tlmAdjustedCost": 4507.5,
            },
            # Energy bid from BMU not in bmus, resolved via extract_gsp_group ('2__AUNIT01' -> A)
            {
                "sequenceNumber": 2,
                "id": "2__AUNIT01",
                "acceptanceId": 2002,
                "bidOfferPairId": -1,
                "soFlag": False,
                "cadlFlag": False,
                "storProviderFlag": False,
                "repricedIndicator": False,
                "originalPrice": 50.0,
                "finalPrice": 50.0,
                "volume": -20.0,
                "tlmAdjustedVolume": None,
                "tlmAdjustedCost": None,
            },
            # VTP bid whose party comes from sbmu_baseline_sp fallback (V__AREFL001 -> REFLEXI, A)
            {
                "sequenceNumber": 3,
                "id": "V__AREFL001",
                "acceptanceId": 2003,
                "bidOfferPairId": -1,
                "soFlag": False,
                "cadlFlag": None,
                "storProviderFlag": True,
                "repricedIndicator": False,
                "originalPrice": 25.0,
                "finalPrice": 25.0,
                "volume": -10.0,
                "tlmAdjustedVolume": None,
                "tlmAdjustedCost": None,
            },
        ],
        ("offer", 2): [],
        ("bid", 2): [],
    }

    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested_urls.append(url)
        assert "/saa/api/v1/i014/" not in url, "Fast path must not re-fetch SAA-I014!"
        parts = request.url.path.rstrip("/").split("/")
        side = parts[-3]
        sp = int(parts[-1])
        return httpx.Response(200, json={"metadata": {}, "data": fixtures[(side, sp)]})

    async def _run() -> tuple[dict[str, object], dict[str, object]]:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            res1 = await ingest_day(
                client,
                date,
                include_bmu_sp=True,
                include_baselines=True,
                include_boa=True,
                db_path=db_path,
            )
            res2 = await ingest_day(
                client,
                date,
                include_bmu_sp=True,
                include_baselines=True,
                include_boa=True,
                db_path=db_path,
            )
        return res1, res2

    res1, res2 = asyncio.run(_run())
    assert res1["status"] == "ingested"
    assert res1["boa_sp_rows"] == 2
    assert res1["vtp_boa_rows"] == 2
    assert res2["status"] == "skipped"
    # 2 SPs * 2 sides = 4 requests on first run, 0 on second run
    assert len(requested_urls) == 4

    with get_conn(db_path) as conn:
        # Verify has_boa flag updated
        ing = conn.execute(
            "SELECT has_boa FROM ingested_days WHERE settlement_date = ?", (date,)
        ).fetchone()
        assert ing["has_boa"] == 1

        # Verify sp_balancing_summary SP 1 math
        sp1 = conn.execute(
            "SELECT * FROM sp_balancing_summary WHERE settlement_date = ? AND sp = 1",
            (date,),
        ).fetchone()
        assert sp1["offer_mwh"] == pytest.approx(70.0)
        assert sp1["bid_mwh"] == pytest.approx(-90.0)
        assert sp1["net_boa_mwh"] == pytest.approx(-20.0)
        assert sp1["offer_so_mwh"] == pytest.approx(30.0)
        assert sp1["offer_energy_mwh"] == pytest.approx(40.0)
        assert sp1["bid_so_mwh"] == pytest.approx(-60.0)
        assert sp1["bid_energy_mwh"] == pytest.approx(-30.0)
        assert sp1["bsad_offer_mwh"] == pytest.approx(20.0)
        assert sp1["bsad_bid_mwh"] == pytest.approx(0.0)
        assert sp1["offer_count"] == 3
        assert sp1["bid_count"] == 3
        # Offer VWAP = (40*150 + 10*220 + 20*300) / 70 = 14200 / 70
        assert sp1["offer_vwap"] == pytest.approx(14200.0 / 70.0)
        assert sp1["offer_so_vwap"] == pytest.approx((10 * 220 + 20 * 300) / 30.0)
        assert sp1["offer_energy_vwap"] == pytest.approx(150.0)
        # Bid VWAP weighted by abs(vol) preserves true price sign:
        # (60*(-75) + 20*50 + 10*25) / 90 = (-4500 + 1000 + 250) / 90 = -3250 / 90
        assert sp1["bid_vwap"] == pytest.approx(-3250.0 / 90.0)
        assert sp1["bid_so_vwap"] == pytest.approx(-75.0)
        assert sp1["bid_energy_vwap"] == pytest.approx((20 * 50 + 10 * 25) / 30.0)
        assert sp1["max_offer_price"] == pytest.approx(300.0)
        assert sp1["min_bid_price"] == pytest.approx(-75.0)
        # Offer cost = 40*150 + 10*220 + 20*300 = 14200
        assert sp1["offer_cost_gbp"] == pytest.approx(14200.0)
        # Bid cost = (-60)*(-75) + (-20)*50 + (-10)*25 = +4500 - 1000 - 250 = +3250
        assert sp1["bid_cost_gbp"] == pytest.approx(3250.0)

        # Verify empty SP 2 has zeros
        sp2 = conn.execute(
            "SELECT * FROM sp_balancing_summary WHERE settlement_date = ? AND sp = 2",
            (date,),
        ).fetchone()
        assert sp2["offer_mwh"] == 0.0
        assert sp2["bid_mwh"] == 0.0
        assert sp2["offer_vwap"] == 0.0
        assert sp2["bid_vwap"] == 0.0

        # Verify gsp_balancing_summary mapping (H, N, A, UNMAPPED)
        gsp_rows = {
            r["gsp_group"]: dict(r)
            for r in conn.execute(
                "SELECT * FROM gsp_balancing_summary WHERE settlement_date = ? AND sp = 1",
                (date,),
            ).fetchall()
        }
        assert set(gsp_rows.keys()) == {"H", "N", "A", "UNMAPPED"}
        assert gsp_rows["H"]["offer_mwh"] == pytest.approx(50.0)
        assert gsp_rows["H"]["offer_so_mwh"] == pytest.approx(10.0)
        assert gsp_rows["H"]["offer_vwap"] == pytest.approx((40 * 150 + 10 * 220) / 50.0)
        assert gsp_rows["H"]["action_count"] == 2
        assert gsp_rows["N"]["bid_mwh"] == pytest.approx(-60.0)
        assert gsp_rows["N"]["bid_so_mwh"] == pytest.approx(-60.0)
        assert gsp_rows["N"]["bid_vwap"] == pytest.approx(-75.0)
        assert gsp_rows["A"]["bid_mwh"] == pytest.approx(-30.0)
        assert gsp_rows["A"]["action_count"] == 2
        assert gsp_rows["UNMAPPED"]["offer_mwh"] == pytest.approx(20.0)

        # Verify vtp_boa_sp extraction
        vtp_rows = {
            r["bmu_id"]: dict(r)
            for r in conn.execute(
                "SELECT * FROM vtp_boa_sp WHERE settlement_date = ?", (date,)
            ).fetchall()
        }
        assert set(vtp_rows.keys()) == {"V__HAXLE001", "V__AREFL001"}
        axle = vtp_rows["V__HAXLE001"]
        assert axle["sec_party_id"] == "AXLEENER"
        assert axle["gsp_group"] == "H"
        assert axle["bid_offer"] == "offer"
        assert axle["so_flag"] == 1
        assert axle["cadl_flag"] == 1
        assert axle["repriced_flag"] == 1
        assert axle["tlm_adjusted_volume"] == pytest.approx(9.9)
        assert axle["tlm_adjusted_cost"] == pytest.approx(2178.0)

        refl = vtp_rows["V__AREFL001"]
        assert refl["sec_party_id"] == "REFLEXI"
        assert refl["gsp_group"] == "A"
        assert refl["bid_offer"] == "bid"
        assert refl["cadl_flag"] == 0
        assert refl["stor_flag"] == 1
        assert refl["tlm_adjusted_volume"] is None
        assert refl["tlm_adjusted_cost"] is None


def test_fetch_ispstack_sp_retries_and_404_handling() -> None:
    """fetch_ispstack_sp retries on 503 and returns [] gracefully on 404."""
    calls: dict[str, int] = {"503_path": 0, "404_path": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/1"):
            calls["503_path"] += 1
            if calls["503_path"] < 2:
                return httpx.Response(503, text="Service Unavailable")
            return httpx.Response(200, json={"data": [{"id": "T_GAS-1", "volume": 5.0}]})
        if request.url.path.endswith("/48"):
            calls["404_path"] += 1
            return httpx.Response(404, text="Not Found")
        return httpx.Response(200, json={"data": []})

    async def _run() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            r_ok = await fetch_ispstack_sp(
                client, "offer", "2026-03-29", 1, max_retries=3, retry_backoff=0.01
            )
            r_404 = await fetch_ispstack_sp(
                client, "offer", "2026-03-29", 48, max_retries=3, retry_backoff=0.01
            )
            return r_ok, r_404

    r_ok, r_404 = asyncio.run(_run())
    assert calls["503_path"] == 2
    assert len(r_ok) == 1
    assert r_ok[0]["id"] == "T_GAS-1"
    assert calls["404_path"] == 1
    assert r_404 == []


def test_boa_only_standalone_and_force_replace(tmp_path: Path) -> None:
    """ingest_boa_day works even when a date is not yet in ingested_days, and force=True replaces cleanly."""
    db_path = tmp_path / "boa_only.db"
    init_db(db_path)
    date = "2026-10-06"
    _seed_bmus_and_sp_market(db_path, date, sps=[1])

    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        side = request.url.path.rstrip("/").split("/")[-3]
        if side == "offer":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "sequenceNumber": 1,
                            "id": "T_GAS-1",
                            "acceptanceId": 10,
                            "bidOfferPairId": 1,
                            "soFlag": False,
                            "originalPrice": 100.0,
                            "finalPrice": 100.0,
                            "volume": 12.0,
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"data": []})

    async def _run() -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            r1 = await ingest_boa_day(client, date, db_path=db_path)
            r2 = await ingest_boa_day(client, date, db_path=db_path)
            r3 = await ingest_boa_day(client, date, force=True, db_path=db_path)
        return r1, r2, r3

    r1, r2, r3 = asyncio.run(_run())
    assert r1["status"] == "ingested"
    assert r2["status"] == "skipped"
    assert r3["status"] == "ingested"
    # 2 calls for r1, 0 for r2, 2 for r3
    assert call_count == 4

    with get_conn(db_path) as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM sp_balancing_summary WHERE settlement_date = ?",
            (date,),
        ).fetchone()[0]
        assert cnt == 1
