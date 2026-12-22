# Zippto Night Owl — India AI Open Round 2

**Track:** Data Analyst (Gen AI) · **Level:** Build  
**Question:** Are Zippto's 00:00–04:00 orders making or losing money?

This repo-ready project contains a reproducible cleaning and analysis pipeline, all 12 challenge answers, an interactive Streamlit dashboard, a one-page CFO memo, and a PDF/HTML report. The supplied v1.1 challenge bundle is included under `data/raw/`.

## Main deliverables

- `report/analysis_report.pdf` — polished analysis report and appendix with all 12 answers.
- `report/cfo_memo.pdf` — standalone one-page decision memo.
- `report/analysis_report.html` — browser-readable report.
- `report/cfo_memo.md` — one-page decision memo.
- `results/answer_table.md` — answer table with calculation definitions.
- `results/answer_queries.sql` — DuckDB query pack mapped to the answer table.
- `results/` — machine-readable metric tables, experiment effects and quality audit.
- `src/build_project.py` — repeatable cleaning, analysis and report generation.
- `src/dashboard_app.py` — interactive dashboard with city, hour-band, week and experiment-group filters.
- `notebooks/analysis_walkthrough.ipynb` — notebook entry point for rerunning the analysis.

## Run it

From this folder in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python src\build_project.py
streamlit run src\dashboard_app.py
```

The dashboard opens locally in a browser. The generated data and reports are reproducible from the included challenge zip.

For the SQL pack, install DuckDB separately if needed, run it from the project root, and extract the raw challenge zip to `data/raw/unpacked/` for Q10 and Q11.

## Analysis definitions

- Deduplicate one event per `order_id`, preferring the app export where the app and legacy POS share a record.
- Treat naive app timestamps as IST. Convert `Z`-stamped legacy POS timestamps from UTC to IST.
- Normalize city aliases to Bengaluru, Mumbai, Gurugram and Hyderabad.
- Exclude test and non-delivered rows from delivered-order metrics. Link refund rows by removing the `-R` suffix, then attribute refunds to the original order's city and timestamp.
- Apply the brief's net revenue formula: `22% × (GMV − discount + linked negative refunds) + delivery fee`; subtract rider and ₹7 packaging costs.
- For night margins, charge ₹2,300 for every enabled store-night during the analysis window, including nights with no orders. Day orders carry no night-store overhead.
- Use all assigned customers, including zero-order customers, as the experiment denominator. Compare user-level outcomes with Welch confidence intervals and p-values.

## Key finding

Across the full launch window, night contribution is **₹-25.62 per delivered order** after all enabled store-night costs, compared with **₹94.88** per day order. Free delivery increased night orders per assigned user by **14.85%**, while the weekly lift faded from **36.57%** in week 1 to approximately zero in the final week; variable contribution per assigned user fell by **₹12.73**. See the CFO memo for the decision and caveats.

## Project contents

```text
data/raw/        Original challenge dataset zip
data/processed/  Clean delivered orders and assignment table
results/         Answers, city economics, experiment tables and quality audit
report/          PDF, HTML, CFO memo and AI-judgment note
src/             Reproducible analysis pipeline and dashboard
notebooks/       Jupyter walkthrough
```

## Publishing

The project is prepared locally. To meet the challenge's public-link requirement, publish this folder as a public GitHub repository and deploy `src/dashboard_app.py` to Streamlit Community Cloud or an equivalent host. Then paste the public repo, dashboard and report URLs into the Round 2 submission form.
