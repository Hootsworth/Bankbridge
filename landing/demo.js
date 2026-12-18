const views=[
 [['Bank','Debit','Credit'],['Opening capital','₹50,000','—'],['Customer receipt','₹8,000','—'],['Studio rent','—','₹3,000'],['Closing balance','₹55,000','—']],
 [['Customer bill','INR'],['Invoice','₹12,000'],['Receipt matched','₹8,000'],['Outstanding','₹4,000']],
 [['Ledger','Debit','Credit'],['Bank','₹55,000','—'],['Receivables','₹4,000','—'],['Rent','₹3,000','—'],['Capital','—','₹50,000'],['Sales','—','₹12,000'],['Total','₹62,000','₹62,000']],
 [['Ledger','INR'],['Sales','₹12,000'],['Rent expense','₹3,000'],['Net profit','₹9,000']],
 [['Assets','INR'],['Bank','₹55,000'],['Receivables','₹4,000'],['Total assets','₹59,000'],['Liabilities','₹0'],['Capital + earnings','₹59,000']]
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
