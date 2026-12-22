import sys

from kiln.build import build

if __name__ == "__main__":
    pages = build(sys.argv[1] if len(sys.argv) > 1 else ".")
    print(f"rendered {len(pages)} pages")
