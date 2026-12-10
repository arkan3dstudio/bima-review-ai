const $=id=>document.getElementById(id);
let report=null,models=[],verified=null;
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n};
const labels={critical:'Pelanggaran',major:'Substansi utama',minor:'Teknis',unverified:'Belum terverifikasi',compliant:'Sesuai'};
const needsData=f=>f.severity==='unverified'&&(f.original_severity||'unverified')==='unverified';
const sevLabel=f=>f.severity!=='unverified'?labels[f.severity]:needsData(f)?'Perlu data tambahan':'Kutipan tidak cocok (semula: '+(labels[f.original_severity]||'?')+')';
const evSrc=f=>f.evidence_source==='panduan'?'(ditemukan di panduan)':f.evidence_verified?'(ditemukan di proposal)':'(tidak ditemukan)';
const usd=v=>v==null?'—':v===0?'gratis':v<0.01?'$'+v.toFixed(4):'$'+v.toFixed(v<1?3:2);
const perM=v=>v===0?'0':'$'+(+v).toLocaleString('en-US',{maximumFractionDigits:3});
const ctxK=v=>v>=1e6?(v/1e6).toLocaleString('id-ID',{maximumFractionDigits:1})+' jt':Math.round(v/1000)+' rb';
const LAST='bima-review-model';

/* ---------- Model: katalog, pencarian, verifikasi ---------- */
let defaultModel='';
function selectedModel(){return models.find(m=>m.id===$('modelselect').value)}
function setBadge(cls,text){const b=$('modelbadge');b.className='badge '+cls;b.textContent=text;b.title=text}
function setState(cls,content){const s=$('verifystate');s.className='state '+cls;s.replaceChildren(...[].concat(content))}
function setReady(ok){
  $('submit').disabled=!ok;
  $('submithint').textContent=ok?'Model: '+verified.name+' · perkiraan '+usd(verified.estimate_usd)+' per review':'Verifikasi model terlebih dahulu.';
}
function resetVerify(){
  verified=null;setReady(false);setBadge('idle','Model belum diverifikasi');
  setState('idle','Belum diverifikasi. Pilih model lalu klik Proses Verifikasi.');
}
function showMeta(){
  const m=selectedModel();
  $('modelmeta').textContent=m?`${m.id} · konteks ${ctxK(m.context_length)} token · tarif ${perM(m.price_in_per_m)} input / ${perM(m.price_out_per_m)} output per juta token · perkiraan ${usd(m.estimate_usd)} per review`+(m.json?'':' · tanpa mode JSON bawaan'):'';
}
function renderModels(){
  const sel=$('modelselect'),q=$('modelsearch').value.trim().toLowerCase(),keep=sel.value||localStorage.getItem(LAST)||defaultModel;
  const list=models.filter(m=>!q||m.id.toLowerCase().includes(q)||m.name.toLowerCase().includes(q));
  sel.replaceChildren();
  const groups=new Map();
  for(const m of list){const g=m.recommended?'★ Rekomendasi':m.provider;if(!groups.has(g))groups.set(g,[]);groups.get(g).push(m)}
  for(const [g,items] of groups){
    const og=el('optgroup');og.label=g+' ('+items.length+')';
    for(const m of items){const o=el('option',`${m.name} — ${usd(m.estimate_usd)}/review`);o.value=m.id;og.append(o)}
    sel.append(og);
  }
  if(!list.length){const o=el('option','Tidak ada model yang cocok dengan pencarian');o.value='';o.disabled=true;sel.append(o)}
  if(list.some(m=>m.id===keep))sel.value=keep;
  showMeta();
  if(verified&&sel.value!==verified.model)resetVerify();
}
async function loadModels(refresh){
  const btn=$('sync'),info=$('syncinfo');btn.disabled=true;btn.classList.add('busy');
  info.textContent=refresh?'Menyinkronkan katalog dari OpenRouter…':'Memuat daftar model…';
  try{
    const res=await fetch('/api/models'+(refresh?'?refresh=1':''));const data=await res.json();
    if(!res.ok)throw new Error(typeof data.detail==='string'?data.detail:'Gagal memuat model.');
    models=data.models;
    const t=data.synced_at?new Date(data.synced_at*1000).toLocaleString('id-ID',{dateStyle:'medium',timeStyle:'short'}):'—';
    $('synctitle').textContent=models.length+' model tersedia';
    info.textContent=`Disinkronkan ${t} · hanya model teks dengan konteks ≥ ${ctxK(data.min_context)} token`+(data.restricted?' · dibatasi OPENROUTER_MODELS':'');
    renderModels();
  }catch(err){info.textContent=err.message;info.classList.add('error')}
  finally{btn.disabled=false;btn.classList.remove('busy')}
}
async function verifyModel(){
  const id=$('modelselect').value;if(!id)return;
  const btn=$('verify');btn.disabled=true;btn.classList.add('busy');resetVerify();
  setState('busy','Memeriksa API key dan model di OpenRouter…');setBadge('idle','Memverifikasi…');
  try{
    const res=await fetch('/api/verify',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:id})});
    const data=await res.json();
    if(!res.ok)throw new Error(typeof data.detail==='string'?data.detail:'Verifikasi gagal.');
    if($('modelselect').value!==data.model)return;  // pilihan berubah saat menunggu
    verified=data;localStorage.setItem(LAST,data.model);
    const dl=el('dl');
    const rows=[['Model',data.name],['ID',data.model],['Konteks',ctxK(data.context_length)+' token'],['Tarif',perM(data.price_in_per_m)+' input / '+perM(data.price_out_per_m)+' output per juta token'],['Perkiraan biaya',usd(data.estimate_usd)+' per review (±36 rb token masuk, ±24 rb keluar)']];
    if(data.limit_remaining!=null)rows.push(['Sisa limit key','$'+(+data.limit_remaining).toFixed(2)]);
    for(const [k,v] of rows)dl.append(el('dt',k),el('dd',v));
    setState('ok',[el('strong','✓ Terverifikasi — siap digunakan'),el('span','API key aktif dan model tersedia di OpenRouter.'),dl]);
    setBadge('ok',data.name);setReady(true);
  }catch(err){setState('err',[el('strong','✕ Verifikasi gagal'),el('span',err.message)]);setBadge('err','Verifikasi gagal')}
  finally{btn.disabled=false;btn.classList.remove('busy')}
}
let years=[];
function renderSchemes(){
  const y=years.find(x=>String(x.year)===$('year').value),sel=$('scheme'),keep=sel.value;sel.replaceChildren();
  if(!y)return;
  for(const [code,name] of Object.entries(y.schemes)){const o=el('option',name+' ('+code+')');o.value=code;sel.append(o)}
  if([...sel.options].some(o=>o.value===keep))sel.value=keep;
  $('guidelabel').textContent='Sumber: '+y.label;
}
fetch('/api/config').then(r=>r.json()).then(c=>{
  defaultModel=c.model||'';
  years=c.years||[];const ys=$('year');ys.replaceChildren();
  for(const y of years){const o=el('option',y.year+(y.year===c.latest?' (terbaru)':''));o.value=y.year;ys.append(o)}
  ys.value=c.latest;renderSchemes();ys.addEventListener('change',renderSchemes);
  if(!c.configured){setBadge('err','API key belum diisi');setState('err',[el('strong','OPENROUTER_API_KEY belum diisi'),el('span','Isi API key pada file .env di server, lalu jalankan ulang server.')])}
}).catch(()=>{}).finally(()=>loadModels(false));
$('sync').onclick=()=>loadModels(true);
$('verify').onclick=verifyModel;
$('modelsearch').addEventListener('input',renderModels);
$('modelselect').addEventListener('change',()=>{showMeta();if(!verified||$('modelselect').value!==verified.model)resetVerify()});

/* ---------- Hasil review ---------- */
function table(target,heads,rows){target.replaceChildren();if(!rows.length){target.append(el('p','Belum tersedia atau tidak dapat diperiksa otomatis.'));return}const wrap=el('div',undefined,'scroll'),t=el('table'),h=el('tr');heads.forEach(x=>h.append(el('th',x)));t.append(h);rows.forEach(row=>{let tr=el('tr');row.forEach(x=>tr.append(el('td',String(x??'—'))));t.append(tr)});wrap.append(t);target.append(wrap)}
function findings(){
  const target=$('findings');target.replaceChildren();
  const subset=report.findings.filter(f=>$('filter').value==='all'||f.severity===$('filter').value);
  for(const f of subset){
    const box=el('article',undefined,'finding '+f.severity);
    box.append(el('small',sevLabel(f)+' · '+f.aspect),el('h3',f.title),el('p',f.reason));
    if(f.evidence)box.append(el('blockquote','Bukti '+evSrc(f)+': '+f.evidence));
    box.append(el('p','Lokasi: '+f.location),el('p','Sumber: '+f.source));
    if(f.rule_quote)box.append(el('blockquote','Ketentuan '+(f.rule_verified?'(kutipan ditemukan)':'(tidak ditemukan atau kurang dari 6 kata)')+': '+f.rule_quote));
    box.append(el('p','Rekomendasi: '+f.recommendation));
    if(f.verification_note)box.append(el('p','Catatan verifikasi: '+f.verification_note,'muted'));
    target.append(box);
  }
  if(!subset.length)target.append(el('p','Tidak ada temuan pada kategori ini.'));
}
function show(r){
  report=r;$('results').hidden=false;$('resulttitle').textContent=r.scheme_name+' · Panduan '+r.year;
  $('summary').textContent=r.summary;$('disclaimer').textContent=r.disclaimer+' Model: '+r.model;
  $('notes').replaceChildren(...r.notes.map(n=>el('p',n,'muted')));
  const m=$('metrics');m.replaceChildren();
  const nNeed=r.findings.filter(needsData).length,nBad=r.findings.filter(f=>f.severity==='unverified').length-nNeed,pf=r.scheme==='PF';
  const values=[[pf&&r.score==null?'Skor PF sementara':'Skor PF',!pf?'—':r.score!=null?r.score:r.coverage?r.partial_points+' / '+r.coverage:'—'],['Cakupan bobot',pf?r.coverage+'%':'—'],...['critical','major','minor','compliant'].map(k=>[labels[k],r.findings.filter(f=>f.severity===k).length]),['Perlu data tambahan',nNeed],['Kutipan tidak cocok',nBad]];
  if(r.usage&&r.usage.cost!=null)values.push(['Biaya review',usd(+r.usage.cost)]);
  for(const [k,v] of values){const box=el('div',undefined,'metric');box.append(el('strong',String(v)),el('span',k));m.append(box)}
  table($('words'),['Bagian','Kata isian','Kata petunjuk template (dikecualikan)','Batas','Status'],r.word_checks.map(w=>[w.section,w.words,w.template_words??0,w.limit,w.status]));
  $('rubricpanel').hidden=r.scheme!=='PF';
  table($('rubric'),['ID','Indikator','Bobot','Skor (1–4)','Alasan / bukti'],r.scores.map(s=>[s.id,s.title,s.weight+'%',s.score,s.reason+' '+s.evidence]));
  $('filter').value='all';findings();$('results').scrollIntoView({behavior:'smooth'});
}
$('filter').addEventListener('change',findings);
$('form').addEventListener('submit',async e=>{
  e.preventDefault();const button=$('submit'),status=$('status');
  if(!verified){status.className='error';status.textContent='Verifikasi model terlebih dahulu.';return}
  const f=new FormData(e.target);const files=[...e.target.elements.attachments.files];
  if(files.length>2){status.textContent='Maksimal 2 lampiran.';return}
  f.delete('attachments');files.forEach(x=>f.append('attachments',x));
  f.set('consent',$('consent').checked?'yes':'no');f.set('model',verified.model);
  button.disabled=true;$('verify').disabled=true;$('modelselect').disabled=true;status.className='';
  status.textContent='Memproses dokumen dan melakukan evaluasi AI dengan '+verified.name+'… Jangan muat ulang halaman.';
  try{
    const res=await fetch('/api/review',{method:'POST',body:f});const data=await res.json();
    if(!res.ok)throw new Error(typeof data.detail==='string'?data.detail:'Permintaan gagal.');
    show(data);status.textContent='Review selesai.';
  }catch(err){status.className='error';status.textContent=err.message}
  finally{button.disabled=!verified;$('verify').disabled=false;$('modelselect').disabled=false}
});
$('download').onclick=()=>{if(!report)return;const u=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));const a=el('a');a.href=u;a.download='review-'+report.scheme+'.json';a.click();URL.revokeObjectURL(u)};
$('print').onclick=async()=>{
  if(!report)return;const b=$('print'),old=b.textContent;b.disabled=true;b.textContent='Menyiapkan PDF…';
  try{
    const res=await fetch('/api/report.pdf',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(report)});
    if(!res.ok){let d='PDF gagal dibuat.';try{d=(await res.json()).detail||d}catch(e){}throw new Error(d)}
    const u=URL.createObjectURL(await res.blob());const a=el('a');a.href=u;a.download='review-'+report.scheme+'.pdf';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),2000);
  }catch(err){$('status').className='error';$('status').textContent=err.message}
  finally{b.disabled=false;b.textContent=old}
};
