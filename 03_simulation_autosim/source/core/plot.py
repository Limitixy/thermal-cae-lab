"""Tiny dependency-free SVG charts for the run report."""
from __future__ import annotations

import html
from pathlib import Path

COLOURS = ['#d62728', '#1f77b4', '#2ca02c', '#9467bd', '#ff7f0e',
           '#8c564b', '#17becf']


def residual_svg(series: dict[str, list[float]], w: int = 720, h: int = 360,
                 pad: int = 48) -> str:
    """Line chart of residuals (log10) as inline SVG."""
    series = {k: v for k, v in series.items() if v}
    if not series:
        return '<p class="muted">no residual history</p>'
    n = max(len(v) for v in series.values())
    logs = {k: [max(x, 1e-16) for x in v] for k, v in series.items()}
    lo = min(min(v) for v in logs.values())
    hi = max(max(v) for v in logs.values())
    lo, hi = min(lo, 1e-4), max(hi, 1.0)
    import math
    y0, y1 = math.log10(hi) + 0.2, math.log10(lo) - 0.2
    span = (y1 - y0) or 1.0
    iw, ih = w - 2 * pad, h - 2 * pad

    def px(i: int) -> float:
        return pad + (iw * i / max(n - 1, 1))

    def py(v: float) -> float:
        return pad + ih * (math.log10(v) - y0) / span

    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img">']
    for dec in range(int(y1), int(y0) - 1, -1):
        yy = pad + ih * (dec - y0) / span
        out.append(f'<line x1="{pad}" y1="{yy:.1f}" x2="{w - pad}" y2="{yy:.1f}" '
                   f'stroke="#e6e6e6"/>')
        out.append(f'<text x="{pad - 8}" y="{yy + 4:.1f}" text-anchor="end" '
                   f'font-size="11" fill="#666">1e{dec}</text>')
    for k, v in series.items():
        pts = ' '.join(f'{px(i):.1f},{py(x):.1f}' for i, x in enumerate(v))
        c = COLOURS[list(series).index(k) % len(COLOURS)]
        out.append(f'<polyline points="{pts}" fill="none" stroke="{c}" '
                   f'stroke-width="1.6"/>')
    out.append(f'<text x="{pad}" y="{h - 12}" font-size="11" fill="#666">'
               f'iteration 0 … {n}</text>')
    out.append('</svg>')
    legend = ' · '.join(
        f'<span style="color:{COLOURS[i % len(COLOURS)]}">■</span> {html.escape(k)}'
        for i, k in enumerate(series))
    return ''.join(out) + f'<p class="legend">{legend}</p>'


def report_html(path: Path, case_id: str, mesh: dict, zones: dict,
                solve: dict, residuals: dict, images: list[str]) -> Path:
    rows = ''.join(
        f'<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>'
        for k, v in (mesh or {}).items())
    zrows = ''.join(
        f'<tr><td>{html.escape(str(z.get("id")))}</td>'
        f'<td>{html.escape(str(z.get("name")))}</td>'
        f'<td>{html.escape(str(z.get("type")))}</td></tr>'
        for z in (zones or {}).get('zones', []))
    srows = ''.join(
        f'<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>'
        for k, v in (solve or {}).items() if k != 'residuals')
    imgs = ''.join(
        f'<figure><img src="{html.escape(src)}" alt="{html.escape(src)}">'
        f'<figcaption>{html.escape(Path(src).name)}</figcaption></figure>'
        for src in images)
    doc = f"""<!doctype html><html lang="zh"><meta charset="utf-8">
<title>{html.escape(case_id)} report</title>
<style>
body{{font:14px/1.6 -apple-system,Segoe UI,Microsoft YaHei,sans-serif;margin:32px;color:#222}}
h1{{font-size:22px}} h2{{font-size:16px;margin-top:28px;border-bottom:1px solid #eee}}
table{{border-collapse:collapse}} td,th{{border:1px solid #e3e3e3;padding:4px 10px}}
th{{background:#fafafa;text-align:left}} .chart{{width:100%;max-width:760px}}
.legend{{font-size:12px;color:#555}} figure{{display:inline-block;margin:8px 12px 8px 0}}
img{{max-width:520px;border:1px solid #ddd}} .muted{{color:#888}}
</style>
<h1>{html.escape(case_id)} — nTop → Fluent 报告</h1>
<h2>残差收敛</h2>{residual_svg(residuals)}
<h2>网格</h2><table>{rows}</table>
<h2>区域</h2><table><tr><th>id</th><th>name</th><th>type</th></tr>{zrows}</table>
<h2>求解</h2><table>{srows}</table>
<h2>温度场</h2>{imgs or '<p class="muted">no images</p>'}
</html>"""
    path.write_text(doc, encoding='utf-8')
    return path
