"use strict";
const $ = id => document.getElementById(id);
const die = $("die");
let plan, saved, edge = "All", selected, historyStack = [], busy = false;
let box, drag, lastInstance;
const bands = [];
const groupedFillers = new Map();
let sliceCount = 0;
const fmt = n => +n.toFixed(6);
const center = ([x,y,x1,y1]) => [(x+x1)/2,(y+y1)/2];
// Plan instance names are strings. Automatic slices only have preview numbers.
const cellById = id => typeof id==="number" ? estimatedSlice(id) :
  groupedFillers.get(id) || plan.cells.find(c => c.instance===id) || plan.macros.find(c => c.id===id);
const current = () => cellById(selected);
const role = c => c.kind === "filler" ? "filler" : c.kind !== "pad" ? "physical" :
  ["power","ground","unused"].includes(c.direction) ? c.direction : "signal";
const edits = ({assignments,fillers,pads,master_edits}) => ({assignments,fillers,pads,master_edits});
const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
function showStatus(text, error=false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
}
function svg(tag, attrs, parent=die) {
  const node = document.createElementNS(die.namespaceURI, tag);
  for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,v);
  parent.append(node);
  return node;
}
function rect([x,y,x1,y1],attrs) {
  return svg("rect",{x,y:plan.height-y1,width:x1-x,height:y1-y,...attrs});
}
// Keep the sheet and the die on the same slice numbers and offsets.
function* gapRuns(view) {
  let first=1;
  for (const gap of view.preview_gaps || view.gaps || []) {
    let start=gap.start;
    for (const run of gap.runs) {
      yield {gap,run,start,first};
      start+=run.width*run.count;
      first+=run.count;
    }
  }
}
const sliceName = (view,number) => (view.preview_gaps ? "Preview filler #" : "Estimated filler #")+number;
function estimatedSlice(number) {
  const band=bands.find(b=>number>=b.first && number<b.first+b.run.count);
  if (!band) return;
  const {gap,run,first,vertical}=band;
  const start=band.start+(number-first)*run.width;
  const x=vertical ? band.x : start, y=vertical ? start : band.y;
  return {name:sliceName(plan,number), kind:"filler", master:run.master,
    side:gap.side, orient:gap.orient, filler_site:"automatic", gap,
    box:[x,y,x+(vertical ? run.depth : run.width),y+(vertical ? run.width : run.depth)]};
}
function sliceAt(target,[x,y]) {
  const band=bands[target.dataset.band];
  if (!band) return;
  const distance=(band.vertical ? plan.height-y : x)-band.start;
  const index=Math.max(0,Math.min(band.run.count-1,Math.floor(distance/band.run.width)));
  return band.cells ? band.cells[index].instance : band.first+index;
}
// Give each run one SVG hit surface. The individual slices remain in the
// plan and the pointer coordinate resolves the exact instance or estimate.
function drawBand(layer,band) {
  const {x,y,vertical,run,cells}=band;
  const length=run.width*run.count;
  const line=vertical ? `M${x+run.depth/2} ${plan.height-y} v${-length}` :
    `M${x} ${plan.height-y-run.depth/2} h${length}`;
  svg("path",{class:cells ? "gap placed filler" : "gap",d:line,
    "stroke-width":run.depth,"data-pitch":run.width},layer);
  const hit=svg("rect",{class:"gapHit",x,y:plan.height-y-(vertical ? length : run.depth),
    width:vertical ? run.depth : length,height:vertical ? length : run.depth,"data-band":bands.length},layer);
  svg("title",{},hit).textContent=plan.filler_catalog[run.master]+" · Right-click to edit";
  bands.push(band);
}

function drawFillerRuns(cells) {
  groupedFillers.clear();
  const sorted=cells.filter(c=>c.kind==="filler").sort((a,b)=>
    a.side.localeCompare(b.side) || along(a)-along(b));
  for (let i=0;i<sorted.length;) {
    const first=sorted[i++], vertical="EW".includes(first.side);
    const [x,y,x1,y1]=first.box, cross=vertical ? 0 : 1;
    const width=span(first), depth=vertical ? x1-x : y1-y;
    const group=[first];
    while (i<sorted.length) {
      const c=sorted[i];
      if (c.side!==first.side || c.master!==first.master ||
          c.box[cross]!==first.box[cross] || c.box[cross+2]!==first.box[cross+2] ||
          fmt(along(c)-along(group.at(-1)))!==width) break;
      group.push(c);
      i++;
    }
    // Isolated cells keep their diamond for picking at subpixel widths.
    if (group.length===1) continue;
    for (const c of group) groupedFillers.set(c.instance,c);
    drawBand(die,{x,y,vertical,start:along(first),cells:group,
      run:{width,depth,count:group.length,master:first.master}});
  }
}

function drawGaps() {
  const layer=svg("g",{id:"gapLayer"});
  bands.length=0;
  sliceCount=0;
  const leftover=(plan.preview_gaps || plan.gaps || []).reduce((total,gap)=>total+gap.remaining,0);
  // One band per run of identical estimated slices, even on a 25 mm edge.
  for (const band of gapRuns(plan)) {
    const {gap,run,start}=band;
    const vertical="EW".includes(gap.side);
    const x=vertical ? (gap.side==="E" ? plan.width-run.depth : 0) : start;
    const y=vertical ? start : (gap.side==="N" ? plan.height-run.depth : 0);
    drawBand(layer,{...band,vertical,x,y});
    sliceCount+=run.count;
  }
  $("gapToggle").hidden=!plan.gaps?.length;
  $("gapCount").textContent=(plan.preview_gaps ? "Preview only · " : "Auto fill estimate · ")+sliceCount.toLocaleString();
  $("gapToggle").title=plan.preview_gaps ? "Automatic filling is off. Right-click a preview slice to place or split it." : sliceCount+" estimated slices · "+fmt(leftover)+" µm total remainder. Innovus determines final placement.";
  layer.style.display=$("gaps").checked ? "" : "none";
  $("gaps").onchange=()=>{
    layer.style.display=$("gaps").checked ? "" : "none";
    if ($("search").value.trim()) list();
    $("hoverSlice")?.remove();
    if (!$("gaps").checked && typeof selected==="number") {
      select(plan.cells.find(c=>c.instance===lastInstance)?.instance || plan.cells[0].instance);
    }
  };
}
function drawPowerRing() {
  const ring=plan.power_ring;
  $("ringPanel").hidden=!ring;
  if (!ring) return;
  const {tracks,edges,width,offset,spacing}=ring;
  const layer=svg("g",{id:"powerRing"});
  const toggle=$("showRing");
  toggle.onchange=()=>{layer.style.display=toggle.checked ? "" : "none";};
  toggle.onchange();
  $("ringLayer").textContent=ring.layer;
  $("ringDimensions").textContent=`${width} µm wide · ${spacing} µm gap · ${offset} µm offset`;
  $("ringNets").replaceChildren();
  const outline=([x,y,x1,y1])=>`M${x} ${plan.height-y1}H${x1}V${plan.height-y}H${x}Z`;
  for (const track of tracks) {
    svg("path",{class:track.role,d:outline(track.outer)+outline(track.inner)},layer);
    const label=document.createElement("span");
    label.className=track.role;
    label.textContent=track.net;
    $("ringNets").append(label);
  }
  const overlap=Object.values(edges).some(e=>e.clearance<0);
  $("ringWarning").textContent=!tracks.length ? "A closed ring does not fit inside the IO cells." :
    overlap ? "Negative clearance indicates overlap with the core." : "";
  const rows=$("ringEdges");
  rows.replaceChildren();
  for (const [side,{margin,depth,clearance}] of Object.entries(edges)) {
    const row=rows.insertRow();
    const button=document.createElement("button");
    button.textContent=side;
    button.title="Zoom to "+side+" edge";
    row.insertCell().append(button);
    for (const value of [margin,depth,clearance]) row.insertCell().textContent=value;
    if (clearance<0) row.className="error";

    // Focus halfway between the core and the inner edge of the ring.
    const distance=margin-clearance/2;
    const x=side==="W" ? distance : side==="E" ? plan.width-distance : plan.width/2;
    const y=side==="N" ? distance : side==="S" ? plan.height-distance : plan.height/2;
    button.onclick=()=>{
      toggle.checked=true;
      toggle.onchange();
      const span=2.6*(Math.abs(clearance)/2+offset+tracks.length*(width+spacing));
      view(x-span/2,y-span/2,span,span);
    };
  }
}
function draw() {
  resultButtons.clear();
  buttonCache.clear();
  sheetMatches=null;
  die.replaceChildren();
  const {width:w,height:h,core,cells} = plan;
  rect([0,0,w,h], {class:"outline","stroke-width":w/1200});
  rect(core,{class:"core"});
  drawPowerRing();
  const caption = (t,y,size) => {
    const text = svg("text",{x:w/2,y,"text-anchor":"middle","font-size":size});
    text.textContent = t;
  };
  const layer=svg("g",{id:"macroLayer"});
  $("macroToggle").hidden=!plan.macros.length;
  $("macroCount").textContent="Macros · "+plan.macros.length;
  $("macroToggle").title=[...new Set(plan.macros.map(m=>m.source))].join(", ");
  plan.macros.forEach((m,i)=>{
    Object.assign(m,{kind:"macro",id:"macro:"+i,name:m.instance.split("/").at(-1),side:""});
    const [x,y,x1,y1]=m.box;
    const group=svg("g",{},layer);
    const r=svg("rect",{class:"pad macro","data-id":m.id,x,y:h-y1,width:x1-x,height:y1-y},group);
    svg("title",{},r).textContent=m.instance+" · "+m.master+" · "+m.source;
    const label=m.master || m.instance.split("/").at(-1);
    svg("text",{x:(x+x1)/2,y:h-(y+y1)/2,"dominant-baseline":"middle",
      "font-size":Math.min((y1-y)*.32,(x1-x)*1.45/label.length)},group).textContent=label;
  });
  $("macros").onchange=()=>{
    layer.style.display=$("macros").checked ? "" : "none";
    if ($("search").value.trim()) list();
    if (!$("macros").checked && current()?.kind==="macro") select(plan.cells[0].instance);
  };
  layer.style.display=$("macros").checked ? "" : "none";
  if (!plan.macros.length) {
    caption("CORE",h/2-w/45,w/20);
    caption(fmt(core[2]-core[0])+" × "+fmt(core[3]-core[1])+" µm",h/2+w/24,w/28);
  }
  caption("N", -Math.max(w,h)*.036, w/24);
  drawGaps();
  drawFillerRuns(cells);
  $("fillerCount").textContent="Explicit fillers · "+cells.filter(c=>c.kind==="filler").length;
  for (const c of cells) {
    if (groupedFillers.has(c.instance)) continue;
    const r = rect(c.box,{class:"pad "+role(c),"data-id":c.instance});
    const label = c.kind==="filler" ? [c.filler_site || "Fixed",plan.filler_catalog[c.master],c.name].join(" · ")
      : [c.slot,c.name,c.master].join("  ");
    svg("title",{},r).textContent = label;
    if (c.kind==="filler") {
      // Keep explicit slices selectable even when their width is subpixel.
      const [x,y]=center(c.box), d=Math.max(w,h)*.026;
      const [cx,cy]={N:[x,-d],S:[x,h+d],E:[w+d,h-y],W:[-d,h-y]}[c.side];
      const mark=svg("path",{d:"M0 -5 L5 0 L0 5 L-5 0 Z",class:"marker filler",
        "data-id":c.instance,"data-x":cx,"data-y":cy});
      svg("title",{},mark).textContent=label;
    }
    if (c.kind==="pad") {
      if (c.bond) rect(c.bond,{class:"bond"});
      // Edge markers keep narrow pads selectable in the full-die view.
      const [x,y]=center(c.bond || c.box);
      const d=Math.max(w,h)*.012;
      const [cx,cy]={N:[x,-d], S:[x,h+d], E:[w+d,h-y], W:[-d,h-y]}[c.side];
      const marker=svg("circle",{cx,cy,r:0,class:"marker "+role(c),"data-id":c.instance});
      svg("title",{},marker).textContent=c.slot+" · "+c.name;
    }
  }
  svg("path",{id:"searchSlices"});
}

// A substring glob is an ordered sequence of fragments. Only * and ? are
// special. In particular, brackets in bus names and dots in paths are literal.
function searchMatcher(query) {
  const parts=query.trim().toLowerCase().split("*").filter(Boolean).map(part=>
    new RegExp(part.replace(/[.+^${}()|[\]\\]/g,"\\$&").replaceAll("?","."),"gu"));
  return value=>{
    if (value==null) return false;
    const text=String(value).toLowerCase();
    let from=0;
    for (const part of parts) {
      part.lastIndex=from;
      if (!part.test(text)) return false;
      from=part.lastIndex;
    }
    return true;
  };
}

// A partial match inside a band can start or end at any slice. Coalesce
// adjacent hits into a single outline without changing the clickable geometry.
function matchedSlices(ids) {
  const paths=[];
  for (const {cells,first,run,vertical,x,y} of bands) {
    let start;
    for (let i=0;i<=run.count;i++) {
      if (i<run.count && ids.has(cells ? cells[i].instance : first+i)) {
        if (start===undefined) start=i;
      } else if (start!==undefined) {
        const length=(i-start)*run.width;
        const left=x+(vertical ? 0 : start*run.width);
        const top=plan.height-y-(vertical ? i*run.width : run.depth);
        const width=vertical ? run.depth : length;
        paths.push(`M${left} ${top}h${width}v${vertical ? length : run.depth}h${-width}Z`);
        start=undefined;
      }
    }
  }
  return paths.join("");
}

function highlightSearch(ids) {
  die.classList.toggle("searching",!!ids);
  for (const el of die.querySelectorAll("[data-id]")) {
    el.classList.toggle("searchMatch",!!ids?.has(el.dataset.id));
  }
  $("searchSlices").setAttribute("d",ids?.size ? matchedSlices(ids) : "");
}

function* searchableCells(searching) {
  yield* plan.cells;
  if (!searching) return;
  if ($("macros").checked && edge==="All") yield* plan.macros;
  if (!$("gaps").checked) return;
  for (const {gap,run,first} of gapRuns(plan)) {
    for (let i=0;i<run.count;i++) {
      const id=first+i;
      yield {id,kind:"filler",side:gap.side,name:sliceName(plan,id),master:run.master};
    }
  }
}

function resultButton(c,id) {
  const b=document.createElement("button");
  b.dataset.id=id;
  b.className=role(c);
  b.title=[c.name,c.instance,c.master].filter(Boolean).join(" · ");
  const slot=document.createElement("b"), name=document.createElement("span");
  slot.textContent=c.slot || c.side;
  name.textContent=c.name;
  if (c.kind==="filler") {
    slot.textContent=c.filler_site?.split(":")[0] || c.side;
    name.textContent=plan.filler_catalog[c.master] || c.master;
    name.dataset.instance=c.instance || c.name;
    b.oncontextmenu=e=>openSliceMenu(e,id);
  } else if (c.kind==="macro") {
    slot.textContent="Macro";
    name.textContent=c.master || c.name;
    name.dataset.instance=c.instance;
  }
  b.append(document.createElement("i"),slot,name);
  b.onclick=e=>pick(id,e);
  return b;
}

const buttonCache=new Map();
let resultButtons=new Map(), sheetMatches;
function showSheetMatches(query,side,ids) {
  sheetMatches=new Set(ids);
  $("search").value=query;
  edge=side || "All";
  for (const b of $("edges").children) b.classList.toggle("active",b.textContent===edge);
  if (ids.some(id=>typeof id==="number") && !$("gaps").checked) {
    $("gaps").checked=true;
    $("gaps").onchange();
  } else list();
  fit();
}
function list() {
  const query=$("search").value.trim(), match=searchMatcher(query);
  const results=new Map();
  for (const c of searchableCells(!!query)) {
    if (edge!=="All" && !c.side.includes(edge)) continue;
    const id=c.id ?? c.instance;
    if (sheetMatches) {
      if (!sheetMatches.has(id)) continue;
    } else if (query && ![c.name,c.instance,c.slot,c.master,c.direction,c.rail,
                           c.filler_site,plan.filler_catalog[c.master]].some(match)) continue;
    if (!buttonCache.has(id)) buttonCache.set(id,resultButton(c,id));
    results.set(id,buttonCache.get(id));
  }
  $("count").textContent=query ? (sheetMatches ? "Sheet · " : "")+results.size+(results.size===1 ? " match" : " matches") :
    results.size+" / "+plan.cells.length;
  const panel=$("list");
  panel.classList.toggle("searching",!!query);
  // Reuse the list when successive keystrokes match the same large run.
  if (!resultButtons.size || results.size!==resultButtons.size || [...results.keys()].some(id=>!resultButtons.has(id))) {
    const fragment=document.createDocumentFragment();
    // Limit layout to visible blocks when a broad search hits thousands of
    // slices. Keep all rows in the DOM for keyboard navigation and selection.
    let block;
    for (const button of results.values()) {
      if (!block || block.childElementCount===50) {
        block=document.createElement("div");
        fragment.append(block);
      }
      block.append(button);
    }
    panel.replaceChildren(fragment);
    panel.scrollTop=0;
  }
  resultButtons=results;
  highlightSearch(query ? results : null);
  highlight();
}
// A selection denotes one contiguous interval within a single placement
// sequence. Before-pad sequences run opposite to increasing die coordinates.
let sliceRange=[];
const along = c => c.box["EW".includes(c.side) ? 1 : 0];
const span = c => plan.filler_widths[c.master];
const sliceIds = () => sliceRange.length ? sliceRange : [selected];

function pick(id,e) {
  const a=current(), b=cellById(id);
  if (!(e.shiftKey || e.ctrlKey || e.metaKey) || a?.kind!=="filler" || b?.kind!=="filler")
    return select(id,true);
  const invalid=()=>showStatus("Select adjacent fillers on the same edge and in the same placement sequence.",true);
  if (a.side!==b.side || a.filler_site!==b.filler_site || (a.gap && a.gap!==b.gap)) return invalid();
  let ids;
  if (a.gap) {
    const start=Math.min(selected,id), end=Math.max(selected,id);
    ids=Array.from({length:end-start+1},(_,i)=>start+i);
  } else {
    const lo=Math.min(along(a),along(b)), hi=Math.max(along(a),along(b));
    ids=plan.cells.filter(c=>c.kind==="filler" && c.side===a.side && c.filler_site===a.filler_site &&
      along(c)>=lo && along(c)<=hi).sort((x,y)=>along(x)-along(y)).map(c=>c.instance);
  }
  const cells=ids.map(cellById);
  if (cells.some((c,i)=>i && fmt(along(c)-along(cells[i-1]))!==span(cells[i-1]))) return invalid();
  const fixed=plan.fixed_fillers.filter(f=>ids.includes(f.instance));
  if (new Set(fixed.map(f=>f.in_gap)).size>1) return invalid();
  select(selected,false,ids);
}

// Keep one entry per catalog master, including equal-width alternatives.
// A replacement must tile the same interval at the plan's display precision.
function fillerChoices(cells,length) {
  return Object.entries(plan.filler_catalog).map(([master,label])=>{
    const width=plan.filler_widths[master];
    const count=Math.round(length/width);
    const fits=Number.isSafeInteger(count) && count>0 && fmt(count*width)===length;
    const current=fits && count===cells.length && cells.every(c=>c.master===master);
    const reason=width>length ? "too wide" : "doesn't divide the selected width";
    return {master,label,count:fits ? count : 0,current,reason:fits ? "" : reason};
  }).sort((a,b)=>Number(!a.count)-Number(!b.count) || a.count-b.count);
}

function chooseFiller(choices,summary,preview) {
  $("sliceMenu").hidden=true;
  const dialog=$("changeFiller"), picker=$("fillerType");
  $("changeSummary").textContent=summary+(preview ? " · Applying places these fillers in the plan." : "");
  const current=choices.find(c=>c.current);
  picker.replaceChildren();
  if (!current) picker.add(new Option("Choose a filler type…",""));
  for (const {master,label,count,reason,current:isCurrent} of choices) {
    const suffix=isCurrent ? (preview ? " · preview" : " · current") : "";
    const option=new Option(count ? count+" × "+label+suffix : label+" · "+reason,master);
    option.title=master;
    option.disabled=!count;
    picker.add(option);
  }
  picker.value=current?.master ?? "";
  $("fillerFitHint").hidden=choices.every(c=>c.count);
  const selection=()=>choices.find(c=>c.master===picker.value && c.count);
  picker.oninput=picker.onchange=()=>{
    const choice=selection();
    $("fillerMaster").textContent=choice?.master ?? "";
    $("applyType").disabled=!choice || (choice.current && !preview);
  };
  picker.onchange();
  $("applyType").onclick=()=>{
    const {master,count}=selection();
    dialog.close();
    replaceSlices(master,count);
  };
  dialog.showModal();
}
$("cancelType").onclick=()=>$("changeFiller").close();

function renderSliceActions(container) {
  const cells=sliceIds().map(cellById), length=fmt(cells.reduce((sum,c)=>sum+span(c),0));
  const summary=cells.length+" selected · "+length+" µm";
  const choices=fillerChoices(cells,length), menu=container.id==="sliceMenu";
  container.replaceChildren();
  $("sliceSummary").textContent=summary;
  if (menu) {
    const heading=document.createElement("strong");
    heading.textContent=summary;
    container.append(heading);
  }
  function action(text,onclick) {
    const button=document.createElement("button");
    button.textContent=text;
    button.onclick=onclick;
    container.append(button);
  }
  const preview=!!(cells[0].gap && plan.preview_gaps);
  if (choices.length) action("Change filler type…",()=>chooseFiller(choices,summary,preview));
  if (cells.length===1 && cells[0].gap)
    action(preview ? "Place this filler" : "Fix placement",()=>replaceSlices(cells[0].master,1,true));
  if (!cells[0].gap && !cells[0].filler_site && !plan.preview_gaps) {
    const ids=new Set(sliceIds());
    const rows=plan.fixed_fillers.filter(r=>ids.has(r.instance));
    if (rows.length && rows.every(r=>r.in_gap && /^IO_FILLER_SPLIT_\d+$/.test(r.instance)))
      action("Use automatic fill",()=>update("preview",{...edits(plan),fillers:{
        ...plan.fillers,fixed:plan.fixed_fillers.filter(r=>!ids.has(r.instance))}}));
  }
  if (menu) action("Zoom to individual slices",()=>{container.hidden=true; $("focus").click();});
}

function openSliceMenu(e,id) {
  if (!id || cellById(id)?.kind!=="filler") return;
  e.preventDefault();
  if (!sliceIds().includes(id)) select(id,true);
  const menu=$("sliceMenu");
  renderSliceActions(menu);
  menu.hidden=false;
  menu.style.left=Math.max(4,Math.min(e.clientX,innerWidth-menu.offsetWidth-8))+"px";
  menu.style.top=Math.max(4,Math.min(e.clientY,innerHeight-menu.offsetHeight-8))+"px";
  menu.querySelector("button")?.focus({preventScroll:true});
}
die.oncontextmenu=e=>{
  if (ruler.active) {e.preventDefault(); ruler.toggle(); return;}
  if (box) openSliceMenu(e,e.target.dataset.id ?? sliceAt(e.target,point(e)));
};
document.addEventListener("pointerdown",e=>{
  if (!$("sliceMenu").contains(e.target)) $("sliceMenu").hidden=true;
});
document.addEventListener("keydown",e=>{
  if (document.querySelector("dialog[open]")) return;
  if ((e.key==="r" || e.key==="R") && !e.defaultPrevented && !e.repeat && !e.isComposing &&
      !e.ctrlKey && !e.metaKey && !e.altKey && !e.target.isContentEditable &&
      !e.target.closest?.("input, textarea, select")) {
    e.preventDefault();
    ruler.toggle();
  }
  if (e.key==="Escape") {
    if (ruler.active) return ruler.toggle();
    $("sliceMenu").hidden=true;
    if (sliceRange.length) select(selected);
  }
});
window.addEventListener("resize",()=>{$("sliceMenu").hidden=true;});

async function replaceSlices(master,count,fix=false) {
  $("sliceMenu").hidden=true;
  const ids=sliceIds(), cells=ids.map(cellById), first=cells[0];
  const {side,filler_site:key}=first;
  const width=plan.filler_widths[master], start=along(first);
  const fillers={...plan.fillers};
  if (key && key!=="automatic") {
    const chain=plan.cells.filter(c=>c.filler_site===key).sort((a,b)=>along(a)-along(b));
    if (key.endsWith(":before")) chain.reverse();
    const sequence=chain.map(c=>c.master);
    const index=chain.findIndex(c=>ids.includes(c.instance));
    sequence.splice(index,ids.length,...Array(count).fill(master));
    fillers[key]=sequence;
  } else if (!first.gap && cells.every(c=>span(c)===width)) {
    // A master swap keeps instance order, coordinates and placement flags.
    const selectedIds=new Set(ids);
    fillers.fixed=plan.fixed_fillers.map(row=>selectedIds.has(row.instance) ? {...row,master} : row);
  } else {
    // Editing an estimate creates explicit cells only in the clicked span.
    // Do not change the global automatic list or shift spread pad positions.
    const fixed=plan.fixed_fillers.filter(row=>!ids.includes(row.instance));
    const inGap=first.gap || plan.fixed_fillers.find(row=>row.instance===first.instance)?.in_gap;
    const used=new Set(plan.cells.map(c=>c.instance));
    let serial=1;
    for (let i=0;i<count;i++) {
      let instance=cells[i]?.instance;
      if (!instance) {
        while (used.has("IO_FILLER_SPLIT_"+serial)) serial++;
        instance="IO_FILLER_SPLIT_"+serial++;
      }
      const row={instance,master,side,offset_um:String(fmt(start+i*width))};
      if (inGap) row.in_gap=fix || inGap==="fixed" ? "fixed" : "yes";
      fixed.push(row);
    }
    fillers.fixed=fixed;
  }
  if (!await update("preview",{...edits(plan),fillers})) return;
  const result=plan.cells.find(c=>c.kind==="filler" && c.side===side && along(c)===start);
  if (!result) {
    // Reverting a local override can hand the entire span back to Innovus.
    for (const {gap,run,start:lo,first} of gapRuns(plan)) {
      if (gap.side!==side || start<lo || start>=lo+run.count*run.width) continue;
      select(first+Math.floor(fmt(start-lo)/run.width),true);
      break;
    }
    return;
  }
  select(result.instance,true);
  const [x,y]=center(result.box), vertical="EW".includes(side), mid=start+count*width/2;
  const size=Math.max(35,count*width*2.2);
  view((vertical ? x : mid)-size/2,plan.height-(vertical ? mid : y)-size/2,size,size);
  showStatus("Placed "+count+" × "+plan.filler_catalog[master]+
    (same(saved,edits(plan)) ? "." : ". Save and build to export."));
}

function highlight() {
  const ids=new Set([selected,...sliceRange]);
  die.querySelectorAll("[data-id]").forEach(el => el.classList.toggle("selected", ids.has(el.dataset.id)));
  for (const [id,button] of resultButtons) button.classList.toggle("selected",ids.has(id));
  $("selectedSlice")?.remove();
  $("hoverSlice")?.remove();
  if (typeof selected==="number" || sliceIds().some(id=>groupedFillers.has(id))) {
    const a=cellById(sliceRange[0] ?? selected).box, b=cellById(sliceRange.at(-1) ?? selected).box;
    rect([a[0],a[1],b[2],b[3]],{id:"selectedSlice"});
  }
}
function select(id, scroll=false, range=[]) {
  sliceRange=range;
  $("sliceMenu").hidden=true;
  selected = id;
  if (typeof id==="string") lastInstance=id;
  const c = current();
  highlight();
  if (scroll) $("list").querySelector(".selected")?.scrollIntoView({block:"nearest"});
  $("selected").textContent = c.name;
  const info = c.kind==="macro" ? {Source:c.source,Role:"Macro · read only"} : c.kind==="filler" ? {Source:c.gap ? (plan.preview_gaps ? "Preview only" : "Automatic estimate") : "Explicit IO plan",
    Edge:c.side, Slice:plan.filler_catalog[c.master] || c.master} :
    {Slot:c.slot || c.side, Role:c.direction || c.kind};
  info.Master=c.master;
  if (c.rail) {
    info.Rail=c.rail;
    for (const [key,prop] of Object.entries(plan.supply_fields || {}))
      if (c[key]) info[prop.label]=c[key];
    if (!c.bond) info.Geometry="Footprint only";
  }
  if (c.instance) info.Instance=c.instance;
  if (c.orient) info.Rotation=c.orient;
  if (c.kind==="filler" || c.kind==="macro") {
    const [x,y,x1,y1]=c.box;
    info.Size=fmt(x1-x)+" × "+fmt(y1-y)+" µm";
    info.Origin=fmt(x)+", "+fmt(y)+" µm";
    info.Center=center(c.box).map(fmt).join(", ")+" µm";
  }
  if (c.gap) {
    info.Gap=fmt(c.gap.start)+" – "+fmt(c.gap.end)+" µm";
    info.Unfilled=fmt(plan.preview_gaps ? c.gap.end-c.gap.start : c.gap.remaining)+" µm";
  }
  if (c.filler_site) info.Location = plan.preview_gaps && c.gap ? "Open gap" : plan.filler_sites[c.filler_site].label;
  $("sliceNav").hidden=!c.gap;
  $("prevSlice").disabled=id===1;
  $("nextSlice").disabled=id===sliceCount;
  $("swapPanel").hidden = c.kind!=="pad";
  $("sliceTools").hidden=c.kind!=="filler";
  if (c.kind==="filler") renderSliceActions($("sliceActions"));
  if (c.bond) {
    info.Metal = plan.layer+" / "+c.pin;
    info.Center = center(c.bond).map(fmt).join(", ")+" µm";
  }
  $("details").replaceChildren();
  for (const [key,value] of Object.entries(info)) {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = key; dd.textContent = value;
    $("details").append(dt, dd);
  }
  $("target").replaceChildren(new Option("Choose a slot…",""));
  if (c.movable) {
    for (const other of plan.cells.filter(o => o.movable && o.master===c.master && o.instance!==id))
      $("target").add(new Option(other.slot+" · "+other.name,other.slot));
  }
  $("target").disabled = !c.movable;
  $("hint").textContent = c.movable ? "Move this signal by exchanging it with a compatible pad." :
    c.editable ? "Edit this supply and its IO cell in Pin sheet." : "This position is fixed by the IO plan.";
  $("focus").disabled = false;
  controls();
}
function controls() {
  $("build").disabled = busy || !plan;
  $("ruler").disabled = !plan;
  $("sheet").disabled = busy || !plan?.pad_catalog || !$("sheet").onclick;
  $("fillers").disabled = busy || !plan || !Object.keys(plan.filler_sites).length;
  $("undo").disabled = busy || !historyStack.length;
  $("revert").disabled = busy || !plan || (plan.master_edits==null && !Object.values(edits(plan)).some(v=>v && Object.keys(v).length));
  $("swap").disabled = busy || !$("target").value;
}
function showSupplyReview(el,warnings=[]) {
  el.hidden=!warnings.length;
  const summary=document.createElement("summary"), list=document.createElement("ul");
  summary.textContent="Supply & ESD review · "+warnings.length;
  for (const warning of warnings) {
    const item=document.createElement("li");
    item.textContent=warning;
    list.append(item);
  }
  el.replaceChildren(summary,list);
}
function exportsList() {
  $("files").replaceChildren();
  for (const name of plan.files) {
    const el = document.createElement(plan.built && same(edits(plan),saved) ? "a" : "span");
    el.textContent = name;
    if (el.tagName==="A") { el.href="/exports/"+encodeURIComponent(name); el.download=name; }
    $("files").append(el);
  }
}
// Recovery is local to this browser. Only /api/build publishes Hammer files.
// Keep the applied plan and an unfinished editor separate so Cancel and Undo
// have the same effect after a reload as they did before it.
const autosave=(()=>{
  let key, base, previous, applied, editor, pending, timer, failed=false;
  function report(message,error=false) {
    for (const el of document.querySelectorAll(".autosave")) {
      el.textContent=message;
      el.classList.toggle("error",error);
    }
  }
  function baseline(view) {
    return {
      edits:edits(view),
      pads:view.cells.filter(c=>c.kind==="pad").map(c=>[c.slot,c.name,c.master,c.instance]),
      fillers:view.filler_codes
    };
  }
  // Saving YAML can reorder mapping keys without changing the plan.
  function canonical(value) {
    return JSON.stringify(value,(_,v)=>v && typeof v==="object" && !Array.isArray(v) ?
      Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])) : v);
  }
  function read(view) {
    key="hammer.io.draft.v1."+JSON.stringify([view.output,view.project,view.source,
      view.technology,view.package,view.width,view.height]);
    base=baseline(view);
    try {
      previous=localStorage.getItem(key);
      if (!previous) return;
      const record=JSON.parse(previous);
      if (canonical(record.base)!==canonical(base)) {
        report("Saved plan changed · Local draft skipped",true);
        return;
      }
      return record;
    } catch {
      report("Could not read local draft",true);
    }
  }
  function write(panel) {
    const dirty=!!(applied || panel);
    try {
      if (localStorage.getItem(key)!==previous) {
        failed=dirty;
        report("Autosave paused · Draft changed in another tab",true);
        return;
      }
      const next=dirty ? JSON.stringify({base,applied,panel}) : null;
      if (next) localStorage.setItem(key,next);
      else localStorage.removeItem(key);
      previous=next;
      failed=false;
      report(next ? "Autosaved locally · "+new Date().toLocaleTimeString() : "");
    } catch {
      failed=dirty;
      report("Autosave failed · Check browser storage",true);
    }
  }
  function flush() {
    clearTimeout(timer);
    timer=null;
    if (!editor) return;
    const {dialog,snapshot,initial,context}=editor;
    const data=dialog.open ? snapshot() : null;
    const changed=data && JSON.stringify(data)!==initial;
    if (changed || editor.stored) {
      write(changed ? {id:dialog.id,data,context:context?.()} : null);
      editor.stored=!!changed;
    }
    if (!dialog.open) editor=null;
  }
  function schedule() {
    if (!editor) return;
    clearTimeout(timer);
    timer=setTimeout(flush,350);
  }
  function watch(dialog,snapshot,restore,context) {
    editor={dialog,snapshot,initial:JSON.stringify(snapshot()),context};
    if (pending?.id===dialog.id) {
      const panel=pending;
      pending=null;
      editor.stored=true;
      restore(panel.data,panel.context);
    }
  }
  function commit(action) {
    clearTimeout(timer);
    timer=editor=null;
    if (action==="build") base=baseline(plan);
    applied=same(saved,edits(plan)) ? null : edits(plan);
    write(null);
  }
  function resume(record) {
    applied=record.applied;
    pending=record.panel;
    if (pending?.id==="pinSheet") $("sheet").click();
    else if (pending?.id==="fillerDialog") $("fillers").click();
    report("Restored local draft");
  }
  for (const dialog of [$("pinSheet"),$("fillerDialog")]) {
    dialog.addEventListener("input",schedule);
    dialog.addEventListener("change",schedule);
    dialog.addEventListener("close",()=>{
      if (editor?.dialog===dialog && !dialog.open) flush();
    });
  }
  function finish() {
    if (timer || (editor && !editor.dialog.open)) flush();
  }
  document.addEventListener("visibilitychange",()=>{if (document.hidden) finish();});
  window.addEventListener("pagehide",finish);
  window.addEventListener("beforeunload",e=>{
    finish();
    if (failed || (busy && plan)) {e.preventDefault(); e.returnValue=true;}
  });
  return {read,resume,commit,watch,schedule,report};
})();

async function requestPlan(action,state) {
  const options=state ? {method:"POST",headers:{"Content-Type":"application/json"},
    body:JSON.stringify(state)} : {};
  const res=await fetch("/api/"+action,options);
  const data=await res.json();
  if (!res.ok) throw Error(data.error || res.statusText);
  return data;
}
async function update(action, state, undo=false) {
  if (busy) return;
  busy=true; controls();
  let recovery;
  try {
    let data=await requestPlan(action,state);
    if (!plan) {
      saved=edits(data);
      recovery=autosave.read(data);
      if (recovery?.applied) {
        try {
          data=await requestPlan("preview",recovery.applied);
          historyStack.push(saved);
        } catch (err) {
          recovery=null;
          autosave.report("Local draft could not be restored · "+err.message,true);
        }
      }
      selected = data.cells.find(c=>c.movable && role(c)==="signal")?.instance || data.cells[0].instance;
      $("project").textContent = data.project;
      $("size").textContent = data.width+" × "+data.height+" µm";
    }
    $("source").textContent = data.source+" · "+data.signals+(data.signals===1 ? " signal" : " signals");
    if (undo) historyStack.pop();
    else if (action==="preview") historyStack.push(edits(plan));
    if (action==="build") saved = edits(data);
    const previousSlot = plan && current()?.slot;
    sliceRange=[];
    plan = data;
    if (action!=="plan") autosave.commit(action);
    showSupplyReview($("supplyReview"),plan.supply_warnings);
    draw();
    if (!current()) selected = plan.cells.find(c=>c.slot===previousSlot)?.instance || plan.cells[0].instance;
    list(); select(selected,true); exportsList();
    if (!box) fit(); else updateMarkers();
    if (data.design_warning) showStatus((action==="build" ? "Saved draft. " : "")+
      data.design_warning + ". Resolve before P&R.",true);
    else showStatus(action==="build" ? "Saved to "+data.output :
      !same(saved,edits(plan)) ? "Save and build to export the new plan" :
      $("inputMode").disabled ? "Drag to pan · Wheel to zoom · Restart Hammer IO Planner and reload for trackpad support" :
      "Pan with two fingers or drag · Pinch or use the wheel to zoom");
    return true;
  } catch (err) {
    if ($("pinSheet").open) $("sheetError").textContent=err.message;
    else if ($("fillerDialog").open) $("fillerError").textContent=err.message;
    else showStatus(err.message,true);
    return false;
  }
  finally {
    busy=false;
    controls();
    if (recovery && plan) autosave.resume(recovery);
  }
}
$("target").onchange = controls;
$("swap").onclick = () => {
  const a=current(), b=plan.cells.find(c=>c.slot===$("target").value);
  update("preview",{...edits(plan), assignments:{...plan.assignments,[a.slot]:b.name,[b.slot]:a.name}});
};
$("undo").onclick = () => update("preview",historyStack.at(-1),true);
$("build").onclick = () => update("build",edits(plan));
$("revert").onclick = () => update("preview",{assignments:{},fillers:{},pads:{}});
// Both dialogs edit their own copy until the full draft passes placement checks.
function fixedEditor(panel, changes, view=plan) {
  const rows=(view.fixed_fillers || []).map(row=>({...row}));
  const catalog=Object.keys(plan.filler_catalog);
  panel.hidden=!catalog.length;
  const selectedRow=rows.findIndex(row=>row.instance===selected);
  panel.open=selectedRow>=0 || (rows.length>0 && rows.length<=3);
  const summary=document.createElement("summary"), hint=document.createElement("p");
  summary.textContent="Fixed fillers ("+rows.length+")";
  hint.textContent="Set the instance, master, edge and offset in µm from the left or bottom.";
  const list=document.createElement("div"), add=document.createElement("button");
  add.textContent="+ Add fixed filler";
  // The draft contains every instance. Only build controls for this page.
  const pageSize=25, pages=document.createElement("div");
  const prev=document.createElement("button"), next=document.createElement("button"), label=document.createElement("span");
  let page=Math.max(0,Math.floor(selectedRow/pageSize));
  pages.className="fixedPages";
  prev.textContent="← Previous";
  next.textContent="Next →";
  prev.onclick=()=>{page--; render();};
  next.onclick=()=>{page++; render();};
  pages.append(prev,label,next);
  panel.replaceChildren(summary,hint,pages,list,add);
  function render() {
    summary.textContent="Fixed fillers ("+rows.length+")";
    const count=Math.max(1,Math.ceil(rows.length/pageSize));
    page=Math.min(page,count-1);
    pages.hidden=count===1;
    prev.disabled=page===0;
    next.disabled=page===count-1;
    label.textContent="Page "+(page+1)+" of "+count;
    const start=page*pageSize;
    list.replaceChildren();
    list.scrollTop=0;
    rows.slice(start,start+pageSize).forEach((row,index)=>{
      const i=start+index;
      const line=document.createElement("div");
      line.className="fixedRow";
      if (row.instance===selected) line.classList.add("current");
      function field(key,label,choices) {
        const el=document.createElement(choices ? "select" : "input");
        if (choices) for (const value of choices) el.add(new Option(plan.filler_catalog[value] || value,value));
        if (key==="offset_um") {el.type="number"; el.min="0"; el.step="1";}
        el.value=row[key];
        el.title=label;
        el.setAttribute("aria-label",label+" "+(i+1));
        el.oninput=()=>{row[key]=el.value;};
        line.append(el);
      }
      field("instance","Filler instance");
      field("master","Filler master",catalog);
      field("side","Edge",["N","E","S","W"]);
      field("offset_um","Offset in µm");
      const remove=document.createElement("button");
      remove.textContent="×";
      remove.setAttribute("aria-label","Remove fixed filler "+(i+1));
      remove.onclick=()=>{rows.splice(i,1);render();autosave.schedule();};
      line.append(remove);
      list.append(line);
    });
  }
  changes.fixed=rows;
  add.onclick=()=>{
    let i=1;
    while (rows.some(r=>r.instance==="IO_FILLER_FIXED_"+i)) i++;
    page=Math.floor(rows.length/pageSize);
    rows.push({instance:"IO_FILLER_FIXED_"+i,side:current()?.side[0] || "N",offset_um:"",master:catalog[0]});
    render();
    list.lastChild.querySelector("input").select();
    autosave.schedule();
  };
  render();
  if (selectedRow>=0) requestAnimationFrame(()=>list.querySelector(".current")?.scrollIntoView({block:"nearest"}));
}

// Only Apply commits the draft to the preview and its undo history.
let draft, dragging, lastPriority;
const siteKey = () => $("site").value;
const site = () => plan.filler_sites[siteKey()];
const sequence = () => draft[siteKey()] ?? site().default;
function setSequence(items) {
  draft[siteKey()] = items;
  autosave.schedule();
  renderSequence();
}
function moveSlice(from,to) {
  const items = [...sequence()];
  items.splice(to,0,items.splice(from,1)[0]);
  if (site().first && !site().first.includes(items[0])) {
    $("fillerError").textContent=site().hint;
    return;
  }
  setSequence(items);
}
function renderSequence() {
  const location=site(), items=sequence(), catalog=plan.filler_catalog;
  const automatic=siteKey()==="automatic";
  $("disableFillLabel").hidden=!automatic;
  $("disableFill").checked=!items.length;
  $("disableFill").onchange=()=>{
    if ($("disableFill").checked) {
      lastPriority=items;
      setSequence([]);
    } else {
      setSequence(lastPriority || (location.default.length ? location.default : location.ordinary));
    }
  };
  $("fillerError").textContent="";
  $("siteHint").textContent=location.hint || "Start at the pad and work outward. Drag a row or use the arrows to reorder.";
  $("sequenceTitle").textContent=location.single ? "Tap type" :
    location.unique ? "Master priority · first to last" : "Slices · nearest to farthest";
  $("sequence").replaceChildren();
  if (!items.length) $("sequence").textContent=automatic ?
    "Preview only. Free space stays empty in Innovus." : "No explicit slices at this location.";
  items.forEach((master,i)=>{
    const row=document.createElement("div"), choice=document.createElement("select");
    row.className="slice";
    const allowed = i===0 && location.first ? location.first : Object.keys(catalog);
    for (const m of allowed) {
      const option=new Option(catalog[m],m);
      option.disabled=location.unique && m!==master && items.includes(m);
      choice.add(option);
    }
    choice.setAttribute("aria-label","Slice "+(i+1));
    choice.value=master;
    choice.title=master;
    choice.disabled=allowed.length===1;
    choice.onchange=()=>{
      const next=[...items];
      next[i]=choice.value;
      setSequence(next);
    };
    row.append(choice);
    if (!location.single) {
      const button=(symbol,label,disabled,fn)=>{
        const b=document.createElement("button");
        b.textContent=symbol;
        b.title=label;
        b.setAttribute("aria-label",label+" "+(i+1));
        b.disabled=disabled;
        b.onclick=fn;
        row.append(b);
      };
      const canLead = m => !location.first || location.first.includes(m);
      button("↑","Move up",i===0 || (i===1 && !canLead(master)),()=>moveSlice(i,i-1));
      button("↓","Move down",i===items.length-1 || (i===0 && !canLead(items[1])),()=>moveSlice(i,i+1));
      button("×","Remove",i===0 && location.required && (items.length===1 || !canLead(items[1])),
        ()=>setSequence(items.filter((_,j)=>i!==j)));
      row.draggable=true;
      row.ondragstart=e=>{dragging=i;e.dataTransfer.setData("text/plain",master);};
      row.ondragover=e=>e.preventDefault();
      row.ondrop=e=>{e.preventDefault();if (dragging!=null) moveSlice(dragging,i);};
      row.ondragend=()=>{dragging=null;};
    }
    $("sequence").append(row);
  });
  const extra=Object.keys(catalog).find(m=>!location.unique || !items.includes(m));
  $("addSlice").hidden=!!location.single;
  $("addSlice").disabled=!extra;
  $("addSlice").onclick=()=>setSequence([...items,extra]);
}
$("fillers").onclick=()=>{
  const c=current();
  lastPriority=null;
  draft={...plan.fillers};
  fixedEditor($("fixed"),draft);
  const sites=Object.entries(plan.filler_sites);
  const nearby=sites.filter(([,s])=>s.slot && s.slot===c.slot);
  const initial=c.filler_site || (nearby.find(([,s])=>s.required || s.default.length) || nearby[0] || sites[0])[0];
  $("site").replaceChildren();
  const group=(title,entries)=>{
    if (!entries.length) return;
    const el=document.createElement("optgroup");
    el.label=title;
    for (const [key,s] of entries) el.append(new Option(s.label,key));
    $("site").append(el);
  };
  const existing=([key,s])=>s.default.length || draft[key]?.length;
  group("Configured locations",sites.filter(existing));
  group("Other pad locations",sites.filter(e=>!existing(e)));
  $("site").value=initial;
  renderSequence();
  const dialog=$("fillerDialog");
  dialog.showModal();
  autosave.watch(dialog,()=>draft,(recovered,key)=>{
    draft=recovered;
    fixedEditor($("fixed"),draft,{fixed_fillers:draft.fixed});
    if (plan.filler_sites[key]) $("site").value=key;
    renderSequence();
  },siteKey);
};
$("site").onchange=renderSequence;
$("restoreSite").onclick=()=>setSequence([...site().default]);
$("cancelFillers").onclick=()=>$("fillerDialog").close();
$("applyFillers").onclick=async ()=>{
  const key=siteKey(), slot=site().slot;
  $("applyFillers").disabled=true;
  if (await update("preview",{...edits(plan),fillers:draft})) {
    $("fillerDialog").close();
    const focus=plan.cells.find(c=>c.filler_site===key) || (slot && plan.cells.find(c=>c.slot===slot));
    if (focus) { select(focus.instance,true); $("focus").click(); }
  }
  $("applyFillers").disabled=false;
};

$("search").oninput = () => {
  sheetMatches=null;
  if (plan) list();
};
for (const side of ["All","N","E","S","W"]) {
  const btn=document.createElement("button");
  btn.textContent=side;
  btn.classList.toggle("active",side===edge);
  btn.onclick=()=>{
    sheetMatches=null;
    edge=side;
    for(const b of $("edges").children) b.classList.toggle("active",b===btn);
    if(plan) list();
  };
  $("edges").append(btn);
}
// Wheel and trackpad events can arrive faster than the display refreshes.
// Apply every delta to box, then commit just the last view of each frame.
let viewFrame, markerScale;
function view(x,y,w,h) {
  if (![x,y,w,h].every(Number.isFinite) || w<=0 || h<=0) return;
  // A pinch over the wide margins of a tall die can otherwise zoom into
  // empty space. Keep at least a quarter of each axis of the die or view.
  function bound(origin,span,size) {
    const overlap = Math.min(span,size)/4;
    return Math.max(overlap-span,Math.min(origin,size-overlap));
  }
  x=bound(x,w,plan.width);
  y=bound(y,h,plan.height);
  box=[x,y,w,h];
  if (!viewFrame) viewFrame=requestAnimationFrame(()=>{
    viewFrame=null;
    const scale=viewScale();
    die.setAttribute("viewBox",box.join(" "));
    if (markerScale!==scale) updateMarkers(scale);
  });
}
// Match SVG's default xMidYMid meet, including pending zoom events.
function viewScale(bounds=die.getBoundingClientRect()) {
  return Math.min(bounds.width/box[2],bounds.height/box[3]);
}
function updateMarkers(scale=viewScale()) {
  if (!scale) return;
  markerScale=scale;
  ruler.render(scale);
  for (const marker of die.querySelectorAll("circle.marker")) {
    marker.setAttribute("r",Math.min(3/scale,Math.max(plan.width,plan.height)*.004));
  }
  for (const marker of die.querySelectorAll("path.marker")) {
    marker.setAttribute("transform",`translate(${marker.dataset.x} ${marker.dataset.y}) scale(${1/scale})`);
  }
  // Only show separators when the slices span several pixels.
  for (const band of die.querySelectorAll(".gap")) {
    const pitch=Number(band.dataset.pitch);
    const dash=pitch*scale>=2.5 ? `${pitch-1/scale} ${1/scale}` : "none";
    if (band.getAttribute("stroke-dasharray")!==dash) band.setAttribute("stroke-dasharray",dash);
  }
}
new ResizeObserver(()=>{ if (box) updateMarkers(); }).observe(die);
function fit() {
  if(!plan) return;
  const {width:w,height:h}=plan;
  view(-w*.13,-h*.13,w*1.26,h*1.26);
}
function zoom(f,point) {
  if(!box) return;
  const [x,y,w,h]=box, [cx,cy]=point || [x+w/2,y+h/2];
  if(w*f<20 || w*f>plan.width*4) return;
  view(cx+(x-cx)*f,cy+(y-cy)*f,w*f,h*f);
}
$("fit").onclick=fit;
function stepSlice(delta) {
  select(selected+delta);
  const [x,y]=center(current().box);
  const p=new DOMPoint(x,plan.height-y).matrixTransform(die.getScreenCTM());
  const bounds=die.getBoundingClientRect();
  if (p.x<bounds.left || p.x>bounds.right || p.y<document.querySelector(".toolbar").getBoundingClientRect().bottom ||
      p.y>document.querySelector(".legend").getBoundingClientRect().top) {
    view(x-box[2]/2,plan.height-y-box[3]/2,box[2],box[3]);
  }
}
$("prevSlice").onclick=()=>stepSlice(-1);
$("nextSlice").onclick=()=>stepSlice(1);
$("plus").onclick=()=>zoom(.65);
$("minus").onclick=()=>zoom(1/.65);
$("focus").onclick=()=>{
  const c=current(),[x,y]=center(c.box);
  const d=c.kind==="filler" ? Math.max(35,span(c)*8) : Math.max(c.box[2]-c.box[0],c.box[3]-c.box[1])*2.4;
  view(x-d/2,plan.height-y-d/2,d,d);
};
function point(e) {
  const bounds=die.getBoundingClientRect(), scale=viewScale(bounds);
  return [box[0]+box[2]/2+(e.clientX-bounds.left-bounds.width/2)/scale,
          box[1]+box[3]/2+(e.clientY-bounds.top-bounds.height/2)/scale];
}
// Store endpoints in SVG die coordinates (µm). Positive layout Y points up.
// Resolve a whole filler run by pitch so measuring never expands its slices.
function rulerPoint(e,start) {
  let [x,y]=point(e);
  if (!e.altKey) {
    const layoutY=plan.height-y, radius=5/viewScale();
    let sx=x, sy=layoutY, dx=radius, dy=radius;
    function edges(x0,y0,x1,y1) {
      if (x<x0-radius || x>x1+radius || layoutY<y0-radius || layoutY>y1+radius) return;
      for (const u of [x0,x1]) if (Math.abs(u-x)<dx) {dx=Math.abs(u-x); sx=u;}
      for (const v of [y0,y1]) if (Math.abs(v-layoutY)<dy) {dy=Math.abs(v-layoutY); sy=v;}
    }
    edges(0,0,plan.width,plan.height);
    edges(...plan.core);
    if (plan.power_ring && $("showRing").checked) for (const track of plan.power_ring.tracks) {
      edges(...track.outer);
      edges(...track.inner);
    }
    for (const cell of plan.cells) {
      if (groupedFillers.has(cell.instance)) continue;
      edges(...cell.box);
      if (cell.bond) edges(...cell.bond);
    }
    if ($("macros").checked) for (const macro of plan.macros) edges(...macro.box);
    for (const band of bands) {
      if (!band.cells && !$("gaps").checked) continue;
      const {vertical,run,start:origin}=band;
      const offset=(vertical ? layoutY : x)-origin;
      const index=Math.max(0,Math.min(run.count-1,Math.floor(offset/run.width)));
      const a=origin+index*run.width;
      if (vertical) edges(band.x,a,band.x+run.depth,a+run.width);
      else edges(a,band.y,a+run.width,band.y+run.depth);
    }
    // At fit scale, opposing edges may contain different subpixel fillers.
    // Prefer alignment with the first endpoint over a nearby slice boundary.
    const horizontal=start && Math.abs(x-start[0])>2*radius && Math.abs(y-start[1])<radius;
    const vertical=start && Math.abs(y-start[1])>2*radius && Math.abs(x-start[0])<radius;
    x=vertical ? start[0] : sx;
    y=horizontal ? start[1] : plan.height-sy;
  }
  if (start && e.shiftKey) {
    if (Math.abs(x-start[0])>=Math.abs(y-start[1])) y=start[1];
    else x=start[0];
  }
  return [x,y];
}

const ruler=(()=>{
  const button=$("ruler"), info=$("rulerInfo"), label=$("rulerReadout");
  let start,end,down,locked=false;
  function toggle() {
    if (!box) return;
    info.hidden=!info.hidden;
    button.setAttribute("aria-pressed",String(!info.hidden));
    die.classList.toggle("measuring",!info.hidden);
    $("sliceMenu").hidden=true;
    $("hoverSlice")?.remove();
    $("rulerLayer")?.remove();
    start=end=down=null;
    locked=false;
    label.textContent="Click two points or drag to measure";
  }
  function render(scale) {
    if (info.hidden || !start || !scale) return;
    const dx=end[0]-start[0], dy=start[1]-end[1], length=Math.hypot(dx,dy);
    const pixels=length*scale;
    // Keep ticks legible at any magnification and bound their number when
    // zooming far into a completed measurement.
    const target=Math.max(14/scale,length/160);
    const unit=10**Math.floor(Math.log10(target));
    const pitch=[1,2,5,10].find(n=>n*unit>=target)*unit;
    let d="M0 0H"+pixels;
    for (let i=1;i*pitch<length;i++) {
      const tick=i%5 ? 4 : 8;
      d+=" M"+(i*pitch*scale)+" 0v-"+tick;
    }
    d+=" M0 -8v16 M"+pixels+" -8v16";
    let layer=$("rulerLayer");
    if (!layer) {
      layer=svg("g",{id:"rulerLayer"});
      svg("path",{},layer);
      svg("path",{class:"scale"},layer);
      svg("circle",{r:3.5},layer);
      svg("circle",{r:3.5},layer);
    }
    layer.setAttribute("transform",`translate(${start.join(" ")}) rotate(${Math.atan2(-dy,dx)*180/Math.PI}) scale(${1/scale})`);
    for (const path of layer.querySelectorAll("path")) path.setAttribute("d",d);
    layer.lastChild.setAttribute("cx",pixels);
    const um=n=>+n.toFixed(3);
    label.textContent=length ?
      `${um(length)} µm · ΔX ${um(dx)} · ΔY ${um(dy)}`+(length>pitch ? ` · Ticks ${um(pitch)} µm` : "") :
      "Choose the second point";
  }
  function begin(e) {
    down={id:e.pointerId,x:e.clientX,y:e.clientY,second:!!start && !locked};
    if (!down.second) start=rulerPoint(e);
    locked=false;
    end=down.second ? rulerPoint(e,start) : start;
    die.setPointerCapture(e.pointerId);
    render(viewScale());
  }
  function move(e) {
    if (!start || locked) return;
    end=rulerPoint(e,start);
    render(viewScale());
  }
  function finish(e) {
    if (down?.id!==e.pointerId) return;
    if (down.second || Math.hypot(e.clientX-down.x,e.clientY-down.y)>=4) {
      move(e);
      locked=end[0]!==start[0] || end[1]!==start[1];
    }
    down=null;
  }
  button.onclick=toggle;
  return {get active(){return !info.hidden;},toggle,begin,move,finish,render};
})();

if (typeof bindCanvasNavigation === "function") {
  bindCanvasNavigation(die, {
    fit,
    zoom(factor,e) { if (box) zoom(1/factor,point(e)); },
    pan(dx,dy) {
      if (!box) return;
      const [x,y,w,h]=box, scale=viewScale();
      view(x+dx/scale,y+dy/scale,w,h);
    }
  });
} else {
  // An older running server may still have the previous static file list.
  const mode=$("inputMode");
  mode.add(new Option("Wheel zoom"));
  mode.disabled=true;
  mode.title="Navigation script unavailable. Restart Hammer IO Planner and reload for trackpad support.";
  die.addEventListener("wheel", e=>{
    e.preventDefault();
    if (box && e.deltaY) zoom(e.deltaY<0 ? 1/1.2 : 1.2,point(e));
  }, {passive:false});
}
die.onpointerdown=e=>{
  if (!box || (e.button!==0 && e.button!==1)) return;
  if (ruler.active && e.button===0) return ruler.begin(e);
  if (e.button===1) e.preventDefault();
  const id=e.button===0 && (e.target.dataset.id ?? sliceAt(e.target,point(e)));
  drag={x:e.clientX,y:e.clientY,box,scale:viewScale(),id};
  die.setPointerCapture(e.pointerId);
};
die.onpointermove=e=>{
  if(!box) return;
  if(drag){
    const [x,y,w,h]=drag.box;
    view(x-(e.clientX-drag.x)/drag.scale,y-(e.clientY-drag.y)/drag.scale,w,h);
  }
  const [x,y]=point(e);
  $("pointer").textContent=x.toFixed(2)+", "+(plan.height-y).toFixed(2)+" µm";
  if (ruler.active) return ruler.move(e);
  const id=!drag && sliceAt(e.target,[x,y]);
  if (!id || id===selected) $("hoverSlice")?.remove();
  else if ($("hoverSlice")?.dataset.slice!==String(id)) {
    $("hoverSlice")?.remove();
    rect(cellById(id).box,{id:"hoverSlice","data-slice":id});
  }
};
die.onpointerleave=()=>$("hoverSlice")?.remove();
die.onpointerup=e=>{
  if (ruler.active && e.button===0) return ruler.finish(e);
  if(drag?.id && Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<4) pick(drag.id,e);
  drag=null;
};
die.onpointercancel=()=>{drag=null; if (ruler.active) ruler.toggle();};
// The pin sheet must be ready before we can reopen a recovered dialog.
document.addEventListener("DOMContentLoaded",()=>update("plan"));
