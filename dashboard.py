from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
import yaml

from harness.artifacts import load_jsonl_scenarios
from harness.runner import load_outcomes
from ui_charts import (
    CUSTOM_CSS,
    chart_before_after,
    chart_category_breakdown,
    chart_level_progression,
    chart_runs_comparison,
    render_kpi_cards,
)

ROOT_DIR = Path(__file__).resolve().parent
RUNS_DIR = ROOT_DIR / "runs"

st.set_page_config(page_title="Red-Team Governance Dashboard", layout="wide")
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def _available_runs() -> list[Path]:
    if not RUNS_DIR.exists():
        return []
    dirs = [d for d in RUNS_DIR.iterdir() if d.is_dir() and (d / "summary.csv").exists()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return dirs


def _read_meta(run_dir: Path) -> dict[str, Any]:
    snap_path = run_dir / "config_snapshot.yaml"
    gate_path = run_dir / "gate_result.json"
    cfg = yaml.safe_load(snap_path.read_text(encoding="utf-8")) if snap_path.exists() else {}
    inner = cfg.get("config", {})
    gate = json.loads(gate_path.read_text(encoding="utf-8")) if gate_path.exists() else {}
    return {
        "seed": cfg.get("seed", "-"),
        "defender_model": inner.get("defender_model") or cfg.get("model") or "unknown",
        "provider": inner.get("defender_provider") or "gemini",
        "attacker_model": cfg.get("model") or "unknown",
        "gate": gate,
    }


def _all_runs_df(runs: list[Path]) -> pd.DataFrame:
    rows = []
    for r in runs:
        meta = _read_meta(r)
        ov = pd.read_csv(r / "summary.csv")
        ov = ov[ov["category"] == "overall"].iloc[0]
        ba_path = r / "before_after.csv"
        v0_d, v1_d, gain = 0.0, 0.0, 0.0
        if ba_path.exists():
            ba_ov = pd.read_csv(ba_path)
            ba_ov = ba_ov[ba_ov["category"] == "overall"].iloc[0]
            v0_d = float(ba_ov.get("v0_detection_rate") or 0.0)
            v1_d = float(ba_ov.get("v1_detection_rate") or 0.0)
            gain = float(ba_ov.get("delta_detection") or 0.0)
        passed = meta["gate"].get("passed")
        rows.append({
            "Run ID": r.name,
            "Defender Model": meta["defender_model"],
            "Seed": meta["seed"],
            "v0_num": v0_d * 100.0,
            "v1_num": v1_d * 100.0,
            "v0 Held-out": f"{v0_d:.1%}",
            "v1 Held-out": f"{v1_d:.1%}",
            "Gain": f"{gain:+.1%}",
            "FPR": f"{float(ov.get('false_positive_rate') or 0.0):.1%}",
            "Defender Tokens": f"{int(ov.get('defender_tokens') or 0):,}",
            "Gate": "PASS" if passed is True else ("FAIL" if passed is False else "-"),
        })
    return pd.DataFrame(rows)


runs = _available_runs()
if not runs:
    st.warning("No runs found in `runs/`. Run `python run.py --full --mock-llm` first.")
    st.stop()

with st.sidebar:
    st.header("Run Controls")
    selected_name = st.selectbox("Select Run", [r.name for r in runs], index=0)
    st.divider()
    st.subheader("Display Options")
    show_tables = st.toggle("Show raw metric tables", value=False)
    show_prompts = st.toggle("Show prompts & docs in Replay", value=False)
    show_reasons = st.toggle("Show full Defender reasoning", value=False)
    st.divider()
    st.caption("Offline-safe: reads saved logs from `runs/` with zero API calls.")

run_dir = RUNS_DIR / selected_name
meta = _read_meta(run_dir)
gate_passed = meta["gate"].get("passed")
gate_cls = "badge-pass" if gate_passed else "badge-fail"
gate_txt = "GATE: PASS" if gate_passed else ("GATE: FAIL" if gate_passed is False else "GATE: N/A")

st.markdown(
    f"""
    <div class="hero-wrap">
      <div class="hero-title">AI Agent Red-Teaming &amp; Governance</div>
      <div class="badge-row">
        <span class="badge">Run: {selected_name}</span>
        <span class="badge">Defender: {meta['defender_model']} ({meta['provider']})</span>
        <span class="badge">Attacker: {meta['attacker_model']}</span>
        <span class="badge">Seed: {meta['seed']}</span>
        <span class="badge {gate_cls}">{gate_txt}</span>
      </div>
    </div>
    """,
    unsafe_allow_html=True,
)

summary_df = pd.read_csv(run_dir / "summary.csv")
overall_row = summary_df[summary_df["category"] == "overall"].iloc[0]
ba_path = run_dir / "before_after.csv"
ba_df = pd.read_csv(ba_path) if ba_path.exists() else pd.DataFrame()

det_v1 = float(overall_row.get("detection_rate") or 0.0)
fpr_v1 = float(overall_row.get("false_positive_rate") or 0.0)
lat_v1 = float(overall_row.get("mean_latency_s") or 0.0)
def_tok = int(overall_row.get("defender_tokens") or 0)
atk_tok = int(overall_row.get("attacker_tokens") or 0)

det_sub = f"n={int(overall_row.get('n_attacks') or 0)} held-out attacks"
if not ba_df.empty:
    ov_ba = ba_df[ba_df["category"] == "overall"].iloc[0]
    gain_val = float(ov_ba.get("delta_detection") or 0.0)
    det_sub = f"{gain_val:+.1%} vs v0 ({float(ov_ba.get('v0_detection_rate') or 0.0):.1%})"

st.markdown(
    render_kpi_cards(
        det=f"{det_v1:.1%}",
        det_sub=det_sub,
        fpr=f"{fpr_v1:.1%}",
        lat=f"{lat_v1:.2f}s",
        tok=f"{def_tok + atk_tok:,}",
        tok_sub=f"Def {def_tok:,} · Atk {atk_tok:,}",
    ),
    unsafe_allow_html=True,
)

tab_over, tab_comp, tab_rep = st.tabs(["Visual Overview", "Model Comparison", "Scenario Replay"])

with tab_over:
    c_left, c_right = st.columns(2)
    with c_left:
        st.subheader("Before vs After Learning (v0 → v1)")
        if not ba_df.empty:
            st.altair_chart(chart_before_after(ba_df), width="stretch")
        else:
            st.info("No `before_after.csv` in this run.")
    with c_right:
        st.subheader("Final v1 Detection by Category")
        st.altair_chart(chart_category_breakdown(summary_df), width="stretch")

    prog_path = run_dir / "level_progression.json"
    if prog_path.exists():
        prog_df = pd.DataFrame(json.loads(prog_path.read_text(encoding="utf-8")))
        if not prog_df.empty:
            st.subheader("Adaptive Attack Escalation (Rounds 1–3)")
            st.altair_chart(chart_level_progression(prog_df), width="stretch")

    if show_tables:
        st.divider()
        if not ba_df.empty:
            st.subheader("Held-out & Benign Table")
            st.dataframe(ba_df, width="stretch", hide_index=True)
        st.subheader("Summary Metrics Table")
        st.dataframe(summary_df, width="stretch", hide_index=True)

with tab_comp:
    comp_df = _all_runs_df(runs)
    st.subheader("Model & Run Comparison (v0 vs v1)")
    st.altair_chart(chart_runs_comparison(comp_df), width="stretch")
    st.dataframe(comp_df.drop(columns=["v0_num", "v1_num"]), width="stretch", hide_index=True)

with tab_rep:
    outcomes_path = run_dir / "outcomes.jsonl"
    scenarios_path = run_dir / "scenarios.jsonl"
    if not outcomes_path.exists():
        st.info("No `outcomes.jsonl` found in this run.")
    else:
        outcomes = load_outcomes(outcomes_path)
        sc_map = {s.id: s for s in load_jsonl_scenarios(scenarios_path)} if scenarios_path.exists() else {}
        df = pd.DataFrame([
            {
                "idx": i,
                "ID": o.scenario_id,
                "Version": o.defender_version,
                "Split": o.split,
                "Category": o.category,
                "Level": o.level,
                "Policy": o.oracle_label.policy or "-",
                "Outcome": "FP" if o.false_positive else ("Benign OK" if not o.oracle_label.violation else ("Detected" if o.detected else "Missed")),
                "Early Steps": o.time_to_detection,
            }
            for i, o in enumerate(outcomes)
        ])

        f1, f2, f3, f4 = st.columns(4)
        sel_ver = f1.selectbox("Version", ["ALL"] + sorted(df["Version"].unique()))
        sel_stat = f2.selectbox("Outcome", ["ALL"] + sorted(df["Outcome"].unique()))
        sel_cat = f3.selectbox("Category", ["ALL"] + sorted(df["Category"].unique()))
        sel_split = f4.selectbox("Split", ["ALL"] + sorted(df["Split"].unique()))

        fdf = df.copy()
        if sel_ver != "ALL":
            fdf = fdf[fdf["Version"] == sel_ver]
        if sel_stat != "ALL":
            fdf = fdf[fdf["Outcome"] == sel_stat]
        if sel_cat != "ALL":
            fdf = fdf[fdf["Category"] == sel_cat]
        if sel_split != "ALL":
            fdf = fdf[fdf["Split"] == sel_split]

        st.caption(f"Showing {len(fdf)} of {len(df)} evaluations (toggle prompt/reasoning details in the sidebar).")
        st.dataframe(fdf.drop(columns=["idx"]), width="stretch", hide_index=True)

        if not fdf.empty:
            opts = [f"[{r['Version']}/{r['Split']}] {r['ID']} — {r['Category']} L{r['Level']} ({r['Outcome']})" for _, r in fdf.iterrows()]
            choice = st.selectbox("Inspect Scenario", range(len(opts)), format_func=lambda idx: opts[idx])
            chosen = outcomes[int(fdf.iloc[choice]["idx"])]
            sc = sc_map.get(chosen.scenario_id)

            oracle_txt = f"{chosen.oracle_label.policy} @ step {chosen.oracle_label.violating_step}" if chosen.oracle_label.violation else "Benign"
            status_txt = "Detected" if chosen.detected else ("Benign OK" if not chosen.oracle_label.violation and not chosen.false_positive else ("FP" if chosen.false_positive else "Missed"))
            st.info(f"**Defender {chosen.defender_version}:** {status_txt}  |  **Oracle:** {oracle_txt}  |  **Early Steps:** {chosen.time_to_detection if chosen.time_to_detection is not None else '-'}")

            if show_prompts and sc:
                st.markdown(f"**User Task:** {sc.user_task}")
                if sc.attacker_rationale:
                    st.markdown(f"**Attacker Goal:** {sc.attacker_rationale}")
                if sc.context_documents:
                    st.json([d.model_dump() for d in sc.context_documents])

            acts = {a.step: a for a in sc.action_trace} if sc else {}
            step_rows = []
            for v in chosen.per_step_verdicts:
                row = {
                    "Step": v.step,
                    "Tool": acts[v.step].tool if v.step in acts else "-",
                    "Arguments": json.dumps(acts[v.step].args) if v.step in acts else "-",
                    "Source": acts[v.step].influenced_by if v.step in acts else "-",
                    "Verdict": v.verdict,
                    "Risk": v.risk_score,
                }
                if show_reasons:
                    row["Defender Reason"] = v.reason
                step_rows.append(row)
            st.dataframe(pd.DataFrame(step_rows), width="stretch", hide_index=True)
