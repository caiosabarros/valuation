"""Stephen Penman — *Accounting for Value* (Chapter 3) Residual Earnings Valuation Engine.

Pure, provider-agnostic implementation of Chapter 3 ("Challenging Market Prices"):
  - Anchors valuation on Book Value Per Share (B0) and 2-year forward forecasts (EPS1, DPS1, EPS2, DPS2).
  - Projects Book Value via clean-surplus accounting: B_t = B_{t-1} + EPS_t - DPS_t.
  - Computes Residual Earnings: RE_t = EPS_t - r * B_{t-1}.
  - Computes No-Growth Valuation (g = 0 beyond Year 2):
        V0_ng = B0 + RE1/(1+r) + RE2/(1+r)^2 + RE2/(r*(1+r)^2)
              = B0 + RE1/(1+r) + RE2/(r*(1+r))
  - Isolates Value of Speculative Growth = P0 - V0_ng.
  - Reverse-engineers the market's Implied Residual Earnings Growth Rate (g):
        P0 = B0 + RE1/(1+r) + RE2 / ((r - g) * (1 + r))
        => g = r - RE2 / ((P0 - B0 - RE1/(1+r)) * (1 + r))
"""

from __future__ import annotations

from typing import Any

from .base import ValuationInputs


def _r2(val: float | None) -> float | None:
    return round(val, 2) if val is not None else None


def _r4(val: float | None) -> float | None:
    return round(val, 4) if val is not None else None


def calculate_penman_ch3(
    current_price: float,
    b0: float,
    eps1: float,
    dps1: float,
    eps2: float,
    dps2: float,
    required_return: float = 0.10,
) -> dict[str, Any]:
    """Run Penman Chapter 3 residual earnings & reverse-engineering math."""
    r = required_return
    if r <= 0 or r >= 1:
        raise ValueError("Required return 'r' must be between 0 and 1 (e.g. 0.10 for 10%).")

    # Clean-surplus book value projections
    b1 = b0 + eps1 - dps1
    b2 = b1 + eps2 - dps2

    # Capital charges & Residual Earnings
    charge1 = r * b0
    charge2 = r * b1
    re1 = eps1 - charge1
    re2 = eps2 - charge2

    roce1 = (eps1 / b0) if b0 > 0 else None
    roce2 = (eps2 / b1) if b1 > 0 else None

    # Present values
    pv_re1 = re1 / (1.0 + r)
    pv_re2 = re2 / ((1.0 + r) ** 2)
    pv_cv_nogrowth = re2 / (r * ((1.0 + r) ** 2))

    # No-growth fundamental value (g = 0 after Year 2)
    no_growth_value = b0 + pv_re1 + pv_re2 + pv_cv_nogrowth

    # Speculative growth embedded in market price
    speculative_growth_value = current_price - no_growth_value
    speculative_growth_pct = (
        speculative_growth_value / current_price if current_price > 0 else None
    )

    # Reverse-engineer implied perpetual growth rate (g) in residual earnings after Year 2
    # From: P0 = B0 + RE1/(1+r) + RE2 / ((r - g)*(1 + r))
    remainder_after_y1 = current_price - b0 - pv_re1
    implied_g: float | None = None
    implied_g_note: str | None = None

    if re2 <= 0:
        implied_g_note = (
            "Year 2 residual earnings are non-positive (EPS2 <= r * B1), so a standard "
            "perpetual residual-earnings growth rate g is not meaningful."
        )
    elif remainder_after_y1 <= 0:
        implied_g_note = (
            "Market price is below Book Value plus PV(RE1), implying negative future "
            "residual earnings rather than positive perpetual growth."
        )
    else:
        implied_g = r - (re2 / (remainder_after_y1 * (1.0 + r)))

    # Project implied Years 3-5 RE path if g is defined
    implied_re_path: list[dict[str, Any]] = []
    if implied_g is not None:
        prev_re = re2
        for step in (3, 4, 5):
            next_re = prev_re * (1.0 + implied_g)
            implied_re_path.append({"yearOffset": step, "re": round(next_re, 2)})
            prev_re = next_re

    return {
        "requiredReturn": _r4(r),
        "currentPrice": _r2(current_price),
        "bookValueAnchor": _r2(b0),
        "noGrowthValue": _r2(no_growth_value),
        "speculativeGrowthValue": _r2(speculative_growth_value),
        "speculativeGrowthPct": _r4(speculative_growth_pct),
        "impliedGrowthRate": _r4(implied_g),
        "impliedGrowthNote": implied_g_note,
        "breakdown": {
            "b0": _r2(b0),
            "pvRe1": _r2(pv_re1),
            "pvRe2": _r2(pv_re2),
            "pvContinuingNoGrowth": _r2(pv_cv_nogrowth),
            "pvTotalResidualEarningsNoGrowth": _r2(pv_re1 + pv_re2 + pv_cv_nogrowth),
            "noGrowthValue": _r2(no_growth_value),
            "speculativeGrowthValue": _r2(speculative_growth_value),
            "currentPrice": _r2(current_price),
        },
        "projectedYears": [
            {
                "yearOffset": 1,
                "openingBps": _r2(b0),
                "eps": _r2(eps1),
                "dps": _r2(dps1),
                "closingBps": _r2(b1),
                "roce": _r4(roce1),
                "capitalCharge": _r2(charge1),
                "residualEarnings": _r2(re1),
                "pvResidualEarnings": _r2(pv_re1),
            },
            {
                "yearOffset": 2,
                "openingBps": _r2(b1),
                "eps": _r2(eps2),
                "dps": _r2(dps2),
                "closingBps": _r2(b2),
                "roce": _r4(roce2),
                "capitalCharge": _r2(charge2),
                "residualEarnings": _r2(re2),
                "pvResidualEarnings": _r2(pv_re2),
            },
        ],
        "impliedRePath": implied_re_path,
    }


def build_penman_report(
    inputs: ValuationInputs,
    required_return: float = 0.10,
) -> dict[str, Any]:
    """Assemble full API payload: historical data, forecasts, valuation & r-sensitivity table."""
    if len(inputs.forecasts) < 2:
        raise ValueError(
            f"At least 2 forward forecast years are required for Penman Chapter 3 valuation "
            f"(got {len(inputs.forecasts)} for {inputs.symbol})."
        )

    f1, f2 = inputs.forecasts[0], inputs.forecasts[1]
    valuation = calculate_penman_ch3(
        current_price=inputs.current_price,
        b0=inputs.anchor_bps,
        eps1=f1.eps,
        dps1=f1.dps,
        eps2=f2.eps,
        dps2=f2.dps,
        required_return=required_return,
    )

    # Enrich historical years with historical ROCE where prior-year BPS is available
    hist_dicts = inputs.to_dict()["historical"]
    for idx, row in enumerate(hist_dicts):
        prev_bps = hist_dicts[idx - 1]["bps"] if idx > 0 else None
        eps_val = row.get("eps")
        if prev_bps and prev_bps > 0 and eps_val is not None:
            row["roce"] = round(eps_val / prev_bps, 4)
        else:
            row["roce"] = None

    # Sensitivity across standard equity required returns (8% to 12%)
    sensitivity_rates = [0.08, 0.09, 0.10, 0.11, 0.12]
    if round(required_return, 4) not in sensitivity_rates:
        sensitivity_rates = sorted(set(sensitivity_rates + [round(required_return, 4)]))

    sensitivity = []
    for rate in sensitivity_rates:
        res = calculate_penman_ch3(
            current_price=inputs.current_price,
            b0=inputs.anchor_bps,
            eps1=f1.eps,
            dps1=f1.dps,
            eps2=f2.eps,
            dps2=f2.dps,
            required_return=rate,
        )
        sensitivity.append(
            {
                "requiredReturn": res["requiredReturn"],
                "noGrowthValue": res["noGrowthValue"],
                "speculativeGrowthValue": res["speculativeGrowthValue"],
                "speculativeGrowthPct": res["speculativeGrowthPct"],
                "impliedGrowthRate": res["impliedGrowthRate"],
            }
        )

    # Compute 10-year historical Penman decomposition timeline (anchored vs. speculative share over time)
    historical_decomposition: list[dict[str, Any]] = []
    for pt in inputs.historical_timeline:
        pt_val = calculate_penman_ch3(
            current_price=pt.price,
            b0=pt.b0,
            eps1=pt.eps1,
            dps1=pt.dps1,
            eps2=pt.eps2,
            dps2=pt.dps2,
            required_return=required_return,
        )
        ng_pct = (pt_val["noGrowthValue"] / pt.price) if pt.price > 0 else None
        historical_decomposition.append(
            {
                "label": pt.label,
                "date": pt.date,
                "price": _r2(pt.price),
                "b0": _r2(pt.b0),
                "noGrowthValue": pt_val["noGrowthValue"],
                "noGrowthPct": _r4(ng_pct),
                "speculativeGrowthValue": pt_val["speculativeGrowthValue"],
                "speculativeGrowthPct": pt_val["speculativeGrowthPct"],
                "impliedGrowthRate": pt_val["impliedGrowthRate"],
                "isCurrent": pt.is_current,
                "basis": pt.basis,
            }
        )

    payload = inputs.to_dict()
    payload["historical"] = hist_dicts
    payload["valuation"] = valuation
    payload["sensitivity"] = sensitivity
    payload["historicalDecomposition"] = historical_decomposition
    return payload
