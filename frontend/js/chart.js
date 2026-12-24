/**
 * StockRegressionChart — Zero-dependency HiDPI Canvas chart for long-term equity regression.
 * Renders true logarithmic or linear Y-axis, central OLS regression line, +/-1s and +/-2s
 * channels (parallel straight lines on log scale, Hiboo style), right-edge price badges,
 * and interactive pointer crosshair tooltips.
 */

class StockRegressionChart {
  constructor(canvas, tooltipEl) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.tooltipEl = tooltipEl;
    this.data = null;
    this.show2Sigma = true;
    this.hoverIndex = null;
    this.layout = null;

    this._onPointerMove = this._handlePointerMove.bind(this);
    this._onPointerLeave = this._handlePointerLeave.bind(this);
    this._onResize = this.render.bind(this);

    this.canvas.addEventListener("pointermove", this._onPointerMove);
    this.canvas.addEventListener("pointerleave", this._onPointerLeave);

    if (typeof ResizeObserver !== "undefined") {
      this._resizeObserver = new ResizeObserver(() => this.render());
      this._resizeObserver.observe(this.canvas.parentElement);
    } else {
      window.addEventListener("resize", this._onResize);
    }

    this._darkMedia = window.matchMedia("(prefers-color-scheme: dark)");
    this._darkMedia.addEventListener("change", () => this.render());
  }

  setData(payload, { show2Sigma = true } = {}) {
    this.data = payload;
    this.show2Sigma = show2Sigma;
    this.hoverIndex = null;
    this.tooltipEl.hidden = true;
    this.render();
  }

  setShow2Sigma(visible) {
    this.show2Sigma = visible;
    this.render();
  }

  _getColors() {
    const styles = getComputedStyle(document.documentElement);
    const get = (name, fallback) => styles.getPropertyValue(name).trim() || fallback;
    const isDark =
      document.documentElement.dataset.theme === "dark" ||
      (!document.documentElement.dataset.theme && this._darkMedia.matches);

    return {
      isDark,
      bg: get("--bg-surface", isDark ? "#141a22" : "#ffffff"),
      grid: isDark ? "rgba(148, 163, 184, 0.13)" : "rgba(15, 23, 42, 0.07)",
      axisText: get("--text-muted", isDark ? "#8b9bb0" : "#6b7482"),
      priceLine: get("--price-line", isDark ? "#60a5fa" : "#1d4ed8"),
      regLine: get("--reg-line", isDark ? "#f87171" : "#dc2626"),
      band1s: get("--band-1s", isDark ? "#f59e0b" : "#b86f12"),
      band2s: get("--band-2s", isDark ? "#ef4444" : "#991b1b"),
      fill1s: isDark ? "rgba(245, 158, 11, 0.09)" : "rgba(184, 111, 18, 0.075)",
      fill2s: isDark ? "rgba(239, 68, 68, 0.06)" : "rgba(153, 27, 27, 0.045)",
      crosshair: isDark ? "rgba(237, 241, 247, 0.32)" : "rgba(21, 25, 33, 0.28)",
      accent: get("--accent", isDark ? "#2fb7ad" : "#0f5f5c"),
    };
  }

  _formatPrice(val, currency) {
    if (!Number.isFinite(val)) return "—";
    const abs = Math.abs(val);
    const digits = abs >= 1000 ? 0 : abs >= 100 ? 1 : abs >= 1 ? 2 : 3;
    const formatted = new Intl.NumberFormat("fr-FR", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    }).format(val);
    const symbolMap = { EUR: "€", USD: "$", GBP: "£", CHF: "CHF", DKK: "kr", JPY: "¥" };
    const unit = symbolMap[currency] || currency || "";
    return unit === "$" ? `$${formatted}` : unit ? `${formatted} ${unit}` : formatted;
  }

  _formatCompactPrice(val) {
    if (!Number.isFinite(val)) return "";
    if (val >= 1000) {
      return new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 0 }).format(val);
    }
    if (val >= 10) {
      return new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 }).format(val);
    }
    return new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 }).format(val);
  }

  _computeLogTicks(minVal, maxVal) {
    const safeMin = Math.max(minVal, 1e-4);
    const safeMax = Math.max(maxVal, safeMin * 1.1);
    const minExp = Math.floor(Math.log10(safeMin));
    const maxExp = Math.ceil(Math.log10(safeMax));
    const multipliers = [1, 1.5, 2, 3, 5, 7];
    const coarse = [1, 2, 5];

    let ticks = [];
    for (let exp = minExp; exp <= maxExp; exp++) {
      const base = 10 ** exp;
      for (const m of coarse) {
        const v = base * m;
        if (v >= safeMin * 0.98 && v <= safeMax * 1.02) {
          ticks.push(v);
        }
      }
    }
    if (ticks.length < 4) {
      ticks = [];
      for (let exp = minExp; exp <= maxExp; exp++) {
        const base = 10 ** exp;
        for (const m of multipliers) {
          const v = base * m;
          if (v >= safeMin * 0.98 && v <= safeMax * 1.02) {
            ticks.push(v);
          }
        }
      }
    }
    if (ticks.length < 3) {
      const steps = 5;
      const logMin = Math.log(safeMin);
      const logMax = Math.log(safeMax);
      ticks = Array.from({ length: steps }, (_, i) =>
        Math.exp(logMin + ((logMax - logMin) * i) / (steps - 1))
      );
    }
    return ticks;
  }

  _computeLinearTicks(minVal, maxVal, targetCount = 6) {
    const span = Math.max(maxVal - minVal, 1e-6);
    const rawStep = span / targetCount;
    const mag = 10 ** Math.floor(Math.log10(rawStep));
    const norm = rawStep / mag;
    const niceNorm = norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10;
    const step = niceNorm * mag;
    const start = Math.ceil(minVal / step) * step;
    const ticks = [];
    for (let v = start; v <= maxVal + step * 0.01; v += step) {
      ticks.push(v);
    }
    return ticks;
  }

  render() {
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.round(rect.width);
    const height = Math.round(rect.height);

    if (this.canvas.width !== Math.round(width * dpr) || this.canvas.height !== Math.round(height * dpr)) {
      this.canvas.width = Math.round(width * dpr);
      this.canvas.height = Math.round(height * dpr);
    }

    const ctx = this.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const colors = this._getColors();
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = colors.bg;
    ctx.fillRect(0, 0, width, height);

    if (!this.data || !this.data.series || this.data.series.length < 2) {
      return;
    }

    const series = this.data.series;
    const isLog = this.data.metrics.mode === "log";
    const currency = this.data.currency || "";

    const pad = {
      top: 18,
      right: width < 560 ? 58 : 74,
      bottom: 30,
      left: 12,
    };
    const plotW = Math.max(width - pad.left - pad.right, 60);
    const plotH = Math.max(height - pad.top - pad.bottom, 60);

    // Determine Y domain across price and visible bands
    let minVal = Infinity;
    let maxVal = -Infinity;
    for (const pt of series) {
      const candidates = this.show2Sigma
        ? [pt.price, pt.lower_2s, pt.upper_2s]
        : [pt.price, pt.lower_1s, pt.upper_1s];
      for (const v of candidates) {
        if (!Number.isFinite(v)) continue;
        if (isLog && v <= 0) continue;
        if (v < minVal) minVal = v;
        if (v > maxVal) maxVal = v;
      }
    }

    if (!Number.isFinite(minVal) || !Number.isFinite(maxVal) || minVal >= maxVal) {
      minVal = 1;
      maxVal = 100;
    }

    let yToPx;
    let yTicks;
    if (isLog) {
      const logMin = Math.log(minVal) - 0.08;
      const logMax = Math.log(maxVal) + 0.08;
      yToPx = (val) => {
        const lv = Math.log(Math.max(val, 1e-6));
        return pad.top + ((logMax - lv) / (logMax - logMin)) * plotH;
      };
      yTicks = this._computeLogTicks(Math.exp(logMin), Math.exp(logMax));
    } else {
      const span = maxVal - minVal;
      const yMin = minVal - span * 0.06;
      const yMax = maxVal + span * 0.06;
      yToPx = (val) => pad.top + ((yMax - val) / (yMax - yMin)) * plotH;
      yTicks = this._computeLinearTicks(yMin, yMax, 6);
    }

    const timestamps = series.map((pt) => Date.parse(pt.date));
    const tMin = timestamps[0];
    const tMax = timestamps[timestamps.length - 1];
    const tSpan = Math.max(tMax - tMin, 1);

    const xToPx = (ts) => pad.left + ((ts - tMin) / tSpan) * plotW;

    this.layout = { pad, plotW, plotH, xToPx, yToPx, timestamps, series, width, height, currency };

    // 1. Horizontal gridlines & right Y-axis labels
    ctx.font = '11px "JetBrains Mono", monospace';
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";

    for (const tick of yTicks) {
      const y = yToPx(tick);
      if (y < pad.top - 2 || y > pad.top + plotH + 2) continue;
      ctx.strokeStyle = colors.grid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(pad.left, Math.round(y) + 0.5);
      ctx.lineTo(pad.left + plotW, Math.round(y) + 0.5);
      ctx.stroke();

      ctx.fillStyle = colors.axisText;
      ctx.fillText(this._formatCompactPrice(tick), pad.left + plotW + 8, y);
    }

    // 2. Vertical year gridlines & X-axis labels
    const startYear = new Date(tMin).getUTCFullYear();
    const endYear = new Date(tMax).getUTCFullYear();
    const yearSpan = Math.max(endYear - startYear, 1);
    const maxLabels = Math.max(Math.floor(plotW / 76), 3);
    const yearStep = Math.max(1, Math.ceil(yearSpan / maxLabels));

    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    for (let yr = startYear; yr <= endYear + 1; yr += yearStep) {
      const ts = Date.UTC(yr, 0, 1);
      if (ts < tMin || ts > tMax) continue;
      const x = xToPx(ts);
      ctx.strokeStyle = colors.grid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(x) + 0.5, pad.top);
      ctx.lineTo(Math.round(x) + 0.5, pad.top + plotH);
      ctx.stroke();

      ctx.fillStyle = colors.axisText;
      ctx.fillText(String(yr), x, pad.top + plotH + 8);
    }

    // Clip to plot area for bands & price curve
    ctx.save();
    ctx.beginPath();
    ctx.rect(pad.left, pad.top, plotW, plotH);
    ctx.clip();

    // 3. Shaded +/-2s band
    if (this.show2Sigma) {
      this._fillBand(ctx, series, timestamps, xToPx, yToPx, "upper_2s", "lower_2s", colors.fill2s);
    }

    // 4. Shaded +/-1s band
    this._fillBand(ctx, series, timestamps, xToPx, yToPx, "upper_1s", "lower_1s", colors.fill1s);

    // 5. +/-2s boundary lines
    if (this.show2Sigma) {
      this._strokeSeries(ctx, series, timestamps, xToPx, yToPx, "upper_2s", colors.band2s, 1.2, [3, 4], 0.8);
      this._strokeSeries(ctx, series, timestamps, xToPx, yToPx, "lower_2s", colors.band2s, 1.2, [3, 4], 0.8);
    }

    // 6. +/-1s boundary lines
    this._strokeSeries(ctx, series, timestamps, xToPx, yToPx, "upper_1s", colors.band1s, 1.35, [6, 4], 0.9);
    this._strokeSeries(ctx, series, timestamps, xToPx, yToPx, "lower_1s", colors.band1s, 1.35, [6, 4], 0.9);

    // 7. Central regression line
    this._strokeSeries(ctx, series, timestamps, xToPx, yToPx, "regression", colors.regLine, 2.2, [], 1);

    // 8. Actual stock price line
    this._strokeSeries(ctx, series, timestamps, xToPx, yToPx, "price", colors.priceLine, 1.85, [], 1);

    ctx.restore();

    // 9. Right-edge terminal markers (+2s, +1s, Reg, -1s, -2s, Price)
    const last = series[series.length - 1];
    const lastX = xToPx(timestamps[timestamps.length - 1]);
    const tagDefs = [
      { key: "regression", label: "Rég", color: colors.regLine },
      { key: "upper_1s", label: "+1σ", color: colors.band1s },
      { key: "lower_1s", label: "−1σ", color: colors.band1s },
    ];
    if (this.show2Sigma) {
      tagDefs.push(
        { key: "upper_2s", label: "+2σ", color: colors.band2s },
        { key: "lower_2s", label: "−2σ", color: colors.band2s }
      );
    }

    ctx.font = '600 10px "JetBrains Mono", monospace';
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (const def of tagDefs) {
      const y = yToPx(last[def.key]);
      if (y < pad.top + 8 || y > pad.top + plotH - 8) continue;
      ctx.fillStyle = def.color;
      ctx.fillText(def.label, lastX - 6, y - 7);
    }

    // Current price dot & badge on right axis
    const lastPriceY = yToPx(last.price);
    if (lastPriceY >= pad.top && lastPriceY <= pad.top + plotH) {
      ctx.beginPath();
      ctx.arc(lastX, lastPriceY, 4, 0, Math.PI * 2);
      ctx.fillStyle = colors.accent;
      ctx.fill();
      ctx.strokeStyle = colors.bg;
      ctx.lineWidth = 1.5;
      ctx.stroke();

      const pillText = this._formatCompactPrice(last.price);
      const pillW = Math.min(pad.right - 6, Math.max(ctx.measureText(pillText).width + 12, 42));
      const pillH = 20;
      const pillX = pad.left + plotW + 4;
      const pillY = Math.max(pad.top, Math.min(pad.top + plotH - pillH, lastPriceY - pillH / 2));

      ctx.fillStyle = colors.accent;
      this._roundRect(ctx, pillX, pillY, pillW, pillH, 4);
      ctx.fill();

      ctx.fillStyle = colors.isDark ? "#07191a" : "#ffffff";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(pillText, pillX + pillW / 2, pillY + pillH / 2 + 0.5);
    }

    // 10. Interactive crosshair when hovering
    if (this.hoverIndex !== null && series[this.hoverIndex]) {
      const pt = series[this.hoverIndex];
      const hx = xToPx(timestamps[this.hoverIndex]);
      const hy = yToPx(pt.price);
      const hyReg = yToPx(pt.regression);

      ctx.save();
      ctx.strokeStyle = colors.crosshair;
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(Math.round(hx) + 0.5, pad.top);
      ctx.lineTo(Math.round(hx) + 0.5, pad.top + plotH);
      ctx.stroke();
      ctx.restore();

      // Highlight regression point
      if (hyReg >= pad.top && hyReg <= pad.top + plotH) {
        ctx.beginPath();
        ctx.arc(hx, hyReg, 3.8, 0, Math.PI * 2);
        ctx.fillStyle = colors.regLine;
        ctx.fill();
        ctx.strokeStyle = colors.bg;
        ctx.lineWidth = 1.5;
        ctx.stroke();
      }

      // Highlight price point
      if (hy >= pad.top && hy <= pad.top + plotH) {
        ctx.beginPath();
        ctx.arc(hx, hy, 4.8, 0, Math.PI * 2);
        ctx.fillStyle = colors.priceLine;
        ctx.fill();
        ctx.strokeStyle = colors.bg;
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    }
  }

  _fillBand(ctx, series, timestamps, xToPx, yToPx, upperKey, lowerKey, fillStyle) {
    ctx.beginPath();
    for (let i = 0; i < series.length; i++) {
      const x = xToPx(timestamps[i]);
      const y = yToPx(series[i][upperKey]);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    for (let i = series.length - 1; i >= 0; i--) {
      const x = xToPx(timestamps[i]);
      const y = yToPx(series[i][lowerKey]);
      ctx.lineTo(x, y);
    }
    ctx.closePath();
    ctx.fillStyle = fillStyle;
    ctx.fill();
  }

  _strokeSeries(ctx, series, timestamps, xToPx, yToPx, key, color, lineWidth, dash, alpha) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = lineWidth;
    ctx.globalAlpha = alpha;
    ctx.setLineDash(dash);
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < series.length; i++) {
      const val = series[i][key];
      if (!Number.isFinite(val)) continue;
      const x = xToPx(timestamps[i]);
      const y = yToPx(val);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
    ctx.restore();
  }

  _roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  _handlePointerMove(event) {
    if (!this.layout || !this.data) return;
    const rect = this.canvas.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const { pad, plotW, timestamps, series, currency } = this.layout;

    if (x < pad.left || x > pad.left + plotW) {
      this._handlePointerLeave();
      return;
    }

    const ratio = (x - pad.left) / plotW;
    const targetTs = timestamps[0] + ratio * (timestamps[timestamps.length - 1] - timestamps[0]);

    // Binary search nearest timestamp
    let lo = 0;
    let hi = timestamps.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (timestamps[mid] < targetTs) lo = mid + 1;
      else hi = mid;
    }
    if (lo > 0 && Math.abs(timestamps[lo - 1] - targetTs) < Math.abs(timestamps[lo] - targetTs)) {
      lo -= 1;
    }

    if (this.hoverIndex !== lo) {
      this.hoverIndex = lo;
      this.render();
    }

    const pt = series[lo];
    const dateLabel = new Date(`${pt.date}T00:00:00Z`).toLocaleDateString("fr-FR", {
      day: "2-digit",
      month: "short",
      year: "numeric",
    });

    const signDev = pt.deviation_pct >= 0 ? "+" : "";
    const signZ = pt.z_score >= 0 ? "+" : "";

    const rows = [
      ["Cours", this._formatPrice(pt.price, currency)],
      ["Droite centrale", this._formatPrice(pt.regression, currency)],
      [
        "Écart",
        `${signDev}${pt.deviation_pct.toFixed(1).replace(".", ",")} % (${signZ}${pt.z_score.toFixed(2).replace(".", ",")} σ)`,
      ],
      [
        "Canal ±1σ",
        `${this._formatCompactPrice(pt.lower_1s)} – ${this._formatCompactPrice(pt.upper_1s)}`,
      ],
    ];
    if (this.show2Sigma) {
      rows.push([
        "Canal ±2σ",
        `${this._formatCompactPrice(pt.lower_2s)} – ${this._formatCompactPrice(pt.upper_2s)}`,
      ]);
    }

    const fragment = document.createDocumentFragment();
    const header = document.createElement("div");
    header.className = "tooltip-date";
    header.textContent = dateLabel;
    fragment.appendChild(header);

    for (const [label, value] of rows) {
      const rowEl = document.createElement("div");
      rowEl.className = "tooltip-row";
      const span = document.createElement("span");
      span.textContent = label;
      const strong = document.createElement("strong");
      strong.textContent = value;
      rowEl.append(span, strong);
      fragment.appendChild(rowEl);
    }

    this.tooltipEl.replaceChildren(fragment);
    this.tooltipEl.hidden = false;

    const stageRect = this.canvas.parentElement.getBoundingClientRect();
    const tipRect = this.tooltipEl.getBoundingClientRect();
    const pxX = this.layout.xToPx(timestamps[lo]);
    let left = pxX + 18;
    if (left + tipRect.width > stageRect.width - 12) {
      left = Math.max(12, pxX - tipRect.width - 18);
    }
    const top = Math.max(12, Math.min(stageRect.height - tipRect.height - 12, 22));
    this.tooltipEl.style.left = `${left}px`;
    this.tooltipEl.style.top = `${top}px`;
  }

  _handlePointerLeave() {
    if (this.hoverIndex !== null) {
      this.hoverIndex = null;
      this.render();
    }
    this.tooltipEl.hidden = true;
  }
}

window.StockRegressionChart = StockRegressionChart;
