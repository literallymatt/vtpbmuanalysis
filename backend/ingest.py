"""Async Elexon SAA-I014, BMRS BMU, and BSC Signatories ingestion pipeline."""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import httpx

from .db import get_conn, init_db
from .elexon import (
    RUN_TYPE_PRIORITY,
    aggregate_ispstack_day,
    extract_gsp_group,
    fetch_bmu_reference,
    fetch_bsc_signatories,
    fetch_i014_dataset,
    fetch_ispstack_day,
    normalize_gsp_group,
    resolve_best_run_type,
    stream_sbmu_baselines,
)

RUN_RANK = {rt: i for i, rt in enumerate(RUN_TYPE_PRIORITY)}


@dataclass
class IngestProgress:
    status: str = "idle"
    total_days: int = 0
    completed_days: int = 0
    skipped_days: int = 0
    failed_days: list[str] = field(default_factory=list)
    current_date: str = ""
    message: str = ""
    started_at: str = ""
    finished_at: str = ""


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _safe_float(val: object, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


async def sync_reference_data(
    client: httpx.AsyncClient | None = None,
    db_path: Path | None = None,
) -> dict[str, int]:
    """Fetch and persist live BSC Signatories and BMRS BM Unit reference data."""
    init_db(db_path)
    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(follow_redirects=True)
    try:
        signatories, bmus = await asyncio.gather(
            fetch_bsc_signatories(client),
            fetch_bmu_reference(client),
        )
    finally:
        if owns_client:
            await client.aclose()

    now = _utc_now()
    with get_conn(db_path) as conn:
        for s in signatories:
            conn.execute(
                """
                INSERT INTO parties (
                    party_id, company_name, address, roles_json,
                    is_vtp, is_vlp, is_amvlp, is_supplier, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'bsc_signatories', ?)
                ON CONFLICT(party_id) DO UPDATE SET
                    company_name = excluded.company_name,
                    address = excluded.address,
                    roles_json = excluded.roles_json,
                    is_vtp = excluded.is_vtp,
                    is_vlp = excluded.is_vlp,
                    is_amvlp = excluded.is_amvlp,
                    is_supplier = excluded.is_supplier,
                    source = 'bsc_signatories',
                    updated_at = excluded.updated_at
                """,
                (
                    s.party_id,
                    s.company_name,
                    s.address,
                    json.dumps(s.roles),
                    int(s.is_vtp),
                    int(s.is_vlp),
                    int(s.is_amvlp),
                    int(s.is_supplier),
                    now,
                ),
            )

        bmu_rows = []
        fallback_parties: dict[str, str] = {}
        for b in bmus:
            elexon_id = b.get("elexonBmUnit")
            if not elexon_id:
                continue
            lead_id = (b.get("leadPartyId") or "").strip()
            lead_name = (b.get("leadPartyName") or "").strip()
            if lead_id and lead_name:
                fallback_parties[lead_id] = lead_name
            bmu_rows.append(
                (
                    elexon_id,
                    b.get("nationalGridBmUnit"),
                    b.get("bmUnitName"),
                    b.get("bmUnitType"),
                    lead_id,
                    lead_name,
                    b.get("fuelType"),
                    b.get("gspGroupId"),
                    b.get("gspGroupName"),
                    _safe_float(b.get("demandCapacity")),
                    _safe_float(b.get("generationCapacity")),
                    b.get("productionOrConsumptionFlag"),
                )
            )

        conn.executemany(
            """
            INSERT INTO bmus (
                elexon_bmu_id, national_grid_bmu_id, bmu_name, bmu_type,
                lead_party_id, lead_party_name, fuel_type, gsp_group_id,
                gsp_group_name, demand_capacity, generation_capacity, pc_flag
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(elexon_bmu_id) DO UPDATE SET
                national_grid_bmu_id = excluded.national_grid_bmu_id,
                bmu_name = excluded.bmu_name,
                bmu_type = excluded.bmu_type,
                lead_party_id = excluded.lead_party_id,
                lead_party_name = excluded.lead_party_name,
                fuel_type = excluded.fuel_type,
                gsp_group_id = excluded.gsp_group_id,
                gsp_group_name = excluded.gsp_group_name,
                demand_capacity = excluded.demand_capacity,
                generation_capacity = excluded.generation_capacity,
                pc_flag = excluded.pc_flag
            """,
            bmu_rows,
        )

        # Backfill any party IDs that exist in BMRS BMU reference but not signatories
        for pid, pname in fallback_parties.items():
            conn.execute(
                """
                INSERT OR IGNORE INTO parties (
                    party_id, company_name, address, roles_json,
                    is_vtp, is_vlp, is_amvlp, is_supplier, source, updated_at
                ) VALUES (?, ?, '', '[]', 0, 0, 0, 0, 'bmrs_reference', ?)
                """,
                (pid, pname, now),
            )

    return {"signatories": len(signatories), "bmus": len(bmu_rows)}


def _flag_to_int(val: object) -> int:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        return 1 if val else 0
    if isinstance(val, str):
        return 1 if val.strip().upper() in ("1", "T", "TRUE", "Y", "YES") else 0
    return int(bool(val))


def _build_sbmu_baseline_rows(
    settlement_date: str,
    run_type: str,
    sbmu_baselines: list[dict[str, object]],
) -> list[tuple[object, ...]]:
    rows: list[tuple[object, ...]] = []
    for r in sbmu_baselines:
        sec_bmu = str(r.get("sec_bmu_id") or "")
        rows.append(
            (
                settlement_date,
                int(r["sp"]),  # type: ignore[arg-type]
                sec_bmu,
                run_type,
                str(r.get("sec_party_id") or ""),
                extract_gsp_group(sec_bmu),
                str(r.get("pc_flag") or ""),
                _safe_float(r.get("fpn")),
                _safe_float(r.get("qme")),
                _safe_float(r.get("sev")),
                _safe_float(r.get("qm")),
                _safe_float(r.get("qdei")),
                _safe_float(r.get("qsd")),
                _safe_float(r.get("qcv")),
                _safe_float(r.get("wmi")),
                _flag_to_int(r.get("wmi_flag")),
            )
        )
    return rows


def _get_existing_day(
    settlement_date: str,
    db_path: Path | None = None,
) -> dict[str, object] | None:
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT run_type, has_bmu_sp, has_party_level, has_sp_level, "
            "has_sbmu_baselines, has_boa, created_date_time "
            "FROM ingested_days WHERE settlement_date = ?",
            (settlement_date,),
        ).fetchone()
        return dict(row) if row else None


def _should_skip_day_row(
    row: dict[str, object] | None,
    include_bmu_sp: bool,
    include_baselines: bool,
    force: bool,
    include_boa: bool = False,
) -> bool:
    if force or not row:
        return False
    if include_bmu_sp and not row["has_bmu_sp"]:
        return False
    if include_baselines and not row["has_sbmu_baselines"]:
        return False
    if include_boa and not row.get("has_boa"):
        return False
    return bool(row["has_party_level"] and row["has_sp_level"])


def _should_skip_day(
    settlement_date: str,
    include_bmu_sp: bool,
    include_baselines: bool,
    force: bool,
    db_path: Path | None = None,
    include_boa: bool = False,
) -> bool:
    if force:
        return False
    return _should_skip_day_row(
        _get_existing_day(settlement_date, db_path),
        include_bmu_sp,
        include_baselines,
        force,
        include_boa=include_boa,
    )


def _load_bmu_lookups(
    db_path: Path | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Load BMU -> GSP group and BMU -> lead_party_id lookup maps from SQLite."""
    bmu_gsp: dict[str, str] = {}
    bmu_party: dict[str, str] = {}
    with get_conn(db_path) as conn:
        for row in conn.execute(
            "SELECT elexon_bmu_id, gsp_group_id, lead_party_id FROM bmus"
        ).fetchall():
            bmu_id = row["elexon_bmu_id"]
            if not bmu_id:
                continue
            gsp = normalize_gsp_group(row["gsp_group_id"])
            if gsp:
                bmu_gsp[bmu_id] = gsp
            party = (row["lead_party_id"] or "").strip()
            if party:
                bmu_party[bmu_id] = party

        # Backfill any V__* -> sec_party_id present in sbmu_baseline_sp but missing in bmus
        for row in conn.execute(
            "SELECT DISTINCT sec_bmu_id, sec_party_id FROM sbmu_baseline_sp "
            "WHERE sec_bmu_id != '' AND sec_party_id != ''"
        ).fetchall():
            bmu_id = row["sec_bmu_id"]
            if bmu_id not in bmu_party:
                bmu_party[bmu_id] = row["sec_party_id"]

    return bmu_gsp, bmu_party


def _get_day_sps(
    settlement_date: str,
    db_path: Path | None = None,
) -> list[int]:
    """Return settlement periods for a date from sp_market_data, or 1..48 by default."""
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT sp FROM sp_market_data WHERE settlement_date = ? ORDER BY sp",
            (settlement_date,),
        ).fetchall()
    if rows:
        return [int(r["sp"]) for r in rows]
    return list(range(1, 49))


def _persist_boa_day(
    conn: object,
    settlement_date: str,
    sp_summary_rows: list[tuple[object, ...]],
    gsp_summary_rows: list[tuple[object, ...]],
    vtp_boa_rows: list[tuple[object, ...]],
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        "DELETE FROM sp_balancing_summary WHERE settlement_date = ?",
        (settlement_date,),
    )
    conn.executemany(  # type: ignore[attr-defined]
        """
        INSERT OR REPLACE INTO sp_balancing_summary (
            settlement_date, sp, offer_mwh, bid_mwh, net_boa_mwh,
            offer_so_mwh, offer_energy_mwh, bid_so_mwh, bid_energy_mwh,
            offer_vwap, bid_vwap, offer_so_vwap, offer_energy_vwap,
            bid_so_vwap, bid_energy_vwap, max_offer_price, min_bid_price,
            offer_cost_gbp, bid_cost_gbp, offer_count, bid_count,
            bsad_offer_mwh, bsad_bid_mwh
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        sp_summary_rows,
    )

    conn.execute(  # type: ignore[attr-defined]
        "DELETE FROM gsp_balancing_summary WHERE settlement_date = ?",
        (settlement_date,),
    )
    conn.executemany(  # type: ignore[attr-defined]
        """
        INSERT OR REPLACE INTO gsp_balancing_summary (
            settlement_date, sp, gsp_group, offer_mwh, bid_mwh,
            offer_so_mwh, bid_so_mwh, offer_vwap, bid_vwap,
            offer_cost_gbp, bid_cost_gbp, action_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        gsp_summary_rows,
    )

    conn.execute(  # type: ignore[attr-defined]
        "DELETE FROM vtp_boa_sp WHERE settlement_date = ?",
        (settlement_date,),
    )
    conn.executemany(  # type: ignore[attr-defined]
        """
        INSERT OR REPLACE INTO vtp_boa_sp (
            settlement_date, sp, bid_offer, sequence_number, bmu_id,
            sec_party_id, gsp_group, acceptance_id, bid_offer_pair_id,
            so_flag, cadl_flag, stor_flag, repriced_flag, original_price,
            final_price, volume, tlm_adjusted_volume, tlm_adjusted_cost
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        vtp_boa_rows,
    )


async def ingest_boa_day(
    client: httpx.AsyncClient,
    settlement_date: str,
    force: bool = False,
    db_path: Path | None = None,
    sp_concurrency: int = 12,
) -> dict[str, object]:
    """Fetch and persist only BMRS ISPSTACK BOA data for a single settlement date."""
    existing = None if force else _get_existing_day(settlement_date, db_path)
    if not force and existing is not None and bool(existing.get("has_boa")):
        return {"date": settlement_date, "status": "skipped"}

    sps = _get_day_sps(settlement_date, db_path)
    stack_by_sp = await fetch_ispstack_day(
        client,
        settlement_date,
        sps=sps,
        concurrency=sp_concurrency,
    )
    bmu_gsp, bmu_party = _load_bmu_lookups(db_path)
    sp_summary_rows, gsp_summary_rows, vtp_boa_rows = aggregate_ispstack_day(
        settlement_date,
        stack_by_sp,
        bmu_gsp_map=bmu_gsp,
        bmu_party_map=bmu_party,
    )
    now = _utc_now()
    with get_conn(db_path) as conn:
        _persist_boa_day(
            conn, settlement_date, sp_summary_rows, gsp_summary_rows, vtp_boa_rows
        )
        conn.execute(
            """
            INSERT INTO ingested_days (
                settlement_date, run_type, has_boa, ingested_at
            ) VALUES (?, '', 1, ?)
            ON CONFLICT(settlement_date) DO UPDATE SET
                has_boa = MAX(ingested_days.has_boa, 1),
                ingested_at = excluded.ingested_at
            """,
            (settlement_date, now),
        )
    return {
        "date": settlement_date,
        "status": "ingested",
        "boa_sp_rows": len(sp_summary_rows),
        "boa_gsp_rows": len(gsp_summary_rows),
        "vtp_boa_rows": len(vtp_boa_rows),
    }


async def ingest_day(
    client: httpx.AsyncClient,
    settlement_date: str,
    include_bmu_sp: bool = True,
    include_baselines: bool = False,
    include_boa: bool = False,
    boa_only: bool = False,
    force: bool = False,
    db_path: Path | None = None,
    boa_sp_concurrency: int = 12,
) -> dict[str, object]:
    """Fetch and store SAA-I014 (and optionally BMRS ISPSTACK BOA) data for one date."""
    if boa_only:
        return await ingest_boa_day(
            client,
            settlement_date,
            force=force,
            db_path=db_path,
            sp_concurrency=boa_sp_concurrency,
        )

    existing = None if force else _get_existing_day(settlement_date, db_path)
    if _should_skip_day_row(
        existing,
        include_bmu_sp,
        include_baselines,
        force,
        include_boa=include_boa,
    ):
        return {"date": settlement_date, "status": "skipped"}

    # Fast path: party-level, sp-level (and bmu_sp if requested) already cached;
    # only fetch missing supplemental datasets (SBMU baselines and/or BOA stack).
    need_baselines = include_baselines and not bool(
        existing and existing["has_sbmu_baselines"]
    )
    need_boa = include_boa and not bool(existing and existing.get("has_boa"))
    only_supplemental = (
        not force
        and existing is not None
        and bool(existing["has_party_level"])
        and bool(existing["has_sp_level"])
        and (not include_bmu_sp or bool(existing["has_bmu_sp"]))
        and (need_baselines or need_boa)
    )
    if only_supplemental:
        assert existing is not None
        run_type = str(existing["run_type"])
        baseline_rows: list[tuple[object, ...]] = []
        boa_sp_rows: list[tuple[object, ...]] = []
        boa_gsp_rows: list[tuple[object, ...]] = []
        vtp_boa_rows: list[tuple[object, ...]] = []

        if need_baselines:
            sbmu_baselines = await stream_sbmu_baselines(
                client, settlement_date, run_type
            )
            baseline_rows = _build_sbmu_baseline_rows(
                settlement_date, run_type, sbmu_baselines
            )

        if need_boa:
            sps = _get_day_sps(settlement_date, db_path)
            stack_by_sp = await fetch_ispstack_day(
                client,
                settlement_date,
                sps=sps,
                concurrency=boa_sp_concurrency,
            )
            bmu_gsp, bmu_party = _load_bmu_lookups(db_path)
            boa_sp_rows, boa_gsp_rows, vtp_boa_rows = aggregate_ispstack_day(
                settlement_date,
                stack_by_sp,
                bmu_gsp_map=bmu_gsp,
                bmu_party_map=bmu_party,
            )

        now = _utc_now()
        with get_conn(db_path) as conn:
            if need_baselines:
                conn.execute(
                    "DELETE FROM sbmu_baseline_sp WHERE settlement_date = ?",
                    (settlement_date,),
                )
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO sbmu_baseline_sp (
                        settlement_date, sp, sec_bmu_id, run_type, sec_party_id,
                        gsp_group, pc_flag, fpn, qme, sev, qm, qdei, qsd, qcv,
                        wmi, wmi_flag
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    baseline_rows,
                )
            if need_boa:
                _persist_boa_day(
                    conn, settlement_date, boa_sp_rows, boa_gsp_rows, vtp_boa_rows
                )
            conn.execute(
                """
                UPDATE ingested_days
                SET has_sbmu_baselines = MAX(has_sbmu_baselines, ?),
                    has_boa = MAX(has_boa, ?),
                    ingested_at = ?
                WHERE settlement_date = ?
                """,
                (int(need_baselines), int(need_boa), now, settlement_date),
            )
        return {
            "date": settlement_date,
            "status": "ingested",
            "run_type": run_type,
            "bmu_sp_rows": 0,
            "party_rows": 0,
            "baseline_rows": len(baseline_rows),
            "boa_sp_rows": len(boa_sp_rows),
            "boa_gsp_rows": len(boa_gsp_rows),
            "vtp_boa_rows": len(vtp_boa_rows),
        }

    resolved = await resolve_best_run_type(client, settlement_date)
    if resolved is None:
        return {"date": settlement_date, "status": "unavailable"}

    run_type, party_payload = resolved
    sp_payload = await fetch_i014_dataset(
        client, "settlement-period-level", settlement_date, run_type
    )
    ps_payload = (
        await fetch_i014_dataset(
            client, "primary-secondary-bm-unit-level", settlement_date, run_type
        )
        if include_bmu_sp
        else None
    )
    sbmu_baselines = (
        await stream_sbmu_baselines(client, settlement_date, run_type)
        if include_baselines
        else None
    )

    header = party_payload.get("settlementReportHeader", {})
    created_dt = header.get("createdDateTime", "")
    now = _utc_now()

    # Build SP market rows & SSC lookup
    ssc_by_sp: dict[int, float] = {}
    sp_rows = []
    for sp_item in sp_payload.get("settlementPeriods", []):
        sp_num = int(sp_item["sp"])
        info = sp_item.get("settlementPeriodInformation", {})
        ssc = _safe_float(info.get("ssc"))
        ssc_by_sp[sp_num] = ssc
        sp_rows.append(
            (
                settlement_date,
                sp_num,
                run_type,
                ssc,
                _safe_float(info.get("sbp")),
                _safe_float(info.get("ssp")),
                _safe_float(info.get("mpj")),
                _safe_float(info.get("totDemand")),
                _safe_float(info.get("totGen")),
                _safe_float(info.get("nivj")),
                _safe_float(info.get("qcvj")),
                _safe_float(info.get("sccj")),
                _safe_float(info.get("scvj")),
                _safe_float(info.get("sdcj")),
                _safe_float(info.get("cmpj")),
            )
        )

    # Party daily settlement rows (only persist active/non-zero compensation or imbalance)
    party_rows = []
    for p in party_payload.get("bscParties", []):
        sccp = _safe_float(p.get("sccp"))
        scvp = _safe_float(p.get("scvp"))
        caeip = _safe_float(p.get("caeip"))
        cbmp = _safe_float(p.get("cbmp"))
        rcrcp = _safe_float(p.get("rcrcp"))
        cndp = _safe_float(p.get("cndp"))
        if any(abs(v) > 1e-6 for v in (sccp, scvp, caeip, cbmp, rcrcp, cndp)):
            party_rows.append(
                (
                    settlement_date,
                    p["bscPartyId"],
                    run_type,
                    sccp,
                    scvp,
                    caeip,
                    cbmp,
                    rcrcp,
                    cndp,
                )
            )

    # Granular Primary-Secondary BMU × SP rows
    bmu_sp_rows = []
    if ps_payload is not None:
        for pair in ps_payload.get("primarySecondaryBMUnits", []):
            pri_party = pair.get("priBscPartyId") or ""
            pri_bmu = pair.get("priBmuId") or ""
            sec_party = pair.get("secBscPartyId") or ""
            sec_bmu = pair.get("secBmuId") or ""
            gsp = extract_gsp_group(sec_bmu) or extract_gsp_group(pri_bmu)
            for row in pair.get("primarySecondaryBMUnitLevelData", []):
                sp_num = int(row["sp"])
                vbmusdv = _safe_float(row.get("vbmusdviji2"))
                sp_prop = _safe_float(row.get("spiji2"))
                qsd = _safe_float(row.get("qsdiji2"))
                qcv = _safe_float(row.get("qcviji2"))
                if abs(qcv) < 1e-9 and abs(qsd) < 1e-9 and abs(vbmusdv) < 1e-9:
                    continue
                ssc = ssc_by_sp.get(sp_num, 0.0)
                bmu_sp_rows.append(
                    (
                        settlement_date,
                        sp_num,
                        pri_bmu,
                        sec_bmu,
                        run_type,
                        pri_party,
                        sec_party,
                        gsp,
                        vbmusdv,
                        sp_prop,
                        qsd,
                        qcv,
                        ssc,
                        qcv * ssc,
                    )
                )

    baseline_rows = (
        _build_sbmu_baseline_rows(settlement_date, run_type, sbmu_baselines)
        if sbmu_baselines is not None
        else []
    )

    boa_sp_rows: list[tuple[object, ...]] = []
    boa_gsp_rows: list[tuple[object, ...]] = []
    vtp_boa_rows: list[tuple[object, ...]] = []
    if include_boa:
        day_sps = sorted(ssc_by_sp) if ssc_by_sp else list(range(1, 49))
        stack_by_sp = await fetch_ispstack_day(
            client,
            settlement_date,
            sps=day_sps,
            concurrency=boa_sp_concurrency,
        )
        bmu_gsp, bmu_party = _load_bmu_lookups(db_path)
        for r in baseline_rows:
            sec_bmu = str(r[2])
            sec_party = str(r[4])
            if sec_bmu and sec_party and sec_bmu not in bmu_party:
                bmu_party[sec_bmu] = sec_party
        boa_sp_rows, boa_gsp_rows, vtp_boa_rows = aggregate_ispstack_day(
            settlement_date,
            stack_by_sp,
            bmu_gsp_map=bmu_gsp,
            bmu_party_map=bmu_party,
        )

    with get_conn(db_path) as conn:
        conn.execute(
            "DELETE FROM sp_market_data WHERE settlement_date = ?", (settlement_date,)
        )
        conn.executemany(
            """
            INSERT INTO sp_market_data (
                settlement_date, sp, run_type, ssc, sbp, ssp, mpj,
                tot_demand, tot_gen, nivj, qcvj, sccj, scvj, sdcj, cmpj
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sp_rows,
        )

        conn.execute(
            "DELETE FROM party_daily_settlement WHERE settlement_date = ?",
            (settlement_date,),
        )
        conn.executemany(
            """
            INSERT INTO party_daily_settlement (
                settlement_date, party_id, run_type, sccp, scvp, caeip, cbmp, rcrcp, cndp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            party_rows,
        )

        if ps_payload is not None:
            conn.execute(
                "DELETE FROM bmu_sp_compensation WHERE settlement_date = ?",
                (settlement_date,),
            )
            conn.executemany(
                """
                INSERT INTO bmu_sp_compensation (
                    settlement_date, sp, pri_bmu_id, sec_bmu_id, run_type,
                    pri_party_id, sec_party_id, gsp_group,
                    vbmusdv, sp_proportion, qsd, qcv, ssc, comp_cashflow
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                bmu_sp_rows,
            )

        if sbmu_baselines is not None:
            conn.execute(
                "DELETE FROM sbmu_baseline_sp WHERE settlement_date = ?",
                (settlement_date,),
            )
            conn.executemany(
                """
                INSERT OR REPLACE INTO sbmu_baseline_sp (
                    settlement_date, sp, sec_bmu_id, run_type, sec_party_id,
                    gsp_group, pc_flag, fpn, qme, sev, qm, qdei, qsd, qcv,
                    wmi, wmi_flag
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                baseline_rows,
            )

        if include_boa:
            _persist_boa_day(
                conn, settlement_date, boa_sp_rows, boa_gsp_rows, vtp_boa_rows
            )

        has_bmu_sp = 1 if ps_payload is not None else 0
        has_sbmu_baselines = 1 if sbmu_baselines is not None else 0
        has_boa = 1 if include_boa else 0

        conn.execute(
            """
            INSERT INTO ingested_days (
                settlement_date, run_type, has_bmu_sp, has_party_level,
                has_sp_level, has_sbmu_baselines, has_boa, created_date_time, ingested_at
            ) VALUES (?, ?, ?, 1, 1, ?, ?, ?, ?)
            ON CONFLICT(settlement_date) DO UPDATE SET
                run_type = excluded.run_type,
                has_bmu_sp = MAX(ingested_days.has_bmu_sp, excluded.has_bmu_sp),
                has_party_level = 1,
                has_sp_level = 1,
                has_sbmu_baselines = MAX(ingested_days.has_sbmu_baselines, excluded.has_sbmu_baselines),
                has_boa = MAX(ingested_days.has_boa, excluded.has_boa),
                created_date_time = excluded.created_date_time,
                ingested_at = excluded.ingested_at
            """,
            (
                settlement_date,
                run_type,
                has_bmu_sp,
                has_sbmu_baselines,
                has_boa,
                created_dt,
                now,
            ),
        )

    return {
        "date": settlement_date,
        "status": "ingested",
        "run_type": run_type,
        "bmu_sp_rows": len(bmu_sp_rows),
        "party_rows": len(party_rows),
        "baseline_rows": len(baseline_rows),
        "boa_sp_rows": len(boa_sp_rows),
        "boa_gsp_rows": len(boa_gsp_rows),
        "vtp_boa_rows": len(vtp_boa_rows),
    }


def date_list(start_date: str, end_date: str, step_days: int = 1) -> list[str]:
    start = dt.date.fromisoformat(start_date)
    end = dt.date.fromisoformat(end_date)
    out: list[str] = []
    cur = start
    while cur <= end:
        out.append(cur.isoformat())
        cur += dt.timedelta(days=step_days)
    return out


async def ingest_date_range(
    start_date: str = "",
    end_date: str = "",
    include_bmu_sp: bool = True,
    include_baselines: bool = False,
    include_boa: bool = False,
    boa_only: bool = False,
    step_days: int = 1,
    concurrency: int = 4,
    boa_sp_concurrency: int = 12,
    force: bool = False,
    db_path: Path | None = None,
    dates: list[str] | None = None,
    progress_cb: Callable[[IngestProgress], None] | None = None,
) -> IngestProgress:
    """Ingest a range (or explicit list) of settlement dates concurrently."""
    init_db(db_path)
    target_dates = list(dates) if dates is not None else date_list(start_date, end_date, step_days)
    range_label = (
        f"{target_dates[0]} to {target_dates[-1]}"
        if target_dates
        else f"{start_date} to {end_date}"
    )
    prog = IngestProgress(
        status="running",
        total_days=len(target_dates),
        started_at=_utc_now(),
        message=f"Syncing {len(target_dates)} settlement days ({range_label})",
    )
    if progress_cb:
        progress_cb(prog)

    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(follow_redirects=True) as client:
        async def _worker(d: str) -> None:
            async with sem:
                prog.current_date = d
                try:
                    res = await ingest_day(
                        client,
                        d,
                        include_bmu_sp=include_bmu_sp,
                        include_baselines=include_baselines,
                        include_boa=include_boa,
                        boa_only=boa_only,
                        force=force,
                        db_path=db_path,
                        boa_sp_concurrency=boa_sp_concurrency,
                    )
                    if res["status"] == "skipped":
                        prog.skipped_days += 1
                    elif res["status"] == "unavailable":
                        prog.failed_days.append(f"{d} (not published yet)")
                except Exception as exc:  # noqa: BLE001
                    prog.failed_days.append(f"{d} ({type(exc).__name__}: {exc})")
                finally:
                    prog.completed_days += 1
                    if progress_cb:
                        progress_cb(prog)

        await asyncio.gather(*(_worker(d) for d in target_dates))

    prog.status = "completed"
    prog.finished_at = _utc_now()
    prog.message = (
        f"Processed {prog.completed_days}/{prog.total_days} days "
        f"({prog.skipped_days} cached, {len(prog.failed_days)} unavailable/failed)."
    )
    if progress_cb:
        progress_cb(prog)
    return prog


async def _cli_main() -> None:
    parser = argparse.ArgumentParser(description="Ingest live Elexon SAA-I014 VTP data.")
    parser.add_argument("--sync-ref", action="store_true", help="Sync BSC Signatories & BMUs")
    parser.add_argument("--start", type=str, help="Start settlement date (YYYY-MM-DD)")
    parser.add_argument("--end", type=str, help="End settlement date (YYYY-MM-DD)")
    parser.add_argument(
        "--dates",
        type=str,
        help="Comma-separated list of settlement dates (YYYY-MM-DD,YYYY-MM-DD,...)",
    )
    parser.add_argument(
        "--macro-only",
        action="store_true",
        help="Only ingest party-level + SP-level (skip large BMU×SP files)",
    )
    parser.add_argument(
        "--baselines",
        action="store_true",
        help="Stream bm-unit-level to ingest Secondary BMU (V__*) baselines (sev/qm/wmi)",
    )
    parser.add_argument(
        "--boa",
        action="store_true",
        help="Also fetch BMRS Settlement Stack (ISPSTACK) BOA summaries & V__* BOAs",
    )
    parser.add_argument(
        "--boa-only",
        action="store_true",
        help="Only fetch BMRS Settlement Stack (ISPSTACK) BOA data for the target dates",
    )
    parser.add_argument("--step", type=int, default=1, help="Day step interval (default 1)")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    init_db()
    if args.sync_ref:
        counts = await sync_reference_data()
        print(f"Reference sync complete: {counts}")

    explicit_dates: list[str] = []
    if args.dates:
        explicit_dates.extend(
            d.strip() for d in args.dates.split(",") if d.strip()
        )
    if args.start and args.end:
        explicit_dates.extend(date_list(args.start, args.end, args.step))

    if explicit_dates:
        # Deduplicate while keeping chronological order
        target_dates = sorted(set(explicit_dates))

        def _log(p: IngestProgress) -> None:
            if (
                p.completed_days > 0
                and (
                    p.total_days <= 40
                    or p.completed_days % 5 == 0
                    or p.completed_days == p.total_days
                )
            ):
                print(
                    f"[{p.completed_days}/{p.total_days}] latest={p.current_date} "
                    f"skipped={p.skipped_days} failed={len(p.failed_days)}",
                    flush=True,
                )

        res = await ingest_date_range(
            include_bmu_sp=not args.macro_only,
            include_baselines=args.baselines,
            include_boa=args.boa or args.boa_only,
            boa_only=args.boa_only,
            concurrency=args.concurrency,
            force=args.force,
            dates=target_dates,
            progress_cb=_log,
        )
        print(res.message, flush=True)
        if res.failed_days:
            print("Failed days:", res.failed_days, flush=True)


if __name__ == "__main__":
    asyncio.run(_cli_main())
