"use strict";

// A sheet is a draft of the currently displayed plan. Only Apply submits it,
// so a multi-row edit is validated together and undone in a single step.
(() => {
  const fields = ["name","direction","master","instance","before","after"];
  const pins = fields.slice(0,4);
  const dialog = $("pinSheet");
  const error = msg => { $("sheetNotice").hidden=true; $("sheetError").textContent=msg; };
  const spec = row => library.pad_catalog[row.master];
  const gpio = row => row.editable && spec(row)?.category==="system";
  const masters = () => Object.keys(library.pad_catalog);
  const masterLabel = m => library.pad_catalog[m]?.rail ? m : m.split("__").at(-1);
  const pin = row => Object.fromEntries(pins.map(k=>[k,row[k]]));
  const siteText = (view,key) => (view.fillers[key] ?? view.filler_sites[key]?.default ?? [])
    .map(m=>view.filler_codes[m]).join(", ");
  const sides="NESW";
  function sheetRows(view) {
    return view.cells.filter(c=>c.kind==="pad" && c.slot).sort((a,b)=>
      sides.indexOf(a.side)-sides.indexOf(b.side) || a.order-b.order).map(c=>({
      slot:c.slot,side:c.side,editable:c.editable,added:c.added,...pin(c),
      before:siteText(view,c.slot+":before"),after:siteText(view,c.slot+":after")
    }));
  }
  const grid = new Map();
  let rows, original, siteFills, library;

  function decode(text,key) {
    const values=text.trim() ? text.trim().split(/\s*[,;]\s*|\s+/) : [];
    return values.map(value=>{
      const master=Object.keys(plan.filler_codes).find(m=>m===value || plan.filler_codes[m]===value.toUpperCase());
      if (!master) throw Error(key+" · Unknown filler “"+value+"”. Use a listed code or master.");
      return master;
    });
  }
  function fillInput(value,label) {
    const el=document.createElement("input");
    el.setAttribute("list","sliceNames");
    el.setAttribute("aria-label",label);
    el.spellcheck=false;
    el.value=value;
    return el;
  }
  // Store full master names. A datalist can only replace a whole text field,
  // so give each priority its own selector and swap occupied positions.
  function renderSite(group,key,site) {
    const items=siteFills[key], catalog=Object.keys(plan.filler_catalog);
    const label=document.createElement("strong");
    label.textContent=site.label;
    group.replaceChildren(label);
    function picker(choices,index,adding=false) {
      const select=document.createElement("select");
      const name=site.single ? site.label : site.label+" · "+(adding ? "Add" : "Priority "+(index+1));
      select.setAttribute("aria-label",name);
      if (adding) select.add(new Option("+ Add",""));
      for (const master of choices) {
        const option=new Option(plan.filler_codes[master],master);
        option.title=plan.filler_catalog[master];
        select.add(option);
      }
      if (!adding) {
        select.value=items[index];
        select.title=name+" · "+plan.filler_catalog[items[index]];
        if (!site.single && (!site.required || items.length>1)) select.add(new Option("Remove",""));
      }
      select.onchange=()=>{
        const master=select.value;
        if (!master) items.splice(index,1);
        else {
          const previous=items.indexOf(master);
          if (site.unique && previous>=0) items[previous]=items[index];
          items[index]=master;
        }
        renderSite(group,key,site);
        const inputs=group.querySelectorAll("select");
        inputs[Math.min(index,inputs.length-1)]?.focus();
      };
      if (index && !adding) group.append("→");
      group.append(select);
    }
    items.forEach((_,i)=>picker(i===0 && site.first ? site.first : catalog,i));
    const available=catalog.filter(m=>!site.unique || !items.includes(m));
    if (!site.single && available.length) picker(available,items.length,true);
  }
  // Show the resolved placements separately from editable pad rows. A large
  // ring can contain tens of thousands of estimated slices, so page the DOM.
  const pageSize=100;
  let initialEdits, fillerDraft, fillerView, fillerRows=[], matchedFillers=[], page=0;
  const showingFillers=()=>dialog.classList.contains("showFillers");
  function fillerInventory(view) {
    const list=[];
    function add(id,side,offset,source,master,location,name) {
      const values=[side,fmt(offset),source,view.filler_catalog[master],location,name,master];
      list.push({id,values});
    }
    for (const c of view.cells) {
      if (c.kind!=="filler") continue;
      const site=view.filler_sites[c.filler_site];
      add(c.instance,c.side,along(c),site ? "Attached" : "Fixed",c.master,site?.label || "Fixed offset",c.instance);
    }
    const source=view.preview_gaps ? "Preview only" : "Auto estimate";
    for (const {gap,run,start,first} of gapRuns(view)) {
      const location=gap.start+" – "+gap.end+" µm";
      for (let i=0;i<run.count;i++)
        add(first+i,gap.side,start+i*run.width,source,run.master,location,sliceName(view,first+i));
    }
    return list.sort((a,b)=>sides.indexOf(a.values[0])-sides.indexOf(b.values[0]) || a.values[1]-b.values[1]);
  }
  async function locateFiller(id) {
    if (busy || (fillerDraft && !await update("preview",fillerDraft))) return;
    dialog.close();
    if (typeof id==="number" && !$("gaps").checked) {
      $("gaps").checked=true;
      $("gaps").onchange();
    }
    select(id,true);
    $("focus").click();
  }
  function showPage(index) {
    page=index;
    const start=index*pageSize;
    const body=$("fillerRows");
    body.replaceChildren();
    for (const {id,values} of matchedFillers.slice(start,start+pageSize)) {
      const tr=body.insertRow();
      tr.className="filler";
      tr.classList.toggle("estimate",typeof id==="number");
      tr.classList.toggle("current",!fillerDraft && id===selected);
      for (const value of values) tr.insertCell().textContent=value;
      const button=document.createElement("button");
      button.textContent=fillerDraft ? "Apply & show" : "Show on die";
      button.onclick=()=>locateFiller(id);
      tr.insertCell().append(button);
    }
    $("fillerGrid").scrollTop=0;
    $("fillerPages").hidden=matchedFillers.length<=pageSize;
    $("prevFillerPage").disabled=!page;
    $("nextFillerPage").disabled=start+pageSize>=matchedFillers.length;
    $("fillerPage").textContent="Page "+(page+1)+" of "+Math.ceil(matchedFillers.length/pageSize);
    $("fillerEmpty").hidden=matchedFillers.length>0;
    $("fillerEmpty").textContent=fillerRows.length ? "No fillers match these filters." :
      "No explicit fillers or gap slices are available for this plan.";
  }
  $("prevFillerPage").onclick=()=>showPage(page-1);
  $("nextFillerPage").onclick=()=>showPage(page+1);

  function showFillerStats(preview) {
    const explicit=fillerRows.filter(r=>typeof r.id==="string").length;
    $("sheetStats").textContent=explicit+(fillerDraft ? " in draft" : " in plan")+" · "+
      (fillerRows.length-explicit)+(preview ? " preview only" : " automatic estimates");
  }
  function setFillerView(active,preview=false) {
    dialog.classList.toggle("showFillers",active);
    $("padGrid").hidden=$("padHelp").hidden=active;
    $("fillerGrid").hidden=$("fillerHelp").hidden=$("fillerSource").hidden=!active;
    $("fillerPages").hidden=true;
    $("sheetSearch").value=$("fillerSource").value="";
    $("sheetSearch").placeholder=active ? "Find filler or master…" : "Find slot, pin or cell…";
    if (active) showFillerStats(preview);
    else {
      stats();
      fillerView=null;
      fillerRows=matchedFillers=[];
      $("fillerRows").replaceChildren();
    }
  }
  async function switchKind() {
    const active=$("sheetKind").value==="filled";
    if (active===showingFillers()) return filter();
    error("");
    if (active) {
      try {
        const draft=sheetEdits();
        fillerDraft=JSON.stringify(draft)===initialEdits ? null : draft;
        if (fillerDraft) dialog.inert=true;
        const view=fillerDraft ? await previewDraft(draft) : plan;
        if (!dialog.open || $("sheetKind").value!=="filled") return;
        fillerView=view;
        fillerRows=fillerInventory(view);
        setFillerView(true,!!view.preview_gaps);
      } catch (err) {
        $("sheetKind").value="";
        error(err.message);
        return filter();
      } finally { dialog.inert=false; }
    } else setFillerView(false);
    filter();
  }
  function filter() {
    const side=$("sheetSide").value, kind=$("sheetKind").value;
    const query=$("sheetSearch").value.trim(), match=searchMatcher(query);
    $("applySheet").textContent=query ? "Apply & show matches" : "Apply to plan";
    if (showingFillers()) {
      const source=$("fillerSource").value;
      matchedFillers=fillerRows.filter(({values})=>(!side || values[0]===side) && (!source || values[2]===source) &&
        (!query || values.some(match)));
      $("sheetFilterCount").textContent=matchedFillers.length+" of "+fillerRows.length+" fillers";
      return showPage(0);
    }
    for (const row of rows) {
      const matches=(!side || row.side===side) &&
        (!kind || (kind==="gpio" ? gpio(row) : kind==="power" ?
          ["power","ground"].includes(row.direction) : row.before || row.after)) &&
        (!query || [row.slot,...fields.map(k=>row[k])].some(match));
      grid.get(row).tr.hidden=!matches;
    }
    const count=visible().length;
    $("sheetFilterCount").textContent=!count && kind==="attached" ?
      "No matching pads. Choose All IO fillers to see individual slices." : count+" of "+rows.length+" rows";
  }
  const visible = () => rows.filter(r=>!grid.get(r).tr.hidden);
  function stats() {
    const count=rows.filter(r=>gpio(r) && r.direction!=="unused").length;
    $("sheetStats").textContent=count+" active GPIOs · "+rows.filter(r=>r.direction==="unused").length+" unused";
    $("signalNames").replaceChildren(...rows.filter(gpio).map(r=>new Option(r.slot,r.name)));
  }
  function appendPad(side) {
    const number=1+Math.max(0,...rows.filter(r=>r.side===side).map(r=>Number(r.slot.slice(1))));
    const master=masters()[0], spec=library.pad_catalog[master];
    const slot=side+number, spare=spec.directions.includes("unused");
    const row={slot,side,editable:true,added:true,master,instance:"",before:"",after:"",
      name:spare ? nextUnused() : "supply_"+slot,direction:spare ? "unused" : spec.directions[0]};
    rows.push(row);
    return row;
  }
  function refresh(row) {
    const ui=grid.get(row);
    const was=original.get(row.slot);
    const changed=!was || fields.some(k=>was[k]!==row[k]);
    ui.tr.className=role({kind:"pad",direction:row.direction})+(changed ? " changed" : "")+
      (current()?.slot===row.slot ? " current" : "");
    const dirs=row.editable ? spec(row).directions : [row.direction];
    ui.direction.replaceChildren(...dirs.map(d=>new Option(d,d)));
    ui.direction.disabled=dirs.length===1;
    for (const k of fields) {
      const el=ui[k];
      el.value=row[k];
      el.title=row[k];
      if (k==="before" || k==="after") {
        const site=plan.filler_sites[row.slot+":"+k];
        el.title=[site?.label,site?.hint,row[k]].filter(Boolean).join(" · ");
        el.className=row[k] ? "hasFiller filler" : "";
      }
    }
    if (gpio(row)) ui.name.setAttribute("list","signalNames");
    else ui.name.removeAttribute("list");
  }

  function nextUnused(items=rows) {
    const names=new Set(items.map(r=>r.name));
    let n=0;
    while (names.has("nc_"+n)) n++;
    return "nc_"+n;
  }
  function change(row,key,value,batch) {
    value=value.trim();
    if (row[key]===value) return;
    if (pins.includes(key) && !row.editable) throw Error(row.slot+" is fixed.");
    if (key==="name") {
      const other=!batch && rows.find(r=>r!==row && r.name===value);
      if (other) {
        if (!gpio(row) || !gpio(other) || row.master!==other.master)
          throw Error(row.slot+" · "+value+" already belongs to an incompatible pad.");
        const previous=pin(row);
        Object.assign(row,pin(other));
        Object.assign(other,previous);
        return;
      }
      row.instance="";
      if (gpio(row)) {
        if (!value || /^nc_\d+$/.test(value)) {
          value=value || nextUnused(batch);
          row.direction="unused";
        } else if (row.direction==="unused") row.direction="input";
      }
    }
    if (key==="master") {
      if (!masters().includes(value)) value=masters().find(m=>masterLabel(m)===value);
      if (!value) throw Error(row.slot+" · Unknown IO cell.");
      const next=library.pad_catalog[value];
      if (next.category!=="system") {
        row.name=next.rail+"_"+row.slot;
        if (gpio(row)) row.instance="";
        row.direction=next.directions[0];
      } else if (!gpio(row)) {
        row.name=nextUnused(batch);
        row.instance="";
        row.direction="unused";
      }
    }
    if (key==="direction" && !spec(row)?.directions.includes(value))
      throw Error(row.slot+" · Invalid direction for this IO cell.");
    row[key]=value;
  }

  function edit(fn) {
    const backup=rows.map(r=>({...r}));
    error("");
    try { fn(); }
    catch (err) {
      rows.length=backup.length;
      rows.forEach((r,i)=>Object.assign(r,backup[i]));
      error(err.message);
    }
    if (rows.length!==backup.length) return render();
    rows.forEach(refresh);
    stats();
    autosave.schedule();
  }
  function paste(event,row,key) {
    const text=event.clipboardData.getData("text/plain").replace(/\r/g,"").replace(/\n+$/,"");
    if (!/[\t\n]/.test(text)) return;
    event.preventDefault();
    const block=text.split("\n").map(line=>line.split("\t"));
    const shown=visible(), start=shown.indexOf(row);
    const keyed=block[0][0].toLowerCase()==="slot" || (block[0].length===fields.length+1 && /^[NESW]\d+$/.test(block[0][0]));
    if (keyed && block[0][0].toLowerCase()==="slot") block.shift();
    edit(()=>{
      const used=new Set();
      for (const [i,values] of block.entries()) {
        let target=keyed ? rows.find(r=>r.slot===values[0]) : shown[start+i];
        // A pin list pasted into a fresh row can grow that spread edge.
        if (!target && !keyed && key==="name" && row.added && plan.expandable)
          target=appendPad(row.side);
        if (!target || used.has(target)) throw Error("Paste row "+(i+1)+" has no unique destination. Check slots and filters.");
        used.add(target);
        const keys=fields.slice(keyed ? 0 : fields.indexOf(key));
        if (keyed) values.shift();
        if (values.length>keys.length) throw Error("Too many pasted columns.");
        const patch=Object.fromEntries(values.map((v,n)=>[keys[n],v]));
        // Resolve the master first so it determines valid directions.
        for (const k of ["master","name","direction","instance","before","after"]) {
          if (k in patch) change(target,k,patch[k]);
        }
      }
    });
  }
  // Added slots have stable identifiers. The position selector edits
  // their placement order independently of the RTL and of signal swaps.
  function positionControl(cell,row) {
    const peers=rows.filter(r=>r.side===row.side);
    const n=peers.indexOf(row)+1;
    if (!row.added) {
      cell.textContent=row.side+" · "+n;
      return;
    }
    const select=document.createElement("select");
    select.setAttribute("aria-label",row.slot+" position");
    for (const side of sides) {
      const count=rows.filter(r=>r.side===side && r!==row).length+1;
      for (let i=1;i<=count;i++) select.add(new Option(side+" · "+i,side+i));
    }
    select.value=row.side+n;
    select.onchange=()=>{
      const side=select.value[0], index=Number(select.value.slice(1))-1;
      rows.splice(rows.indexOf(row),1);
      const edge=rows.filter(r=>r.side===side);
      if (side!==row.side) {
        const slot=side+(1+Math.max(0,...edge.map(r=>Number(r.slot.slice(1)))));
        if (row.instance==="clamp_"+row.slot) row.instance="";
        if (!gpio(row) && row.name.endsWith("_"+row.slot)) row.name=row.name.slice(0,-row.slot.length)+slot;
        row.slot=slot;
        row.side=side;
        $("sheetSide").value="";
      }
      const at=edge[index] ? rows.indexOf(edge[index]) : edge.length ? rows.indexOf(edge.at(-1))+1 : rows.length;
      rows.splice(at,0,row);
      render();
      grid.get(row).tr.scrollIntoView({block:"nearest"});
    };
    cell.append(select);
  }
  function render() {
    const empty=!library.supply_masters.length;
    $("newPad").disabled=!plan.expandable || !masters().length;
    $("generateSupplies").disabled=!plan.expandable || empty;
    $("generateSupplies").title=!plan.expandable ? "Fixed pinout. Edit existing pad masters instead." :
      empty ? "Add a supply master first" : "Distribute new supply and ground pads among signal slots";
    grid.clear();
    const tbody=$("sheetRows");
    tbody.replaceChildren();
    for (const row of rows) {
      const tr=tbody.insertRow(), ui={tr};
      grid.set(row,ui);
      tr.dataset.slot=row.slot;
      tr.insertCell().textContent=row.slot;
      for (const k of fields) {
        const label=row.slot+" "+k;
        const slice=k==="before" || k==="after";
        const el=ui[k]=slice ? fillInput(row[k],label) :
          document.createElement(k==="direction" || k==="master" ? "select" : "input");
        el.setAttribute("aria-label",label);
        el.spellcheck=false;
        if (k==="master") {
          for (const m of row.editable ? masters() : [row.master]) el.add(new Option(masterLabel(m),m));
        }
        el.disabled=slice ? !plan.filler_sites[row.slot+":"+k] && !row.added : !row.editable;
        if (slice && !Object.keys(plan.filler_catalog).length) el.disabled=true;
        el.onchange=()=>edit(()=>change(row,k,el.value));
        el.onpaste=e=>paste(e,row,k);
        el.onkeydown=e=>{
          if (e.key!=="Enter") return;
          e.preventDefault();
          const shown=visible(), next=shown.slice(shown.indexOf(row)+1).find(r=>!grid.get(r)[k].disabled);
          if (next) grid.get(next)[k].focus();
          else el.blur();
        };
        tr.insertCell().append(el);
      }
      positionControl(tr.insertCell(),row);
      const action=tr.insertCell();
      if (row.added) {
        const remove=document.createElement("button");
        remove.textContent="×";
        remove.title="Remove "+row.slot;
        remove.onclick=()=>{rows.splice(rows.indexOf(row),1);render();};
        action.append(remove);
      }
      refresh(row);
    }
    filter();
    stats();
    if (dialog.open) autosave.schedule();
  }
  function loadSites(view) {
    $("sheetFills").replaceChildren();
    siteFills={};
    fixedEditor($("sheetFixed"),siteFills,view);
    for (const [key,s] of Object.entries(view.filler_sites)) {
      if (s.slot) continue;
      siteFills[key]=[...(view.fillers[key] ?? s.default)];
      const group=document.createElement("div");
      group.dataset.site=key;
      group.title=s.hint;
      renderSite(group,key,s);
      $("sheetFills").append(group);
    }
  }
  // Keep raw rows, including intermediate edits that cannot pass placement
  // yet. The catalogs can change within the sheet before Apply to plan.
  function snapshot() {
    const {pad_catalog,supply_masters,supply_rails,master_edits,supply_warnings}=library;
    const catalog={pad_catalog,supply_masters,supply_rails,master_edits,supply_warnings};
    // A text input fires change on blur. Capture a reload while still typing.
    const active=document.activeElement;
    const slot=active?.closest("tr")?.dataset.slot;
    const row=slot && rows.find(r=>r.slot===slot);
    const key=row && fields.find(k=>grid.get(row)?.[k]===active);
    const pending=key && active.value!==row[key] ? {slot,key,value:active.value} : undefined;
    return {rows,siteFills,catalog,pending};
  }
  function restore(data,context) {
    rows=data.rows;
    library={...plan,...data.catalog};
    loadSites({...library,fillers:data.siteFills,fixed_fillers:data.siteFills.fixed});
    showSupplyReview($("sheetReview"),library.supply_warnings);
    render();
    if (context) {
      $("sheetSide").value=context.side;
      $("sheetKind").value=context.kind;
      switchKind();
    }
    if (data.pending) {
      const {slot,key,value}=data.pending;
      const row=rows.find(r=>r.slot===slot);
      edit(()=>change(row,key,value));
      grid.get(row)[key].focus();
    }
  }
  $("sheet").onclick=()=>{
    library=plan;
    rows=sheetRows(plan);
    showSupplyReview($("sheetReview"),plan.supply_warnings);
    original=new Map(rows.map(r=>[r.slot,{...r}]));
    setFillerView(false);
    $("sheetSide").value=$("sheetKind").value="";
    $("newPad").title=plan.expandable ? "Append a pad on the selected edge" : "This layout uses fixed sites";
    $("sliceNames").replaceChildren(...Object.entries(plan.filler_codes).map(([m,code])=>new Option(plan.filler_catalog[m],code)));
    $("sheetKey").textContent=Object.keys(plan.filler_codes).length ?
      "Fillers in µm, nearest first · Before = left / below · After = right / above · "+
      Object.entries(plan.filler_codes).map(([m,code])=>code+" = "+plan.filler_catalog[m]).join(" · ") : "";
    loadSites(plan);
    error("");
    render();
    initialEdits=JSON.stringify(sheetEdits());
    dialog.showModal();
    $("sheetRows").querySelector(".current")?.scrollIntoView({block:"center"});
    autosave.watch(dialog,snapshot,restore,()=>({side:$("sheetSide").value,kind:$("sheetKind").value}));
  };
  $("sheetSearch").oninput=filter;
  $("sheetKind").onchange=switchKind;
  $("sheetSide").onchange=$("fillerSource").onchange=filter;
  $("newPad").onclick=()=>{
    const side=$("sheetSide").value || current()?.side?.[0] || "N";
    const row=appendPad(side);
    $("sheetSide").value=side;
    $("sheetKind").value=$("sheetSearch").value="";
    render();
    grid.get(row).name.select();
  };
  $("clearPins").onclick=()=>{
    const active=visible().filter(r=>gpio(r) && r.direction!=="unused");
    if (active.length && confirm("Turn "+active.length+" visible signals into unused GPIOs in this draft?"))
      edit(()=>active.forEach(r=>change(r,"name","")));
  };
  $("copyRows").onclick=async ()=>{
    const lines=showingFillers() ?
      [["edge","offset_um","source","type","location","instance_or_slice","master"],...matchedFillers.map(r=>r.values)] :
      [["slot",...fields],...visible().map(r=>[r.slot,...fields.map(k=>r[k])])];
    try {
      await navigator.clipboard.writeText(lines.map(line=>line.join("\t")).join("\n"));
      $("sheetFilterCount").textContent="Copied "+(lines.length-1)+" rows";
    } catch { error("Allow clipboard access to copy the visible rows."); }
  };
  const padColumns=["slot",...fields,"position"];
  $("downloadSheet").onclick=()=>{
    error("");
    const kind=$("sheetKind").value;
    const labels={"":"all-pads",gpio:"gpio",power:"supplies",attached:"pads-with-fillers",filled:"io-fillers"};
    const positions=sheetCSV.positions(rows);
    const lines=showingFillers() ?
      [sheetCSV.fillerFields,...matchedFillers.map(r=>r.values)] :
      [padColumns,...visible().map(r=>[r.slot,...fields.map(k=>r[k]),positions.get(r.slot)])];
    sheetCSV.download(labels[kind]+".csv",lines);
  };

  function padPatch(text) {
    // Read swaps against the original draft, independent of spreadsheet order.
    const byName=new Map(rows.map(r=>[r.name,r]));
    const draft=rows.map(r=>({...r}));
    const slots=new Map(draft.map(r=>[r.slot,r]));
    const positions=sheetCSV.positions(rows), moves=new Map();
    let changed=0;
    for (const patch of sheetCSV.read(text,padColumns,"slot")) {
      const row=slots.get(patch.slot);
      if (!row) throw Error(patch.slot+" · Unknown slot. Download the current pad sheet.");
      const edited=fields.filter(k=>patch[k]!==row[k]);
      if (patch.position!==positions.get(row.slot)) moves.set(row.slot,patch.position);
      if (!edited.length && !moves.has(row.slot)) continue;
      if (!row.editable && edited.some(k=>pins.includes(k))) throw Error(row.slot+" · Fixed pad site.");
      if (edited.includes("master")) change(row,"master",patch.master,draft);
      if (edited.includes("name")) {
        const source=byName.get(patch.name);
        if (source && gpio(source) && gpio(row) && source.master===row.master)
          Object.assign(row,pin(source));
        else change(row,"name",patch.name,draft);
      }
      for (const key of ["direction","instance","before","after"])
        if (edited.includes(key)) change(row,key,patch[key]);
      changed++;
    }
    return {changed,state:sheetEdits(sheetCSV.reposition(draft,moves))};
  }

  $("uploadSheet").onclick=()=>$("sheetFile").click();
  $("sheetFile").onchange=async event=>{
    const file=event.target.files[0];
    event.target.value="";
    if (!file) return;
    error("");
    dialog.inert=true;
    const session=original;
    try {
      const text=await file.text();
      if (!dialog.open || original!==session) return;
      const fillers=showingFillers();
      let state,changed;
      if (fillers) {
        state=sheetEdits();
        const input=sheetCSV.read(text,sheetCSV.fillerFields,"instance_or_slice");
        changed=sheetCSV.patchFillers(input,fillerRows,fillerView,state);
      } else {
        ({state,changed}=padPatch(text));
      }
      if (changed) {
        const proposal=await previewDraft(state);
        if (!dialog.open || original!==session) return;
        library=proposal;
        rows=sheetRows(proposal);
        loadSites(proposal);
        showSupplyReview($("sheetReview"),proposal.supply_warnings);
        if (fillers) {
          fillerDraft=sheetEdits();
          fillerView=proposal;
          fillerRows=fillerInventory(proposal);
        }
        render();
        if (fillers) showFillerStats(!!proposal.preview_gaps);
      }
      $("sheetNotice").textContent=changed ?
        "Imported "+changed+(changed===1 ? " edit" : " edits")+" into the draft. Apply to plan to update the die." :
        "No changes in the uploaded CSV.";
      $("sheetNotice").hidden=false;
    } catch (err) { error(err.message); }
    finally { dialog.inert=false; }
  };
  $("cancelSheet").onclick=()=>dialog.close();
  function sheetEdits(draftRows=rows) {
    const fillers={...siteFills}, pads={}, assignments={};
    const addSite=(key,text)=>{
      if (text || plan.filler_sites[key]?.default.length) fillers[key]=decode(text,key);
    };
    // Keep the original permutation format for ordinary exchanges.
    const byName=new Map([...original.values()].map(r=>[r.name,r]));
    let swapOnly=draftRows.length===original.size && !draftRows.some(r=>r.added);
    const positions={N:0,E:0,S:0,W:0};
    for (const r of draftRows) {
      if (!r.name) throw Error(r.slot+" · Enter a pin name.");
      const prev=byName.get(r.name);
      if (!prev || !pins.every(k=>prev[k]===r[k]) || original.get(r.slot)?.master!==r.master)
        swapOnly=false;
      if (r.editable) pads[r.slot]=pin(r);
      positions[r.side]++;
      if (r.added) pads[r.slot].position=positions[r.side];
      if (gpio(r)) assignments[r.slot]=r.name;
      for (const k of ["before","after"]) addSite(r.slot+":"+k,r[k]);
    }
    const state=swapOnly ? {pads:plan.pads,assignments,fillers} : {pads,assignments:{},fillers};
    return {...state,master_edits:library.master_edits};
  }
  $("applySheet").onclick=async ()=>{
    error("");
    try {
      $("applySheet").disabled=true;
      const state=sheetEdits();
      const query=$("sheetSearch").value.trim();
      if (query) filter();
      if ((!query || JSON.stringify(state)!==initialEdits) && !await update("preview",state)) return;
      if (query) {
        // Carry the exact filtered rows across pages, including source/type
        // filters and fields that only appear in the sheet.
        const slots=new Set(visible().map(row=>row.slot));
        const ids=showingFillers() ? matchedFillers.map(r=>r.id) :
          plan.cells.filter(c=>c.kind==="pad" && slots.has(c.slot)).map(c=>c.instance);
        showSheetMatches(query,$("sheetSide").value,ids);
      }
      dialog.close();
    } catch (err) { error(err.message); }
    finally { $("applySheet").disabled=false; }
  };
  // Match the backend decimal ceiling even when binary floating point
  // would round an exact multiple slightly above its integer quotient.
  function currentPads(peak,limit) {
    const parts=value=>{
      const [base,exp="0"]=value.toLowerCase().split("e");
      const [whole,fraction=""]=base.split(".");
      return [BigInt(whole+fraction), Number(exp)-fraction.length];
    };
    const [a,x]=parts(peak),[b,y]=parts(limit);
    if (Math.abs(x)>100 || Math.abs(y)>100) return NaN;
    if (!a) return 0;
    const numerator=a*10n**BigInt(Math.max(0,x-y)), denominator=b*10n**BigInt(Math.max(0,y-x));
    return Number((numerator+denominator-1n)/denominator);
  }
  async function previewDraft(state) {
    const response=await fetch("/api/preview",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(state)});
    const proposal=await response.json();
    if (!response.ok) throw Error(proposal.error || response.statusText);
    return proposal;
  }
  async function previewSheet(options,modal) {
    const proposal=await previewDraft({...sheetEdits(),...options});
    if (!modal.open) return false;
    library=proposal;
    rows=sheetRows(proposal);
    showSupplyReview($("sheetReview"),proposal.supply_warnings);
    error("");
    return true;
  }

  const masterDialog=$("masterDialog");
  let draft;
  function addMaster(m={}) {
    const tr=$("masterRows").insertRow();
    const used=rows.some(row=>row.master===m.name) && library.supply_masters.some(base=>base.name===m.name);
    draft.push(m);
    function field(key,choices) {
      const el=document.createElement(choices ? "select" : "input");
      el.name=key;
      el.setAttribute("aria-label",key);
      if (choices) for (const value of choices) el.add(new Option(value || "—",value));
      if (key.endsWith("_um")) { el.type="number"; el.min="0"; el.step="any"; }
      if (m[key]==null && choices && choices[0]) m[key]=choices[0];
      el.value=m[key] ?? "";
      el.disabled=used && ["name","rail","domain","direction"].includes(key);
      el.oninput=()=>{m[key]=el.value.trim();};
      tr.insertCell().append(el);
      return el;
    }
    field("name");
    field("rail");
    field("domain",library.supply_domains);
    field("direction",["power","ground"]);
    field("width_um");
    field("height_um");
    for (const [key,prop] of Object.entries(library.supply_fields || {})) {
      const el=field(key,prop.choices);
      el.setAttribute("aria-label",prop.label);
      if (prop.hint) el.title=prop.hint;
    }
    const remove=document.createElement("button");
    remove.textContent="Remove";
    remove.disabled=used;
    remove.onclick=()=>{draft.splice(draft.indexOf(m),1);tr.remove();};
    tr.insertCell().append(remove);
    return tr;
  }
  $("manageMasters").onclick=()=>{
    const actions=$("masterActions");
    actions.parentElement.querySelectorAll("[data-property]").forEach(th=>th.remove());
    for (const prop of Object.values(library.supply_fields || {})) {
      const th=document.createElement("th");
      th.dataset.property="";
      th.textContent=prop.label;
      if (prop.hint) th.title=prop.hint;
      actions.before(th);
    }
    $("masterRows").replaceChildren();
    $("masterError").textContent="";
    draft=[];
    for (const m of library.supply_masters) addMaster({...m});
    masterDialog.showModal();
  };
  $("newMaster").onclick=()=>addMaster().querySelector("input").focus();
  $("cancelMasters").onclick=()=>masterDialog.close();
  async function catalogCSV(masters,csv) {
    const response=await fetch("/api/supply-csv",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({masters,csv})});
    const result=await response.json();
    if (!response.ok) throw Error(result.error || response.statusText);
    return result;
  }
  $("importMasters").onclick=()=>$("masterFile").click();
  $("masterFile").onchange=async e=>{
    const file=e.target.files[0];
    e.target.value="";
    if (!file) return;
    const target=draft;
    $("masterError").textContent="";
    $("importMasters").disabled=true;
    try {
      const {entries}=await catalogCSV(target,await file.text());
      if (!masterDialog.open || draft!==target) return;
      for (const m of entries) addMaster(m);
    } catch (err) { $("masterError").textContent=err.message; }
    finally { $("importMasters").disabled=false; }
  };
  async function downloadMasters(masters,filename) {
    $("masterError").textContent="";
    try {
      const {csv}=await catalogCSV(masters);
      sheetCSV.downloadText(filename,csv);
    } catch (err) { $("masterError").textContent=err.message; }
  }
  $("masterTemplate").onclick=()=>downloadMasters([],"supply-masters-template.csv");
  $("exportMasters").onclick=()=>downloadMasters(draft,"supply-masters.csv");
  $("applyMasters").onclick=async ()=>{
    $("applyMasters").disabled=true;
    try {
      if (await previewSheet({master_edits:draft},masterDialog)) {
        render();
        masterDialog.close();
      }
    } catch (err) { $("masterError").textContent=err.message; }
    finally { $("applyMasters").disabled=false; }
  };

  const supplyDialog=$("supplyDialog");
  const supplyInputs=new Map();
  $("generateSupplies").onclick=()=>{
    $("supplyError").textContent="";
    $("supplyRows").replaceChildren();
    supplyInputs.clear();
    const rails=Object.entries(library.supply_rails).sort(([,a],[,b])=>
      a.group.localeCompare(b.group) || b.direction.localeCompare(a.direction));
    for (const [rail,spec] of rails) {
      const present=rows.filter(r=>spec.masters.includes(r.master)).length;
      const tr=$("supplyRows").insertRow();
      tr.insertCell().textContent=rail;
      tr.insertCell().textContent=spec.net || "—";
      const master=document.createElement("select");
      master.setAttribute("aria-label",rail+" master");
      for (const m of spec.masters) master.add(new Option(masterLabel(m),m));
      tr.insertCell().append(master);
      tr.insertCell().textContent=present;
      function field(label,step) {
        const input=document.createElement("input");
        input.type="number";
        input.min="0";
        input.step=step;
        input.setAttribute("aria-label",rail+" "+label);
        tr.insertCell().append(input);
        return input;
      }
      const total=field("target","1"), peak=field("peak mA","any"), limit=field("mA per pad","any");
      const delta=tr.insertCell();
      total.min=String(present);
      total.value=String(present);
      let manual=total.value;
      const automatic=()=>!!(peak.value || limit.value);
      const refreshCount=()=>{
        if (!total.disabled) manual=total.value;
        total.disabled=automatic();
        if (automatic()) {
          total.value=peak.value && peak.validity.valid && Number(limit.value)>0 ?
            String(Math.max(present,currentPads(peak.value,limit.value))) : "";
        } else total.value=manual;
        delta.textContent=total.value && total.validity.valid ? String(Number(total.value)-present) : "—";
      };
      total.oninput=peak.oninput=limit.oninput=refreshCount;
      refreshCount();
      supplyInputs.set(rail,()=>{
        if (!total.value || !total.validity.valid || !peak.validity.valid || !limit.validity.valid)
          throw Error(rail+" · Enter a whole target at least as large as the existing count, or both current values with a positive per-pad limit.");
        return automatic() ? {master:master.value,peak_ma:peak.value,limit_ma:limit.value} :
          {master:master.value,count:Number(total.value)};
      });
    }
    supplyDialog.showModal();
  };
  $("cancelSupplies").onclick=()=>supplyDialog.close();
  $("addSupplies").onclick=async ()=>{
    $("supplyError").textContent="";
    try {
      const targets=Object.fromEntries([...supplyInputs].map(([rail,get])=>[rail,get()]));
      const edges=[...$("supplyEdges").querySelectorAll("input:checked")].map(el=>el.value);
      $("addSupplies").disabled=true;
      const supply_request={targets,edges,pair:$("pairSupplies").checked};
      if (!await previewSheet({supply_request},supplyDialog)) return;
      $("sheetSearch").value=$("sheetSide").value="";
      $("sheetKind").value="power";
      render();
      supplyDialog.close();
    } catch (err) { $("supplyError").textContent=err.message; }
    finally { $("addSupplies").disabled=false; }
  };
  if (typeof sheetCSV==="undefined") {
    $("downloadSheet").onclick=$("uploadSheet").onclick=()=>
      error("Restart Hammer IO Planner and reload this page to enable sheet CSV.");
  }
  if (plan) controls();
})();
