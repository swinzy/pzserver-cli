import sys

if sys.version_info < (3, 11):
    sys.exit("pz-server needs Python 3.11 or later; this is %d.%d." % sys.version_info[:2])

from pzserver.cli import run

if __name__ == "__main__":
    run()
