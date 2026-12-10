import unittest, io
from docx import Document
from app.main import RULES, ROOT, YEARS, LATEST, sources, validate, word_checks, extract
GDIR=YEARS[LATEST]['dir']
Q='Penelitian ini bertujuan mengembangkan model prediksi banjir'
P='Ringkasan. '+Q+' berbasis citra satelit.'
G='besaran dana penelitian per tahun Maksimal Rp150.000.000'
class EngineTests(unittest.TestCase):
 def test_weights(self): self.assertEqual(sum(r[2] for r in RULES['PF']['rubric']),100)
 def test_sources(self):
  for s in RULES: self.assertGreater(len(sources(s)),1000)
 def test_evidence_guard(self):
  r=validate('PF',{'findings':[{'severity':'critical','evidence':'made up','rule_quote':'rule'}],'scores':[{'id':'1a','score':4,'evidence':'made up'}]},'actual','rule')
  self.assertEqual(r['findings'][0]['severity'],'unverified');self.assertIsNone(r['score'])
 def test_score(self):
  r=validate('PF',{'findings':[],'scores':[{'id':x[0],'score':4,'evidence':Q} for x in RULES['PF']['rubric']]},P,'rule');self.assertEqual(r['score'],100)
 def test_short_quotes_rejected(self):
  r=validate('PF',{'findings':[{'severity':'major','evidence':'penelitian ini'},{'severity':'critical','evidence':Q,'rule_quote':'maksimal'}],'scores':[{'id':'1a','score':4,'evidence':'penelitian'}]},P,G)
  self.assertFalse(r['findings'][0]['evidence_verified']);self.assertEqual(r['findings'][0]['severity'],'unverified')
  self.assertTrue(r['findings'][1]['evidence_verified']);self.assertFalse(r['findings'][1]['rule_verified']);self.assertEqual(r['findings'][1]['severity'],'unverified')
  self.assertIsNone(r['scores'][0]['score'])
 def test_long_quotes_accepted(self):
  r=validate('PF',{'findings':[{'severity':'critical','evidence':'  Penelitian   ini bertujuan MENGEMBANGKAN model prediksi banjir ','rule_quote':G}],'scores':[{'id':'1a','score':3,'evidence':Q}]},P,G)
  f=r['findings'][0];self.assertTrue(f['evidence_verified']);self.assertTrue(f['rule_verified']);self.assertEqual(f['severity'],'critical')
  self.assertEqual(r['scores'][0]['score'],3)
 def test_template_instruction_excluded(self):
  ins='Tuliskan judul usulan penelitian maksimal 20 kata'
  w=word_checks('PF',f'A. JUDUL\n{ins}\nModel prediksi banjir berbasis citra satelit\nB. RINGKASAN\nx')[0]
  self.assertEqual((w['words'],w['template_words']),(6,7))
 def test_template_instruction_excluded_when_pdf_wraps_lines(self):
  ins='Isian ringkasan penelitian tidak lebih dari 300 kata yang berisi urgensi, tujuan, metode, dan luaran yang ditargetkan'
  wrapped=ins.replace(' tidak ','\ntidak ').replace(' urgensi',' \n urgensi')
  w=word_checks('PF','[PDF halaman 1]\nB. RINGKASAN\n'+wrapped+'\nsatu dua tiga\nC. KATA KUNCI\nx')[0]
  self.assertEqual((w['words'],w['template_words']),(3,len(ins.replace(',','').split())))
 def test_short_template_lines_still_counted(self):
  w={x['section']:x for x in word_checks('PKM','C. Metode Permasalahan\nSosialisasi\nPelatihan\nD. Gambaran Teknologi dan Inovasi\nx\nE. Jadwal Pelaksanaan')}
  self.assertEqual((w['C Metode Permasalahan']['words'],w['C Metode Permasalahan']['template_words']),(2,0))
 def test_filled_official_template(self):
  # Template resmi PF diisi pengusul tanpa menghapus petunjuk: hanya isian yang dihitung.
  d=Document(GDIR/RULES['PF']['template'])
  for c in (c for t in d.tables for r in t.rows for c in r.cells):
   if c.paragraphs and c.paragraphs[0].text.strip()=='A. JUDUL':
    c.add_paragraph('Model prediksi banjir berbasis citra satelit');break
  b=io.BytesIO();d.save(b);w=word_checks('PF',extract(b.getvalue(),'p.docx')[0])
  self.assertEqual(w[0]['section'],'A JUDUL');self.assertEqual(w[0]['words'],6);self.assertGreater(w[1]['template_words'],10);self.assertEqual(w[1]['words'],0)
 def test_pkm_no_score(self): self.assertIsNone(validate('PKM',{'findings':[]},'actual','rule')['score'])
 def test_word(self): self.assertEqual(word_checks('PF','A. JUDUL\nSatu dua tiga\nB. RINGKASAN\nIsi\nC. KATA KUNCI\nA')[0]['words'],3)
 def test_word_subitems_do_not_cut_section(self):
  t='D. PENDAHULUAN\nsatu dua\na. Latar belakang\ntiga\nb. Rumusan masalah\nempat\nE. METODE\nlima\nF. HASIL YANG DIHARAPKAN\nx'
  w={x['section']:x['words'] for x in word_checks('PF',t)}
  self.assertEqual(w['D PENDAHULUAN'],10);self.assertEqual(w['E METODE'],1)
 def test_word_pkm_headings(self):
  t='A. Pendahuluan\nsatu dua tiga\nB. Permasalahan dan Solusi\nempat\nC. Metode Permasalahan\nlima enam\nd. sub butir\nD. Gambaran Teknologi dan Inovasi\ntujuh\nE. Jadwal Pelaksanaan'
  w={x['section']:x['words'] for x in word_checks('PKM',t)}
  self.assertEqual(w,{'A Pendahuluan':3,'C Metode Permasalahan':5,'D Gambaran Teknologi dan Inovasi':1})
 def _docx(self,build):
  d=Document();build(d);b=io.BytesIO();d.save(b);return extract(b.getvalue(),'p.docx')[0]
 def test_docx_nested_table_and_repeated_cells(self):
  def build(d):
   outer=d.add_table(rows=2,cols=1);outer.cell(0,0).text='G. JADWAL PENELITIAN'
   c=outer.cell(1,0);c.text='Tahun ke-1';inner=c.add_table(rows=2,cols=5)
   for i,v in enumerate(['No','Kegiatan','1','2','3']):inner.cell(0,i).text=v
   for i,v in enumerate(['1','Survei lapangan','X','X','']):inner.cell(1,i).text=v
  t=self._docx(build)
  self.assertIn('Tahun ke-1',t);self.assertIn('Survei lapangan',t)
  self.assertIn('1 | Survei lapangan | X | X | ',t)
 def test_docx_merged_cell_once(self):
  def build(d):
   t=d.add_table(rows=1,cols=3);m=t.cell(0,0).merge(t.cell(0,1));m.text='Sel gabungan panjang';t.cell(0,2).text='Sel sendiri panjang'
  t=self._docx(build);self.assertEqual(t.count('Sel gabungan panjang'),1);self.assertIn('Sel gabungan panjang | Sel sendiri panjang',t)
 def test_official_templates_keep_nested_tables(self):
  pf=extract((GDIR/RULES['PF']['template']).read_bytes(),'x.docx')[0]
  self.assertIn('Tahun ke-1',pf);self.assertIn('Tahun ke-n',pf);self.assertIn('Nama Kegiatan',pf)
  pkm=extract((GDIR/RULES['PKM']['template']).read_bytes(),'x.docx')[0]
  for s in ['Teknologi dan Inovasi (minimal 50%)','Biaya Upah dan Jasa (maksimal 10%)','RENCANA JADWAL PELAKSANAAN KEGIATAN','Nama Kegiatan']:self.assertIn(s,pkm)
 def test_official_template_headings_detected(self):
  pf=extract((GDIR/RULES['PF']['template']).read_bytes(),'x.docx')[0]
  self.assertEqual([x['section'][0] for x in word_checks('PF',pf)],['A','B','D','E'])
  pkm=extract((GDIR/RULES['PKM']['template']).read_bytes(),'x.docx')[0]
  self.assertEqual([x['section'][0] for x in word_checks('PKM',pkm)],['A','C','D'])
if __name__=='__main__': unittest.main()
