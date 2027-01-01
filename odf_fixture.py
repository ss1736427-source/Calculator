"""Small standards-based input for parser tests when the optional writer is absent."""
import io
import zipfile
from xml.etree import ElementTree as ET

def make_odf(ext, rows):
    spreadsheet = ext=='.ods'
    kind = 'spreadsheet' if spreadsheet else 'text'
    def tag(ns,name):
        return '{urn:oasis:names:tc:opendocument:xmlns:'+ns+':1.0}'+name
    root=ET.Element(tag('office','document-content'),{tag('office','version'):'1.2'})
    content=ET.SubElement(ET.SubElement(root,tag('office','body')),tag('office',kind))
    t=ET.SubElement(content,tag('table','table'),{tag('table','name'):'Charges'})
    for r in rows:
        row=ET.SubElement(t,tag('table','table-row'))
        for value in r:
            c=ET.SubElement(row,tag('table','table-cell'),{tag('office','value-type'):'string'})
            ET.SubElement(c,tag('text','p')).text=value
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as archive:
        archive.writestr('mimetype','application/vnd.oasis.opendocument.'+kind)
        archive.writestr('content.xml',ET.tostring(root,encoding='utf-8',xml_declaration=True))
    return data.getvalue()
