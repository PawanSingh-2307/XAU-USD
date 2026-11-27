"""Generate synthetic OHLC input for inspecting the file-replay workspace (no broker API)."""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path


def generate(directory):
    """Write a synthetic dataset/profile pair into a NEW directory."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    cfg = json.loads((Path(__file__).resolve().parents[1]/"config/replay.synthetic.json").read_text())
    cfg.update(strategies=["displacement_fvg"],price_basis="mid")
    cfg["dataset"]["broker"]="Synthetic rising swings and gap/retest fixture"
    cfg["dataset"]["synthetic"]=True
    start = datetime.fromisoformat(cfg["start"])
    t = start.replace(hour=0)-timedelta(days=23)
    i = 0
    bars = []
    while t < datetime.fromisoformat(cfg["end"]):
        # Slow rising H4 pivots; smooth M5 path during the warmup interval.
        phase=i/48
        p=2000+phase*.15+3*math.sin(phase*math.pi/8)
        o,c=p-.015,p
        lo,hi=o-.06,c+.06
        n=int((t-start).total_seconds()//300)
        if -22 <= n <= 0:
            o=c=2010
            lo,hi=2009.94,2010.06
        elif n==1:
            o,c,lo,hi=2010,2014,2009.95,2014.05
        elif n==2:
            o,c,lo,hi=2014,2014.1,2013.9,2014.2
        elif n==3:
            o,c,lo,hi=2009.78,2011.5,2009.74,2011.7
        elif n>=4:
            o,c,lo,hi=2011.5,2012,2011.4,2012.2
        bars.append((t.strftime("%Y-%m-%d %H:%M:%S"),*[round(x,5) for x in (o,hi,lo,c)]))
        i+=1
        t+=timedelta(minutes=5)
    with (directory/"swing-retest.csv").open("x",newline="") as out:
        writer=csv.writer(out);writer.writerow(["time","open","high","low","close"]);writer.writerows(bars)
    (directory/"swing-retest.json").write_text(json.dumps(cfg,indent=2),encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path,help="New directory in which to create inputs; existing paths are refused")
    generate(parser.parse_args().directory)
