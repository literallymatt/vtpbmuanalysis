"""Live clients for Elexon SAA-I014, BMRS BMU Reference, and BSC Signatories."""

from __future__ import annotations

import asyncio
import html as html_lib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

SAA_BASE_URL = "https://data.elexon.co.uk/saa/api/v1/i014"
BMRS_BMU_URL = "https://data.elexon.co.uk/bmrs/api/v1/reference/bmunits/all"
BMRS_ISPSTACK_URL = (
    "https://data.elexon.co.uk/bmrs/api/v1/balancing/settlement/stack/all"
)
BSC_SIGNATORIES_URL = (
    "https://www.elexon.co.uk/bsc/about/elexon-key-contacts/"
    "bsc-signatories-qualified-persons/?signatory_id=all"
)

# Best-to-initial settlement run priority order
RUN_TYPE_PRIORITY = ("RF", "R3", "R2", "R1", "SF", "II")

GSP_GROUP_NAMES: dict[str, str] = {
    "A": "Eastern",
    "B": "East Midlands",
    "C": "London",
    "D": "Merseyside & North Wales",
    "E": "Midlands",
    "F": "North Eastern",
    "G": "North Western",
    "H": "Southern",
    "J": "South Eastern",
    "K": "South Wales",
    "L": "South Western",
    "M": "Yorkshire",
    "N": "South Scotland",
    "P": "North Scotland",
}

ROLE_DESCRIPTIONS: dict[str, str] = {
    "VT": "Virtual Trading Party",
    "VP": "Virtual Lead Party",
    "AV": "Asset Metering VLP",
    "TS": "Supplier",
    "TG": "Generator",
    "TN": "Non-Physical Trader",
    "BP": "BSC Party",
    "MV": "Metered Volume Reallocator",
    "EN": "Energy Contract Volume Notification Agent",
    "EV": "Embedded Generator / Exempt Export",
    "EC": "Energy Account / CVA",
}


@dataclass
class SignatoryRecord:
    party_id: str
    company_name: str
    address: str
    roles: list[str]

    @property
    def is_vtp(self) -> bool:
        return "VT" in self.roles

    @property
    def is_vlp(self) -> bool:
        return "VP" in self.roles

    @property
    def is_amvlp(self) -> bool:
        return "AV" in self.roles

    @property
    def is_supplier(self) -> bool:
        return "TS" in self.roles


def parse_bsc_signatories_html(raw_html: str) -> list[SignatoryRecord]:
    """Parse Elexon's official BSC Signatories & Qualified Persons HTML directory."""
    pattern = re.compile(
        r"<tr>\s*<td class=\"title\">(.*?)</td>\s*<td>(.*?)</td>\s*<td>(.*?)</td>\s*<td>(.*?)</td>",
        re.DOTALL,
    )
    records: list[SignatoryRecord] = []
    seen: set[str] = set()
    for name_raw, pid_raw, addr_raw, roles_raw in pattern.findall(raw_html):
        company_name = html_lib.unescape(re.sub(r"<[^>]+>", "", name_raw)).strip()
        party_id = html_lib.unescape(re.sub(r"<[^>]+>", "", pid_raw)).strip()
        address = " ".join(
            html_lib.unescape(re.sub(r"<[^>]+>", "", addr_raw)).split()
        )
        roles_text = html_lib.unescape(re.sub(r"<[^>]+>", "", roles_raw))
        roles = [r.strip() for r in roles_text.split(",") if r.strip()]
        if not party_id or party_id in seen:
            continue
        seen.add(party_id)
        records.append(
            SignatoryRecord(
                party_id=party_id,
                company_name=company_name or party_id,
                address=address,
                roles=roles,
            )
        )
    return records


def extract_gsp_group(bmu_id: str) -> str:
    """Extract single-letter GB GSP Group code from V__X... or 2__X... BMU ID."""
    if not bmu_id:
        return ""
    if len(bmu_id) >= 4 and bmu_id[1:3] == "__":
        code = bmu_id[3].upper()
        if code in GSP_GROUP_NAMES:
            return code
    return ""


def normalize_gsp_group(gsp_group_id: str | None) -> str:
    """Normalize a BMRS GSP Group ID (e.g. '_A' or 'A') to a single-letter code."""
    if not gsp_group_id:
        return ""
    code = gsp_group_id.strip().lstrip("_").upper()
    return code if code in GSP_GROUP_NAMES else ""


async def fetch_bsc_signatories(client: httpx.AsyncClient) -> list[SignatoryRecord]:
    resp = await client.get(
        BSC_SIGNATORIES_URL,
        headers={"User-Agent": "vtpbmuanalysis/0.1 (Elexon BSC research)"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return parse_bsc_signatories_html(resp.text)


async def fetch_bmu_reference(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    resp = await client.get(
        BMRS_BMU_URL,
        headers={"Accept": "application/json"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()


def preferred_runs_for_date(settlement_date: str) -> tuple[str, ...]:
    """Order Elexon settlement run types by expected availability for a date's age."""
    import datetime as dt

    try:
        age = (dt.date.today() - dt.date.fromisoformat(settlement_date)).days
    except ValueError:
        return RUN_TYPE_PRIORITY

    if age >= 425:
        return ("RF", "R3", "R2", "R1", "SF", "II")
    if age >= 215:
        return ("R3", "RF", "R2", "R1", "SF", "II")
    if age >= 120:
        return ("R2", "R3", "R1", "SF", "RF", "II")
    if age >= 55:
        return ("R1", "R2", "SF", "R3", "II", "RF")
    if age >= 22:
        return ("SF", "R1", "II", "R2", "R3", "RF")
    return ("II", "SF", "R1", "R2", "R3", "RF")


async def resolve_best_run_type(
    client: httpx.AsyncClient,
    settlement_date: str,
    preferred_runs: tuple[str, ...] | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """Find the most reconciled available settlement run for a date via party-level."""
    runs = preferred_runs or preferred_runs_for_date(settlement_date)
    for run_type in runs:
        url = f"{SAA_BASE_URL}/party-level/{settlement_date}/{run_type}"
        for attempt in range(2):
            try:
                resp = await client.get(
                    url, headers={"Accept": "application/json"}, timeout=30.0
                )
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == 0:
                    continue
                break
            if resp.status_code == 200:
                return run_type, resp.json()
            if resp.status_code in (404, 400):
                break
            if resp.status_code >= 500 and attempt == 0:
                continue
            resp.raise_for_status()
    return None


async def fetch_i014_dataset(
    client: httpx.AsyncClient,
    dataset: str,
    settlement_date: str,
    run_type: str,
) -> dict[str, Any]:
    url = f"{SAA_BASE_URL}/{dataset}/{settlement_date}/{run_type}"
    resp = await client.get(url, headers={"Accept": "application/json"}, timeout=60.0)
    resp.raise_for_status()
    return resp.json()


_PARTY_START_RE = re.compile(r'\{\s*"bscPartyId"\s*:')


def _extract_sbmu_records_from_party(
    party: dict[str, Any], extracted: list[dict[str, Any]]
) -> None:
    pid = party.get("bscPartyId") or ""
    for sp_block in party.get("bmUnitSettlementPeriods", []):
        sp_num = int(sp_block.get("sp", 0))
        if sp_num <= 0:
            continue
        for bmu in sp_block.get("bmUnitPeriodData", []):
            bmu_id = bmu.get("bmUnitId") or ""
            if not bmu_id.startswith("V__"):
                continue
            extracted.append(
                {
                    "sp": sp_num,
                    "sec_party_id": pid,
                    "sec_bmu_id": bmu_id,
                    "pc_flag": bmu.get("pcFlag") or "",
                    "fpn": bmu.get("fpnij"),
                    "qme": bmu.get("qmeij"),
                    "sev": bmu.get("sevij"),
                    "qm": bmu.get("qmij"),
                    "qdei": bmu.get("qdei2j"),
                    "qsd": bmu.get("qsdij"),
                    "qcv": bmu.get("qcviji2"),
                    "wmi": bmu.get("wmi2j"),
                    "wmi_flag": bmu.get("wmi2jF"),
                }
            )


async def _parse_sbmu_baselines_stream(
    chunks: Any,
) -> list[dict[str, Any]]:
    """Parse streamed JSON text chunks from bm-unit-level into V__* SBMU records.

    Uses a fast C-speed party-boundary scanner (~1s per 380MB) when party objects
    begin with `{"bscPartyId":`, with automatic fallback to a general brace-depth
    JSON object scanner if the upstream key order differs.
    """
    import json

    extracted: list[dict[str, Any]] = []
    decoder = json.JSONDecoder()

    in_parties = False
    mode: str | None = None  # "fast" | "brace"
    prefix_buf = ""

    # Fast-mode state
    fast_buf = ""
    scan_from = 1

    # Fallback brace-depth state
    in_string = False
    escape = False
    brace_depth = 0
    party_buf: list[str] = []

    def _flush_fast_segment(seg: str) -> None:
        if '"V__' not in seg:
            return
        party, _ = decoder.raw_decode(seg, 0)
        _extract_sbmu_records_from_party(party, extracted)

    def _flush_brace_obj(raw_obj: str) -> None:
        if '"V__' not in raw_obj:
            return
        party = json.loads(raw_obj)
        _extract_sbmu_records_from_party(party, extracted)

    async for chunk in chunks:
        if not in_parties:
            prefix_buf += chunk
            marker = prefix_buf.find('"bscParties"')
            if marker == -1:
                prefix_buf = prefix_buf[-64:]
                continue
            arr_start = prefix_buf.find("[", marker)
            if arr_start == -1:
                continue
            in_parties = True
            chunk = prefix_buf[arr_start + 1 :]
            prefix_buf = ""

        if mode is None:
            prefix_buf += chunk
            stripped = prefix_buf.lstrip()
            if not stripped:
                continue
            if stripped[0] == "]":
                return extracted
            if stripped[0] == "{":
                if ":" not in stripped and "}" not in stripped:
                    # Wait for enough bytes to inspect first key
                    continue
                if _PARTY_START_RE.match(stripped):
                    mode = "fast"
                    fast_buf = stripped
                    scan_from = 1
                    chunk = ""
                    prefix_buf = ""
                else:
                    mode = "brace"
                    chunk = stripped
                    prefix_buf = ""
            else:
                mode = "brace"
                chunk = stripped
                prefix_buf = ""

        if mode == "fast":
            if chunk:
                fast_buf += chunk
            prev = 0
            search_start = max(1, scan_from - 32)
            for m in _PARTY_START_RE.finditer(fast_buf, search_start):
                pos = m.start()
                if pos > prev:
                    _flush_fast_segment(fast_buf[prev:pos])
                    prev = pos
            if prev > 0:
                fast_buf = fast_buf[prev:]
            scan_from = len(fast_buf)
            continue

        # Fallback brace-depth scanner
        i = 0
        n = len(chunk)
        obj_start = 0 if brace_depth > 0 else -1
        while i < n:
            ch = chunk[i]
            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
            else:
                if ch == '"':
                    in_string = True
                elif ch == "{":
                    if brace_depth == 0:
                        obj_start = i
                        party_buf = []
                    brace_depth += 1
                elif ch == "}":
                    brace_depth -= 1
                    if brace_depth == 0 and obj_start != -1:
                        party_buf.append(chunk[obj_start : i + 1])
                        _flush_brace_obj("".join(party_buf))
                        party_buf = []
                        obj_start = -1
                elif ch == "]" and brace_depth == 0:
                    return extracted
            i += 1

        if brace_depth > 0 and obj_start != -1:
            party_buf.append(chunk[obj_start:])

    if mode == "fast" and fast_buf:
        _flush_fast_segment(fast_buf)
    elif mode is None and prefix_buf:
        stripped = prefix_buf.lstrip()
        if stripped.startswith("{") and '"V__' in stripped:
            party, _ = decoder.raw_decode(stripped, 0)
            _extract_sbmu_records_from_party(party, extracted)

    return extracted


async def stream_sbmu_baselines(
    client: httpx.AsyncClient,
    settlement_date: str,
    run_type: str,
) -> list[dict[str, Any]]:
    """Stream bm-unit-level and extract only Secondary BMU (V__*) records cleanly.

    bm-unit-level payloads are ~350-400 MB uncompressed across ~500 parties.
    We stream text chunks, isolate each top-level party object inside `bscParties`,
    skip any party buffer that does not reference a `V__` Secondary BMU without
    JSON-parsing it, and extract only the Secondary BMU settlement period records.
    """
    import asyncio

    url = f"{SAA_BASE_URL}/bm-unit-level/{settlement_date}/{run_type}"
    timeout = httpx.Timeout(30.0, read=180.0)
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            async with client.stream(
                "GET", url, headers={"Accept": "application/json"}, timeout=timeout
            ) as resp:
                resp.raise_for_status()
                return await _parse_sbmu_baselines_stream(
                    resp.aiter_text(chunk_size=262144)
                )
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            last_exc = exc
            if attempt < 2:
                await asyncio.sleep(2.0 * (attempt + 1))
                continue
            raise
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            if exc.response.status_code >= 500 and attempt < 2:
                await asyncio.sleep(2.0 * (attempt + 1))
                continue
            raise
    assert last_exc is not None
    raise last_exc


async def fetch_ispstack_sp(
    client: httpx.AsyncClient,
    bid_offer: str,
    settlement_date: str,
    sp: int,
    max_retries: int = 3,
    retry_backoff: float = 0.75,
) -> list[dict[str, Any]]:
    """Fetch BMRS Settlement Stack (ISPSTACK) rows for a single (bid_offer, date, SP).

    Returns an empty list on 404/400 (e.g. non-existent SP 47-50 on clock-change days).
    Retries with backoff on 5xx, 429, timeout, or transient network errors.
    """
    if bid_offer not in ("offer", "bid"):
        raise ValueError(f"bid_offer must be 'offer' or 'bid', got {bid_offer!r}")

    url = f"{BMRS_ISPSTACK_URL}/{bid_offer}/{settlement_date}/{sp}"
    last_exc: Exception | None = None
    attempts = max(1, max_retries)
    for attempt in range(attempts):
        try:
            resp = await client.get(
                url, headers={"Accept": "application/json"}, timeout=30.0
            )
        except (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ) as exc:
            last_exc = exc
            if attempt < attempts - 1:
                await asyncio.sleep(retry_backoff * (attempt + 1))
                continue
            raise

        if resp.status_code == 200:
            payload = resp.json()
            if isinstance(payload, dict):
                data = payload.get("data")
                return data if isinstance(data, list) else []
            if isinstance(payload, list):
                return payload
            return []

        if resp.status_code in (400, 404):
            return []

        if resp.status_code == 429 or resp.status_code >= 500:
            last_exc = httpx.HTTPStatusError(
                f"HTTP {resp.status_code} for {url}",
                request=resp.request,
                response=resp,
            )
            if attempt < attempts - 1:
                await asyncio.sleep(retry_backoff * (attempt + 1))
                continue
            resp.raise_for_status()

        resp.raise_for_status()

    if last_exc is not None:
        raise last_exc
    return []


async def fetch_ispstack_day(
    client: httpx.AsyncClient,
    settlement_date: str,
    sps: Sequence[int] | None = None,
    concurrency: int = 12,
    max_retries: int = 3,
    retry_backoff: float = 0.75,
) -> dict[int, dict[str, list[dict[str, Any]]]]:
    """Fetch both offer and bid ISPSTACK rows across all settlement periods for a day."""
    target_sps = list(sps) if sps is not None else list(range(1, 49))
    sem = asyncio.Semaphore(max(1, concurrency))
    result: dict[int, dict[str, list[dict[str, Any]]]] = {
        int(sp): {"offer": [], "bid": []} for sp in target_sps
    }

    async def _fetch_one(sp_num: int, side: str) -> None:
        async with sem:
            rows = await fetch_ispstack_sp(
                client,
                side,
                settlement_date,
                sp_num,
                max_retries=max_retries,
                retry_backoff=retry_backoff,
            )
            result[sp_num][side] = rows

    tasks = [
        _fetch_one(int(sp), side)
        for sp in target_sps
        for side in ("offer", "bid")
    ]
    await asyncio.gather(*tasks)
    return result


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _to_float_or_none(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _to_int_or_none(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _to_flag_int(val: Any) -> int:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        return 1 if val else 0
    if isinstance(val, str):
        return 1 if val.strip().upper() in ("1", "T", "TRUE", "Y", "YES") else 0
    return int(bool(val))


def _weighted_vwap(rows: Sequence[tuple[float, float]]) -> float:
    """Volume-weighted average price using abs(volume) as weight so price sign is preserved."""
    total_w = 0.0
    weighted_sum = 0.0
    for vol, price in rows:
        w = abs(vol)
        if w > 1e-9:
            total_w += w
            weighted_sum += w * price
    return weighted_sum / total_w if total_w > 1e-9 else 0.0


def aggregate_ispstack_day(
    settlement_date: str,
    stack_by_sp: Mapping[int, Mapping[str, Sequence[Mapping[str, Any]]]],
    bmu_gsp_map: Mapping[str, str] | None = None,
    bmu_party_map: Mapping[str, str] | None = None,
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """Aggregate raw ISPSTACK rows for a day into DB row tuples.

    Returns `(sp_summary_rows, gsp_summary_rows, vtp_boa_rows)` matching the
    column order of `sp_balancing_summary`, `gsp_balancing_summary`, and `vtp_boa_sp`.
    """
    gsp_lookup = bmu_gsp_map or {}
    party_lookup = bmu_party_map or {}

    sp_summary_rows: list[tuple[Any, ...]] = []
    gsp_summary_rows: list[tuple[Any, ...]] = []
    vtp_boa_rows: list[tuple[Any, ...]] = []

    for sp_num in sorted(stack_by_sp):
        sides = stack_by_sp[sp_num]
        offers = sides.get("offer") or []
        bids = sides.get("bid") or []

        offer_mwh = 0.0
        offer_so_mwh = 0.0
        offer_energy_mwh = 0.0
        offer_cost_gbp = 0.0
        bsad_offer_mwh = 0.0
        offer_vp: list[tuple[float, float]] = []
        offer_so_vp: list[tuple[float, float]] = []
        offer_energy_vp: list[tuple[float, float]] = []
        offer_prices: list[float] = []

        bid_mwh = 0.0
        bid_so_mwh = 0.0
        bid_energy_mwh = 0.0
        bid_cost_gbp = 0.0
        bsad_bid_mwh = 0.0
        bid_vp: list[tuple[float, float]] = []
        bid_so_vp: list[tuple[float, float]] = []
        bid_energy_vp: list[tuple[float, float]] = []
        bid_prices: list[float] = []

        # Per-GSP accumulators for this SP
        gsp_acc: dict[str, dict[str, Any]] = {}

        def _get_gsp_bucket(gsp: str) -> dict[str, Any]:
            bucket = gsp_acc.get(gsp)
            if bucket is None:
                bucket = {
                    "offer_mwh": 0.0,
                    "bid_mwh": 0.0,
                    "offer_so_mwh": 0.0,
                    "bid_so_mwh": 0.0,
                    "offer_vp": [],
                    "bid_vp": [],
                    "offer_cost_gbp": 0.0,
                    "bid_cost_gbp": 0.0,
                    "action_count": 0,
                }
                gsp_acc[gsp] = bucket
            return bucket

        def _resolve_gsp(bmu_id: str) -> str:
            mapped = normalize_gsp_group(gsp_lookup.get(bmu_id))
            if mapped:
                return mapped
            extracted = extract_gsp_group(bmu_id)
            return extracted if extracted else "UNMAPPED"

        for side, rows in (("offer", offers), ("bid", bids)):
            for idx, row in enumerate(rows, start=1):
                bmu_id = str(row.get("id") or "").strip()
                vol = _to_float(row.get("volume"))
                orig_price = _to_float(row.get("originalPrice"))
                final_price = _to_float(row.get("finalPrice"), orig_price)
                so_flag = _to_flag_int(row.get("soFlag"))
                cadl_flag = _to_flag_int(row.get("cadlFlag"))
                stor_flag = _to_flag_int(row.get("storProviderFlag"))
                repriced_flag = _to_flag_int(row.get("repricedIndicator"))
                acceptance_id = _to_int_or_none(row.get("acceptanceId"))
                pair_id = _to_int_or_none(row.get("bidOfferPairId"))
                seq_num = _to_int_or_none(row.get("sequenceNumber"))
                if seq_num is None:
                    seq_num = idx
                cost = vol * final_price

                gsp = _resolve_gsp(bmu_id)
                gb = _get_gsp_bucket(gsp)
                gb["action_count"] += 1

                if side == "offer":
                    offer_mwh += vol
                    offer_cost_gbp += cost
                    if abs(vol) > 1e-9:
                        offer_vp.append((vol, final_price))
                        offer_prices.append(final_price)
                    if so_flag:
                        offer_so_mwh += vol
                        if abs(vol) > 1e-9:
                            offer_so_vp.append((vol, final_price))
                    else:
                        offer_energy_mwh += vol
                        if abs(vol) > 1e-9:
                            offer_energy_vp.append((vol, final_price))
                    if acceptance_id is None:
                        bsad_offer_mwh += vol

                    gb["offer_mwh"] += vol
                    gb["offer_cost_gbp"] += cost
                    if so_flag:
                        gb["offer_so_mwh"] += vol
                    if abs(vol) > 1e-9:
                        gb["offer_vp"].append((vol, final_price))
                else:
                    bid_mwh += vol
                    bid_cost_gbp += cost
                    if abs(vol) > 1e-9:
                        bid_vp.append((vol, final_price))
                        bid_prices.append(final_price)
                    if so_flag:
                        bid_so_mwh += vol
                        if abs(vol) > 1e-9:
                            bid_so_vp.append((vol, final_price))
                    else:
                        bid_energy_mwh += vol
                        if abs(vol) > 1e-9:
                            bid_energy_vp.append((vol, final_price))
                    if acceptance_id is None:
                        bsad_bid_mwh += vol

                    gb["bid_mwh"] += vol
                    gb["bid_cost_gbp"] += cost
                    if so_flag:
                        gb["bid_so_mwh"] += vol
                    if abs(vol) > 1e-9:
                        gb["bid_vp"].append((vol, final_price))

                if bmu_id.startswith("V__"):
                    vtp_gsp = (
                        normalize_gsp_group(gsp_lookup.get(bmu_id))
                        or extract_gsp_group(bmu_id)
                    )
                    sec_party_id = str(party_lookup.get(bmu_id) or "")
                    vtp_boa_rows.append(
                        (
                            settlement_date,
                            int(sp_num),
                            side,
                            seq_num,
                            bmu_id,
                            sec_party_id,
                            vtp_gsp,
                            acceptance_id,
                            pair_id,
                            so_flag,
                            cadl_flag,
                            stor_flag,
                            repriced_flag,
                            orig_price,
                            final_price,
                            vol,
                            _to_float_or_none(row.get("tlmAdjustedVolume")),
                            _to_float_or_none(row.get("tlmAdjustedCost")),
                        )
                    )

        sp_summary_rows.append(
            (
                settlement_date,
                int(sp_num),
                offer_mwh,
                bid_mwh,
                offer_mwh + bid_mwh,
                offer_so_mwh,
                offer_energy_mwh,
                bid_so_mwh,
                bid_energy_mwh,
                _weighted_vwap(offer_vp),
                _weighted_vwap(bid_vp),
                _weighted_vwap(offer_so_vp),
                _weighted_vwap(offer_energy_vp),
                _weighted_vwap(bid_so_vp),
                _weighted_vwap(bid_energy_vp),
                max(offer_prices) if offer_prices else 0.0,
                min(bid_prices) if bid_prices else 0.0,
                offer_cost_gbp,
                bid_cost_gbp,
                len(offers),
                len(bids),
                bsad_offer_mwh,
                bsad_bid_mwh,
            )
        )

        for gsp_code in sorted(gsp_acc):
            gb = gsp_acc[gsp_code]
            gsp_summary_rows.append(
                (
                    settlement_date,
                    int(sp_num),
                    gsp_code,
                    gb["offer_mwh"],
                    gb["bid_mwh"],
                    gb["offer_so_mwh"],
                    gb["bid_so_mwh"],
                    _weighted_vwap(gb["offer_vp"]),
                    _weighted_vwap(gb["bid_vp"]),
                    gb["offer_cost_gbp"],
                    gb["bid_cost_gbp"],
                    gb["action_count"],
                )
            )

    return sp_summary_rows, gsp_summary_rows, vtp_boa_rows
