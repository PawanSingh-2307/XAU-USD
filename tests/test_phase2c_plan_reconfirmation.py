"""Phase 2C / H-01: TradePlan reconfirmation must reject stale setups."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def _plan(
    direction="BUY",
    strategy="liquidity_sweep_fvg",
    entry=2000.0,
    sl=1990.0,
    tp=2020.0,
    symbol="GOLD",
):
    return SimpleNamespace(
        direction=direction,
        strategy=strategy,
        entry_price=entry,
        sl_price=sl,
        tp_price=tp,
        symbol=symbol,
        status="WAITING",
        setup_state={
            "structure_event": {"confirmation": "original"},
            "sweep": {"price": 2000., "side": "sell_side" if direction=="BUY" else "buy_side"},
            "fvg": {"bottom": 1998. if strategy=="liquidity_sweep_ob_fvg" or direction=="SELL" else 1995.,
                    "top": 2005. if direction=="SELL" else 2002.},
            "ob": {"bottom": 1995., "top": 2005.},
            "displacement": {"direction": "bullish"},
        },
    )


def _zone(bottom, top):
    return SimpleNamespace(bottom=bottom, top=top)


@pytest.fixture
def analyzers(monkeypatch):
    """Replace the four analyzers on the smc_strategy module namespace."""
    from src import smc_strategy as smc_mod

    level = SimpleNamespace(price=2000.)
    liq = MagicMock()
    liq.get_liquidity.return_value = SimpleNamespace(sell_side=[level], buy_side=[level])
    monkeypatch.setattr(smc_mod, "liquidity", liq)
    bars = [SimpleNamespace(open=1999., high=2000., low=1998., close=1999.) for _ in range(29)]
    bars.append(SimpleNamespace(open=1999., high=2011., low=1999., close=2010.))
    monkeypatch.setattr(smc_mod.market_data, "get_closed_candles", lambda *args: bars)
    ms = MagicMock(name="market_structure")
    ms.event_identity.return_value = {"confirmation": "original"}
    ms.get_higher_tf_bias.return_value = "bullish"
    ms.get_structure_tf_bias.return_value = "bullish"
    ms.is_bos_bullish.return_value = False
    ms.is_bos_bearish.return_value = False
    ms.is_choch_bullish.return_value = False
    ms.is_choch_bearish.return_value = False

    ob = MagicMock(name="order_blocks")
    ob.get_active_bullish_obs.return_value = []
    ob.get_active_bearish_obs.return_value = []

    fvg = MagicMock(name="fair_value_gaps")
    fvg.get_active_bullish_fvgs.return_value = []
    fvg.get_active_bearish_fvgs.return_value = []

    monkeypatch.setattr(smc_mod, "market_structure", ms)
    monkeypatch.setattr(smc_mod, "order_blocks", ob)
    monkeypatch.setattr(smc_mod, "fair_value_gaps", fvg)

    return SimpleNamespace(ms=ms, ob=ob, fvg=fvg, engine=smc_mod.smc_engine)


# ---------- common preconditions ----------


def test_reconfirm_blocks_when_h4_bias_flips(analyzers):
    analyzers.ms.get_higher_tf_bias.return_value = "bearish"
    ok, reason = analyzers.engine.reconfirm_plan(_plan(direction="BUY"))
    assert ok is False
    assert "H4 bias" in reason


def test_reconfirm_blocks_when_sl_wrong_side(analyzers):
    # BUY with SL above entry is invalid.
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(direction="BUY", sl=2005.0, entry=2000.0, tp=2020.0),
    )
    assert ok is False
    assert "SL" in reason


def test_reconfirm_blocks_invalid_direction(analyzers):
    ok, reason = analyzers.engine.reconfirm_plan(_plan(direction="HOLD"))
    assert ok is False
    assert "direction" in reason.lower()


def test_reconfirm_blocks_unknown_strategy(analyzers):
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="mystery_strategy"),
    )
    assert ok is False
    assert "Unknown strategy" in reason


def test_reconfirm_blocks_non_numeric_prices(analyzers):
    plan = _plan()
    plan.entry_price = "not-a-number"
    ok, reason = analyzers.engine.reconfirm_plan(plan)
    assert ok is False
    assert "numeric" in reason.lower()


# ---------- liquidity_sweep_fvg ----------


def test_reconfirm_sweep_fvg_passes_when_fvg_intact(analyzers):
    analyzers.fvg.get_active_bullish_fvgs.return_value = [
        _zone(bottom=1995.0, top=2002.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="liquidity_sweep_fvg", entry=2000.0),
    )
    assert ok is True, reason


def test_reconfirm_sweep_fvg_blocks_when_fvg_mitigated(analyzers):
    analyzers.fvg.get_active_bullish_fvgs.return_value = []
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="liquidity_sweep_fvg"),
    )
    assert ok is False
    assert "FVG" in reason


def test_reconfirm_sweep_fvg_blocks_when_fvg_does_not_cover_entry(
    analyzers,
):
    # FVG is 2010..2020, entry is 2000 → not covered.
    analyzers.fvg.get_active_bullish_fvgs.return_value = [
        _zone(bottom=2010.0, top=2020.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="liquidity_sweep_fvg", entry=2000.0),
    )
    assert ok is False
    assert "original" in reason.lower()


# ---------- liquidity_sweep_choch ----------


def test_reconfirm_sweep_choch_passes_when_choch_still_confirmed(analyzers):
    analyzers.ms.is_choch_bullish.return_value = True
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="liquidity_sweep_choch", sl=1990.0, entry=2000.0),
    )
    assert ok is True, reason


def test_reconfirm_sweep_choch_blocks_when_choch_gone(analyzers):
    analyzers.ms.is_choch_bullish.return_value = False
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="liquidity_sweep_choch"),
    )
    assert ok is False
    assert "CHoCH" in reason


# ---------- bos_order_block ----------


def test_reconfirm_bos_ob_passes_when_all_intact(analyzers):
    analyzers.ms.get_structure_tf_bias.return_value = "bullish"
    analyzers.ms.is_bos_bullish.return_value = True
    analyzers.ob.get_active_bullish_obs.return_value = [
        _zone(bottom=1995.0, top=2005.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="bos_order_block", entry=2000.0),
    )
    assert ok is True, reason


def test_reconfirm_bos_ob_blocks_when_h1_flips(analyzers):
    analyzers.ms.get_structure_tf_bias.return_value = "bearish"
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="bos_order_block"),
    )
    assert ok is False
    assert "alignment" in reason


def test_reconfirm_bos_ob_blocks_when_bos_gone(analyzers):
    analyzers.ms.is_bos_bullish.return_value = False
    analyzers.ob.get_active_bullish_obs.return_value = [
        _zone(bottom=1995.0, top=2005.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="bos_order_block"),
    )
    assert ok is False
    assert "BOS" in reason


def test_reconfirm_bos_ob_blocks_when_ob_mitigated(analyzers):
    analyzers.ms.is_bos_bullish.return_value = True
    analyzers.ob.get_active_bullish_obs.return_value = []
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="bos_order_block"),
    )
    assert ok is False
    assert "OB" in reason


# ---------- choch_order_block ----------


def test_reconfirm_choch_ob_passes_when_intact(analyzers):
    analyzers.ms.is_choch_bullish.return_value = True
    analyzers.ob.get_active_bullish_obs.return_value = [
        _zone(bottom=1995.0, top=2005.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="choch_order_block"),
    )
    assert ok is True, reason


def test_reconfirm_choch_ob_blocks_when_choch_gone(analyzers):
    analyzers.ms.is_choch_bullish.return_value = False
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="choch_order_block"),
    )
    assert ok is False
    assert "CHoCH" in reason


# ---------- displacement_fvg ----------


def test_reconfirm_displacement_fvg_passes_when_fvg_intact(analyzers):
    analyzers.fvg.get_active_bullish_fvgs.return_value = [
        _zone(bottom=1995.0, top=2002.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="displacement_fvg"),
    )
    assert ok is True, reason


def test_reconfirm_displacement_fvg_blocks_when_fvg_gone(analyzers):
    analyzers.fvg.get_active_bullish_fvgs.return_value = []
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="displacement_fvg"),
    )
    assert ok is False
    assert "FVG" in reason


# ---------- liquidity_sweep_ob_fvg ----------


def test_reconfirm_sweep_ob_fvg_passes_when_ob_and_fvg_cover(analyzers):
    analyzers.ob.get_active_bullish_obs.return_value = [
        _zone(bottom=1995.0, top=2005.0),
    ]
    analyzers.fvg.get_active_bullish_fvgs.return_value = [
        _zone(bottom=1998.0, top=2002.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="liquidity_sweep_ob_fvg"),
    )
    assert ok is True, reason


def test_reconfirm_sweep_ob_fvg_blocks_when_neither_covers(analyzers):
    analyzers.ob.get_active_bullish_obs.return_value = [
        _zone(bottom=2010.0, top=2020.0),
    ]
    analyzers.fvg.get_active_bullish_fvgs.return_value = [
        _zone(bottom=2010.0, top=2020.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(strategy="liquidity_sweep_ob_fvg", entry=2000.0),
    )
    assert ok is False
    assert "original" in reason.lower() or "covered" in reason.lower()


# ---------- SELL direction ----------


def test_reconfirm_sell_blocks_when_h4_bullish(analyzers):
    # H4 = bullish, SELL plan → blocked.
    analyzers.ms.get_higher_tf_bias.return_value = "bullish"
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(
            direction="SELL", strategy="liquidity_sweep_fvg",
            entry=2000.0, sl=2010.0, tp=1980.0,
        ),
    )
    assert ok is False
    assert "H4 bias" in reason


def test_reconfirm_sell_sweep_fvg_passes_when_bearish_intact(analyzers):
    analyzers.ms.get_higher_tf_bias.return_value = "bearish"
    analyzers.ms.get_structure_tf_bias.return_value = "bearish"
    analyzers.fvg.get_active_bearish_fvgs.return_value = [
        _zone(bottom=1998.0, top=2005.0),
    ]
    ok, reason = analyzers.engine.reconfirm_plan(
        _plan(
            direction="SELL", strategy="liquidity_sweep_fvg",
            entry=2000.0, sl=2010.0, tp=1980.0,
        ),
    )
    assert ok is True, reason

@pytest.mark.parametrize("strategy", ["liquidity_sweep_fvg", "liquidity_sweep_choch",
    "bos_order_block", "choch_order_block", "displacement_fvg", "liquidity_sweep_ob_fvg"])
def test_sell_reconfirmation_requires_bearish_evidence(strategy, analyzers, monkeypatch):
    from src import smc_strategy as strategy_module
    plan = _plan(direction="SELL", strategy=strategy, sl=2010., tp=1980.)
    plan.setup_state["displacement"]["direction"] = "bearish"
    analyzers.ms.get_higher_tf_bias.return_value = "bearish"
    analyzers.ms.get_structure_tf_bias.return_value = "bearish"
    analyzers.ms.is_bos_bearish.return_value = True
    analyzers.ms.is_choch_bearish.return_value = True
    analyzers.ob.get_active_bearish_obs.return_value = [_zone(1995., 2005.)]
    analyzers.fvg.get_active_bearish_fvgs.return_value = [_zone(1998., 2005.)]
    quiet = SimpleNamespace(open=2000., close=2000., high=2001., low=1999.)
    impulse = SimpleNamespace(open=2001., close=1990., high=2001., low=1989.)
    monkeypatch.setattr(strategy_module.market_data, "get_closed_candles", lambda *_: [quiet]*29+[impulse])
    ok, reason = analyzers.engine.reconfirm_plan(plan)
    assert ok, reason
    analyzers.ms.get_higher_tf_bias.return_value = "bullish"
    assert not analyzers.engine.reconfirm_plan(plan)[0]


@pytest.mark.parametrize("side", ["BUY", "SELL"])
@pytest.mark.parametrize("missing", ["OB", "FVG"])
def test_composite_requires_each_original_zone(analyzers, side, missing):
    bias = "bullish" if side == "BUY" else "bearish"
    analyzers.ms.get_higher_tf_bias.return_value = bias
    obs = getattr(analyzers.ob, f"get_active_{bias}_obs")
    fvgs = getattr(analyzers.fvg, f"get_active_{bias}_fvgs")
    plan = _plan(direction=side, strategy="liquidity_sweep_ob_fvg",
                 sl=1990. if side == "BUY" else 2010., tp=2020. if side == "BUY" else 1980.)
    obs.return_value = [_zone(**plan.setup_state["ob"])]
    fvgs.return_value = [_zone(**plan.setup_state["fvg"])]
    assert analyzers.engine.reconfirm_plan(plan)[0]
    (obs if missing == "OB" else fvgs).return_value = []
    ok, reason = analyzers.engine.reconfirm_plan(plan)
    assert not ok and missing in reason


@pytest.mark.parametrize("side", ["BUY", "SELL"])
@pytest.mark.parametrize("strategy,missing", [
    ("liquidity_sweep_fvg", "sweep"), ("liquidity_sweep_fvg", "fvg"),
    ("liquidity_sweep_choch", "sweep"), ("liquidity_sweep_choch", "choch"),
    ("bos_order_block", "bos"), ("bos_order_block", "ob"),
    ("choch_order_block", "choch"), ("choch_order_block", "ob"),
    ("displacement_fvg", "displacement"), ("displacement_fvg", "fvg"),
    ("liquidity_sweep_ob_fvg", "sweep"),
])
def test_each_directional_confirmation_is_required(side, strategy, missing, analyzers, monkeypatch):
    from src import smc_strategy as smc
    bias = "bullish" if side == "BUY" else "bearish"
    plan = _plan(direction=side, strategy=strategy,
                 sl=1990. if side == "BUY" else 2010., tp=2020. if side == "BUY" else 1980.)
    plan.setup_state["displacement"]["direction"] = bias
    analyzers.ms.get_higher_tf_bias.return_value = analyzers.ms.get_structure_tf_bias.return_value = bias
    bos, choch = (getattr(analyzers.ms, f"is_{kind}_{bias}") for kind in ("bos", "choch"))
    bos.return_value = choch.return_value = True
    ob, fvg = getattr(analyzers.ob, f"get_active_{bias}_obs"), getattr(analyzers.fvg, f"get_active_{bias}_fvgs")
    ob.return_value = [_zone(**plan.setup_state["ob"])]
    fvg.return_value = [_zone(**plan.setup_state["fvg"])]
    quiet = SimpleNamespace(open=2000., close=2000., high=2001., low=1999.)
    impulse = SimpleNamespace(open=2000., close=2012. if side=="BUY" else 1988., high=2012., low=1988.)
    bars = [quiet]*29 + [impulse]
    monkeypatch.setattr(smc.market_data, "get_closed_candles", lambda *_: bars)
    ok, reason = analyzers.engine.reconfirm_plan(plan)
    assert ok, reason
    if missing == "displacement":
        bars[-1] = quiet
    elif missing == "sweep":
        plan.setup_state["sweep"]["side"] = "buy_side" if side == "BUY" else "sell_side"
    elif missing in ("ob", "fvg"):
        (ob if missing == "ob" else fvg).return_value = []
    else:
        (bos if missing == "bos" else choch).return_value = False
    ok, reason = analyzers.engine.reconfirm_plan(plan)
    assert not ok and missing.lower() in reason.lower()


def test_configured_frame_roles_are_used_and_cannot_reinterpret_old_plans(analyzers, monkeypatch):
    plan = _plan(strategy="liquidity_sweep_fvg")
    configured = {"bias":"h4", "structure":"h1", "setup":"m5", "entry":"m5"}
    monkeypatch.setattr(analyzers.engine, "frames", configured)
    assert not analyzers.engine.reconfirm_plan(plan)[0]
    plan.setup_state["timeframe_roles"] = configured
    from src import smc_strategy
    analyzers.fvg.get_active_bullish_fvgs.return_value = [_zone(**plan.setup_state["fvg"])]
    assert analyzers.engine.reconfirm_plan(plan)[0]
    smc_strategy.liquidity.get_liquidity.assert_called_with("m5")

def test_new_same_direction_event_cannot_replace_original(analyzers):
    analyzers.ms.is_choch_bullish.return_value = True
    plan = _plan(strategy="liquidity_sweep_choch")
    assert analyzers.engine.reconfirm_plan(plan)[0]
    analyzers.ms.event_identity.return_value = {"confirmation": "later"}
    assert not analyzers.engine.reconfirm_plan(plan)[0]
    del plan.setup_state["structure_event"]
    assert not analyzers.engine.reconfirm_plan(plan)[0]
