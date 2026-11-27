import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import pandas as pd
import pytest
from src.backtesting.history import aggregate, read_bars
from src.backtesting.plans import ReplayPlans
from tools.history_replay import evaluate


def source(tmp_path, times):
    file = tmp_path / "bars.tsv"
    frame = pd.DataFrame(
        {
            "<DATE>": times.strftime("%Y.%m.%d"),
            "<TIME>": times.strftime("%H:%M:%S"),
            "<OPEN>": 2000.0,
            "<HIGH>": 2000.1,
            "<LOW>": 1999.9,
            "<CLOSE>": 2000.0,
        }
    )
    frame.to_csv(file, sep="\t", index=False)
    return file


def test_partial_bucket_and_last_closed(tmp_path):
    from src.backtesting.engine import BacktestDataProvider

    t = pd.date_range("2024-01-01", periods=10, freq="5min").delete(4)
    f = source(tmp_path, t)
    d = read_bars(
        f, "m5", "America/New_York", "2024-01-01T05:46:00Z", "fixture", "GOLD", True
    )
    assert d.metadata["sha256"] == sha256(f.read_bytes()).hexdigest()
    assert (d.metadata["missing_grid_slots"], d.metadata["excluded_at_cutoff"]) == (
        1,
        1,
    )
    fifteen = aggregate(d.bars, "m5", "m15", "America/New_York")
    assert list(fifteen.index.minute) == [0, 30]
    p = BacktestDataProvider({"m15": fifteen})
    p.set_current_time(pd.Timestamp("2024-01-01T05:14Z"))
    assert not p.get_closed_candles("m15")
    p.set_current_time(pd.Timestamp("2024-01-01T05:29Z"))
    assert len(p.get_closed_candles("m15")) == 1


@pytest.mark.parametrize("minutes", [[0, 0], [5, 0], [2, 7]])
def test_reject_bad_grid(tmp_path, minutes):
    times = pd.DatetimeIndex(
        [pd.Timestamp("2024-01-01") + pd.Timedelta(minutes=i) for i in minutes]
    )
    with pytest.raises(ValueError):
        read_bars(
            source(tmp_path, times), "m5", "UTC", "2024-01-02T00:00Z", "fixture", "GOLD"
        )


def test_waiting_expiry_reconfirmation_and_deduplication():
    book = ReplayPlans(1)
    time = pd.Timestamp("2024-01-02T12:00Z")

    def signal(tag):
        return SimpleNamespace(
            symbol="GOLD",
            strategy=SimpleNamespace(value="s"),
            direction=SimpleNamespace(value="BUY"),
            entry_price=100,
            sl_price=90,
            tp_price=120,
            setup_state={"id": tag},
        )

    class Strategy:
        def refresh_context(self):
            pass

        def reconfirm_plan(self, p):
            return p.setup_state["id"] == "valid", "rechecked"

    valid = signal("valid")
    for sig in [valid, valid, signal("invalid")]:
        book.offer(sig, time)
    assert not list(book.triggers(time, 100, 101, Strategy(), True))
    assert [
        s
        for _, s in book.triggers(
            time + pd.Timedelta(minutes=5), 99, 100, Strategy(), True
        )
    ] == [valid]
    book.offer(valid, time)
    book.offer(signal("old"), time)
    assert not list(
        book.triggers(time + pd.Timedelta(hours=1), 99, 100, Strategy(), True)
    )
    assert [r["state"] for r in book.events] == [
        "WAITING",
        "WAITING",
        "RECONFIRMED",
        "INVALIDATED",
        "WAITING",
        "EXPIRED",
    ]


def test_flat_replay_all_strategies_and_split(tmp_path):
    cfg = json.loads(Path("config/replay.synthetic.json").read_text())
    t = pd.date_range("2023-12-10", "2024-01-02 11:55", freq="5min")
    data = read_bars(source(tmp_path, t), **cfg["dataset"])
    evaluate(data, cfg, tmp_path / "report")
    report = json.loads((tmp_path / "report/report.json").read_text())
    assert len(report["runs"]) == 35
    for run in report["runs"]:
        assert (
            run["ledger"] == []
            and run["final_balance"] == 10000
            and run["marked_drawdown"] == 0
        )
    assert (tmp_path / "report/summary.html").exists()


def test_observed_tick_order_and_variable_spread(tmp_path):
    from src.backtesting.engine import BacktestEngine

    path = tmp_path / "ticks.csv"
    path.write_text(
        "time,bid,ask\n2024-01-02 10:00:00.100,100,101\n2024-01-02 10:00:00.100,99,101\n2024-01-02 10:04:59.000,110,111\n"
    )
    data = read_bars(path, "tick", "UTC", "2024-01-02T10:05Z", "fixture", "GOLD", True)
    assert data.bars.iloc[0]["close"] == 110.5
    engine = BacktestEngine()
    engine.ticks, engine.pip_value = data.ticks, 1
    events = list(engine._events(data.bars, 0))
    assert [e[2]["close"] for e in events] == [100.5, 100, 110.5]
    assert [e[3] for e in events] == [1, 2, 1] and [e[0] for e in events] == [
        True,
        False,
        False,
    ]


def test_forward_never_trains_on_validation_or_holdout():
    from src.backtesting.validation import windows, sequence_risk

    w = list(
        windows(
            "2024-01-01T00:00Z",
            "2024-01-10T00:00Z",
            "2024-01-15T00:00Z",
            "2024-01-17T00:00Z",
            3,
            2,
        )
    )
    holdout = w[-1]
    assert len(w) == 8 and all(
        t[2] == f[1] and f[2] <= holdout[1] for t, f in zip(w[1:-1:2], w[2:-1:2])
    )
    assert sequence_risk([1, -2] * 20, 100, 1) == sequence_risk([1, -2] * 20, 100, 1)
    assert sequence_risk([], 100, 1)["status"] == "insufficient observations"


def test_financing_charged_on_crossed_broker_rollover():
    from src.backtesting.engine import BacktestEngine

    e = BacktestEngine()
    e.risk_config = SimpleNamespace(broker_day_rollover_hour_utc=22)
    e._cost_config = {"swap_enabled": True, "swap_unit": "usd_per_lot_per_day"}
    e._broker_spec = {"swap_long": -4, "swap_short": 1}
    e.swap_weights = [1, 1, 3, 1, 1, 0, 0]
    assert (
        e._apply_swap(
            "BUY",
            0.5,
            pd.Timestamp("2024-01-03T21:59Z"),
            pd.Timestamp("2024-01-03T22:01Z"),
        )
        == -6
    )
    assert (
        e._apply_swap(
            "SELL",
            0.5,
            pd.Timestamp("2024-01-03T22:00Z"),
            pd.Timestamp("2024-01-03T22:01Z"),
        )
        == 0
    )


def test_generated_market_produces_reconfirmed_fill_and_costed_partial_ledger(tmp_path):
    from tools.replay_fixture import generate
    path = tmp_path / "raw market input"
    generate(path)
    settings = json.loads((path/"swing-retest.json").read_text())
    csv = path/"swing-retest.csv"
    data = read_bars(csv,**settings["dataset"])
    assert data.metadata["synthetic"] and data.metadata["sha256"] == sha256(csv.read_bytes()).hexdigest()
    out = tmp_path/"completed study"
    evaluate(data,settings,out)
    result = json.loads((out/"report.json").read_text())
    run = next(r for r in result["runs"] if r["label"]=="development")
    assert [d["state"] for d in run["decisions"]][:3] == ["WAITING","RECONFIRMED","FILLED"]
    trade, = run["ledger"]
    assert (trade["strategy"], trade["direction"]) == ("displacement_fvg","BUY")
    assert pd.Timestamp(trade["entry_time"]) == pd.Timestamp("2024-01-02T10:15Z")
    assert trade["entry_price"] == pytest.approx(2009.98)
    assert [leg["reason"] for leg in trade["legs"]] == ["PARTIAL_TP","PARTIAL_TP","END_OF_BACKTEST"]
    assert sum(leg["volume"] for leg in trade["legs"]) == pytest.approx(trade["volume"])
    assert trade["costs"]["commission"] > 0
    assert sum(leg["net"] for leg in trade["legs"]) == pytest.approx(trade["net_profit"])
    assert run["final_balance"] == pytest.approx(settings["initial_balance"] + trade["net_profit"])
    rows = pd.read_csv(out/"ledger.csv")
    exported = rows[rows.label=="development"].iloc[0]
    assert exported.net_profit == pytest.approx(trade["net_profit"])
    assert exported.commission == pytest.approx(trade["costs"]["commission"])
    assert json.loads(exported.legs) == trade["legs"]
    # A second, independent engine run with the same released code and frozen input
    # must reproduce the bytes, not just the trade count.
    repeat = tmp_path/"second study"
    evaluate(read_bars(csv,**settings["dataset"]),settings,repeat)
    for artifact in ("report.json","ledger.csv","summary.csv","summary.pdf"):
        assert (out/artifact).read_bytes() == (repeat/artifact).read_bytes()
    constrained = dict(settings, account_currency="USD", linear_margin={"leverage":1, "quote_to_account":1})
    capped = tmp_path/"cash collateral"
    evaluate(data,constrained,capped)
    denied = json.loads((capped/"report.json").read_text())["runs"][0]
    assert not denied["ledger"]
    assert any("insufficient modeled margin" in str(d) for d in denied["decisions"])
