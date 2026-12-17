[README1.md](https://github.com/user-attachments/files/36476826/README1.md)
# Sales-data-analysis-sample-1
# Revenue Performance Analysis Template

A single-file Python tool that turns a CRM opportunity export into a standard revenue-performance review: new ARR, retention, pipeline, conversion, sales cycle, deal-size concentration, segment and industry mix, loss reasons, and target attainment.

You bring your own data. The repo contains **no company data and no results**; it is a method and a script.

```
README.md                      this file
playbook/analysis_template.py  the analysis (pandas + numpy only)
```

## Why the output is safe to share

Everything the script prints is a ratio, a percentage, an index (first period of a series = 100), or a count. It never prints currency amounts, names, IDs or calendar dates. Periods are relabelled **Y1, Y2, …** where Y1 is the first fiscal year in your analysis window.

Two things still need your judgement before you publish anything you produce with it:

- Sample sizes (`n` columns) and the data-checks table show raw counts, because you need them to judge noise. Run with `--hide-n` to remove both.
- Indexes and ratios can sometimes be traced back to real figures when combined with outside knowledge. Get the approvals your organisation requires.

## Quick start

```bash
pip install pandas numpy

python playbook/analysis_template.py --selftest     # known-answer test, prints "selftest passed"
python playbook/analysis_template.py --demo         # full report on synthetic data
python playbook/analysis_template.py --csv opps.csv # report on your data
```

Tested with Python 3.13 and pandas 3.0.5. Python 3.9+ with a recent pandas should work.

Typical run on real data:

```bash
python playbook/analysis_template.py \
  --csv opps.csv --targets targets.csv --arr arr_snapshots.csv --themes loss_themes.csv \
  --start-year 2020 --through 2023Q4 --grr-target 0.80 \
  --hide-n --out report.md
```

## Step-by-step: run it on your own data

1. **Export opportunities** from your CRM, one row per opportunity, including won, lost and (if you have them) open ones, covering at least two full years. Include renewals.
2. **Check the field list** below and map any column whose name differs from ours with `--map`.
3. **Map category values** (stage and opportunity type) with `--value-map` if yours differ from the built-in synonyms.
4. **Run `--selftest`**, then run on your data **without** `--hide-n` and read the *Data checks* table first.
5. **Fix what the checks reveal** (duplicates, missing qualified dates, unmapped types), then rerun.
6. **Tie New ARR and retention to finance** (see "Validating your run").
7. **Decide the window** with `--start-year` and `--through` so the last period is complete, then rerun with `--hide-n` for anything you share.

## Input files

### 1. Opportunities (`--csv`, required)

| Field | Required | Meaning | Used by |
|---|---|---|---|
| `opp_id` | yes | Unique opportunity ID | data checks |
| `opp_type` | yes | `new_business`, `upsell_expansion` or `renewal`; anything else is counted as `other` and ignored | everything |
| `stage` | yes | `won`, `lost` or `open` | everything |
| `close_date` | yes | Close date (won/lost) or expected close date (open) | period assignment |
| `bookings` | yes | Net ARR booked. For new and upsell opportunities this is new ARR, with clawbacks as negative values. Lost rows may be blank or zero | New ARR, bands, mix |
| `qualified_date` | for funnel | Date the opportunity became sales-qualified | pipeline, conversion, cycle, timing |
| `amount` | optional | Opportunity amount including lost and open deals. Falls back to `bookings` | win rate ($), pipeline value |
| `account_id` | optional | Parent account ID | churn concentration |
| `segment`, `industry` | optional | Customer size segment and industry bucket | mix tables |
| `loss_reason` | optional | Reason for lost deals | loss table |
| `prior_arr` | for retention | Renewals: ARR that was expiring | GRR, replacement ratio |
| `renewal_arr` | for retention | Renewals: ARR after renewal. Blank or zero if not renewed | GRR, replacement ratio |
| `renewal_due_date` | optional | Renewals: contract end date. If absent, `close_date` is used | retention period |
| `is_renewal` | optional | `true`/`false`. Marks a row as a renewal even when it is typed as upsell, for example "renewal with upsell". Default: `opp_type` is `renewal` | retention |

Illustrative layout (fictional values):

```csv
opp_id,opp_type,stage,close_date,qualified_date,bookings,amount,prior_arr,renewal_arr
A1,new_business,won,2021-03-20,2021-02-10,12000,12000,,
A2,new_business,lost,2021-04-02,2021-03-01,0,8000,,
A3,renewal,won,2021-05-15,2021-04-01,0,30000,30000,24000
```

Missing optional fields skip the tables that need them, with a "Skipped" note in the report.

### 2. Targets (`--targets`, optional)

```csv
quarter,new_business,upsell_expansion
2021Q1,100000,60000
```

Use `quarter,total` instead if your plan is not split by type. Quarters are **fiscal** quarters in the same convention as `--fy-start-month`.

### 3. ARR snapshots (`--arr`, optional)

```csv
quarter,ending_arr
2021Q1,1000000
```

Finance's ending ARR per quarter. The script indexes it and shows year-on-year change. It does not rebuild the waterfall from opportunities, because ending ARR is a finance-owned number.

### 4. Loss themes (`--themes`, optional)

```csv
reason,theme
Not Qualified,fit
Lost Budget,budget_timing
```

Groups raw loss reasons into a handful of themes. Without it, the top eight reasons are shown and the rest are grouped as "all other".

## Mapping your columns and values

```bash
--map opp_id="Opportunity ID" --map bookings="New Bookings (USD)" --map close_date="Close Date"
--value-map stage:"Closed Won"=won --value-map stage:"Closed Lost"=lost
--value-map opp_type:"Upsell/Expansion"=upsell_expansion --value-map opp_type:"Churn"=renewal
```

- `--map field=your_column` renames one column. Repeat as needed.
- `--value-map field:source=target` maps one value (case-insensitive) for `stage` or `opp_type`.
- Built-in recognition: stages such as "Closed Won", "won", "closed_lost"; types such as "New Business", "Upsell", "Expansion", "Renewal". Unrecognised stages become `open`; unrecognised types become `other`. The data-checks table shows how many rows landed where.
- **Renewal with upsell:** the upsell portion counts in New ARR (as `upsell_expansion`) and the whole row should also count in retention. Create an `is_renewal` column that is true for these rows and map it with `--map is_renewal=your_column`.

## Choosing the window

| Option | Effect |
|---|---|
| `--start-year 2020` | First fiscal year of the window (becomes Y1). Drops stray older records, which would otherwise shift every label. |
| `--through 2023Q4` | Last fiscal quarter to include. Use the last **complete** quarter. |
| `--fy-start-month 2` | First month of your fiscal year (default 1, calendar year). |

Years with fewer than four quarters in the data are labelled `(partial)`. Never compare a partial year with a full one.

## What the report contains

| Table | How it is computed | How to read it |
|---|---|---|
| **Data checks** | Row counts by type and stage, duplicate IDs, missing or inconsistent qualified dates, negative bookings | Internal. Resolve problems before trusting anything below |
| **New ARR by quarter** | Sum of `bookings` on won new and upsell opportunities by close quarter, indexed; new-business share of the total | A single deal can move a quarter, so read mix by year, not quarter |
| **Ending ARR** | Your snapshots, indexed, with year-on-year change | Only meaningful if the snapshots tie to finance |
| **Retention by quarter (GRR)** | Renewal rows by due quarter: expiring = `prior_arr`; churn + downsell = `max(prior_arr - renewal_arr, 0)`; lost renewals count as full churn | A small expiring base makes quarterly GRR unstable; use the annual table for trend |
| **GRR by year** | Same, summed by fiscal year | The trend number |
| **Renewal calendar** | Share of each year's expiring ARR by fiscal quarter | Shows how concentrated renewals are in time |
| **Churn concentration** | Share of churn + downsell from the largest 1, 5 and 10 accounts | High concentration means a few accounts decide retention |
| **Replacement ratio** | New ARR ÷ churn + downsell, by year | Above 1.0 the base grows, below 1.0 it shrinks, regardless of plan attainment |
| **Target attainment** | Actual won bookings ÷ target, by quarter and year, total and by type | Look for repeated misses in the same quarter, which suggests a planning issue |
| **Pipeline by qualified quarter** | Count (indexed) and value (indexed) of qualified opportunities; share won in the same quarter they were qualified | Count and value diverging means fewer, larger deals. Latest quarters are incomplete |
| **Conversion by year** | Close rate (#) = won ÷ (won + lost). Win rate ($) = won amount ÷ (won + lost amount). Qualified opportunities only, by close quarter | Prefer close rate (#) for trend |
| **Sales cycle** | Days from qualified date to close date on won deals: average and median | A rising median means the whole distribution is slowing; a rising average with a flat median means a few long deals |
| **Deal-size bands** | Won bookings ÷ median won deal in the window: small < 0.5×, core 0.5–2×, large 2–5×, very large > 5×. Shares of bookings and of deals | A large gap between share of bookings and share of deals shows concentration |
| **Timing** | Share of bookings qualified and closed in the same quarter; share closed in the last month of the quarter | High values mean a business that creates and closes late in the quarter |
| **Mix by segment and industry** | Share of bookings by year; new-business close rate and sample size per group | Treat small-sample differences as noise |
| **Why deals are lost** | Share of lost opportunities by theme and year | Shifts between themes (fit, budget and timing, sponsor, product) point to different fixes |

## Definitions

```text
Replacement ratio  = New ARR / (churn + downsell)
GRR                = 1 - (churn + downsell) / expiring ARR        (expansion excluded)
Close rate (#)     = won / (won + lost)
Win rate ($)       = won amount / (won amount + lost amount)
Same-quarter share = bookings qualified and closed in the same quarter / all bookings
Deal-size band     = deal bookings / median won deal bookings in the window
Attainment         = actual / target
Index              = value / first non-zero value of the series x 100
```

New ARR = new-business plus upsell/expansion bookings, net of clawbacks. Retention uses renewal rows only. The two can overlap on "renewal with upsell" rows, which is intended.

## Validating your run

1. `--selftest` passes.
2. The *Data checks* table has no unexpected counts: no duplicate IDs, few missing qualified dates, no unmapped types you care about.
3. **New ARR ties to finance** for at least two full quarters. If not, resolve definitions (clawbacks, adjustments, currency conversion) before going further.
4. **Retention basis matches finance.** The script assigns renewals to the quarter of `renewal_due_date`. If you do not provide it, it uses the close date, which gives different quarters for renewals that close early or late. In the test on a real export, using the contract end date reproduced finance's quarterly GRR to within about two points, and its annual GRR to within about one point, for the periods where finance had fully closed renewals, while close-date assignment did not. Recent quarters can differ because finance may treat open renewals past their end date as churn and this script ignores open rows.
5. Quarterly rates built on fewer than about ten deals swing wildly; rely on the yearly tables for decisions.
6. Rerun with a different `--through` quarter. Conclusions that flip are fragile.

## Known limitations

- It does not rebuild the ARR waterfall (opening, new, churn, timing items, ending). That needs finance's snapshots; use `--arr` for the ending balance.
- Open renewals past their end date are not counted as churn.
- FX analysis is not included. If you sell in a local currency, compare actuals with your price-list rate separately.
- Win rate ($) depends on lost deals carrying an amount; without an `amount` column it falls back to `bookings`, which is usually zero for lost deals and makes the result meaningless. Prefer close rate (#) in that case.
- Descriptive statistics only. It does not test significance or forecast.

## Extending it

Each metric is a function `m_<name>(d, L, ...)` that returns a DataFrame indexed by relative period labels (`L.q(period)` for quarters, `L.y(year)` for years). To add one, write the function and add a line to `build_report`. Keep the output to ratios, percentages, indexes or counts to preserve the publish-safe property.

## Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| `Missing required columns` | Map your column names with `--map field=your_column` |
| Y1 is an earlier year than expected | Stray older records in the export; set `--start-year` |
| All stages are `open` | Your stage values are not recognised; add `--value-map stage:"YourWonValue"=won` |
| Retention tables skipped | `prior_arr` or `renewal_arr` missing, or no rows flagged as renewals |
| Pipeline table skipped | `qualified_date` missing |
| GRR near 0% or 100% in a quarter | Tiny expiring base, or `renewal_arr` blank on won renewals; check the source |
| Win rate ($) looks implausible | Lost deals have no amount; map an `amount` column or ignore this measure |
