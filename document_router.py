"""Conservative multi-format table extraction; never promotes REVIEW records."""
import csv, io, json, zipfile, re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from html.parser import HTMLParser
from tariff_parser import extract_rows, extract_pdf
from defusedxml import ElementTree
EXTS={'.pdf','.html','.htm','.csv','.tsv','.xlsx','.xlsm','.xls','.json','.xml','.docx','.ods','.odt','.zip','.txt'}
def decode(data):
    for enc in ('utf-8-sig','utf-16' if data.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8','cp1251'):
        try:return data.decode(enc)
        except UnicodeError:pass
    raise ValueError('Unknown encoding')
def detect(data,url='',mime=''):
    mime=mime.split(';',1)[0].strip().lower()
    if data.startswith(b'%PDF-'):return '.pdf'
    if data.startswith(b'PK\x03\x04'):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names=set(z.namelist())
            if 'xl/workbook.xml' in names:return '.xlsx'
            if 'word/document.xml' in names:return '.docx'
            if 'content.xml' in names and 'mimetype' in names:
                m=z.read('mimetype') if z.getinfo('mimetype').file_size<256 else b''
                if b'spreadsheet' in m:return '.ods'
                if b'text' in m:return '.odt'
        return '.zip'
    if data.startswith(bytes.fromhex('d0cf11e0a1b11ae1')):return '.xls' if Path(urlsplit(url).path).suffix.lower()=='.xls' else '.bin'
    s=data.lstrip(b'\xef\xbb\xbf \r\n\t').lower()
    if re.match(rb'<(?:!doctype html|html|head|body|table)\b',s) or mime=='text/html':return '.html'
    if s.startswith((b'{',b'[')):return '.json'
    if s.startswith(b'<'):return '.xml'
    ext=Path(urlsplit(url).path).suffix.lower()
    return ext if ext in {'.csv','.tsv','.txt'} else {'text/csv':'.csv','text/tab-separated-values':'.tsv'}.get(mime,'.bin')
class Tables(HTMLParser):
    def __init__(self):super().__init__();self.tables=[];self.table=None;self.row=None;self.cell=None;self.unsupported=False
    def handle_starttag(self,t,a):
        if t=='table':self.table=[]
        elif t=='tr' and self.table is not None:self.row=[]
        elif t in ('td','th') and self.row is not None:
            self.cell=[]
            if any(k in ('rowspan','colspan') and v!='1' for k,v in a):self.unsupported=True
    def handle_data(self,s):
        if self.cell is not None:self.cell.append(s)
    def handle_endtag(self,t):
        if t in ('td','th') and self.cell is not None:self.row.append(' '.join(self.cell));self.cell=None
        elif t=='tr' and self.row is not None:self.table.append(self.row);self.row=None
        elif t=='table' and self.table is not None:self.tables.append(self.table);self.table=None

def _flat_object(pairs):
    obj=dict(pairs)
    if len(obj)!=len(pairs):raise ValueError('Duplicate JSON keys')
    return obj

def _excel_text(value):
    if value is None:return ''
    if isinstance(value,datetime) and not any((value.hour,value.minute,value.second,value.microsecond)):
        return value.date().isoformat()
    return str(value)

def delimited(s,ext):
    """Retry with each dialect if the file starts with a banner or a directive."""
    from collections import Counter
    from adaptive_tables import key
    from tariff_parser import header
    directive=re.match(r'^sep=([;\t,|])\r?\n',s,re.I)
    if directive:
        return list(csv.reader(io.StringIO(s[directive.end():]),delimiter=directive[1],strict=True))
    candidates=[]
    for sep in ('\t',';',',','|'):
        try:
            rows=list(csv.reader(io.StringIO(s),delimiter=sep,strict=True))
        except csv.Error:
            continue
        widths=Counter(len(r) for r in rows if any(r) and len(r)>=3)
        if not widths:
            continue
        width,count=widths.most_common(1)[0]
        if count<2:
            continue
        # A recognized heading is stronger evidence than punctuation in prose.
        signals={'service','service name','unit','rate','price','currency','наименование',
                 'единица измерения','ставка','тариф','валюта','einheit','preis','währung',
                 'prestation','unité','tarif','servizio','unità','tariffa'}
        explicit=any(header(r) or len(set(map(key,r)) & signals)>=3
                     for r in rows[:30] if len(r)==width)
        candidates.append(((explicit,count,sep=='\t' and ext=='.tsv'),sep))
    if not candidates:
        raise ValueError('No tabular delimiter')
    candidates.sort(reverse=True)
    if len(candidates)>1 and candidates[0][0]==candidates[1][0]:
        raise ValueError('Ambiguous delimiter')
    return list(csv.reader(io.StringIO(s),delimiter=candidates[0][1],strict=True))


def odf_tables(data):
    """Read ODS/ODT physical cells with bounded repetition, preserving column alignment."""
    ns=lambda prefix:'{urn:oasis:names:tc:opendocument:xmlns:'+prefix+':1.0}'
    t,office,txt=map(ns,('table','office','text'))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.getinfo('content.xml').file_size>50_000_000:
            raise ValueError('ODF size limit')
        root=ElementTree.fromstring(z.read('content.xml'))
    result=[]
    left=500_000
    for table in root.iter(t+'table'):
        if any(node is not table for node in table.iter(t+'table')):
            raise ValueError('Nested ODF tables')
        grid=[]
        for row in table.iter(t+'table-row'):
            cells=[]
            for cell in row:
                if cell.tag not in (t+'table-cell',t+'covered-table-cell'):
                    continue
                count=int(cell.get(t+'number-columns-repeated','1'))
                if not 1<=count<=16384 or len(cells)+count>16384:
                    raise ValueError('ODF column limit')
                if cell.get(t+'formula') or any(cell.get(t+x,'1')!='1' for x in ('number-columns-spanned','number-rows-spanned')):
                    raise ValueError('ODF formula or merged cell')
                if cell.tag==t+'covered-table-cell':
                    raise ValueError('ODF covered cell')
                for space in cell.iter(txt+'s'):
                    space.text=' '
                value=' '.join(''.join(n.itertext()) for n in cell.iter(txt+'p')).strip()
                kind=cell.get(office+'value-type')
                if kind=='date':
                    value=cell.get(office+'date-value',value)
                elif kind=='float' and not value:
                    value=cell.get(office+'value','')
                if count>1 and value:
                    raise ValueError('Repeated populated ODF cell')
                cells.extend([value]*count)
            if not any(cells):
                continue
            if row.get(t+'number-rows-repeated','1')!='1':
                raise ValueError('Repeated populated ODF row')
            while cells and not cells[-1]:
                cells.pop()
            left-=len(cells)
            if left<0:
                raise ValueError('ODF cell limit')
            grid.append(cells)
        if grid:
            width=max(map(len,grid))
            if width*len(grid)>500_000:
                raise ValueError('ODF grid limit')
            result.append([r+['']*(width-len(r)) for r in grid])
    return result


def tables(data,ext):
    if ext=='.html':
        p=Tables();p.feed(decode(data));
        if p.unsupported:raise ValueError('Merged HTML cells require review')
        return p.tables
    if ext in ('.csv','.tsv'):
        return [delimited(decode(data),ext)]
    if ext=='.xlsx':
        import openpyxl
        w=openpyxl.load_workbook(io.BytesIO(data),read_only=True,data_only=False)
        try:return [[[_excel_text(c) for c in r] for r in s.values] for s in w]
        finally:w.close()
    if ext=='.xls':
        import xlrd
        w=xlrd.open_workbook(file_contents=data);return [[[str(c) for c in s.row_values(i)] for i in range(s.nrows)] for s in w.sheets()]
    if ext=='.docx':
        from docx import Document
        return [[[c.text for c in r.cells] for r in t.rows] for t in Document(io.BytesIO(data)).tables]
    if ext in ('.ods','.odt'):
        return odf_tables(data)
    if ext=='.json':
        obj=json.loads(decode(data),object_pairs_hook=_flat_object,parse_float=str);obj=obj.get('tariffs',obj.get('rows')) if isinstance(obj,dict) else obj
        if not isinstance(obj,list) or not obj or not all(isinstance(x,dict) for x in obj):raise ValueError('JSON schema requires mapping')
        keys=list(obj[0])
        if any(set(row)!=set(keys) or any(isinstance(v,(list,dict)) for v in row.values()) for row in obj):
            raise ValueError('JSON rows require consistent flat keys')
        return [[keys]+[['' if x[k] is None else str(x[k]) for k in keys] for x in obj]]
    if ext=='.xml':
        root=ElementTree.fromstring(data);rows=list(root)
        if not rows or not all(len(r) and all(len(c)==0 for c in r) for r in rows):raise ValueError('XML schema requires mapping')
        keys=[c.tag for c in rows[0]]
        if (len(set(keys))!=len(keys) or any(r.tag!=rows[0].tag or len(r)!=len(keys) or
                {c.tag for c in r}!=set(keys) or r.attrib or any(c.attrib for c in r) for r in rows)):
            raise ValueError('XML rows require consistent flat elements')
        return [[keys]+[[r.findtext(k,'') for k in keys] for r in rows]]
    raise ValueError('Format requires additional adapter: '+ext)
def extract(path,meta,ocr=False,tessdata=None):
    if path.suffix=='.pdf':return extract_pdf(path,meta,ocr=ocr,tessdata=tessdata)
    try:
        data=path.read_bytes();out=[];evidence=[]
        if path.suffix in ('.xlsx','.docx','.ods','.odt','.zip'):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if sum(i.file_size for i in z.infolist())>100_000_000 or len(z.infolist())>2000:raise ValueError('Archive limit exceeded')
        from international_tariffs import english_table
        issues=[]
        for i,t in enumerate(tables(data,path.suffix),1):
            found=extract_rows(t,meta,i,[])
            if not found:found=english_table(t,meta,i,issues)
            out.extend(found)
            evidence.append({'table':i,'rows':t})
        if not out:issues.append({'issue':'NO_RECOGNIZED_TARIFF_TABLE'})
        return out,issues,evidence
    except Exception as e:return [],[{'issue':'FORMAT_REVIEW','detail':str(e)}],[]
