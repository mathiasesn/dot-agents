import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

script = Path(__file__).with_name("extract_rows.py")
header = "_id,ID,Type,Task,Test method\n"

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    source = root / "input.csv"
    out = root / "output"

    def run(body, destination=out):
        source.write_text(body, encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-I", str(script), str(source), str(destination)],
            capture_output=True,
            text=True,
            check=False,
        )

    result = run(header + '1,TS-1,Account,"line one\nline two",\n')
    assert result.returncode == 0, result.stderr
    assert "1 rows ->" in result.stdout and "group-account.json" in result.stdout
    with (out / "release-test.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["Task"] == "line one\nline two" and rows[0]["Test method"] == ""
    assert json.loads((out / "group-account.json").read_text())["rows"] == rows
    before = {f.name: f.read_bytes() for f in out.iterdir()}

    for invalid in [
        header + '1,TS-1,Account,"unfinished\n',
        header + "1,TS-1,Account,missing\n",
        header + "1,TS-1,Account,extra,manual,cell\n",
        header + "1,TS-1,Account,one,manual\n\n2,TS-2,Account,two,manual\n",
    ]:
        result = run(invalid)
        assert result.returncode != 0 and result.stdout == "" and result.stderr
        assert {f.name: f.read_bytes() for f in out.iterdir()} == before
        absent = root / "absent"
        result = run(invalid, absent)
        assert result.returncode != 0 and result.stdout == "" and not absent.exists()

    collision = header + "2,TS-2,Account,second,manual\n3,TS-3,account,third,manual\n"
    too_long = header + f"2,TS-2,{'a' * 300},second,manual\n"
    for invalid, message in [(collision, "both map"), (too_long, "too long")]:
        result = run(invalid)
        assert (
            result.returncode != 0 and result.stdout == "" and message in result.stderr
        )
        assert {f.name: f.read_bytes() for f in out.iterdir()} == before
        result = run(invalid, absent)
        assert result.returncode != 0 and result.stdout == "" and not absent.exists()

    result = run(header + "2,TS-2,Billing,second,manual\n")
    assert result.returncode == 0 and "group-billing.json" in result.stdout
    assert not (out / "group-account.json").exists()
    assert (out / "group-billing.json").exists()

print("CSV and group checks passed")
