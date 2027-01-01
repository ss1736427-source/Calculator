"""Bounded same-host discovery; prioritize tariff sources, not arbitrary site content."""
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, unquote
from pathlib import PurePosixPath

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

TARIFF=re.compile(r'тариф|прейскурант|pre[iy]skurant|сборы|сборов|tariff|charges|pricing|pricelist|rates|aip|gen[-_ .]?4',re.I)
PARTNERS=re.compile(r'авиакомпан|перевозчик|партнер|партнёр|airlines|partners|handling',re.I)
NOISE=re.compile(r'(^|[/_ -])(news|novosti|press[-_]?center|procurement|zakupki|advertising|reklama|tenders?|vacancies)([/_ .-]|$)|новост|закупк|реклам|ваканси|тендер',re.I)

def ranked_links(html,base,hosts,allowed,normalize,extensions=(),tariff_prefix=None,document_pattern=None,require_tariff_document_signal=False):
    """Return scores for likely navigation and documents. Explicit source seeds bypass this filter."""
    parser=AnchorParser();parser.feed(html);found={}
    for href,label in parser.links:
        if not href or any(ord(c)<32 or ord(c)==127 for c in href):continue
        try:
            url=normalize(urljoin(base,href)); p=urlsplit(url)
            if not allowed(url,hosts) or p.port not in (None,443):continue
            path=unquote(p.path)
            text=path+' '+unquote(p.query)+' '+label
            is_doc=PurePosixPath(path).suffix.lower() in extensions
            if NOISE.search(text) and not (tariff_prefix and path.lower().startswith(tariff_prefix.lower())):continue
            if is_doc:
                if require_tariff_document_signal and not TARIFF.search(text):continue
                if document_pattern and not re.search(document_pattern,text,re.I):continue
                if tariff_prefix and not path.lower().startswith(tariff_prefix.lower()):continue
                score=100 if TARIFF.search(text) or tariff_prefix else 45
            elif TARIFF.search(text):
                score=85
            elif PARTNERS.search(text):
                score=55
            else:
                continue
            found[url]=max(found.get(url,0),score)
        except (ValueError,TypeError):continue
    return found

def discover(html,base,hosts,allowed,normalize):
    scores=ranked_links(html,base,hosts,allowed,normalize,extensions={'.pdf'})
    return sorted(scores,key=lambda u:(-scores[u],u))


class DiscoveryQueue:
    """Persist unvisited URLs and attempt history; seeds are refreshed every run."""
    def __init__(self,state,allowed,hosts,normalize,seeds):
        self.pending={};self.retry={};self.attempts={};self.seen=set();self.allowed=allowed;self.hosts=hosts;self.normalize=normalize
        for url,ts in state.get('attempts',{}).items():
            if allowed(url,hosts) and isinstance(ts,str):self.attempts[url]=ts
        for url,priority in state.get('pending',{}).items():
            if allowed(url,hosts) and isinstance(priority,int):self.add(url,priority)
        for seed in seeds:self.add(seed,1000)
    def add(self,url,priority):
        if not self.allowed(url,self.hosts):return
        url=self.normalize(url)
        if url not in self.seen:self.pending[url]=max(self.pending.get(url,0),priority)
    def add_many(self,links):
        for url,priority in links.items():self.add(url,priority)
    def pop(self,ts):
        # Refresh explicitly configured seeds; then unattempted URLs; then oldest attempts.
        url=min(self.pending,key=lambda u:(self.pending[u]<1000,u in self.attempts,-self.pending[u],self.attempts.get(u,''),u))
        priority=self.pending.pop(url)
        self.seen.add(url);self.attempts[url]=ts
        self.last_priority=priority
        return url
    def defer(self,url):
        # Retry failed requests in a later invocation, not the current budget.
        self.retry[url]=self.last_priority
    def state(self):
        return {'pending':{**self.pending,**self.retry},'attempts':self.attempts}
