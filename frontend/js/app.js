/**
 * Stock Regression — Frontend application controller.
 * Manages ticker autocomplete, horizon/model parameters, API calls, KPI formatting,
 * multi-horizon comparison table, and theme switching.
 */

(() => {
  "use strict";

  const state = {
    symbol: "OR.PA",
    horizon: "10y",
    mode: "log",
    priceType: "close",
    interval: "1wk",
    show2Sigma: true,
    searchResults: [],
    activeSearchIndex: -1,
    abortController: null,
  };

  // DOM references
  const els = {
    form: document.getElementById("search-form"),
    input: document.getElementById("ticker-input"),
    listbox: document.getElementById("search-listbox"),
    horizonButtons: document.querySelectorAll("[data-horizon]"),
    modeButtons: document.querySelectorAll("[data-mode]"),
    priceButtons: document.querySelectorAll("[data-price-type]"),
    intervalButtons: document.querySelectorAll("[data-interval]"),
    quickChips: document.querySelectorAll(".chip[data-symbol]"),
    toggle2s: document.getElementById("toggle-2s"),
    legend2s: document.getElementById("legend-2s"),
    statusBanner: document.getElementById("status-banner"),
    stockName: document.getElementById("stock-name"),
    stockSymbol: document.getElementById("stock-symbol"),
    stockMeta: document.getElementById("stock-meta"),
    stockPeriod: document.getElementById("stock-period"),
    valuationBadge: document.getElementById("valuation-badge"),
    valuationLabel: document.getElementById("valuation-label"),
    metricPrice: document.getElementById("metric-price"),
    metricPriceSub: document.getElementById("metric-price-sub"),
    metricTheoretical: document.getElementById("metric-theoretical"),
    metricDeviation: document.getElementById("metric-deviation"),
    metricZscore: document.getElementById("metric-zscore"),
    metricCagr: document.getElementById("metric-cagr"),
    metricTotalReturn: document.getElementById("metric-total-return"),
    metricR2: document.getElementById("metric-r2"),
    metricSigmaBand: document.getElementById("metric-sigma-band"),
    chartCanvas: document.getElementById("regression-chart"),
    chartLoading: document.getElementById("chart-loading"),
    chartTooltip: document.getElementById("chart-tooltip"),
    chartScaleNote: document.getElementById("chart-scale-note"),
    chartCaption: document.getElementById("chart-caption"),
    comparisonTbody: document.getElementById("comparison-tbody"),
    methodologyNotes: document.getElementById("methodology-notes"),
    themeToggle: document.getElementById("theme-toggle"),
    themeLabel: document.getElementById("theme-label"),
  };

  const chart = new window.StockRegressionChart(els.chartCanvas, els.chartTooltip);

  // Number & currency formatters
  const fmtNum = (val, digits = 2) =>
    new Intl.NumberFormat("fr-FR", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    }).format(val);

  const fmtSignedPct = (val, digits = 1) => {
    if (val === null || val === undefined || !Number.isFinite(val)) return "—";
    const sign = val >= 0 ? "+" : "−";
    return `${sign}${fmtNum(Math.abs(val), digits)} %`;
  };

  const fmtSignedSigma = (val) => {
    if (val === null || val === undefined || !Number.isFinite(val)) return "—";
    const sign = val >= 0 ? "+" : "−";
    return `${sign}${fmtNum(Math.abs(val), 2)} σ`;
  };

  const fmtCurrency = (val, currency) => {
    if (val === null || val === undefined || !Number.isFinite(val)) return "—";
    const digits = Math.abs(val) >= 1000 ? 0 : 2;
    const formatted = fmtNum(val, digits);
    const map = { EUR: "€", USD: "$", GBP: "£", CHF: "CHF", DKK: "kr", JPY: "¥" };
    const unit = map[currency] || currency || "";
    return unit === "$" ? `$${formatted}` : unit ? `${formatted} ${unit}` : formatted;
  };

  const fmtDateFr = (iso) => {
    if (!iso) return "—";
    return new Date(`${iso}T00:00:00Z`).toLocaleDateString("fr-FR", {
      day: "2-digit",
      month: "short",
      year: "numeric",
    });
  };

  // URL state sync
  function readUrlParams() {
    const params = new URLSearchParams(window.location.search);
    const sym = params.get("symbol");
    const horizon = params.get("horizon");
    const mode = params.get("mode");
    const priceType = params.get("price_type");
    const interval = params.get("interval");

    if (sym) state.symbol = sym.trim().toUpperCase();
    if (["5y", "10y", "15y", "20y", "max"].includes(horizon)) state.horizon = horizon;
    if (["log", "linear"].includes(mode)) state.mode = mode;
    if (["close", "adj_close"].includes(priceType)) state.priceType = priceType;
    if (["1d", "1wk", "1mo"].includes(interval)) state.interval = interval;
  }

  function syncUrl() {
    const params = new URLSearchParams();
    params.set("symbol", state.symbol);
    params.set("horizon", state.horizon);
    if (state.mode !== "log") params.set("mode", state.mode);
    if (state.priceType !== "close") params.set("price_type", state.priceType);
    if (state.interval !== "1wk") params.set("interval", state.interval);
    const nextUrl = `${window.location.pathname}?${params.toString()}`;
    window.history.replaceState(null, "", nextUrl);
  }

  function syncControlStates() {
    els.horizonButtons.forEach((btn) => {
      const active = btn.dataset.horizon === state.horizon;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    els.modeButtons.forEach((btn) => {
      const active = btn.dataset.mode === state.mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    els.priceButtons.forEach((btn) => {
      const active = btn.dataset.priceType === state.priceType;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    els.intervalButtons.forEach((btn) => {
      const active = btn.dataset.interval === state.interval;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    els.quickChips.forEach((chip) => {
      chip.classList.toggle("is-active", chip.dataset.symbol.toUpperCase() === state.symbol);
    });
  }

  function showError(message) {
    els.statusBanner.textContent = message;
    els.statusBanner.hidden = false;
  }

  function clearError() {
    els.statusBanner.hidden = true;
    els.statusBanner.textContent = "";
  }

  async function loadRegression() {
    if (state.abortController) {
      state.abortController.abort();
    }
    state.abortController = new AbortController();

    syncControlStates();
    syncUrl();
    clearError();
    els.chartLoading.hidden = false;

    const params = new URLSearchParams({
      horizon: state.horizon,
      mode: state.mode,
      price_type: state.priceType,
      interval: state.interval,
    });

    try {
      const response = await fetch(
        `/api/stocks/${encodeURIComponent(state.symbol)}/regression?${params.toString()}`,
        { signal: state.abortController.signal }
      );
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.detail || `Erreur HTTP ${response.status}`);
      }
      renderAnalysis(data);
    } catch (err) {
      if (err.name === "AbortError") return;
      showError(err.message || "Impossible de charger les données de cette action.");
    } finally {
      els.chartLoading.hidden = true;
    }
  }

  function renderAnalysis(data) {
    const { metrics, currency } = data;
    document.title = `${data.name} (${data.symbol}) — Droite de régression ${state.horizon.toUpperCase()} | Stock Regression`;

    els.stockName.textContent = data.name;
    els.stockSymbol.textContent = data.symbol;
    els.stockMeta.textContent = [data.exchange, currency].filter(Boolean).join(" · ");
    els.stockPeriod.textContent =
      `Période analysée : ${fmtDateFr(metrics.start_date)} → ${fmtDateFr(metrics.end_date)} ` +
      `(${fmtNum(metrics.actual_years, 1)} ans · ${metrics.observations} points)`;

    els.valuationBadge.dataset.zone = metrics.valuation_code;
    els.valuationLabel.textContent = metrics.valuation_label;

    els.metricPrice.textContent = fmtCurrency(metrics.current_price, currency);
    els.metricPriceSub.textContent = `Clôture au ${fmtDateFr(metrics.end_date)}`;

    els.metricTheoretical.textContent = fmtCurrency(metrics.theoretical_price, currency);

    els.metricDeviation.textContent = fmtSignedPct(metrics.deviation_pct, 1);
    els.metricDeviation.classList.toggle("is-positive", metrics.z_score <= -0.75);
    els.metricDeviation.classList.toggle("is-negative", metrics.z_score >= 0.75);
    els.metricZscore.textContent = `Position : ${fmtSignedSigma(metrics.z_score)}`;

    els.metricCagr.textContent =
      metrics.cagr_pct !== null ? `${fmtSignedPct(metrics.cagr_pct, 1)} / an` : "N/A";
    els.metricCagr.classList.toggle("is-positive", (metrics.cagr_pct ?? 0) > 0);
    els.metricCagr.classList.toggle("is-negative", (metrics.cagr_pct ?? 0) < 0);
    els.metricTotalReturn.textContent = `Perf. totale : ${fmtSignedPct(metrics.total_return_pct, 1)}`;

    els.metricR2.textContent = `R² = ${fmtNum(metrics.r_squared, 3)}`;
    if (metrics.band_1s_up_pct !== null && metrics.band_1s_down_pct !== null) {
      els.metricSigmaBand.textContent = `±1σ : ${fmtSignedPct(metrics.band_1s_up_pct, 0)} / ${fmtSignedPct(metrics.band_1s_down_pct, 0)}`;
    } else {
      els.metricSigmaBand.textContent = `σ = ${fmtNum(metrics.sigma, 3)}`;
    }

    els.chartScaleNote.textContent =
      metrics.mode === "log"
        ? "Échelle logarithmique · Régression log-linéaire (style Hiboo)"
        : "Échelle arithmétique · Régression linéaire OLS";

    els.chartCanvas.setAttribute(
      "aria-label",
      `Droite de régression sur ${fmtNum(metrics.actual_years, 1)} ans pour ${data.name} (${data.symbol}) : ` +
        `cours actuel ${fmtCurrency(metrics.current_price, currency)}, droite centrale ${fmtCurrency(metrics.theoretical_price, currency)}, ` +
        `écart ${fmtSignedPct(metrics.deviation_pct, 1)} (${fmtSignedSigma(metrics.z_score)}).`
    );

    chart.setData(data, { show2Sigma: state.show2Sigma });
    renderComparisons(data.comparisons, currency);
    renderMethodology(data.methodology_notes);
  }

  function renderComparisons(comparisons, currency) {
    if (!comparisons || comparisons.length === 0) {
      els.comparisonTbody.innerHTML =
        '<tr><td colspan="7" class="table-empty">Historique trop court pour comparer 5, 10 et 20 ans.</td></tr>';
      return;
    }

    els.comparisonTbody.innerHTML = "";
    for (const row of comparisons) {
      const tr = document.createElement("tr");
      const horizonKey = `${row.years}y`;
      if (state.horizon === horizonKey) {
        tr.classList.add("is-current-horizon");
      }
      tr.tabIndex = 0;
      tr.dataset.rowHorizon = horizonKey;

      tr.innerHTML = `
        <td><strong>${row.years} ans</strong> <span class="stock-meta">(${fmtNum(row.actual_years, 1)} a)</span></td>
        <td class="mono">${row.cagr_pct !== null ? `${fmtSignedPct(row.cagr_pct, 1)} / an` : "—"}</td>
        <td class="mono">${fmtNum(row.r_squared, 3)}</td>
        <td class="mono">${fmtCurrency(row.theoretical_price, currency)}</td>
        <td class="mono">${fmtSignedPct(row.deviation_pct, 1)}</td>
        <td class="mono">${fmtSignedSigma(row.z_score)}</td>
        <td><span class="zone-pill" data-zone="${row.valuation_code}">${row.valuation_label}</span></td>
      `;

      const selectHorizon = () => {
        state.horizon = horizonKey;
        loadRegression();
      };
      tr.addEventListener("click", selectHorizon);
      tr.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectHorizon();
        }
      });

      els.comparisonTbody.appendChild(tr);
    }
  }

  function renderMethodology(notes) {
    els.methodologyNotes.innerHTML = "";
    for (const note of notes || []) {
      const li = document.createElement("li");
      li.textContent = note;
      els.methodologyNotes.appendChild(li);
    }
  }

  // Autocomplete search
  let searchTimer = null;

  function closeDropdown() {
    els.listbox.hidden = true;
    els.input.setAttribute("aria-expanded", "false");
    els.input.setAttribute("aria-activedescendant", "");
    state.activeSearchIndex = -1;
  }

  function renderDropdown(items) {
    state.searchResults = items;
    state.activeSearchIndex = -1;
    els.listbox.innerHTML = "";

    if (!items.length) {
      closeDropdown();
      return;
    }

    items.forEach((item, index) => {
      const li = document.createElement("li");
      li.id = `search-opt-${index}`;
      li.role = "option";
      li.className = "search-option";
      li.setAttribute("aria-selected", "false");

      const left = document.createElement("span");
      left.className = "search-option-left";

      const sym = document.createElement("span");
      sym.className = "search-opt-symbol";
      sym.textContent = item.symbol;

      const name = document.createElement("span");
      name.className = "search-opt-name";
      name.textContent = item.name;

      left.append(sym, name);

      const exch = document.createElement("span");
      exch.className = "search-opt-exchange";
      exch.textContent = item.exchange || item.sector || "";

      li.append(left, exch);

      li.addEventListener("mousedown", (e) => {
        e.preventDefault();
        selectTicker(item.symbol, item.name);
      });

      els.listbox.appendChild(li);
    });

    els.listbox.hidden = false;
    els.input.setAttribute("aria-expanded", "true");
  }

  function updateActiveOption(nextIndex) {
    const options = els.listbox.querySelectorAll(".search-option");
    if (!options.length) return;

    const clamped = ((nextIndex % options.length) + options.length) % options.length;
    state.activeSearchIndex = clamped;

    options.forEach((opt, i) => {
      const selected = i === clamped;
      opt.setAttribute("aria-selected", String(selected));
      if (selected) {
        els.input.setAttribute("aria-activedescendant", opt.id);
        opt.scrollIntoView({ block: "nearest" });
      }
    });
  }

  function selectTicker(symbol, displayName = "") {
    state.symbol = symbol.trim().toUpperCase();
    els.input.value = displayName ? `${state.symbol} — ${displayName}` : state.symbol;
    closeDropdown();
    loadRegression();
  }

  async function fetchSearchSuggestions(query) {
    try {
      const resp = await fetch(`/api/stocks/search?q=${encodeURIComponent(query)}&limit=10`);
      if (!resp.ok) return;
      const payload = await resp.json();
      renderDropdown(payload.results || []);
    } catch {
      // Ignore transient autocomplete network errors
    }
  }

  els.input.addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = els.input.value.trim();
    searchTimer = setTimeout(() => fetchSearchSuggestions(q), 180);
  });

  els.input.addEventListener("focus", () => {
    if (!els.input.value.trim()) {
      fetchSearchSuggestions("");
    }
  });

  els.input.addEventListener("keydown", (e) => {
    if (els.listbox.hidden) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      updateActiveOption(state.activeSearchIndex + 1);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      updateActiveOption(state.activeSearchIndex - 1);
    } else if (e.key === "Escape") {
      closeDropdown();
    } else if (e.key === "Enter" && state.activeSearchIndex >= 0) {
      e.preventDefault();
      const chosen = state.searchResults[state.activeSearchIndex];
      if (chosen) selectTicker(chosen.symbol, chosen.name);
    }
  });

  document.addEventListener("click", (e) => {
    if (!els.form.contains(e.target)) {
      closeDropdown();
    }
  });

  els.form.addEventListener("submit", (e) => {
    e.preventDefault();
    const raw = els.input.value.trim();
    if (!raw) return;
    // Extract ticker if formatted as "OR.PA — L'Oréal"
    const symbolToken = raw.split("—")[0].trim();
    if (state.searchResults.length > 0 && !/^[A-Za-z0-9^.=_-]+$/.test(symbolToken)) {
      selectTicker(state.searchResults[0].symbol, state.searchResults[0].name);
    } else {
      selectTicker(symbolToken);
    }
  });

  // Control listeners
  els.horizonButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.horizon = btn.dataset.horizon;
      loadRegression();
    });
  });

  els.modeButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.mode = btn.dataset.mode;
      loadRegression();
    });
  });

  els.priceButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.priceType = btn.dataset.priceType;
      loadRegression();
    });
  });

  els.intervalButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.interval = btn.dataset.interval;
      loadRegression();
    });
  });

  els.quickChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      els.input.value = "";
      selectTicker(chip.dataset.symbol);
    });
  });

  els.toggle2s.addEventListener("change", () => {
    state.show2Sigma = els.toggle2s.checked;
    els.legend2s.hidden = !state.show2Sigma;
    chart.setShow2Sigma(state.show2Sigma);
  });

  // Theme toggle (cycles auto -> dark -> light)
  const THEME_STORAGE_KEY = "stock-regression-theme";
  const themeOrder = ["auto", "dark", "light"];
  const themeLabels = { auto: "Thème auto", dark: "Thème sombre", light: "Thème clair" };

  function applyTheme(mode) {
    if (mode === "auto") {
      delete document.documentElement.dataset.theme;
      localStorage.removeItem(THEME_STORAGE_KEY);
    } else {
      document.documentElement.dataset.theme = mode;
      localStorage.setItem(THEME_STORAGE_KEY, mode);
    }
    els.themeLabel.textContent = themeLabels[mode];
    els.themeToggle.setAttribute("aria-pressed", String(mode !== "auto"));
    chart.render();
  }

  const savedTheme = localStorage.getItem(THEME_STORAGE_KEY);
  applyTheme(themeOrder.includes(savedTheme) ? savedTheme : "auto");

  els.themeToggle.addEventListener("click", () => {
    const current = document.documentElement.dataset.theme || "auto";
    const next = themeOrder[(themeOrder.indexOf(current) + 1) % themeOrder.length];
    applyTheme(next);
  });

  // Bootstrap initial load
  readUrlParams();
  loadRegression();
})();
