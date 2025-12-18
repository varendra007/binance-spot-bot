from __future__ import annotations
import math

def floor_to_step(x: float, step: float) -> float:
    if step <= 0:
        return x
    return math.floor(x / step) * step

def parse_symbol_filters(exchange_info_symbol: dict) -> dict:
    # Extract common filters
    out = {"step_size": None, "min_qty": None, "min_notional": None}
    for f in exchange_info_symbol.get("filters", []):
        t = f.get("filterType")
        if t in ("LOT_SIZE", "MARKET_LOT_SIZE"):
            out["step_size"] = float(f["stepSize"])
            out["min_qty"] = float(f["minQty"])
        if t in ("MIN_NOTIONAL", "NOTIONAL"):
            # Some symbols use NOTIONAL with minNotional; handle both
            mn = f.get("minNotional")
            if mn is not None:
                out["min_notional"] = float(mn)
    return out
