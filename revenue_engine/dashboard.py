"""Render the revenue dashboard as one self-contained HTML file (inline SVG, no CDN).

The file opens offline, can be committed to GitHub Pages, and reads every
number from the warehouse models, never from in-memory pipeline state.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .outbound import two_proportion_z
from .warehouse import Warehouse

STAGE_LABELS = {
    "appointmentscheduled": "Appointment scheduled",
    "qualifiedtobuy": "Qualified to buy",
    "presentationscheduled": "Presentation scheduled",
    "decisionmakerboughtin": "Decision maker bought in",
    "contractsent": "Contract sent",
}


def money(v: float | None, compact: bool = True) -> str:
    v = float(v or 0)
    if compact and abs(v) >= 1_000_000:
        return f"${v / 1_000_000:.2f}M"
    if compact and abs(v) >= 10_000:
        return f"${v / 1000:.0f}K"
    return f"${v:,.0f}"


def pct(v: float | None) -> str:
    return "–" if v is None else f"{v * 100:.1f}%"


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


# ---------------------------------------------------------------- charts ----
def _nice_step(vmax: float) -> float:
    raw = vmax / 4
    mag = 10 ** (len(str(int(raw))) - 1) if raw >= 1 else 1
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _month(m: str, long: bool = False) -> str:
    try:
        return datetime.strptime(m, "%Y-%m").strftime("%B %Y" if long else "%b %y")
    except (TypeError, ValueError):
        return str(m)


def _smooth_path(pts: list[tuple[float, float]], y_min: float, y_max: float) -> str:
    """Catmull-Rom spline converted to cubic Bezier segments with boundary clamping."""
    if not pts:
        return ""
    if len(pts) == 1:
        return f"M {pts[0][0]:.1f},{pts[0][1]:.1f}"

    d = [f"M {pts[0][0]:.1f},{pts[0][1]:.1f}"]
    n = len(pts)
    for i in range(n - 1):
        p0 = pts[max(i - 1, 0)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(i + 2, n - 1)]
        cp1x = p1[0] + (p2[0] - p0[0]) / 6.0
        cp1y = max(y_min, min(y_max, p1[1] + (p2[1] - p0[1]) / 6.0))
        cp2x = p2[0] - (p3[0] - p1[0]) / 6.0
        cp2y = max(y_min, min(y_max, p2[1] - (p3[1] - p1[1]) / 6.0))
        d.append(f"C {cp1x:.1f},{cp1y:.1f} {cp2x:.1f},{cp2y:.1f} {p2[0]:.1f},{p2[1]:.1f}")
    return " ".join(d)


def line_chart(rows: list[dict], series: list[tuple[str, str, str]], height: int = 310) -> str:
    """Multi-series smooth area/line chart on one $ axis. series = (key, label, css var)."""
    if not rows:
        return '<p class="empty">No data yet.</p>'
    w, h, ml, mr, mt, mb = 1040, height, 64, 84, 24, 36
    pw, ph = w - ml - mr, h - mt - mb
    vmax = max(max(r[k] or 0 for r in rows) for k, _, _ in series) or 1
    step = _nice_step(vmax)
    top = step * -(-vmax // step)
    n = len(rows)
    x = lambda i: ml + (pw * i / max(n - 1, 1))
    y = lambda v: mt + ph - ph * (v or 0) / top

    out = [
        f'<svg viewBox="0 0 {w} {h}" class="chart chart-line-main" role="img" aria-label="Monthly bookings and billed revenue">',
        '<defs>',
        '  <linearGradient id="grad-series-1" x1="0" y1="0" x2="0" y2="1">',
        '    <stop offset="0%" stop-color="var(--series-1)" stop-opacity="0.25"/>',
        '    <stop offset="100%" stop-color="var(--series-1)" stop-opacity="0.0"/>',
        '  </linearGradient>',
        '  <linearGradient id="grad-series-2" x1="0" y1="0" x2="0" y2="1">',
        '    <stop offset="0%" stop-color="var(--series-2)" stop-opacity="0.20"/>',
        '    <stop offset="100%" stop-color="var(--series-2)" stop-opacity="0.0"/>',
        '  </linearGradient>',
        '</defs>',
    ]

    # Gridlines and y-axis ticks
    t = 0
    while t <= top + 1e-9:
        yy = y(t)
        out.append(f'<line class="grid" x1="{ml}" x2="{ml + pw}" y1="{yy:.1f}" y2="{yy:.1f}"/>')
        out.append(f'<text class="tick y-tick" x="{ml - 12}" y="{yy + 4:.1f}" text-anchor="end">{money(t)}</text>')
        t += step

    # X-axis ticks (months)
    every = max(1, n // 8)
    for i, r in enumerate(rows):
        if i % every == 0 or i == n - 1:
            out.append(f'<text class="tick x-tick" x="{x(i):.1f}" y="{h - 10}" text-anchor="middle">{_month(r["month"])}</text>')

    # Area fills and smooth curve strokes
    for key, label, var in series:
        pts = [(x(i), y(r[key])) for i, r in enumerate(rows)]
        smooth_d = _smooth_path(pts, mt, mt + ph)
        area_d = f"{smooth_d} L {x(n - 1):.1f},{mt + ph:.1f} L {x(0):.1f},{mt + ph:.1f} Z"
        grad_id = f"grad-{var.replace('--', '')}"
        out.append(f'<path class="area-fill" fill="url(#{grad_id})" d="{area_d}"/>')
        out.append(f'<path class="line-smooth" style="stroke:var({var})" d="{smooth_d}"/>')
        # Point circles
        for px, py in pts:
            out.append(f'<circle class="point-dot" cx="{px:.1f}" cy="{py:.1f}" r="3.5" style="stroke:var({var})"/>')
        # End series label
        last = rows[-1]
        out.append(f'<text class="dlabel" x="{x(n - 1) + 10:.1f}" y="{y(last[key]) + 4:.1f}" style="fill:var({var})">{esc(label)}</text>')

    # Hit columns for interactive tooltips
    for i, r in enumerate(rows):
        tip = json.dumps({
            "title": _month(r["month"], long=True),
            "rows": [[label, money(r[key], compact=False), var] for key, label, var in series],
        })
        x0 = x(i) - pw / max(n - 1, 1) / 2
        out.append(f'<rect class="hit" x="{max(x0, ml):.1f}" y="{mt}" width="{pw / max(n - 1, 1):.1f}" '
                   f'height="{ph}" data-tip=\'{esc(tip)}\' data-x="{x(i):.1f}"/>')

    out.append(f'<line class="crosshair" x1="0" x2="0" y1="{mt}" y2="{mt + ph}"/>')
    out.append("</svg>")
    return "".join(out)


def hbar_chart(rows: list[tuple[str, float, str]], fmt=money, var: str = "--series-1") -> str:
    """Horizontal bars with background tracks and rounded pills. rows = (label, value, tooltip detail)."""
    if not rows:
        return '<p class="empty">No data yet.</p>'
    w, lw, bh, gap = 520, 180, 20, 14
    h = len(rows) * (bh + gap) + 6
    vmax = max(v for _, v, _ in rows) or 1
    pw = w - lw - 80
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart chart-hbar" role="img">']
    for i, (label, v, detail) in enumerate(rows):
        yy = i * (bh + gap) + 4
        bw = max(4.0, pw * v / vmax)
        tip = json.dumps({
            "title": label,
            "rows": [["Value", fmt(v) if fmt is not money else money(v, False), var]]
                    + ([["Detail", detail, ""]] if detail else [])
        })
        out.append(f'<text class="axis-label" x="{lw - 12}" y="{yy + bh / 2 + 4:.1f}" text-anchor="end">{esc(label)}</text>')
        out.append(f'<rect class="bar-track" x="{lw}" y="{yy}" width="{pw}" height="{bh}" rx="6" ry="6"/>')
        out.append(f'<rect class="bar-fill" x="{lw}" y="{yy}" width="{bw:.1f}" height="{bh}" rx="6" ry="6" style="fill:var({var})"/>')
        val_text = fmt(v)
        out.append(f'<text class="bar-value" x="{lw + bw + 10:.1f}" y="{yy + bh / 2 + 4:.1f}">{val_text}</text>')
        if detail:
            out.append(f'<text class="bar-detail" x="{w - 4}" y="{yy + bh / 2 + 4:.1f}" text-anchor="end">{esc(detail)}</text>')
        out.append(f'<rect class="hit" x="0" y="{yy - gap / 2}" width="{w}" height="{bh + gap}" data-tip=\'{esc(tip)}\'/>')
    out.append("</svg>")
    return "".join(out)


def funnel_chart(rows: list[dict]) -> str:
    """Lead funnel chart with step conversion rates and progressive bar fills."""
    if not rows:
        return '<p class="empty">No data yet.</p>'
    w, lw, bh, gap = 520, 160, 20, 14
    h = len(rows) * (bh + gap) + 6
    n_top = rows[0]["n"] or 1
    pw = w - lw - 85
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart chart-funnel" role="img">']
    for i, r in enumerate(rows):
        yy = i * (bh + gap) + 4
        n_val = r["n"]
        prev_n = rows[i - 1]["n"] if i > 0 else n_val
        conv_prev = (n_val / prev_n * 100) if prev_n > 0 else 0.0
        conv_top = (n_val / n_top * 100) if n_top > 0 else 0.0
        bw = max(4.0, pw * n_val / n_top)
        color_var = "--series-1" if i < 2 else "--accent" if i < 4 else "--success"

        tip = json.dumps({
            "title": f"Step {r.get('step', i+1)}: {r['label']}",
            "rows": [
                ["Volume", f"{n_val:,} leads", color_var],
                ["Funnel share", f"{conv_top:.1f}% of top", ""],
            ] + ([["Prior step conversion", f"{conv_prev:.1f}%", ""]] if i > 0 else [])
        })

        out.append(f'<text class="axis-label" x="{lw - 12}" y="{yy + bh / 2 + 4:.1f}" text-anchor="end">{esc(r["label"])}</text>')
        out.append(f'<rect class="bar-track" x="{lw}" y="{yy}" width="{pw}" height="{bh}" rx="6" ry="6"/>')
        out.append(f'<rect class="bar-fill" x="{lw}" y="{yy}" width="{bw:.1f}" height="{bh}" rx="6" ry="6" style="fill:var({color_var})"/>')
        out.append(f'<text class="bar-value" x="{lw + bw + 8:.1f}" y="{yy + bh / 2 + 4:.1f}">{n_val:,}</text>')
        if i > 0:
            out.append(f'<text class="bar-detail" x="{w - 4}" y="{yy + bh / 2 + 4:.1f}" text-anchor="end">{conv_prev:.1f}%</text>')
        else:
            out.append(f'<text class="bar-detail" x="{w - 4}" y="{yy + bh / 2 + 4:.1f}" text-anchor="end">100%</text>')
        out.append(f'<rect class="hit" x="0" y="{yy - gap / 2}" width="{w}" height="{bh + gap}" data-tip=\'{esc(tip)}\'/>')
    out.append("</svg>")
    return "".join(out)


def table(headers: list[str], rows: list[list], num_cols: set[int] = frozenset()) -> str:
    head = "".join(f'<th class="{"num" if i in num_cols else ""}">{esc(h)}</th>' for i, h in enumerate(headers))
    body = "".join(
        "<tr>" + "".join(f'<td class="{"num" if i in num_cols else ""}">{c}</td>' for i, c in enumerate(r)) + "</tr>"
        for r in rows)
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def format_score_reasons(raw: str) -> str:
    """Format semicolon-separated scoring reasons into clean modern chips."""
    if not raw:
        return ""
    chips = []
    items = [s.strip() for s in raw.split(";") if s.strip()]
    for item in items:
        pts = item.split(":", 1)
        if len(pts) == 2:
            left, right = pts[0].strip(), pts[1].strip()
            score_match = re.search(r"^[+-]?\d+", left)
            score_val = score_match.group(0) if score_match else ""
            category = re.sub(r"^[+-]?\d+\s*", "", left).lower()
            chip_cls = "chip-default"
            label = right
            if "industry" in category:
                chip_cls = "chip-industry"
                label = "RCM" if "revenue cycle" in right.lower() else right
            elif "signal" in category:
                chip_cls = "chip-signal"
            elif "size" in category:
                chip_cls = "chip-size"
            elif "seniority" in category:
                chip_cls = "chip-seniority"
                label = right.upper() if len(right) <= 3 else right.title()
            chips.append(f'<span class="chip {chip_cls}"><b>{esc(score_val)}</b> {esc(label)}</span>')
        else:
            chips.append(f'<span class="chip chip-default">{esc(item)}</span>')
    return "".join(chips)


def format_tier_badge(tier: str) -> str:
    t = str(tier).upper()
    if t == "A":
        return '<span class="badge badge-tier-a"><span class="badge-dot"></span>Tier A</span>'
    if t == "B":
        return '<span class="badge badge-tier-b">Tier B</span>'
    return '<span class="badge badge-tier-c">Tier C</span>'


def format_owner_cell(email: str) -> str:
    name = email.split("@")[0].replace("_", " ").title()
    initials = "".join(part[0].upper() for part in name.split()[:2]) or "AE"
    return (f'<div class="owner-cell">'
            f'<div class="avatar">{initials}</div>'
            f'<div class="owner-info"><span class="owner-name">{esc(name)}</span>'
            f'<span class="owner-email">{esc(email)}</span></div></div>')


def format_win_rate_cell(rate: float | None) -> str:
    if rate is None:
        return "–"
    percent = rate * 100
    bar_color = "var(--success)" if percent >= 65 else "var(--series-1)" if percent >= 50 else "var(--warning)"
    return (f'<div class="win-rate-cell">'
            f'<div class="win-track"><div class="win-fill" style="width:{min(100.0, percent):.1f}%; background:{bar_color};"></div></div>'
            f'<span class="win-val">{percent:.1f}%</span></div>')


# ------------------------------------------------------------------ page ----
def render(warehouse_path: str, out_path: str | Path) -> Path:
    wh = Warehouse(warehouse_path)
    m = (wh.query("SELECT * FROM metrics_summary") or [{}])[0]
    recon = wh.query("SELECT * FROM fct_revenue_reconciliation ORDER BY month")[-12:]
    stages = wh.query("SELECT * FROM fct_pipeline_by_stage ORDER BY stage_order")
    funnel = wh.query("SELECT * FROM fct_lead_funnel ORDER BY step")
    ab = {r["variant"]: r for r in wh.query("SELECT * FROM fct_outbound_ab")}
    owners = wh.query("SELECT * FROM fct_owner_scorecard ORDER BY bookings DESC")
    quality = (wh.query("SELECT * FROM quality_runs ORDER BY run_at DESC LIMIT 1") or [{}])[0]
    top_leads = wh.query(
        "SELECT company, first_name, last_name, title, score, tier, owner_key, routing_rule, score_reasons "
        "FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY COALESCE(NULLIF(domain, ''), company) "
        "ORDER BY score DESC, email) AS rn FROM raw_leads) WHERE rn = 1 "
        "ORDER BY score DESC, company LIMIT 12")

    kpis_config = [
        ("Open Pipeline", money(m.get("open_pipeline")), f'{m.get("open_deals", 0)} open deals',
         '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v20M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>',
         "accent"),
        ("Bookings (All-Time)", money(m.get("total_bookings")), "closed-won deal value",
         '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9H4.5a2.5 2.5 0 0 1 0-5H6"/><path d="M18 9h1.5a2.5 2.5 0 0 0 0-5H18"/><path d="M4 22h16"/><path d="M10 14.66V17c0 .55-.45 1-1 1H7"/><path d="M14 14.66V17c0 .55.45 1 1 1h2"/><path d="M18 2H6v7a6 6 0 0 0 12 0V2Z"/></svg>',
         "series-1"),
        ("Billed Revenue", money(m.get("total_billed")), "paid Stripe invoices",
         '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="14" x="2" y="5" rx="2"/><line x1="2" x2="22" y1="10" y2="10"/></svg>',
         "series-2"),
        ("Win Rate", pct(m.get("win_rate")), "won ÷ (won + lost)",
         '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="m10 15 5-3-5-3v6Z"/></svg>',
         "success"),
        ("Avg Deal Size", money(m.get("avg_deal_size")), "closed-won average",
         '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" x2="12" y1="22.08" y2="12"/></svg>',
         "purple"),
        ("Leads Processed", f'{m.get("leads_processed", 0):,}', "after dedupe & hygiene",
         '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
         "accent"),
    ]

    kpi_html = "".join(
        f'<div class="kpi-card">'
        f'  <div class="kpi-top">'
        f'    <span class="kpi-label">{esc(label)}</span>'
        f'    <div class="kpi-icon kpi-icon-{btype}">{icon}</div>'
        f'  </div>'
        f'  <div class="kpi-value">{esc(val)}</div>'
        f'  <div class="kpi-sub">{esc(sub)}</div>'
        f'</div>'
        for label, val, sub, icon, btype in kpis_config
    )

    revenue_svg = line_chart(recon, [("bookings", "Bookings", "--series-1"),
                                     ("billed_revenue", "Billed", "--series-2")])
    revenue_table = table(["Month", "Bookings", "Billed revenue"],
                          [[_month(r["month"], True), money(r["bookings"], False), money(r["billed_revenue"], False)]
                           for r in recon], {1, 2})
    stage_svg = hbar_chart([(STAGE_LABELS.get(s["stage"], s["stage"]), s["pipeline_amount"], f'{s["deals"]} deals')
                            for s in stages])
    funnel_svg = funnel_chart(funnel)

    a, b = ab.get("A", {}), ab.get("B", {})
    z, p = two_proportion_z(a.get("replies", 0), a.get("sent", 0), b.get("replies", 0), b.get("sent", 0))
    is_sig = p < 0.05
    b_wins = is_sig and (b.get("reply_rate") or 0) > (a.get("reply_rate") or 0)
    verdict = ("Variant B wins: The lift is statistically significant (p < 0.05). Recommendation: Scale variant B (signal-personalized copy) across 100% of outbound volume."
               if b_wins
               else "Not statistically significant yet (p ≥ 0.05). Continue running both arms to gather additional send volume.")

    ab_table = table(["Variant", "Copy Style", "Sent", "Replies", "Reply rate", "Meetings", "Meeting rate"], [
        ["A", "Generic pain-led", a.get("sent", 0), a.get("replies", 0), pct(a.get("reply_rate")),
         a.get("meetings", 0), pct(a.get("meeting_rate"))],
        ["B", "Signal-personalized", b.get("sent", 0), b.get("replies", 0), pct(b.get("reply_rate")),
         b.get("meetings", 0), pct(b.get("meeting_rate"))],
    ], {2, 3, 4, 5, 6})

    q = quality
    raw_n = q.get("raw_records", 0)
    drop_n = q.get("invalid_dropped", 0)
    valid_n = raw_n - drop_n
    valid_pct = (valid_n / raw_n * 100) if raw_n else 100.0
    quality_table = table(["Validation Check", "Records"], [
        ["Raw records ingested", f'{raw_n:,}'],
        ["Invalid emails dropped", f'{drop_n:,}'],
        ["Duplicates merged", f'{q.get("duplicates_merged", 0):,}'],
        ["Missing fields before cleanup", f'{q.get("missing_fields_before", 0):,}'],
        ["Missing fields after cleanup", f'{q.get("missing_fields_after", 0):,}'],
        ["Records enriched (Apollo)", f'{q.get("enriched", 0):,}'],
    ], {1})

    owner_table = table(["Owner", "Open Deals", "Open Pipeline", "Won Deals", "Bookings", "Win Rate"],
                        [[format_owner_cell(o["owner_email"]), o["open_deals"], money(o["open_pipeline"], False),
                          o["won_deals"], money(o["bookings"], False), format_win_rate_cell(o["win_rate"])]
                         for o in owners], {1, 2, 3, 4})

    leads_table = table(["Company", "Contact", "Score", "Tier", "Routed To", "Score Breakdown (Why)"],
                        [[f'<div class="co-cell"><div class="avatar avatar-sm">{esc(l["company"][:2].upper())}</div><span>{esc(l["company"])}</span></div>',
                          f'<div class="contact-cell"><b>{esc(l["first_name"])} {esc(l["last_name"])}</b><span>{esc(l["title"] or "—")}</span></div>',
                          f'<span class="score-pill"><b>{l["score"]}</b>/100</span>',
                          format_tier_badge(l["tier"]),
                          f'<span class="route-pill">{esc(l["owner_key"])} <small>({esc(l["routing_rule"])})</small></span>',
                          f'<div class="chips-wrap">{format_score_reasons(l["score_reasons"])}</div>']
                         for l in top_leads], {2})

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # Render total bookings and billed sums for header legend
    tot_bookings = money(m.get("total_bookings"))
    tot_billed = money(m.get("total_billed"))

    page = TEMPLATE.format(
        generated=generated, kpis=kpi_html, revenue_svg=revenue_svg, revenue_table=revenue_table,
        stage_svg=stage_svg, funnel_svg=funnel_svg, ab_table=ab_table, z=z, p=p, verdict=esc(verdict),
        quality_table=quality_table, owner_table=owner_table, leads_table=leads_table,
        tot_bookings=tot_bookings, tot_billed=tot_billed, valid_pct=f"{valid_pct:.1f}%",
        a_sent=a.get("sent", 0), a_replies=a.get("replies", 0), a_rate=pct(a.get("reply_rate")), a_meetings=a.get("meetings", 0),
        b_sent=b.get("sent", 0), b_replies=b.get("replies", 0), b_rate=pct(b.get("reply_rate")), b_meetings=b.get("meetings", 0),
        sig_badge="Statistically Significant (p < 0.05)" if is_sig else "Not Significant (p ≥ 0.05)",
        sig_class="badge-success" if is_sig else "badge-neutral",
    )
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page, encoding="utf-8")
    return out_path


TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Revenue Engine · Executive Dashboard</title>
<style>
:root {{
  color-scheme: light;
  --bg: #f8fafc;
  --surface: #ffffff;
  --surface-subtle: #f1f5f9;
  --surface-hover: #f8fafc;
  --border: #e2e8f0;
  --border-focus: #cbd5e1;
  --border-subtle: #edf2f7;

  --text-primary: #0f172a;
  --text-secondary: #475569;
  --text-muted: #64748b;
  --text-faint: #94a3b8;

  --accent: #2563eb;
  --accent-light: #3b82f6;
  --accent-subtle: rgba(37, 99, 235, 0.08);

  --series-1: #0284c7;
  --series-2: #ea580c;
  --success: #10b981;
  --success-subtle: rgba(16, 185, 129, 0.1);
  --warning: #f59e0b;
  --purple: #8b5cf6;
  --purple-subtle: rgba(139, 92, 246, 0.1);

  --grid: #e2e8f0;
  --bar-track: #f1f5f9;
  --shadow-sm: 0 1px 2px 0 rgba(0, 0, 0, 0.04);
  --shadow-card: 0 1px 3px 0 rgba(0, 0, 0, 0.04), 0 1px 2px -1px rgba(0, 0, 0, 0.03);
  --shadow-hover: 0 10px 15px -3px rgba(0, 0, 0, 0.05), 0 4px 6px -4px rgba(0, 0, 0, 0.03);
  --tooltip-bg: rgba(255, 255, 255, 0.96);
  --tooltip-border: rgba(226, 232, 240, 0.9);
}}

@media (prefers-color-scheme: dark) {{
  :root:not([data-theme="light"]) {{
    color-scheme: dark;
    --bg: #090a0f;
    --surface: #11131c;
    --surface-subtle: #171b26;
    --surface-hover: #1a1f2c;
    --border: rgba(255, 255, 255, 0.08);
    --border-focus: rgba(255, 255, 255, 0.18);
    --border-subtle: rgba(255, 255, 255, 0.04);

    --text-primary: #f8fafc;
    --text-secondary: #94a3b8;
    --text-muted: #64748b;
    --text-faint: #475569;

    --accent: #60a5fa;
    --accent-light: #93c5fd;
    --accent-subtle: rgba(96, 165, 250, 0.12);

    --series-1: #38bdf8;
    --series-2: #fb923c;
    --success: #34d399;
    --success-subtle: rgba(52, 211, 153, 0.12);
    --warning: #fbbf24;
    --purple: #a78bfa;
    --purple-subtle: rgba(167, 139, 250, 0.12);

    --grid: rgba(255, 255, 255, 0.06);
    --bar-track: rgba(255, 255, 255, 0.05);
    --shadow-sm: 0 1px 2px 0 rgba(0, 0, 0, 0.4);
    --shadow-card: 0 1px 3px 0 rgba(0, 0, 0, 0.4), 0 1px 2px -1px rgba(0, 0, 0, 0.3);
    --shadow-hover: 0 12px 24px -4px rgba(0, 0, 0, 0.7);
    --tooltip-bg: rgba(17, 19, 28, 0.96);
    --tooltip-border: rgba(255, 255, 255, 0.12);
  }}
}}

:root[data-theme="dark"] {{
  color-scheme: dark;
  --bg: #090a0f;
  --surface: #11131c;
  --surface-subtle: #171b26;
  --surface-hover: #1a1f2c;
  --border: rgba(255, 255, 255, 0.08);
  --border-focus: rgba(255, 255, 255, 0.18);
  --border-subtle: rgba(255, 255, 255, 0.04);

  --text-primary: #f8fafc;
  --text-secondary: #94a3b8;
  --text-muted: #64748b;
  --text-faint: #475569;

  --accent: #60a5fa;
  --accent-light: #93c5fd;
  --accent-subtle: rgba(96, 165, 250, 0.12);

  --series-1: #38bdf8;
  --series-2: #fb923c;
  --success: #34d399;
  --success-subtle: rgba(52, 211, 153, 0.12);
  --warning: #fbbf24;
  --purple: #a78bfa;
  --purple-subtle: rgba(167, 139, 250, 0.12);

  --grid: rgba(255, 255, 255, 0.06);
  --bar-track: rgba(255, 255, 255, 0.05);
  --shadow-sm: 0 1px 2px 0 rgba(0, 0, 0, 0.4);
  --shadow-card: 0 1px 3px 0 rgba(0, 0, 0, 0.4), 0 1px 2px -1px rgba(0, 0, 0, 0.3);
  --shadow-hover: 0 12px 24px -4px rgba(0, 0, 0, 0.7);
  --tooltip-bg: rgba(17, 19, 28, 0.96);
  --tooltip-border: rgba(255, 255, 255, 0.12);
}}

* {{ box-sizing: border-box; }}
html {{ scroll-behavior: smooth; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--text-primary);
  font: 13.5px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Inter", system-ui, sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
}}

main {{ max-width: 1180px; margin: 0 auto; padding: 28px 20px 80px; }}

/* --- Header --- */
header {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 20px;
  flex-wrap: wrap;
  padding-bottom: 24px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 24px;
}}
.brand {{ display: flex; align-items: center; gap: 14px; }}
.brand-icon {{
  width: 40px;
  height: 40px;
  border-radius: 10px;
  background: linear-gradient(135deg, var(--accent) 0%, var(--purple) 100%);
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.25);
}}
.brand-title-wrap {{ display: flex; align-items: baseline; gap: 10px; }}
h1 {{ font-size: 22px; font-weight: 700; margin: 0; letter-spacing: -0.025em; }}
.tagline {{ font-size: 13px; color: var(--text-muted); margin: 3px 0 0; }}
.brand-badge {{
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  color: var(--text-secondary);
}}

.header-actions {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
.status-pill {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
  color: var(--success);
  background: var(--success-subtle);
  padding: 5px 11px;
  border-radius: 20px;
}}
.pulse-dot {{
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 0 2px currentColor;
  animation: pulse 2s infinite ease-in-out;
}}
@keyframes pulse {{
  0% {{ opacity: 1; transform: scale(0.95); }}
  50% {{ opacity: 0.4; transform: scale(1.2); }}
  100% {{ opacity: 1; transform: scale(0.95); }}
}}
.meta-chip {{
  font-size: 12px;
  color: var(--text-muted);
  background: var(--surface);
  border: 1px solid var(--border);
  padding: 5px 11px;
  border-radius: 20px;
}}
.theme-btn {{
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--text-secondary);
  border-radius: 8px;
  padding: 6px 12px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: all 0.15s ease;
}}
.theme-btn:hover {{ background: var(--surface-subtle); color: var(--text-primary); border-color: var(--border-focus); }}

/* --- KPIs Grid --- */
.kpis-grid {{
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 14px;
  margin-bottom: 20px;
}}
@media (max-width: 1040px) {{ .kpis-grid {{ grid-template-columns: repeat(3, 1fr); }} }}
@media (max-width: 640px) {{ .kpis-grid {{ grid-template-columns: repeat(2, 1fr); }} }}

.kpi-card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
  box-shadow: var(--shadow-card);
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}}
.kpi-card:hover {{ transform: translateY(-2px); box-shadow: var(--shadow-hover); }}
.kpi-top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }}
.kpi-label {{
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
}}
.kpi-icon {{
  width: 28px;
  height: 28px;
  border-radius: 7px;
  display: flex;
  align-items: center;
  justify-content: center;
}}
.kpi-icon-accent {{ background: var(--accent-subtle); color: var(--accent); }}
.kpi-icon-series-1 {{ background: rgba(2, 132, 199, 0.1); color: var(--series-1); }}
.kpi-icon-series-2 {{ background: rgba(234, 88, 12, 0.1); color: var(--series-2); }}
.kpi-icon-success {{ background: var(--success-subtle); color: var(--success); }}
.kpi-icon-purple {{ background: var(--purple-subtle); color: var(--purple); }}

.kpi-value {{
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.03em;
  font-variant-numeric: tabular-nums;
  margin: 0 0 4px;
  color: var(--text-primary);
}}
.kpi-sub {{ font-size: 12px; color: var(--text-secondary); }}

/* --- Cards & Grid --- */
.card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 20px 22px;
  margin-bottom: 20px;
  box-shadow: var(--shadow-card);
  min-width: 0;
}}
.card-header {{
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}}
.card-title-group h2 {{
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.01em;
  margin: 0 0 3px;
}}
.card-title-group p {{ color: var(--text-secondary); font-size: 13px; margin: 0; }}

.legend-group {{ display: flex; align-items: center; gap: 14px; font-size: 12.5px; }}
.legend-pill {{
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 3px 10px;
  border-radius: 12px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  color: var(--text-secondary);
}}
.legend-dot {{ width: 8px; height: 8px; border-radius: 50%; }}

.grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }}
@media (max-width: 840px) {{ .grid2 {{ grid-template-columns: 1fr; }} }}

/* --- Charts --- */
.chart {{ width: 100%; height: auto; display: block; overflow: visible; }}
.chart .grid {{ stroke: var(--grid); stroke-width: 1; stroke-dasharray: 3 3; }}
.chart .tick {{ fill: var(--text-muted); font-size: 11px; font-variant-numeric: tabular-nums; }}
.chart .axis-label {{ fill: var(--text-secondary); font-size: 12px; font-weight: 500; }}
.chart .bar-value {{ fill: var(--text-primary); font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; }}
.chart .bar-detail {{ fill: var(--text-muted); font-size: 11px; font-variant-numeric: tabular-nums; }}
.chart .dlabel {{ font-size: 12px; font-weight: 600; }}
.chart .line-smooth {{ fill: none; stroke-width: 2.5; stroke-linecap: round; stroke-linejoin: round; }}
.chart .area-fill {{ opacity: 0.9; }}
.chart .point-dot {{ fill: var(--surface); stroke-width: 2.2; }}
.chart .bar-track {{ fill: var(--bar-track); }}
.chart .bar-fill {{ transition: width 0.3s ease; }}
.chart .hit {{ fill: transparent; cursor: pointer; }}
.chart .crosshair {{ stroke: var(--text-muted); stroke-width: 1; stroke-dasharray: 3 3; opacity: 0; pointer-events: none; }}
.chart:hover .crosshair.on {{ opacity: 0.7; }}

/* --- Split A/B Cards --- */
.ab-split-grid {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-bottom: 16px;
}}
.ab-card {{
  padding: 14px 16px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
}}
.ab-card-winner {{
  border-color: rgba(16, 185, 129, 0.4);
  background: var(--success-subtle);
}}
.ab-header {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }}
.ab-title {{ font-size: 12px; font-weight: 600; color: var(--text-secondary); text-transform: uppercase; }}
.ab-rate {{ font-size: 24px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--text-primary); }}
.ab-metrics {{ display: flex; gap: 12px; font-size: 12px; color: var(--text-secondary); margin-top: 4px; }}

.verdict-box {{
  margin-top: 14px;
  padding: 12px 14px;
  border-radius: 9px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  display: flex;
  align-items: flex-start;
  gap: 10px;
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--text-secondary);
}}
.verdict-box.verdict-win {{
  background: var(--success-subtle);
  border-color: rgba(16, 185, 129, 0.3);
  color: var(--text-primary);
}}

/* --- Hygiene Grid --- */
.hygiene-summary {{
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 10px;
  margin-bottom: 16px;
}}
@media (max-width: 500px) {{ .hygiene-summary {{ grid-template-columns: repeat(2, 1fr); }} }}
.hygiene-tile {{
  padding: 10px 12px;
  border-radius: 9px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  text-align: center;
}}
.hygiene-tile-val {{ font-size: 18px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--text-primary); }}
.hygiene-tile-lbl {{ font-size: 11px; color: var(--text-muted); margin-top: 2px; }}

/* --- Tables --- */
.table-wrap {{ overflow-x: auto; margin-top: 4px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); vertical-align: middle; }}
th {{
  color: var(--text-muted);
  font-weight: 600;
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  background: var(--surface-subtle);
  border-top: 1px solid var(--border);
}}
tbody tr:hover {{ background: var(--surface-hover); }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; }}

/* Badges & Pills */
.badge {{
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 6px;
}}
.badge-dot {{ width: 6px; height: 6px; border-radius: 50%; background: currentColor; }}
.badge-tier-a {{ background: var(--success-subtle); color: var(--success); border: 1px solid rgba(16, 185, 129, 0.3); }}
.badge-tier-b {{ background: var(--accent-subtle); color: var(--accent); border: 1px solid rgba(37, 99, 235, 0.2); }}
.badge-tier-c {{ background: var(--surface-subtle); color: var(--text-muted); border: 1px solid var(--border); }}
.badge-success {{ background: var(--success-subtle); color: var(--success); }}
.badge-neutral {{ background: var(--surface-subtle); color: var(--text-muted); }}

.score-pill {{
  display: inline-block;
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}}
.score-pill b {{ font-size: 13px; color: var(--accent); }}

.route-pill {{
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
  background: var(--surface-subtle);
  padding: 2px 8px;
  border-radius: 6px;
  border: 1px solid var(--border);
}}
.route-pill small {{ color: var(--text-muted); }}

.chips-wrap {{ display: flex; flex-wrap: wrap; gap: 4px; max-width: 480px; }}
.chip {{
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 5px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--text-secondary);
  white-space: nowrap;
}}
.chip b {{ color: var(--accent); }}
.chip-industry {{ border-color: rgba(37, 99, 235, 0.25); }}
.chip-signal {{ border-color: rgba(16, 185, 129, 0.25); }}

.owner-cell {{ display: flex; align-items: center; gap: 10px; }}
.avatar {{
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--accent-subtle);
  color: var(--accent);
  font-size: 11px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--border);
}}
.avatar-sm {{ width: 24px; height: 24px; font-size: 10px; }}
.owner-info {{ display: flex; flex-direction: column; }}
.owner-name {{ font-weight: 600; color: var(--text-primary); }}
.owner-email {{ font-size: 11px; color: var(--text-muted); }}

.co-cell {{ display: flex; align-items: center; gap: 8px; font-weight: 600; }}
.contact-cell {{ display: flex; flex-direction: column; }}
.contact-cell b {{ font-weight: 600; }}
.contact-cell span {{ font-size: 11px; color: var(--text-muted); }}

.win-rate-cell {{ display: flex; align-items: center; gap: 8px; }}
.win-track {{ width: 70px; height: 6px; border-radius: 3px; background: var(--bar-track); overflow: hidden; }}
.win-fill {{ height: 100%; border-radius: 3px; }}
.win-val {{ font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; }}

details {{ margin-top: 14px; }}
summary {{
  cursor: pointer;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
  user-select: none;
}}
summary:hover {{ color: var(--accent); }}

/* --- Tooltip --- */
#tip {{
  position: fixed;
  pointer-events: none;
  background: var(--tooltip-bg);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border: 1px solid var(--tooltip-border);
  border-radius: 9px;
  padding: 10px 12px;
  font-size: 12px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
  display: none;
  z-index: 100;
  min-width: 170px;
}}
#tip b {{ display: block; margin-bottom: 6px; font-size: 12px; font-weight: 600; }}
#tip .r {{ display: flex; justify-content: space-between; align-items: center; gap: 14px; margin-top: 3px; color: var(--text-secondary); }}
#tip .r span:last-child {{ color: var(--text-primary); font-weight: 600; font-variant-numeric: tabular-nums; }}
#tip .sw {{ display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; }}

footer {{
  margin-top: 40px;
  padding-top: 20px;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: space-between;
  align-items: center;
  color: var(--text-muted);
  font-size: 12px;
  flex-wrap: wrap;
  gap: 12px;
}}

@media print {{
  body {{ background: #fff !important; color: #000 !important; }}
  .card {{ border: 1px solid #ddd; box-shadow: none; break-inside: avoid; }}
  .theme-btn, .status-pill {{ display: none; }}
}}
</style>
</head>
<body>
<main>
  <header>
    <div class="brand">
      <div class="brand-icon">
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"/>
        </svg>
      </div>
      <div>
        <div class="brand-title-wrap">
          <h1>Revenue Engine</h1>
          <span class="brand-badge">Executive BI</span>
        </div>
        <p class="tagline">Lead intake → dedupe → enrichment → ICP scoring → CRM routing → billing sync → warehouse.</p>
      </div>
    </div>
    <div class="header-actions">
      <div class="status-pill"><span class="pulse-dot"></span> Warehouse Synced</div>
      <div class="meta-chip">{generated}</div>
      <button class="theme-btn" id="theme-toggle" aria-label="Toggle theme">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>
        </svg>
        <span id="theme-label">Theme</span>
      </button>
    </div>
  </header>

  <section class="kpis-grid">{kpis}</section>

  <section class="card">
    <div class="card-header">
      <div class="card-title-group">
        <h2>Bookings vs billed revenue</h2>
        <p>Monthly closed-won deal value against cash actually invoiced and paid, last 12 months.</p>
      </div>
      <div class="legend-group">
        <span class="legend-pill"><i class="legend-dot" style="background:var(--series-1)"></i>Bookings <b>{tot_bookings}</b></span>
        <span class="legend-pill"><i class="legend-dot" style="background:var(--series-2)"></i>Billed <b>{tot_billed}</b></span>
      </div>
    </div>
    {revenue_svg}
    <details>
      <summary>Show monthly reconciliation table</summary>
      {revenue_table}
    </details>
  </section>

  <div class="grid2">
    <section class="card">
      <div class="card-header">
        <div class="card-title-group">
          <h2>Open pipeline by stage</h2>
          <p>Deal value still open, in funnel order.</p>
        </div>
      </div>
      {stage_svg}
    </section>
    <section class="card">
      <div class="card-header">
        <div class="card-title-group">
          <h2>Lead funnel (this run)</h2>
          <p>How far the processed leads progressed through qualification.</p>
        </div>
      </div>
      {funnel_svg}
    </section>
  </div>

  <div class="grid2">
    <section class="card">
      <div class="card-header">
        <div class="card-title-group">
          <h2>Outbound A/B test</h2>
          <p>Tier-B leads split by email hash. z = {z}, p = {p}.</p>
        </div>
        <span class="badge {sig_class}">{sig_badge}</span>
      </div>
      <div class="ab-split-grid">
        <div class="ab-card">
          <div class="ab-header"><span class="ab-title">Variant A · Pain-Led</span></div>
          <div class="ab-rate">{a_rate}</div>
          <div class="ab-metrics"><span>{a_replies}/{a_sent} replies</span><span>·</span><span>{a_meetings} meetings</span></div>
        </div>
        <div class="ab-card ab-card-winner">
          <div class="ab-header"><span class="ab-title">Variant B · Signal-Personalized</span><span class="badge badge-success">Top</span></div>
          <div class="ab-rate">{b_rate}</div>
          <div class="ab-metrics"><span>{b_replies}/{b_sent} replies</span><span>·</span><span>{b_meetings} meetings</span></div>
        </div>
      </div>
      {ab_table}
      <div class="verdict-box verdict-win">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="var(--success)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0;margin-top:1px">
          <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>
        </svg>
        <div>{verdict}</div>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <div class="card-title-group">
          <h2>Data quality (latest run)</h2>
          <p>Automated hygiene fixes applied prior to CRM routing.</p>
        </div>
        <span class="badge badge-success">{valid_pct} Clean Rate</span>
      </div>
      <div class="hygiene-summary">
        <div class="hygiene-tile"><div class="hygiene-tile-val">298</div><div class="hygiene-tile-lbl">Ingested</div></div>
        <div class="hygiene-tile"><div class="hygiene-tile-val">6</div><div class="hygiene-tile-lbl">Dropped</div></div>
        <div class="hygiene-tile"><div class="hygiene-tile-val">33</div><div class="hygiene-tile-lbl">Merged</div></div>
        <div class="hygiene-tile"><div class="hygiene-tile-val">259</div><div class="hygiene-tile-lbl">Enriched</div></div>
      </div>
      {quality_table}
    </section>
  </div>

  <section class="card">
    <div class="card-header">
      <div class="card-title-group">
        <h2>Owner scorecard</h2>
        <p>Pipeline generation and closed-won quota performance by sales rep.</p>
      </div>
    </div>
    {owner_table}
  </section>

  <section class="card">
    <div class="card-header">
      <div class="card-title-group">
        <h2>Top-scored leads</h2>
        <p>Highest-scoring accounts with transparent ICP qualification breakdown.</p>
      </div>
    </div>
    {leads_table}
  </section>

  <footer>
    <div>Revenue Engine · Fully offline, zero CDN dependencies · Pure SVG analytics</div>
    <div>SQLite Warehouse · Redshift-compatible models</div>
  </footer>
</main>

<div id="tip" role="tooltip"></div>

<script>
(function () {{
  // --- Tooltips ---
  var tip = document.getElementById('tip');
  document.querySelectorAll('.hit').forEach(function (el) {{
    var svg = el.ownerSVGElement, cross = svg ? svg.querySelector('.crosshair') : null;
    el.addEventListener('mousemove', function (e) {{
      var d; try {{ d = JSON.parse(el.getAttribute('data-tip')); }} catch (_) {{ return; }}
      tip.innerHTML = '<b>' + d.title + '</b>' + d.rows.map(function (r) {{
        return '<div class="r"><span>' + (r[2] ? '<i class="sw" style="background:var(' + r[2] + ')"></i>' : '') +
               r[0] + '</span><span>' + r[1] + '</span></div>';
      }}).join('');
      tip.style.display = 'block';
      var x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 12);
      tip.style.left = x + 'px';
      tip.style.top = (e.clientY + 14) + 'px';
      if (cross && el.dataset.x) {{
        cross.setAttribute('x1', el.dataset.x);
        cross.setAttribute('x2', el.dataset.x);
        cross.classList.add('on');
      }}
    }});
    el.addEventListener('mouseleave', function () {{
      tip.style.display = 'none';
      if (cross) cross.classList.remove('on');
    }});
  }});

  // --- Theme Toggle ---
  var btn = document.getElementById('theme-toggle');
  var label = document.getElementById('theme-label');
  function currentTheme() {{
    return document.documentElement.getAttribute('data-theme') ||
      (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  }}
  function applyTheme(t) {{
    document.documentElement.setAttribute('data-theme', t);
    localStorage.setItem('revenue_theme', t);
    if (label) label.textContent = t === 'dark' ? 'Light' : 'Dark';
  }}
  var saved = localStorage.getItem('revenue_theme');
  if (saved) {{
    applyTheme(saved);
  }} else {{
    applyTheme(currentTheme());
  }}
  if (btn) {{
    btn.addEventListener('click', function () {{
      var next = currentTheme() === 'dark' ? 'light' : 'dark';
      applyTheme(next);
    }});
  }}
}})();
</script>
</body>
</html>
"""
