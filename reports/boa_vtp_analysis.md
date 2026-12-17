# Do Virtual Trading Parties (VTPs) Follow NESO Grid Balancing Actions?

## Plain-English Summary

Across **31 days** (2026-10-06 to 2026-11-30, **1,488 half-hours**), we compared flexible demand turn-down sold by Virtual Trading Parties (**VTPs**) under Great Britain's **P415** wholesale market rule against real-time balancing instructions (**BOAs**) issued by the National Energy System Operator (**NESO**).

- **Key Finding 1 — Routine schedules explain most of the raw link:** Across all half-hours, VTP P415 turn-down (**109,506.9 MWh**, costing **£11,659,203.83** in supplier compensation) is very weak once routine time-of-day patterns are removed (same-half-hour correlation with NESO turn-up volume is **+0.033**, compared with a raw correlation of **+0.075**). Comparing the same half-hour across different days shows whether VTPs respond to day-to-day grid stress rather than simply turning down at the same evening hours every day.
- **Key Finding 2 — Tight-margin warning (EMN) days & regional bottlenecks:** On the **6 EMN warning days** (all weekdays) in our window, VTPs averaged **3,327.7 MWh/day** vs. **3,616.9 MWh/day** on normal weekdays (weekends excluded), while NESO turn-up offers averaged **102,877.2 MWh/day** vs. **52,503.0 MWh/day**. Regionally, **5,533.2 MWh** (**£589,115.33**) of Scottish VTP turn-down took place during the exact half-hours when NESO was paying Scottish generators to turn *down* due to transmission bottlenecks.
- **Key Finding 3 — Direct VTP Balancing Mechanism actions:** Separate from P415 wholesale trading, **49 VTP units** (`V__*`) across **9 companies** received **16,686** direct NESO balancing instructions totalling **4,896.9 MWh** of turn-up Offers (average **£246.06/MWh**) and **13,546.9 MWh** of turn-down Bids (average **£173.41/MWh**).

### Plain-English Guide to Terms Used in This Report

- **VTP (Virtual Trading Party):** A company that groups together flexible electricity users (such as home EV chargers, batteries, or commercial sites) to trade in the electricity market without owning a traditional power station.
- **P415:** A Great Britain market rule allowing VTPs to sell demand reductions in the wholesale electricity market. Electricity suppliers are paid a fixed **SSC (Supplier Compensation Price)** — averaging **£106.47/MWh** here — for the power their customers did not buy.
- **BOA (Bid-Offer Acceptance):** A real-time instruction from **NESO** (the grid operator) paying a power plant, battery, or flexible unit to turn up (**Offer**, positive MWh) or turn down (**Bid**, negative MWh) to keep electricity supply and demand balanced.
- **SO-flagged (System Operator flagged):** A balancing instruction caused by a local grid bottleneck (for example, too much wind power in Scotland trying to flow south) rather than a nationwide shortage of electricity.
- **EMN (Electricity Margin Notice):** A public warning from NESO that spare power supply is tight and extra generation or demand reduction may be needed.
- **SBP (System Buy Price) & MPJ (Market Price):** `MPJ` is the half-hourly wholesale price agreed ahead of delivery; `SBP` is the imbalance price charged when the grid is short of power.
- **GSP Group (Grid Supply Point Group):** One of Great Britain's 14 regional electricity distribution zones (A to M in England & Wales; N and P in Scotland).

---

## 1. Market-Wide Balancing Actions vs. VTP P415 Activity

![Raw vs Same-Half-Hour Correlations](boa_vtp/01_raw_vs_same_half_hour_correlations.svg)

### Why Comparing the Same Half-Hour Across Days Matters

Both national electricity demand and VTP turn-down follow a predictable daily routine: activity is quiet overnight and peaks in the late afternoon and early evening. If we simply correlate all half-hours together (a **raw correlation**), two things that both happen at 5:30 PM every day will look strongly linked even if VTPs never change their behaviour when the grid is actually under stress.

To separate genuine response from routine schedules, we also compute the **same-half-hour correlation**: we compare 5:30 PM on one day against 5:30 PM on other days (and do the same for every other half-hour of the day). A strong positive number here means VTPs genuinely turned down more on days when NESO needed more balancing help at that exact time of day.

| Balancing or Price Measure | Half-Hours (n) | Raw Link (All Half-Hours) | Same Half-Hour Across Days | Average Across 48 Half-Hours |
|---|---:|---:|---:|---:|
| NESO turn-up volume (Offers MWh) | 1,488 | +0.075 | **+0.033** | +0.060 |
| Energy-shortage Offers (MWh) | 1,488 | +0.056 | **+0.024** | +0.038 |
| Grid-constraint Offers (SO-flagged MWh) | 1,488 | +0.051 | **+0.025** | +0.070 |
| NESO turn-down volume (|Bids| MWh) | 1,488 | +0.050 | **+0.040** | +0.087 |
| Grid-constraint Bids (|SO Bids| MWh) | 1,488 | +0.020 | **+0.026** | +0.056 |
| Net balancing volume (Offers + Bids MWh) | 1,488 | +0.103 | **-0.024** | -0.090 |
| Average Offer price (£/MWh) | 1,472 | +0.144 | **-0.015** | +0.043 |
| Average Bid price (£/MWh) | 1,469 | +0.122 | **-0.011** | -0.043 |
| Highest Offer price (£/MWh) | 1,472 | +0.170 | **+0.005** | +0.014 |
| System Buy Price (SBP £/MWh) | 1,488 | +0.193 | **-0.030** | -0.060 |
| Wholesale Market Price (MPJ £/MWh) | 1,488 | +0.254 | **+0.005** | -0.005 |

In plain terms: VTP turn-down volume has a raw link of **+0.075** to NESO turn-up Offers and **+0.254** to the wholesale price (`MPJ`). Once we remove the routine time-of-day pattern, the link to NESO Offers is **+0.033**, the link to wholesale price (`MPJ`) is **+0.005**, and the link to the System Buy Price (`SBP`) is **-0.030**.

### Breakdown by VTP Company

| VTP Company | P415 Turn-Down (MWh) | Compensation (£) | Share of P415 | Raw Link to Offers | Same-Half-Hour Link to Offers | Same-Half-Hour Link to MPJ | Same-Half-Hour Link to SBP |
|---|---:|---:|---:|---:|---:|---:|---:|
| **AXLEENER** | 56,387.5 | £6,003,577 | 51.5% | +0.138 | **+0.111** | -0.096 | -0.100 |
| **REFLEXI** | 27,931.0 | £2,973,812 | 25.5% | +0.053 | **+0.083** | -0.197 | -0.104 |
| **LONDELEC** | 13,469.2 | £1,434,061 | 12.3% | -0.015 | **-0.044** | +0.132 | +0.056 |
| **POWONTEC** | 6,016.4 | £640,567 | 5.5% | +0.089 | **-0.010** | +0.046 | -0.019 |
| **PWRVERSE** | 2,968.0 | £316,006 | 2.7% | +0.177 | **+0.228** | -0.157 | -0.125 |
| **ZENOBER1** | 1,058.9 | £112,739 | 1.0% | +0.038 | **+0.026** | -0.011 | -0.004 |
| **FLXVL824** | 868.0 | £92,418 | 0.8% | +0.147 | **+0.120** | -0.468 | -0.346 |
| **OPTIMO** | 525.6 | £55,962 | 0.5% | +0.002 | **-0.042** | -0.025 | -0.036 |
| **CAPTURE** | 280.1 | £29,817 | 0.3% | -0.044 | **+0.074** | +0.023 | +0.031 |
| **EONEMUK** | 8.5 | £907 | 0.0% | +0.025 | **+0.022** | +0.116 | +0.083 |
| **VOLTALIS** | 0.0 | £3 | 0.0% | -0.131 | **-0.117** | +0.047 | +0.031 |
| **ENDECO** | -6.2 | -£666 | -0.0% | -0.063 | **-0.055** | -0.032 | +0.007 |

---

## 2. Tight-Margin Warning (EMN) Days & Regional Grid Alignment

![EMN Days vs Normal Days](boa_vtp/02_emn_days_vs_normal_days.svg)

### EMN Warning Days vs. Normal Weekdays (Weekends Excluded)

| Day Group | Days | VTP Turn-Down (MWh/day) | NESO Offers (MWh/day) | Grid-Constraint Offers (MWh/day) | Grid-Constraint Bids (MWh/day) | Average Offer Price (£/MWh) | Average SBP (£/MWh) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Normal Weekdays (Non-EMN)** | 16 | 3,616.9 | 52,503.0 | 12,820.8 | 35,309.8 | £293.30 | £203.45 |
| **All EMN Warning Days** | 6 | 3,327.7 | 102,877.2 | 34,695.2 | 83,249.0 | £440.60 | £224.32 |
| **Constraint EMN Days (Nov 24–27)** | 4 | 3,387.6 | 128,873.2 | 48,390.3 | 118,177.3 | £439.58 | £213.22 |

| EMN Date & Window | Full-Day VTP Turn-Down (MWh) | Window VTP Turn-Down vs. Normal | Window NESO Offers vs. Normal | Peak Offer Price (£/MWh) |
|---|---:|---:|---:|---:|
| **Oct 6 (15:00-23:00)** (`2026-10-06`) | 2,576.3 | -36.6% (1,559.7 vs 2,461.7 MWh) | +34.0% (26,672 vs 19,906 MWh) | £1,078.12 |
| **Nov 9 (08:00-11:00)** (`2026-11-09`) | 3,840.0 | -2.2% (289.4 vs 295.8 MWh) | -12.4% (5,488 vs 6,265 MWh) | £1,672.06 |
| **Nov 24 (grid constraint)** (`2026-11-24`) | 3,385.5 | -3.2% (1,070.2 vs 1,105.4 MWh) | +190.5% (30,597 vs 10,534 MWh) | £999.90 |
| **Nov 25 (grid constraint)** (`2026-11-25`) | 3,391.6 | -5.9% (1,040.4 vs 1,105.4 MWh) | +122.5% (23,440 vs 10,534 MWh) | £685.67 |
| **Nov 26 (grid constraint)** (`2026-11-26`) | 3,377.1 | -9.9% (996.3 vs 1,105.4 MWh) | +195.9% (31,174 vs 10,534 MWh) | £1,699.00 |
| **Nov 27 (grid constraint)** (`2026-11-27`) | 3,396.0 | -2.4% (1,078.9 vs 1,105.4 MWh) | +51.6% (15,971 vs 10,534 MWh) | £1,690.00 |

### Regional Alignment by Grid Supply Point (GSP) Group

![Regional GSP Alignment](boa_vtp/03_regional_gsp_alignment.svg)

Because P415 wholesale trading does not take local grid bottlenecks into account, VTPs can be paid to turn down electricity demand in Scotland (`N` Southern Scotland and `P` Northern Scotland) even when transmission lines heading south are full and NESO is paying Scottish wind farms to switch *off* (SO-flagged Bids).

> **Regional mapping note:** Large transmission-connected power plants and non-BM trades do not belong to a single regional distribution zone, so they appear in `UNMAPPED` below. Distribution-connected units map directly to GSP groups `A`–`P`, which already clearly shows the north-to-south grid bottleneck.

- **Full window (31 days):** Scotland (`N` + `P`) accounted for **10,379.5 MWh** (**9.5%** of all GB VTP P415 turn-down, **£1,105,102.33**). Of that Scottish VTP volume, **5,533.2 MWh** (**53.3%**, costing **£589,115.33**) occurred during the **764** exact half-hours when NESO was actively paying Scottish plants to turn *down* for grid constraints.
- **Nov 24–27 constraint EMN days:** NESO paid Scottish generators to turn down **7,707 MWh** (`SO-flagged Bids`) while paying England & Wales generators to turn up **18,619 MWh** (`SO-flagged Offers`). During those same 4 days, VTPs turned down **1,342.8 MWh** in Scotland (**9.9%** of GB VTP volume), including **947.8 MWh** (**£100,911.79**) during active Scottish turn-down half-hours.

| GSP Group | Region | Full-Window NESO Constraint Offers (MWh) | Full-Window NESO Constraint Bids (MWh) | Full-Window VTP Turn-Down (MWh) | Share of VTP Turn-Down |
|---|---|---:|---:|---:|---:|
| `A` | Eastern England | 1,991.9 | -1,664.2 | 14,503.5 | 13.2% |
| `B` | East Midlands | 245.1 | -6.3 | 13,881.9 | 12.7% |
| `C` | London | 543.0 | 0.0 | 1,935.1 | 1.8% |
| `D` | Merseyside & N Wales | 97.1 | 0.0 | 7,036.5 | 6.4% |
| `E` | West Midlands | 105.4 | 0.0 | 10,439.3 | 9.5% |
| `F` | North East England | 4.0 | -115.2 | 6,503.4 | 5.9% |
| `G` | North West England | 2.2 | -46.9 | 8,452.9 | 7.7% |
| `H` | Southern England | 3,832.1 | -23.7 | 10,512.9 | 9.6% |
| `J` | South East England | 21,387.5 | -3.9 | 8,599.3 | 7.8% |
| `K` | South Wales | 1,369.2 | -0.1 | 3,664.2 | 3.4% |
| `L` | South West England | 768.4 | -2.6 | 4,759.6 | 4.3% |
| `M` | Yorkshire | 3.6 | -1,974.1 | 8,838.8 | 8.1% |
| `N` | Southern Scotland **(Scotland)** | 524.9 | -6,793.6 | 8,067.9 | 7.4% |
| `P` | Northern Scotland **(Scotland)** | 394.7 | -25,570.4 | 2,311.5 | 2.1% |
| `UNMAPPED` | Unmapped / Transmission | 456,303.1 | -1,313,662.4 | 0.0 | 0.0% |

---

## 3. Direct VTP Balancing Mechanism Actions (`V__*` Units)

![Direct VTP Balancing Actions](boa_vtp/04_direct_vtp_balancing_actions.svg)

In addition to P415 wholesale trading, some VTP units (`V__*`) participate directly in NESO's Balancing Mechanism and receive real-time Bid-Offer Acceptances (`vtp_boa_sp`).

- **Volume & Scope:** **16,686** direct balancing actions across **49 `V__*` units** and **9 companies**: **4,896.9 MWh** of Offers (3.8% grid-constraint / SO-flagged) and **13,546.9 MWh** of Bids (15.7% grid-constraint / SO-flagged).
- **Prices:** Direct VTP Offers averaged **£246.06/MWh** (vs. market-wide Offer average of **£331.60/MWh**, `SSC` of **£106.47/MWh**, and `SBP` of **£206.56/MWh**). Direct VTP Bids averaged **£173.41/MWh** (vs. market-wide Bid average of **£73.54/MWh**).
- **Overlap with P415 wholesale activity:** **7** of the **49** `V__*` units (**2** of **9** companies) also had P415 compensated turn-down in this window, with **52** unit-level rows (**277** party-level rows) occurring in the exact same half-hour. In other words, the companies receiving direct NESO balancing instructions are largely separate from the biggest P415 wholesale VTPs.

| VTP Company | `V__*` Units | Direct Offers (MWh) | Offer Avg Price (£/MWh) | Direct Bids (MWh) | Bid Avg Price (£/MWh) | Also Active in P415? | Same-Half-Hour Unit Overlaps |
|---|---:|---:|---:|---:|---:|:---:|---:|
| **HABITAT** | 20 | 1,810.3 | £232.39 | -8,997.3 | £173.75 | No | 0 |
| **CENDEPUK** | 3 | 1,095.1 | £215.50 | -2,860.9 | £176.02 | No | 0 |
| **FORSA** | 8 | 1,460.5 | £290.29 | -482.5 | £204.35 | No | 0 |
| **ZENOBE1** | 3 | 230.6 | £229.23 | -437.7 | £165.40 | No | 0 |
| **LONDELEC** | 6 | 124.0 | £227.98 | -405.7 | £129.61 | Yes | 25 |
| **FLEXTRCY** | 3 | 89.4 | £230.93 | -182.8 | £165.51 | No | 0 |
| **DANSKE** | 2 | 32.3 | £199.97 | -179.9 | £158.43 | No | 0 |
| **ENDECO** | 3 | 50.0 | £266.49 | 0.0 | — | Yes | 27 |
| **ENOC** | 1 | 4.6 | £584.00 | 0.0 | — | No | 0 |

---

*Reproducibility: `python3 scripts/generate_boa_vtp_analysis.py` (pure Python standard library, built-in accounting checks passed). Verified metrics JSON: `reports/boa_vtp/verified_metrics.json`.*
