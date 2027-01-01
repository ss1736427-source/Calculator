import unittest, tempfile, json
from pathlib import Path
from document_router import detect, extract
class Formats(unittest.TestCase):
    headers=['№','Наименование','Единица измерения','Размер тарифа без НДС руб']
    row=['1','Взлет-посадка','т','620']
    def check(self,ext,data):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/('test'+ext);p.write_bytes(data)
            rows,issues,_=extract(p,{'airport':'DME','url':'test','sha256':'x'})
            self.assertEqual(len(rows),1,issues);self.assertEqual(rows[0]['rate'],'620');self.assertEqual(rows[0]['status'],'REVIEW')
    def test_csv(self):self.check('.csv',(';'.join(self.headers)+'\n'+';'.join(self.row)).encode('cp1251'))
    def test_html(self):self.check('.html',('<table>'+''.join('<tr>'+''.join('<td>'+c+'</td>' for c in r)+'</tr>' for r in [self.headers,self.row])+'</table>').encode())
    def test_json(self):self.check('.json',json.dumps([dict(zip(self.headers,self.row))]).encode())
    def test_xlsx(self):
        import openpyxl,io
        w=openpyxl.Workbook();w.active.append(self.headers);w.active.append(self.row);b=io.BytesIO();w.save(b);self.assertEqual(detect(b.getvalue()),'.xlsx');self.check('.xlsx',b.getvalue())
    def test_signature(self):self.assertEqual(detect(b'%PDF-1.7','https://example.org/a.csv'),'.pdf')
    def test_unknown(self):self.assertEqual(detect(b'garbage'),'.bin')
    def test_xml(self):
        # XML tags cannot contain spaces, so this adapter supports records with
        # exact tag mapping only; unrecognized schema must not create tariff rows.
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'data.xml';p.write_text('<tariffs><row><name>Test</name><rate>620</rate></row></tariffs>')
            rows,issues,_=extract(p,{})
            self.assertEqual(rows,[]);self.assertEqual(issues[0]['issue'],'NO_RECOGNIZED_TARIFF_TABLE')
    def test_xml_entity_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'data.xml';p.write_text('<!DOCTYPE a [<!ENTITY x "x">]><a><r><v>&x;</v></r></a>')
            rows,issues,_=extract(p,{})
            self.assertEqual(rows,[]);self.assertEqual(issues[0]['issue'],'FORMAT_REVIEW')
    def test_docx(self):
        import io
        from docx import Document
        d=Document();t=d.add_table(rows=2,cols=4)
        for rr,vals in zip(t.rows,[self.headers,self.row]):
            for cell,val in zip(rr.cells,vals):cell.text=val
        b=io.BytesIO();d.save(b);self.assertEqual(detect(b.getvalue()),'.docx');self.check('.docx',b.getvalue())
    def test_ods(self):
        import io
        from importlib.util import find_spec
        if find_spec('odf') is None:
            from odf_fixture import make_odf
            data=make_odf('.ods',[self.headers,self.row])
            self.assertEqual(detect(data),'.ods')
            return self.check('.ods',data)
        from odf.opendocument import OpenDocumentSpreadsheet
        from odf.table import Table, TableRow, TableCell
        from odf.text import P
        d=OpenDocumentSpreadsheet();t=Table(name='Tariffs');d.spreadsheet.addElement(t)
        for vals in [self.headers,self.row]:
            r=TableRow();t.addElement(r)
            for val in vals:
                c=TableCell();c.addElement(P(text=val));r.addElement(c)
        b=io.BytesIO();d.save(b);self.assertEqual(detect(b.getvalue()),'.ods');self.check('.ods',b.getvalue())
