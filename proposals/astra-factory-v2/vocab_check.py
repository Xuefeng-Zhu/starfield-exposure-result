"""Run from any directory. Exit 1 for any matching mandate line."""
import json
import re
from pathlib import Path

out = Path(__file__).resolve().parent
track = out.parent / "starfield-buildathon-2026/challenges/exposure"
spec = "\n".join(p.read_text() for p in sorted((track / "spec").glob("stage-*.md")))
terms = set(json.loads((track / "vocabulary.json").read_text()))
terms.update(re.findall(r'(?:GET|POST) (/[^\s`?,]+)', spec))
terms.update(re.findall(r'"([a-z][\w-]*)"\s*:', spec))
# Prose-only request keys, query parameters, headers and browser selectors.
terms.update("after limit as_of known role since Authorization Idempotency-Key".split())
terms.update(re.findall(r'`(exposure-\{[^`]+|data-testid)`', spec))
files = sorted((out / "mandates").glob("*.md"))
if not files or not terms or not spec:
    raise SystemExit("Missing scan inputs")
hits = 0
for term in sorted(terms):
    expr = re.compile(r'(?<!\w)' + re.escape(term) + r'(?!\w)', re.I)
    for f in files:
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if expr.search(line):
                print(f"{f.name}:{n}: {term}: {line}")
                hits += 1
print(f"{len(files)} mandates, {len(terms)} terms, {hits} hits")
raise SystemExit(bool(hits))
