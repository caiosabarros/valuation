/**
 * Vanilla JS controller for the tabbed menu, searchable equity selector, and P/B chart.
 *
 * By design, the active equity is kept only in memory so reloading the page
 * always restores the S&P 500 default graph.
 */
(function () {
  const DEFAULT_SYMBOL = "SP500";
  const DEFAULT_YEARS = 10;

  const state = {
    symbol: DEFAULT_SYMBOL,
    years: DEFAULT_YEARS,
    searchResults: [],
    highlightedIndex: -1,
    pbRequestSeq: 0,
    searchRequestSeq: 0,
    searchTimer: null,
  };

  // DOM references
  const tabButtons = Array.from(document.querySelectorAll(".tab-btn"));
  const tabPanels = Array.from(document.querySelectorAll(".tab-panel"));
  const rangeButtons = Array.from(document.querySelectorAll(".range-btn"));

  const seriesTitleEl = document.getElementById("series-title");
  const seriesBadgeEl = document.getElementById("series-badge");
  const seriesNotesEl = document.getElementById("series-notes");
  const seriesProviderEl = document.getElementById("series-provider");

  const statLatestEl = document.getElementById("stat-latest");
  const statLatestDateEl = document.getElementById("stat-latest-date");
  const statAvgLabelEl = document.getElementById("stat-avg-label");
  const statAvgEl = document.getElementById("stat-avg");
  const statMinEl = document.getElementById("stat-min");
  const statMinDateEl = document.getElementById("stat-min-date");
  const statMaxEl = document.getElementById("stat-max");
  const statMaxDateEl = document.getElementById("stat-max-date");

  const searchBox = document.getElementById("search-box");
  const searchInput = document.getElementById("equity-search");
  const clearSearchBtn = document.getElementById("clear-search-btn");
  const searchDropdown = document.getElementById("search-results");
  const sharePbBtn = document.getElementById("share-pb-btn");
  const resetSp500Btn = document.getElementById("reset-sp500-btn");

  const chartEl = document.getElementById("pb-chart");
  const tooltipEl = document.getElementById("chart-tooltip");
  const loadingOverlay = document.getElementById("chart-loading");
  const loadingText = document.getElementById("loading-text");
  const messageOverlay = document.getElementById("chart-message");
  const messageTitle = document.getElementById("chart-message-title");
  const messageBody = document.getElementById("chart-message-body");

  const chart = new window.PBLineChart(chartEl, tooltipEl);

  /* ---------------- Tabs & Shared Navigation Helper ---------------- */
  const VALID_TABS = new Set(["indicators", "valuation", "overview", "watchlist", "about"]);

  function activateTab(tabName, options) {
    const target = VALID_TABS.has(tabName) ? tabName : "indicators";
    for (const btn of tabButtons) {
      const isMatch = btn.dataset.tab === target;
      btn.classList.toggle("is-active", isMatch);
      btn.setAttribute("aria-selected", String(isMatch));
    }
    for (const panel of tabPanels) {
      const isMatch = panel.id === `panel-${target}`;
      panel.classList.toggle("is-active", isMatch);
      panel.hidden = !isMatch;
    }

    const skipUrlSync = options && options.skipUrlSync;
    if (!skipUrlSync) {
      if (target === "indicators") {
        window.history.replaceState(null, "", "/");
        document.title =
          state.symbol === DEFAULT_SYMBOL
            ? "Indicators — Price-to-Book Tracker"
            : `${state.symbol} P/B Ratio | Market Indicators`;
      } else if (target === "valuation" && window.syncValuationUrl) {
        window.syncValuationUrl();
      } else {
        window.history.replaceState(null, "", `/?tab=${encodeURIComponent(target)}`);
        document.title = `${target.charAt(0).toUpperCase() + target.slice(1)} | Market Indicators`;
      }
    }
  }

  window.activateAppTab = activateTab;

  for (const btn of tabButtons) {
    btn.addEventListener("click", () => activateTab(btn.dataset.tab));
  }

  /* ---------------- UI Helpers ---------------- */
  function setLoading(isLoading, label) {
    loadingOverlay.hidden = !isLoading;
    if (label) loadingText.textContent = label;
    if (isLoading) messageOverlay.hidden = true;
  }

  function showMessage(title, body) {
    chart.clear();
    loadingOverlay.hidden = true;
    messageTitle.textContent = title;
    messageBody.textContent = body || "";
    messageOverlay.hidden = false;
  }

  function formatMetric(value) {
    return typeof value === "number" ? `${value.toFixed(2)}x` : "—";
  }

  function formatShortDate(isoDate) {
    if (!isoDate) return "\u00a0";
    const [y, m, d] = isoDate.split("-").map(Number);
    const dt = new Date(Date.UTC(y, (m || 1) - 1, d || 1));
    return dt.toLocaleDateString("en-US", { year: "numeric", month: "short", timeZone: "UTC" });
  }

  function updateStats(stats) {
    statAvgLabelEl.textContent = `${state.years}Y Average`;
    statLatestEl.textContent = formatMetric(stats && stats.latest);
    statLatestDateEl.textContent = formatShortDate(stats && stats.latestDate);
    statAvgEl.textContent = formatMetric(stats && stats.average);
    statMinEl.textContent = formatMetric(stats && stats.min);
    statMinDateEl.textContent = formatShortDate(stats && stats.minDate);
    statMaxEl.textContent = formatMetric(stats && stats.max);
    statMaxDateEl.textContent = formatShortDate(stats && stats.maxDate);
  }

  function updateRangeButtons() {
    for (const btn of rangeButtons) {
      btn.classList.toggle("is-active", Number(btn.dataset.years) === state.years);
    }
  }

  /* ---------------- Load P/B Series ---------------- */
  async function loadPB(symbol, years) {
    state.symbol = symbol;
    state.years = years;
    const reqId = ++state.pbRequestSeq;

    resetSp500Btn.hidden = symbol === DEFAULT_SYMBOL;
    if (sharePbBtn) sharePbBtn.hidden = symbol === DEFAULT_SYMBOL;
    updateRangeButtons();
    setLoading(
      true,
      symbol === DEFAULT_SYMBOL
        ? `Loading S&P 500 (${years}Y) P/B ratio…`
        : `Loading ${symbol} (${years}Y) P/B ratio…`
    );

    try {
      const url = `/api/pb?symbol=${encodeURIComponent(symbol)}&years=${encodeURIComponent(years)}`;
      const resp = await fetch(url);
      const data = await resp.json();

      if (reqId !== state.pbRequestSeq) return; // Ignore stale response

      if (!resp.ok) {
        seriesTitleEl.textContent = symbol;
        seriesBadgeEl.textContent = symbol;
        updateStats(null);
        seriesNotesEl.textContent = "";
        showMessage("Unable to load P/B data", data.error || "Please try another equity symbol.");
        return;
      }

      seriesTitleEl.textContent = data.name || data.symbol;
      seriesBadgeEl.textContent = data.symbol;
      seriesNotesEl.textContent = data.notes || "";
      seriesProviderEl.textContent = data.provider ? `provider: ${data.provider}` : "";
      updateStats(data.stats);

      if (!data.points || data.points.length === 0) {
        showMessage(
          "No positive P/B data points available",
          data.notes || "This company may have negative stockholders' equity or insufficient filings."
        );
        return;
      }

      messageOverlay.hidden = true;
      loadingOverlay.hidden = true;
      chart.render(data);
    } catch (err) {
      if (reqId !== state.pbRequestSeq) return;
      updateStats(null);
      showMessage(
        "Network error",
        "Could not reach the backend API. Check your connection and try again."
      );
    }
  }

  /* ---------------- Search Autocomplete ---------------- */
  function closeDropdown() {
    searchDropdown.hidden = true;
    searchInput.setAttribute("aria-expanded", "false");
    state.highlightedIndex = -1;
  }

  function renderDropdown(results, emptyText) {
    searchDropdown.innerHTML = "";
    state.searchResults = results;
    state.highlightedIndex = results.length > 0 ? 0 : -1;

    if (results.length === 0) {
      const li = document.createElement("li");
      li.className = "search-empty";
      li.textContent = emptyText || "No matching equities found.";
      searchDropdown.appendChild(li);
    } else {
      results.forEach((item, idx) => {
        const li = document.createElement("li");
        li.className = `search-item${idx === 0 ? " is-highlighted" : ""}`;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", String(idx === 0));

        const main = document.createElement("div");
        main.className = "search-item-main";

        const sym = document.createElement("span");
        sym.className = "search-item-symbol";
        sym.textContent = item.symbol;

        const name = document.createElement("span");
        name.className = "search-item-name";
        name.textContent = item.name;

        main.appendChild(sym);
        main.appendChild(name);

        const meta = document.createElement("span");
        meta.className = "search-item-meta";
        meta.textContent = item.exchange || item.assetType || "";

        li.appendChild(main);
        li.appendChild(meta);

        li.addEventListener("mousedown", (e) => {
          e.preventDefault();
          selectSearchResult(item);
        });
        li.addEventListener("mouseenter", () => setHighlight(idx));
        searchDropdown.appendChild(li);
      });
    }

    searchDropdown.hidden = false;
    searchInput.setAttribute("aria-expanded", "true");
  }

  function setHighlight(index) {
    const items = searchDropdown.querySelectorAll(".search-item");
    if (!items.length) return;
    const bounded = (index + items.length) % items.length;
    state.highlightedIndex = bounded;
    items.forEach((el, i) => {
      el.classList.toggle("is-highlighted", i === bounded);
      el.setAttribute("aria-selected", String(i === bounded));
    });
    items[bounded].scrollIntoView({ block: "nearest" });
  }

  function selectSearchResult(item) {
    searchInput.value = item.symbol === DEFAULT_SYMBOL ? "" : `${item.symbol} — ${item.name}`;
    clearSearchBtn.hidden = searchInput.value.length === 0;
    closeDropdown();
    loadPB(item.symbol, state.years);
  }

  async function runSearch(query) {
    const reqId = ++state.searchRequestSeq;
    try {
      const resp = await fetch(`/api/search?q=${encodeURIComponent(query)}&limit=8`);
      const data = await resp.json();
      if (reqId !== state.searchRequestSeq) return;
      if (!resp.ok) {
        renderDropdown([], data.error || "Search temporarily unavailable.");
        return;
      }
      renderDropdown(data.results || [], `No equities matching "${query}".`);
    } catch {
      if (reqId !== state.searchRequestSeq) return;
      renderDropdown([], "Unable to search right now.");
    }
  }

  searchInput.addEventListener("input", () => {
    const q = searchInput.value.trim();
    clearSearchBtn.hidden = q.length === 0;
    clearTimeout(state.searchTimer);

    if (!q) {
      closeDropdown();
      return;
    }

    state.searchTimer = setTimeout(() => runSearch(q), 220);
  });

  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" && !searchDropdown.hidden) {
      e.preventDefault();
      setHighlight(state.highlightedIndex + 1);
    } else if (e.key === "ArrowUp" && !searchDropdown.hidden) {
      e.preventDefault();
      setHighlight(state.highlightedIndex - 1);
    } else if (e.key === "Escape") {
      closeDropdown();
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (!searchDropdown.hidden && state.highlightedIndex >= 0 && state.searchResults[state.highlightedIndex]) {
        selectSearchResult(state.searchResults[state.highlightedIndex]);
      } else {
        const raw = searchInput.value.trim().split(/\s+/)[0].toUpperCase();
        if (raw) {
          closeDropdown();
          loadPB(raw, state.years);
        }
      }
    }
  });

  clearSearchBtn.addEventListener("click", () => {
    searchInput.value = "";
    clearSearchBtn.hidden = true;
    closeDropdown();
    searchInput.focus();
  });

  if (sharePbBtn) {
    sharePbBtn.addEventListener("click", () => {
      const url = new URL(window.location.href);
      url.pathname = "/";
      url.search = "";
      url.searchParams.set("tab", "indicators");
      url.searchParams.set("symbol", state.symbol);
      if (state.years !== DEFAULT_YEARS) {
        url.searchParams.set("years", String(state.years));
      }
      const shareStr = url.toString();
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(shareStr).then(() => {
          sharePbBtn.textContent = "Link Copied!";
          setTimeout(() => {
            sharePbBtn.textContent = "Copy Share Link";
          }, 1800);
        });
      }
    });
  }

  resetSp500Btn.addEventListener("click", () => {
    searchInput.value = "";
    clearSearchBtn.hidden = true;
    closeDropdown();
    window.history.replaceState(null, "", "/");
    document.title = "Indicators — Price-to-Book Tracker";
    loadPB(DEFAULT_SYMBOL, state.years);
  });

  document.addEventListener("click", (e) => {
    if (!searchBox.contains(e.target)) {
      closeDropdown();
    }
  });

  for (const btn of rangeButtons) {
    btn.addEventListener("click", () => {
      const years = Number(btn.dataset.years);
      if (years && years !== state.years) {
        loadPB(state.symbol, years);
      }
    });
  }

  // Initial load: inspect URL params for deep links, otherwise default to Indicators (S&P 500)
  const initParams = new URLSearchParams(window.location.search);
  const initTabRaw = (initParams.get("tab") || "").trim().toLowerCase();
  const initSymbol = (initParams.get("symbol") || "").trim().toUpperCase();
  const initYearsRaw = parseInt(initParams.get("years") || "", 10);
  const initYears = [5, 10, 15].includes(initYearsRaw) ? initYearsRaw : DEFAULT_YEARS;

  if (initTabRaw === "indicators" && initSymbol && initSymbol !== DEFAULT_SYMBOL) {
    activateTab("indicators", { skipUrlSync: true });
    searchInput.value = initSymbol;
    clearSearchBtn.hidden = false;
    document.title = `${initSymbol} P/B Ratio | Market Indicators`;
    loadPB(initSymbol, initYears);
  } else {
    // Always preload S&P 500 on Indicators tab so switching back shows it immediately
    loadPB(DEFAULT_SYMBOL, initTabRaw === "indicators" ? initYears : DEFAULT_YEARS);

    if (initTabRaw && VALID_TABS.has(initTabRaw) && initTabRaw !== "indicators") {
      activateTab(initTabRaw, { skipUrlSync: true });
    } else if (!initTabRaw && initSymbol && initSymbol !== DEFAULT_SYMBOL) {
      // Short share URL like /?symbol=MOG-A opens Valuation directly
      activateTab("valuation", { skipUrlSync: true });
    }
  }
})();
