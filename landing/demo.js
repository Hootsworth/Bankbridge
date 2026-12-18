const views=[
 [['Narration','Debit','Credit'],['NEFT / Lotus Stores','—','₹22,500'],['UPI / Paper & Ink','₹1,250','—'],['Bank charges','₹35.40','—']],
 [['Ledger','Voucher','Amount'],['Lotus Stores','Receipt','₹22,500'],['Paper & Ink','Payment','₹1,250'],['Bank charges','Payment','₹35.40']],
 [['Lotus Stores','Debit','Credit'],['Bank','₹22,500','—'],['Bill LS-104','—','₹15,000'],['Bill LS-108','—','₹7,500']]
]
const buttons=document.querySelectorAll('.tabs button')
function show(index){
 buttons.forEach((b,i)=>b.setAttribute('aria-pressed',i===index))
 const table=document.createElement('table')
 views[index].forEach((line,i)=>{
  const row=table.insertRow()
  line.forEach(value=>{const cell=document.createElement(i?'td':'th');cell.textContent=value;row.append(cell)})
 })
 document.querySelector('#example').replaceChildren(table)
}
buttons.forEach((b,i)=>b.onclick=()=>show(i))
show(0)
