import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("save_dataset.py")


class DatasetMetadataTest(unittest.TestCase):
    def test_invalid_metadata_does_not_touch_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec_path = root / "spec.json"
            output = root / "out"
            spec = {
                "name": "sample",
                "examples": [
                    {
                        "input": "1+1?",
                        "grading": {"method": "exact_match", "answer": "2"},
                    }
                ],
            }

            def run():
                spec_path.write_text(json.dumps(spec), encoding="utf-8")
                return subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPT),
                        "--spec",
                        str(spec_path),
                        "--out-dir",
                        str(output),
                        "--force",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )

            self.assertEqual(run().returncode, 0)
            original = {p.name: p.read_bytes() for p in (output / "sample").iterdir()}
            for field, value in (
                ("task_description", 12),
                ("readme", "bad"),
                ("readme.purpose", 12),
                ("readme.how_to_run", []),
                ("readme.notes", {}),
            ):
                with self.subTest(field=field):
                    if field.startswith("readme."):
                        spec["readme"] = {field.split(".")[1]: value}
                    else:
                        spec[field] = value
                    result = run()
                    spec.pop("readme", None)
                    spec.pop("task_description", None)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(field, result.stderr)
                    self.assertEqual(
                        original,
                        {p.name: p.read_bytes() for p in (output / "sample").iterdir()},
                    )


if __name__ == "__main__":
    unittest.main()
