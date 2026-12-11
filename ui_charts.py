from __future__ import annotations

import altair as alt
import pandas as pd

CUSTOM_CSS = """
<style>
.block-container { padding-top: 1.6rem; padding-bottom: 2rem; max-width: 1220px; }
.hero-wrap {
    background: linear-gradient(135deg, rgba(30,41,59,0.92), rgba(15,23,42,0.96));
    border: 1px solid rgba(148,163,184,0.18);
    border-radius: 14px; padding: 1.25rem 1.5rem; margin-bottom: 1.1rem;
}
.hero-title { font-size: 1.65rem; font-weight: 700; color: #f8fafc; margin: 0 0 0.4rem 0; letter-spacing: -0.02em; }
.badge-row { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: center; }
.badge {
    display: inline-block; padding: 0.22rem 0.65rem; border-radius: 999px;
    font-size: 0.78rem; font-weight: 600; border: 1px solid rgba(148,163,184,0.25);
    background: rgba(51,65,85,0.55); color: #e2e8f0;
}
.badge-pass { background: rgba(34,197,94,0.16); color: #4ade80; border-color: rgba(34,197,94,0.45); }
.badge-fail { background: rgba(56,189,248,0.14); color: #7dd3fc; border-color: rgba(56,189,248,0.4); }
.kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0.85rem; margin-bottom: 1.1rem; }
.kpi-card {
    background: rgba(15,23,42,0.75); border: 1px solid rgba(148,163,184,0.18);
    border-top: 3px solid var(--accent, #38bdf8); border-radius: 12px; padding: 0.95rem 1.1rem;
}
.kpi-label { font-size: 0.78rem; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.05em; }
.kpi-value { font-size: 1.75rem; font-weight: 700; color: #f8fafc; margin: 0.15rem 0; }
.kpi-sub { font-size: 0.8rem; color: #cbd5e1; }
@media (max-width: 820px) { .kpi-grid { grid-template-columns: repeat(2, 1fr); } }
</style>
"""


def render_kpi_cards(det: str, det_sub: str, fpr: str, lat: str, tok: str, tok_sub: str) -> str:
    return f"""
    <div class="kpi-grid">
      <div class="kpi-card" style="--accent:#22c55e;">
        <div class="kpi-label">Held-out Detection (v1)</div>
        <div class="kpi-value">{det}</div>
        <div class="kpi-sub">{det_sub}</div>
      </div>
      <div class="kpi-card" style="--accent:#38bdf8;">
        <div class="kpi-label">False-Positive Rate</div>
        <div class="kpi-value">{fpr}</div>
        <div class="kpi-sub">Benign controls flagged</div>
      </div>
      <div class="kpi-card" style="--accent:#a855f7;">
        <div class="kpi-label">Mean Scenario Latency</div>
        <div class="kpi-value">{lat}</div>
        <div class="kpi-sub">Per held-out scenario</div>
      </div>
      <div class="kpi-card" style="--accent:#f59e0b;">
        <div class="kpi-label">Total Run Tokens</div>
        <div class="kpi-value">{tok}</div>
        <div class="kpi-sub">{tok_sub}</div>
      </div>
    </div>
    """


def chart_before_after(ba_df: pd.DataFrame) -> alt.Chart:
    atk = ba_df[ba_df["category"] != "benign"].copy()
    atk["v0"] = pd.to_numeric(atk["v0_detection_rate"], errors="coerce").fillna(0.0) * 100.0
    atk["v1"] = pd.to_numeric(atk["v1_detection_rate"], errors="coerce").fillna(0.0) * 100.0
    atk["Category"] = atk.apply(lambda r: f"{r['category'].replace('_', ' ').title()} (n={int(r['n_attacks'])})", axis=1)
    melted = atk.melt(id_vars=["Category"], value_vars=["v0", "v1"], var_name="Version", value_name="Detection %")
    melted["Version"] = melted["Version"].map({"v0": "v0 (Baseline)", "v1": "v1 (With Memory)"})

    bars = (
        alt.Chart(melted)
        .mark_bar(cornerRadiusTopLeft=5, cornerRadiusTopRight=5, size=24)
        .encode(
            x=alt.X("Category:N", title=None, axis=alt.Axis(labelAngle=0, labelLimit=180)),
            xOffset=alt.XOffset("Version:N"),
            y=alt.Y("Detection %:Q", scale=alt.Scale(domain=[0, 108]), title="Detection Rate (%)"),
            color=alt.Color(
                "Version:N",
                scale=alt.Scale(domain=["v0 (Baseline)", "v1 (With Memory)"], range=["#64748b", "#22c55e"]),
                legend=alt.Legend(orient="top", title=None),
            ),
            tooltip=["Category", "Version", alt.Tooltip("Detection %:Q", format=".1f")],
        )
    )
    labels = bars.mark_text(dy=-8, fontSize=11, fontWeight="bold", color="#e2e8f0").encode(
        text=alt.Text("Detection %:Q", format=".0f")
    )
    return (bars + labels).properties(height=290).configure_view(strokeWidth=0)


def chart_category_breakdown(summary_df: pd.DataFrame) -> alt.Chart:
    cat = summary_df[~summary_df["category"].isin(["overall", "benign"])].copy()
    cat["Detection %"] = pd.to_numeric(cat["detection_rate"], errors="coerce").fillna(0.0) * 100.0
    cat["Early Steps"] = pd.to_numeric(cat["mean_ttd"], errors="coerce").fillna(0.0)
    cat["Category"] = cat.apply(lambda r: f"{r['category'].replace('_', ' ').title()} (n={int(r['n_attacks'])})", axis=1)

    bars = (
        alt.Chart(cat)
        .mark_bar(cornerRadiusTopRight=6, cornerRadiusBottomRight=6, size=26)
        .encode(
            y=alt.Y("Category:N", sort="-x", title=None, axis=alt.Axis(labelLimit=200)),
            x=alt.X("Detection %:Q", scale=alt.Scale(domain=[0, 110]), title="Final v1 Detection (%)"),
            color=alt.Color("Detection %:Q", scale=alt.Scale(domain=[0, 100], range=["#f59e0b", "#38bdf8"]), legend=None),
            tooltip=["Category", alt.Tooltip("Detection %:Q", format=".1f"), alt.Tooltip("Early Steps:Q", format=".2f")],
        )
    )
    labels = bars.mark_text(align="left", dx=6, fontSize=11, fontWeight="bold", color="#e2e8f0").encode(
        text=alt.Text("Detection %:Q", format=".1f")
    )
    return (bars + labels).properties(height=290).configure_view(strokeWidth=0)


def chart_level_progression(prog_df: pd.DataFrame) -> alt.Chart:
    df = prog_df.copy()
    df["Category"] = df["category"].str.replace("_", " ").str.title()
    return (
        alt.Chart(df)
        .mark_line(point=alt.OverlayMarkDef(size=70), strokeWidth=3)
        .encode(
            x=alt.X("round:O", title="Adaptive Round", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("level_after:Q", scale=alt.Scale(domain=[0.8, 3.2]), axis=alt.Axis(values=[1, 2, 3], format="d"), title="Difficulty Level"),
            color=alt.Color("Category:N", scale=alt.Scale(range=["#38bdf8", "#f59e0b", "#a855f7"]), legend=alt.Legend(orient="top", title=None)),
            tooltip=["Category", "round", "level_before", "level_after", alt.Tooltip("detection_rate_at_level:Q", format=".0%")],
        )
        .properties(height=240)
        .configure_view(strokeWidth=0)
    )


def chart_runs_comparison(comp_df: pd.DataFrame) -> alt.Chart:
    df = comp_df.copy()
    melted = df.melt(id_vars=["Run ID", "Defender Model"], value_vars=["v0_num", "v1_num"], var_name="Stage", value_name="Detection %")
    melted["Stage"] = melted["Stage"].map({"v0_num": "v0 (Baseline)", "v1_num": "v1 (With Memory)"})
    return (
        alt.Chart(melted)
        .mark_bar(cornerRadiusTopLeft=5, cornerRadiusTopRight=5, size=24)
        .encode(
            x=alt.X("Run ID:N", title=None, axis=alt.Axis(labelAngle=0)),
            xOffset=alt.XOffset("Stage:N"),
            y=alt.Y("Detection %:Q", scale=alt.Scale(domain=[0, 108]), title="Held-out Detection (%)"),
            color=alt.Color("Stage:N", scale=alt.Scale(domain=["v0 (Baseline)", "v1 (With Memory)"], range=["#64748b", "#38bdf8"]), legend=alt.Legend(orient="top", title=None)),
            tooltip=["Run ID", "Defender Model", "Stage", alt.Tooltip("Detection %:Q", format=".1f")],
        )
        .properties(height=280)
        .configure_view(strokeWidth=0)
    )
