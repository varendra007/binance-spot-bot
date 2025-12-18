from __future__ import annotations
import math
import logging

logger = logging.getLogger(__name__)

def floor_to_step(x: float, step: float) -> float:
    if step <= 0:
        return x
    return math.floor(x / step) * step

def parse_symbol_filters(exchange_info_symbol: dict) -> dict:
    """
    Extract LOT_SIZE, MARKET_LOT_SIZE, and MIN_NOTIONAL filters.
    
    IMPORTANT: Prefer LOT_SIZE over MARKET_LOT_SIZE to avoid getting
    zero/invalid values that MARKET_LOT_SIZE sometimes has.
    """
    out = {"step_size": None, "min_qty": None, "min_notional": None}
    
    lot_size_found = False
    
    for f in exchange_info_symbol.get("filters", []):
        t = f.get("filterType")
        
        # Handle LOT_SIZE (primary) vs MARKET_LOT_SIZE (fallback)
        if t == "LOT_SIZE":
            # LOT_SIZE is preferred - always use it
            step = float(f.get("stepSize", 0))
            min_q = float(f.get("minQty", 0))
            if step > 0:
                out["step_size"] = step
                out["min_qty"] = min_q
                lot_size_found = True
                logger.debug(f"Using LOT_SIZE: step={step}, min_qty={min_q}")
        elif t == "MARKET_LOT_SIZE" and not lot_size_found:
            # Only use MARKET_LOT_SIZE if LOT_SIZE wasn't found
            step = float(f.get("stepSize", 0))
            min_q = float(f.get("minQty", 0))
            if step > 0:
                out["step_size"] = step
                out["min_qty"] = min_q
                logger.debug(f"Using MARKET_LOT_SIZE (fallback): step={step}, min_qty={min_q}")
        
        # Handle MIN_NOTIONAL / NOTIONAL
        if t in ("MIN_NOTIONAL", "NOTIONAL"):
            mn = f.get("minNotional")
            if mn is not None:
                out["min_notional"] = float(mn)
    
    return out
