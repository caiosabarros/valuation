/**
 * Minimal, zero-dependency vanilla JS interactive SVG line chart for P/B time series.
 */
(function () {
  const SVG_NS = "http://www.w3.org/2000/svg";

  function el(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        node.setAttribute(k, String(v));
      }
    }
    if (text !== undefined) {
      node.textContent = text;
    }
    return node;
  }

  function formatPB(val) {
    return `${Number(val).toFixed(2)}x`;
  }

  function formatDateLabel(isoDate) {
    const parts = isoDate.split("-").map(Number);
    const dt = new Date(Date.UTC(parts[0], (parts[1] || 1) - 1, parts[2] || 1));
    return dt.toLocaleDateString("en-US", {
      year: "numeric",
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    });
  }

  function niceTicks(minVal, maxVal, targetCount) {
    const span = maxVal - minVal || 1;
    const rawStep = span / Math.max(1, targetCount - 1);
    const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
    const residual = rawStep / mag;
    let niceStep;
    if (residual <= 1.5) niceStep = 1 * mag;
    else if (residual <= 3) niceStep = 2 * mag;
    else if (residual <= 7) niceStep = 5 * mag;
    else niceStep = 10 * mag;

    const start = Math.max(0, Math.floor(minVal / niceStep) * niceStep);
    const end = Math.ceil(maxVal / niceStep) * niceStep;
    const ticks = [];
    for (let v = start; v <= end + niceStep * 0.001; v += niceStep) {
      ticks.push(Number(v.toFixed(6)));
    }
    return { min: start, max: end, ticks };
  }

  class PBLineChart {
    constructor(containerEl, tooltipEl) {
      this.container = containerEl;
      this.tooltip = tooltipEl;
      this.series = null;

      this._resizeObserver = new ResizeObserver(() => {
        if (this.series) this.render(this.series);
      });
      this._resizeObserver.observe(this.container);
    }

    clear() {
      this.series = null;
      this.container.innerHTML = "";
      this.tooltip.hidden = true;
    }

    render(series) {
      this.series = series;
      this.container.innerHTML = "";
      this.tooltip.hidden = true;

      const points = (series && series.points) || [];
      if (points.length === 0) return;

      const rect = this.container.getBoundingClientRect();
      const width = Math.max(320, Math.floor(rect.width));
      const height = Math.max(240, Math.floor(rect.height));

      const pad = { top: 18, right: 20, bottom: 32, left: 52 };
      const plotW = width - pad.left - pad.right;
      const plotH = height - pad.top - pad.bottom;

      const timestamps = points.map((p) => Date.parse(p.date + "T00:00:00Z"));
      const values = points.map((p) => p.value);

      const minT = timestamps[0];
      const maxT = timestamps[timestamps.length - 1] === minT ? minT + 86400000 : timestamps[timestamps.length - 1];

      const rawMinV = Math.min(...values);
      const rawMaxV = Math.max(...values);
      const buffer = (rawMaxV - rawMinV) * 0.08 || rawMaxV * 0.1 || 0.5;
      const yScale = niceTicks(Math.max(0, rawMinV - buffer), rawMaxV + buffer, 5);

      const xOf = (t) => pad.left + ((t - minT) / (maxT - minT)) * plotW;
      const yOf = (v) => pad.top + plotH - ((v - yScale.min) / (yScale.max - yScale.min || 1)) * plotH;

      const svg = el("svg", {
        viewBox: `0 0 ${width} ${height}`,
        role: "img",
        "aria-label": `${series.name} Price-to-Book ratio chart`,
      });

      // Area gradient
      const defs = el("defs");
      const gradId = "pb-area-gradient";
      const grad = el("linearGradient", { id: gradId, x1: "0", y1: "0", x2: "0", y2: "1" });
      grad.appendChild(el("stop", { offset: "0%", "stop-color": "#1d4ed8", "stop-opacity": "0.18" }));
      grad.appendChild(el("stop", { offset: "100%", "stop-color": "#1d4ed8", "stop-opacity": "0.0" }));
      defs.appendChild(grad);
      svg.appendChild(defs);

      // Horizontal grid lines + Y axis labels
      const gridGroup = el("g");
      for (const tick of yScale.ticks) {
        const y = yOf(tick);
        gridGroup.appendChild(
          el("line", {
            x1: pad.left,
            y1: y,
            x2: width - pad.right,
            y2: y,
            stroke: "#e8ecf2",
            "stroke-width": "1",
          })
        );
        gridGroup.appendChild(
          el(
            "text",
            {
              x: pad.left - 10,
              y: y + 4,
              "text-anchor": "end",
              fill: "#64748b",
              "font-size": "11",
              "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace",
            },
            tick >= 10 ? `${tick.toFixed(0)}x` : `${tick.toFixed(1)}x`
          )
        );
      }
      svg.appendChild(gridGroup);

      // X axis year ticks
      const minYear = new Date(minT).getUTCFullYear();
      const maxYear = new Date(maxT).getUTCFullYear();
      const yearSpan = Math.max(1, maxYear - minYear);
      const yearStep = yearSpan > 12 ? 3 : yearSpan > 7 ? 2 : 1;

      const xGroup = el("g");
      for (let yr = minYear; yr <= maxYear; yr += yearStep) {
        const t = Date.UTC(yr, 0, 1);
        if (t < minT - 86400000 * 60 || t > maxT + 86400000 * 60) continue;
        const clampedT = Math.min(maxT, Math.max(minT, t));
        const x = xOf(clampedT);
        xGroup.appendChild(
          el(
            "text",
            {
              x,
              y: height - 10,
              "text-anchor": "middle",
              fill: "#64748b",
              "font-size": "11",
              "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace",
            },
            String(yr)
          )
        );
      }
      svg.appendChild(xGroup);

      // Build line & area paths
      const coords = points.map((p, i) => ({
        x: xOf(timestamps[i]),
        y: yOf(p.value),
        t: timestamps[i],
        point: p,
      }));

      const linePath = coords
        .map((c, idx) => `${idx === 0 ? "M" : "L"}${c.x.toFixed(2)},${c.y.toFixed(2)}`)
        .join(" ");

      const baseY = pad.top + plotH;
      const areaPath =
        `${linePath} L${coords[coords.length - 1].x.toFixed(2)},${baseY.toFixed(2)} ` +
        `L${coords[0].x.toFixed(2)},${baseY.toFixed(2)} Z`;

      svg.appendChild(el("path", { d: areaPath, fill: `url(#${gradId})` }));

      // Average reference line
      const avgVal = series.stats && series.stats.average;
      if (typeof avgVal === "number") {
        const avgY = yOf(avgVal);
        svg.appendChild(
          el("line", {
            x1: pad.left,
            y1: avgY,
            x2: width - pad.right,
            y2: avgY,
            stroke: "#94a3b8",
            "stroke-width": "1.25",
            "stroke-dasharray": "5 5",
          })
        );
      }

      // Main line
      svg.appendChild(
        el("path", {
          d: linePath,
          fill: "none",
          stroke: "#1d4ed8",
          "stroke-width": "2.25",
          "stroke-linejoin": "round",
          "stroke-linecap": "round",
        })
      );

      // Hover crosshair & marker
      const crosshair = el("line", {
        x1: 0,
        y1: pad.top,
        x2: 0,
        y2: baseY,
        stroke: "#94a3b8",
        "stroke-width": "1",
        "stroke-dasharray": "3 3",
        visibility: "hidden",
      });
      const focusDot = el("circle", {
        cx: 0,
        cy: 0,
        r: "4.5",
        fill: "#1d4ed8",
        stroke: "#ffffff",
        "stroke-width": "2",
        visibility: "hidden",
      });
      svg.appendChild(crosshair);
      svg.appendChild(focusDot);

      // Transparent pointer hit area
      const hitRect = el("rect", {
        x: pad.left,
        y: pad.top,
        width: plotW,
        height: plotH,
        fill: "transparent",
        style: "cursor: crosshair;",
      });

      const showPointAtClientX = (clientX) => {
        const svgRect = svg.getBoundingClientRect();
        const relX = clientX - svgRect.left;
        const clampedX = Math.max(pad.left, Math.min(width - pad.right, relX));

        // Binary search nearest coordinate by x
        let lo = 0;
        let hi = coords.length - 1;
        while (lo < hi) {
          const mid = (lo + hi) >> 1;
          if (coords[mid].x < clampedX) lo = mid + 1;
          else hi = mid;
        }
        let best = coords[lo];
        if (lo > 0 && Math.abs(coords[lo - 1].x - clampedX) < Math.abs(best.x - clampedX)) {
          best = coords[lo - 1];
        }

        crosshair.setAttribute("x1", best.x.toFixed(2));
        crosshair.setAttribute("x2", best.x.toFixed(2));
        crosshair.setAttribute("visibility", "visible");

        focusDot.setAttribute("cx", best.x.toFixed(2));
        focusDot.setAttribute("cy", best.y.toFixed(2));
        focusDot.setAttribute("visibility", "visible");

        const p = best.point;
        let subHtml = "";
        if (typeof p.price === "number" && typeof p.bookValuePerShare === "number") {
          subHtml = `<div class="tt-sub">Price $${p.price.toFixed(2)} &middot; BVPS $${p.bookValuePerShare.toFixed(2)}</div>`;
        }
        this.tooltip.innerHTML =
          `<div class="tt-date">${formatDateLabel(p.date)}</div>` +
          `<div class="tt-pb">P/B ${formatPB(p.value)}</div>` +
          subHtml;
        this.tooltip.hidden = false;

        // Position tooltip inside stage bounds
        const stageRect = this.container.parentElement.getBoundingClientRect();
        const ttW = this.tooltip.offsetWidth;
        const ttH = this.tooltip.offsetHeight;
        let left = best.x + 26;
        if (left + ttW > stageRect.width - 12) {
          left = best.x - ttW - 14;
        }
        let top = best.y - ttH / 2 + 10;
        top = Math.max(10, Math.min(stageRect.height - ttH - 10, top));
        this.tooltip.style.left = `${Math.max(10, left)}px`;
        this.tooltip.style.top = `${top}px`;
      };

      const hideHover = () => {
        crosshair.setAttribute("visibility", "hidden");
        focusDot.setAttribute("visibility", "hidden");
        this.tooltip.hidden = true;
      };

      hitRect.addEventListener("pointermove", (e) => showPointAtClientX(e.clientX));
      hitRect.addEventListener("pointerleave", hideHover);

      svg.appendChild(hitRect);
      this.container.appendChild(svg);
    }
  }

  /**
   * Full-filled two-area stacked SVG timeline showing Anchored No-Growth Value vs.
   * Speculative Growth over time (either as 100% Share of Price or $ per Share).
   */
  class ValuationHistoryChart {
    constructor(containerEl, tooltipEl) {
      this.container = containerEl;
      this.tooltip = tooltipEl;
      this.items = [];
      this.mode = "percent"; // "percent" | "dollars"

      this._resizeObserver = new ResizeObserver(() => {
        if (this.items.length > 0) this.render(this.items, this.mode);
      });
      this._resizeObserver.observe(this.container);
    }

    clear() {
      this.items = [];
      this.container.innerHTML = "";
      this.tooltip.hidden = true;
    }

    render(items, mode) {
      this.items = items || [];
      this.mode = mode || this.mode || "percent";
      this.container.innerHTML = "";
      this.tooltip.hidden = true;

      if (this.items.length < 2) return;

      const rect = this.container.getBoundingClientRect();
      const width = Math.max(320, Math.floor(rect.width));
      const height = Math.max(240, Math.floor(rect.height));

      const pad = { top: 18, right: 20, bottom: 34, left: 54 };
      const plotW = width - pad.left - pad.right;
      const plotH = height - pad.top - pad.bottom;
      const baseY = pad.top + plotH;

      const n = this.items.length;
      const xOf = (idx) => pad.left + (idx / (n - 1)) * plotW;

      let yMax;
      let yTicks;
      if (this.mode === "percent") {
        yMax = 100;
        yTicks = [0, 25, 50, 75, 100];
      } else {
        const maxDollar = Math.max(
          ...this.items.map((d) => Math.max(d.price || 0, d.noGrowthValue || 0)),
          1
        );
        const scale = niceTicks(0, maxDollar * 1.08, 5);
        yMax = scale.max || maxDollar;
        yTicks = scale.ticks;
      }

      const yOf = (val) => pad.top + plotH - (val / (yMax || 1)) * plotH;

      const svg = el("svg", {
        viewBox: `0 0 ${width} ${height}`,
        role: "img",
        "aria-label": "Historical share of anchored no-growth value versus speculative growth",
      });

      const coords = this.items.map((item, idx) => {
        const x = xOf(idx);
        const b0Val = typeof item.b0 === "number" ? item.b0 : 0;
        if (this.mode === "percent") {
          const rawAnchoredPct = item.price > 0 ? (item.noGrowthValue / item.price) * 100 : 0;
          const anchoredClamped = Math.max(0, Math.min(100, rawAnchoredPct));
          const rawBookPct = item.price > 0 ? (b0Val / item.price) * 100 : 0;
          const bookClamped = Math.max(0, Math.min(anchoredClamped, rawBookPct));
          return {
            x,
            yBottom: baseY,
            yBook: yOf(bookClamped),
            ySplit: yOf(anchoredClamped),
            yTop: yOf(100),
            isDiscount: item.speculativeGrowthValue < 0,
            item,
          };
        }

        const priceVal = Math.max(0, item.price);
        const anchoredVal = Math.max(0, Math.min(priceVal, item.noGrowthValue));
        const bookVal = Math.max(0, Math.min(anchoredVal, b0Val));
        return {
          x,
          yBottom: baseY,
          yBook: yOf(bookVal),
          ySplit: yOf(anchoredVal),
          yTop: yOf(priceVal),
          yNgExact: yOf(Math.max(0, item.noGrowthValue)),
          isDiscount: item.speculativeGrowthValue < 0,
          item,
        };
      });

      // Layer 1 (Bottom): Book Value (B0) — dark slate/black
      const bookLine = coords
        .map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(2)},${c.yBook.toFixed(2)}`)
        .join(" ");
      const bookArea =
        `${bookLine} L${coords[n - 1].x.toFixed(2)},${baseY.toFixed(2)} ` +
        `L${coords[0].x.toFixed(2)},${baseY.toFixed(2)} Z`;

      // Layer 2 (Middle): No-Growth Residual Earnings (V0^NG - B0) — blue
      const splitLine = coords
        .map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(2)},${c.ySplit.toFixed(2)}`)
        .join(" ");
      const bookReverse = [...coords]
        .reverse()
        .map((c) => `L${c.x.toFixed(2)},${c.yBook.toFixed(2)}`)
        .join(" ");
      const reArea = `${splitLine} ${bookReverse} Z`;

      // Layer 3 (Top): Speculative Growth (P0 - V0^NG) — amber
      const topForward = coords
        .map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(2)},${c.yTop.toFixed(2)}`)
        .join(" ");
      const splitReverse = [...coords]
        .reverse()
        .map((c) => `L${c.x.toFixed(2)},${c.ySplit.toFixed(2)}`)
        .join(" ");
      const specArea = `${topForward} ${splitReverse} Z`;

      // Three full-filled contrasting areas matching the Market Price Decomposition bar
      svg.appendChild(
        el("path", {
          d: bookArea,
          fill: "#0f172a",
          "fill-opacity": "0.88",
        })
      );
      svg.appendChild(
        el("path", {
          d: reArea,
          fill: "#2563eb",
          "fill-opacity": "0.84",
        })
      );
      svg.appendChild(
        el("path", {
          d: specArea,
          fill: "#f59e0b",
          "fill-opacity": "0.80",
        })
      );

      // Crisp horizontal gridlines & Y-axis labels
      const gridGroup = el("g");
      for (const tick of yTicks) {
        const y = yOf(tick);
        gridGroup.appendChild(
          el("line", {
            x1: pad.left,
            y1: y,
            x2: width - pad.right,
            y2: y,
            stroke: tick === 50 && this.mode === "percent" ? "rgba(255,255,255,0.65)" : "rgba(15,23,42,0.12)",
            "stroke-width": tick === 50 && this.mode === "percent" ? "1.25" : "1",
            "stroke-dasharray": tick === 0 || tick === yMax ? "" : "3 3",
          })
        );
        const label =
          this.mode === "percent"
            ? `${tick}%`
            : tick >= 1000
            ? `$${(tick / 1000).toFixed(1)}k`
            : `$${tick.toFixed(0)}`;
        gridGroup.appendChild(
          el(
            "text",
            {
              x: pad.left - 10,
              y: y + 4,
              "text-anchor": "end",
              fill: "#64748b",
              "font-size": "11",
              "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace",
            },
            label
          )
        );
      }
      svg.appendChild(gridGroup);

      // Subtle white boundary between Book Value & No-Growth RE, plus crisp boundary before Speculative Growth
      svg.appendChild(
        el("path", {
          d: bookLine,
          fill: "none",
          stroke: "rgba(255,255,255,0.65)",
          "stroke-width": "1.25",
          "stroke-linejoin": "round",
        })
      );
      svg.appendChild(
        el("path", {
          d: splitLine,
          fill: "none",
          stroke: "#ffffff",
          "stroke-width": "2",
          "stroke-linejoin": "round",
        })
      );

      // In dollars mode, draw dark navy stock-price border along the top edge
      if (this.mode === "dollars") {
        svg.appendChild(
          el("path", {
            d: topForward,
            fill: "none",
            stroke: "#0f172a",
            "stroke-width": "2",
            "stroke-linejoin": "round",
          })
        );
      }

      // Subtle data point dots on boundary
      const dotsGroup = el("g");
      for (const c of coords) {
        dotsGroup.appendChild(
          el("circle", {
            cx: c.x.toFixed(2),
            cy: c.ySplit.toFixed(2),
            r: c.item.isCurrent ? "4.5" : "3",
            fill: c.isDiscount ? "#059669" : "#ffffff",
            stroke: c.isDiscount ? "#ffffff" : "#1d4ed8",
            "stroke-width": "1.75",
          })
        );
      }
      svg.appendChild(dotsGroup);

      // X-axis year labels (skip intermediate labels on very narrow screens)
      const maxLabels = Math.max(4, Math.floor(plotW / 58));
      const step = Math.max(1, Math.ceil(n / maxLabels));
      const xGroup = el("g");
      coords.forEach((c, idx) => {
        if (idx !== 0 && idx !== n - 1 && idx % step !== 0) return;
        const shortLbl = c.item.label.startsWith("FY20")
          ? `'${c.item.label.slice(4)}`
          : c.item.label;
        xGroup.appendChild(
          el(
            "text",
            {
              x: c.x.toFixed(2),
              y: height - 10,
              "text-anchor": "middle",
              fill: c.item.isCurrent ? "#0f172a" : "#64748b",
              "font-weight": c.item.isCurrent ? "700" : "500",
              "font-size": "11",
              "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace",
            },
            n <= 8 ? c.item.label : shortLbl
          )
        );
      });
      svg.appendChild(xGroup);

      // Interactive hover crosshair & focus marker
      const crosshair = el("line", {
        x1: 0,
        y1: pad.top,
        x2: 0,
        y2: baseY,
        stroke: "#0f172a",
        "stroke-width": "1.25",
        "stroke-dasharray": "3 3",
        visibility: "hidden",
      });
      const focusDot = el("circle", {
        cx: 0,
        cy: 0,
        r: "5.5",
        fill: "#0f172a",
        stroke: "#ffffff",
        "stroke-width": "2",
        visibility: "hidden",
      });
      svg.appendChild(crosshair);
      svg.appendChild(focusDot);

      const hitRect = el("rect", {
        x: pad.left,
        y: pad.top,
        width: plotW,
        height: plotH,
        fill: "transparent",
        style: "cursor: crosshair;",
      });

      const fmtUsd = (v, signed) => {
        const abs = Math.abs(v).toFixed(2);
        if (v < 0) return `-$${abs}`;
        return signed ? `+$${abs}` : `$${abs}`;
      };

      const showAtClientX = (clientX) => {
        const svgRect = svg.getBoundingClientRect();
        const relX = Math.max(pad.left, Math.min(width - pad.right, clientX - svgRect.left));

        let best = coords[0];
        let bestDist = Math.abs(coords[0].x - relX);
        for (let i = 1; i < coords.length; i++) {
          const dist = Math.abs(coords[i].x - relX);
          if (dist < bestDist) {
            best = coords[i];
            bestDist = dist;
          }
        }

        crosshair.setAttribute("x1", best.x.toFixed(2));
        crosshair.setAttribute("x2", best.x.toFixed(2));
        crosshair.setAttribute("visibility", "visible");

        focusDot.setAttribute("cx", best.x.toFixed(2));
        focusDot.setAttribute("cy", best.ySplit.toFixed(2));
        focusDot.setAttribute("visibility", "visible");

        const d = best.item;
        const b0 = typeof d.b0 === "number" ? d.b0 : 0;
        const reVal = d.noGrowthValue - b0;
        const b0Pct = d.price > 0 ? ((b0 / d.price) * 100).toFixed(1) : "0.0";
        const rePct = d.price > 0 ? ((reVal / d.price) * 100).toFixed(1) : "0.0";
        const specPct = d.price > 0 ? ((d.speculativeGrowthValue / d.price) * 100).toFixed(1) : "0.0";
        const gLabel =
          typeof d.impliedGrowthRate === "number"
            ? `${(d.impliedGrowthRate * 100).toFixed(2)}%`
            : "N/A";
        const basisLabel =
          d.basis === "realized"
            ? "Realized 10-K earnings"
            : d.basis === "mixed"
            ? "1Y realized + 1Y consensus"
            : "Live forward consensus";

        this.tooltip.innerHTML =
          `<div class="tt-date">${d.label} &middot; ${d.date} (${basisLabel})</div>` +
          `<div class="tt-pb">Price ${fmtUsd(d.price)}</div>` +
          `<div class="tt-sub"><span style="color:#94a3b8">&#9632;</span> Book Value (B<sub>0</sub>): ${fmtUsd(b0)} (${b0Pct}%)</div>` +
          `<div class="tt-sub"><span style="color:#60a5fa">&#9632;</span> No-Growth RE: ${fmtUsd(reVal)} (${rePct}%) &middot; V<sub>0</sub><sup>NG</sup> ${fmtUsd(d.noGrowthValue)}</div>` +
          `<div class="tt-sub"><span style="color:#fbbf24">&#9632;</span> ${
            d.speculativeGrowthValue < 0 ? "Discount" : "Speculative"
          }: ${fmtUsd(d.speculativeGrowthValue, true)} (${specPct}%)</div>` +
          `<div class="tt-sub">Implied g: <strong>${gLabel}</strong></div>`;
        this.tooltip.hidden = false;

        const stageRect = this.container.parentElement.getBoundingClientRect();
        const ttW = this.tooltip.offsetWidth;
        const ttH = this.tooltip.offsetHeight;
        let left = best.x + 20;
        if (left + ttW > stageRect.width - 12) {
          left = best.x - ttW - 14;
        }
        let top = Math.min(best.ySplit, stageRect.height - ttH - 12);
        top = Math.max(10, top - ttH / 3);
        this.tooltip.style.left = `${Math.max(10, left)}px`;
        this.tooltip.style.top = `${top}px`;
      };

      const hideHover = () => {
        crosshair.setAttribute("visibility", "hidden");
        focusDot.setAttribute("visibility", "hidden");
        this.tooltip.hidden = true;
      };

      hitRect.addEventListener("pointermove", (e) => showAtClientX(e.clientX));
      hitRect.addEventListener("pointerleave", hideHover);

      svg.appendChild(hitRect);
      this.container.appendChild(svg);
    }
  }

  window.PBLineChart = PBLineChart;
  window.ValuationHistoryChart = ValuationHistoryChart;
})();
