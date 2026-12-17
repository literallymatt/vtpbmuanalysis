# Great Britain Virtual Trading Parties (VTPs): Behaviour, Market Impact, and Baseline Issues

**Executive Report** · Primary Window: **56 Settled Days (`2026-10-01` to `2026-11-25`, `R1`/`SF`)** · Sources: Elexon SAA-I014 Settlement Data & BMRS Balancing Mechanism Data

---

## Executive Summary

Under Great Britain's **BSC Modification P415**, independent aggregators known as **Virtual Trading Parties (VTPs)** can sell reductions in household and business electricity demand directly into the wholesale power market. Because the customer's own energy supplier still bought power expecting normal use, P415 compensates that supplier at a fixed rate (**£106.47/MWh** in Q4 2026) and recovers the cost through a mutualised levy on **all GB electricity suppliers**.

Using 56 continuous days of settled Elexon data (reconciling to **£0.00** variance) alongside 31 days of National Energy System Operator (NESO) balancing data, this report examines **when and why VTPs act** and **whether their baselines accurately measure real demand reductions**:

- **A £122M/year domestic EV market:** Even after BSC Modification **P511** removed large generators in August 2026 (cutting volumes by **39.6%**), P415 supplier compensation reached **£18.64M** over 56 settled days (**£332.9k/day**, or **£121.5M/year**). **97.4%** comes from domestic electric-vehicle (EV) aggregators, and **98.8%** is one-sided turn-down.
- **Clockwork tariff timers, not grid stress:** VTP turn-down peaks at **20:30 (364 MW)** — **2.5 hours after** GB electricity demand (**18:00**) and wholesale prices (**17:30**) — and switches off/on at the exact half-hour start and end of retail EV off-peak tariffs (`EDF 23:00`, `Octopus 23:30`, `E.ON Next 00:00`; morning `British Gas 05:00`, `Octopus 05:30`, `E.ON Next 06:00`).
- **Unmoved by market signals or emergencies:** Daytime turn-down sits on a flat **~88 MW plateau** at every wholesale price above £50/MWh; **44.0%** (**£8.31M**) occurs when the grid already has surplus power (`NIV < 0`); VTP volumes **fell 8.0%** on tight-margin warning days while NESO balancing offers rose **+95.9%**; and **53.3%** (**£589k**) of Scottish turn-down directly opposed active wind curtailment.
- **Baselines are systematically broken across three modes:** On Saturday **10 October**, when low wholesale prices caused `AXLEENER` to pause for 6 hours (`10:00–16:00`), actual load stayed completely flat while its baseline remained **3.25× higher** (`661.8` vs `203.5 MWh`). Across 56 days, **58.9%** of payouts sit on static/inflated daytime templates (**Mode A**), **33.2%** shift evening load into un-notified overnight charging (**Mode B**, rebounding **56/56 nights** on `REFLEXI`), and **7.9%** omit inactive baselines (**Mode C**).
- **Accelerating after Issue 127 — paid by non-EV suppliers:** After Elexon raised **Issue 127** on 30 October 2026 to review VTP baselines, daily P415 payouts did not fall — they jumped **+36.1%** in November (**£287k/d → £390k/d**, **£142M/yr**). The mutualised levy transfers tens of millions annually from industrial and non-EV suppliers (**EDF −£1.15M**, **TotalEnergies −£0.97M**, **Npower −£0.90M**, **Drax −£0.73M**) to the top three EV suppliers (**Octopus +£5.80M**, **E.ON Next +£2.18M**, **British Gas +£0.98M**).

| 56d Settled P415 Spend | Domestic EV Share | Matched Inactive Daytime Gap | Post-Issue-127 Nov Surge | Top 3 EV Suppliers' Payout Share |
|:---:|:---:|:---:|:---:|:---:|
| **£18.64M** (`£121.5M/yr`) | **97.4%** (98.8% turn-down) | **84.5%–85.8%** present when paused | **+36.1%/d** (`£390k/d`) | **81.4%** (`£15.18M` of £18.64M) |

> **Plain-English Key Terms:** **VTP** = Virtual Trading Party (an aggregator selling consumer demand cuts in the wholesale market). **P415** = GB market rule enabling VTP wholesale trading and supplier compensation. **SSC** = Supplier Settlement Compensation (£106.47/MWh paid to the customer's supplier, recovered from all GB suppliers by demand share). **SEV** = Settlement Expected Volume (the VTP's baseline estimate of what customers *would* have used). **QM** = actual metered electricity use. **MPJ** = wholesale market price; **SBP** = real-time imbalance price; **NIV** = Net Imbalance Volume (negative = surplus grid).

---

## Section 1: When VTPs Act, Why They Do So, and Their Reaction to System and Market Conditions

### 1.1 Scale, History, and Who Is Acting

P415 began quietly in late 2024 but grew rapidly through 2025–2026, reaching **£458k/day (£167M/year)** in July–August 2026 before **BSC Modification P511** took effect on **24 August 2026**. P511 barred large generators (>10 MW and net-exporting 2–10 MW sites) from P415, immediately removing large-generator VTP `GMTR` (£197k/day → £0.2k/day) and cutting daily volumes by **39.6%**.

Yet the drop was short-lived. Rapid expansion in domestic smart-EV aggregation lifted settled P415 spend back to **£287k/day** in October, **£390k/day (£142M/year)** in settled November, and **£373k/day** across provisional early December (`Dec 1–10 II`, peaking at **£454k/day** on Dec 7–10). The market is overwhelmingly concentrated in four domestic EV aggregators (**94.5%** of all spend): **Axle Energy (`AXLEENER`, 56.0%)**, **Reflexi (`REFLEXI`, 21.5%)**, **EDF Energy P415 (`LONDELEC`, 11.3%)**, and **Joulen (`POWONTEC`, 5.8%)**. Commercial and industrial (C&I) / fleet sites represent just **2.6%**.

![Figure 1: P415 Compensation History and VTP Market Share](vtp_executive_report/figures/01_scale_history_and_actors.svg)

### 1.2 When They Act: Retail EV Tariff Clocks, Not Grid Peaks

If VTPs were responding to power-system peaks, turn-down would concentrate around the **17:30–18:00** winter evening peak when GB electricity demand (**40.9 GW** at 18:00) and wholesale prices (**£225/MWh** at 17:30) are highest. Instead, VTP turn-down peaks **2.5 hours later at 20:30 (364 MW)**. The largest power block of the entire day is late evening (**20:00–23:30**: **36.3%** of daily volume, averaging **328 MW**), while overnight **00:00–05:30** drops to a near-zero cliff (**1.4%**, **7.8 MW**). Weekends are almost identical to weekdays (**−9.4%**).

Figure 2B reveals why: VTP dispatch follows **household retail EV tariff timers** down to the exact half-hour. Within `AXLEENER`'s own portfolio, turn-down collapses at **23:00** for EDF customers (`82.4% → 13.3%`), **23:30** for Octopus Intelligent Go customers (`47.9% → 16.8%`), and **00:00** for E.ON Next customers (`64.6% → 4.5%`). In the morning, it switches back on at **05:00** for British Gas (`1.2% → 43.2%`), **05:30** for Octopus (`9.8% → 28.5%`), and **06:00** for E.ON Next (`13.4% → 33.1%`). These steps reflect when smart EV chargers are already programmed to stop and start cheap overnight charging.

![Figure 2: 24-Hour Timing Paradox and Retail EV Tariff-Clock Fingerprint](vtp_executive_report/figures/02_clockwork_and_tariff_timers.svg)

### 1.3 Why It Pays: The Incentive Stack & Separate Markets (P415 vs Direct BM)

Two structural features explain why domestic EV aggregators notify turn-down almost continuously during daytime and evening hours — and why their activity looks completely different from batteries and generators participating directly in the Balancing Mechanism (BM):

| Economic / Structural Layer | Observed Value (56d Settled / 31d BM) | Plain-English Meaning |
|---|---|---|
| **1. Retail EV Tariff Spread** | **~£180–£230/MWh** (~7p vs 25–30p/kWh) | EV households *already* avoid daytime/evening charging to get cheap overnight electricity — even with no VTP action. |
| **2. VTP Wholesale Revenue** | **£191/MWh** avg (`£33.86M` gross) | VTPs sell notified turn-down into the wholesale market at day-ahead/intraday prices (profitable above ~£45–£50/MWh). |
| **3. Mutualised Supplier Comp (SSC)** | **£106.47/MWh** (`£18.64M` total) | **VTPs do NOT pay SSC.** It is funded by a levy on all GB suppliers, so VTPs still profit even when wholesale prices fall below SSC. |
| **4. Separate Markets: P415 vs Direct BM** | **49 BM units (9 firms)** vs **7 overlapping (2 firms)** | Direct BM Virtual Lead Parties (`HABITAT`, `FORSA`, `CENDEPUK`) run two-way batteries (`+4.9 GWh` offers / `−13.5 GWh` bids); P415 VTPs are a separate, 98.8% one-way domestic EV market. |

### 1.4 Reaction to Wholesale Prices, Grid Emergencies, and Wind Constraints

Because VTPs do not bear the £106.47/MWh SSC cost and primarily monetise existing EV tariff schedules, their dispatch shows minimal sensitivity to real-time system needs:

- **Flat price plateau above £50/MWh (Figure 3A):** Daytime (`05:30–16:00`) turn-down steps up from **59.0 MW** below £50/MWh to **87.0 MW** at £50–£106/MWh and then stays completely flat across £106–£150 (**89.7 MW**), £150–£200 (**88.2 MW**), and £200–£250 (**88.6 MW**). Across the 56-day settled window, **~5.2% (£976k net / £986k gross; 9,256 MWh)** occurred when ex-ante wholesale prices (`MPJ`) were **below the £106.47/MWh SSC rate** (including **11.0%** in October, before November winter prices rose above £106/MWh) — and **44.0% (£8.31M)** occurred when the GB grid already had **surplus power** (`NIV < 0`, within-SP correlation `r = −0.065`).
- **No surge during tight-margin warnings (Figure 3B):** Across the 6 weekdays with NESO Electricity Margin Notices (EMNs) in the 31-day BM window, NESO increased balancing offers by **+95.9%** (`+145.5%` on the 4 grid-constraint EMN days). Over the same days, VTP P415 turn-down **fell −8.0%** (`3.62 → 3.33 GWh/day`; within-half-hour correlation with NESO offers `r = +0.033`).
- **Opposing Scottish wind curtailment (Figure 3C):** Because P415 is a national wholesale mechanism with no locational price signal, **53.3% (5.5 GWh / £589k across 764 half-hours)** of Scottish (`N`+`P`) VTP turn-down occurred while NESO was actively paying Scottish wind farms to switch off behind transmission bottlenecks — rising to **71% (948 MWh)** during the Nov 24–27 constraint crisis.

![Figure 3: Market Price Plateau, Tight-Margin Warning Days, and Scottish Wind Clash](vtp_executive_report/figures/03_market_price_and_grid_stress.svg)

---

## Section 2: Baselines and Their Issues

### 2.1 How P415 Baselines Work — and Why They Break

To calculate how much electricity a VTP saved, settlement compares **actual metered load (`QM`)** against an estimate of what customers *would* have used (**`SEV`**, the Settlement Expected Volume). If the baseline (`SEV`) is overstated during the day, or fails to account for EV charging simply shifting into the night, settlement pays for **phantom reductions** — energy that was never actually saved.

Across our 56-day settled window, **92.1% (£17.18M)** of P415 spend comes from VTPs that publish continuous 48-half-hour baselines every day. That allows a direct, clean audit: whenever a VTP is **truly inactive** (zero wholesale notification, zero delivery, zero BM action, zero compensation), its baseline `SEV` should closely match actual electricity use `QM`. The remaining **7.9% (£1.46M)** omit baselines whenever they are not claiming — creating a direct audit blind spot.

### 2.2 Direct Proof: The Sat 10 Oct Pause & Inactive Baseline Error

The clearest natural test occurred on settled **Saturday 10 October 2026**, when wholesale prices dropped to **£5.31–£43.59/MWh** between **10:00 and 16:00 (`SP 21–32`)** and all 29 `AXLEENER` units paused turn-down (zero wholesale notification, `wmi = 0`). Looking specifically at `AXLE001` (14 pure-demand units with **zero rooftop solar export** across all 56 days), actual electricity use **never rose** when the VTP stepped back — remaining completely flat at **203.5 MWh**, virtually identical to active Saturdays 3 & 17 October. Meanwhile, `AXLE001`'s baseline stayed frozen at **661.8 MWh** — **3.25× actual load** (and **3.92×** across all 29 `AXLEENER` units).

Figure 4B confirms this is not a one-day glitch. On truly inactive half-hours across all 56 days, credible controls achieve **9.5%–13.9% WAPE** (Weighted Absolute Percentage Error): domestic pilot **`VOLTALIS` (9.5%, R²=0.94)**, **`AXLE001`'s own overnight hours (12.5%, R²=0.91)**, and passive standard-baseline control **`ENOC` (13.9%, R²=0.80)**. By contrast, active VTP daytime baselines fail by an order of magnitude: **`AXLE001` 168.8%**, **`AXLEENER` 174.9%**, and **`PWRVERSE` 188.7%** (`ZENOBER1` hits **7,790%** on sparse near-zero load). Matching identical units, day-types, and half-hours proves **84.5% (`AXLEENER`) to 85.8% (`AXLE001`, 92.5% excl. DST)** of claimed daytime turn-down is **already present when the VTP does nothing** (`wmi = 0`). Even more strikingly, `AXLEENER` and `LONDELEC` are not using Elexon's standard rolling lookback (`BL01`) — forensic shape checks prove both submit **static P0328 templates** (`V__AAXLE001` had **48/48 half-hours identical to 4 decimal places** across Saturday and Sunday weekends in both October and November).

![Figure 4: Sat 10 Oct Pause Natural Experiment and Truly Inactive Baseline Error](vtp_executive_report/figures/04_sat10oct_pause_and_inactive_error.svg)

### 2.3 Three Baseline Failure Modes — and Why Common Excuses Fail

Every pound of the £18.64M 56-day settled pot maps cleanly into one of three distinct baseline failures (Figure 5):

1. **Mode A — Inflated / Static Daytime Templates (58.9% / £10.98M: `AXLEENER`, `PWRVERSE`, `FLXVL824`):** Actual EV load drops sharply when off-peak tariffs end at 05:00–06:00, while static daytime baselines remain artificially high. Over 24 hours, `AXLEENER`'s baseline implies **1.89×** more total electricity than its households actually use (**+94.6 GWh** of phantom energy over 56 days; `PWRVERSE` implies **2.29×**).
2. **Mode B — Hidden Overnight Rebound (33.2% / £6.20M: `REFLEXI`, `LONDELEC`, `OPTIMO`):** Here, 24-hour energy is conserved (`REFLEXI` ratio **0.98×**): evening turn-down is shifted straight into **un-notified overnight EV charging** between 00:00 and 05:30. `REFLEXI` rebounded on **56 out of 56 nights**, creating **−35.9 GWh** of un-settled overnight charging (**£3.83M** in implied unsettled SSC, alongside **−52.2 GWh / £5.57M** on `LONDELEC`). Market-wide, un-notified overnight rebound reached **92.6 GWh (£9.86M implied SSC)** over 56 days — because VTPs claim credit for evening reductions (`95.0%` positive when active) while switching notifications off overnight when charging rebounds (`38.2%` positive when inactive — a **+56.8 pp asymmetric selection gap**).
3. **Mode C — Sparse Self-Nominated Blind Spot (7.9% / £1.46M: `POWONTEC`, `ZENOBER1`, `CAPTURE`, `EONEMUK`, `VOLTALIS`):** These VTPs leave `SEV = 0` during **73.8% (`POWONTEC`)**, **78.5% (`CAPTURE`)**, and **95.2% (`ZENOBER1`)** of inactive half-hours (`POWONTEC`'s submitted baselines are also **98.3%** rounded to 2 decimal places), preventing independent verification.

![Figure 5: Two Broken Baseline Shapes — Mode A Phantom Energy vs Mode B Overnight Rebound](vtp_executive_report/figures/05_two_broken_baseline_shapes.svg)

**Four common counter-arguments were directly tested on the 56-day data — and all four fail:**

| Possible Alternative Explanation | Empirical Test Result (56d Settled) | Verdict |
|---|---|---|
| **"Customer fleets shrank, making load fall below baseline."** | Every major VTP fleet **grew rapidly** from Oct 1–7 to Nov 19–25: `AXLEENER` **+83%**, `LONDELEC` **+81%**, `REFLEXI` **+111%**, `PWRVERSE` **+1,399%**. | **Refuted** (growth should push actual load *above* baseline) |
| **"Autumn cooling changed normal electricity demand."** | Passive control `ENOC` showed only **−2.8%** bias across the exact same 56 days (colder weather raises demand, not lowers it). | **Refuted** (wrong direction & tiny magnitude) |
| **"Daytime rooftop solar PV made net load look lower."** | `AXLE001` has **0 export rows** in 56d yet still has **168.8%** inactive WAPE; after dark (`18:30–23:00`), `AXLE001` (+67.4% bias) and `PWRVERSE` (+72.5%) are just as inflated. | **Refuted** (persists with zero PV and after sunset) |
| **"Fast fleet growth explains REFLEXI's overnight lag."** | A 10-day trailing average of `REFLEXI`'s own growing load explains only **−8.4%** overnight lag — one-tenth of its actual **−84.4%** overnight deficit. | **Refuted** (caused by diurnal load-shifting, not lag) |

### 2.4 No Remediation After Elexon Issue 127

On **30 October 2026**, Elexon raised **Issue 127** to investigate VTP baseline accuracy and supplier compensation impacts. As Figure 6 shows, **no baseline remediation followed**. Settled daily P415 payouts rose **+36.1%** from **£287k/day** in October to **£390k/day (£142M/year)** in November:

- **`LONDELEC` (EDF P415) switched ON on Issue 127 day itself:** After settling P415 compensation on just one day in October prior to Oct 30, `LONDELEC` trimmed its `V__AFEEL001` template by `−537 MWh` on 30 October and immediately turned P415 payouts ON for **17 consecutive days** (`Oct 30–Nov 15`, plus `Nov 24–25`) at ~£100k/day (**+470%** daily average in Nov SF).
- **`REFLEXI` surged +57.2%/day** (`£57k → £89k/day` in Nov SF, reaching `£133k/day` in provisional `Nov 26–30 II`), with un-notified overnight charging deepening from **−508 to −807 MWh/night**.
- **`AXLEENER` grew +5.6%/day** (`£182k → £192k/day` in Nov SF, `£201k/day` in late Nov `II`), keeping its daytime baseline at **2.74× actual load** (`3.71×` in Oct) and retaining its static Saturday=Sunday 4dp template through late November. Early provisional December (`Dec 1–10 II`) averaged **£373k/day**, hitting a post-P511 high of **£454k/day (£166M/year)** on Dec 7–10.

![Figure 6: Post-Issue-127 Daily P415 Compensation Acceleration](vtp_executive_report/figures/06_post_issue127_daily_acceleration.svg)

### 2.5 Who Pays? The Supplier Mutualisation Cost Shift

Because P415 supplier compensation is a **zero-sum mutualised pot** (`£18.64M` over 56 settled days, reconciling to **£0.00** variance across all 41 suppliers), every pound paid out on inflated or rebounding EV baselines is funded by **all GB electricity suppliers in proportion to their total GB demand share** — including commercial, industrial, and non-EV domestic suppliers whose customers have no VTP-enrolled EV chargers.

The result (Figure 7) is a large, structural wealth transfer across the retail electricity market. The **top three EV-tariff suppliers capture 81.4% (£15.18M)** of all P415 compensation despite holding only a third of GB demand: **Octopus Energy** nets **+£5.80M (+£37.8M/year, 3.22× demand share)**, **E.ON Next** nets **+£2.18M (+£14.2M/year, 2.59×)**, and **British Gas** nets **+£0.98M (+£6.4M/year, 1.44×)**. On the paying side, **EDF Energy (−£1.15M / −£7.5M/yr)**, **TotalEnergies (−£0.97M / −£6.3M/yr)**, **Npower Commercial (−£0.90M / −£5.8M/yr)**, **Drax Energy Solutions (−£0.73M / −£4.8M/yr)**, **SmartestEnergy (−£0.72M / −£4.7M/yr)**, **ENGIE (−£0.46M)**, and **OVO Energy (−£0.46M)** carry the bill — with industrial suppliers like TotalEnergies, Drax, and ENGIE recovering just **0%–5%** of what they pay in (Drax alone has paid **£4.00M** over two years while recovering **0.46%**).

![Figure 7: Supplier Mutualisation Cost Shift and Baseline Failure Mode Breakdown](vtp_executive_report/figures/07_supplier_mutualisation_cost_shift.svg)

---

## Data, Methodology & Scope Note

- **Unified Primary Window (56 Settled Days):** `2026-10-01` to `2026-11-25` (`2 R1` + `54 SF` settlement runs): **175,097.36 MWh** and **£18,642,616.00** (**£332,904/day**, **£121.51M/year**). Exact **£0.00** reconciliation across `bmu_sp_compensation`, `sbmu_baseline_sp` (`qcv × ssc`), and `party_daily_settlement.scvp` (`sp_market_data.scvj` differs by `−£0.13` per-SP Elexon rounding).
- **Sensitivity & Provisional `II` Windows:** Including the 5 provisional `II` days (`Nov 26–30`, 61 days total) gives **£20.54M** (**£336.8k/d**, **£122.9M/yr**); excluding the Oct 25 DST clock-change day (55 settled days) gives **£335.0k/d**. Early December (`Dec 1–10`, 10 `II` days) is clearly labelled as provisional macro data.
- **Balancing Mechanism & System Stress Sub-Window (31 Days):** Figures 3B, 3C, and the Direct BM VLP comparison use BMRS Bid-Offer Acceptance (BOA) data covering **Oct 6 & Nov 1–30, 2026** (31 days, 6 EMN warning days).
- **Definition Consistency:** Across the 56-day settled window, ex-ante `MPJ < SSC` is **~5.2% (£976k net settled compensation / £986k gross positive turn-down; 9,256 MWh)**, compared with **11.0%** in October when prices occasionally dipped below £106.47/MWh. Figure 7 reports pure zero-sum P415 supplier transfers (`bmu_sp_compensation − scvp`); it excludes non-P415 Balancing Mechanism (`qsd`) supplier adjustments included in raw `party_daily_settlement.sccp` — chiefly **Coulomb Energy Supply Limited (`COULOMB`)'s −£1.06M clawback** from Habitat BM battery charging (and **+£80.0k** on British Gas).
- **What Public Data Can and Cannot Prove:** Elexon settlement data directly proves inactive baseline inflation, static templates, 24-hour energy non-conservation, overnight rebound, and supplier cost shifts across **92.1%** of the market. It cannot observe meter-level customer churn, retail tariff enrollment directly, or unsubmitted periods on sparse **Mode C** VTPs (**7.9%**). Three straightforward reforms under **Elexon Issue 127** would close these gaps: **(1)** mandate continuous 48-half-hour baseline disclosure for all P415 units, **(2)** account for full-day/overnight rebound symmetrically rather than one-sided claims, and **(3)** validate EV baselines against audited randomised control groups.
