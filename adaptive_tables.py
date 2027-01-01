"""Header recognition, paired-column alignment and learning from original HTML."""
import hashlib
import json
import re
import unicodedata
from decimal import Decimal
from row_evidence import read_manifest

def key(text):
    text=re.sub(r'([a-z])([A-Z])',r'\1 \2',text or '')
    text=unicodedata.normalize('NFKC',text).casefold().replace('_',' ')
    return ' '.join(re.findall(r'[^\W_]+',text))

def gst_role(title):
    name=key(title)
    if name in ('charge','charges','service','item','description','charge description','service description'):
        return 'label'
    words=set(name.split())
    if not words or not words <= set(('gst ex excl excluding excluded exclusive before without inc incl '
                                     'included including inclusive with of fee fees price charge rate aud amount').split()):
        return None
    if 'gst' not in words:
        return None
    ex=bool(words.intersection('ex excl excluding excluded exclusive before without'.split()))
    inc=bool(words.intersection('inc incl included including inclusive with'.split()))
    return ('net' if ex else 'gross') if ex!=inc else None

def paired_grid(table):
    """Expand only a two-level *heading*. Never repeat a data cell."""
    trs=table.xpath('./tr|./thead/tr|./tbody/tr|./tfoot/tr')
    rows=[]
    split=None
    for tr in trs:
        nodes=tr.xpath('./td|./th')
        parts=[' '.join(' '.join(n.itertext()).split()) for n in nodes]
        if split is not None:
            if len(nodes)!=2 or any(n.get('rowspan','1')!='1' or n.get('colspan','1')!='1' for n in nodes):
                raise ValueError('Broken GST heading')
            parts=['GST '+s for s in parts]
            parts.insert(*split)
            split=None
        elif any(n.get('rowspan','1')!='1' or n.get('colspan','1')!='1' for n in nodes):
            if len(nodes)==1 and nodes[0].get('colspan')=='3' and nodes[0].get('rowspan','1')=='1':
                rows.append(parts)
                continue
            if len(nodes)!=2 or not all(n.tag=='th' for n in nodes):
                raise ValueError('Unsupported GST body span')
            ix=next((i for i,n in enumerate(nodes) if n.get('colspan')=='2'
                     and n.get('rowspan','1')=='1' and key(parts[i])=='gst'),None)
            if (ix is None or nodes[1-ix].get('rowspan')!='2' or nodes[1-ix].get('colspan','1')!='1'
                    or gst_role(parts[1-ix])!='label'):
                raise ValueError('Ambiguous GST heading')
            split=(0 if ix else 2,parts[1-ix])
        rows.append(parts)
    if split is not None:
        raise ValueError('Incomplete GST heading')
    return rows

def paired_rows(rows, order, parse_price):
    """Tax relationship is a consistency check for this profile, never a pricing formula."""
    proof=set()
    for r in rows:
        if not r or len(r)==1 and not re.search(r'[$\d]',r[0]):
            continue
        if len(r)!=3:
            return set()
        label,net,gross=[r[j] for j in order]
        a,b=parse_price(net,'AUD'),parse_price(gross,'AUD')
        if not key(label) or not a or not b:
            return set()
        a,b=Decimal(a[0]),Decimal(b[0])
        if a<=0 or abs(a*Decimal('1.10')-b)>Decimal('.01'):
            return set()
        proof.add((key(label),a,b))
    return proof

def history(folder, meta):
    """Use only the exact network URL, saved original and intact row evidence."""
    url=meta.get('url','')
    if not url.startswith('https://'):
        return
    try:
        journal=json.loads((folder/'versions.json').read_text(encoding='utf-8'))
    except (ValueError,OSError):
        return
    if not isinstance(journal,dict) or not isinstance(journal.get(url),list):
        return
    for version in reversed(journal[url][-10:]):
        if not isinstance(version,dict) or version.get('final_url')!=url or version.get('acquisition','ONLINE')!='ONLINE':
            continue
        sha=version.get('sha256','')
        if not re.fullmatch('[a-f0-9]{64}',sha):
            continue
        try:
            if hashlib.sha256((folder/(sha+'.html')).read_bytes()).hexdigest()!=sha:
                continue
            d=json.loads((folder/(sha+'.evidence.json')).read_text(encoding='utf-8'))
            if d.get('sha256')!=sha or d.get('url')!=url or read_manifest(d)[0]!='BOUND':
                continue
            for t in d['pages']:
                if isinstance(t,dict) and key(t.get('caption')).startswith('schedule of charges'):
                    yield sha,t
        except (OSError,ValueError,TypeError,AttributeError):
            continue

def dual_plan(rows, path, meta, parse_price):
    roles=('label','net','gross')
    for ix,h in enumerate(rows[:8]):
        if len(h)!=3:
            continue
        found=[gst_role(s) for s in h]
        if set(found)==set(roles):
            order=[found.index(role) for role in roles]
            return ix,order,{'method':'HEADER','columns':order,'header_index':ix}
        # A single new header can be learnt from an earlier edition. No
        # guess from relative price, position, row count or a manual upload.
        if found.count(None)!=1 or 'label' not in found:
            continue
        unknown=found.index(None)
        if not key(h[unknown]) or re.search(r'\b(?:gst|vat|tax|incl|excl|discount|minimum|maximum|total|unit|net|gross)\b',key(h[unknown])):
            continue
        found[unknown]=next(role for role in roles if role not in found)
        order=[found.index(role) for role in roles]
        fresh=paired_rows(rows[ix+1:],order,parse_price)
        if len({v[0] for v in fresh})<3:
            continue
        for sha,old in history(path.parent,meta):
            plan=old.get('reading',{})
            previous=old.get('rows',[])
            offset=plan.get('header_index',0)
            if not isinstance(offset,int) or not 0<=offset<len(previous):
                continue
            original=previous[offset]
            if len(original)!=3:
                continue
            old_roles=list(map(gst_role,original))
            if set(old_roles)==set(roles):
                indices=[old_roles.index(r) for r in roles]
                overlap=paired_rows(previous[offset+1:],indices,parse_price) & fresh
                if len({v[0] for v in overlap})<3 or len({v[1] for v in overlap})<2:
                    continue
                method='LEARNED'
            elif (plan.get('method') in ('LEARNED','REUSED') and plan.get('columns')==order and
                  list(map(key,h))==list(map(key,original)) and plan.get('version')==1):
                indices=order
                proof=paired_rows(previous[offset+1:],indices,parse_price)
                if len({v[0] for v in proof}&{v[0] for v in fresh})<3:
                    continue
                method='REUSED'
            else:
                continue
            return ix,order,dict(method=method,version=1,columns=order,header_index=ix,
                                 reference=plan.get('reference',sha),paired_cells=len(fresh)*2)
    return None

def profile_layout(code, rows, caption, path, meta, price):
    """Return canonical roles and the physical columns used in the original."""
    if code=='GUL' and key(caption).startswith('schedule of charges'):
        plan=dual_plan(rows,path,meta,price)
        if plan:
            return ('dual',*plan)
        return None
    for ix,h in enumerate(rows[:8]):
        norm=list(map(key,h))
        if len(norm)!=len(set(norm)):
            continue
        if code=='SKL' and key(caption)=='landing fees' and len(h)==2 and 'item' in norm:
            j=norm.index('item')
            if norm[1-j] in ('fee including vat','fee incl vat','fee vat included','fee vat inclusive'):
                return 'landing',ix,[j,1-j],{}
        if code=='TRG' and len(h)==2:
            for j,name in enumerate(norm):
                if name=='landing charges for non regular passenger transport aircraft' and norm[1-j]=='charges':
                    return 'nonregular',ix,[j,1-j],{}
                if name.startswith('landing charges for regular passenger transport ') and re.fullmatch(r'20\d\d/\d\d',h[1-j]):
                    return 'terminal',ix,[j,1-j],{}
        if code in ('OAM','TIU') and 'type' in norm:
            j=next((i for i,x in enumerate(norm) if x in ('weight category kgs','weight category kg')),None)
            if j is None:
                continue
            order=[norm.index('type'),j]
            if code=='OAM' and len(h)==3:
                k=next(k for k in range(3) if k not in order)
                if re.fullmatch(r'20\d\d 20\d\d charges (?:gst inclusive|incl gst|including gst)',norm[k]):
                    return 'weight',ix,order+[k],{}
            if code=='TIU' and len(h)==4:
                for k,s in enumerate(norm):
                    if (re.fullmatch(r'terminal users 20\d\d 20\d\d gst inclusive',s)
                            and 'non '+s in norm and '$' in h[k] and '$' in h[norm.index('non '+s)]):
                        return 'terminal_type',ix,order+[k,norm.index('non '+s)],{}
    return None
