/**
 * Penman — Accounting for Value (Chapter 3) interactive valuation controller.
 *
 * Fetches historical (3Y) BPS/EPS/DPS + forward (2Y) EPS/DPS forecasts from /api/valuation,
 * then allows live client-side stress-testing of required return (r) and forward EPS/DPS.
 */
(function () {
  const DEFAULT_R = 0.1;

  const state = {
    report: null,
    r: DEFAULT_R,
    eps1: 0,
    dps1: 0,
    eps2: 0,
    dps2: 0,
    isEdited: false,
    epsBasis: "street", // "street" | "gaap_ratio" | "deduct_sbc" | "custom"
    showRawTable: false,
    historyMode: "percent", // "percent" | "dollars"
    searchResults: [],
    highlightedIndex: -1,
    searchTimer: null,
    searchSeq: 0,
    valSeq: 0,
  };

  // DOM references
  const titleEl = document.getElementById("val-title");
  const badgeEl = document.getElementById("val-badge");
  const searchBox = document.getElementById("val-search-box");
  const searchInput = document.getElementById("val-equity-search");
  const clearBtn = document.getElementById("val-clear-search-btn");
  const dropdownEl = document.getElementById("val-search-results");
  const rateInput = document.getElementById("val-required-return");
  const rateSlider = document.getElementById("val-required-return-slider");
  const resetRBtn = document.getElementById("val-reset-r-btn");
  const valShareBtn = document.getElementById("val-share-btn");
  const benchmarksEl = document.getElementById("val-benchmarks");
  const toggleRawBtn = document.getElementById("val-toggle-raw-btn");
  const rawCardEl = document.getElementById("val-raw-card");
  const rawTableEl = document.getElementById("val-raw-table");
  const copyCsvBtn = document.getElementById("val-copy-csv-btn");
  const quickPickButtons = Array.from(document.querySelectorAll("[data-val-symbol]"));

  const emptyEl = document.getElementById("val-empty");
  const loadingEl = document.getElementById("val-loading");
  const loadingTextEl = document.getElementById("val-loading-text");
  const errorEl = document.getElementById("val-error");
  const errorTitleEl = document.getElementById("val-error-title");
  const errorBodyEl = document.getElementById("val-error-body");
  const resultsEl = document.getElementById("val-results");

  const statPriceEl = document.getElementById("val-stat-price");
  const statPriceDateEl = document.getElementById("val-stat-price-date");
  const statNoGrowthEl = document.getElementById("val-stat-nogrowth");
  const statSpecEl = document.getElementById("val-stat-spec");
  const statSpecPctEl = document.getElementById("val-stat-spec-pct");
  const statGEl = document.getElementById("val-stat-g");
  const statGMetaEl = document.getElementById("val-stat-g-meta");
  const gWarningEl = document.getElementById("val-g-warning");
  const gaapBarEl = document.getElementById("val-gaap-bar");
  const gaapPillEl = document.getElementById("val-gaap-pill");
  const gaapMetricsEl = document.getElementById("val-gaap-metrics");
  const gaapSummaryEl = document.getElementById("val-gaap-summary");
  const basisControlsEl = document.getElementById("val-basis-controls");

  const decompBarEl = document.getElementById("val-decomp-bar");
  const decompLegendEl = document.getElementById("val-decomp-legend");
  const historySummaryEl = document.getElementById("val-history-summary");
  const historySpanEl = document.getElementById("val-history-span");
  const historyEmptyEl = document.getElementById("val-history-empty");
  const historyEmptyBodyEl = document.getElementById("val-history-empty-body");
  const historyChartEl = document.getElementById("val-history-chart");
  const historyTooltipEl = document.getElementById("val-history-tooltip");
  const historyModeButtons = Array.from(document.querySelectorAll("[data-history-mode]"));
  const proformaTableEl = document.getElementById("val-proforma-table");
  const quarterlyStripEl = document.getElementById("val-quarterly-strip");
  const resetEditsBtn = document.getElementById("val-reset-edits-btn");
  const formulaREl = document.getElementById("val-formula-r");
  const breakdownTableEl = document.getElementById("val-breakdown-table");
  const impliedPathEl = document.getElementById("val-implied-path");
  const sensitivityTableEl = document.getElementById("val-sensitivity-table");
  const notesEl = document.getElementById("val-notes");
  const providerEl = document.getElementById("val-provider");

  if (!searchInput) return;

  const historyChart =
    historyChartEl && window.ValuationHistoryChart
      ? new window.ValuationHistoryChart(historyChartEl, historyTooltipEl)
      : null;

  /* ---------------- Penman Chapter 3 Pure Math (mirrors api/_providers/penman.py) ---------------- */
  function computePenmanCh3(price, b0, eps1, dps1, eps2, dps2, r) {
    const b1 = b0 + eps1 - dps1;
    const b2 = b1 + eps2 - dps2;
    const charge1 = r * b0;
    const charge2 = r * b1;
    const re1 = eps1 - charge1;
    const re2 = eps2 - charge2;
    const roce1 = b0 > 0 ? eps1 / b0 : null;
    const roce2 = b1 > 0 ? eps2 / b1 : null;

    const pvRe1 = re1 / (1 + r);
    const pvRe2 = re2 / Math.pow(1 + r, 2);
    const pvCvNoGrowth = re2 / (r * Math.pow(1 + r, 2));
    const noGrowthValue = b0 + pvRe1 + pvRe2 + pvCvNoGrowth;
    const specGrowth = price - noGrowthValue;
    const specGrowthPct = price > 0 ? specGrowth / price : null;

    const remainderAfterY1 = price - b0 - pvRe1;
    let impliedG = null;
    let impliedGNote = null;
    if (re2 <= 0) {
      impliedGNote =
        "Year 2 residual earnings are non-positive (EPS2 ≤ r × B1), so a perpetual RE growth rate g is not meaningful under the standard model.";
    } else if (remainderAfterY1 <= 0) {
      impliedGNote =
        "Market price is below Book Value plus PV(RE1), implying negative future residual earnings rather than positive perpetual growth.";
    } else {
      impliedG = r - re2 / (remainderAfterY1 * (1 + r));
    }

    const impliedPath = [];
    if (impliedG !== null) {
      let prev = re2;
      for (const yr of [3, 4, 5]) {
        const next = prev * (1 + impliedG);
        impliedPath.push({ yearOffset: yr, re: next });
        prev = next;
      }
    }

    return {
      r,
      price,
      b0,
      b1,
      b2,
      charge1,
      charge2,
      re1,
      re2,
      roce1,
      roce2,
      pvRe1,
      pvRe2,
      pvCvNoGrowth,
      noGrowthValue,
      specGrowth,
      specGrowthPct,
      impliedG,
      impliedGNote,
      impliedPath,
    };
  }

  /* ---------------- Formatting Helpers ---------------- */
  function fmtMoney(val, showSign) {
    if (val === null || val === undefined || Number.isNaN(val)) return "—";
    const abs = Math.abs(val).toFixed(2);
    if (val < 0) return `-$${abs}`;
    return showSign ? `+$${abs}` : `$${abs}`;
  }

  function fmtPct(val, showSign) {
    if (val === null || val === undefined || Number.isNaN(val)) return "—";
    const pct = (val * 100).toFixed(2);
    if (showSign && val > 0) return `+${pct}%`;
    return `${pct}%`;
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderSourceLink(src, shortLabel) {
    if (!src || !src.url) return "";
    const text = shortLabel || src.label || "Source";
    const titleAttr = src.detail ? ` title="${escapeHtml(src.detail)}"` : "";
    return `<a class="source-link" href="${escapeHtml(src.url)}" target="_blank" rel="noopener noreferrer"${titleAttr}>${escapeHtml(text)} &#8599;</a>`;
  }

  function shortSourceLabel(src) {
    if (!src || !src.label) return "";
    if (src.label.startsWith("SEC ")) return src.label.split(" (")[0];
    if (src.label.includes("Yahoo")) return "Yahoo";
    if (src.label.includes("Nasdaq")) return "Nasdaq";
    return src.label;
  }

  /* ---------------- View State ---------------- */
  function showState(mode, errTitle, errBody) {
    emptyEl.hidden = mode !== "empty";
    loadingEl.hidden = mode !== "loading";
    errorEl.hidden = mode !== "error";
    resultsEl.hidden = mode !== "results";
    if (mode === "error") {
      errorTitleEl.textContent = errTitle || "Unable to run valuation";
      errorBodyEl.textContent = errBody || "";
    }
  }

  /* ---------------- Rendering ---------------- */
  function renderValuation() {
    const rep = state.report;
    if (!rep) return;

    const calc = computePenmanCh3(
      rep.currentPrice,
      rep.anchorBps,
      state.eps1,
      state.dps1,
      state.eps2,
      state.dps2,
      state.r
    );

    // Header & KPI cards
    titleEl.textContent = rep.name || rep.symbol;
    badgeEl.textContent = rep.symbol;
    badgeEl.hidden = false;

    statPriceEl.textContent = fmtMoney(calc.price);
    const priceSrcHtml = renderSourceLink(rep.priceSource, "Yahoo Finance");
    statPriceDateEl.innerHTML = priceSrcHtml
      ? `Close (${escapeHtml(rep.priceDate)}) &middot; ${priceSrcHtml}`
      : `Latest close (${escapeHtml(rep.priceDate)})`;
    statNoGrowthEl.textContent = fmtMoney(calc.noGrowthValue);

    statSpecEl.textContent = fmtMoney(calc.specGrowth, true);
    statSpecEl.className = `stat-value ${calc.specGrowth > 0 ? "val-warn" : "val-pos"}`;
    const pctLabel = calc.specGrowthPct !== null ? `${(calc.specGrowthPct * 100).toFixed(1)}% of market price` : "";
    statSpecPctEl.textContent =
      calc.specGrowth > 0
        ? `${pctLabel} (growth premium)`
        : `${pctLabel} (below no-growth value)`;

    if (calc.impliedG !== null) {
      statGEl.textContent = fmtPct(calc.impliedG);
      statGEl.className = `stat-value ${calc.impliedG > 0.05 ? "val-warn" : calc.impliedG < 0 ? "val-pos" : ""}`;
      if (calc.impliedG > 0.055) {
        statGMetaEl.textContent = "Above ~4–5% US nominal GDP (aggressive)";
      } else if (calc.impliedG >= 0.035) {
        statGMetaEl.textContent = "In line with ~4–5% US nominal GDP";
      } else if (calc.impliedG >= 0) {
        statGMetaEl.textContent = "Below ~4–5% US nominal GDP (conservative)";
      } else {
        statGMetaEl.textContent = "Market implies declining future RE";
      }
      gWarningEl.hidden = true;
    } else {
      statGEl.textContent = "N/A";
      statGEl.className = "stat-value";
      statGMetaEl.textContent = "See note below";
      gWarningEl.textContent = calc.impliedGNote || "";
      gWarningEl.hidden = !calc.impliedGNote;
    }

    resetEditsBtn.hidden = !state.isEdited;
    resetRBtn.hidden = Math.abs(state.r - DEFAULT_R) < 0.0005;
    syncValuationUrl();
    renderBenchmarks(rep);
    renderGaapCheckBar(rep);
    renderRawNumbersTable(rep);
    renderDecomposition(calc);
    renderHistoricalTimeline(rep);
    renderProFormaTable(rep, calc);
    renderBreakdown(calc, rep);
    renderSensitivity(rep);

    notesEl.textContent = rep.notes || "";
    providerEl.textContent = rep.provider ? `provider: ${rep.provider}` : "";
  }

  function renderBenchmarks(rep) {
    if (!benchmarksEl) return;
    const items = [];
    items.push(`<span class="bench-heading">Penman Benchmarks:</span>`);
    items.push(
      `<span class="bench-item" title="Penman Chapter 3 benchmark (e.g., GE): sustainable perpetual growth rate g cannot exceed long-run nominal GDP (~2–2.5% real + ~2–2.5% inflation)">US Nominal GDP (g cap): <strong>4.0–5.0%</strong></span>`
    );
    items.push(
      `<span class="bench-item" title="Long-run Federal Reserve inflation target (real zero-growth floor for g)">Long-Run Inflation: <strong>2.0–2.5%</strong></span>`
    );

    if (typeof rep.riskFreeRate === "number" && rep.riskFreeRate > 0) {
      const rfPct = rep.riskFreeRate * 100;
      const capmPct = rfPct + 5.0;
      const rfSrc = rep.riskFreeSource ? ` ${renderSourceLink(rep.riskFreeSource, "^TNX")}` : "";
      items.push(
        `<span class="bench-item" title="Live US 10-Year Treasury Yield (risk-free rate rf)">10Y Treasury (r<sub>f</sub>): <strong>${rfPct.toFixed(2)}%</strong>${rfSrc}</span>`
      );
      items.push(
        `<button type="button" class="bench-item bench-apply" data-apply-r="${capmPct.toFixed(
          2
        )}" title="Click to set r = 10Y Treasury + 5.0% historical equity risk premium">r<sub>f</sub> + 5% ERP: <strong>${capmPct.toFixed(
          2
        )}%</strong></button>`
      );
    }

    items.push(
      `<button type="button" class="bench-item bench-apply" data-apply-r="10.0" title="Click to set r to long-run US equity return (~9–10%, Penman's Chapter 3 default)">S&amp;P 500 Long-Run r: <strong>~9–10%</strong></button>`
    );

    benchmarksEl.innerHTML = items.join("");
    benchmarksEl.querySelectorAll("[data-apply-r]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pct = parseFloat(btn.dataset.applyR);
        if (!Number.isNaN(pct)) setRequiredReturnPct(pct, true);
      });
    });
  }

  function applyEpsBasis(mode) {
    const rep = state.report;
    if (!rep || !rep.forecasts || rep.forecasts.length < 2) return;
    const f1 = rep.forecasts[0];
    const f2 = rep.forecasts[1];
    const gc = rep.gaapCheck || {};

    state.epsBasis = mode;
    if (mode === "street") {
      state.eps1 = f1.eps;
      state.eps2 = f2.eps;
      state.isEdited = false;
    } else if (mode === "gaap_ratio" && gc.gaapToStreetRatio && gc.gaapToStreetRatio > 0) {
      state.eps1 = Number((f1.eps * gc.gaapToStreetRatio).toFixed(2));
      state.eps2 = Number((f2.eps * gc.gaapToStreetRatio).toFixed(2));
      state.isEdited = true;
    } else if (mode === "deduct_sbc" && gc.sbcPerShare && gc.sbcPerShare > 0) {
      state.eps1 = Number((f1.eps - gc.sbcPerShare).toFixed(2));
      state.eps2 = Number((f2.eps - gc.sbcPerShare).toFixed(2));
      state.isEdited = true;
    }
    renderValuation();
  }

  function renderGaapCheckBar(rep) {
    if (!gaapBarEl) return;
    const gc = rep.gaapCheck;
    if (!gc) {
      gaapBarEl.hidden = true;
      return;
    }

    gaapBarEl.hidden = false;
    gaapBarEl.className = "gaap-bar";
    gaapPillEl.className = "gaap-pill";

    if (gc.status === "non_gaap_inflated") {
      gaapBarEl.classList.add("is-warn");
      gaapPillEl.classList.add("pill-warn");
      gaapPillEl.textContent = "Non-GAAP Consensus Spread";
    } else if (gc.status === "gaap_above_street") {
      gaapBarEl.classList.add("is-info");
      gaapPillEl.classList.add("pill-info");
      gaapPillEl.textContent = "One-Off GAAP Gain";
    } else if (gc.status === "gaap_aligned") {
      gaapBarEl.classList.add("is-ok");
      gaapPillEl.classList.add("pill-ok");
      gaapPillEl.textContent = "GAAP-Aligned Consensus";
    } else {
      gaapPillEl.classList.add("pill-muted");
      gaapPillEl.textContent = "Check Forecast Basis";
    }

    const metricParts = [];
    if (gc.streetTtmEps !== null && gc.gaapComparableEps !== null) {
      const stSrc = gc.streetSource ? ` ${renderSourceLink(gc.streetSource, "Nasdaq")}` : "";
      metricParts.push(
        `4Q Street: <strong>${fmtMoney(gc.streetTtmEps)}</strong>${stSrc} vs. SEC GAAP (${escapeHtml(
          gc.gaapPeriodLabel || "TTM"
        )}): <strong>${fmtMoney(gc.gaapComparableEps)}</strong>`
      );
    }
    if (gc.sbcPerShare !== null && gc.sbcPerShare > 0) {
      const sbcSrc = gc.sbcSource ? ` ${renderSourceLink(gc.sbcSource, "10-K")}` : "";
      metricParts.push(`After-tax SBC: <strong>${fmtMoney(gc.sbcPerShare)}/sh</strong>${sbcSrc}`);
    }
    gaapMetricsEl.innerHTML = metricParts.join(" &middot; ");
    gaapSummaryEl.textContent = gc.summary || "";

    // Build 1-click forecast basis toggle buttons
    const buttons = [{ mode: "street", label: "Street Consensus" }];
    if (
      gc.status === "non_gaap_inflated" &&
      typeof gc.gaapToStreetRatio === "number" &&
      gc.gaapToStreetRatio > 0.25 &&
      gc.gaapToStreetRatio < 0.98
    ) {
      const haircutPct = ((1 - gc.gaapToStreetRatio) * 100).toFixed(1);
      buttons.push({
        mode: "gaap_ratio",
        label: `GAAP Haircut (-${haircutPct}%)`,
      });
    }
    if (typeof gc.sbcPerShare === "number" && gc.sbcPerShare >= 0.05) {
      buttons.push({
        mode: "deduct_sbc",
        label: `Deduct SBC (-$${gc.sbcPerShare.toFixed(2)})`,
      });
    }

    basisControlsEl.innerHTML = buttons
      .map(
        (b) =>
          `<button type="button" class="basis-btn${
            state.epsBasis === b.mode ? " is-active" : ""
          }" data-basis-mode="${b.mode}">${escapeHtml(b.label)}</button>`
      )
      .join("");

    basisControlsEl.querySelectorAll("[data-basis-mode]").forEach((btn) => {
      btn.addEventListener("click", () => applyEpsBasis(btn.dataset.basisMode));
    });
  }

  function renderDecomposition(calc) {
    const pvReNoGrowth = calc.noGrowthValue - calc.b0;
    const segments = [
      { label: "Book Value (B₀)", value: calc.b0, cls: "seg-book" },
      { label: "No-Growth RE Value", value: pvReNoGrowth, cls: "seg-re" },
      {
        label: calc.specGrowth >= 0 ? "Speculative Growth" : "Discount to No-Growth",
        value: calc.specGrowth,
        cls: calc.specGrowth >= 0 ? "seg-spec" : "seg-discount",
      },
    ];

    const positiveTotal = segments.reduce((acc, s) => acc + Math.max(0, s.value), 0) || 1;
    decompBarEl.innerHTML = segments
      .filter((s) => s.value > 0)
      .map((s) => {
        const w = (s.value / positiveTotal) * 100;
        const pct = calc.price > 0 ? ((s.value / calc.price) * 100).toFixed(0) : "0";
        return `<div class="decomp-seg ${s.cls}" style="width:${w.toFixed(2)}%" title="${s.label}: ${fmtMoney(s.value)}">${
          w >= 13 ? `${pct}%` : ""
        }</div>`;
      })
      .join("");

    decompLegendEl.innerHTML = segments
      .map((s) => {
        const share = calc.price > 0 ? ` (${((s.value / calc.price) * 100).toFixed(1)}%)` : "";
        return (
          `<span class="decomp-legend-item">` +
          `<span class="decomp-dot ${s.cls}"></span>` +
          `${s.label}: <strong>${fmtMoney(s.value, s.label.includes("Growth") || s.label.includes("Discount"))}</strong>${share}` +
          `</span>`
        );
      })
      .join("");
  }

  function renderHistoricalTimeline(rep) {
    if (!historyChart) return;
    const rawTimeline = rep.historicalTimeline || [];

    for (const btn of historyModeButtons) {
      btn.classList.toggle("is-active", btn.dataset.historyMode === state.historyMode);
    }

    if (rawTimeline.length < 2) {
      historyChart.clear();
      if (historyEmptyEl) historyEmptyEl.hidden = false;
      if (historyEmptyBodyEl) {
        historyEmptyBodyEl.textContent =
          rawTimeline.length === 1
            ? "Recent IPO / limited SEC history: only today's valuation snapshot is available so far."
            : "At least 2 annual SEC 10-K periods are needed to draw a historical composition timeline.";
      }
      if (historySummaryEl) historySummaryEl.textContent = "Limited history available for this security";
      if (historySpanEl) historySpanEl.textContent = "";
      return;
    }

    if (historyEmptyEl) historyEmptyEl.hidden = true;

    // Recompute every historical point live at the user's current hurdle rate r
    // (and reflect any edited eps1/eps2/dps1/dps2 on the Today point!)
    const series = rawTimeline.map((pt) => {
      const e1 = pt.isCurrent ? state.eps1 : pt.eps1;
      const d1 = pt.isCurrent ? state.dps1 : pt.dps1;
      const e2 = pt.isCurrent ? state.eps2 : pt.eps2;
      const d2 = pt.isCurrent ? state.dps2 : pt.dps2;
      const calc = computePenmanCh3(pt.price, pt.b0, e1, d1, e2, d2, state.r);
      return {
        label: pt.label,
        date: pt.date,
        price: pt.price,
        b0: pt.b0,
        noGrowthValue: calc.noGrowthValue,
        speculativeGrowthValue: calc.speculativeGrowth,
        speculativeGrowthPct: calc.specGrowthPct,
        impliedGrowthRate: calc.impliedG,
        isCurrent: pt.isCurrent,
        basis: pt.basis,
      };
    });

    // Compute average speculative share vs. today for instant insight
    const pastPoints = series.filter((s) => !s.isCurrent && typeof s.speculativeGrowthPct === "number");
    const todayPt = series[series.length - 1];
    const avgSpec =
      pastPoints.length > 0
        ? pastPoints.reduce((acc, s) => acc + s.speculativeGrowthPct, 0) / pastPoints.length
        : null;
    const todaySpec = todayPt && typeof todayPt.speculativeGrowthPct === "number" ? todayPt.speculativeGrowthPct : null;

    if (historySummaryEl) {
      if (avgSpec !== null && todaySpec !== null) {
        const diffPp = (todaySpec - avgSpec) * 100;
        const trendNote =
          diffPp > 5
            ? `(+${diffPp.toFixed(1)}pp more speculative than avg)`
            : diffPp < -5
            ? `(${diffPp.toFixed(1)}pp less speculative than avg)`
            : "(in line with historical avg)";
        historySummaryEl.textContent = `Historical Avg Speculative: ${(avgSpec * 100).toFixed(
          1
        )}% · Today: ${(todaySpec * 100).toFixed(1)}% ${trendNote}`;
      } else {
        historySummaryEl.textContent = `Composition across ${series.length} periods at r = ${(state.r * 100).toFixed(1)}%`;
      }
    }

    if (historySpanEl) {
      const firstLbl = series[0].label;
      const lastLbl = series[series.length - 1].label;
      const yearsCount = series.length;
      historySpanEl.textContent =
        yearsCount < 9
          ? `${firstLbl}–${lastLbl} (${yearsCount} periods · partial history)`
          : `${firstLbl}–${lastLbl} (${yearsCount} periods)`;
    }

    historyChart.render(series, state.historyMode);
  }

  function renderProFormaTable(rep, calc) {
    const hist = rep.historical || [];
    const f1 = rep.forecasts[0];
    const f2 = rep.forecasts[1];

    const histHeaders = hist
      .map(
        (h, i) =>
          `<th>${escapeHtml(h.fiscalYear)}${
            i === hist.length - 1 ? " (Anchor)" : ""
          }<span class="col-sub">${escapeHtml(h.periodEnd)}</span></th>`
      )
      .join("");

    const fHeaders =
      `<th class="col-forecast">${escapeHtml(f1.fiscalYear)}<span class="col-sub">${escapeHtml(
        f1.periodEnd
      )}</span></th>` +
      `<th class="col-forecast">${escapeHtml(f2.fiscalYear)}<span class="col-sub">${escapeHtml(
        f2.periodEnd
      )}</span></th>`;

    const histBps = hist
      .map(
        (h) =>
          `<td>${fmtMoney(h.bps)}<span class="cell-source">${renderSourceLink(
            h.bpsSource,
            shortSourceLabel(h.bpsSource)
          )}</span></td>`
      )
      .join("");
    const histEps = hist
      .map(
        (h) =>
          `<td>${fmtMoney(h.eps)}<span class="cell-source">${renderSourceLink(
            h.epsSource,
            shortSourceLabel(h.epsSource)
          )}</span></td>`
      )
      .join("");
    const histDps = hist
      .map(
        (h) =>
          `<td>${fmtMoney(h.dps)}<span class="cell-source">${renderSourceLink(
            h.dpsSource,
            shortSourceLabel(h.dpsSource)
          )}</span></td>`
      )
      .join("");
    const histRoce = hist.map((h) => `<td>${fmtPct(h.roce)}</td>`).join("");
    const histEmpty = hist.map(() => `<td>—</td>`).join("");

    // Preserve active input focus if user is currently typing in an inline cell
    const activeId = document.activeElement && document.activeElement.id;
    const isInlineEdit = ["edit-eps1", "edit-eps2", "edit-dps1", "edit-dps2"].includes(activeId);

    if (!isInlineEdit) {
      proformaTableEl.innerHTML = `
        <thead>
          <tr>
            <th>Per-Share Metric</th>
            ${histHeaders}
            ${fHeaders}
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Book Value / Share (BPS)</td>
            ${histBps}
            <td class="col-forecast" id="cell-b1">${fmtMoney(calc.b1)}</td>
            <td class="col-forecast" id="cell-b2">${fmtMoney(calc.b2)}</td>
          </tr>
          <tr>
            <td>Earnings / Share (EPS)</td>
            ${histEps}
            <td class="col-forecast">
              <input id="edit-eps1" class="inline-num-input" type="number" step="0.05" value="${state.eps1.toFixed(2)}" aria-label="Forecast Year 1 EPS" />
              <span class="cell-source">${renderSourceLink(f1.epsSource, shortSourceLabel(f1.epsSource))}</span>
            </td>
            <td class="col-forecast">
              <input id="edit-eps2" class="inline-num-input" type="number" step="0.05" value="${state.eps2.toFixed(2)}" aria-label="Forecast Year 2 EPS" />
              <span class="cell-source">${renderSourceLink(f2.epsSource, shortSourceLabel(f2.epsSource))}</span>
            </td>
          </tr>
          <tr>
            <td>Dividends / Share (DPS)</td>
            ${histDps}
            <td class="col-forecast">
              <input id="edit-dps1" class="inline-num-input" type="number" min="0" step="0.05" value="${state.dps1.toFixed(2)}" aria-label="Forecast Year 1 DPS" />
              <span class="cell-source">${renderSourceLink(f1.dpsSource, shortSourceLabel(f1.dpsSource))}</span>
            </td>
            <td class="col-forecast">
              <input id="edit-dps2" class="inline-num-input" type="number" min="0" step="0.05" value="${state.dps2.toFixed(2)}" aria-label="Forecast Year 2 DPS" />
              <span class="cell-source">${renderSourceLink(f2.dpsSource, shortSourceLabel(f2.dpsSource))}</span>
            </td>
          </tr>
          <tr>
            <td>Return on Common Equity (ROCE)</td>
            ${histRoce}
            <td class="col-forecast" id="cell-roce1">${fmtPct(calc.roce1)}</td>
            <td class="col-forecast" id="cell-roce2">${fmtPct(calc.roce2)}</td>
          </tr>
          <tr>
            <td>Capital Charge (r &times; B<sub>t&minus;1</sub>)</td>
            ${histEmpty}
            <td class="col-forecast" id="cell-chg1">${fmtMoney(calc.charge1)}</td>
            <td class="col-forecast" id="cell-chg2">${fmtMoney(calc.charge2)}</td>
          </tr>
          <tr class="row-emphasis">
            <td>Residual Earnings (RE<sub>t</sub>)</td>
            ${histEmpty}
            <td class="col-forecast" id="cell-re1">${fmtMoney(calc.re1)}</td>
            <td class="col-forecast" id="cell-re2">${fmtMoney(calc.re2)}</td>
          </tr>
          <tr>
            <td>PV of Residual Earnings</td>
            ${histEmpty}
            <td class="col-forecast" id="cell-pv1">${fmtMoney(calc.pvRe1)}</td>
            <td class="col-forecast" id="cell-pv2">${fmtMoney(calc.pvRe2)}</td>
          </tr>
        </tbody>
      `;

      bindInlineForecastInputs();
    } else {
      // Update only computed cells so cursor stays smoothly in the active input
      document.getElementById("cell-b1").textContent = fmtMoney(calc.b1);
      document.getElementById("cell-b2").textContent = fmtMoney(calc.b2);
      document.getElementById("cell-roce1").textContent = fmtPct(calc.roce1);
      document.getElementById("cell-roce2").textContent = fmtPct(calc.roce2);
      document.getElementById("cell-chg1").textContent = fmtMoney(calc.charge1);
      document.getElementById("cell-chg2").textContent = fmtMoney(calc.charge2);
      document.getElementById("cell-re1").textContent = fmtMoney(calc.re1);
      document.getElementById("cell-re2").textContent = fmtMoney(calc.re2);
      document.getElementById("cell-pv1").textContent = fmtMoney(calc.pvRe1);
      document.getElementById("cell-pv2").textContent = fmtMoney(calc.pvRe2);
    }

    // Quarterly consensus strip
    const qEst = rep.quarterlyEstimates || [];
    if (qEst.length > 0) {
      const qSrcLink = qEst[0].source ? renderSourceLink(qEst[0].source, "Nasdaq") : "";
      quarterlyStripEl.innerHTML =
        `<span>Next quarterly consensus EPS${qSrcLink ? ` (${qSrcLink})` : ""}:</span>` +
        qEst
          .map(
            (q) =>
              `<span class="q-pill">${escapeHtml(q.fiscalEnd)}: ${fmtMoney(q.eps)}${
                q.numEstimates ? ` (${q.numEstimates} est.)` : ""
              }</span>`
          )
          .join("");
      quarterlyStripEl.hidden = false;
    } else {
      quarterlyStripEl.hidden = true;
    }
  }

  function collectRawInputRows(rep) {
    const rows = [];
    rows.push({ section: "Market Price & Anchor" });
    rows.push({
      metric: "Current Market Price (P0)",
      period: rep.priceDate,
      value: fmtMoney(rep.currentPrice),
      rawNum: rep.currentPrice,
      detail: (rep.priceSource && rep.priceSource.detail) || "Latest regular market close",
      source: rep.priceSource,
    });
    rows.push({
      metric: "Anchor Book Value / Share (B0)",
      period: rep.anchorPeriodEnd,
      value: fmtMoney(rep.anchorBps),
      rawNum: rep.anchorBps,
      detail: (rep.anchorBpsSource && rep.anchorBpsSource.detail) || "Most recent fiscal year-end BPS",
      source: rep.anchorBpsSource,
    });
    rows.push({
      metric: "Required Rate of Return (r)",
      period: "User assumption",
      value: `${(state.r * 100).toFixed(2).replace(/\.00$/, ".0")}%`,
      rawNum: state.r,
      detail: "Default 10.0% (editable)",
      source: null,
    });

    rows.push({ section: "Historical Accounting Data (3 Years)" });
    for (const h of rep.historical || []) {
      const pLabel = `${h.fiscalYear} (${h.periodEnd})`;
      rows.push({
        metric: "Book Value / Share (BPS)",
        period: pLabel,
        value: fmtMoney(h.bps),
        rawNum: h.bps,
        detail: (h.bpsSource && h.bpsSource.detail) || "SEC balance sheet",
        source: h.bpsSource,
      });
      rows.push({
        metric: "Diluted Earnings / Share (EPS)",
        period: pLabel,
        value: fmtMoney(h.eps),
        rawNum: h.eps,
        detail: (h.epsSource && h.epsSource.detail) || "SEC 10-K income statement",
        source: h.epsSource,
      });
      rows.push({
        metric: "Dividends / Share (DPS)",
        period: pLabel,
        value: fmtMoney(h.dps),
        rawNum: h.dps,
        detail: (h.dpsSource && h.dpsSource.detail) || "Cash dividends paid in fiscal year",
        source: h.dpsSource,
      });
    }

    rows.push({ section: "Forward Forecasts (2 Years)" });
    const fList = rep.forecasts || [];
    const activeEps = [state.eps1, state.eps2];
    const activeDps = [state.dps1, state.dps2];
    fList.forEach((f, idx) => {
      const pLabel = `${f.fiscalYear} (${f.periodEnd})`;
      const editedEps = Math.abs(activeEps[idx] - f.eps) > 0.004;
      const editedDps = Math.abs(activeDps[idx] - f.dps) > 0.004;
      rows.push({
        metric: `Forecast EPS (Year ${idx + 1})`,
        period: pLabel,
        value: fmtMoney(activeEps[idx]),
        rawNum: activeEps[idx],
        detail: editedEps
          ? `User edited (fetched consensus: ${fmtMoney(f.eps)})`
          : (f.epsSource && f.epsSource.detail) || f.source || "Forward EPS estimate",
        source: f.epsSource,
      });
      rows.push({
        metric: `Forecast DPS (Year ${idx + 1})`,
        period: pLabel,
        value: fmtMoney(activeDps[idx]),
        rawNum: activeDps[idx],
        detail: editedDps
          ? `User edited (fetched estimate: ${fmtMoney(f.dps)})`
          : (f.dpsSource && f.dpsSource.detail) || "Forward indicated DPS",
        source: f.dpsSource,
      });
    });

    if (
      (rep.latestQuarterlyBps !== null && rep.latestQuarterlyBpsDate !== rep.anchorPeriodEnd) ||
      (rep.quarterlyEstimates && rep.quarterlyEstimates.length > 0)
    ) {
      rows.push({ section: "Additional Reference Data" });
      if (rep.latestQuarterlyBps !== null && rep.latestQuarterlyBpsDate !== rep.anchorPeriodEnd) {
        rows.push({
          metric: "Latest Quarterly BPS (MRQ)",
          period: rep.latestQuarterlyBpsDate,
          value: fmtMoney(rep.latestQuarterlyBps),
          rawNum: rep.latestQuarterlyBps,
          detail: (rep.latestQuarterlyBpsSource && rep.latestQuarterlyBpsSource.detail) || "Most recent 10-Q/10-K",
          source: rep.latestQuarterlyBpsSource,
        });
      }
      if (rep.gaapCheck && rep.gaapCheck.streetTtmEps !== null) {
        rows.push({
          metric: "Trailing 4Q Street Actual EPS",
          period: "Last 4 reported quarters",
          value: fmtMoney(rep.gaapCheck.streetTtmEps),
          rawNum: rep.gaapCheck.streetTtmEps,
          detail:
            (rep.gaapCheck.streetSource && rep.gaapCheck.streetSource.detail) ||
            "4-quarter Street actual EPS sum",
          source: rep.gaapCheck.streetSource,
        });
      }
      if (rep.gaapCheck && rep.gaapCheck.sbcPerShare !== null) {
        rows.push({
          metric: "Trailing After-Tax SBC / Share",
          period: "Latest 10-K",
          value: fmtMoney(rep.gaapCheck.sbcPerShare),
          rawNum: rep.gaapCheck.sbcPerShare,
          detail:
            (rep.gaapCheck.sbcSource && rep.gaapCheck.sbcSource.detail) ||
            "Stock-based compensation per diluted share",
          source: rep.gaapCheck.sbcSource,
        });
      }
      for (const q of (rep.quarterlyEstimates || []).slice(0, 2)) {
        rows.push({
          metric: "Quarterly Consensus EPS",
          period: q.fiscalEnd,
          value: fmtMoney(q.eps),
          rawNum: q.eps,
          detail: (q.source && q.source.detail) || "Near-term quarterly estimate",
          source: q.source,
        });
      }
    }

    return rows;
  }

  function renderRawNumbersTable(rep) {
    if (!rawTableEl) return;
    const rows = collectRawInputRows(rep);
    const bodyHtml = rows
      .map((row) => {
        if (row.section) {
          return `<tr class="raw-section-row"><td colspan="5">${escapeHtml(row.section)}</td></tr>`;
        }
        const srcHtml = row.source ? renderSourceLink(row.source, row.source.label) : "—";
        return `
          <tr>
            <td class="col-left">${escapeHtml(row.metric)}</td>
            <td class="col-left">${escapeHtml(row.period)}</td>
            <td class="raw-value">${escapeHtml(row.value)}</td>
            <td class="raw-detail">${escapeHtml(row.detail || "")}</td>
            <td>${srcHtml}</td>
          </tr>
        `;
      })
      .join("");

    rawTableEl.innerHTML = `
      <thead>
        <tr>
          <th class="col-left">Metric</th>
          <th class="col-left">Period</th>
          <th>Value</th>
          <th class="col-left">Derivation / Detail</th>
          <th>Source</th>
        </tr>
      </thead>
      <tbody>${bodyHtml}</tbody>
    `;
  }

  function setRawTableVisibility(visible) {
    state.showRawTable = visible;
    if (rawCardEl) rawCardEl.hidden = !visible;
    if (toggleRawBtn) {
      toggleRawBtn.setAttribute("aria-expanded", String(visible));
      toggleRawBtn.classList.toggle("btn-toggle-active", visible);
      toggleRawBtn.textContent = visible
        ? "Hide Raw Numbers & Sources"
        : "Show Raw Numbers & Sources";
    }
  }

  function copyRawTableAsCsv() {
    if (!state.report) return;
    const rows = collectRawInputRows(state.report).filter((r) => !r.section);
    const csvEscape = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const lines = [["Symbol", "Metric", "Period", "Value", "Detail", "Source", "SourceURL"].join(",")];
    for (const r of rows) {
      lines.push(
        [
          state.report.symbol,
          r.metric,
          r.period,
          r.rawNum !== null && r.rawNum !== undefined ? r.rawNum : "",
          r.detail || "",
          r.source ? r.source.label : "",
          r.source ? r.source.url : "",
        ]
          .map(csvEscape)
          .join(",")
      );
    }
    const csvText = lines.join("\n");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(csvText).then(() => {
        copyCsvBtn.textContent = "Copied CSV!";
        setTimeout(() => {
          copyCsvBtn.textContent = "Copy CSV";
        }, 1800);
      });
    }
  }

  function bindInlineForecastInputs() {
    const map = [
      ["edit-eps1", "eps1"],
      ["edit-eps2", "eps2"],
      ["edit-dps1", "dps1"],
      ["edit-dps2", "dps2"],
    ];
    for (const [id, key] of map) {
      const input = document.getElementById(id);
      if (!input) continue;
      input.addEventListener("input", () => {
        const v = parseFloat(input.value);
        if (!Number.isNaN(v)) {
          state[key] = v;
          if (key === "eps1" || key === "eps2") state.epsBasis = "custom";
          state.isEdited = true;
          renderValuation();
        }
      });
    }
  }

  function renderBreakdown(calc, rep) {
    formulaREl.textContent = `at r = ${(calc.r * 100).toFixed(1)}%`;
    breakdownTableEl.innerHTML = `
      <tbody>
        <tr>
          <td>Book Value Anchor (B<sub>0</sub>, ${escapeHtml(rep.anchorPeriodEnd)})</td>
          <td>${fmtMoney(calc.b0)}</td>
        </tr>
        <tr>
          <td>+ PV of Year 1 Residual Earnings (RE<sub>1</sub> / (1+r))</td>
          <td>${fmtMoney(calc.pvRe1)}</td>
        </tr>
        <tr>
          <td>+ PV of Year 2 Residual Earnings (RE<sub>2</sub> / (1+r)<sup>2</sup>)</td>
          <td>${fmtMoney(calc.pvRe2)}</td>
        </tr>
        <tr>
          <td>+ PV of Continuing RE (No-Growth, g = 0)</td>
          <td>${fmtMoney(calc.pvCvNoGrowth)}</td>
        </tr>
        <tr class="row-emphasis">
          <td>= No-Growth Valuation (V<sub>0</sub><sup>NG</sup>)</td>
          <td>${fmtMoney(calc.noGrowthValue)}</td>
        </tr>
        <tr>
          <td>+ Value of Speculative Growth (P<sub>0</sub> &minus; V<sub>0</sub><sup>NG</sup>)</td>
          <td class="${calc.specGrowth > 0 ? "val-warn" : "val-pos"}">${fmtMoney(calc.specGrowth, true)}</td>
        </tr>
        <tr class="row-emphasis">
          <td>= Current Market Price (P<sub>0</sub>)</td>
          <td>${fmtMoney(calc.price)}</td>
        </tr>
      </tbody>
    `;

    if (calc.impliedPath.length > 0 && calc.impliedG !== null) {
      const steps = calc.impliedPath
        .map((s) => `Y+${s.yearOffset}: <strong>${fmtMoney(s.re)}</strong>`)
        .join(" &rarr; ");
      impliedPathEl.innerHTML = `At implied g = <strong>${fmtPct(calc.impliedG)}</strong>, future RE must grow: Y+2 ${fmtMoney(
        calc.re2
      )} &rarr; ${steps}`;
      impliedPathEl.hidden = false;
    } else {
      impliedPathEl.hidden = true;
    }
  }

  function renderSensitivity(rep) {
    const baseRates = [0.08, 0.09, 0.1, 0.11, 0.12];
    const currentR = Number(state.r.toFixed(4));
    if (!baseRates.some((x) => Math.abs(x - currentR) < 0.0005)) {
      baseRates.push(currentR);
      baseRates.sort((a, b) => a - b);
    }

    const rowsHtml = baseRates
      .map((rate) => {
        const res = computePenmanCh3(
          rep.currentPrice,
          rep.anchorBps,
          state.eps1,
          state.dps1,
          state.eps2,
          state.dps2,
          rate
        );
        const isActive = Math.abs(rate - currentR) < 0.0005;
        return `
          <tr class="row-clickable ${isActive ? "row-active-r" : ""}" data-rate-pct="${(rate * 100).toFixed(2)}" title="Click to set r = ${(rate * 100).toFixed(2)}%">
            <td>${(rate * 100).toFixed(2).replace(/\.00$/, ".0")}%</td>
            <td>${fmtMoney(res.noGrowthValue)}</td>
            <td>${fmtMoney(res.specGrowth, true)}</td>
            <td>${res.specGrowthPct !== null ? `${(res.specGrowthPct * 100).toFixed(1)}%` : "—"}</td>
            <td>${res.impliedG !== null ? fmtPct(res.impliedG) : "N/A"}</td>
          </tr>
        `;
      })
      .join("");

    sensitivityTableEl.innerHTML = `
      <thead>
        <tr>
          <th>Req. Return (r)</th>
          <th>V<sub>0</sub><sup>NG</sup></th>
          <th>Spec. Growth</th>
          <th>% of P<sub>0</sub></th>
          <th>Implied g</th>
        </tr>
      </thead>
      <tbody>${rowsHtml}</tbody>
    `;

    sensitivityTableEl.querySelectorAll("tr[data-rate-pct]").forEach((row) => {
      row.addEventListener("click", () => {
        const pct = parseFloat(row.dataset.ratePct);
        if (!Number.isNaN(pct)) {
          setRequiredReturnPct(pct, true);
        }
      });
    });
  }

  function setRequiredReturnPct(pct, syncInputField) {
    if (Number.isNaN(pct) || pct < 1 || pct > 50) return;
    state.r = pct / 100;
    if (syncInputField) {
      rateInput.value = Number(pct.toFixed(2)).toString();
    }
    if (rateSlider) {
      const clamped = Math.max(Number(rateSlider.min), Math.min(Number(rateSlider.max), pct));
      rateSlider.value = String(clamped);
    }
    if (state.report) renderValuation();
  }

  function buildValuationShareUrl() {
    const url = new URL(window.location.href);
    url.pathname = "/";
    url.search = "";
    url.searchParams.set("tab", "valuation");
    if (state.report && state.report.symbol) {
      url.searchParams.set("symbol", state.report.symbol);
      const rPct = Number((state.r * 100).toFixed(2));
      if (Math.abs(rPct - 10) >= 0.01) {
        url.searchParams.set("r", String(rPct));
      }
      if (state.epsBasis === "gaap_ratio" || state.epsBasis === "deduct_sbc") {
        url.searchParams.set("basis", state.epsBasis);
      }
    }
    return url.toString();
  }

  function syncValuationUrl() {
    const valPanel = document.getElementById("panel-valuation");
    if (!valPanel || valPanel.hidden) return;
    const shareUrl = buildValuationShareUrl();
    const parsed = new URL(shareUrl);
    window.history.replaceState(null, "", parsed.pathname + parsed.search);
    if (state.report && state.report.symbol) {
      document.title = `${state.report.symbol} — Penman Valuation | Market Indicators`;
    } else {
      document.title = "Valuation | Market Indicators";
    }
  }

  window.syncValuationUrl = syncValuationUrl;

  /* ---------------- Fetch Valuation Data ---------------- */
  async function loadValuation(symbol, initialOverrides) {
    const sym = (symbol || "").trim().toUpperCase();
    if (!sym) return;

    const reqId = ++state.valSeq;
    loadingTextEl.textContent = `Fetching 3Y SEC filings & forward estimates for ${sym}…`;
    showState("loading");

    try {
      const url = `/api/valuation?symbol=${encodeURIComponent(sym)}&r=${encodeURIComponent(DEFAULT_R)}`;
      const resp = await fetch(url);
      const data = await resp.json();

      if (reqId !== state.valSeq) return;

      if (!resp.ok) {
        showState("error", `Could not value ${sym}`, data.error || "Please try another US equity ticker.");
        return;
      }

      state.report = data;
      const overrideR = initialOverrides && initialOverrides.rPct;
      const startRPct =
        typeof overrideR === "number" && !Number.isNaN(overrideR) && overrideR >= 1 && overrideR <= 50
          ? overrideR
          : 10.0;
      state.r = startRPct / 100;
      rateInput.value = Number(startRPct.toFixed(2)).toString();
      if (rateSlider) {
        const clamped = Math.max(Number(rateSlider.min), Math.min(Number(rateSlider.max), startRPct));
        rateSlider.value = String(clamped);
      }
      state.eps1 = data.forecasts[0].eps;
      state.dps1 = data.forecasts[0].dps;
      state.eps2 = data.forecasts[1].eps;
      state.dps2 = data.forecasts[1].dps;
      state.epsBasis = "street";
      state.isEdited = false;

      if (data.name) {
        searchInput.value = `${data.symbol} — ${data.name}`;
        clearBtn.hidden = false;
      }

      showState("results");

      const overrideBasis = initialOverrides && initialOverrides.basis;
      if (overrideBasis === "gaap_ratio" || overrideBasis === "deduct_sbc") {
        applyEpsBasis(overrideBasis);
      } else {
        renderValuation();
      }
    } catch {
      if (reqId !== state.valSeq) return;
      showState("error", "Network error", "Could not reach /api/valuation. Check your connection and try again.");
    }
  }

  /* ---------------- Search Autocomplete ---------------- */
  function closeDropdown() {
    dropdownEl.hidden = true;
    searchInput.setAttribute("aria-expanded", "false");
    state.highlightedIndex = -1;
  }

  function setHighlight(index) {
    const items = dropdownEl.querySelectorAll(".search-item");
    if (!items.length) return;
    const bounded = (index + items.length) % items.length;
    state.highlightedIndex = bounded;
    items.forEach((el, i) => {
      el.classList.toggle("is-highlighted", i === bounded);
      el.setAttribute("aria-selected", String(i === bounded));
    });
    items[bounded].scrollIntoView({ block: "nearest" });
  }

  function selectResult(item) {
    searchInput.value = `${item.symbol} — ${item.name}`;
    clearBtn.hidden = false;
    closeDropdown();
    loadValuation(item.symbol);
  }

  function renderDropdown(results, emptyText) {
    dropdownEl.innerHTML = "";
    const equities = (results || []).filter((r) => r.assetType !== "index" && r.symbol !== "SP500");
    state.searchResults = equities;
    state.highlightedIndex = equities.length > 0 ? 0 : -1;

    if (equities.length === 0) {
      const li = document.createElement("li");
      li.className = "search-empty";
      li.textContent = emptyText || "No matching equities found.";
      dropdownEl.appendChild(li);
    } else {
      equities.forEach((item, idx) => {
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
        meta.textContent = item.exchange || "";

        li.appendChild(main);
        li.appendChild(meta);

        li.addEventListener("mousedown", (e) => {
          e.preventDefault();
          selectResult(item);
        });
        li.addEventListener("mouseenter", () => setHighlight(idx));
        dropdownEl.appendChild(li);
      });
    }

    dropdownEl.hidden = false;
    searchInput.setAttribute("aria-expanded", "true");
  }

  async function runSearch(query) {
    const reqId = ++state.searchSeq;
    try {
      const resp = await fetch(`/api/search?q=${encodeURIComponent(query)}&limit=8`);
      const data = await resp.json();
      if (reqId !== state.searchSeq) return;
      renderDropdown(data.results || [], `No equities matching "${query}".`);
    } catch {
      if (reqId !== state.searchSeq) return;
      renderDropdown([], "Unable to search right now.");
    }
  }

  /* ---------------- Event Listeners ---------------- */
  searchInput.addEventListener("input", () => {
    const q = searchInput.value.trim();
    clearBtn.hidden = q.length === 0;
    clearTimeout(state.searchTimer);
    if (!q) {
      closeDropdown();
      return;
    }
    state.searchTimer = setTimeout(() => runSearch(q), 220);
  });

  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" && !dropdownEl.hidden) {
      e.preventDefault();
      setHighlight(state.highlightedIndex + 1);
    } else if (e.key === "ArrowUp" && !dropdownEl.hidden) {
      e.preventDefault();
      setHighlight(state.highlightedIndex - 1);
    } else if (e.key === "Escape") {
      closeDropdown();
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (!dropdownEl.hidden && state.highlightedIndex >= 0 && state.searchResults[state.highlightedIndex]) {
        selectResult(state.searchResults[state.highlightedIndex]);
      } else {
        const raw = searchInput.value.trim().split(/\s+/)[0].toUpperCase();
        if (raw) {
          closeDropdown();
          loadValuation(raw);
        }
      }
    }
  });

  clearBtn.addEventListener("click", () => {
    searchInput.value = "";
    clearBtn.hidden = true;
    closeDropdown();
    searchInput.focus();
  });

  document.addEventListener("click", (e) => {
    if (!searchBox.contains(e.target)) closeDropdown();
  });

  rateInput.addEventListener("input", () => {
    const pct = parseFloat(rateInput.value);
    setRequiredReturnPct(pct, false);
  });

  if (rateSlider) {
    rateSlider.addEventListener("input", () => {
      const pct = parseFloat(rateSlider.value);
      setRequiredReturnPct(pct, true);
    });
  }

  resetRBtn.addEventListener("click", () => {
    setRequiredReturnPct(10.0, true);
  });

  if (valShareBtn) {
    valShareBtn.addEventListener("click", () => {
      const shareStr = buildValuationShareUrl();
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(shareStr).then(() => {
          valShareBtn.textContent = "Link Copied!";
          setTimeout(() => {
            valShareBtn.textContent = "Copy Share Link";
          }, 1800);
        });
      }
    });
  }

  if (toggleRawBtn) {
    toggleRawBtn.addEventListener("click", () => {
      setRawTableVisibility(!state.showRawTable);
    });
  }

  if (copyCsvBtn) {
    copyCsvBtn.addEventListener("click", copyRawTableAsCsv);
  }

  resetEditsBtn.addEventListener("click", () => {
    if (!state.report) return;
    state.eps1 = state.report.forecasts[0].eps;
    state.dps1 = state.report.forecasts[0].dps;
    state.eps2 = state.report.forecasts[1].eps;
    state.dps2 = state.report.forecasts[1].dps;
    state.epsBasis = "street";
    state.isEdited = false;
    setRequiredReturnPct(10.0, true);
  });

  for (const btn of historyModeButtons) {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.historyMode;
      if (mode && mode !== state.historyMode) {
        state.historyMode = mode;
        if (state.report) renderHistoricalTimeline(state.report);
      }
    });
  }

  for (const btn of quickPickButtons) {
    btn.addEventListener("click", () => {
      const sym = btn.dataset.valSymbol;
      searchInput.value = sym;
      clearBtn.hidden = false;
      closeDropdown();
      loadValuation(sym);
    });
  }

  const aboutTryCscoBtn = document.getElementById("about-try-csco-btn");
  if (aboutTryCscoBtn) {
    aboutTryCscoBtn.addEventListener("click", () => {
      const valTabBtn = document.getElementById("tab-btn-valuation");
      if (valTabBtn) valTabBtn.click();
      searchInput.value = "CSCO";
      clearBtn.hidden = false;
      closeDropdown();
      loadValuation("CSCO");
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
  }

  // Deep-link initialization: e.g. /?tab=valuation&symbol=MOG-A&r=11.5&basis=deduct_sbc
  const urlParams = new URLSearchParams(window.location.search);
  const paramTab = (urlParams.get("tab") || "").trim().toLowerCase();
  const paramSymbol = (urlParams.get("symbol") || "").trim().toUpperCase();
  if (paramSymbol && paramSymbol !== "SP500" && (paramTab === "valuation" || !paramTab)) {
    const rawR = parseFloat(urlParams.get("r") || "");
    const rPct = !Number.isNaN(rawR) ? (rawR > 0 && rawR < 1 ? rawR * 100 : rawR) : 10.0;
    const basis = (urlParams.get("basis") || "").trim().toLowerCase();
    if (window.activateAppTab) {
      window.activateAppTab("valuation", { skipUrlSync: true });
    }
    searchInput.value = paramSymbol;
    clearBtn.hidden = false;
    loadValuation(paramSymbol, { rPct, basis });
  }
})();
