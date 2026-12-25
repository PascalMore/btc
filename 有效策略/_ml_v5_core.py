# -*- coding: utf-8 -*-
"""Gen-5 Multi-Modal Meta-Labeling Pure-NumPy Runtime Contract.

Underscore prefix keeps StrategySelector from listing this module directly.
Zero torch / sklearn / pandas dependencies (stdlib + numpy only).

Three complementary representations per (full-round causal history [0..sec], side):
  1. Visual Chart Image (3, 32, 64): orderbook ribbon + physical t5 prob curve + grid/flow strip
  2. Full-Round Progress Sequence (6, 60): resampled 60-step aligned trajectory (12x5 patches)
  3. Meta-Labeling Tabular Vector (36,): path purity, falling-knife, vol regime, cost & flow

All models evaluate ONLY at exact discrete CHECKS ticks (zero 1Hz stopping-time adverse selection!)
and hold to settlement (or rare high-bid lock) to avoid paying 5.1% double-Taker round-trip friction.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

ARTIFACT_DIR = Path(__file__).resolve().with_name("_ml_v5_artifacts")
CONFIG_PATH = ARTIFACT_DIR / "v5_config.json"

IMG_CH = 3
IMG_H = 32
IMG_W = 64

SEQ_CH = 6
SEQ_LEN = 60
SEQ_PATCH_LEN = 5
SEQ_NUM_PATCHES = SEQ_LEN // SEQ_PATCH_LEN  # 12

META_FEAT_DIM = 36
# Ask-invariant path, volatility, and flow feature indices for Human-Teacher chart-quality transfer
PATH_COLS = (
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12,
    16, 17, 18, 19, 20, 21, 22, 23, 24, 25,
    30, 31, 32, 33, 34,
)

_RUNTIME_BUNDLE: dict = {"loaded": False, "mtime": None, "data": None}


def finite(v) -> bool:
    return isinstance(v, (int, float, np.floating, np.integer)) and not isinstance(v, bool) and math.isfinite(float(v))


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def sigmoid(x: float) -> float:
    if x >= 35.0:
        return 1.0
    if x <= -35.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def student_t5_cdf(z: float) -> float:
    """Exact closed-form unit-variance scaled Student-t(df=5) CDF."""
    u = float(z) / math.sqrt(3.0)
    d = 1.0 + u * u
    return 0.5 + (math.atan(u) + u / d + (2.0 * u) / (3.0 * d * d)) / math.pi


def student_t5_cdf_np(z: np.ndarray) -> np.ndarray:
    u = z / math.sqrt(3.0)
    d = 1.0 + u * u
    return 0.5 + (np.arctan(u) + u / d + (2.0 * u) / (3.0 * d * d)) / math.pi


def net_shares_per_u(ask: float, fee_bps: float) -> float:
    a = float(ask)
    if not (0.0 < a < 1.0):
        return 0.0
    f = float(fee_bps) / 10000.0
    gross = 1.0 / a
    fee_u = f * min(a, 1.0 - a) * gross
    return max(0.0, gross - fee_u / a)


def break_even_prob(ask: float, fee_bps: float) -> float:
    sh = net_shares_per_u(ask, fee_bps)
    return 1.0 / sh if sh > 0.0 else 1.0


def _ffill_bfill_1d(arr: np.ndarray, fallback: float = 0.0) -> np.ndarray:
    out = np.asarray(arr, dtype=np.float64).copy()
    mask = np.isfinite(out)
    if not np.any(mask):
        out.fill(fallback)
        return out
    idx = np.where(mask, np.arange(out.size), 0)
    np.maximum.accumulate(idx, out=idx)
    out = out[idx]
    fv = int(np.argmax(mask))
    if fv > 0:
        out[:fv] = out[fv]
    return out


def _rv_1hz(vals: np.ndarray) -> float:
    if vals.size < 2:
        return float("nan")
    d = np.diff(vals)
    d = d[np.isfinite(d)]
    if d.size < 3:
        return float("nan")
    return float(math.sqrt(float(np.mean(d * d))))


def _compute_ofi_1hz(bid: np.ndarray, ask: np.ndarray, bsz: np.ndarray, asz: np.ndarray, win: int) -> float:
    n = bid.size
    if n < 2:
        return 0.0
    s0 = max(0, n - win - 1)
    b, a = bid[s0:], ask[s0:]
    qb, qa = np.maximum(0.0, bsz[s0:]), np.maximum(0.0, asz[s0:])
    b0, b1, a0, a1 = b[:-1], b[1:], a[:-1], a[1:]
    qb0, qb1, qa0, qa1 = qb[:-1], qb[1:], qa[:-1], qa[1:]
    valid = np.isfinite(b0) & np.isfinite(b1) & np.isfinite(a0) & np.isfinite(a1)
    if not np.any(valid):
        return 0.0
    b0, b1, a0, a1 = b0[valid], b1[valid], a0[valid], a1[valid]
    qb0, qb1, qa0, qa1 = qb0[valid], qb1[valid], qa0[valid], qa1[valid]
    ev = (
        np.where(b1 >= b0, qb1, 0.0)
        - np.where(b1 <= b0, qb0, 0.0)
        - np.where(a1 <= a0, qa1, 0.0)
        + np.where(a1 >= a0, qa0, 0.0)
    )
    dep = 0.25 * (qb0 + qb1 + qa0 + qa1)
    tot = float(np.sum(dep))
    return clamp(float(np.sum(ev)) / tot, -3.0, 3.0) if tot > 1e-6 else 0.0


def build_v5_obs_from_arrays(
    *,
    sec: int,
    target: float,
    bjt_hour: float,
    fee_bps: float,
    ref_r: np.ndarray,
    spot_r: np.ndarray,
    ub_r: np.ndarray,
    ua_r: np.ndarray,
    db_r: np.ndarray,
    da_r: np.ndarray,
    ubs_r: np.ndarray,
    uas_r: np.ndarray,
    dbs_r: np.ndarray,
    das_r: np.ndarray,
    rv_15: float,
    rv_60: float,
    rv_180: float,
    up_bid: float | None = None,
    up_ask: float | None = None,
    down_bid: float | None = None,
    down_ask: float | None = None,
    up_bid_size: float | None = None,
    up_ask_size: float | None = None,
    down_bid_size: float | None = None,
    down_ask_size: float | None = None,
) -> dict | None:
    """Build canonical full-round [0..sec] observation dict shared identically by train & serve."""
    L = int(sec) + 1
    if ref_r.size < L or spot_r.size < L or L < 65:
        return None
    if not (finite(target) and float(target) > 0.0):
        return None

    ref_s = _ffill_bfill_1d(ref_r[:L], float(target))
    spot_s = _ffill_bfill_1d(spot_r[:L], float(target))
    raw_basis = spot_r[max(0, L - 60):L] - ref_r[max(0, L - 60):L]
    vb = raw_basis[np.isfinite(raw_basis)]
    basis_med = float(np.median(vb)) if vb.size >= 8 else float(spot_s[-1] - ref_s[-1])
    fsp_s = spot_s - basis_med

    ref_diff = ref_s - float(target)
    fsp_diff = fsp_s - float(target)

    ub_s = _ffill_bfill_1d(ub_r[:L], 0.5)
    ua_s = _ffill_bfill_1d(ua_r[:L], 0.5)
    db_s = _ffill_bfill_1d(db_r[:L], 0.5)
    da_s = _ffill_bfill_1d(da_r[:L], 0.5)
    ubs_s = np.maximum(0.0, _ffill_bfill_1d(ubs_r[:L], 0.0))
    uas_s = np.maximum(0.0, _ffill_bfill_1d(uas_r[:L], 0.0))
    dbs_s = np.maximum(0.0, _ffill_bfill_1d(dbs_r[:L], 0.0))
    das_s = np.maximum(0.0, _ffill_bfill_1d(das_r[:L], 0.0))

    rv_s60 = _rv_1hz(fsp_diff[-60:])
    rv_s15 = _rv_1hz(fsp_diff[-16:])
    r60 = float(rv_60) if finite(rv_60) and float(rv_60) > 0.0 else _rv_1hz(ref_diff[-60:])
    r180 = float(rv_180) if finite(rv_180) and float(rv_180) > 0.0 else r60
    r15 = float(rv_15) if finite(rv_15) and float(rv_15) > 0.0 else _rv_1hz(ref_diff[-16:])

    s60 = rv_s60 if finite(rv_s60) and rv_s60 > 0.0 else (r60 if finite(r60) else 1.0)
    r60 = r60 if finite(r60) and r60 > 0.0 else s60
    r180 = r180 if finite(r180) and r180 > 0.0 else r60
    s15 = rv_s15 if finite(rv_s15) and rv_s15 > 0.0 else (r15 if finite(r15) and r15 > 0.0 else s60)

    sigma_eff = max(0.08, 0.45 * s60 + 0.35 * r60 + 0.20 * r180)
    rem = max(1.0, 300.0 - float(sec))

    return {
        "sec": int(sec),
        "rem": rem,
        "target": float(target),
        "bjt_hour": float(bjt_hour),
        "fee_bps": float(fee_bps),
        "sigma_eff": sigma_eff,
        "rv_15": s15,
        "rv_60": s60,
        "rv_180": r180,
        "ref_diff": ref_diff,
        "fsp_diff": fsp_diff,
        "ub": ub_s,
        "ua": ua_s,
        "db": db_s,
        "da": da_s,
        "ubs": ubs_s,
        "uas": uas_s,
        "dbs": dbs_s,
        "das": das_s,
        "up_bid": float(up_bid) if finite(up_bid) else float(ub_s[-1]),
        "up_ask": float(up_ask) if finite(up_ask) else float(ua_s[-1]),
        "down_bid": float(down_bid) if finite(down_bid) else float(db_s[-1]),
        "down_ask": float(down_ask) if finite(down_ask) else float(da_s[-1]),
        "up_bid_size": float(up_bid_size) if finite(up_bid_size) else float(ubs_s[-1]),
        "up_ask_size": float(up_ask_size) if finite(up_ask_size) else float(uas_s[-1]),
        "down_bid_size": float(down_bid_size) if finite(down_bid_size) else float(dbs_s[-1]),
        "down_ask_size": float(down_ask_size) if finite(down_ask_size) else float(das_s[-1]),
    }


def _side_arrays(obs: dict, side: str):
    if side == "up":
        return (
            1.0,
            obs["ub"], obs["ua"], obs["ubs"], obs["uas"],
            obs["up_bid"], obs["up_ask"], obs["up_bid_size"], obs["up_ask_size"],
        )
    return (
        -1.0,
        obs["db"], obs["da"], obs["dbs"], obs["das"],
        obs["down_bid"], obs["down_ask"], obs["down_bid_size"], obs["down_ask_size"],
    )


def render_side_chart_3x32x64(obs: dict, side: str) -> np.ndarray:
    """Render side-aligned (3, 32, 64) multi-modal chart image over full elapsed round [0..sec]."""
    sgn, bid_s, ask_s, _, _, cur_bid, cur_ask, cur_bsz, cur_asz = _side_arrays(obs, side)
    sec = obs["sec"]
    sigma_eff = obs["sigma_eff"]
    L = bid_s.size
    x_idx = np.linspace(0, L - 1, IMG_W)
    i0 = np.clip(np.round(x_idx).astype(np.int32), 0, L - 1)
    t_x = x_idx * (float(sec) / max(1.0, float(L - 1)))
    denom_x = sigma_eff * np.sqrt(np.maximum(20.0, 300.0 - t_x))

    b_w = np.clip(bid_s[i0], 0.0, 1.0)
    a_w = np.clip(ask_s[i0], 0.0, 1.0)
    p_fsp_w = np.clip(student_t5_cdf_np(np.clip(sgn * obs["fsp_diff"][i0] / denom_x, -6.0, 6.0)), 0.0, 1.0)
    p_ref_w = np.clip(student_t5_cdf_np(np.clip(sgn * obs["ref_diff"][i0] / denom_x, -6.0, 6.0)), 0.0, 1.0)

    img = np.zeros((IMG_CH, IMG_H, IMG_W), dtype=np.float32)

    # Channel 0: Orderbook [bid..ask] ribbon + 1px soft halo
    rb = np.clip(np.rint((1.0 - b_w) * (IMG_H - 1)).astype(np.int32), 0, IMG_H - 1)
    ra = np.clip(np.rint((1.0 - a_w) * (IMG_H - 1)).astype(np.int32), 0, IMG_H - 1)
    r_lo = np.minimum(ra, rb)
    r_hi = np.maximum(ra, rb)
    cols = np.arange(IMG_W)
    rows_grid = np.arange(IMG_H)[:, None]
    ribbon = (rows_grid >= r_lo[None, :]) & (rows_grid <= r_hi[None, :])
    halo = ((rows_grid == (r_lo - 1)[None, :]) | (rows_grid == (r_hi + 1)[None, :]))
    img[0][halo] = 0.35
    img[0][ribbon] = 1.0

    # Channel 1: Physical fair-spot & reference probability trajectories in same [0..1] space
    rf_r = np.clip(np.rint((1.0 - p_fsp_w) * (IMG_H - 1)).astype(np.int32), 0, IMG_H - 1)
    rr_r = np.clip(np.rint((1.0 - p_ref_w) * (IMG_H - 1)).astype(np.int32), 0, IMG_H - 1)
    img[1, rr_r, cols] = 0.60
    img[1, rf_r, cols] = 1.0

    # Channel 2: 0.50 strike line + break_even line + rightmost 4-col flow strip
    img[2, IMG_H // 2, :] = 0.50
    be_p = clamp(break_even_prob(cur_ask, obs["fee_bps"]), 0.0, 1.0)
    r_be = int(round((1.0 - be_p) * (IMG_H - 1)))
    img[2, max(0, min(IMG_H - 1, r_be)), :] = 0.70

    tot_sz = cur_bsz + cur_asz
    obi = clamp((cur_bsz - cur_asz) / tot_sz, -1.0, 1.0) if tot_sz > 1e-6 else 0.0
    ofi10 = _compute_ofi_1hz(bid_s, ask_s, obs["ubs"] if sgn > 0 else obs["dbs"], obs["uas"] if sgn > 0 else obs["das"], 10)
    img[2, :, -4:-2] = np.clip(0.5 + 0.5 * obi, 0.0, 1.0)
    img[2, :, -2:] = np.clip(0.5 + 0.25 * ofi10, 0.0, 1.0)
    return img


def build_side_seq_6x60(obs: dict, side: str) -> np.ndarray:
    """Resample full-round [0..sec] trajectory onto (6, 60) side-aligned 1D sequence."""
    sgn, bid_s, ask_s, _, _, _, _, _, _ = _side_arrays(obs, side)
    sec = obs["sec"]
    sigma_eff = obs["sigma_eff"]
    L = bid_s.size
    x_idx = np.linspace(0, L - 1, SEQ_LEN)
    i0 = np.clip(np.round(x_idx).astype(np.int32), 0, L - 1)
    t_x = x_idx * (float(sec) / max(1.0, float(L - 1)))
    denom_x = sigma_eff * np.sqrt(np.maximum(20.0, 300.0 - t_x))

    mid = 0.5 * (bid_s[i0] + ask_s[i0])
    spr = np.clip(ask_s[i0] - bid_s[i0], 0.0, 0.2)
    p_fsp = np.clip(student_t5_cdf_np(np.clip(sgn * obs["fsp_diff"][i0] / denom_x, -6.0, 6.0)), 0.0, 1.0)
    p_ref = np.clip(student_t5_cdf_np(np.clip(sgn * obs["ref_diff"][i0] / denom_x, -6.0, 6.0)), 0.0, 1.0)
    dmid = np.zeros(SEQ_LEN, dtype=np.float64)
    dmid[1:] = np.diff(mid)

    seq = np.stack(
        [
            np.clip(mid - 0.5, -0.5, 0.5),
            np.clip(dmid * 20.0, -5.0, 5.0),
            np.clip(p_fsp - 0.5, -0.5, 0.5),
            np.clip(p_ref - 0.5, -0.5, 0.5),
            np.clip((p_fsp - mid) * 4.0, -4.0, 4.0),
            np.clip(spr * 30.0, 0.0, 5.0),
        ],
        axis=0,
    ).astype(np.float32, copy=False)
    np.nan_to_num(seq, copy=False, nan=0.0, posinf=5.0, neginf=-5.0)
    return seq


def build_side_meta_features(obs: dict, side: str) -> np.ndarray:
    """Build 36 causal meta-labeling & path-purity features for (obs, side)."""
    sgn, bid_s, ask_s, bsz_s, asz_s, cur_bid, cur_ask, cur_bsz, cur_asz = _side_arrays(obs, side)
    sec = obs["sec"]
    rem = obs["rem"]
    sigma_eff = obs["sigma_eff"]
    denom = sigma_eff * math.sqrt(rem)

    ref_d = sgn * obs["ref_diff"]
    fsp_d = sgn * obs["fsp_diff"]
    mid_s = 0.5 * (bid_s + ask_s)

    # Full-round 3s-denoised path stability metrics
    itm_full = float(np.mean(ref_d > 0.0))
    itm_60 = float(np.mean(ref_d[-60:] > 0.0))
    near_band = max(1e-5, 0.35 * sigma_eff * math.sqrt(max(10.0, float(min(sec, 150)))))
    near_ratio = float(np.mean(np.abs(ref_d) <= near_band))

    r3 = ref_d[::3]
    d1 = d2 = d3 = 0
    prev_s = 0
    for idx_3, val in enumerate(r3):
        t_cur = idx_3 * 3
        s_cur = 1 if val > 0.0 else (-1 if val < 0.0 else prev_s)
        if prev_s != 0 and s_cur != 0 and s_cur != prev_s:
            if t_cur < 60: d1 += 1
            elif t_cur < 120: d2 += 1
            else: d3 += 1
        if s_cur != 0: prev_s = s_cur
    c_pen = min(1.0, 0.12 * d1 + 0.22 * d2 + 0.35 * d3)
    n_pen = min(1.0, near_ratio / 0.50)
    stability = clamp(1.0 - 0.55 * c_pen - 0.30 * n_pen + 0.15 * (itm_full - 0.5), 0.0, 1.0)
    retrace_peak_z = clamp((float(np.max(ref_d)) - float(ref_d[-1])) / max(0.08, sigma_eff * math.sqrt(60.0)), -1.0, 6.0)

    # Falling-knife quote dynamics
    q_drop_30 = clamp(float(np.max(mid_s[-31:]) - mid_s[-1]) * 10.0, 0.0, 6.0)
    q_drop_60 = clamp(float(np.max(mid_s[-61:]) - mid_s[-1]) * 10.0, 0.0, 6.0)
    q_chg_10 = clamp((float(mid_s[-1]) - float(mid_s[-11])) * 10.0, -5.0, 5.0)
    q_chg_30 = clamp((float(mid_s[-1]) - float(mid_s[-31])) * 10.0, -5.0, 5.0)
    q_std_30 = clamp(float(np.std(mid_s[-31:])) * 15.0, 0.0, 5.0)

    # Physical & volatility regime
    z_ref = clamp(float(ref_d[-1]) / denom, -6.0, 6.0)
    z_fsp = clamp(float(fsp_d[-1]) / denom, -6.0, 6.0)
    z_cons = min(z_ref, z_fsp)
    spot_lead = clamp((float(fsp_d[-1]) - float(ref_d[-1])) / sigma_eff, -6.0, 6.0)
    mom_f5 = clamp((float(fsp_d[-1]) - float(fsp_d[-6])) / (sigma_eff * math.sqrt(5.0)), -6.0, 6.0)
    mom_f15 = clamp((float(fsp_d[-1]) - float(fsp_d[-16])) / (sigma_eff * math.sqrt(15.0)), -6.0, 6.0)
    mom_r15 = clamp((float(ref_d[-1]) - float(ref_d[-16])) / (sigma_eff * math.sqrt(15.0)), -6.0, 6.0)
    mom_r60 = clamp((float(ref_d[-1]) - float(ref_d[-61])) / (sigma_eff * math.sqrt(60.0)), -6.0, 6.0)

    d60 = np.diff(fsp_d[-61:])
    tot_abs_60 = float(np.sum(np.abs(d60)))
    eff_60 = clamp((float(fsp_d[-1]) - float(fsp_d[-61])) / tot_abs_60, -1.0, 1.0) if tot_abs_60 > 1e-6 else 0.0
    r5_60 = (fsp_d[-56:] - fsp_d[-61:-5]) / math.sqrt(5.0)
    v1_60 = float(np.mean(d60 * d60))
    vr5_60 = clamp(float(np.mean(r5_60 * r5_60)) / v1_60, 0.1, 4.0) if v1_60 > 1e-9 else 1.0

    # Orderbook & cost microstructure
    be_p = break_even_prob(cur_ask, obs["fee_bps"])
    cur_mid = 0.5 * (cur_bid + cur_ask)
    p_cons = clamp(student_t5_cdf(z_cons), 0.003, 0.997)
    div_signed = clamp(p_cons - cur_mid, -0.6, 0.6)
    tot_sz = cur_bsz + cur_asz
    obi = clamp((cur_bsz - cur_asz) / tot_sz, -1.0, 1.0) if tot_sz > 1e-6 else 0.0
    ofi10 = _compute_ofi_1hz(bid_s, ask_s, bsz_s, asz_s, 10)
    hr = int(obs["bjt_hour"]) % 24
    is_ae = 1.0 if 8 <= hr < 21 else 0.0

    x = np.array(
        [
            itm_full,
            itm_60,
            d1 / 5.0,
            d2 / 5.0,
            d3 / 5.0,
            near_ratio,
            stability,
            retrace_peak_z,
            q_drop_30,
            q_drop_60,
            q_chg_10,
            q_chg_30,
            q_std_30,
            z_ref,
            z_fsp,
            z_cons,
            spot_lead,
            mom_f5,
            mom_f15,
            mom_r15,
            mom_r60,
            eff_60,
            vr5_60,
            clamp(obs["rv_15"] / sigma_eff, 0.0, 5.0),
            clamp(obs["rv_60"] / max(0.08, obs["rv_180"]), 0.0, 5.0),
            math.log1p(sigma_eff),
            clamp(cur_ask, 0.0, 1.0),
            clamp(be_p, 0.0, 1.0),
            div_signed,
            abs(div_signed),
            clamp((cur_ask - cur_bid) * 30.0, 0.0, 5.0),
            obi,
            ofi10,
            math.log1p(max(0.0, cur_asz * cur_ask)),
            is_ae,
            clamp(float(sec) / 300.0, 0.0, 1.0),
        ],
        dtype=np.float32,
    )
    np.nan_to_num(x, copy=False, nan=0.0, posinf=6.0, neginf=-6.0)
    np.clip(x, -8.0, 8.0, out=x)
    return x


def extract_v5_full_round_obs(context: dict) -> dict | None:
    """Extract full-round [0..sec] causal observation from Simulator API v3 context."""
    pv = context.get("price")
    sp = context.get("spot")
    bv = context.get("book")
    fees = context.get("fees")
    rnd = context.get("round") or {}
    if pv is None or sp is None or bv is None or not finite(rnd.get("start")):
        return None
    target = context.get("target")
    elapsed = context.get("elapsed")
    if not (finite(target) and finite(elapsed)):
        return None
    fee_bps = getattr(fees, "rate_bps", None) if fees is not None else context.get("fee_rate_bps")
    if not finite(fee_bps) or not (0.0 <= float(fee_bps) <= 500.0):
        return None

    sec = int(float(elapsed))
    if sec < 65 or sec > 295:
        return None
    L = sec + 1
    start_sec = int(float(rnd["start"]))

    ref_r = np.full(L, np.nan, dtype=np.float64)
    spot_r = np.full(L, np.nan, dtype=np.float64)
    ub_r = np.full(L, np.nan, dtype=np.float64)
    ua_r = np.full(L, np.nan, dtype=np.float64)
    db_r = np.full(L, np.nan, dtype=np.float64)
    da_r = np.full(L, np.nan, dtype=np.float64)
    ubs_r = np.full(L, np.nan, dtype=np.float64)
    uas_r = np.full(L, np.nan, dtype=np.float64)
    dbs_r = np.full(L, np.nan, dtype=np.float64)
    das_r = np.full(L, np.nan, dtype=np.float64)

    for ts, px in pv.points(L + 2):
        if finite(px):
            i = int(ts) // 1000 - start_sec
            if 0 <= i < L:
                ref_r[i] = float(px)
    for ts, px in sp.points(L + 2):
        if finite(px):
            i = int(ts) // 1000 - start_sec
            if 0 <= i < L:
                spot_r[i] = float(px)
    if int(np.isfinite(ref_r).sum()) < int(L * 0.6) or int(np.isfinite(spot_r).sum()) < int(L * 0.5):
        return None

    for ts, snap in bv.snapshots(L + 2):
        i = int(ts) // 1000 - start_sec
        if 0 <= i < L and isinstance(snap, dict):
            v = snap.get("up_bid")
            if finite(v): ub_r[i] = float(v)
            v = snap.get("up_ask")
            if finite(v): ua_r[i] = float(v)
            v = snap.get("down_bid")
            if finite(v): db_r[i] = float(v)
            v = snap.get("down_ask")
            if finite(v): da_r[i] = float(v)
            v = snap.get("up_bid_size")
            if finite(v): ubs_r[i] = float(v)
            v = snap.get("up_ask_size")
            if finite(v): uas_r[i] = float(v)
            v = snap.get("down_bid_size")
            if finite(v): dbs_r[i] = float(v)
            v = snap.get("down_ask_size")
            if finite(v): das_r[i] = float(v)

    rv_15 = pv.realized_volatility(window_seconds=15, min_samples=4)
    rv_60 = pv.realized_volatility(window_seconds=60, min_samples=12)
    rv_180 = pv.realized_volatility(window_seconds=180, min_samples=20)
    bjt_hr = float(int((float(rnd["start"]) + 28800.0) // 3600) % 24)

    return build_v5_obs_from_arrays(
        sec=sec,
        target=float(target),
        bjt_hour=bjt_hr,
        fee_bps=float(fee_bps),
        ref_r=ref_r,
        spot_r=spot_r,
        ub_r=ub_r,
        ua_r=ua_r,
        db_r=db_r,
        da_r=da_r,
        ubs_r=ubs_r,
        uas_r=uas_r,
        dbs_r=dbs_r,
        das_r=das_r,
        rv_15=float(rv_15) if finite(rv_15) else float("nan"),
        rv_60=float(rv_60) if finite(rv_60) else float("nan"),
        rv_180=float(rv_180) if finite(rv_180) else float("nan"),
        up_bid=context.get("up_bid"),
        up_ask=context.get("up_ask"),
        down_bid=context.get("down_bid"),
        down_ask=context.get("down_ask"),
        up_bid_size=context.get("up_bid_size"),
        up_ask_size=context.get("up_ask_size"),
        down_bid_size=context.get("down_bid_size"),
        down_ask_size=context.get("down_ask_size"),
    )


# ---------------------------------------------------------------------------
# Fast Pure-NumPy Inference Engines (2D Chart CNN + 1D Path Mixer + GBDT)
# ---------------------------------------------------------------------------
def _silu(x: np.ndarray) -> np.ndarray:
    return x / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def _gelu(x: np.ndarray) -> np.ndarray:
    return 0.5 * x * (1.0 + np.tanh(0.7978845608028654 * (x + 0.044715 * x * x * x)))


def _ln(x: np.ndarray, g: np.ndarray, b: np.ndarray, eps: float = 1e-5) -> np.ndarray:
    mu = np.mean(x, axis=-1, keepdims=True)
    var = np.mean((x - mu) * (x - mu), axis=-1, keepdims=True)
    return ((x - mu) / np.sqrt(var + eps)) * g + b


def _conv2d_s2_p1_np(x: np.ndarray, w: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Fast 3x3 stride=2 pad=1 Conv2D for single sample x[C_in, H, W], w[C_out, C_in, 3, 3]."""
    xp = np.pad(x, ((0, 0), (1, 1), (1, 1)), mode="constant")
    # sliding_window_view over H, W -> (C_in, H_p-2, W_p-2, 3, 3), take ::2, ::2
    win = np.lib.stride_tricks.sliding_window_view(xp, (3, 3), axis=(1, 2))[:, ::2, ::2, :, :]
    # shape (C_in, H_o, W_o, 3, 3) -> tensordot over (C_in, 3, 3)
    out = np.einsum("chwkl,ockl->ohw", win, w, optimize=False) + b[:, None, None]
    return out


class NumpyChart2DCNNEnsemble:
    """Pure-NumPy K-fold strided 2D-CNN (BN folded into Conv weights) + meta fusion."""

    def __init__(self, npz_data: dict, prefix: str = ""):
        self.K = int(npz_data[prefix + "num_folds"])
        self.x_mean = npz_data[prefix + "x_mean"].astype(np.float32)
        self.x_std = np.maximum(npz_data[prefix + "x_std"].astype(np.float32), 1e-5)
        self.w = {k[len(prefix):]: npz_data[k].astype(np.float32) for k in npz_data if k.startswith(prefix + "w_")}

    def predict_folds(self, img: np.ndarray, x_meta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Returns (p_win[K], pred_roi[K])."""
        K = self.K
        p_win = np.empty(K, dtype=np.float64)
        p_roi = np.empty(K, dtype=np.float64)
        im32 = img.astype(np.float32, copy=False)
        xm32 = x_meta.astype(np.float32, copy=False)
        for k in range(K):
            h = _silu(_conv2d_s2_p1_np(im32, self.w["w_c1_w"][k], self.w["w_c1_b"][k]))
            h = _silu(_conv2d_s2_p1_np(h, self.w["w_c2_w"][k], self.w["w_c2_b"][k]))
            h = _silu(_conv2d_s2_p1_np(h, self.w["w_c3_w"][k], self.w["w_c3_b"][k]))
            g_avg = np.mean(h, axis=(1, 2))
            g_max = np.max(h, axis=(1, 2))
            vis = np.concatenate([g_avg, g_max], axis=0)
            xn = np.clip((xm32 - self.x_mean[k]) / self.x_std[k], -8.0, 8.0)
            tab = _silu(xn @ self.w["w_t1_w"][k].T + self.w["w_t1_b"][k])
            z = _gelu(np.concatenate([vis, tab], axis=0) @ self.w["w_f1_w"][k].T + self.w["w_f1_b"][k])
            out = z @ self.w["w_out_w"][k].T + self.w["w_out_b"][k]
            p_win[k] = sigmoid(float(out[0]))
            p_roi[k] = clamp(float(out[1]), -1.0, 1.0)
        return p_win, p_roi


class NumpyPathMixer1DEnsemble:
    """Batched pure-NumPy K-fold 1D GatedMLP-Mixer + meta fusion."""

    def __init__(self, npz_data: dict, prefix: str = ""):
        self.K = int(npz_data[prefix + "num_folds"])
        self.n_patches = int(npz_data[prefix + "num_patches"])
        self.patch_len = int(npz_data[prefix + "patch_len"])
        self.x_mean = npz_data[prefix + "x_mean"].astype(np.float32)
        self.x_std = np.maximum(npz_data[prefix + "x_std"].astype(np.float32), 1e-5)
        self.w = {k[len(prefix):]: npz_data[k].astype(np.float32) for k in npz_data if k.startswith(prefix + "w_")}

    def predict_folds(self, seq: np.ndarray, x_meta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        K = self.K
        C = seq.shape[0]
        patches = seq.reshape(C, self.n_patches, self.patch_len).transpose(1, 0, 2).reshape(self.n_patches, C * self.patch_len)
        pk = np.broadcast_to(patches[None, :, :], (K, self.n_patches, C * self.patch_len)).astype(np.float32)
        h = np.einsum("kti,koi->kto", pk, self.w["w_patch_w"]) + self.w["w_patch_b"][:, None, :] + self.w["w_pos"]
        u = _ln(h, self.w["w_ln1_w"][:, None, :], self.w["w_ln1_b"][:, None, :]).transpose(0, 2, 1)
        u = _gelu(np.einsum("kti,koi->kto", u, self.w["w_tok1_w"]) + self.w["w_tok1_b"][:, None, :])
        u = np.einsum("kti,koi->kto", u, self.w["w_tok2_w"]) + self.w["w_tok2_b"][:, None, :]
        h = h + u.transpose(0, 2, 1)
        v = _ln(h, self.w["w_ln2_w"][:, None, :], self.w["w_ln2_b"][:, None, :])
        g = _silu(np.einsum("kti,koi->kto", v, self.w["w_chg_w"]) + self.w["w_chg_b"][:, None, :])
        vl = np.einsum("kti,koi->kto", v, self.w["w_chv_w"]) + self.w["w_chv_b"][:, None, :]
        h = h + np.einsum("kti,koi->kto", g * vl, self.w["w_cho_w"]) + self.w["w_cho_b"][:, None, :]
        seq_ctx = np.mean(h, axis=1)

        xn = np.clip((x_meta[None, :].astype(np.float32) - self.x_mean) / self.x_std, -8.0, 8.0)
        tab = _silu(np.einsum("ki,koi->ko", xn, self.w["w_t1_w"]) + self.w["w_t1_b"])
        z = _gelu(np.einsum("ki,koi->ko", np.concatenate([seq_ctx, tab], axis=-1), self.w["w_f1_w"]) + self.w["w_f1_b"])
        out = np.einsum("ki,koi->ko", z, self.w["w_out_w"]) + self.w["w_out_b"]
        p_win = 1.0 / (1.0 + np.exp(-np.clip(out[:, 0], -30.0, 30.0)))
        p_roi = np.clip(out[:, 1], -1.0, 1.0)
        return p_win.astype(np.float64), p_roi.astype(np.float64)


class NumpyFlatTreeEnsemble:
    """Pure-NumPy K-fold HistGradientBoosting evaluator."""

    def __init__(self, npz_data: dict, prefix: str = ""):
        self.K = int(npz_data[prefix + "num_folds"])
        self.is_clf = bool(int(npz_data[prefix + "is_clf"]))
        self.base = npz_data[prefix + "base"].astype(np.float64)
        self.fold_tree_off = npz_data[prefix + "fold_tree_off"].astype(np.int64)
        self.tree_node_off = npz_data[prefix + "tree_node_off"].astype(np.int64)
        self.feat = npz_data[prefix + "feat"].astype(np.int32)
        self.thr = npz_data[prefix + "thr"].astype(np.float64)
        self.left = npz_data[prefix + "left"].astype(np.int32)
        self.right = npz_data[prefix + "right"].astype(np.int32)
        self.val = npz_data[prefix + "val"].astype(np.float64)

    def predict_folds(self, x_vec: np.ndarray) -> np.ndarray:
        f_arr, t_arr, l_arr, r_arr, v_arr, tn_off = self.feat, self.thr, self.left, self.right, self.val, self.tree_node_off
        out = np.empty(self.K, dtype=np.float64)
        for k in range(self.K):
            acc = float(self.base[k])
            for ti in range(int(self.fold_tree_off[k]), int(self.fold_tree_off[k + 1])):
                node = int(tn_off[ti])
                while True:
                    fi = int(f_arr[node])
                    if fi < 0:
                        acc += float(v_arr[node])
                        break
                    xv = float(x_vec[fi])
                    node = int(l_arr[node]) if (math.isnan(xv) or xv <= float(t_arr[node])) else int(r_arr[node])
            out[k] = sigmoid(acc) if self.is_clf else acc
        return out


class NumpyLinearEnsemble:
    """Exact pure-NumPy evaluator for K-fold standardized Ridge / LogisticRegression."""

    def __init__(self, npz_data: dict, prefix: str = ""):
        self.K = int(npz_data[prefix + "num_folds"])
        self.is_clf = bool(int(npz_data[prefix + "is_clf"]))
        self.cols = npz_data[prefix + "cols"].astype(np.int64)
        self.mean = npz_data[prefix + "mean"].astype(np.float64)
        self.std = np.maximum(npz_data[prefix + "std"].astype(np.float64), 1e-8)
        self.coef = npz_data[prefix + "coef"].astype(np.float64)
        self.intercept = npz_data[prefix + "intercept"].astype(np.float64)

    def predict_folds(self, x_vec: np.ndarray) -> np.ndarray:
        xs = np.asarray(x_vec, dtype=np.float64)[self.cols]
        out = np.empty(self.K, dtype=np.float64)
        for k in range(self.K):
            z = (xs - self.mean[k]) / self.std[k]
            val = float(np.dot(z, self.coef[k]) + self.intercept[k])
            out[k] = sigmoid(val) if self.is_clf else val
        return out


def load_v5_bundle(force: bool = False) -> dict | None:
    if not CONFIG_PATH.is_file():
        return None
    mt = CONFIG_PATH.stat().st_mtime
    if not force and _RUNTIME_BUNDLE["loaded"] and _RUNTIME_BUNDLE["mtime"] == mt:
        return _RUNTIME_BUNDLE["data"]

    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg = json.load(f)

    f2_bundle = None
    f2_lin_p = ARTIFACT_DIR / "f2_linear.npz"
    f2_gb_p = ARTIFACT_DIR / "f2_gbdt.npz"
    if f2_lin_p.is_file() and f2_gb_p.is_file():
        ld = dict(np.load(f2_lin_p, allow_pickle=False))
        gd = dict(np.load(f2_gb_p, allow_pickle=False))
        f2_bundle = {
            "ridge": NumpyLinearEnsemble(ld, prefix="ridge_"),
            "human_lr": NumpyLinearEnsemble(ld, prefix="hum_"),
            "gb_reg": NumpyFlatTreeEnsemble(gd, prefix="reg_"),
        }

    f3_bundle = None
    f3_cnn_p = ARTIFACT_DIR / "f3_hum_cnn.npz"
    f3_mix_p = ARTIFACT_DIR / "f3_hum_mix.npz"
    f3_gb_p = ARTIFACT_DIR / "f3_hum_gbdt.npz"
    if f3_cnn_p.is_file() and f3_mix_p.is_file() and f3_gb_p.is_file():
        f3_bundle = {
            "cnn": NumpyChart2DCNNEnsemble(dict(np.load(f3_cnn_p, allow_pickle=False))),
            "mix": NumpyPathMixer1DEnsemble(dict(np.load(f3_mix_p, allow_pickle=False))),
            "gb_clf": NumpyFlatTreeEnsemble(dict(np.load(f3_gb_p, allow_pickle=False)), prefix="clf_"),
        }

    bundle = {"config": cfg, "f2": f2_bundle, "f3": f3_bundle}
    _RUNTIME_BUNDLE["loaded"] = True
    _RUNTIME_BUNDLE["mtime"] = mt
    _RUNTIME_BUNDLE["data"] = bundle
    return bundle


def evaluate_f2_mid_meta(context: dict, obs: dict, side: str) -> dict | None:
    """F2.0 mid-round meta-labeling score (Ridge + Shallow GBDT + Human Path Cleanliness)."""
    b = load_v5_bundle()
    if b is None or b.get("f2") is None:
        return None
    f2 = b["f2"]
    cfg = (b["config"].get("f2") or {})
    xm = build_side_meta_features(obs, side)

    s_ridge = float(np.mean(f2["ridge"].predict_folds(xm)))
    s_gb = float(np.mean(f2["gb_reg"].predict_folds(xm)))
    s_hum = float(np.mean(f2["human_lr"].predict_folds(xm)))
    meta_score = 0.40 * s_ridge + 0.40 * s_gb + 0.12 * (s_hum - 0.5)

    veto_thr = float(cfg.get("veto_thr", -0.05))
    high_thr = float(cfg.get("high_thr", 0.05))
    desired = 1.7 if meta_score >= high_thr else 1.1
    return {
        "side": side,
        "ask": float(context.get(side + "_ask")),
        "meta_score": meta_score,
        "s_ridge": s_ridge,
        "s_gb": s_gb,
        "s_hum": s_hum,
        "veto_thr": veto_thr,
        "high_thr": high_thr,
        "desired_stake": desired,
        "stability": float(xm[6]),
    }


def evaluate_f3_visual_gate(context: dict, obs: dict, side: str) -> dict | None:
    """F3.0 Human-Teacher multi-modal chart cleanliness gate (2D-CNN + 1D-Mixer + GBDT)."""
    b = load_v5_bundle()
    if b is None or b.get("f3") is None:
        return None
    f3 = b["f3"]
    cfg = (b["config"].get("f3") or {})
    img = render_side_chart_3x32x64(obs, side)
    seq = build_side_seq_6x60(obs, side)
    xm = build_side_meta_features(obs, side)
    xp = xm[list(PATH_COLS)]

    p_cnn, _ = f3["cnn"].predict_folds(img, xp)
    p_mix, _ = f3["mix"].predict_folds(seq, xp)
    p_gb = f3["gb_clf"].predict_folds(xp)

    wc = float(cfg.get("w_cnn", 0.30))
    wm = float(cfg.get("w_mix", 0.35))
    wg = float(cfg.get("w_gb", 0.35))
    ws = max(1e-6, wc + wm + wg)
    p_clean = (wc * float(np.mean(p_cnn)) + wm * float(np.mean(p_mix)) + wg * float(np.mean(p_gb))) / ws

    veto_thr = float(cfg.get("veto_thr", 0.25))
    high_thr = float(cfg.get("high_thr", 0.55))
    desired = 1.6 if p_clean >= high_thr else 1.1
    return {
        "side": side,
        "ask": float(context.get(side + "_ask")),
        "p_clean": p_clean,
        "p_cnn": float(np.mean(p_cnn)),
        "p_mix": float(np.mean(p_mix)),
        "p_gb": float(np.mean(p_gb)),
        "veto_thr": veto_thr,
        "high_thr": high_thr,
        "desired_stake": desired,
        "stability": float(xm[6]),
    }
