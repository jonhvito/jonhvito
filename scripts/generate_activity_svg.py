"""Gera SVGs animados (claro e escuro) com o ritmo de contribuicoes dos ultimos 12 meses."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

GRAPHQL_ENDPOINT = "https://api.github.com/graphql"
CONTRIBUTIONS_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            weekday
          }
        }
      }
    }
  }
}
"""

DEFAULT_WINDOW_WEEKS = 26

MONTHS_PT = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]
WEEKDAYS_ORDER = [1, 2, 3, 4, 5, 6, 0]  # Seg..Dom a partir do indice 0=Dom do GitHub
WEEKDAYS_SHORT_PT = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
WEEKDAYS_FULL_PT = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]

PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0D1117",
        "card_bg": "#161B22",
        "border": "#30363D",
        "grid": "#30363D",
        "track": "#21262D",
        "text_primary": "#E6EDF3",
        "text_muted": "#8B949E",
        "cyan": "#58C4DC",
        "pulse": "#A5F3FC",
        "emerald": "#34D399",
        "area_opacity": "0.20",
        "bar_opacity": "0.25",
        "bar_crest": "0.72",
        "peak_bar_opacity": "0.46",
        "peak_bar_crest": "0.92",
        "day_opacity": "0.38",
        "day_crest": "0.74",
        "top_day_opacity": "0.90",
    },
    "light": {
        "bg": "#F8FAFC",
        "card_bg": "#FFFFFF",
        "border": "#D0D7DE",
        "grid": "#D0D7DE",
        "track": "#EAEEF2",
        "text_primary": "#1F2328",
        "text_muted": "#57606A",
        "cyan": "#0E7490",
        "pulse": "#22D3EE",
        "emerald": "#059669",
        "area_opacity": "0.14",
        "bar_opacity": "0.20",
        "bar_crest": "0.58",
        "peak_bar_opacity": "0.40",
        "peak_bar_crest": "0.80",
        "day_opacity": "0.32",
        "day_crest": "0.62",
        "top_day_opacity": "0.88",
    },
}


def fmt_int(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def fmt_dec(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


def fmt_month_year_short(date_str: str) -> str:
    parsed = dt.date.fromisoformat(date_str)
    return f"{MONTHS_PT[parsed.month - 1].lower()}/{parsed.year % 100:02d}"


def nice_max(val: float) -> int:
    if val <= 10:
        return 10
    if val <= 20:
        return 20
    if val <= 40:
        return 40
    if val <= 200:
        return int(math.ceil(val / 20.0) * 20)
    if val <= 500:
        return int(math.ceil(val / 50.0) * 50)
    return int(math.ceil(val / 100.0) * 100)


def compute_sma(values: list[int], window: int = 4) -> list[float]:
    result: list[float] = []
    for i in range(len(values)):
        start = max(0, i - window + 1)
        chunk = values[start : i + 1]
        result.append(sum(chunk) / len(chunk))
    return result


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _cubic_point(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    u = 1.0 - t
    x = u**3 * p0[0] + 3 * u**2 * t * p1[0] + 3 * u * t**2 * p2[0] + t**3 * p3[0]
    y = u**3 * p0[1] + 3 * u**2 * t * p1[1] + 3 * u * t**2 * p2[1] + t**3 * p3[1]
    return x, y


def monotone_cubic_path(
    points: list[tuple[float, float]],
    y_min: float,
    y_max: float,
    samples_per_segment: int = 20,
) -> tuple[str, float]:
    """Constroi path SVG suave (Fritsch-Carlson) sem overshoot fora de [y_min, y_max]."""
    n = len(points)
    if n == 0:
        return "", 0.0
    if n == 1:
        x0, y0 = points[0]
        return f"M {x0:.2f} {clamp(y0, y_min, y_max):.2f}", 0.0
    if n == 2:
        (x0, y0), (x1, y1) = points
        y0 = clamp(y0, y_min, y_max)
        y1 = clamp(y1, y_min, y_max)
        length = math.hypot(x1 - x0, y1 - y0)
        return f"M {x0:.2f} {y0:.2f} L {x1:.2f} {y1:.2f}", length

    xs = [p[0] for p in points]
    ys = [clamp(p[1], y_min, y_max) for p in points]

    hs = [xs[i + 1] - xs[i] for i in range(n - 1)]
    ds = [(ys[i + 1] - ys[i]) / hs[i] for i in range(n - 1)]

    ms = [0.0] * n
    ms[0] = ds[0]
    ms[-1] = ds[-1]
    for i in range(1, n - 1):
        if ds[i - 1] * ds[i] <= 0.0:
            ms[i] = 0.0
        else:
            ms[i] = 0.5 * (ds[i - 1] + ds[i])

    for i in range(n - 1):
        if ds[i] == 0.0:
            ms[i] = 0.0
            ms[i + 1] = 0.0
        else:
            alpha = ms[i] / ds[i]
            beta = ms[i + 1] / ds[i]
            sq = alpha * alpha + beta * beta
            if sq > 9.0:
                tau = 3.0 / math.sqrt(sq)
                ms[i] = tau * alpha * ds[i]
                ms[i + 1] = tau * beta * ds[i]

    cmds = [f"M {xs[0]:.2f} {ys[0]:.2f}"]
    total_len = 0.0
    for i in range(n - 1):
        p0 = (xs[i], ys[i])
        p3 = (xs[i + 1], ys[i + 1])
        cp1 = (xs[i] + hs[i] / 3.0, clamp(ys[i] + ms[i] * hs[i] / 3.0, y_min, y_max))
        cp2 = (xs[i + 1] - hs[i] / 3.0, clamp(ys[i + 1] - ms[i + 1] * hs[i] / 3.0, y_min, y_max))
        cmds.append(
            f"C {cp1[0]:.2f} {cp1[1]:.2f} {cp2[0]:.2f} {cp2[1]:.2f} {p3[0]:.2f} {p3[1]:.2f}"
        )
        prev = p0
        for step in range(1, samples_per_segment + 1):
            curr = _cubic_point(p0, cp1, cp2, p3, step / samples_per_segment)
            total_len += math.hypot(curr[0] - prev[0], curr[1] - prev[1])
            prev = curr

    return " ".join(cmds), total_len


def fetch_contributions_graphql(username: str, token: str) -> dict[str, Any]:
    payload = json.dumps({"query": CONTRIBUTIONS_QUERY, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_ENDPOINT,
        data=payload,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "jonhvito-profile-activity-svg",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("errors"):
        raise RuntimeError(f"Erro GraphQL do GitHub: {data['errors']}")
    return data


def parse_calendar(
    payload: dict[str, Any],
    window_weeks: int = DEFAULT_WINDOW_WEEKS,
) -> dict[str, Any]:
    cal = payload["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    weeks_raw = cal["weeks"]
    if not weeks_raw:
        raise ValueError("Calendario de contribuicoes vazio.")

    weeks_nonempty: list[list[dict[str, Any]]] = []
    all_weekly: list[tuple[str, int]] = []
    active_days_12m = 0

    for week in weeks_raw:
        days = week.get("contributionDays") or []
        if not days:
            continue
        week_sum = 0
        for day in days:
            count = int(day["contributionCount"])
            week_sum += count
            if count > 0:
                active_days_12m += 1
        weeks_nonempty.append(days)
        all_weekly.append((days[0]["date"], week_sum))

    if not weeks_nonempty:
        raise ValueError("Calendario de contribuicoes vazio.")

    all_counts = [c for _, c in all_weekly]
    total_12m = int(cal.get("totalContributions", sum(all_counts)))
    sma4_all = compute_sma(all_counts, window=4)

    weeks_window = weeks_nonempty[-window_weeks:] if window_weeks > 0 else weeks_nonempty
    win_len = len(weeks_window)
    weekly = all_weekly[-win_len:]
    counts = all_counts[-win_len:]
    sma4 = sma4_all[-win_len:]

    window_total = sum(counts)
    weekly_avg = window_total / win_len if win_len else 0.0

    peak_idx = 0
    peak_date, peak_count = weekly[0]
    for idx, (d_str, cnt) in enumerate(weekly):
        if cnt > peak_count:
            peak_idx = idx
            peak_date = d_str
            peak_count = cnt

    by_weekday_gh = [0] * 7
    window_active_days = 0
    for days in weeks_window:
        for day in days:
            count = int(day["contributionCount"])
            if count > 0:
                window_active_days += 1
            wd = int(day["weekday"])
            if 0 <= wd <= 6:
                by_weekday_gh[wd] += count

    weekday_totals = [by_weekday_gh[gh_idx] for gh_idx in WEEKDAYS_ORDER]
    weekday_sum = sum(weekday_totals)
    top_day_idx = max(range(7), key=lambda k: weekday_totals[k])
    top_day_pct = round((weekday_totals[top_day_idx] / weekday_sum) * 100) if weekday_sum > 0 else 0

    return {
        "total": total_12m,
        "active_days": active_days_12m,
        "window_weeks": win_len,
        "window_total": window_total,
        "window_active_days": window_active_days,
        "weekly": weekly,
        "counts": counts,
        "sma4": sma4,
        "weekly_avg": weekly_avg,
        "sma_last": sma4[-1] if sma4 else 0.0,
        "peak_idx": peak_idx,
        "peak_date": peak_date,
        "peak_count": peak_count,
        "weekday_totals": weekday_totals,
        "weekday_sum": weekday_sum,
        "top_day_idx": top_day_idx,
        "top_day_pct": top_day_pct,
    }


def render_svg(stats: dict[str, Any], theme: str) -> str:
    pal = PALETTES[theme]
    grad_id = f"act-area-{theme}"
    title_id = f"act-title-{theme}"
    desc_id = f"act-desc-{theme}"

    weekly: list[tuple[str, int]] = stats["weekly"]
    counts: list[int] = stats["counts"]
    sma4: list[float] = stats["sma4"]
    n_weeks = len(weekly)

    total = stats["total"]
    active_days = stats["active_days"]
    weekly_avg = stats["weekly_avg"]
    sma_last = stats["sma_last"]
    peak_idx = stats["peak_idx"]
    peak_date = stats["peak_date"]
    peak_count = stats["peak_count"]
    weekday_totals: list[int] = stats["weekday_totals"]
    weekday_sum: int = stats["weekday_sum"]
    top_day_idx: int = stats["top_day_idx"]
    top_day_pct: int = stats["top_day_pct"]

    total_fmt = fmt_int(total)
    window_total_fmt = fmt_int(stats["window_total"])
    avg_fmt = fmt_dec(weekly_avg)
    sma_last_fmt = fmt_dec(sma_last)
    peak_fmt = fmt_int(peak_count)
    peak_sub = fmt_month_year_short(peak_date) if peak_count > 0 else "sem registro"

    plot_x0 = 60.0
    plot_x1 = 632.0
    plot_y0 = 132.0
    plot_y1 = 240.0
    plot_w = plot_x1 - plot_x0
    plot_h = plot_y1 - plot_y0

    y_max = nice_max(max(counts) if counts else 0)
    y_mid = y_max // 2

    step_x = plot_w / max(1, n_weeks)
    bar_w = max(3.0, min(13.0, step_x * 0.56))
    bar_rx = "3" if bar_w >= 9.0 else "2"

    def y_of(val: float) -> float:
        return plot_y1 - (clamp(val, 0.0, float(y_max)) / y_max) * plot_h

    centers_x = [plot_x0 + (i + 0.5) * step_x for i in range(n_weeks)]
    sma_points = [(centers_x[i], y_of(sma4[i])) for i in range(n_weeks)]
    line_d, path_len = monotone_cubic_path(sma_points, plot_y0, plot_y1)
    safe_path_len = max(1.0, path_len)
    area_d = (
        f"{line_d} L {centers_x[-1]:.2f} {plot_y1:.2f} L {centers_x[0]:.2f} {plot_y1:.2f} Z"
        if n_weeks > 0
        else ""
    )

    core_seg = max(34.0, min(64.0, safe_path_len * 0.11))
    glow_seg = core_seg * 1.45
    trail_gap = safe_path_len + 160.0

    grid_lines: list[str] = []
    for tick_val in (0, y_mid, y_max):
        ty = y_of(tick_val)
        opacity = "0.85" if tick_val == 0 else "0.45"
        grid_lines.append(
            f'<line x1="{plot_x0:.1f}" y1="{ty:.1f}" x2="{plot_x1:.1f}" y2="{ty:.1f}" '
            f'stroke="{pal["grid"]}" stroke-width="1" opacity="{opacity}" />'
        )
        grid_lines.append(
            f'<text x="53" y="{ty + 3.5:.1f}" text-anchor="end" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="11" fill="{pal["text_muted"]}">{fmt_int(tick_val)}</text>'
        )

    mean_markup = ""
    if weekly_avg > 0:
        y_avg = y_of(weekly_avg)
        mean_lbl_y = clamp(y_avg - 5.0, plot_y0 + 10.0, plot_y1 - 4.0)
        mean_markup = (
            f'<line x1="{plot_x0:.1f}" y1="{y_avg:.2f}" x2="{plot_x1:.1f}" y2="{y_avg:.2f}" '
            f'stroke="{pal["text_muted"]}" stroke-width="1" stroke-dasharray="3 4" opacity="0.7" />'
            f'<text x="{plot_x0 + 6.0:.1f}" y="{mean_lbl_y:.2f}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="11" fill="{pal["text_muted"]}" stroke="{pal["card_bg"]}" '
            f'stroke-width="3" paint-order="stroke">média {avg_fmt}</text>'
        )

    bar_nodes: list[str] = []
    for i, cnt in enumerate(counts):
        if cnt <= 0:
            continue
        bh = max(2.0, (cnt / y_max) * plot_h)
        bx = centers_x[i] - bar_w / 2.0
        offset_s = (i / max(1, n_weeks - 1)) * 4.592
        is_peak = i == peak_idx and peak_count > 0
        bar_cls = "wbar-peak" if is_peak else "wbar"
        bar_nodes.append(
            f'<g transform="translate({bx:.2f}, {plot_y1:.2f})">'
            f'<rect x="0" y="{-bh:.2f}" width="{bar_w:.2f}" height="{bh:.2f}" rx="{bar_rx}" '
            f'fill="{pal["cyan"]}" class="{bar_cls}" '
            f'style="animation-delay:{offset_s:.3f}s" />'
            f"</g>"
        )

    month_labels: list[str] = []
    prev_month: int | None = None
    last_label_x = -999.0
    for i, (d_str, _) in enumerate(weekly):
        month = int(d_str[5:7])
        cx = centers_x[i]
        if month != prev_month:
            prev_month = month
            if cx >= plot_x0 + 8.0 and cx <= plot_x1 - 12.0 and (cx - last_label_x) >= 38.0:
                month_labels.append(
                    f'<text x="{cx:.1f}" y="257" text-anchor="middle" '
                    f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
                    f'font-size="11" fill="{pal["text_muted"]}">{MONTHS_PT[month - 1]}</text>'
                )
                last_label_x = cx

    peak_markup = ""
    if peak_count > 0:
        cx_peak = centers_x[peak_idx]
        peak_h = max(2.0, (peak_count / y_max) * plot_h)
        y_peak = max(plot_y0 + 3.0, plot_y1 - peak_h)
        if cx_peak > plot_x1 - 76.0:
            lbl_x = cx_peak - 8.0
            anchor = "end"
        else:
            lbl_x = cx_peak + 8.0
            anchor = "start"
        lbl_y = clamp(y_peak + 4.0, plot_y0 + 10.0, plot_y1 - 8.0)
        peak_markup = (
            f'<g transform="translate({cx_peak:.2f}, {y_peak:.2f})">'
            f'<circle cx="0" cy="0" r="6.5" fill="{pal["cyan"]}" class="peak-halo" />'
            f'<circle cx="0" cy="0" r="3.2" fill="{pal["cyan"]}" stroke="{pal["card_bg"]}" stroke-width="1.5" />'
            f"</g>"
            f'<text x="{lbl_x:.1f}" y="{lbl_y:.1f}" text-anchor="{anchor}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="11" fill="{pal["text_muted"]}">pico {peak_fmt}</text>'
        )

    tracer_markup = ""
    if n_weeks >= 2 and path_len > 0.0:
        tracer_markup = (
            f'<g class="tracer" opacity="0">'
            f'<circle cx="0" cy="0" r="8.5" fill="{pal["cyan"]}" opacity="0.30" />'
            f'<circle cx="0" cy="0" r="3.6" fill="{pal["pulse"]}" stroke="{pal["cyan"]}" stroke-width="1.2" />'
            f'<animateMotion path="{line_d}" dur="5.6s" begin="0s" repeatCount="indefinite" '
            f'calcMode="linear" keyPoints="0;1;1" keyTimes="0;0.82;1" />'
            f'<animate attributeName="opacity" values="0;1;1;0;0" '
            f'keyTimes="0;0.06;0.80;0.90;1" dur="5.6s" begin="0s" repeatCount="indefinite" />'
            f"</g>"
        )

    cx_last, y_sma_last = sma_points[-1]
    endpoint_markup = (
        f'<g transform="translate({cx_last:.2f}, {y_sma_last:.2f})">'
        f'<circle cx="0" cy="0" r="8" fill="{pal["cyan"]}" class="node-halo" />'
        f'<circle cx="0" cy="0" r="4" fill="{pal["card_bg"]}" stroke="{pal["cyan"]}" stroke-width="2.2" />'
        f"</g>"
    )

    max_wd = max(weekday_totals) if weekday_totals else 0
    day_rows: list[str] = []
    for k, wd_val in enumerate(weekday_totals):
        row_y = 98 + k * 21
        is_top = weekday_sum > 0 and k == top_day_idx
        fill_col = pal["emerald"] if is_top else pal["cyan"]
        day_cls = "dbar-top" if is_top else "dbar"
        lbl_col = pal["text_primary"] if is_top else pal["text_muted"]
        delay_s = k * 0.28
        fill_markup = ""
        if wd_val > 0 and max_wd > 0:
            fw = max(4.0, (wd_val / max_wd) * 114.0)
            fill_markup = (
                f'<g transform="translate(712, {row_y})">'
                f'<rect x="0" y="0" width="{fw:.2f}" height="10" rx="5" '
                f'fill="{fill_col}" class="{day_cls}" '
                f'style="animation-delay:{delay_s:.2f}s" />'
                f"</g>"
            )
        day_rows.append(
            f'<text x="680" y="{row_y + 8.5:.1f}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="11.5" fill="{lbl_col}">{WEEKDAYS_SHORT_PT[k]}</text>'
            f'<rect x="712" y="{row_y}" width="114" height="10" rx="5" fill="{pal["track"]}" />'
            f"{fill_markup}"
            f'<text x="862" y="{row_y + 8.5:.1f}" text-anchor="end" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="11.5" fill="{lbl_col}">{fmt_int(wd_val)}</text>'
        )

    wd_footer = (
        f"Mais ativo: {WEEKDAYS_FULL_PT[top_day_idx]} ({top_day_pct}%)"
        if weekday_sum > 0
        else "Sem atividade no período"
    )
    desc_text = escape(
        f"Nos últimos 6 meses: {window_total_fmt} contribuições ({total_fmt} em 12 meses), "
        f"média semanal de {avg_fmt}, pico semanal de {peak_fmt}. {wd_footer}."
    )

    kpis = [
        (24, "CONTRIBUIÇÕES (6M)", window_total_fmt, f" · {total_fmt} em 12m"),
        (236, "MÉDIA SEMANAL (6M)", avg_fmt, f"/sem · {stats['window_active_days']} dias"),
        (448, "SEMANA DE PICO (6M)", peak_fmt, f" · {peak_sub}"),
    ]
    kpi_nodes: list[str] = []
    for kx, label, val_str, sub_str in kpis:
        kpi_nodes.append(
            f'<g transform="translate({kx}, 54)">'
            f'<rect x="0.5" y="0.5" width="199" height="45" rx="10" fill="{pal["card_bg"]}" stroke="{pal["border"]}" />'
            f'<text x="12" y="16.5" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="10.5" letter-spacing="0.4" fill="{pal["text_muted"]}">{escape(label)}</text>'
            f'<text x="12" y="36.5" font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif" '
            f'font-size="18" font-weight="700" fill="{pal["text_primary"]}">{escape(val_str)}'
            f'<tspan font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" '
            f'font-size="11" font-weight="400" fill="{pal["text_muted"]}">{escape(sub_str)}</tspan></text>'
            f"</g>"
        )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="288" viewBox="0 0 900 288" role="img" aria-labelledby="{title_id} {desc_id}">
  <title id="{title_id}">Ritmo de contribuições · últimos 6 meses</title>
  <desc id="{desc_id}">{desc_text}</desc>
  <defs>
    <linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="{pal["cyan"]}" stop-opacity="{pal["area_opacity"]}" />
      <stop offset="100%" stop-color="{pal["cyan"]}" stop-opacity="0" />
    </linearGradient>
    <style>
      .wbar {{
        transform-origin: 0 0;
        opacity: {pal["bar_opacity"]};
        animation: barWave 5.6s ease-in-out infinite;
      }}
      .wbar-peak {{
        transform-origin: 0 0;
        opacity: {pal["peak_bar_opacity"]};
        animation: barPeakWave 5.6s ease-in-out infinite;
      }}
      .dbar {{
        transform-origin: 0 0;
        opacity: {pal["day_opacity"]};
        animation: dayWave 4.8s ease-in-out infinite;
      }}
      .dbar-top {{
        transform-origin: 0 0;
        opacity: {pal["top_day_opacity"]};
        animation: dayTopWave 4.8s ease-in-out infinite;
      }}
      .trend-glow {{
        stroke-dasharray: {glow_seg:.1f} {trail_gap:.1f};
        stroke-dashoffset: {glow_seg:.1f};
        opacity: 0;
        animation: travelGlow 5.6s linear infinite;
      }}
      .trend-pulse {{
        stroke-dasharray: {core_seg:.1f} {trail_gap:.1f};
        stroke-dashoffset: {core_seg:.1f};
        opacity: 0;
        animation: travelPulse 5.6s linear infinite;
      }}
      .live-halo {{
        transform-origin: 0 0;
        animation: pulseHalo 2.4s ease-out infinite;
      }}
      .node-halo {{
        transform-origin: 0 0;
        animation: pulseHalo 2.4s ease-out 1.2s infinite;
      }}
      .peak-halo {{
        transform-origin: 0 0;
        animation: pulsePeak 3.4s ease-out infinite;
      }}
      @keyframes barWave {{
        0%, 22%, 100% {{ opacity: {pal["bar_opacity"]}; transform: scaleY(1); }}
        5% {{ opacity: {pal["bar_crest"]}; transform: scaleY(1.06); }}
      }}
      @keyframes barPeakWave {{
        0%, 22%, 100% {{ opacity: {pal["peak_bar_opacity"]}; transform: scaleY(1); }}
        5% {{ opacity: {pal["peak_bar_crest"]}; transform: scaleY(1.05); }}
      }}
      @keyframes dayWave {{
        0%, 34%, 100% {{ opacity: {pal["day_opacity"]}; }}
        14% {{ opacity: {pal["day_crest"]}; }}
      }}
      @keyframes dayTopWave {{
        0%, 34%, 100% {{ opacity: {pal["top_day_opacity"]}; transform: scaleX(1); }}
        14% {{ opacity: 1; transform: scaleX(1.02); }}
      }}
      @keyframes travelGlow {{
        0% {{ stroke-dashoffset: {glow_seg:.1f}; opacity: 0; }}
        8% {{ opacity: 0.34; }}
        78% {{ opacity: 0.34; }}
        82% {{ stroke-dashoffset: {glow_seg - safe_path_len:.1f}; opacity: 0.20; }}
        90%, 100% {{ stroke-dashoffset: {-safe_path_len:.1f}; opacity: 0; }}
      }}
      @keyframes travelPulse {{
        0% {{ stroke-dashoffset: {core_seg:.1f}; opacity: 0; }}
        8% {{ opacity: 0.95; }}
        78% {{ opacity: 0.95; }}
        82% {{ stroke-dashoffset: {core_seg - safe_path_len:.1f}; opacity: 0.55; }}
        90%, 100% {{ stroke-dashoffset: {-safe_path_len:.1f}; opacity: 0; }}
      }}
      @keyframes pulseHalo {{
        0% {{ transform: scale(0.8); opacity: 0.65; }}
        75%, 100% {{ transform: scale(2.15); opacity: 0; }}
      }}
      @keyframes pulsePeak {{
        0% {{ transform: scale(0.85); opacity: 0.45; }}
        75%, 100% {{ transform: scale(1.9); opacity: 0; }}
      }}
    </style>
  </defs>

  <rect x="1" y="1" width="898" height="286" rx="16" fill="{pal["bg"]}" stroke="{pal["border"]}" />

  <!-- Header -->
  <g transform="translate(30, 32)">
    <circle cx="0" cy="0" r="6.5" fill="{pal["cyan"]}" class="live-halo" />
    <circle cx="0" cy="0" r="3.5" fill="{pal["cyan"]}" />
  </g>
  <text x="44" y="36.5" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="16" font-weight="600" fill="{pal["text_primary"]}">Ritmo de contribuições · últimos 6 meses</text>

  <rect x="636" y="27.5" width="9" height="9" rx="2" fill="{pal["cyan"]}" opacity="{pal["peak_bar_opacity"]}" />
  <text x="650" y="36" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11.5" fill="{pal["text_muted"]}">Semana</text>
  <line x1="708" y1="32" x2="724" y2="32" stroke="{pal["cyan"]}" stroke-width="2.4" stroke-linecap="round" />
  <text x="730" y="36" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11.5" fill="{pal["text_muted"]}">Média móvel (4 sem.)</text>

  <!-- KPI strip -->
  {"".join(kpi_nodes)}

  <!-- Main time-series card -->
  <rect x="24.5" y="112.5" width="623" height="155" rx="12" fill="{pal["card_bg"]}" stroke="{pal["border"]}" />
  {"".join(grid_lines)}
  {mean_markup}
  {"".join(bar_nodes)}
  <path d="{area_d}" fill="url(#{grad_id})" />
  <path d="{line_d}" fill="none" stroke="{pal["cyan"]}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" />
  <path d="{line_d}" fill="none" stroke="{pal["cyan"]}" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round" class="trend-glow" />
  <path d="{line_d}" fill="none" stroke="{pal["pulse"]}" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round" class="trend-pulse" />
  {peak_markup}
  {endpoint_markup}
  {tracer_markup}
  {"".join(month_labels)}

  <!-- Weekday distribution card -->
  <rect x="666.5" y="54.5" width="209" height="213" rx="12" fill="{pal["card_bg"]}" stroke="{pal["border"]}" />
  <circle cx="684" cy="74" r="4.5" fill="{pal["emerald"]}" />
  <text x="696" y="78.5" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif" font-size="13" font-weight="600" fill="{pal["text_primary"]}">Por dia da semana</text>
  {"".join(day_rows)}
  <text x="680" y="254" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11" fill="{pal["text_muted"]}">{escape(wd_footer)}</text>
</svg>
"""
    return svg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera cards SVG animados de atividade do GitHub.")
    parser.add_argument("--username", default="jonhvito", help="Login do GitHub.")
    parser.add_argument("--out-dir", required=True, help="Diretorio de saida para os SVGs.")
    parser.add_argument("--input-json", default=None, help="Arquivo JSON GraphQL opcional (modo offline/teste).")
    parser.add_argument(
        "--weeks",
        type=int,
        default=DEFAULT_WINDOW_WEEKS,
        help="Numero de semanas exibidas no grafico (0 = todas).",
    )
    args = parser.parse_args(argv)

    if args.input_json:
        payload = json.loads(Path(args.input_json).read_text(encoding="utf-8"))
    else:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            print("Erro: defina GITHUB_TOKEN ou GH_TOKEN (ou informe --input-json).", file=sys.stderr)
            return 1
        payload = fetch_contributions_graphql(args.username, token)

    stats = parse_calendar(payload, window_weeks=args.weeks)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for theme in ("dark", "light"):
        target = out_dir / f"activity-{theme}.svg"
        target.write_text(render_svg(stats, theme), encoding="utf-8")
        print(f"Gerado: {target}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
