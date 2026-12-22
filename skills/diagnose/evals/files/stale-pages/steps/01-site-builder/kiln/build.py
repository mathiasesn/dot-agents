import json
from pathlib import Path

from kiln.index import Index
from kiln.render import Renderer


def build(root):
    """Bring out/ up to date. Returns the names of the pages that were rendered."""
    root = Path(root)
    renderer = Renderer(root, json.loads((root / "site.json").read_text(encoding="utf-8")))
    index = Index(root)
    rendered = []
    for path in sorted((root / "pages").rglob("*.html")):
        page = path.relative_to(root / "pages").as_posix()
        target = root / "out" / page
        if target.exists() and index.fresh(page):
            continue
        text, used = renderer.page(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        index.record(page, used)
        rendered.append(page)
    index.save()
    return rendered
