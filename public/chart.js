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

  window.PBLineChart = PBLineChart;
})();
