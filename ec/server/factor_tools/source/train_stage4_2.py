"""Explicitly authorized stage-4.2 training entry point; does not run on service startup."""
from factor.models.training import train
if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--resume',action='store_true');args=parser.parse_args()
    train(resume=args.resume)
