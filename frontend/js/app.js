/**
 * Stock Regression — Frontend controller aligned with the Hiboo methodology.
 * Supports 10Y / 20Y / Since 2003 / Since 1992 / Max / Custom date range,
 * dividend-reinvested default (Adj Close), Hiboo volatility (1σ), 10Y vs 20Y
 * stability diagnostics, and keyboard-accessible ticker search.
 */

(() => {
  "use strict";

  const state = {
    symbol: "OR.PA",
    horizon: "20y",
    startDate: "",
    endDate: "",
    mode: "log",
    priceType: "adj_close",
    interval: "1wk",
    show2Sigma: true,
    searchResults: [],
    popularStocks: [],
    activeSearchIndex: -1,
    abortController: null,
    searchAbortController: null,
  };

  const SEARCH_CACHE_MAX_SIZE = 64;
  const searchCache = new Map();

  const els = {
    form: document.getElementById("search-form"),
    input: document.getElementById("ticker-input"),
    listbox: document.getElementById("search-listbox"),
    horizonButtons: document.querySelectorAll("[data-horizon]"),
    modeButtons: document.querySelectorAll("[data-mode]"),
    priceButtons: document.querySelectorAll("[data-price-type]"),
    intervalButtons: document.querySelectorAll("[data-interval]"),
    quickChips: document.querySelectorAll(".chip[data-symbol]"),
    customRangeForm: document.getElementById("custom-range-form"),
    dateStart: document.getElementById("date-start"),
    dateEnd: document.getElementById("date-end"),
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
    metricP2pCagr: document.getElementById("metric-p2p-cagr"),
    metricVolatility: document.getElementById("metric-volatility"),
    metricVolatilitySub: document.getElementById("metric-volatility-sub"),
    chartCanvas: document.getElementById("regression-chart"),
    chartLoading: document.getElementById("chart-loading"),
    chartTooltip: document.getElementById("chart-tooltip"),
    chartScaleNote: document.getElementById("chart-scale-note"),
    stabilityCard: document.getElementById("stability-card"),
    stabilityPill: document.getElementById("stability-pill"),
    stabilityTitle: document.getElementById("stability-title"),
    stabilityDetail: document.getElementById("stability-detail"),
    condHistory: document.getElementById("cond-history"),
    comparisonTbody: document.getElementById("comparison-tbody"),
    methodologyNotes: document.getElementById("methodology-notes"),
    themeToggle: document.getElementById("theme-toggle"),
    themeLabel: document.getElementById("theme-label"),
  };

  const chart = new window.StockRegressionChart(els.chartCanvas, els.chartTooltip);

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

  const STABILITY_PILL_LABELS = {
    stable: "Stable",
    accelerating: "Accélération",
    slowing: "Ralentissement",
    divergent: "Inflexion",
    insufficient: "< 20 ans",
  };

  function readUrlParams() {
    const params = new URLSearchParams(window.location.search);
    const sym = params.get("symbol");
    const horizon = params.get("horizon");
    const startDate = params.get("start_date");
    const endDate = params.get("end_date");
    const mode = params.get("mode");
    const priceType = params.get("price_type");
    const interval = params.get("interval");

    if (sym) state.symbol = sym.trim().toUpperCase();
    if (["5y", "10y", "20y", "since_2003", "since_1992", "max", "custom"].includes(horizon)) {
      state.horizon = horizon;
    }
    if (startDate) state.startDate = startDate;
    if (endDate) state.endDate = endDate;
    if (["log", "linear"].includes(mode)) state.mode = mode;
    if (["adj_close", "close"].includes(priceType)) state.priceType = priceType;
    if (["1d", "1wk", "1mo"].includes(interval)) state.interval = interval;
  }

  function syncUrl() {
    const params = new URLSearchParams();
    params.set("symbol", state.symbol);
    params.set("horizon", state.horizon);
    if (state.horizon === "custom") {
      if (state.startDate) params.set("start_date", state.startDate);
      if (state.endDate) params.set("end_date", state.endDate);
    }
    if (state.mode !== "log") params.set("mode", state.mode);
    if (state.priceType !== "adj_close") params.set("price_type", state.priceType);
    if (state.interval !== "1wk") params.set("interval", state.interval);
    window.history.replaceState(null, "", `${window.location.pathname}?${params.toString()}`);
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
    if (state.horizon === "custom") {
      if (state.startDate) params.set("start_date", state.startDate);
      if (state.endDate) params.set("end_date", state.endDate);
    }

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
    const { metrics, stability, currency } = data;
    document.title = `${data.name} (${data.symbol}) — Droite de régression | Stock Regression`;

    els.stockName.textContent = data.name;
    els.stockSymbol.textContent = data.symbol;
    els.stockMeta.textContent = [data.exchange, currency].filter(Boolean).join(" · ");
    const divLabel = metrics.price_type === "adj_close" ? "dividendes réinvestis" : "hors dividendes";
    els.stockPeriod.textContent =
      `Période : ${fmtDateFr(metrics.start_date)} → ${fmtDateFr(metrics.end_date)} ` +
      `(${fmtNum(metrics.actual_years, 1)} ans · ${metrics.observations} points · ${divLabel})`;

    // Sync date inputs bounds & current window
    els.dateStart.min = metrics.min_available_date;
    els.dateStart.max = metrics.max_available_date;
    els.dateEnd.min = metrics.min_available_date;
    els.dateEnd.max = metrics.max_available_date;
    els.dateStart.value = metrics.start_date;
    els.dateEnd.value = metrics.end_date;

    els.valuationBadge.dataset.zone = metrics.valuation_code;
    els.valuationLabel.textContent = metrics.valuation_label;

    els.metricPrice.textContent = fmtCurrency(metrics.current_price, currency);
    els.metricPriceSub.textContent = `Clôture au ${fmtDateFr(metrics.end_date)}`;

    els.metricTheoretical.textContent = fmtCurrency(metrics.theoretical_price, currency);

    els.metricDeviation.textContent = `${fmtSignedPct(metrics.deviation_pct, 1)} · ${fmtSignedSigma(metrics.z_score)}`;
    els.metricDeviation.classList.toggle("is-positive", metrics.z_score <= -1.0);
    els.metricDeviation.classList.toggle("is-negative", metrics.z_score >= 1.0);
    els.metricZscore.textContent = metrics.valuation_probability;

    els.metricCagr.textContent =
      metrics.cagr_pct !== null ? `${fmtSignedPct(metrics.cagr_pct, 1)} / an` : "N/A";
    els.metricCagr.classList.toggle("is-positive", (metrics.cagr_pct ?? 0) > 0);
    els.metricCagr.classList.toggle("is-negative", (metrics.cagr_pct ?? 0) < 0);
    els.metricP2pCagr.textContent =
      metrics.point_to_point_cagr_pct !== null
        ? `Cours réel : ${fmtSignedPct(metrics.point_to_point_cagr_pct, 1)} / an`
        : `Perf. totale : ${fmtSignedPct(metrics.total_return_pct, 1)}`;

    if (metrics.hiboo_volatility_pct !== null) {
      els.metricVolatility.textContent = `${fmtNum(metrics.hiboo_volatility_pct, 1)} %`;
      els.metricVolatilitySub.textContent = `${metrics.volatility_label} · R² = ${fmtNum(metrics.r_squared, 3)}`;
    } else {
      els.metricVolatility.textContent = `R² = ${fmtNum(metrics.r_squared, 3)}`;
      els.metricVolatilitySub.textContent = `σ = ${fmtNum(metrics.sigma, 3)}`;
    }

    els.chartScaleNote.textContent =
      metrics.mode === "log"
        ? "Échelle logarithmique · Loi log-normale (Hiboo)"
        : "Échelle arithmétique · Régression linéaire OLS";

    els.chartCanvas.setAttribute(
      "aria-label",
      `Droite de régression sur ${fmtNum(metrics.actual_years, 1)} ans pour ${data.name} (${data.symbol}) : ` +
        `cours actuel ${fmtCurrency(metrics.current_price, currency)}, droite centrale ${fmtCurrency(metrics.theoretical_price, currency)}, ` +
        `pente ${fmtSignedPct(metrics.cagr_pct, 1)} par an, écart ${fmtSignedPct(metrics.deviation_pct, 1)} (${fmtSignedSigma(metrics.z_score)}).`
    );

    // Hiboo stability & 3 conditions card
    els.stabilityCard.dataset.status = stability.status;
    els.stabilityPill.textContent = STABILITY_PILL_LABELS[stability.status] || stability.status;
    els.stabilityTitle.textContent = stability.title;
    els.stabilityDetail.textContent = stability.detail;

    const historyOk = metrics.actual_years >= 19.5;
    els.condHistory.classList.toggle("is-ok", historyOk);
    els.condHistory.classList.toggle("is-warn", !historyOk);
    els.condHistory.querySelector(".cond-mark").textContent = historyOk ? "✓" : "!";

    chart.setData(data, { show2Sigma: state.show2Sigma });
    renderComparisons(data.comparisons, currency);
    renderMethodology(data.methodology_notes);
  }

  function renderComparisons(comparisons, currency) {
    els.comparisonTbody.replaceChildren();
    if (!comparisons || comparisons.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 8;
      td.className = "table-empty";
      td.textContent = "Historique trop court pour comparer 10 ans et 20 ans.";
      tr.appendChild(td);
      els.comparisonTbody.appendChild(tr);
      return;
    }

    const makeTextCell = (text, className = "") => {
      const td = document.createElement("td");
      if (className) td.className = className;
      td.textContent = text;
      return td;
    };

    for (const row of comparisons) {
      const tr = document.createElement("tr");
      if (state.horizon === row.horizon_key) {
        tr.classList.add("is-current-horizon");
      }
      tr.tabIndex = 0;

      const horizonCell = document.createElement("td");
      const strong = document.createElement("strong");
      strong.textContent = row.label;
      const yearsSpan = document.createElement("span");
      yearsSpan.className = "stock-meta";
      yearsSpan.textContent = ` (${fmtNum(row.actual_years, 1)} a)`;
      horizonCell.append(strong, yearsSpan);

      const zoneCell = document.createElement("td");
      const pill = document.createElement("span");
      pill.className = "zone-pill";
      pill.dataset.zone = row.valuation_code;
      pill.textContent = row.valuation_label;
      zoneCell.appendChild(pill);

      tr.append(
        horizonCell,
        makeTextCell(row.cagr_pct !== null ? `${fmtSignedPct(row.cagr_pct, 1)} / an` : "—", "mono"),
        makeTextCell(
          row.hiboo_volatility_pct !== null ? `${fmtNum(row.hiboo_volatility_pct, 1)} %` : "—",
          "mono"
        ),
        makeTextCell(fmtNum(row.r_squared, 3), "mono"),
        makeTextCell(fmtCurrency(row.theoretical_price, currency), "mono"),
        makeTextCell(fmtSignedPct(row.deviation_pct, 1), "mono"),
        makeTextCell(fmtSignedSigma(row.z_score), "mono"),
        zoneCell
      );

      const selectHorizon = () => {
        state.horizon = row.horizon_key;
        state.startDate = "";
        state.endDate = "";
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
    els.methodologyNotes.replaceChildren();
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
    els.listbox.replaceChildren();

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
    // Keep preset horizon when switching tickers; reset custom range back to 20y
    if (state.horizon === "custom") {
      state.horizon = "20y";
      state.startDate = "";
      state.endDate = "";
    }
    els.input.value = displayName ? `${state.symbol} — ${displayName}` : state.symbol;
    closeDropdown();
    loadRegression();
  }

  function normalizeSearchText(str) {
    return String(str || "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/['’\-]/g, "")
      .toLowerCase()
      .trim();
  }

  function storeSearchCache(key, items) {
    if (searchCache.has(key)) {
      searchCache.delete(key);
    } else if (searchCache.size >= SEARCH_CACHE_MAX_SIZE) {
      const oldestKey = searchCache.keys().next().value;
      searchCache.delete(oldestKey);
    }
    searchCache.set(key, items);
  }

  function filterPopularLocally(query, limit = 10) {
    const normQ = normalizeSearchText(query);
    if (!normQ) return state.popularStocks.slice(0, limit);
    const upperQ = query.trim().toUpperCase();
    const ranked = [];
    state.popularStocks.forEach((item, idx) => {
      const sym = normalizeSearchText(item.symbol);
      const name = normalizeSearchText(item.name);
      const sector = normalizeSearchText(item.sector);
      let rank = -1;
      if (item.symbol.toUpperCase() === upperQ) rank = 0;
      else if (sym.startsWith(normQ)) rank = 1;
      else if (name.startsWith(normQ)) rank = 2;
      else if (sym.includes(normQ) || name.includes(normQ) || sector.includes(normQ)) rank = 3;
      if (rank >= 0) ranked.push({ rank, idx, item });
    });
    ranked.sort((a, b) => a.rank - b.rank || a.idx - b.idx);
    return ranked.slice(0, limit).map((entry) => entry.item);
  }

  async function preloadPopularStocks() {
    try {
      const resp = await fetch("/api/stocks/popular");
      if (!resp.ok) return;
      const payload = await resp.json();
      state.popularStocks = payload.results || [];
    } catch {
      // Non-blocking; falls back to live /api/stocks/search
    }
  }

  async function fetchSearchSuggestions(query) {
    const trimmed = query.trim();
    const normQ = normalizeSearchText(trimmed);

    if (state.searchAbortController) {
      state.searchAbortController.abort();
      state.searchAbortController = null;
    }

    if (normQ && searchCache.has(normQ)) {
      const cached = searchCache.get(normQ);
      if (normalizeSearchText(els.input.value) === normQ) {
        renderDropdown(cached);
      }
      return;
    }

    const controller = new AbortController();
    state.searchAbortController = controller;

    try {
      const resp = await fetch(`/api/stocks/search?q=${encodeURIComponent(trimmed)}&limit=10`, {
        signal: controller.signal,
      });
      if (!resp.ok) return;
      const payload = await resp.json();
      const results = payload.results || [];
      if (normQ) {
        storeSearchCache(normQ, results);
      }
      if (normalizeSearchText(els.input.value) === normQ) {
        renderDropdown(results);
      }
    } catch (err) {
      if (err && err.name === "AbortError") return;
      // Ignore transient network errors
    } finally {
      if (state.searchAbortController === controller) {
        state.searchAbortController = null;
      }
    }
  }

  els.input.addEventListener("input", () => {
    clearTimeout(searchTimer);
    if (state.searchAbortController) {
      state.searchAbortController.abort();
      state.searchAbortController = null;
    }

    const q = els.input.value.trim();
    if (!q) {
      if (state.popularStocks.length) {
        renderDropdown(state.popularStocks.slice(0, 10));
      } else {
        fetchSearchSuggestions("");
      }
      return;
    }

    // Immediate 0 ms feedback from local curated catalog
    const localMatches = filterPopularLocally(q, 10);
    if (localMatches.length) {
      renderDropdown(localMatches);
    }

    // Skip remote call for 1-char input or exact curated symbol match
    const exactCurated = state.popularStocks.some(
      (item) => item.symbol.toUpperCase() === q.toUpperCase()
    );
    if (q.length < 2 || exactCurated) {
      return;
    }

    const normQ = normalizeSearchText(q);
    if (searchCache.has(normQ)) {
      renderDropdown(searchCache.get(normQ));
      return;
    }

    searchTimer = setTimeout(() => fetchSearchSuggestions(q), 220);
  });

  els.input.addEventListener("focus", () => {
    if (!els.input.value.trim()) {
      if (state.popularStocks.length) {
        renderDropdown(state.popularStocks.slice(0, 10));
      } else {
        fetchSearchSuggestions("");
      }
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
    const symbolToken = raw.split("—")[0].trim();
    if (state.searchResults.length > 0 && !/^[A-Za-z0-9^.=_-]+$/.test(symbolToken)) {
      selectTicker(state.searchResults[0].symbol, state.searchResults[0].name);
    } else {
      selectTicker(symbolToken);
    }
  });

  els.horizonButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.horizon = btn.dataset.horizon;
      state.startDate = "";
      state.endDate = "";
      loadRegression();
    });
  });

  els.customRangeForm.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!els.dateStart.value && !els.dateEnd.value) return;
    state.horizon = "custom";
    state.startDate = els.dateStart.value;
    state.endDate = els.dateEnd.value;
    loadRegression();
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

  // Theme toggle (auto -> dark -> light)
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

  readUrlParams();
  preloadPopularStocks();
  loadRegression();
})();
