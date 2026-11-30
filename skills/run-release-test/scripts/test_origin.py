import os
import subprocess
import tempfile
from pathlib import Path

skill = (Path(__file__).resolve().parent.parent / "SKILL.md").read_text()
snippet = skill.split("Before any fill, read the current page origin", 1)[1]
snippet = snippet.split("```bash\n", 1)[1].split("\n  ```", 1)[0]

with tempfile.TemporaryDirectory() as directory:
    npx = Path(directory) / "npx"
    npx.write_text('#!/bin/sh\nprintf "%s\\n" "$MOCK_RESULT"\nexit "$MOCK_STATUS"\n')
    npx.chmod(0o755)
    env = {**os.environ, "PATH": directory + os.pathsep + os.environ["PATH"]}
    for raw, status, url, expected in [
        ('"https://example.test"', "0", "https://EXAMPLE.test:443/login", 0),
        ('"https://example.test"', "1", "https://example.test/", 1),
        ("not-json", "0", "https://example.test/", 1),
        ('"https://other.test"', "0", "https://example.test/", 1),
        ('"https://example.test"', "0", "not-a-url", 1),
    ]:
        env.update(MOCK_RESULT=raw, MOCK_STATUS=status)
        code = snippet.replace("rt-<type>", "test").replace("<config.staging_url>", url)
        result = subprocess.run(
            ["bash", "-c", code], env=env, capture_output=True, text=True, check=False
        )
        assert result.returncode == expected, (result.returncode, result.stderr)
        assert result.stdout == ("" if expected == 0 else "origin check failed\n")

print("origin checks passed")
