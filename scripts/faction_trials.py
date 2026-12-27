"""Compare default automatic founding with opt-in independent consent, same seed."""
import argparse
from pathlib import Path
from scripts.loss_trials import run

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed",type=int,required=True)
    p.add_argument("--days",type=int,default=12)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--persistent",action="store_true",help="reuse each person's first draw for an unchanged proposal")
    a=p.parse_args()
    for mode in ("baseline","consent"):
        flag=("founding_consent_v2" if a.persistent else True) if mode=="consent" else False
        run(a.out/mode,a.seed,True,a.days,"reclaim",founding_consent=flag)
if __name__=="__main__":main()
