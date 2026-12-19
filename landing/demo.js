const views=[
 [['Bank','Debit','Credit'],['Opening capital','₹50,000','—'],['Customer receipt','₹8,000','—'],['Studio rent','—','₹3,000'],['Closing balance','₹55,000','—']],
 [['Customer bill','INR'],['Invoice','₹12,000'],['Receipt matched','₹8,000'],['Outstanding','₹4,000']],
 [['Reconciliation','INR'],['Book balance','₹55,000'],['Uncleared rent cheque','−₹3,000'],['Statement balance','₹58,000'],['Unexplained difference','₹0']],
 [['Ledger','Debit','Credit'],['Bank','₹55,000','—'],['Receivables','₹4,000','—'],['Rent','₹3,000','—'],['Capital','—','₹50,000'],['Sales','—','₹12,000'],['Total','₹62,000','₹62,000']],
 [['Ledger','INR'],['Sales','₹12,000'],['Rent expense','₹3,000'],['Net profit','₹9,000']],
 [['Assets','INR'],['Bank','₹55,000'],['Receivables','₹4,000'],['Total assets','₹59,000'],['Liabilities','₹0'],['Capital + earnings','₹59,000']],
 [['May projection','INR'],['April closing cash','₹55,000'],['Assumed rent','−₹3,000'],['Expected collection','₹0'],['Projected cash','₹52,000']],
 [['Outward supplies','Base amount'],['Books','₹12,000'],['GSTR-1','₹11,800'],['1A change','—'],['Revised total','₹11,800'],['Difference','₹200']],
 [['Notebook carton','Quantity','Cost'],['Received','10','₹100'],['Sold','0','₹0'],['In stock','10','₹100']],
 [['Control','Value','Status'],['Ledger ID','LDG-A1B2C3D4E5F6','Immutable'],['Display name','Old Client','Active'],['Journal lines rewritten','0','Protected'],['Audit chain & signature','Ed25519 valid','Verified']],
 [['Integrated invoice','Before','After'],['Stock on hand (kg)','10.000','10.000'],['COGS recognised','₹0','₹0'],['GST Output (18%)','₹0','₹0'],['Customer receivable','₹0','₹0']],
 [['Payroll & tax (₹)','Gross / Liab','Status'],['Basic salary','₹40,000','Draft'],['PF / ESI / PT','₹0','Pending'],['Net pay (bank advice)','₹40,000','Not posted'],['GST RCM (cash only)','₹900','Cash payable']],
 [['Collaboration & API','State','Guard'],['Branch sync outbox','1 pending','HMAC-SHA256'],['Multi-user server','seq 42','expected_seq 409'],['ReportingDriver','?mode=ro','Read-only'],['Webhook queue','Paused','Disabled by default']]
]
const buttons=document.querySelectorAll('.tabs button')
function show(index){
 buttons.forEach((b,i)=>b.setAttribute('aria-pressed',i===index))
 const table=document.createElement('table')
 views[index].forEach((line,i)=>{
  const row=table.insertRow()
  line.forEach(value=>{const cell=document.createElement(i?'td':'th');cell.textContent=value;row.append(cell)})
 })
 const region=document.querySelector('#example')
 region.replaceChildren(table)
 if(index===6){
  const toggle=document.createElement('button')
  toggle.type='button'
  let include=false
  toggle.textContent='Include ₹4,000 collection'
  toggle.onclick=()=>{
   include=!include
   table.rows[3].cells[1].textContent=include?'₹4,000':'₹0'
   table.rows[4].cells[1].textContent=include?'₹56,000':'₹52,000'
   toggle.textContent=include?'Remove collection':'Include ₹4,000 collection'
  }
  region.append(toggle)
 }
 if(index===8){
  const toggle=document.createElement('button')
  toggle.type='button'
  toggle.textContent='Sell 3 notebooks'
  toggle.setAttribute('aria-pressed','false')
  toggle.onclick=()=>{
   const sold=toggle.getAttribute('aria-pressed')==='false'
   table.rows[2].cells[1].textContent=sold?'3':'0'
   table.rows[2].cells[2].textContent=sold?'₹30':'₹0'
   table.rows[3].cells[1].textContent=sold?'7':'10'
   table.rows[3].cells[2].textContent=sold?'₹70':'₹100'
   toggle.textContent=sold?'Reset carton':'Sell 3 notebooks'
   toggle.setAttribute('aria-pressed',String(sold))
  }
  region.append(toggle)
 }
 if(index===7){
  const toggle=document.createElement('button')
  toggle.type='button'
  toggle.textContent='Include GSTR-1A amendment'
  toggle.setAttribute('aria-pressed','false')
  toggle.onclick=()=>{
   const include=toggle.getAttribute('aria-pressed')==='false'
   table.rows[3].cells[1].textContent=include?'₹200':'—'
   table.rows[4].cells[1].textContent=include?'₹12,000':'₹11,800'
   table.rows[5].cells[1].textContent=include?'₹0':'₹200'
   toggle.textContent=include?'Show original figures':'Include GSTR-1A amendment'
   toggle.setAttribute('aria-pressed',String(include))
  }
  region.append(toggle)
 }
 if(index===9){
  const toggle=document.createElement('button')
  toggle.type='button'
  toggle.textContent='Rename ledger & verify audit chain'
  toggle.setAttribute('aria-pressed','false')
  toggle.onclick=()=>{
   const renamed=toggle.getAttribute('aria-pressed')==='false'
   table.rows[2].cells[1].textContent=renamed?'Renamed Client':'Old Client'
   table.rows[2].cells[2].textContent=renamed?'Alias kept':'Active'
   table.rows[4].cells[2].textContent=renamed?'Chain extended':'Verified'
   toggle.textContent=renamed?'Reset ledger name':'Rename ledger & verify audit chain'
   toggle.setAttribute('aria-pressed',String(renamed))
  }
  region.append(toggle)
 }
 if(index===10){
  const toggle=document.createElement('button')
  toggle.type='button'
  toggle.textContent='Post 2.500 kg invoice (₹1,000 + 18% GST)'
  toggle.setAttribute('aria-pressed','false')
  toggle.onclick=()=>{
   const posted=toggle.getAttribute('aria-pressed')==='false'
   table.rows[1].cells[2].textContent=posted?'7.500':'10.000'
   table.rows[2].cells[2].textContent=posted?'₹600':'₹0'
   table.rows[3].cells[2].textContent=posted?'₹180':'₹0'
   table.rows[4].cells[2].textContent=posted?'₹1,180':'₹0'
   toggle.textContent=posted?'Reverse preview':'Post 2.500 kg invoice (₹1,000 + 18% GST)'
   toggle.setAttribute('aria-pressed',String(posted))
  }
  region.append(toggle)
 }
 if(index===11){
  const toggle=document.createElement('button')
  toggle.type='button'
  toggle.textContent='Post payroll & apply Rule 88A offset'
  toggle.setAttribute('aria-pressed','false')
  toggle.onclick=()=>{
   const posted=toggle.getAttribute('aria-pressed')==='false'
   table.rows[1].cells[2].textContent=posted?'Posted (1 journal)':'Draft'
   table.rows[2].cells[1].textContent=posted?'₹2,000':'₹0'
   table.rows[2].cells[2].textContent=posted?'ECR / PT ready':'Pending'
   table.rows[3].cells[1].textContent=posted?'₹38,000':'₹40,000'
   table.rows[3].cells[2].textContent=posted?'Advice matched':'Not posted'
   table.rows[4].cells[2].textContent=posted?'Zero ITC used':'Cash payable'
   toggle.textContent=posted?'Reset preview':'Post payroll & apply Rule 88A offset'
   toggle.setAttribute('aria-pressed',String(posted))
  }
  region.append(toggle)
 }
 if(index===12){
  const toggle=document.createElement('button')
  toggle.type='button'
  toggle.textContent='Sync branch package & replay check'
  toggle.setAttribute('aria-pressed','false')
  toggle.onclick=()=>{
   const synced=toggle.getAttribute('aria-pressed')==='false'
   table.rows[1].cells[1].textContent=synced?'0 pending':'1 pending'
   table.rows[1].cells[2].textContent=synced?'HMAC verified · 1×':'HMAC-SHA256'
   table.rows[2].cells[1].textContent=synced?'seq 43':'seq 42'
   table.rows[2].cells[2].textContent=synced?'Replay ignored':'expected_seq 409'
   table.rows[3].cells[2].textContent=synced?'Consolidated OK':'Read-only'
   toggle.textContent=synced?'Reset sync preview':'Sync branch package & replay check'
   toggle.setAttribute('aria-pressed',String(synced))
  }
  region.append(toggle)
 }
 if(index===2){
  const toggle=document.createElement('button')
  toggle.type='button'
  toggle.textContent='Clear rent cheque'
  toggle.onclick=()=>{
   const cleared=toggle.textContent==='Clear rent cheque'
   table.rows[2].cells[1].textContent=cleared?'₹0':'−₹3,000'
   table.rows[3].cells[1].textContent=cleared?'₹55,000':'₹58,000'
   toggle.textContent=cleared?'Show pending cheque':'Clear rent cheque'
  }
  region.append(toggle)
 }
}
buttons.forEach((b,i)=>b.onclick=()=>show(i))
show(0)
