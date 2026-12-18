const views=[
 [['Narration','Debit','Credit'],['NEFT / Lotus Stores','—','₹22,500'],['UPI / Paper & Ink','₹1,250','—'],['Bank charges','₹35.40','—']],
 [['Lotus Stores','Invoice','Applied'],['04 Apr','LS-104','₹15,000'],['09 Apr','LS-108','₹7,500'],['Total','','₹22,500']],
 [['Invoice','Books','GSTR-1'],['LS-104','₹15,000','₹15,000'],['LS-108','₹7,500','Missing'],['Difference','','₹7,500']],
 [['Entry','Repeat','Next due'],['Office rent','Monthly','01 May'],['Cleaning','Weekly','04 May'],['Maintenance','Quarterly','01 Jul']]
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
