"""Research prototype. No publication or verified-tariff claims."""
import argparse, csv, datetime as dt, hashlib, json, re, ssl, sys, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit, quote, unquote
from urllib.request import Request, build_opener, HTTPRedirectHandler, HTTPSHandler
from urllib.error import URLError, HTTPError
from http.client import IncompleteRead, RemoteDisconnected
from html.parser import HTMLParser
from decimal import Decimal, InvalidOperation
from tariff_parser import extract_rows, extract_pdf
from document_router import detect, extract, EXTS, decode
from source_discovery import ranked_links, DiscoveryQueue
import extraction_cache

ROOT=Path(__file__).resolve().parent
LIMIT=20*1024*1024
def now(): return dt.datetime.now(dt.timezone.utc).isoformat()
def clean(s): return ' '.join((s or '').split())
def allowed(url, hosts):
    try:
        p=urlsplit(url); return p.scheme=='https' and p.hostname in hosts and p.username is None and p.password is None and p.port in (None,443)
    except (ValueError,TypeError):return False
def normalize_url(url):
    # Preserve valid percent-escapes and URL delimiters; encode spaces and Unicode.
    if any(ord(c)<32 or ord(c)==127 for c in url):
        raise ValueError('Control character in URL')
    p=urlsplit(url)
    def escaped(part,safe):
        return quote(re.sub(r'%(?![0-9a-fA-F]{2})','%25',part),safe=safe+'%')
    return urlunsplit((p.scheme,p.netloc,escaped(p.path,"/:@!$&'()*+,;=-._~"),escaped(p.query,"/?@:!$&'()*+,;=-._~"),''))
class SafeRedirect(HTTPRedirectHandler):
    def __init__(self,hosts): self.hosts=hosts
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if not allowed(newurl,self.hosts): raise ValueError('Redirect outside approved hosts')
        return super().redirect_request(req,fp,code,msg,headers,normalize_url(newurl))
def _download_verified(url,hosts,context):
    with build_opener(SafeRedirect(hosts),HTTPSHandler(context=context)).open(Request(url,headers={'User-Agent':'BlueSkyCharges-Research/0.5','Accept':'application/pdf,text/html,*/*'}),timeout=12) as r:
        b=r.read(LIMIT+1)
        if len(b)>LIMIT: raise ValueError('File exceeds limit')
        length=r.headers.get('Content-Length')
        if length and length.isdecimal() and len(b)<int(length):
            raise IncompleteRead(b,int(length)-len(b))
        return b,r.geturl(),r.headers.get_content_type()
def _native_context():
    import truststore
    context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_mode=ssl.CERT_REQUIRED
    context.check_hostname=True
    return context
def _issuer_error(exc):
    reason=exc.reason if isinstance(exc,URLError) else exc
    return isinstance(reason,ssl.SSLCertVerificationError) and getattr(reason,'verify_code',None) in (20,21)
def download(url,hosts):
    """Retry transient GET failures once. Respect backoff or defer to a later run."""
    for attempt in range(2):
        try:
            return _download_once(url,hosts)
        except (URLError,TimeoutError,ConnectionResetError,RemoteDisconnected,IncompleteRead) as exc:
            if attempt:
                raise
            delay=1
            if isinstance(exc,HTTPError):
                if exc.code not in (408,429,500,502,503,504):
                    raise
                retry=(exc.headers or {}).get('Retry-After')
                if retry is not None:
                    if not re.fullmatch('[0-9]{1,2}',retry) or int(retry)>5:
                        raise
                    delay=max(delay,int(retry))
                elif exc.code==429:
                    raise
            elif isinstance(exc,URLError) and not isinstance(exc.reason,(TimeoutError,ConnectionResetError,RemoteDisconnected)):
                raise
            time.sleep(delay)


def _download_once(url, hosts):
    if not allowed(url,hosts): raise ValueError('Unapproved URL')
    url=normalize_url(url)
    try:
        return _download_verified(url,hosts,ssl.create_default_context())
    except (URLError,ssl.SSLCertVerificationError) as exc:
        # Windows CryptoAPI can complete a missing intermediate chain.
        # Only issuer-chain failures trigger the verified native retry.
        if sys.platform!='win32' or not _issuer_error(exc): raise
        try:
            return _download_verified(url,hosts,_native_context())
        except Exception as native_error:
            raise RuntimeError(f'Default TLS issuer verification failed; Windows native verified retry failed: {native_error}') from native_error
class Links(HTMLParser):
    def __init__(self): super().__init__(); self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=='a':
            href=dict(attrs).get('href','')
            if href: self.links.append(href)
def pdf_links(html,base,hosts):
    parser=Links(); parser.feed(html)
    result=set()
    for x in parser.links:
        if any(ord(c)<32 or ord(c)==127 for c in x): continue
        try:
            u=urljoin(base,x)
            if allowed(u,hosts) and Path(urlsplit(u).path).suffix.lower() in EXTS - {'.html','.htm'}:
                result.add(normalize_url(u))
        except ValueError: continue
    return sorted(result)
def parse_decimal(s):
    from tariff_parser import decimal
    return decimal(s)
def save_json(p,obj):
    temp=p.with_name(p.name+'.tmp');temp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(p)
def is_tariff_url(source,url):
    prefix=source.get('tariff_path_prefix')
    return not prefix or urlsplit(url).path.lower().startswith(prefix.lower())
def parse_document(path,source,url,digest,folder,ocr=False,tessdata=None):
    meta={'airport':source['id'],'url':url,'sha256':digest}
    if source.get('international_profile') and path.suffix in ('.html','.pdf'):
        from international_tariffs import extract_profile
        items,issues,evidence=extract_profile(path,meta)
    else:
        items,issues,evidence=(extract_pdf if path.suffix=='.pdf' else extract)(path,meta,ocr=ocr,tessdata=tessdata)
    evidence_path=folder/(digest+'.evidence.json');diagnostic=folder/(digest+'.extraction.json')
    # A weaker replay (e.g. OCR languages no longer available) cannot destroy
    # the material supporting retained candidates from the same immutable original.
    prior_count=0
    try:
        prior=json.loads(diagnostic.read_text(encoding='utf-8'))
        prior_count=max(prior.get('candidates',0),prior.get('retained_evidence_count',0))
    except (OSError,ValueError,TypeError):pass
    preserve=evidence_path.is_file() and (not items or len(items)<prior_count)
    if not preserve:
        from row_evidence import bind_rows
        manifest=bind_rows(items,evidence)
        save_json(evidence_path,{'url':url,'sha256':digest,'pages':evidence,'row_manifest':manifest})
    save_json(diagnostic,{'sha256':digest,'candidates':len(items),'issues':issues,'processed_at':now(),
                         'retained_evidence_count':prior_count if preserve else len(items)})
    return items,issues
def online_parse(path,source,url,digest,folder,ocr,tessdata,signature):
    if signature and source.get('international_profile'):signature+=':intl-v1'
    cached=extraction_cache.load(folder,source['id'],digest,signature,path)
    if cached is not None:
        items,issues=cached
        return [{**row,'url':url} for row in items],issues,'HIT'
    items,issues=parse_document(path,source,url,digest,folder,ocr,tessdata)
    extraction_cache.save(folder,source['id'],digest,signature,path,items,issues,save_json)
    return items,issues,'MISS'

def collect(source,root,ocr=False,tessdata=None):
    folder=root/source['id']; folder.mkdir(parents=True,exist_ok=True)
    journal=folder/'versions.json'; old=json.loads(journal.read_text(encoding='utf-8')) if journal.exists() else {}
    queue_file=folder/'discovery_queue.json'
    queue_state=json.loads(queue_file.read_text(encoding='utf-8')) if queue_file.exists() else {}
    policy=source.get('queue_policy')
    if policy and queue_state.get('policy')!=policy:
        # Keep attempt history, discard the obsolete broad-discovery pending queue.
        queue_state={'attempts':queue_state.get('attempts',{})}
    if source.get('direct_only'):queue_state={'attempts':queue_state.get('attempts',{})}
    queue=DiscoveryQueue(queue_state,allowed,source['hosts'],normalize_url,source['urls'])
    def persist_queue():
        save_json(queue_file,{**queue.state(),'policy':policy})
    events=[]; records=[]; parsed=set(); failed_downloads=[]
    signature=extraction_cache.fingerprint(ocr,tessdata)
    if source.get('discovery') and not source.get('direct_only'):
        for host in source['hosts']:queue.add('https://'+host+'/',55)
    budget=source.get('max_pages',15)
    if not isinstance(budget,int) or not 1<=budget<=100: raise ValueError('max_pages must be 1..100')
    while queue.pending and len(queue.seen)<budget:
        url=queue.pop(now())
        try:
            data,final_url,typ=download(url,source['hosts'])
            digest=hashlib.sha256(data).hexdigest(); prior=old.get(url,[])
            state='UNCHANGED' if prior and prior[-1]['sha256']==digest else 'NEW' if not prior else 'CHANGED'
            ext=detect(data,final_url,typ)
            if ext=='.bin': raise ValueError('Unsupported content type: '+typ)
            if ext=='.html' and Path(unquote(urlsplit(url).path)).suffix.lower() in EXTS-{'.html','.htm'}:
                raise ValueError('Expected document, received HTML (download page or access error); use manual original import')
            path=folder/(digest+ext)
            if not path.is_file() or extraction_cache.sha(path)!=digest:
                temp=path.with_name(path.name+'.tmp');temp.write_bytes(data);temp.replace(path)
            entry={'url':url,'final_url':final_url,'sha256':digest,'observed_at':now(),'format':ext,'tariff_candidate':bool(source.get('document_pattern') and ext!='.html')}
            if state!='UNCHANGED': old.setdefault(url,[]).append(entry)
            event={**entry,'state':state,'format':ext,'issues':[],'candidates':0}
            if ext!='.html':
                if digest in parsed:
                    event['duplicate_content']=True; events.append(event);save_json(journal,old);persist_queue();continue
                from archive_index import reviewed_document_scope
                scope=reviewed_document_scope(source,digest,'SHA256_OK')
                if scope:
                    # Keep verified original and URL history, but do not parse training prices as flight tariffs.
                    items,issues=[],[]
                    event['document_scope_review']=scope
                else:
                    items,issues,hit=online_parse(path,source,final_url,digest,folder,ocr,tessdata,signature)
                    event['extraction_cache']=hit
                for row in items:row['observed_at']=prior[-1].get('observed_at','UNKNOWN') if state=='UNCHANGED' else entry['observed_at']
                parsed.add(digest); records.extend(items); event.update(candidates=len(items),issues=issues)
            else:
                items,issues=parse_document(path,source,final_url,digest,folder,ocr,tessdata)
                if digest not in parsed:
                    for row in items:row['observed_at']=prior[-1].get('observed_at','UNKNOWN') if state=='UNCHANGED' else entry['observed_at']
                    records.extend(items); parsed.add(digest); event.update(candidates=len(items))
                html=decode(data);links=pdf_links(html,final_url,source['hosts'])
                scores=ranked_links(html,final_url,source['hosts'],allowed,normalize_url,EXTS-{'.html','.htm'},source.get('tariff_path_prefix'),source.get('document_pattern'),source.get('require_tariff_document_signal',False))
                relevant={u:score for u,score in scores.items() if u in links and is_tariff_url(source,u)}
                event['pdf_links']=len(links);event['tariff_links']=len(relevant);event['excluded_supplementary_links']=len(links)-len(relevant)
                if not source.get('direct_only'):queue.add_many(relevant)
                if source.get('discovery') and not source.get('direct_only'):
                    discovered={u:score for u,score in scores.items() if u not in links}
                    queue.add_many(discovered);event['discovered_links']=len(discovered)
                if items or not links or source.get('direct_only'): event['issues'].extend(issues)
            events.append(event)
        except Exception as e:
            events.append({'url':url,'state':'ERROR','observed_at':now(),'error':str(e)});queue.defer(url)
            failed_downloads.append(url)
        save_json(journal,old);persist_queue()
        time.sleep(.4)
    # A failed online request is not a successful fresh observation. Reuse
    # only a hash-verified saved document from that exact URL, if available.
    from archive_index import saved_path
    for url in failed_downloads:
        fallback='ONLINE_FAILED_USE_SAVED_ORIGINAL'
        if old.get(url):
            entry=old[url][-1]
        elif source.get('international_profile') and url in source['urls']:
            # Only one unambiguous declared copy. Never choose between
            # competing uploads by file date or infer a missing origin.
            matches=[versions[-1] for key,versions in old.items()
                     if key.startswith('manual:') and versions
                     and versions[-1].get('acquisition')=='MANUAL_IMPORT'
                     and versions[-1].get('source_url_status')=='DECLARED'
                     and versions[-1].get('final_url')==url]
            if len(matches)!=1:continue
            entry=matches[0]
            fallback='ONLINE_FAILED_USE_MANUAL_ORIGINAL'
        else:continue
        digest=entry['sha256']
        if digest in parsed or (entry.get('format') in ('.html','.htm') and not source.get('international_profile')) or not is_tariff_url(source,url):continue
        try:
            path=saved_path(folder,entry)
        except (ValueError,OSError):continue
        items,event=_offline_one((path,source,url,entry,folder,ocr,tessdata),signature)
        records.extend(items);events.append({**event,'fallback':fallback,'acquisition':entry.get('acquisition','ONLINE')})
        parsed.add(digest)
    # VVO rotates file UUIDs even when the displayed document name is
    # unchanged. For failed document URLs, try exact decoded filename matches
    # from approved prior URLs; never claim that the new URL was downloaded.
    if source.get('recover_saved_tariffs'):
        failed_names={Path(unquote(urlsplit(u).path)).name.casefold() for u in failed_downloads
                      if Path(unquote(urlsplit(u).path)).suffix.lower() in EXTS-{'.html','.htm'}}
        for url,history in old.items():
            if not history or url.startswith('manual:') or not allowed(url,source['hosts']):continue
            if Path(unquote(urlsplit(url).path)).name.casefold() not in failed_names:continue
            entry=history[-1];digest=entry['sha256']
            if digest in parsed or entry.get('format') in ('.html','.htm'):continue
            try:path=saved_path(folder,entry)
            except (ValueError,OSError):continue
            items,event=_offline_one((path,source,url,entry,folder,ocr,tessdata),signature)
            records.extend(items);events.append({**event,'fallback':'ONLINE_FAILED_RECOVER_PRIOR_DOCUMENT_NAME'})
            parsed.add(digest)
    # VVO may move PDFs to new media URLs. If online did not yield any
    # tariffs, recover only previously inventoried tariff originals, never
    # procurement documents. Their acquisition date remains unchanged.
    if source.get('recover_saved_tariffs') and not records and any(e['state']=='ERROR' for e in events):
        for url,history in old.items():
            if not history or url.startswith('manual:') or not allowed(url,source['hosts']):continue
            entry=history[-1];digest=entry['sha256']
            if digest in parsed or entry.get('format') in ('.html','.htm'):continue
            if not (entry.get('tariff_candidate') or re.search(source['document_pattern'],unquote(urlsplit(url).path),re.I)):continue
            try:path=saved_path(folder,entry)
            except (ValueError,OSError):continue
            items,event=_offline_one((path,source,url,entry,folder,ocr,tessdata),signature)
            records.extend(items);events.append({**event,'fallback':'ONLINE_FAILED_RECOVER_PRIOR_TARIFF_URL'})
            parsed.add(digest)
    save_json(journal,old);persist_queue()
    return {'airport':source['id'],'scope':source['scope'],'coverage':'NOT_CONFIRMED','events':events,'queue_remaining':len(queue.state()['pending']),'records':records}
def _offline_one(task,signature=None):
    path,source,url,entry,folder,ocr,tessdata=task
    digest=entry['sha256']
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise ValueError('Saved document hash mismatch')
        from archive_index import reviewed_document_scope
        scope=reviewed_document_scope(source,digest,'SHA256_OK')
        if scope:
            return [],{'url':entry.get('final_url',url),'sha256':digest,'state':'LOCAL_REPLAY','format':path.suffix,'issues':[],'candidates':0,'document_scope_review':scope}
        if signature:
            items,issues,hit=online_parse(path,source,entry.get('final_url',url),digest,folder,ocr,tessdata,signature)
        else:
            items,issues=parse_document(path,source,entry.get('final_url',url),digest,folder,ocr,tessdata)
            hit=None
        for row in items:row['observed_at']=entry.get('observed_at','UNKNOWN')
        return items,{'url':entry.get('final_url',url),'sha256':digest,'state':'LOCAL_REPLAY','format':path.suffix,'issues':issues,'candidates':len(items),**({'extraction_cache':hit} if hit else {})}
    except Exception as e:return [],{'url':url,'state':'ERROR','error':str(e)}
def collect_offline(source,root,ocr=False,tessdata=None,all_versions=False,workers=1):
    from archive_index import saved_path
    folder=root/source['id']; journal=folder/'versions.json'; events=[];records=[];tasks=[]
    if not journal.exists():
        return {'airport':source['id'],'scope':source['scope'],'coverage':'NOT_CONFIRMED','events':[{'state':'ERROR','error':'No saved versions.json'}],'queue_remaining':0,'records':[]}
    old=json.loads(journal.read_text(encoding='utf-8')); processed=set()
    for url,versions in sorted(old.items(),key=lambda uv:0 if not uv[0].startswith('manual:') else 1 if uv[1] and uv[1][-1].get('final_url') else 2):
        if not versions:continue
        if not url.startswith('manual:') and not is_tariff_url(source,url):
            events.append({'url':url,'state':'SKIPPED_SUPPLEMENTARY'});continue
        for entry in (versions if all_versions else versions[-1:]):
            if source.get('document_pattern') and not url.startswith('manual:') and not entry.get('tariff_candidate'):
                path_name=unquote(urlsplit(url).path)
                if not re.search(source['document_pattern'],path_name,re.I) and url not in source['urls']:
                    events.append({'url':url,'state':'SKIPPED_SUPPLEMENTARY'});continue
                if entry.get('format') in ('.html','.htm'):
                    events.append({'url':url,'state':'SKIPPED_SUPPLEMENTARY'});continue
            try:
                path=saved_path(folder,entry);digest=entry['sha256']
            except (ValueError,OSError) as exc:
                events.append({'url':url,'state':'ERROR','error':str(exc)});continue
            if digest in processed:continue
            processed.add(digest);tasks.append((path,source,url,entry,folder,ocr,tessdata))
    # Process isolation, not threads: PyMuPDF table analysis is not thread-safe.
    if workers>1 and len(tasks)>1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results=list(pool.map(_offline_one,tasks))
    else:results=list(map(_offline_one,tasks))
    for items,event in results:
        records.extend(items);events.append(event)
    return {'airport':source['id'],'scope':source['scope'],'coverage':'NOT_CONFIRMED','events':events,'queue_remaining':0,'records':records}
def merge_candidates(path, incoming, fields):
    """Retain previous document extractions across queue slices and airport runs.
    A successful extraction replaces that immutable document, not the database.
    Empty or smaller replays cannot erase a previously extracted larger set.
    """
    from collections import defaultdict
    previous=defaultdict(list); batch=defaultdict(list)
    key=lambda r:(r.get('airport'),r.get('sha256'))
    if path.is_file():
        with path.open(encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f,delimiter=';'):previous[key(r)].append(r)
    for r in incoming:
        # Keep CSV representation consistent for newly collected rows.
        batch[key(r)].append(r)
    for k,items in batch.items():
        if len(items)>=len(previous[k]):previous[k]=items
    rows=[r for group in previous.values() for r in group]
    temp=path.with_suffix('.csv.tmp')
    with temp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,delimiter=';',extrasaction='ignore');w.writeheader()
        for row in rows:
            w.writerow({k:("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v) for k,v in row.items()})
    temp.replace(path)
    return rows

CANDIDATE_FIELDS=['airport','url','sha256','page','table_bbox','row','item','label','context','unit','rate','rate_raw','rate_kind','currency','vat','role','effective_date','document_effective_hint','row_note','conditions','status','calculable','service_code_hint','unit_code_hint','date_candidate','date_basis','date_state','document_scope_hint','extraction_method','row_bbox','rate_bbox','note_bbox','ocr_rate_confidence','ocr_review','ocr_backend','row_evidence_hash','observed_at','archive_only']

def main(argv=None):
    parser=argparse.ArgumentParser(); parser.add_argument('--output',type=Path,default=ROOT/'output'); parser.add_argument('--sources',type=Path,default=ROOT/'sources.json'); parser.add_argument('--airport',type=str); parser.add_argument('--offline',action='store_true',help='Replay previously downloaded PDFs without network'); parser.add_argument('--ocr',action=argparse.BooleanOptionalAction,default=True,help='Extract Russian/English OCR table candidates for review'); parser.add_argument('--tessdata',type=str);parser.add_argument('--all-versions',action='store_true',help='Replay every archived version into separate archive files (offline only)');parser.add_argument('--workers',type=int,choices=range(1,5),default=1,help='Offline process count, 1..4'); args=parser.parse_args(argv)
    if args.all_versions and not args.offline:parser.error('--all-versions requires --offline')
    from ocr_support import locate_tessdata
    args.tessdata=locate_tessdata(args.tessdata)
    root=args.output; root.mkdir(parents=True,exist_ok=True)
    configured=json.loads(args.sources.read_text(encoding='utf-8')); sources=configured
    if args.airport:
        sources=[x for x in sources if x['id']==args.airport.upper()]
        if not sources: parser.error('Unknown airport in sources.json')
    results=[]
    for x in sources:
        print(f"AIRPORT START {x['id']} · {'OFFLINE' if args.offline else 'ONLINE'}",flush=True)
        result=(collect_offline(x,root,args.ocr,args.tessdata,args.all_versions,args.workers)
                if args.offline else collect(x,root,args.ocr,args.tessdata))
        results.append(result)
        print(f"AIRPORT END {x['id']} · {len(result['records'])} candidates",flush=True)
    from archive_index import build_index
    archive=build_index(configured,root);save_json(root/'archive_index.json',archive)
    from tariff_normalizer import enrich
    rows=[enrich(r) for x in results for r in x.pop('records')]
    for r in rows:r['archive_only']=args.all_versions
    has_errors=any(e['state']=='ERROR' for x in results for e in x['events'])
    incomplete=has_errors or any(x['queue_remaining'] or not sum(e.get('candidates',0) for e in x['events']) or any(e.get('issues') for e in x['events']) for x in results)
    run_status='NO_CANDIDATES' if not rows else 'PARTIAL' if incomplete else 'CANDIDATES_EXTRACTED'
    prefix='archive_' if args.all_versions else ''
    save_json(root/(prefix+'report.json'),{'created_at':now(),'collector_version':'0.9-dev4','mode':'ARCHIVE_REPLAY' if args.all_versions else 'OFFLINE' if args.offline else 'ONLINE','run_status':run_status,'publication':'BLOCKED','sources':results,'configured_airports':[s['id'] for s in configured],'candidates':len(rows),'archive':archive['summary']})
    fields=CANDIDATE_FIELDS
    merged=merge_candidates(root/(prefix+'candidates.csv'),rows,fields)
    from catalog_index import reindex
    catalog=reindex(root,configured)
    print('Batch:',len(rows),'retained document rows:',len(merged))
    print('CATALOG:',catalog['rows'],'rows; publication BLOCKED')
    for x in results:
        print(x['airport'], 'cache hits:',sum(e.get('extraction_cache')=='HIT' for e in x['events']),'documents:',sum(e.get('format')=='.pdf' for e in x['events']),'outside flight scope:',sum(bool(e.get('document_scope_review')) for e in x['events']),'errors:',sum(e['state']=='ERROR' for e in x['events']),'candidates:',sum(e.get('candidates',0) for e in x['events']))
    print('PUBLICATION BLOCKED; REVIEW candidates:',len(rows))
    print('RUN STATUS:',run_status)
    return 2 if not rows else 3 if run_status=='PARTIAL' else 0
if __name__=='__main__':
    from collector_service import worker_lock
    probe=argparse.ArgumentParser(add_help=False);probe.add_argument('--output',type=Path,default=ROOT/'output')
    opts,_=probe.parse_known_args()
    with worker_lock(opts.output) as acquired:
        if not acquired:sys.exit('Background collector active; use collector_service.py --request online/offline')
        sys.exit(main())

