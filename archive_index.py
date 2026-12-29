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


def build_index(sources,root):
    versions=[];verified={}
    for source in sources:
        folder=root/source["id"];journal=folder/"versions.json"
        if not journal.is_file():continue
        for url,history in json.loads(journal.read_text(encoding="utf-8")).items():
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
                versions.append({"airport":source["id"],"url":url,"final_url":entry.get("final_url",url),
                                 "sha256":digest,"observed_at":entry.get("observed_at","UNKNOWN"),
                                 "version":i+1,"latest_for_url":i==len(history)-1,
                                 "local_file":filename,"integrity":status})
    return {"versions":versions,"summary":{"observations":len(versions),
              "unique_originals":len(verified),"sha256_ok":sum(verified.values()),
              "non_verified_observations":sum(v["integrity"]!="SHA256_OK" for v in versions)}}
