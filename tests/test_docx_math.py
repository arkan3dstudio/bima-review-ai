import io, unittest
from docx import Document
from docx.oxml import parse_xml
from app.main import extract

M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

def r(t):
    return f'<m:r><m:t>{t}</m:t></m:r>'

FRACTION = f'<m:f {M}><m:num>{r("a+b")}</m:num><m:den>{r("2")}</m:den></m:f>'
SUP = f'<m:sSup {M}><m:e>{r("x")}</m:e><m:sup>{r("2")}</m:sup></m:sSup>'
SUM = (f'<m:nary {M}><m:naryPr><m:chr m:val="∑"/></m:naryPr><m:sub>{r("i=1")}</m:sub><m:sup>{r("n")}</m:sup>'
       f'<m:e><m:sSub><m:e>{r("w")}</m:e><m:sub>{r("i")}</m:sub></m:sSub></m:e></m:nary>')
ROOT = f'<m:rad {M}><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/><m:e>{r("λ")}</m:e></m:rad>'
DELIM = f'<m:d {M}><m:dPr><m:begChr m:val="["/><m:endChr m:val="]"/></m:dPr><m:e>{r("u")}</m:e><m:e>{r("v")}</m:e></m:d>'

def docx_text(build):
    d = Document(); build(d); b = io.BytesIO(); d.save(b)
    return extract(b.getvalue(), 'p.docx')[0]

def add_math(paragraph, *parts):
    paragraph._p.append(parse_xml(f'<m:oMath {M}>' + ''.join(parts) + '</m:oMath>'))

class DocxMathTests(unittest.TestCase):
    def test_inline_equation_in_paragraph(self):
        def build(d):
            p = d.add_paragraph('Persamaan (1) adalah ')
            add_math(p, FRACTION, r(' + '), SUP)
            p.add_run(' sebagai fungsi objektif penelitian.')
        t = docx_text(build)
        self.assertIn('Persamaan (1) adalah (a+b)/(2) + x^(2) sebagai fungsi objektif penelitian.', ' '.join(t.split()))

    def test_display_equation_sum_root_delimiters(self):
        def build(d):
            d.add_paragraph('Bobot total dihitung sebagai berikut:')
            p = d.add_paragraph()
            p._p.append(parse_xml(f'<m:oMathPara {M}><m:oMath>{SUM}{r(" = ")}{ROOT}{DELIM}</m:oMath></m:oMathPara>'))
        t = docx_text(build)
        self.assertIn('∑_(i=1)^(n) w_(i) = sqrt(λ)[u, v]', t)

    def test_equation_inside_table_cell(self):
        def build(d):
            cell = d.add_table(rows=1, cols=1).cell(0, 0)
            cell.text = 'Rumus galat rekonstruksi:'
            add_math(cell.add_paragraph(), SUP)
        self.assertIn('x^(2)', docx_text(build))

    def test_deleted_text_skipped_and_hyperlink_kept(self):
        def build(d):
            p = d.add_paragraph('Teks yang dipertahankan dalam proposal ini. ')
            p._p.append(parse_xml(f'<w:del {W} w:id="1" w:author="a"><w:r><w:delText>TEKS TERHAPUS</w:delText></w:r></w:del>'))
            p._p.append(parse_xml(f'<w:hyperlink {W}><w:r><w:t>tautan referensi jurnal</w:t></w:r></w:hyperlink>'))
        t = docx_text(build)
        self.assertNotIn('TEKS TERHAPUS', t)
        self.assertIn('tautan referensi jurnal', t)

if __name__ == '__main__':
    unittest.main()
