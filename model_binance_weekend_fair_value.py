#!/usr/bin/env python3
"""
Model Binance XAUUSDT fair value during stale-index windows.

Core idea:
    fair_mark = shadow_live_ref + baseline_basis - remaining_funding_drag

Where:
    - shadow_live_ref is an equal-weight basket of active-hours-mapped 24/7 gold
      proxies (Binance PAXGUSDT, Bybit XAUTUSDT, Bybit PAXGUSDT)
    - baseline_basis is the normal active-hours spread between XAUUSDT mark and
      that shadow basket
    - remaining_funding_drag is the future funding longs still have to pay
      before the Binance XAUUSDT index unfreezes/re-syncs

This script does not fit structural parameters from sparse weekend history.
Instead it uses fixed exchange-mechanics assumptions and validates the resulting
fair-value curve on the local archived sample.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).parent
RAW_DIR = PROJECT_ROOT / "data" / "raw"
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed" / "binance_weekend_fair_value"


@dataclass(frozen=True)
class XAUWeekendModelConfig:
    symbol: str = "XAUUSDT"
    proxy_symbol: str = "PAXGUSDT"
    shadow_reference_mode: str = "equal_weight_mapped_proxy_basket"
    baseline_method: str = "trimmed_mean_72h"
    funding_interval_hours: int = 4
    interest_rate_per_interval: float = 0.0
    clamp_band_8h: float = 0.0005  # 5 bps
    funding_cap_per_interval: float = 0.005  # 50 bps
    funding_floor_per_interval: float = -0.005
    max_mark_deviation_from_index: float = 0.03  # ±3%
    baseline_lookback_hours: int = 72
    weekend_start_hour_utc: int = 22  # repo convention
    weekend_end_hour_utc: int = 22
    interpolation: str = "linear"


@dataclass(frozen=True)
class ShadowReferenceCalibration:
    binance_paxg_alpha: float
    binance_paxg_beta: float
    bybit_xaut_alpha: float
    bybit_xaut_beta: float
    bybit_paxg_alpha: float
    bybit_paxg_beta: float
    sample_count: int


def load_mark_index(symbol: str) -> pd.DataFrame:
    path = RAW_DIR / f"binance_{symbol}_mark_index.csv"
    df = pd.read_csv(path)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    for col in ("mark_price", "index_price", "premium"):
        df[col] = df[col].astype(float)
    return df.sort_values("timestamp").drop_duplicates("timestamp")


def load_bybit_close(symbol: str) -> pd.DataFrame:
    path = RAW_DIR / f"bybit_{symbol}_klines.csv"
    df = pd.read_csv(path)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = df[col].astype(float)
    return df.sort_values("timestamp").drop_duplicates("timestamp")


def load_funding(symbol: str) -> pd.DataFrame:
    path = RAW_DIR / f"binance_{symbol}_funding.csv"
    df = pd.read_csv(path)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df["funding_rate"] = df["funding_rate"].astype(float)
    if "funding_interval_hours" in df.columns:
        df["funding_interval_hours"] = df["funding_interval_hours"].astype(float)
    else:
        df["funding_interval_hours"] = 4.0
    if "funding_apr" not in df.columns:
        df["funding_apr"] = df["funding_rate"] * (24 / df["funding_interval_hours"]) * 365 * 100
    else:
        df["funding_apr"] = df["funding_apr"].astype(float)
    return df.sort_values("timestamp").drop_duplicates("timestamp")


def is_repo_weekend_gap(timestamp: pd.Timestamp, cfg: XAUWeekendModelConfig) -> bool:
    wd = timestamp.weekday()
    hour = timestamp.hour
    if wd == 4 and hour >= cfg.weekend_start_hour_utc:
        return True
    if wd == 5:
        return True
    if wd == 6 and hour < cfg.weekend_end_hour_utc:
        return True
    return False


def stale_index_windows(
    xau_df: pd.DataFrame,
    cfg: XAUWeekendModelConfig,
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    start = xau_df["timestamp"].min().normalize()
    end = xau_df["timestamp"].max().normalize()
    windows: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    current = start
    while current <= end:
        if current.weekday() == 4:
            window_start = current + pd.Timedelta(hours=cfg.weekend_start_hour_utc)
            window_end = window_start + pd.Timedelta(days=2)
            if window_start >= xau_df["timestamp"].min() and window_end <= xau_df["timestamp"].max():
                windows.append((window_start, window_end))
            current += pd.Timedelta(days=7)
        else:
            current += pd.Timedelta(days=1)
    return windows


def build_proxy_panel(
    xau_df: pd.DataFrame,
    cfg: XAUWeekendModelConfig,
) -> pd.DataFrame:
    binance_paxg = load_mark_index(cfg.proxy_symbol)[["timestamp", "index_price"]].rename(
        columns={"index_price": "binance_paxg_index"}
    )
    bybit_xaut = load_bybit_close("XAUTUSDT")[["timestamp", "close"]].rename(
        columns={"close": "bybit_xaut_close"}
    )
    bybit_paxg = load_bybit_close("PAXGUSDT")[["timestamp", "close"]].rename(
        columns={"close": "bybit_paxg_close"}
    )

    merged = xau_df.rename(
        columns={"mark_price": "xau_mark", "index_price": "xau_index", "premium": "xau_premium"}
    )[["timestamp", "xau_mark", "xau_index", "xau_premium"]]
    merged = merged.merge(binance_paxg, on="timestamp", how="inner")
    merged = merged.merge(bybit_xaut, on="timestamp", how="inner")
    merged = merged.merge(bybit_paxg, on="timestamp", how="inner")
    return merged.sort_values("timestamp")


def active_overlap_frame(
    proxy_panel: pd.DataFrame,
    cfg: XAUWeekendModelConfig,
) -> pd.DataFrame:
    return proxy_panel[~proxy_panel["timestamp"].map(lambda ts: is_repo_weekend_gap(ts, cfg))].copy()


def estimate_shadow_reference_calibration(active_df: pd.DataFrame) -> ShadowReferenceCalibration:
    if active_df.empty:
        return ShadowReferenceCalibration(
            binance_paxg_alpha=0.0,
            binance_paxg_beta=1.0,
            bybit_xaut_alpha=0.0,
            bybit_xaut_beta=1.0,
            bybit_paxg_alpha=0.0,
            bybit_paxg_beta=1.0,
            sample_count=0,
        )

    mappings: dict[str, tuple[float, float]] = {}
    for feature in ("binance_paxg_index", "bybit_xaut_close", "bybit_paxg_close"):
        design = np.column_stack([np.ones(len(active_df)), active_df[feature].to_numpy(dtype=float)])
        alpha, beta = np.linalg.lstsq(design, active_df["xau_index"].to_numpy(dtype=float), rcond=None)[0]
        mappings[feature] = (float(alpha), float(beta))

    return ShadowReferenceCalibration(
        binance_paxg_alpha=mappings["binance_paxg_index"][0],
        binance_paxg_beta=mappings["binance_paxg_index"][1],
        bybit_xaut_alpha=mappings["bybit_xaut_close"][0],
        bybit_xaut_beta=mappings["bybit_xaut_close"][1],
        bybit_paxg_alpha=mappings["bybit_paxg_close"][0],
        bybit_paxg_beta=mappings["bybit_paxg_close"][1],
        sample_count=int(len(active_df)),
    )


def mapped_shadow_components(row: pd.Series, calibration: ShadowReferenceCalibration) -> dict[str, float]:
    return {
        "binance_paxg": calibration.binance_paxg_alpha + calibration.binance_paxg_beta * float(row["binance_paxg_index"]),
        "bybit_xaut": calibration.bybit_xaut_alpha + calibration.bybit_xaut_beta * float(row["bybit_xaut_close"]),
        "bybit_paxg": calibration.bybit_paxg_alpha + calibration.bybit_paxg_beta * float(row["bybit_paxg_close"]),
    }


def mapped_shadow_level(row: pd.Series, calibration: ShadowReferenceCalibration) -> float:
    components = mapped_shadow_components(row, calibration)
    return float(np.mean(list(components.values())))


def funding_rate_from_premium(
    premium_frac: float,
    cfg: XAUWeekendModelConfig,
) -> float:
    """
    Approximate XAUUSDT funding from the premium-index mechanics.

    We use the post-2025 Binance funding-rule form surfaced in the official docs:
        F = [P + clamp(I - P, -0.05%, +0.05%)] / (8 / N)

    For XAUUSDT:
        - funding interval N = 4h
        - interest term I = 0
        - cap/floor = ±0.50% per interval

    This creates a dead zone around zero premium and a piecewise-linear funding
    function outside that zone.
    """
    clamp_term = np.clip(
        cfg.interest_rate_per_interval - premium_frac,
        -cfg.clamp_band_8h,
        cfg.clamp_band_8h,
    )
    interval_scaler = 8.0 / cfg.funding_interval_hours
    raw_rate = (premium_frac + clamp_term) / interval_scaler
    return float(np.clip(raw_rate, cfg.funding_floor_per_interval, cfg.funding_cap_per_interval))


def solve_previous_spread(
    next_spread_frac: float,
    cfg: XAUWeekendModelConfig,
) -> float:
    """
    Solve spread_now + funding(spread_now) = spread_next.

    This is the discrete fair-value recursion: a long should not earn a free
    mark-to-market gain net of the funding it still owes before the reference
    unfreezes.
    """
    low = -cfg.max_mark_deviation_from_index
    high = cfg.max_mark_deviation_from_index

    def objective(x: float) -> float:
        return x + funding_rate_from_premium(x, cfg) - next_spread_frac

    low_val = objective(low)
    high_val = objective(high)

    if low_val == 0:
        return low
    if high_val == 0:
        return high
    if low_val * high_val > 0:
        # Fall back to clipping if the fair value lands outside the modeled band.
        return float(np.clip(next_spread_frac, low, high))

    for _ in range(80):
        mid = 0.5 * (low + high)
        mid_val = objective(mid)
        if abs(mid_val) < 1e-10:
            return mid
        if low_val * mid_val <= 0:
            high = mid
            high_val = mid_val
        else:
            low = mid
            low_val = mid_val
    return 0.5 * (low + high)


def build_weekend_schedule(
    window_start: pd.Timestamp,
    window_end: pd.Timestamp,
    cfg: XAUWeekendModelConfig,
) -> list[pd.Timestamp]:
    schedule = []
    current = window_start
    while current < window_end:
        schedule.append(current)
        current += pd.Timedelta(hours=cfg.funding_interval_hours)
    if not schedule or schedule[-1] != window_end:
        schedule.append(window_end)
    return schedule


def estimate_baseline_spread(
    active_df: pd.DataFrame,
    event_start: pd.Timestamp,
    cfg: XAUWeekendModelConfig,
    calibration: ShadowReferenceCalibration,
) -> float:
    lookback_start = event_start - pd.Timedelta(hours=max(cfg.baseline_lookback_hours, 72))
    sample = active_df[
        (active_df["timestamp"] >= lookback_start)
        & (active_df["timestamp"] < event_start)
    ].copy()
    if sample.empty:
        return 0.0
    sample["shadow_index"] = sample.apply(lambda row: mapped_shadow_level(row, calibration), axis=1)
    sample["spread_px"] = sample["xau_mark"] - sample["shadow_index"]
    recent = sample[sample["timestamp"] >= sample["timestamp"].max() - pd.Timedelta(hours=72)].copy()
    if recent.empty:
        recent = sample
    q_low, q_high = recent["spread_px"].quantile([0.1, 0.9])
    trimmed = recent[(recent["spread_px"] >= q_low) & (recent["spread_px"] <= q_high)].copy()
    if trimmed.empty:
        trimmed = recent
    return float(trimmed["spread_px"].mean())


def forward_fill_series_at(
    df: pd.DataFrame,
    ts: pd.Timestamp,
    column: str,
) -> float | None:
    series = df.set_index("timestamp")[column]
    values = series.reindex([ts], method="ffill")
    if values.empty or pd.isna(values.iloc[0]):
        return None
    return float(values.iloc[0])


def forward_fill_row_at(df: pd.DataFrame, ts: pd.Timestamp) -> pd.Series | None:
    eligible = df[df["timestamp"] <= ts]
    if eligible.empty:
        return None
    return eligible.iloc[-1]


def forward_fill_row_at_with_max_age(
    df: pd.DataFrame,
    ts: pd.Timestamp,
    max_age_hours: float,
) -> pd.Series | None:
    row = forward_fill_row_at(df, ts)
    if row is None:
        return None
    age_hours = (ts - row["timestamp"]).total_seconds() / 3600
    if age_hours > max_age_hours:
        return None
    return row


def historical_fair_curve(
    xau_df: pd.DataFrame,
    proxy_panel: pd.DataFrame,
    funding_df: pd.DataFrame,
    cfg: XAUWeekendModelConfig,
    calibration: ShadowReferenceCalibration,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    _ = funding_df
    active_df = active_overlap_frame(proxy_panel, cfg)

    curve_rows: list[dict] = []
    summary_rows: list[dict] = []

    for event_start, event_end in stale_index_windows(xau_df, cfg):
        if event_end > proxy_panel["timestamp"].max():
            continue
        x_window = xau_df[(xau_df["timestamp"] >= event_start) & (xau_df["timestamp"] <= event_end)].copy()
        if x_window.empty:
            continue

        baseline_spread = estimate_baseline_spread(active_df, event_start, cfg, calibration)
        stale_index = float(x_window.iloc[0]["index_price"])
        schedule = build_weekend_schedule(event_start, event_end, cfg)

        target_spreads: dict[pd.Timestamp, float] = {}
        fair_spreads: dict[pd.Timestamp, float] = {}
        shadow_refs: dict[pd.Timestamp, float] = {}
        shadow_components_by_ts: dict[pd.Timestamp, dict[str, float]] = {}

        for ts in schedule:
            proxy_row = forward_fill_row_at_with_max_age(proxy_panel, ts, max_age_hours=2.0)
            if proxy_row is None:
                continue
            shadow_idx = mapped_shadow_level(proxy_row, calibration)
            target_mark = shadow_idx + baseline_spread
            target_spread_frac = (target_mark - stale_index) / stale_index
            target_spreads[ts] = float(np.clip(target_spread_frac, -cfg.max_mark_deviation_from_index, cfg.max_mark_deviation_from_index))
            shadow_refs[ts] = shadow_idx
            shadow_components_by_ts[ts] = mapped_shadow_components(proxy_row, calibration)

        if len(target_spreads) < 2:
            continue

        ordered_times = sorted(target_spreads)
        fair_spreads[ordered_times[-1]] = target_spreads[ordered_times[-1]]

        for ts in reversed(ordered_times[:-1]):
            next_ts = ordered_times[ordered_times.index(ts) + 1]
            next_spread = fair_spreads[next_ts]
            fair_spreads[ts] = solve_previous_spread(next_spread, cfg)

        # Build an hourly curve by interpolating between funding anchors.
        for idx, anchor_ts in enumerate(ordered_times[:-1]):
            next_ts = ordered_times[idx + 1]
            anchor_spread = fair_spreads[anchor_ts]
            next_spread = fair_spreads[next_ts]

            span = x_window[(x_window["timestamp"] >= anchor_ts) & (x_window["timestamp"] < next_ts)].copy()
            for _, row in span.iterrows():
                frac = 0.0
                total_seconds = (next_ts - anchor_ts).total_seconds()
                if total_seconds > 0:
                    frac = (row["timestamp"] - anchor_ts).total_seconds() / total_seconds
                fair_spread = anchor_spread + (next_spread - anchor_spread) * frac
                fair_mark = stale_index * (1 + fair_spread)
                target_mark = stale_index * (1 + target_spreads[anchor_ts])
                actual_mark = float(row["mark_price"])
                actual_spread = (actual_mark - stale_index) / stale_index
                row_proxy = forward_fill_row_at_with_max_age(proxy_panel, row["timestamp"], max_age_hours=2.0)

                curve_rows.append(
                    {
                        "event_start": event_start,
                        "timestamp": row["timestamp"],
                        "stale_index": stale_index,
                        "shadow_reference": shadow_refs[anchor_ts] + (shadow_refs[next_ts] - shadow_refs[anchor_ts]) * frac,
                        "actual_mark": actual_mark,
                        "fair_mark": fair_mark,
                        "target_mark": target_mark,
                        "actual_spread_bps": actual_spread * 10000,
                        "fair_spread_bps": fair_spread * 10000,
                        "target_spread_bps": target_spreads[anchor_ts] * 10000,
                        "baseline_spread_px": baseline_spread,
                        "shadow_component_binance_paxg": shadow_components_by_ts[anchor_ts]["binance_paxg"],
                        "shadow_component_bybit_xaut": shadow_components_by_ts[anchor_ts]["bybit_xaut"],
                        "shadow_component_bybit_paxg": shadow_components_by_ts[anchor_ts]["bybit_paxg"],
                        "shadow_reference_mode": cfg.shadow_reference_mode,
                        "binance_paxg_index": float(row_proxy["binance_paxg_index"]) if row_proxy is not None else np.nan,
                        "bybit_xaut_close": float(row_proxy["bybit_xaut_close"]) if row_proxy is not None else np.nan,
                        "bybit_paxg_close": float(row_proxy["bybit_paxg_close"]) if row_proxy is not None else np.nan,
                    }
                )

        # Include the terminal event-end point.
        terminal_row = x_window[x_window["timestamp"] == ordered_times[-1]]
        if not terminal_row.empty:
            row = terminal_row.iloc[-1]
            terminal_spread = fair_spreads[ordered_times[-1]]
            curve_rows.append(
                {
                    "event_start": event_start,
                    "timestamp": row["timestamp"],
                    "stale_index": stale_index,
                    "shadow_reference": shadow_refs[ordered_times[-1]],
                    "actual_mark": float(row["mark_price"]),
                    "fair_mark": stale_index * (1 + terminal_spread),
                    "target_mark": stale_index * (1 + target_spreads[ordered_times[-1]]),
                    "actual_spread_bps": (float(row["mark_price"]) - stale_index) / stale_index * 10000,
                    "fair_spread_bps": terminal_spread * 10000,
                    "target_spread_bps": target_spreads[ordered_times[-1]] * 10000,
                    "baseline_spread_px": baseline_spread,
                    "shadow_component_binance_paxg": shadow_components_by_ts[ordered_times[-1]]["binance_paxg"],
                    "shadow_component_bybit_xaut": shadow_components_by_ts[ordered_times[-1]]["bybit_xaut"],
                    "shadow_component_bybit_paxg": shadow_components_by_ts[ordered_times[-1]]["bybit_paxg"],
                    "shadow_reference_mode": cfg.shadow_reference_mode,
                    "binance_paxg_index": float(forward_fill_row_at_with_max_age(proxy_panel, row["timestamp"], 2.0)["binance_paxg_index"]),
                    "bybit_xaut_close": float(forward_fill_row_at_with_max_age(proxy_panel, row["timestamp"], 2.0)["bybit_xaut_close"]),
                    "bybit_paxg_close": float(forward_fill_row_at_with_max_age(proxy_panel, row["timestamp"], 2.0)["bybit_paxg_close"]),
                }
            )

        event_curve = pd.DataFrame([r for r in curve_rows if r["event_start"] == event_start])
        if not event_curve.empty:
            summary_rows.append(
                {
                    "event_start": event_start,
                    "event_end": event_end,
                    "baseline_spread_px": baseline_spread,
                    "stale_index": stale_index,
                    "mean_actual_spread_bps": event_curve["actual_spread_bps"].mean(),
                    "mean_fair_spread_bps": event_curve["fair_spread_bps"].mean(),
                    "mae_bps": (event_curve["actual_spread_bps"] - event_curve["fair_spread_bps"]).abs().mean(),
                    "terminal_actual_spread_bps": event_curve.iloc[-1]["actual_spread_bps"],
                    "terminal_fair_spread_bps": event_curve.iloc[-1]["fair_spread_bps"],
                    "shadow_reference_mode": cfg.shadow_reference_mode,
                    "binance_paxg_alpha": calibration.binance_paxg_alpha,
                    "binance_paxg_beta": calibration.binance_paxg_beta,
                    "bybit_xaut_alpha": calibration.bybit_xaut_alpha,
                    "bybit_xaut_beta": calibration.bybit_xaut_beta,
                    "bybit_paxg_alpha": calibration.bybit_paxg_alpha,
                    "bybit_paxg_beta": calibration.bybit_paxg_beta,
                }
            )

    return pd.DataFrame(curve_rows), pd.DataFrame(summary_rows)


def event_window_for_timestamp(
    timestamp: pd.Timestamp,
    cfg: XAUWeekendModelConfig,
) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    if not is_repo_weekend_gap(timestamp, cfg):
        return None
    days_since_friday = (timestamp.weekday() - 4) % 7
    start_day = timestamp.normalize() - pd.Timedelta(days=days_since_friday)
    event_start = start_day + pd.Timedelta(hours=cfg.weekend_start_hour_utc)
    if timestamp < event_start:
        event_start -= pd.Timedelta(days=7)
    event_end = event_start + pd.Timedelta(days=2)
    return event_start, event_end


def current_snapshot(
    xau_df: pd.DataFrame,
    proxy_panel: pd.DataFrame,
    cfg: XAUWeekendModelConfig,
    calibration: ShadowReferenceCalibration,
) -> pd.DataFrame:
    latest_supported_ts = min(xau_df["timestamp"].max(), proxy_panel["timestamp"].max())
    latest_xau = xau_df[xau_df["timestamp"] <= latest_supported_ts].iloc[-1]
    latest_proxy = forward_fill_row_at_with_max_age(proxy_panel, latest_xau["timestamp"], max_age_hours=2.0)
    if latest_proxy is None:
        raise ValueError("No proxy panel row available at the latest XAU timestamp.")

    current_ts = latest_xau["timestamp"]
    event_active = is_repo_weekend_gap(current_ts, cfg)
    stale_index = float(latest_xau["index_price"])
    active_df = active_overlap_frame(proxy_panel, cfg)
    baseline_spread = estimate_baseline_spread(active_df, current_ts, cfg, calibration)

    if event_active:
        _, event_end = event_window_for_timestamp(current_ts, cfg)
        schedule = build_weekend_schedule(current_ts.floor(f"{cfg.funding_interval_hours}h"), event_end, cfg)
    else:
        schedule = [current_ts.floor(f"{cfg.funding_interval_hours}h"), current_ts]
    shadow_reference = mapped_shadow_level(latest_proxy, calibration)

    target_mark = shadow_reference + baseline_spread
    target_spread_frac = np.clip((target_mark - stale_index) / stale_index, -cfg.max_mark_deviation_from_index, cfg.max_mark_deviation_from_index)

    fair_spread_frac = target_spread_frac
    if event_active and len(schedule) > 1:
        for _ in range(len(schedule) - 1):
            fair_spread_frac = solve_previous_spread(fair_spread_frac, cfg)

    fair_mark = stale_index * (1 + fair_spread_frac)
    actual_mark = float(latest_xau["mark_price"])

    return pd.DataFrame(
        [
            {
                "timestamp": current_ts,
                "event_active": event_active,
                "actual_mark": actual_mark,
                "stale_index": stale_index,
                "shadow_reference": shadow_reference,
                "binance_paxg_index": float(latest_proxy["binance_paxg_index"]),
                "bybit_xaut_close": float(latest_proxy["bybit_xaut_close"]),
                "bybit_paxg_close": float(latest_proxy["bybit_paxg_close"]),
                "shadow_component_binance_paxg": calibration.binance_paxg_alpha + calibration.binance_paxg_beta * float(latest_proxy["binance_paxg_index"]),
                "shadow_component_bybit_xaut": calibration.bybit_xaut_alpha + calibration.bybit_xaut_beta * float(latest_proxy["bybit_xaut_close"]),
                "shadow_component_bybit_paxg": calibration.bybit_paxg_alpha + calibration.bybit_paxg_beta * float(latest_proxy["bybit_paxg_close"]),
                "baseline_spread_px": baseline_spread,
                "fair_mark": fair_mark,
                "fair_target_reopen_mark": target_mark,
                "shadow_reference_mode": cfg.shadow_reference_mode,
                "binance_paxg_alpha": calibration.binance_paxg_alpha,
                "binance_paxg_beta": calibration.binance_paxg_beta,
                "bybit_xaut_alpha": calibration.bybit_xaut_alpha,
                "bybit_xaut_beta": calibration.bybit_xaut_beta,
                "bybit_paxg_alpha": calibration.bybit_paxg_alpha,
                "bybit_paxg_beta": calibration.bybit_paxg_beta,
                "actual_minus_fair_bps": (actual_mark - fair_mark) / stale_index * 10000,
                "fair_minus_target_bps": (fair_mark - target_mark) / stale_index * 10000,
            }
        ]
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Model Binance XAUUSDT stale-index fair value.")
    parser.add_argument(
        "--print-tail",
        type=int,
        default=8,
        help="How many rows of the historical fair-value curve to print.",
    )
    args = parser.parse_args()

    cfg = XAUWeekendModelConfig()
    xau_df = load_mark_index(cfg.symbol)
    proxy_panel = build_proxy_panel(xau_df, cfg)
    funding_df = load_funding(cfg.symbol)
    active_df = active_overlap_frame(proxy_panel, cfg)
    calibration = estimate_shadow_reference_calibration(active_df)

    curve_df, summary_df = historical_fair_curve(xau_df, proxy_panel, funding_df, cfg, calibration)
    current_df = current_snapshot(xau_df, proxy_panel, cfg, calibration)

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    curve_path = PROCESSED_DIR / "xauusdt_weekend_fair_curve.csv"
    summary_path = PROCESSED_DIR / "xauusdt_weekend_fair_summary.csv"
    current_path = PROCESSED_DIR / "xauusdt_current_fair_snapshot.csv"
    curve_df.to_csv(curve_path, index=False)
    summary_df.to_csv(summary_path, index=False)
    current_df.to_csv(current_path, index=False)

    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", None)

    print("BINANCE XAUUSDT WEEKEND FAIR VALUE MODEL")
    print("Method: fair_mark = shadow_live_ref + baseline_basis - remaining_funding_drag")
    print(
        "Shadow reference: equal-weight basket of individually mapped active-hours "
        "proxies (Binance PAXG index, Bybit XAUT close, Bybit PAXG close), "
        f"with {cfg.baseline_method} baseline and active samples={calibration.sample_count}"
    )
    print("\n--- Validation Summary ---")
    if summary_df.empty:
        print("No stale-index windows available in the local history.")
    else:
        print(
            summary_df.to_string(
                index=False,
                formatters={
                    "baseline_spread_px": "{:,.2f}".format,
                    "stale_index": "{:,.2f}".format,
                    "mean_actual_spread_bps": "{:.1f}".format,
                    "mean_fair_spread_bps": "{:.1f}".format,
                    "mae_bps": "{:.1f}".format,
                    "terminal_actual_spread_bps": "{:.1f}".format,
                    "terminal_fair_spread_bps": "{:.1f}".format,
                    "binance_paxg_alpha": "{:.2f}".format,
                    "binance_paxg_beta": "{:.4f}".format,
                    "bybit_xaut_alpha": "{:.2f}".format,
                    "bybit_xaut_beta": "{:.4f}".format,
                    "bybit_paxg_alpha": "{:.2f}".format,
                    "bybit_paxg_beta": "{:.4f}".format,
                },
            )
        )

    print("\n--- Recent Curve Tail ---")
    if curve_df.empty:
        print("No fair-value curve generated.")
    else:
        print(
            curve_df.tail(args.print_tail).to_string(
                index=False,
                formatters={
                    "stale_index": "{:,.2f}".format,
                    "shadow_reference": "{:,.2f}".format,
                    "actual_mark": "{:,.2f}".format,
                    "fair_mark": "{:,.2f}".format,
                    "target_mark": "{:,.2f}".format,
                    "actual_spread_bps": "{:.1f}".format,
                    "fair_spread_bps": "{:.1f}".format,
                    "target_spread_bps": "{:.1f}".format,
                    "baseline_spread_px": "{:,.2f}".format,
                    "shadow_component_binance_paxg": "{:,.2f}".format,
                    "shadow_component_bybit_xaut": "{:,.2f}".format,
                    "shadow_component_bybit_paxg": "{:,.2f}".format,
                    "binance_paxg_index": "{:,.2f}".format,
                    "bybit_xaut_close": "{:,.2f}".format,
                    "bybit_paxg_close": "{:,.2f}".format,
                },
            )
        )

    print("\n--- Current Snapshot ---")
    print(
        current_df.to_string(
            index=False,
            formatters={
                "actual_mark": "{:,.2f}".format,
                "stale_index": "{:,.2f}".format,
                "shadow_reference": "{:,.2f}".format,
                "binance_paxg_index": "{:,.2f}".format,
                "bybit_xaut_close": "{:,.2f}".format,
                "bybit_paxg_close": "{:,.2f}".format,
                "shadow_component_binance_paxg": "{:,.2f}".format,
                "shadow_component_bybit_xaut": "{:,.2f}".format,
                "shadow_component_bybit_paxg": "{:,.2f}".format,
                "baseline_spread_px": "{:,.2f}".format,
                "fair_mark": "{:,.2f}".format,
                "fair_target_reopen_mark": "{:,.2f}".format,
                "binance_paxg_alpha": "{:.2f}".format,
                "binance_paxg_beta": "{:.4f}".format,
                "bybit_xaut_alpha": "{:.2f}".format,
                "bybit_xaut_beta": "{:.4f}".format,
                "bybit_paxg_alpha": "{:.2f}".format,
                "bybit_paxg_beta": "{:.4f}".format,
                "actual_minus_fair_bps": "{:.1f}".format,
                "fair_minus_target_bps": "{:.1f}".format,
            },
        )
    )

    print(f"\nSaved outputs to {PROCESSED_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
