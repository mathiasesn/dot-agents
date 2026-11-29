import argparse

from exporter.api import export_endpoint


def main(argv=None):
    parser = argparse.ArgumentParser(prog="exporter")
    parser.add_argument("user_id", type=int)
    parser.add_argument("--out", default="-", help="file to write, - for stdout")
    args = parser.parse_args(argv)
    status, _, body = export_endpoint(args.user_id)
    if status != 200:
        raise SystemExit(body)
    if args.out == "-":
        print(body, end="")
    else:
        with open(args.out, "w") as f:
            f.write(body)


if __name__ == "__main__":
    main()
