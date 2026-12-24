const $=(s,e=document)=>e.querySelector(s), esc=t=>String(t??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const I=p=>`<svg class="i" viewBox="0 0 18 18" aria-hidden="true">${p}</svg>`, IC={
 printer:I('<path d="M2.5 15.5v-13h13v13z"/><path class="a" d="M7 5.5h4v3l-2 2-2-2z"/><path d="M5 13.5h8"/>'),
 filament:I('<ellipse cx="6" cy="9" rx="3" ry="6.5"/><path d="M6 2.500h6M6 15.500h6"/><path d="M12 2.500c1.700 0 3 2.900 3 6.500s-1.300 6.500-3 6.500"/><path class="a" d="M9 9h8"/>'),
 process:I('<path d="M2 5h3M8.500 5H16M2 13h7.500M13 13h3"/><path class="a" d="M5 3h3.500v4H5zM9.500 11H13v4H9.500z"/>'),
 before:I('<circle cx="9" cy="11" r="4.500"/><path class="a" d="M3 3.500h11M11.500 1.500l2.500 2-2.500 2"/>'),
 push:I('<circle cx="9" cy="13" r="3.500"/><path class="a" d="M9 1.500v6M6.500 5L9 7.500 11.500 5"/>'),
 after:I('<circle cx="9" cy="11" r="4.500"/><path class="a" d="M15 3.500H4M6.500 1.500L4 3.500l2.500 2"/>'),
 job:I('<path d="M3 1.500h8l4 4v11H3z"/><path class="a" d="M6 9h6M6 12h6"/>'),
 cal:I('<path d="M2.500 2.500v13h13"/><path class="a" d="M5 12c3 0 3-7 5-7s2 3 5 3"/>'),
 scan:I('<path d="M2 15.500h14"/><path class="a" d="M2 12c4 0 5-8.500 7-8.500S12 12 16 12"/>'),
 fil:I('<ellipse cx="6" cy="9" rx="3" ry="6.5"/><path d="M6 2.500h6M6 15.500h6"/><path d="M12 2.500c1.700 0 3 2.900 3 6.500s-1.300 6.500-3 6.500"/><path class="a" d="M9 9h8M14 6l3 3-3 3"/>'),
 score:I('<circle cx="9" cy="9.500" r="6.500"/><path class="a" d="M9 6v3.500l2.500 1.500"/>'),
 save:I('<path d="M2.500 2.500h10l3 3v10h-13z"/><path d="M5.500 2.500v3.500h6V2.500M5.500 15.500v-5h7v5"/>'),
 del:I('<path d="M3 4.500h12M7 4.500v-2h4v2M4.500 4.500l.7 11h7.600l.7-11M7.500 7.500v5M10.500 7.500v5"/>'),
 undo:I('<path d="M2.500 3v4.500H7"/><path d="M3 7.500A6.500 6.500 0 1 1 3.500 12"/>')};
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
/* one settings row, as in the Process panel */
function field(s,v){
  const id='f_'+s.key,u=s.unit?`<span>${s.unit}</span>`:'';let c;
  if(s.kind==='bool')c=`<input type="checkbox" id="${id}" data-k="${s.key}" ${v?'checked':''}>`;
  else if(s.kind==='choice')c=`<select id="${id}" data-k="${s.key}">${s.choices.map(([a,b])=>`<option value="${a}" ${a===v?'selected':''}>${esc(b)}</option>`).join('')}</select>`;
  else if(s.kind==='list')c=`<div class="val"><input id="${id}" data-k="${s.key}" value="${esc([].concat(v).join(', '))}">${u}</div>`;
  else c=`<div class="val"><input type="number" id="${id}" data-k="${s.key}" min="${s.lo}" max="${s.hi}" step="${s.step}" value="${v}">${u}</div>`;
  const tip=[s.help,s.kind==='number'?`From ${s.lo} to ${s.hi} ${s.unit}.`:'',`Default: ${s.kind==='choice'?s.choices.find(c=>c[0]===s.default)[1]:s.kind==='bool'?(s.default?'on':'off'):[].concat(s.default).join(', ')}.`].filter(Boolean).join('\n');
  return `<div class="opt ${s.kind==='choice'?'wide':''}" data-s="${s.key}"><label for="${id}" title="${esc(tip)}">${esc(s.label)}</label><button class="ib un" data-un="${s.key}" title="${UNDO}" aria-label="Undo ${esc(s.label)}">${IC.undo}</button><div>${c}</div><div class="msg"></div></div>`}
const cap=t=>t[0].toUpperCase()+t.slice(1);
const usable=(s,v)=>!s.needs||(s.needs[1]==='>0'?v[s.needs[0]]>0:v[s.needs[0]]===s.needs[1]);
const typed=(s,t)=>s.kind==='bool'?t.checked:s.kind==='choice'?t.value:s.kind==='list'?t.value.split(/[,;\s]+/).filter(Boolean).map(Number):t.value===''?null:+t.value;
function mark(s,v,ref,err,warn){const el=$(`[data-s="${s.key}"]`);if(!el)return;const h=$('.msg',el),on=usable(s,v);
  el.classList.toggle('off',!on);el.classList.toggle('wrong',!!err);el.classList.toggle('mod',!same(v[s.key],ref[s.key]));
  $('[data-k]',el).disabled=!on&&!err;h.className='msg '+(err?'err':'warn');h.textContent=err?cap(err):warn?cap(warn):''}
