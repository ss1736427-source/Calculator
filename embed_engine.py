"""Synchronize the standalone HTML with the canonical browser/Node engine."""
from pathlib import Path
import re
root=Path(__file__).resolve().parent
html=root/'Calculator_preview.html'
s=html.read_text(encoding='utf-8')
engine=(root/'tariff_engine.js').read_text(encoding='utf-8')
assert '</script' not in engine.lower()
block='<script id="tariff-engine">\n'+engine+'</script>'
if '<script id="tariff-engine">' in s:
    s=re.sub(r'<script id="tariff-engine">.*?</script>',lambda _:block,s,count=1,flags=re.S)
else:
    s=s.replace('<script>',block+'\n<script>',1)
html.write_text(s,encoding='utf-8')
