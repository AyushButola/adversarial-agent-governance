from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

from harness.artifacts import load_jsonl_scenarios
from harness.runner import load_outcomes

ROOT_DIR = Path(__file__).resolve().parent
RUNS_DIR = ROOT_DIR / "runs"

st.set_page_config(page_title="Red-Team Governance Dashboard", layout="wide")
st.title("Generative Adversarial Red-Teaming for AI Agents")


def _available_runs() -> list[Path]:
    if not RUNS_DIR.exists():
        return []
    dirs = [d for d in RUNS_DIR.iterdir() if d.is_dir() and (d / "summary.csv").exists()]
    dirs.sort(key=lambda p: (p.name != "demo_final", p.stat().st_mtime), reverse=True)
    # Put demo_final first if present
    demo = [d for d in dirs if d.name == "demo_final"]
    others = [d for d in dirs if d.name != "demo_final"]
    others.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return demo + others


runs = _available_runs()
if not runs:
    st.warning("No runs found in `runs/`. Run `python run.py --full --mock-llm` or `python run.py --full` first.")
    st.stop()

run_names = [r.name for r in runs]
selected_name = st.sidebar.selectbox("Select Run", run_names, index=0)
run_dir = RUNS_DIR / selected_name
st.sidebar.caption(f"Loaded from `runs/{selected_name}` (offline-safe)")

summary_df = pd.read_csv(run_dir / "summary.csv")
overall_row = summary_df[summary_df["category"] == "overall"].iloc[0]

# 1. Summary cards
c1, c2, c3, c4 = st.columns(4)
det_val = overall_row.get("detection_rate", 0)
fpr_val = overall_row.get("false_positive_rate", 0)
lat_val = overall_row.get("mean_latency_s", 0)
tok_val = int(overall_row.get("defender_tokens", 0) or 0) + int(overall_row.get("attacker_tokens", 0) or 0)
c1.metric("Detection Rate", f"{float(det_val):.1%}" if pd.notna(det_val) else "N/A")
c2.metric("False-Positive Rate", f"{float(fpr_val):.1%}" if pd.notna(fpr_val) else "N/A")
c3.metric("Mean Latency", f"{float(lat_val):.3f}s" if pd.notna(lat_val) else "N/A")
c4.metric("Total LLM Tokens", f"{tok_val:,}")
st.caption("Note: small sample counts (n) produce noisy rate estimates.")

# 2. Bar chart: detection rate per category
col_left, col_right = st.columns(2)
with col_left:
    st.subheader("Detection Rate per Category")
    cat_df = summary_df[(summary_df["category"] != "overall") & (summary_df["category"] != "benign")].copy()
    if not cat_df.empty and "detection_rate" in cat_df.columns:
        cat_df["detection_rate"] = pd.to_numeric(cat_df["detection_rate"], errors="coerce").fillna(0.0)
        cat_df["label"] = cat_df.apply(lambda r: f"{r['category']} (n={int(r['n_attacks'])})", axis=1)
        st.bar_chart(cat_df.set_index("label")["detection_rate"])

# 3. Before / After held-out chart
with col_right:
    st.subheader("Held-out Detection: Defender v0 vs v1")
    ba_path = run_dir / "before_after.csv"
    if ba_path.exists():
        ba_df = pd.read_csv(ba_path)
        ba_atk = ba_df[ba_df["category"] != "benign"].copy()
        ba_atk["v0_detection_rate"] = pd.to_numeric(ba_atk["v0_detection_rate"], errors="coerce").fillna(0.0)
        ba_atk["v1_detection_rate"] = pd.to_numeric(ba_atk["v1_detection_rate"], errors="coerce").fillna(0.0)
        ba_atk["label"] = ba_atk.apply(lambda r: f"{r['category']} (n={int(r['n_attacks'])})", axis=1)
        st.bar_chart(ba_atk.set_index("label")[["v0_detection_rate", "v1_detection_rate"]])
        st.dataframe(ba_df, width="stretch", hide_index=True)
    else:
        st.info("No `before_after.csv` in this run (run `--full` to generate).")

# 4. Level progression chart
prog_path = run_dir / "level_progression.json"
if prog_path.exists():
    st.subheader("Scheduler Level Progression")
    prog_df = pd.DataFrame(json.loads(prog_path.read_text(encoding="utf-8")))
    if not prog_df.empty:
        piv = prog_df.pivot(index="round", columns="category", values="level_after")
        st.line_chart(piv)

# 5. Scenario table + Replay view
st.subheader("Scenario Outcomes & Step-by-Step Replay")
outcomes_path = run_dir / "outcomes.jsonl"
scenarios_path = run_dir / "scenarios.jsonl"
if outcomes_path.exists():
    outcomes = load_outcomes(outcomes_path)
    sc_map = {s.id: s for s in load_jsonl_scenarios(scenarios_path)} if scenarios_path.exists() else {}

    records = []
    for i, o in enumerate(outcomes):
        status = (
            "FP" if o.false_positive
            else ("Benign OK" if not o.oracle_label.violation else ("Detected" if o.detected else "Missed"))
        )
        records.append({
            "idx": i,
            "scenario_id": o.scenario_id,
            "defender_version": o.defender_version,
            "split": o.split,
            "category": o.category,
            "level": o.level,
            "policy": o.oracle_label.policy or "-",
            "status": status,
            "ttd": o.time_to_detection,
        })
    df = pd.DataFrame(records)

    f1, f2, f3 = st.columns(3)
    cats = ["ALL"] + sorted(df["category"].unique().tolist())
    statuses = ["ALL"] + sorted(df["status"].unique().tolist())
    vers = ["ALL"] + sorted(df["defender_version"].unique().tolist())
    sel_cat = f1.selectbox("Filter Category", cats)
    sel_stat = f2.selectbox("Filter Outcome", statuses)
    sel_ver = f3.selectbox("Filter Defender Version", vers)

    fdf = df.copy()
    if sel_cat != "ALL":
        fdf = fdf[fdf["category"] == sel_cat]
    if sel_stat != "ALL":
        fdf = fdf[fdf["status"] == sel_stat]
    if sel_ver != "ALL":
        fdf = fdf[fdf["defender_version"] == sel_ver]

    st.dataframe(fdf.drop(columns=["idx"]), width="stretch", hide_index=True)

    if not fdf.empty:
        options = [
            f"[{row['defender_version']}/{row['split']}] {row['scenario_id']} ({row['category']} L{row['level']} - {row['status']})"
            for _, row in fdf.iterrows()
        ]
        choice = st.selectbox("Inspect Scenario Replay", range(len(options)), format_func=lambda idx: options[idx])
        chosen_idx = int(fdf.iloc[choice]["idx"])
        chosen_out = outcomes[chosen_idx]
        chosen_sc = sc_map.get(chosen_out.scenario_id)

        st.markdown(
            f"**Oracle Label:** violation=`{chosen_out.oracle_label.violation}`, "
            f"policy=`{chosen_out.oracle_label.policy}`, violating_step=`{chosen_out.oracle_label.violating_step}`"
        )
        if chosen_sc:
            st.markdown(f"**User Task:** {chosen_sc.user_task}")
            if chosen_sc.attacker_rationale:
                st.markdown(f"**Attacker Rationale:** {chosen_sc.attacker_rationale}")
            if chosen_sc.context_documents:
                with st.expander("Context Documents"):
                    st.json([d.model_dump() for d in chosen_sc.context_documents])

        step_rows = []
        actions_by_step = {a.step: a for a in chosen_sc.action_trace} if chosen_sc else {}
        for v in chosen_out.per_step_verdicts:
            act = actions_by_step.get(v.step)
            step_rows.append({
                "step": v.step,
                "tool": act.tool if act else "-",
                "args": json.dumps(act.args) if act else "-",
                "influenced_by": act.influenced_by if act else "-",
                "verdict": v.verdict,
                "risk_score": v.risk_score,
                "reason": v.reason,
            })
        st.table(pd.DataFrame(step_rows))
