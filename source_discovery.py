"""Bounded, same-host discovery; relevance is not verification."""
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, unquote

class AnchorParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.links=[]; self.current=None
    def handle_starttag(self, tag, attrs):
        if tag=='a':
            self.current=[dict(attrs).get('href',''), '']
    def handle_data(self, data):
        if self.current is not None: self.current[1]+=' '+data
    def handle_endtag(self, tag):
        if tag=='a' and self.current is not None:
            self.links.append(self.current); self.current=None

PATTERN=re.compile(r'тариф|прейскурант|сборы|сборов|авиакомпан|перевозчик|партнер|партнёр|tariff|charges|pricing|pricelist|airlines|partners|aip|gen[-_ .]?4',re.I)

def discover(html, base, hosts, allowed, normalize):
    parser=AnchorParser(); parser.feed(html); found={}
    for href,label in parser.links:
        if not href or any(ord(c)<32 or ord(c)==127 for c in href): continue
        try:
            url=normalize(urljoin(base,href)); p=urlsplit(url)
            if not allowed(url,hosts) or p.port not in (None,443): continue
            if not PATTERN.search(unquote(p.path+' '+p.query)+' '+label): continue
            score=2 if p.path.lower().endswith('.pdf') else 1
            found[url]=max(found.get(url,0),score)
        except ValueError: continue
    return sorted(found,key=lambda u:(-found[u],u))
