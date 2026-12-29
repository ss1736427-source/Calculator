"""Immutable-original archive inventory, separate from effective tariff dates."""
import hashlib
import json
import re
from pathlib import Path
from document_router import EXTS


def saved_path(folder, entry):
    digest=entry.get("sha256","")
    if not re.fullmatch(r"[0-9a-f]{64}",digest):
        raise ValueError("Invalid document hash")
    ext=entry.get("format",".pdf")
    if ext not in EXTS:
        raise ValueError("Unsupported saved format")
    p=folder/(digest+ext)
    # Legacy journals did not always store the HTML format.
    if not p.is_file() and (folder/(digest+".html")).is_file():
        p=folder/(digest+".html")
    if not p.is_file():
        raise FileNotFoundError("Saved document missing")
    return p


def reviewed_document_scope(source, digest, integrity):
    """Reviewed scope applies only to identical, SHA-256 verified originals."""
    if integrity != 'SHA256_OK' or not re.fullmatch(r'[a-f0-9]{64}', digest or ''):
        return None
    review=source.get('reviewed_document_scopes',{}).get(digest)
    if not isinstance(review,dict) or review.get('kind')!='TRAINING_SERVICES':
        return None
    return {**review,'status':'OUT_OF_FLIGHT_SCOPE','basis':'ORIGINAL_ALL_PAGES_VISUALLY_REVIEWED'}


def build_index(sources,root):
    versions=[];verified={}
    for source in sources:
        folder=root/source["id"];journal=folder/"versions.json"
        if not journal.is_file():continue
        histories=json.loads(journal.read_text(encoding="utf-8"))
        # Normalize percent-encoding for comparing a manually supplied source against online observations.
        from urllib.parse import urlsplit,unquote
        def source_key(url):
            p=urlsplit(url)
            return p.scheme,p.netloc,unquote(p.path),p.query
        online_latest={source_key(u):h[-1]['sha256'] for u,h in histories.items() if not u.startswith('manual:') and h}
        linked_hashes={e['sha256'] for u,h in histories.items() for e in h
                       if not u.startswith('manual:') or e.get('final_url')}
        for url,history in histories.items():
            for i,entry in enumerate(history):
                digest=entry.get("sha256","")
                status="UNKNOWN";filename=None
                try:
                    path=saved_path(folder,entry);key=(source["id"],path.name)
                    if key not in verified:
                        verified[key]=hashlib.sha256(path.read_bytes()).hexdigest()==digest
                    status="SHA256_OK" if verified[key] else "HASH_MISMATCH"
                    filename=path.name
                except (ValueError,OSError) as exc:status=str(exc)
                manual=url.startswith('manual:')
                source_url=entry.get("final_url",url)
                latest=i==len(history)-1
                if manual and not source_url and digest in linked_hashes:latest=False
                if manual and source_url and source_key(source_url) in online_latest:
                    latest=latest and online_latest[source_key(source_url)]==digest
                extraction={}
                try:
                    if not re.fullmatch(r'[a-f0-9]{64}',digest):raise ValueError('Invalid hash')
                    record=json.loads((folder/(digest+'.extraction.json')).read_text(encoding='utf-8'))
                    if record.get('sha256')==digest:extraction={k:record.get(k) for k in ('candidates','issues','processed_at')}
                except (OSError,ValueError,TypeError):pass
                scope=reviewed_document_scope(source,digest,status)
                versions.append({"airport":source["id"],"url":source_url if manual else url,"final_url":source_url,
                                 "sha256":digest,"observed_at":entry.get("observed_at","UNKNOWN"),
                                 "version":i+1,"latest_for_url":latest,
                                 "acquisition":"MANUAL_IMPORT" if manual else "ONLINE","source_url_status":("DECLARED" if source_url else "UNCONFIRMED") if manual else "ONLINE","original_name":entry.get("original_name"),"extraction":extraction,
                                 "local_file":filename,"integrity":status,**({"document_scope_review":scope} if scope else {})})
    return {"versions":versions,"summary":{"observations":len(versions),
              "unique_originals":len(verified),"sha256_ok":sum(verified.values()),
              "non_verified_observations":sum(v["integrity"]!="SHA256_OK" for v in versions)}}
