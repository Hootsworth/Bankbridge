const $=id=>document.getElementById(id), el=(tag,text)=>{let n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n}
let mapping={},file,model,online=false,busy=false
const currency=new Intl.NumberFormat('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})
const money=n=>currency.format(Math.abs(n))
function notice(text,ok=false){
 $('notice').hidden=!text;$('notice').textContent=text;$('notice').className=ok?'good':''
 if(text) $('notice').scrollIntoView({block:'nearest'})
}
async function work(fn){
 if(busy)return
 busy=true;$('workspace').disabled=true;document.body.classList.add('busy')
 try{await fn()}catch(e){notice(e.message)}
 finally{busy=false;$('workspace').disabled=false;document.body.classList.remove('busy');update()}
}
function config(){
 return {company:$('company').value.trim(),bank:$('bank').value.trim(),auto:$('auto').checked,
 rules:Array.from($('rules').children,n=>({side:n.children[0].value,text:n.children[1].value.trim(),ledger:n.children[2].value.trim()}))}
}
async function api(path,cfg){
 let opts={headers:{'X-Bridge':document.querySelector('meta[name=token]').content}}
 if(cfg){
  const body=new FormData();body.append('file',file);body.append('mapping',JSON.stringify(mapping));body.append('config',JSON.stringify(cfg))
  if(['post','export'].includes(path))body.append('choices',JSON.stringify(model.rows.map(r=>r.ledger)))
  Object.assign(opts,{method:'POST',body})
 }
 let res=await fetch('/api/'+path,opts)
 if(!res.ok)throw Error((await res.json().catch(()=>({}))).error||'Request failed. Check file size and reload Bankbridge.')
 return path==='export'?res.blob():res.json()
}
function list(id,arr){$(id).replaceChildren(...arr.map(x=>new Option(x,x)))}
async function ledgers(){
 list('banks',[]);list('ledgers',[])
 if(!online||!$('company').value)return
 let items=await api('ledgers?company='+encodeURIComponent($('company').value))
 list('ledgers',Object.keys(items));list('banks',Object.keys(items).filter(k=>/^bank (accounts|o[d c]+ a\/c)$/i.test(items[k])))
 $('hint').textContent=Object.keys(items).length+' ledgers available in this company.'
}
async function connect(){
 try{list('companies',await api('companies'));online=true}
 catch(e){online=false;$('hint').textContent='Enter names for XML export or connect TallyPrime on this computer.'}
 $('connection').textContent=online?'●  TallyPrime connected':'●  TallyPrime offline · Retry'
 $('connection').className=online?'online':''
 await ledgers();update()
}
function input(value,placeholder,options){
 let n=el('input');n.value=value;n.placeholder=placeholder;n.setAttribute('aria-label',placeholder)
 if(options)n.setAttribute('list',options)
 return n
}
function rule(r={side:'out',text:'',ledger:''}){
 let div=el('div'),side=el('select'),remove=el('button','×')
 side.append(new Option('Payment','out'),new Option('Receipt','in'));side.value=r.side
 remove.onclick=()=>{div.remove();applyRules()};div.className='rule'
 div.append(side,input(r.text,'Contains'),input(r.ledger,'Ledger','ledgers'),remove)
 div.oninput=applyRules;$('rules').append(div)
}
function applyRules(){
 if(!model)return
 let rules=config().rules
 for(let r of model.rows){
  if(r.manual)continue
  let hits=new Set(rules.filter(a=>a.text.length>=3&&a.side===(+r.amount>0?'in':'out')&&r.description.toLowerCase().includes(a.text.toLowerCase())).map(a=>a.ledger))
  r.ledger=hits.size===1?[...hits][0]:''
  if(r.input)r.input.value=r.ledger
 }
 update()
}
function update(){
 const rows=model?.rows||[], fresh=rows.filter(r=>!r.status), missing=fresh.filter(r=>!r.ledger).length
 const ready=fresh.length&&!missing&&!model.issues.length&&rows.every(r=>!r.status||r.status==='posted')&&$('company').value.trim()&&$('bank').value.trim()
 $('export').disabled=!ready;$('post').disabled=!ready||!online
 $('save').disabled=!model?.eligible;$('forget').hidden=!model?.profile
 $('summary').textContent=!model?'No statement selected':missing?missing+' need a counter-ledger':fresh.length+' new · '+rows.filter(r=>r.status==='posted').length+' previously posted'
}
function render(){
 const rows=model?.rows||[],issues=[...(model?.issues||[])]
 $('rows').replaceChildren();$('empty').hidden=!!rows.length
 $('count').textContent=rows.length+' transactions'
 let dr=0,cr=0
 for(let r of rows){
  const tr=el('tr'),desc=el('td',r.description),dest=el('td')
  desc.append(el('small',[r.reference,r.sheet+' · '+r.row].filter(Boolean).join(' · ')))
  if(r.status){
   dest.textContent=r.status==='posted'?'Already posted':r.status
   if(r.status!=='posted')issues.push('Row '+r.row+' — '+r.status+' · reconcile BB-'+r.id.slice(0,12)+' before importing.')
  }else{
   r.input=input(r.ledger,'Select ledger','ledgers')
   r.input.oninput=()=>{r.ledger=r.input.value.trim();r.manual=!!r.ledger;update()}
   dest.append(r.input)
  }
  let n=+r.amount;if(n>0)cr+=Math.round(n*100);else dr-=Math.round(n*100)
  tr.append(el('td',r.date),desc,el('td',n<0?money(n):'—'),el('td',n>0?money(n):'—'),dest)
  $('rows').append(tr)
 }
 $('issues').hidden=!issues.length;$('issues').textContent=issues.join('\n')
 $('totals').hidden=!rows.length;$('totals').textContent='Payments ₹'+money(dr/100)+'     ·     Receipts ₹'+money(cr/100)
 update()
}
async function refresh(keep=false){
 if(!file)return
 let prev=model;model=null;render()
 model=await api('preview',config())
 if(keep)model.rows.forEach((r,i)=>{if(prev?.rows[i]?.manual)Object.assign(r,{manual:true,ledger:prev.rows[i].ledger})})
 render()
}
async function send(auto){
 notice('Sending vouchers to TallyPrime…',true)
 try{
  const result=await api(auto?'auto':'post',config())
  notice(result.posted+' vouchers posted to '+config().company+' · '+config().bank,true)
 }finally{await refresh(true)}
}
async function load(f,custom={},allowAuto=true){
 mapping=custom
 if(!f)return
 file=f;model=null;render();notice('')
 $('filename').textContent=f.name;$('meta').textContent='Choose another file to replace it'
 $('company').value=$('bank').value='';$('rules').replaceChildren();$('auto').checked=false
 $('owner').textContent='Check file format or map custom columns below.'
 model=await api('preview',{})
 const p=model.profile
 $('owner').textContent=[model.holder,model.account?'Account '+model.account:'Account number unavailable'].filter(Boolean).join(' · ')
 if(p){$('company').value=p.company;$('bank').value=p.bank;$('auto').checked=p.auto;p.rules.forEach(rule)}
 render()
 if(allowAuto&&p?.auto&&!$('pause').checked&&model.eligible&&!model.issues.length&&model.rows.some(r=>!r.status)&&model.rows.every(r=>r.status==='posted'||(!r.status&&r.ledger))){
  await send(true)
 }else if(p?.auto)notice('Automatic posting paused. Review the rows below.')
 await ledgers()
}
$('connection').onclick=()=>work(connect)
$('file').onchange=e=>{let f=e.target.files[0];e.target.value='';work(()=>load(f))}
$('drop').onkeydown=e=>{if(e.key==='Enter')$('file').click()}
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('over')}
$('drop').ondragleave=()=>$('drop').classList.remove('over')
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('over');work(()=>load(e.dataTransfer.files[0]))}
$('company').onchange=()=>work(async()=>{$('bank').value='';await refresh();await ledgers()})
$('bank').onchange=()=>work(()=>refresh(true))
$('company').oninput=$('bank').oninput=()=>{$('post').disabled=$('export').disabled=true}
$('add').onclick=()=>rule()
$('save').onclick=()=>work(async()=>{
 let c=config()
 if(!confirm('Map '+model.holder+' / '+model.account+' to '+c.company+' / '+c.bank+'? '+(c.auto?'Future fully matched uploads will create live vouchers without confirmation. Check existing entries first.':'')))return
 await api('save',c);await refresh(true);notice('Account mapping saved locally.',true)
})
$('forget').onclick=()=>work(async()=>{await api('forget',{});await load(file,mapping);notice('Mapping removed.',true)})
$('export').onclick=()=>work(async()=>{
 let link=el('a');link.href=URL.createObjectURL(await api('export',config()));link.download='Bankbridge-vouchers.xml';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000)
 notice('XML downloaded. Manual imports are outside the local duplicate history.',true)
})
$('post').onclick=()=>work(async()=>{
 if(confirm('Create '+model.rows.filter(r=>!r.status).length+' new vouchers in '+config().company+' / '+config().bank+'? Verify the account, ledgers and any existing Tally entries first.'))await send(false)
})
update();connect().catch(e=>notice(e.message))

for(const [name,title] of Object.entries({date:'Date',description:'Narration',out:'Debit',in:'Credit',amount:'Amount',side:'Dr/Cr',ref:'Reference',balance:'Balance'})){
 const label=el('label',title),box=input('','e.g. A');box.name=name;label.append(box);$('mapping').append(label)
}
$('map').onclick=()=>work(async()=>{
 if(!file)throw Error('Choose a file first')
 let custom={signed:$('signed').checked}
 for(const box of $('mapping').querySelectorAll('input'))custom[box.name]=box.value.trim()
 await load(file,custom)
})
$('reset').onclick=()=>work(()=>load(file,{},false))
