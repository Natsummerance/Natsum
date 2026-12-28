"""Compatibility entry for maintainers using the previous build command."""
import argparse
from desktop_assets import prepare, TARGETS


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('targets', metavar='TARGET', nargs='*')
    parser.add_argument('--check', action='store_true', help='Verify local files only')
    args = parser.parse_args()
    targets = args.targets or ['linux-x64']
    if set(targets) - set(TARGETS):
        parser.error('Supported platforms: ' + ', '.join(TARGETS))
    prepare(targets, fetch=not args.check)
