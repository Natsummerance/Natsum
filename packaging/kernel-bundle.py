"""Compatibility entry to build a native bundle or validate its locked inputs."""
import argparse
from pathlib import Path
from desktop_assets import prepare, TARGETS
from desktop_bundle import build, OUT, check_inputs


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('target', choices=TARGETS)
    cli.add_argument('--stage', type=Path)
    cli.add_argument('--check', action='store_true', help='No download or archive output')
    args = cli.parse_args()
    if args.check:
        prepare([args.target])
        check_inputs(args.target)
    else:
        build(args.target, args.stage or OUT/args.target)
