# Post-P511 VTP SEV Counterfactual Credibility Deep Dive

**Core Verdict — NO:** Post-P511 Virtual Trading Party (VTP) Settlement Expected Volumes (`SEV`) are **not credible counterfactuals** for what consumers would have consumed without P415 wholesale turn-down.

- **Regulatory Scope:** Strictly post-**BSC Mod P511** (*Eligibility Boundaries for Generation Participation in P415*, approved `2026-08-10`, effective `2026-08-24`, zero grace period).
- **Primary Dataset:** **31 settled `R1`/`SF` days** (`2026-10-01`–`2026-11-02`, excluding 4 preliminary `II` days `10-29`, `10-30`, `11-03`, `11-04`): **83,500.31 MWh** / **£8,890,277.64** (~£105M/yr annualized). Reconciles to `£0.00` across `bmu_sp_compensation`, `sbmu_baseline_sp` (`qcv×ssc`), and `party_daily_settlement.scvp` (`sp_market_data.scvj` = £8,890,277.63, `-£0.01` Elexon per-SP rounding).
- **Sensitivity Checks:** All 35 days incl. `II` = **£10.34M** (97,109.5 MWh); 30 non-DST settled days excl. `2026-10-25` = **£8.67M** (81,466.7 MWh). Every headline ratio and conclusion is invariant.
- **Auditability:** **90.79%** (£8.07M) sits on **Continuous-SEV (Auditable)** portfolios vs **9.21%** (£0.82M) in **Sparse Self-Nominated P0328** blind spots.

---

## 1. Post-P511 Structural Break & Three SEV Failure Modes

![Post-P511 Market & Failure Modes](sev_counterfactual/01_post_p511_market_and_failure_modes.svg)

Immediately after P511 took effect on `2026-08-24`, daily settled P415 volumes dropped **-43.3%** (`4,645 → 2,635 MWh/day`) as large-generator VTP `GMTR` collapsed from `£197.1k/day` to `£0.2k/day`. Our 31-day settled granular window (`2,694 MWh/day`, `+2.2%` vs early post-P511) splits cleanly into three SEV failure modes:

| VTP Party (P415 SBMUs) | SEV Failure Mode | 31d Settled QCV (MWh) | 31d Cashflow (£) | 31d £ Share | 35d £ Share |
|---|---|---:|---:|---:|---:|
| **AXLEENER** | Mode A: Inflated / Static Template | 52,468.15 | £5,586,284.24 | 62.84% | 61.85% |
| **REFLEXI** | Mode B: Un-notified Rebound / Hybrid | 16,272.13 | £1,732,493.72 | 19.49% | 20.31% |
| **POWONTEC** | Mode C: Sparse Self-Nominated Blind Spot | 5,323.22 | £566,763.28 | 6.38% | 6.39% |
| **LONDELEC (P415)** | Mode B: Un-notified Rebound / Hybrid | 4,418.42 | £470,429.13 | 5.29% | 5.55% |
| **ZENOBER1** | Mode C: Sparse Self-Nominated Blind Spot | 2,076.20 | £221,053.21 | 2.49% | 2.34% |
| **PWRVERSE** | Mode A: Inflated / Static Template | 1,430.24 | £152,277.61 | 1.71% | 1.81% |
| **FLXVL824** | Mode A: Inflated / Static Template | 784.75 | £83,552.86 | 0.94% | 0.90% |
| **OPTIMO** | Mode B: Un-notified Rebound / Hybrid | 438.71 | £46,709.87 | 0.53% | 0.52% |
| **CAPTURE** | Mode C: Sparse Self-Nominated Blind Spot | 289.32 | £30,803.71 | 0.35% | 0.33% |

> **LONDELEC Scope Note:** `LONDELEC (P415)` strictly covers its 49 demand/pilot SBMUs (`*001/*100/*101/*200`), excluding BM-only BESS (`*002/*400`). Only **4 of 31 settled days** (`Oct 19, 31, Nov 1, 2`; `4,418.4 MWh`) settled `qcv > 0`, vs 27 uncompensated `qcv = 0` days (`43,894.8 MWh` `qdei`).

---

## 2. Direct Falsification on Truly Inactive SPs & Matched Daytime Test

![Truly Inactive Accuracy & Matched Test](sev_counterfactual/02_inactive_counterfactual_accuracy_and_matched_test.svg)

Filtering strictly to truly inactive SPs (`abs(wmi)<1e-9 AND abs(qdei)<1e-9 AND abs(qsd)<1e-9 AND abs(qcv)<1e-9 AND abs(sev)>1e-9`), credible controls achieve ~9–13% WAPE (`WAPE = ∑|QM - SEV| / ∑|QM|`): **`VOLTALIS` 9.25%** (`R² = 0.931`), **`AXLE001` own overnight SP 1–11 11.15%** (`R² = 0.935`, bias `+3.74%`), and **`ENOC` 12.82%** (`R² = 0.828`, bias `-1.32%`). Active VTPs fail by an order of magnitude:

| Benchmark / VTP Window (31d Settled) | n SPs | WAPE (`∑\|QM-SEV\|/∑\|QM\|`) | Signed Bias (`% \|SEV\|`) | Matched Daytime `Inactive / Active` |
|---|---:|---:|---:|---:|
| `VOLTALIS` (Domestic Pilot Control) | 2,900 | **9.25%** | -6.44% | — |
| `AXLE001` (Own Overnight SP 1–11) | 3,882 | **11.15%** | +3.74% | — |
| `ENOC` (Passive BL01 Control) | 5,960 | **12.82%** | -1.32% | — |
| `AXLEENER` Daytime SP 12–47 | 1,409 | **162.95%** | +60.79% | **90.5%** (657 cells) |
| `AXLE001` Pure-Demand Daytime | 448 | **163.62%** | +62.07% | **94.1%** (**106.0%** excl. DST) |
| `PWRVERSE` Daytime SP 12–47 | 311 | **182.96%** | +64.61% | **89.3%** (225 cells) |
| `POWONTEC` Daytime SP 12–47 | 2,427 | **63.66%** | +37.65% | **99.1%** (71 cells) |
| `REFLEXI` Overnight SP 1–11 | 9,529 | **45.53%** | -82.66% | — (evening active) |
| `OPTIMO` Overnight SP 1–11 | 1,640 | **45.98%** | -72.47% | **31.8%** (137% ov rebound) |
| `LONDELEC_P415` Overnight SP 1–11 | 9,567 | **80.49%** | -412.5% | — |
| `ZENOBER1` Daytime (Sparse) | 171 | **590.5%** | +83.6% | — (97.6% `SEV=0`) |

---

## 3. Smoking Gun: Sat 10 Oct Natural Experiment & Static P0328 Template Proof

![Sat 10 Oct Natural Experiment & Template Proof](sev_counterfactual/03_axleener_oct10_natural_experiment_and_template.svg)

- **Exogenous Price Pause (`2026-10-10`, `SF`):** Ex-ante `MPJ` dropped below £44/MWh (`£35.30 → £5.31 → £43.59`) strictly during **SP 21–32 (10:00–16:00)**, causing all 29/29 `AXLEENER` SBMUs to pause turn-down (`wmi = 0`).
- **Zero Demand Recovery:** On zero-PV `AXLE001`, actual load remained flat at **203.5 MWh** (identical to active Sun 11 Oct & active Sats 3/17 Oct) vs frozen `SEV` of **661.8 MWh** (**3.25× actual load**, `+458.3 MWh` phantom gap).
- **Static P0328 Template (NOT SVAA BL01):** `V__AAXLE001` exhibits `shape CV = 0.33%`, `WD-vs-WE L1 = 0.0014`, `cos(Oct 1, Nov 4) = 0.9999`, and **48/48 SPs frozen to 4dp** across Sat=Sun=Mon (`Oct 10–12 = 7.8214 MWh` at SP 24). `LONDELEC` (`V__AFEEL001`, `shape CV = 0.45%`) likewise uses a static template manually edited downward on `2026-10-30` (the day Elexon raised Issue 127).

---

## 4. Diurnal Breakdown Mechanisms & 24-Hour Energy Conservation

![Diurnal Mechanisms & 24h Energy Conservation](sev_counterfactual/04_diurnal_mechanisms_and_24h_energy_conservation.svg)

| Continuous-SEV VTP (31d, `\|SEV\| > 0`) | Active Net (MWh) | Inactive Day Net (MWh) | Inactive Overnight + SP48 (MWh) | **Full 24h Net (MWh)** | `\|SEV\|/\|QM\|` |
|---|---:|---:|---:|---:|---:|
| **AXLEENER** | +57,555.9 | +1,205.3 | -4,776.7 | **+53,984.5** | 2.094× |
| **LONDELEC_P415** | +49,124.9 | -5,134.8 | -24,241.8 | **+19,748.3** | 1.272× |
| **PWRVERSE** | +1,430.6 | +18.2 | -14.3 | **+1,434.5** | 2.466× |
| **FLXVL824** | +858.4 | +55.8 | -52.2 | **+862.0** | 1.218× |
| **OPTIMO** | +442.8 | -35.8 | -524.7 | **-117.7** | 0.946× |
| **REFLEXI** | +20,383.4 | -6,599.9 | -15,653.0 | **-1,869.5** | 0.980× |

- **Mode A (`AXLEENER`, `PWRVERSE`, `FLXVL824`):** Gross 24-hour energy non-conservation (`+54.0 GWh` on `AXLEENER`, `|SEV|/|QM| = 2.09×`) driven by static daytime templates sitting above actual load after retail EV tariff cliffs (05:00–06:00).
- **Mode B (`REFLEXI`, `OPTIMO`):** ~100% 24-hour energy conservation (`REFLEXI -1.87 GWh` / `0.98×`, `OPTIMO -0.12 GWh` / `0.95×`) — evening turn-down rebounds directly into un-notified overnight charging on **31/31 nights**.

---

## 5. Economic Rationality, Refuted Confounders & Sparse Blind Spots

![Economic Rationality, Confounders & Blind Spots](sev_counterfactual/05_economic_rationality_confounders_and_blind_spots.svg)

- **Wholesale Price Rationality (Ex-Ante `MPJ` & Ex-Post `SBP` vs `SSC £106.47/MWh`):** **10.97%** (`£975,479`) settled **ex-ante at `MPJ < SSC`** (`AXLEENER` `£707,377` = `72.5%`); **13.82%** (`£1,229,072`) settled at `SBP < SSC`; **8.86%** (`£787,691`) had BOTH `< SSC`; and `£66.5k` settled at ex-post `SBP < £0` (`AXLEENER` `£0.00` at ex-ante `MPJ < £0`, confirming intraday price-drop exposure).
- **All Four Confounders Refuted:** (1) *Portfolio shrinkage* — fleets **grew** `+28.7%` to `+791.5%` (opposite sign); (2) *Autumn cooling* — higher load pushes bias negative (`ENOC -1.3%`); (3) *Solar PV export* — zero-PV `AXLE001` has `+62.1%` bias and after-dark SP 38–46 shows `+70.4%` (`AXLEENER`) / `+75.2%` (`PWRVERSE`); (4) *`II`/DST/10d lag* — 30d/31d/35d invariant and a 10d trailing MA explains only `-8.06%` of `REFLEXI`'s `-79.96%` overnight gap.
- **9.2% (£819k) Sparse Blind Spot:** `ZENOBER1` (`97.6%`), `POWONTEC` (`90.0%`, `100%` 2dp quantised), and `CAPTURE` (`74.0%`) omit `SEV = 0` on inactive SPs.

---

## 6. Devil's Advocate Rebuttals, Epistemic Boundaries & Next Steps

- **Retail smart-EV tariff defence concedes the counterfactual failure:** If retail ToU tariffs already prevent daytime charging when `wmi = 0`, P415 delivered zero incremental curtailment and mutualised `£5.59M/month` in double payments.
- **ENOC control fairness:** `ENOC`'s four active-SEV SBMUs are flat commercial/I&C baseload (`+0.9%` growth), not domestic EV fleets; pairing `ENOC` (`12.8%` WAPE) with domestic flexibility pilot `VOLTALIS` (`9.2%` WAPE) and `AXLE001`'s own overnight inactive SPs (`11.2%` WAPE, `R² = 0.935`) neutralizes the I&C-vs-EV objection.
- **Epistemic boundary:** SAA-I014 alone proves counterfactual falsification, template staticity, and energy non-conservation, but cannot directly estimate causal active-SP ATT without an un-dispatched RCT control group, MSID churn logs, or weather/tariff covariates.
- **Recommended Next Steps (aligned with Elexon BSC Issue 127, raised `2026-10-30`):**
  1. Mandate 48-SP continuous `SEV` reporting and publish `BE_ij` (BL01) vs `PSE_ij` (P0328) separately in SAA-I014.
  2. Require MSID/AMSID churn disclosure and a 5–10% randomized holdout control group for P0328 domestic flexibility portfolios.
  3. Extend ingestion with ≥60 prior settled days + BMBOA (`qbsij`/`qabij`) fields for exact SVAA BL01 10-in-60 reconstruction.

---
*Reproducibility: `python3 scripts/generate_sev_counterfactual_analysis.py` (pure Python stdlib, 42 built-in assertions passed). Verified JSON: `reports/sev_counterfactual/verified_metrics.json`.*
