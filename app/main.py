import os, re, json, secrets, asyncio, io, zipfile, logging
from pathlib import Path
from typing import Annotated
import fitz, httpx
from docx import Document
from docx.oxml.ns import qn
from openpyxl import load_workbook
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
import base64, html, time, unicodedata
from functools import lru_cache
ROOT=Path(__file__).resolve().parent.parent
app=FastAPI(title='BIMA Review AI',docs_url=None,redoc_url=None,openapi_url=None)
MAX=int(os.getenv('MAX_UPLOAD_MB','20'))*1024*1024
LOCK=asyncio.Semaphore(1)
log=logging.getLogger('bima')
if not log.handlers:
    _h=logging.StreamHandler(); _h.setFormatter(logging.Formatter('%(levelname)s:     [bima] %(message)s')); log.addHandler(_h); log.setLevel(logging.INFO)
GUIDES=ROOT/'guidelines'
RULE_KEYS=('name','pages','template','limits','sections')
def load_year(d):
    # Satu folder guidelines/<tahun>/ berisi rules.json, meta.json (opsional), PDF panduan, dan template.
    # Mengembalikan (data, masalah); folder bermasalah tidak dimuat agar panduan setengah jadi tidak dipakai diam-diam.
    problems=[]
    try: rules=json.loads((d/'rules.json').read_text(encoding='utf-8'))
    except (OSError,ValueError) as e: return None,[f'rules.json tidak dapat dibaca ({type(e).__name__})']
    try: meta=json.loads((d/'meta.json').read_text(encoding='utf-8')) if (d/'meta.json').exists() else {}
    except ValueError: return None,['meta.json bukan JSON valid']
    if not isinstance(rules,dict) or not rules: return None,['rules.json harus berisi minimal satu skema']
    pdf=(d/meta['pdf']) if meta.get('pdf') else next(iter(sorted(d.glob('*.pdf'))),None)
    pages=0
    if not pdf or not pdf.is_file(): problems.append('PDF panduan tidak ditemukan')
    else:
        try:
            with fitz.open(pdf) as doc: pages=len(doc)
        except Exception: problems.append(f'PDF {pdf.name} tidak dapat dibuka')
    for k,v in rules.items():
        missing=[x for x in RULE_KEYS if not isinstance(v,dict) or x not in v]
        if missing: problems.append(f'skema {k}: kunci {", ".join(missing)} belum diisi'); continue
        if not (d/v['template']).is_file(): problems.append(f'skema {k}: template "{v["template"]}" tidak ditemukan')
        if pages and any(not isinstance(p,int) or not 1<=p<=pages for p in v['pages']): problems.append(f'skema {k}: nomor halaman di luar 1–{pages}')
        if v.get('rubric') and sum(r[2] for r in v['rubric'])!=100: problems.append(f'skema {k}: jumlah bobot rubrik bukan 100')
    try: offset=int(meta.get('page_offset',0))
    except (TypeError,ValueError): problems.append('page_offset harus bilangan bulat'); offset=0
    if problems: return None,problems
    return {'year':int(d.name),'dir':d,'pdf':pdf,'rules':rules,'offset':offset,'label':str(meta.get('label') or f'Panduan {d.name}')},[]
def load_years(base=GUIDES):
    years={}
    for d in sorted(p for p in base.iterdir() if p.is_dir() and p.name.isdigit() and len(p.name)==4) if base.is_dir() else []:
        data,problems=load_year(d)
        if data: years[data['year']]=data
        else: log.warning('Panduan %s dilewati: %s',d.name,'; '.join(problems))
    return years
YEARS=load_years()
if not YEARS: raise RuntimeError('Tidak ada panduan valid di folder guidelines/<tahun>/.')
LATEST=max(YEARS)
RULES=YEARS[LATEST]['rules']  # skema tahun terbaru (kompatibilitas)
def guide_year(year=None):
    if year in (None,''): return YEARS[LATEST]
    try: y=int(year)
    except (TypeError,ValueError): raise HTTPException(400,'Tahun panduan tidak valid.')
    if y not in YEARS: raise HTTPException(400,f'Panduan tahun {y} belum tersedia.')
    return YEARS[y]
def rules_for(scheme,year=None):
    g=guide_year(year)
    if scheme not in g['rules']: raise HTTPException(400,f'Skema {scheme} belum didukung untuk panduan {g["year"]}.')
    return g['rules'][scheme]
@app.middleware('http')
async def guard(request:Request, call_next):
    password=os.getenv('APP_PASSWORD','')
    if password and request.url.path!='/health':
        expected=b'Basic '+base64.b64encode(f"{os.getenv('APP_USER','reviewer')}:{password}".encode('utf-8'))
        got=request.headers.get('authorization','').encode('latin-1')
        if not secrets.compare_digest(got, expected):
            return Response(status_code=401,headers={'WWW-Authenticate':'Basic realm="BIMA Review"'})
    if request.method=='POST':
        length=request.headers.get('content-length')
        if length is None: return JSONResponse({'detail':'Content-Length wajib.'},411)
        try:
            if int(length)>MAX*3+65536: return JSONResponse({'detail':'Ukuran unggahan terlalu besar.'},413)
        except ValueError: return JSONResponse({'detail':'Content-Length tidak valid.'},400)
    res=await call_next(request)
    res.headers['X-Content-Type-Options']='nosniff'; res.headers['Cache-Control']='no-store'; res.headers['X-Frame-Options']='DENY'
    res.headers['Content-Security-Policy']="default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
    return res
app.mount('/static',StaticFiles(directory=ROOT/'app/static'),name='static')
@app.get('/')
def home(): return FileResponse(ROOT/'app/static/index.html')
@app.get('/health')
def health(): return {'status':'ok'}
RECOMMENDED_MODELS=('anthropic/claude-haiku-5.5','anthropic/claude-sonnet-5.5','anthropic/claude-opus-5.5')
EST_PROMPT_TOKENS,EST_COMPLETION_TOKENS=36000,24000  # perkiraan satu review dari uji nyata
MIN_CONTEXT=100000  # prompt review ±36 ribu token + output; model berkonteks kecil akan gagal
CATALOG={'at':0.0,'models':{}}
CATALOG_LOCK=asyncio.Lock()
def env_models():
    # Bila OPENROUTER_MODELS diisi (dipisah koma), hanya model itu yang boleh dipilih (disarankan saat situs dipublikasikan).
    return [m.strip() for m in os.getenv('OPENROUTER_MODELS','').split(',') if m.strip()]
def catalog_entry(x):
    # Ubah satu entri /models OpenRouter menjadi ringkasan; None bila tidak cocok untuk review dokumen.
    mid=str(x.get('id') or '')
    if not mid or mid.endswith(':batch'): return None
    arch=x.get('architecture') or {}
    if 'text' not in (arch.get('input_modalities') or ['text']) or 'text' not in (arch.get('output_modalities') or ['text']): return None
    try: ctx=int(x.get('context_length') or 0)
    except (TypeError,ValueError): ctx=0
    if ctx<MIN_CONTEXT: return None
    pricing=x.get('pricing') or {}
    try: p_in=float(pricing.get('prompt') or 0); p_out=float(pricing.get('completion') or 0)
    except (TypeError,ValueError): return None
    if p_in<0 or p_out<0: return None  # harga -1 = router/varian dinamis
    params=[str(p) for p in (x.get('supported_parameters') or [])]
    return {'id':mid,'name':str(x.get('name') or mid),'provider':mid.split('/')[0],'context_length':ctx,
            'price_in_per_m':round(p_in*1e6,4),'price_out_per_m':round(p_out*1e6,4),
            'estimate_usd':round(p_in*EST_PROMPT_TOKENS+p_out*EST_COMPLETION_TOKENS,4),
            'params':params,'recommended':mid in RECOMMENDED_MODELS}
async def model_catalog(force=False):
    # Katalog model OpenRouter (endpoint publik, gratis), disimpan di memori 6 jam; force=True untuk sinkron ulang.
    async with CATALOG_LOCK:
        if force or not CATALOG['models'] or time.time()-CATALOG['at']>6*3600:
            try:
                async with httpx.AsyncClient(timeout=30) as c:
                    r=await c.get('https://openrouter.ai/api/v1/models'); r.raise_for_status(); data=r.json().get('data') or []
            except httpx.HTTPStatusError as e: raise HTTPException(502,f'Gagal mengambil daftar model: OpenRouter HTTP {e.response.status_code}.')
            except httpx.RequestError as e: raise HTTPException(502,f'Gagal mengambil daftar model ({type(e).__name__}). Periksa koneksi internet.')
            except (ValueError,AttributeError): raise HTTPException(502,'Daftar model OpenRouter tidak dapat dibaca.')
            models={}
            for x in data:
                e=catalog_entry(x) if isinstance(x,dict) else None
                if e: models[e['id']]=e
            if not models: raise HTTPException(502,'Daftar model OpenRouter kosong.')
            CATALOG.update(at=time.time(),models=models); log.info('Katalog model disinkronkan: %s model cocok',len(models))
        return CATALOG['models']
async def pick_model(model):
    model=str(model or '').strip() or os.getenv('OPENROUTER_MODEL','').strip()
    if not model: raise HTTPException(400,'Pilih model AI terlebih dahulu.')
    allow=env_models()
    if allow and model not in allow: raise HTTPException(400,'Model tidak ada dalam daftar yang diizinkan (OPENROUTER_MODELS di .env).')
    models=await model_catalog()
    if model not in models: raise HTTPException(400,f'Model "{model}" tidak tersedia di OpenRouter atau tidak cocok (butuh input/output teks dan konteks minimal {MIN_CONTEXT:,} token). Klik Sinkronkan model.'.replace(',','.'))
    return models[model]
@app.get('/api/config')
def config():
    return {'schemes':{k:v['name'] for k,v in RULES.items()},'years':[{'year':y,'label':g['label'],'schemes':{k:v['name'] for k,v in g['rules'].items()}} for y,g in sorted(YEARS.items(),reverse=True)],'latest':LATEST,'model':os.getenv('OPENROUTER_MODEL','').strip() or RECOMMENDED_MODELS[0],'configured':bool(os.getenv('OPENROUTER_API_KEY')),'max_mb':MAX//1024**2}
@app.get('/api/models')
async def models_list(refresh:int=0):
    models=await model_catalog(force=bool(refresh)); allow=env_models()
    items=[{k:v for k,v in m.items() if k!='params'}|{'json':'response_format' in m['params'] or 'structured_outputs' in m['params'],'reasoning':'reasoning' in m['params']} for m in models.values() if not allow or m['id'] in allow]
    items.sort(key=lambda m:(not m['recommended'],m['provider'],m['name'].casefold()))
    return {'models':items,'synced_at':int(CATALOG['at']),'restricted':bool(allow),'min_context':MIN_CONTEXT}
@app.post('/api/verify')
async def verify(request:Request):
    # Cek gratis: API key diterima OpenRouter dan model tersedia. Tidak memanggil model, tidak ada biaya token.
    try: body=await request.json()
    except ValueError: raise HTTPException(400,'Permintaan verifikasi tidak valid.')
    info=await pick_model(body.get('model') if isinstance(body,dict) else '')
    key=os.getenv('OPENROUTER_API_KEY','')
    if not key: raise HTTPException(503,'OPENROUTER_API_KEY belum diisi di .env server.')
    auth={'Authorization':'Bearer '+key}
    async with httpx.AsyncClient(timeout=20) as c:
        try:
            k=await c.get('https://openrouter.ai/api/v1/key',headers=auth)
            if k.status_code==404: k=await c.get('https://openrouter.ai/api/v1/auth/key',headers=auth)
            if k.status_code in (401,403): raise HTTPException(400,'API key ditolak OpenRouter. Periksa OPENROUTER_API_KEY di .env.')
            k.raise_for_status(); kd=(k.json() or {}).get('data') or {}
        except httpx.HTTPStatusError as e: raise HTTPException(502,f'OpenRouter HTTP {e.response.status_code}: {provider_error(e.response)}')
        except httpx.RequestError as e: raise HTTPException(502,f'Koneksi ke OpenRouter gagal ({type(e).__name__}). Periksa koneksi internet.')
        except (ValueError,AttributeError): kd={}
    log.info('Verifikasi OK: model=%s',info['id'])
    return {'ok':True,'model':info['id'],'name':info['name'],'context_length':info['context_length'],'price_in_per_m':info['price_in_per_m'],'price_out_per_m':info['price_out_per_m'],'estimate_usd':info['estimate_usd'],'json':'response_format' in info['params'],'limit_remaining':kd.get('limit_remaining') if isinstance(kd,dict) else None}
def norm(s): return ' '.join(str(s).split()).casefold()
W_P,W_TBL,W_TR,W_TC,W_SDT,W_SDTC=(qn(x) for x in ('w:p','w:tbl','w:tr','w:tc','w:sdt','w:sdtContent'))
M_NS='http://schemas.openxmlformats.org/officeDocument/2006/math'
MC_FALLBACK='{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback'
W_T,W_DELTEXT,W_TAB,W_BR,W_CR,W_DEL=(qn(x) for x in ('w:t','w:delText','w:tab','w:br','w:cr','w:del'))
def local(el): return el.tag.split('}')[-1] if isinstance(el.tag,str) else ''
def m_find(el,name): return el.find(f'{{{M_NS}}}{name}')
def m_child(el,name):
    c=m_find(el,name); return omml_text(c) if c is not None else ''
def m_val(pr,name,default):
    c=m_find(pr,name) if pr is not None else None
    return c.get(f'{{{M_NS}}}val',default) if c is not None else default
def omml_text(el):
    # Persamaan Word (OMML) menjadi teks linear: pecahan "(a)/(b)", pangkat "x^(2)", indeks "x_(i)", akar, sigma.
    n=local(el)
    if n=='t': return el.text or ''
    if n.endswith('Pr'): return ''
    if n=='f': return f"({m_child(el,'num')})/({m_child(el,'den')})"
    if n=='sSup': return f"{m_child(el,'e')}^({m_child(el,'sup')})"
    if n=='sSub': return f"{m_child(el,'e')}_({m_child(el,'sub')})"
    if n=='sSubSup': return f"{m_child(el,'e')}_({m_child(el,'sub')})^({m_child(el,'sup')})"
    if n=='rad':
        deg=m_child(el,'deg'); body=m_child(el,'e')
        return f'root({deg})({body})' if deg.strip() else f'sqrt({body})'
    if n=='d':
        pr=m_find(el,'dPr')
        return m_val(pr,'begChr','(')+', '.join(omml_text(e) for e in el.findall(f'{{{M_NS}}}e'))+m_val(pr,'endChr',')')
    if n=='nary':
        sub=m_child(el,'sub'); sup=m_child(el,'sup')
        return m_val(m_find(el,'naryPr'),'chr','∫')+(f'_({sub})' if sub.strip() else '')+(f'^({sup})' if sup.strip() else '')+' '+m_child(el,'e')
    return ''.join(omml_text(c) for c in el)
def para_text(p):
    # Teks paragraf termasuk persamaan OMML dan isi kotak teks; python-docx Paragraph.text melewatkan keduanya.
    out=[]
    def walk(el):
        for c in el:
            if c.tag in (W_DEL,W_DELTEXT,MC_FALLBACK): continue
            if c.tag==W_T: out.append(c.text or '')
            elif c.tag==W_TAB: out.append('\t')
            elif c.tag in (W_BR,W_CR): out.append('\n')
            elif local(c)=='oMath' and c.tag.startswith(f'{{{M_NS}}}'): out.append(' '+omml_text(c).strip()+' ')
            elif c.tag==W_P: walk(c); out.append('\n')
            else: walk(c)
    walk(p); return ''.join(out).rstrip('\n')
def docx_blocks(parent):
    # Paragraf dan tabel langsung di bawah parent; content control (w:sdt) dibuka.
    for el in parent.iterchildren():
        if el.tag==W_SDT:
            c=el.find(W_SDTC)
            if c is not None: yield from docx_blocks(c)
        elif el.tag in (W_P,W_TBL): yield el
def docx_table(tbl,doc,label,depth=0):
    # Template BIMA menaruh seluruh isian dalam satu tabel, dengan jadwal/RAB sebagai tabel bersarang.
    # Setiap w:tc dibaca sekali (sel gabungan tidak terduplikasi) dan sel bertulisan sama tidak dibuang.
    if depth>5: raise ValueError('Tabel bersarang terlalu dalam.')
    out=[]
    for j,tr in enumerate(docx_rows(tbl),1):
        cells=[docx_cell(tc,doc,f'{label} baris {j}',depth) for tc in tr.iterchildren(W_TC)]
        out.append(f'[{label} baris {j}]\n'+' | '.join(cells))
    return out
def docx_rows(tbl):
    for el in tbl.iterchildren():
        if el.tag==W_TR: yield el
        elif el.tag==W_SDT:
            c=el.find(W_SDTC)
            if c is not None: yield from (x for x in c.iterchildren() if x.tag==W_TR)
def docx_cell(tc,doc,label,depth):
    lines=[]; n=0
    for el in docx_blocks(tc):
        if el.tag==W_P: lines.append(para_text(el))
        else: n+=1; lines.extend(docx_table(el,doc,f'{label} tabel {n}',depth+1))
    return '\n'.join(lines)
def extract(data,name):
    suffix=Path(name).suffix.lower(); parts=[]; notes=[]
    if suffix=='.pdf':
        with fitz.open(stream=data,filetype='pdf') as d:
            if d.needs_pass: raise ValueError('PDF terkunci.')
            if len(d)>150: raise ValueError('PDF maksimal 150 halaman.')
            for i,p in enumerate(d):
                t=p.get_text(sort=True); parts.append(f'[PDF halaman {i+1}]\n{t}')
                if len(t.strip())<30: notes.append(f'Halaman {i+1} minim teks; perlu pemeriksaan visual/OCR manual.')
    elif suffix in ('.docx','.xlsx'):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(x.file_size for x in z.infolist())>100*1024**2: raise ValueError('Arsip terkompresi terlalu besar.')
        if suffix=='.docx':
            d=Document(io.BytesIO(data))
            for i,el in enumerate(docx_blocks(d.element.body),1):
                if el.tag==W_P: parts.append(f'[Blok {i}]\n'+para_text(el))
                else: parts.extend(docx_table(el,d,f'Tabel {i}'))
            notes.append('Format visual, gambar dan diagram tidak dinilai otomatis.')
        else:
            w=load_workbook(io.BytesIO(data),read_only=True,data_only=True)
            for sh in w:
                if sh.max_row>5000 or sh.max_column>100: raise ValueError('Sheet terlalu besar.')
                for i,row in enumerate(sh.iter_rows(values_only=True),1):
                    if any(x is not None for x in row): parts.append(f'[{sh.title} baris {i}] '+' | '.join(str(x) if x is not None else '' for x in row))
            w.close(); notes.append('Nilai formula Excel menggunakan cache; formula tanpa cache perlu diverifikasi.')
    else: raise ValueError('Format harus PDF, DOCX atau XLSX.')
    text='\n'.join(parts)
    if len(re.sub(r'\[[^\]]*\]','',text).strip())<20: raise ValueError('Teks tidak terbaca; gunakan dokumen berbasis teks.')
    return text,notes

@lru_cache
def sources(scheme,year=None):
    g=guide_year(year); r=rules_for(scheme,year)
    with fitz.open(g['pdf']) as d: guide=f'[{g["label"]}]\n'+'\n'.join(f'[Panduan PDF halaman {i}; cetak {i-g["offset"]}]\n'+d[i-1].get_text(sort=True) for i in r['pages'])
    template,_=extract((g['dir']/r['template']).read_bytes(),r['template'])
    return guide+'\n[TEMPLATE RESMI]\n'+template

WORDCHAR=re.compile(r'\w')
def count_words(s):
    # Seperti pengolah kata: token dipisah spasi yang memuat huruf/angka. "[14,18,20]" = 1 kata.
    return sum(1 for t in str(s).split() if WORDCHAR.search(t))
TRANS=str.maketrans({'‘':"'",'’':"'",'‚':"'",'‛':"'",'′':"'",'“':'"','”':'"','„':'"','″':'"',
    '‐':'-','‑':'-','‒':'-','–':'-','—':'-','−':'-','­':None,'​':None,'‌':None,'‍':None,'﻿':None})
LINE_HYPHEN=re.compile(r'(\w)-[ \t]*\n\s*(\w)')
def norm_match(s,join_hyphen=False):
    # Normalisasi untuk pencocokan kutipan: ligatur PDF (NFKC), tanda kutip/pisah seragam, karakter tak terlihat dihapus.
    s=unicodedata.normalize('NFKC',str(s)).translate(TRANS)
    s=LINE_HYPHEN.sub(r'\1\2' if join_hyphen else r'\1-\2',s)
    return ' '.join(s.split()).casefold()
def haystack(text):
    # Dua varian: kata terpenggal di akhir baris PDF ("pene-\nlitian") digabung atau tetap memakai tanda hubung.
    return (norm_match(text),norm_match(text,True))
MARKER=re.compile(r'\[(?:PDF halaman|Blok|Tabel)[^\]]*\]')
HEADING=re.compile(r'(?m)^[ \t]*([A-H])\.[ \t]*([^\n]+)')
MIN_INSTRUCTION_WORDS=4
def headings(scheme,clean,year=None):
    # Hanya heading resmi (huruf kapital + judul bagian di awal baris) yang menjadi batas bagian,
    # agar sub-butir seperti "a. Latar belakang" tidak memotong hitungan.
    s=rules_for(scheme,year)['sections']
    return [m for m in HEADING.finditer(clean) if norm(m[2]).startswith(norm(s.get(m[1],'\0')))]
@lru_cache
def template_instructions(scheme,year=None):
    # Baris petunjuk template resmi (>= 4 kata, bukan heading). Template melarang petunjuk dihapus,
    # jadi teks ini dikeluarkan dari hitungan kata isian pengusul. Baris pendek tetap dihitung
    # agar hasil tidak pernah lebih rendah dari isi sebenarnya karena kebetulan sama.
    r=rules_for(scheme,year); text,_=extract((guide_year(year)['dir']/r['template']).read_bytes(),r['template'])
    lines={norm_match(l) for l in MARKER.sub('',text).splitlines() if count_words(l)>=MIN_INSTRUCTION_WORDS and not HEADING.match(l)}
    return tuple(sorted(lines,key=len,reverse=True))
def strip_instructions(scheme,body,year=None):
    b=norm_match(body,True)
    for ins in template_instructions(scheme,year):
        if ins in b: b=b.replace(ins,' ')
    return b
def word_checks(scheme,text,year=None):
    r=rules_for(scheme,year); clean=MARKER.sub('',text); matches=headings(scheme,clean,year); out=[]
    for i,m in enumerate(matches):
        key=m[1]; title=r['sections'][key]
        if key not in r['limits']: continue
        end=matches[i+1].start() if i+1<len(matches) else len(clean)
        if i+1==len(matches) and key!=list(r['sections'])[-1]: continue
        body=clean[m.end():end]; total=count_words(body); count=count_words(strip_instructions(scheme,body,year))
        out.append({'section':key+' '+title,'words':count,'template_words':total-count,'limit':r['limits'][key],'status':'Periksa ulang' if count>r['limits'][key] else 'Dalam batas indikatif'})
    return out

MIN_QUOTE_WORDS=6
MIN_UNIQUE_WORDS=3; MIN_UNIQUE_CHARS=20
ELLIPSIS=re.compile(r'\s*(?:\[\.\.\.\]|\(\.\.\.\)|\.\.\.)\s*')
def quote_found(quote,hay):
    # Kutipan sangat pendek ("penelitian") pasti ditemukan di mana saja, jadi tidak membuktikan apa pun.
    # Diterima bila >= 6 kata, atau frasa unik >= 3 kata yang muncul tepat sekali (mis. judul gambar).
    # "..." menandai bagian yang dilompati; setiap potongan dicek terpisah dan minimal 3 kata.
    parts=[x.strip(' "\'.,;:') for x in ELLIPSIS.split(norm_match(quote))]; parts=[x for x in parts if x]
    if not parts or (len(parts)>1 and any(count_words(x)<MIN_UNIQUE_WORDS for x in parts)): return False
    total=sum(count_words(x) for x in parts)
    for h in hay:
        if all(x in h for x in parts):
            if total>=MIN_QUOTE_WORDS: return True
            if len(parts)==1 and total>=MIN_UNIQUE_WORDS and len(parts[0])>=MIN_UNIQUE_CHARS and h.count(parts[0])==1: return True
    return False
SEVERITIES=('critical','major','minor','unverified','compliant')
def validate(scheme,result,proposal,guide,year=None):
    if not isinstance(result,dict) or not isinstance(result.get('findings'),list): raise ValueError('Respons model tidak sesuai skema.')
    findings=[]; P=haystack(proposal); G=haystack(guide)
    for f in result['findings'][:150]:
        if not isinstance(f,dict): continue
        f={k:str(f.get(k) or '')[:8000] for k in ('aspect','severity','title','evidence','location','source','rule_quote','reason','recommendation')}
        sev=f['severity'] if f['severity'] in SEVERITIES else 'unverified'
        in_p=quote_found(f['evidence'],P); in_g=not in_p and quote_found(f['evidence'],G)
        f['evidence_verified']=in_p or in_g; f['evidence_source']='proposal' if in_p else 'panduan' if in_g else ''
        f['rule_verified']=quote_found(f['rule_quote'],G)
        if not f['evidence'].strip(): note='Tidak ada kutipan bukti dari dokumen; informasi kemungkinan tidak tersedia di berkas yang diunggah.'
        elif not f['evidence_verified']: note='Kutipan bukti tidak ditemukan persis di dokumen (mungkin diparafrasekan, terlalu pendek, atau bercampur komentar AI).'
        elif in_g and sev in ('critical','major'): note='Kutipan bukti berasal dari panduan, bukan proposal; temuan pada proposal memerlukan kutipan proposal.'
        elif sev=='critical' and not f['rule_verified']: note='Pelanggaran memerlukan kutipan aturan yang ditemukan persis di panduan atau template.'
        else: note=''
        f['original_severity']=sev; f['severity']='unverified' if note and sev!='unverified' else sev; f['verification_note']=note
        findings.append(f)
    scores=[]; raw=result.get('scores',[]); raw=raw if isinstance(raw,list) else []
    for id,title,weight,allowed in rules_for(scheme,year).get('rubric',[]):
        v=next((x for x in raw if isinstance(x,dict) and x.get('id')==id),{}); ev=str(v.get('evidence') or ''); score=v.get('score')
        if type(score)!=int or score not in allowed or not quote_found(ev,P): score=None
        scores.append({'id':id,'title':title,'weight':weight,'score':score,'evidence':ev,'reason':str(v.get('reason') or '')})
    covered=sum(s['weight'] for s in scores if s['score'] is not None); points=sum(s['weight']*s['score']/4 for s in scores if s['score'] is not None)
    return {'summary':str(result.get('summary') or ''),'findings':findings,'scores':scores,'coverage':covered,'score':round(points,2) if covered==100 else None,'partial_points':round(points,2),'word_checks':[]}

def provider_error(src):
    # Pesan error singkat dari OpenRouter/penyedia (tanpa isi proposal) untuk log dan pesan pengguna.
    try: body=src.json() if hasattr(src,'json') else src
    except Exception: return (getattr(src,'text','') or 'tanpa keterangan')[:300]
    err=body.get('error') if isinstance(body,dict) else None
    if isinstance(err,dict):
        msg=str(err.get('message') or err.get('code') or 'tanpa keterangan'); raw=(err.get('metadata') or {}).get('raw')
        if raw: msg+=f' | {str(raw)[:200]}'
        return msg[:400]
    return str(err or body)[:300]
def parse_ai_json(text):
    # JSON dari model; bila ada teks atau pagar ``` di luar objek, ambil objek dari "{" pertama hingga "}" terakhir.
    t=re.sub(r'^```(?:json)?\s*|\s*```$','',str(text).strip())
    try: return json.loads(t)
    except ValueError:
        a,b=t.find('{'),t.rfind('}')
        if a<0 or b<=a: raise
        return json.loads(t[a:b+1])
REASONING_EFFORTS=('minimal','low','medium','high','xhigh')
def ai_params():
    # Parameter generasi dari .env, divalidasi agar salah ketik tidak diam-diam diabaikan.
    raw=os.getenv('AI_MAX_TOKENS','').strip() or '64000'
    try: max_tokens=int(raw)
    except ValueError: raise HTTPException(500,f'AI_MAX_TOKENS harus bilangan bulat, bukan "{raw}".')
    if not 1000<=max_tokens<=128000: raise HTTPException(500,'AI_MAX_TOKENS harus antara 1000 dan 128000.')
    params={'max_tokens':max_tokens}
    temp=os.getenv('AI_TEMPERATURE','').strip() or '0.1'
    if temp.lower()!='none':
        try: params['temperature']=float(temp)
        except ValueError: raise HTTPException(500,f'AI_TEMPERATURE harus angka atau "none", bukan "{temp}".')
    effort=os.getenv('AI_REASONING_EFFORT','').strip().lower()
    if effort:
        if effort not in REASONING_EFFORTS: raise HTTPException(500,'AI_REASONING_EFFORT harus salah satu: '+', '.join(REASONING_EFFORTS)+' (atau kosong).')
        params['reasoning']={'effort':effort}
    if os.getenv('OPENROUTER_JSON_MODE','1')!='0': params['response_format']={'type':'json_object'}
    return params
def fit_params(params,supported):
    # Buang parameter opsional yang tidak didukung model (menurut katalog OpenRouter) agar tidak ditolak HTTP 400.
    if not supported: return params
    out=dict(params)
    for name in ('response_format','temperature','reasoning'):
        if name in out and name not in supported and not (name=='response_format' and 'structured_outputs' in supported): out.pop(name)
    return out
async def ai_review(scheme,proposal,guide,word_counts=None,model=None,supported=None,year=None):
    key=os.getenv('OPENROUTER_API_KEY',''); model=model or os.getenv('OPENROUTER_MODEL','')
    if not key or not model: raise HTTPException(503,'Isi OPENROUTER_API_KEY pada .env dan pilih model AI.')
    params=fit_params(ai_params(),supported)
    prompt=(ROOT/'prompts/review.md').read_text(encoding='utf-8'); content=json.dumps({'scheme':scheme,'guideline_year':guide_year(year)['year'],'rubric':rules_for(scheme,year).get('rubric',[]),'system_word_counts':word_counts or [],'official_sources':guide,'proposal_data':proposal},ensure_ascii=False)
    if len(content)>int(os.getenv('MAX_CONTEXT_CHARS','180000')): raise HTTPException(413,'Konteks terlalu panjang. Kurangi lampiran; tidak ada pemotongan diam-diam.')
    timeout=float(os.getenv('AI_TIMEOUT','300')); started=time.monotonic(); data={}; choice={}
    def elapsed(): return f'{time.monotonic()-started:.0f} dtk'
    async with httpx.AsyncClient(timeout=timeout) as c:
        try:
            res=await c.post('https://openrouter.ai/api/v1/chat/completions',headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},json={'model':model,'messages':[{'role':'system','content':prompt},{'role':'user','content':content}],**params})
            res.raise_for_status(); data=res.json()
            if isinstance(data,dict) and data.get('error'):
                # OpenRouter dapat mengembalikan HTTP 200 berisi objek error dari penyedia model.
                msg=provider_error(data); log.warning('OpenRouter error dalam respons 200 (%s, %s): %s',model,elapsed(),msg)
                raise HTTPException(502,f'OpenRouter/penyedia model mengembalikan error: {msg}')
            choice=data['choices'][0]; usage=data.get('usage') or {}
            log.info('Review AI selesai: model=%s waktu=%s finish=%s prompt=%s completion=%s reasoning=%s',model,elapsed(),choice.get('finish_reason'),usage.get('prompt_tokens'),usage.get('completion_tokens'),(usage.get('completion_tokens_details') or {}).get('reasoning_tokens'))
            if choice.get('finish_reason')=='length': raise HTTPException(502,f"Respons AI terpotong karena mencapai batas AI_MAX_TOKENS={params['max_tokens']}. Naikkan AI_MAX_TOKENS di .env (maks. 128000) atau turunkan AI_REASONING_EFFORT.")
            result=validate(scheme,parse_ai_json(choice['message']['content']),proposal,guide,year); result['usage']=data.get('usage',{}); return result
        except httpx.HTTPStatusError as e:
            msg=provider_error(e.response); log.warning('OpenRouter HTTP %s (%s, %s): %s',e.response.status_code,model,elapsed(),msg)
            raise HTTPException(502,f'OpenRouter HTTP {e.response.status_code}: {msg}')
        except httpx.TimeoutException:
            log.warning('OpenRouter timeout setelah %s (AI_TIMEOUT=%s, model=%s)',elapsed(),timeout,model)
            raise HTTPException(504,f'AI belum selesai menjawab dalam {timeout:.0f} detik. Naikkan AI_TIMEOUT di .env (mis. 600) atau turunkan AI_REASONING_EFFORT.')
        except httpx.RequestError as e:
            log.warning('Koneksi OpenRouter gagal (%s, %s): %s',model,elapsed(),type(e).__name__)
            raise HTTPException(502,f'Koneksi ke OpenRouter gagal ({type(e).__name__}). Periksa koneksi internet.')
        except (ValueError,KeyError,IndexError,TypeError,AttributeError) as e:
            content_len=len(str((choice.get('message') or {}).get('content') or '')) if isinstance(choice,dict) else 0
            log.warning('Respons AI tidak valid (%s, %s): %s: %s; finish=%s; panjang konten=%s',model,elapsed(),type(e).__name__,str(e)[:200],choice.get('finish_reason') if isinstance(choice,dict) else None,content_len)
            raise HTTPException(502,f'Respons AI tidak berbentuk JSON yang valid ({type(e).__name__}). Coba jalankan ulang atau gunakan model lain.')

@app.post('/api/review')
async def review(scheme:Annotated[str,Form()],proposal:Annotated[UploadFile,File()],consent:Annotated[str,Form()]='no',attachments:Annotated[list[UploadFile]|None,File()]=None,model:Annotated[str,Form()]='',year:Annotated[str,Form()]=''):
    g=guide_year(year); year=g['year']; rule=rules_for(scheme,year)
    if consent!='yes': raise HTTPException(400,'Persetujuan pengiriman dokumen ke OpenRouter diperlukan.')
    info=await pick_model(model); model=info['id']
    files=[proposal]+(attachments or [])
    if len(files)>3: raise HTTPException(400,'Maksimal 3 dokumen.')
    if Path(proposal.filename or '').suffix.lower() not in ('.pdf','.docx'): raise HTTPException(400,'Proposal harus PDF/DOCX.')
    if LOCK.locked(): raise HTTPException(429,'Review lain sedang diproses.')
    async with LOCK:
        texts=[]; notes=[]
        for f in files:
            try:
                data=await f.read(MAX+1)
                if len(data)>MAX: raise HTTPException(413,'File melebihi batas.')
                text,n=await run_in_threadpool(extract,data,f.filename or ''); texts.append(f'[Dokumen: {Path(f.filename or "file").name}]\n'+text); notes.extend(n)
            except HTTPException: raise
            except Exception: raise HTTPException(422,'Dokumen tidak dapat dibaca atau melampaui batas struktur.')
            finally: await f.close()
        guide=await run_in_threadpool(sources,scheme,year); counts=word_checks(scheme,texts[0],year); result=await ai_review(scheme,'\n'.join(texts),guide,counts,model,info.get('params'),year)
        result.update({'scheme':scheme,'scheme_name':rule['name'],'year':year,'guideline':g['label'],'notes':notes,'word_checks':counts,'model':model,'disclaimer':'Evaluasi independen; skor PF adalah simulasi bobot × skor/4, bukan keputusan BIMA. Bukti kutipan diperiksa secara tekstual, bukan kebenaran eksternal. PKM tidak memiliki skor resmi terstruktur dalam paket.'}); return result

SEV_LABELS={'critical':'Pelanggaran','major':'Substansi utama','minor':'Teknis','unverified':'Belum terverifikasi','compliant':'Sesuai'}
SEV_COLORS={'critical':'#b42318','major':'#b54708','minor':'#175cd3','unverified':'#667085','compliant':'#067647'}
def severity_label(f):
    s=f.get('severity'); o=f.get('original_severity')
    if s=='unverified' and o=='unverified': return 'Perlu data tambahan'
    if s=='unverified' and o in SEV_LABELS: return f'Kutipan tidak cocok (semula: {SEV_LABELS[o]})'
    return SEV_LABELS.get(s,'Belum terverifikasi')
PDF_CSS="""
body{font-family:sans-serif;font-size:10pt;color:#1d2939}
h1{font-size:17pt;margin:0 0 4pt 0;color:#102b3e} h2{font-size:12.5pt;margin:14pt 0 5pt 0;color:#102b3e}
h3{font-size:10.5pt;margin:2pt 0 3pt 0} p{margin:2pt 0 4pt 0} .muted{color:#667085;font-size:8.5pt}
table{border-collapse:collapse;width:100%} th,td{border:1px solid #d0d5dd;padding:3pt 4pt;font-size:8.5pt;text-align:left;vertical-align:top} th{background:#f2f4f7}
.finding{border:1px solid #d0d5dd;padding:6pt;margin:6pt 0} .tag{font-size:8pt;font-weight:bold}
.quote{background:#f4f7fa;padding:4pt;margin:3pt 0;font-size:9pt}
"""
def esc(x): return html.escape('—' if x is None or x=='' else str(x))
def report_html(r):
    findings=[f for f in r.get('findings',[])[:150] if isinstance(f,dict)]
    is_pf=r.get('scheme')=='PF'; out=[]
    out.append(f"<h1>Hasil review: {esc(r.get('scheme_name'))} · Panduan {esc(r.get('year'))}</h1>")
    out.append(f"<p class='muted'>Model: {esc(r.get('model'))}. {esc(r.get('disclaimer'))}</p>")
    counts={k:sum(1 for f in findings if f.get('severity')==k) for k in SEV_LABELS}
    need=sum(1 for f in findings if f.get('severity')=='unverified' and f.get('original_severity','unverified')=='unverified')
    rows=[]
    if is_pf:
        score=r.get('score'); cov=r.get('coverage')
        rows.append(('Skor PF', esc(score) if score is not None else f"{esc(r.get('partial_points'))} dari bobot {esc(cov)}% (sementara)"))
    rows+=[(SEV_LABELS[k],counts[k]) for k in ('critical','major','minor','compliant')]
    rows+=[('Perlu data tambahan',need),('Kutipan tidak cocok',counts['unverified']-need)]
    out.append('<table><tr>'+''.join(f'<th>{esc(k)}</th>' for k,_ in rows)+'</tr><tr>'+''.join(f'<td>{v if isinstance(v,str) else esc(v)}</td>' for _,v in rows)+'</tr></table>')
    out.append(f"<h2>Ringkasan reviewer</h2><p>{esc(r.get('summary'))}</p>")
    for n in r.get('notes') or []: out.append(f"<p class='muted'>{esc(n)}</p>")
    wc=[w for w in r.get('word_checks') or [] if isinstance(w,dict)]
    out.append('<h2>Pemeriksaan jumlah kata</h2>')
    if wc: out.append('<table><tr><th>Bagian</th><th>Kata isian</th><th>Petunjuk template (dikecualikan)</th><th>Batas</th><th>Status</th></tr>'+''.join(f"<tr><td>{esc(w.get('section'))}</td><td>{esc(w.get('words'))}</td><td>{esc(w.get('template_words',0))}</td><td>{esc(w.get('limit'))}</td><td>{esc(w.get('status'))}</td></tr>" for w in wc)+'</table>')
    else: out.append('<p>Belum tersedia atau tidak dapat diperiksa otomatis.</p>')
    if is_pf:
        out.append('<h2>Rubrik substansi PF</h2><table><tr><th>ID</th><th>Indikator</th><th>Bobot</th><th>Skor</th><th>Alasan / bukti</th></tr>')
        for s in r.get('scores') or []:
            if isinstance(s,dict): out.append(f"<tr><td>{esc(s.get('id'))}</td><td>{esc(s.get('title'))}</td><td>{esc(s.get('weight'))}%</td><td>{esc(s.get('score'))}</td><td>{esc(s.get('reason'))}<br/><i>{esc(s.get('evidence'))}</i></td></tr>")
        out.append('</table>')
    out.append('<h2>Temuan dan rekomendasi</h2>')
    for f in findings:
        color=SEV_COLORS.get(f.get('severity'),'#667085'); src={'proposal':'ditemukan di proposal','panduan':'ditemukan di panduan'}.get(f.get('evidence_source'),'kutipan ditemukan' if f.get('evidence_verified') else 'tidak ditemukan')
        part=[f"<div class='finding'><p class='tag' style='color:{color}'>{esc(severity_label(f))} · {esc(f.get('aspect'))}</p><h3>{esc(f.get('title'))}</h3><p>{esc(f.get('reason'))}</p>"]
        if f.get('evidence'): part.append(f"<p class='quote'><b>Bukti ({esc(src)}):</b> {esc(f.get('evidence'))}</p>")
        part.append(f"<p><b>Lokasi:</b> {esc(f.get('location'))}<br/><b>Sumber:</b> {esc(f.get('source'))}</p>")
        if f.get('rule_quote'): part.append(f"<p class='quote'><b>Ketentuan ({'kutipan ditemukan' if f.get('rule_verified') else 'tidak ditemukan'}):</b> {esc(f.get('rule_quote'))}</p>")
        part.append(f"<p><b>Rekomendasi:</b> {esc(f.get('recommendation'))}</p>")
        if f.get('verification_note'): part.append(f"<p class='muted'>Catatan verifikasi: {esc(f.get('verification_note'))}</p>")
        out.append(''.join(part)+'</div>')
    if not findings: out.append('<p>Tidak ada temuan.</p>')
    return '<html><body>'+''.join(out)+'</body></html>'
def render_pdf(r):
    story=fitz.Story(html=report_html(r),user_css=PDF_CSS); buf=io.BytesIO(); writer=fitz.DocumentWriter(buf)
    page=fitz.paper_rect('a4'); area=page+(42,42,-42,-50); more=1
    while more:
        dev=writer.begin_page(page); more,_=story.place(area); story.draw(dev); writer.end_page()
    writer.close()
    with fitz.open(stream=buf.getvalue(),filetype='pdf') as d:
        for i,p in enumerate(d,1): p.insert_text((42,page.height-25),f'BIMA Review AI · bukan keputusan resmi BIMA · Halaman {i} dari {len(d)}',fontsize=7.5,fontname='helv',color=(0.4,0.44,0.5))
        return d.tobytes(garbage=3,deflate=True)
@app.post('/api/report.pdf')
async def report_pdf(request:Request):
    # PDF dibuat dari hasil review yang sudah ada di browser; tidak ada yang disimpan di server.
    try: r=await request.json()
    except Exception: raise HTTPException(400,'Data laporan tidak valid.')
    if not isinstance(r,dict) or not isinstance(r.get('findings'),list): raise HTTPException(400,'Data laporan tidak valid.')
    scheme=r.get('scheme') if any(r.get('scheme') in g['rules'] for g in YEARS.values()) else 'hasil'
    try: pdf=await run_in_threadpool(render_pdf,r)
    except Exception: raise HTTPException(500,'PDF gagal dibuat.')
    return Response(pdf,media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="review-{scheme}.pdf"'})
