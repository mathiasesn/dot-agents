import sys

from snap.site import Site
from snap.take import take

if __name__ == "__main__":
    print(f"snapshot {take(Site(sys.argv[1]))} is complete")
