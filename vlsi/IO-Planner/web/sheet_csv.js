"use strict";

// Work on the current draft in the browser. A large filler inventory can be
// much larger than the actual placement edits sent to Hammer for validation.
const sheetCSV = (() => {
  const fillerFields=["edge","offset_um","source","type","location","instance_or_slice","master"];

  function download(filename,lines) {
    const quote=value=>{
      const s=String(value);
      return /[",\r\n]/.test(s) ? '"'+s.replaceAll('"','""')+'"' : s;
    };
    downloadText(filename,lines.map(row=>row.map(quote).join(",")+"\r\n").join(""));
  }

  function downloadText(filename,csv) {
    // Spreadsheet apps opening a local file cannot see the Blob's charset.
    // The UTF-8 BOM lets them detect the encoding before reading the header.
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob(["\ufeff",csv],{type:"text/csv;charset=utf-8"}));
    link.download=filename;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  }

  // Quoted cells may contain commas, doubled quotes and line breaks.
  function* records(text) {
    let i=text.charCodeAt(0)===0xfeff ? 1 : 0;
    while (i<text.length) {
      const row=[];
      do {
        let field="";
        if (text[i]==='"') {
          i++;
          while (true) {
            const end=text.indexOf('"',i);
            if (end<0) throw Error("Unclosed quotation mark in CSV.");
            field+=text.slice(i,end);
            i=end+1;
            if (text[i]!=='"') break;
            field+='"';
            i++;
          }
          if (i<text.length && !",\r\n".includes(text[i])) throw Error("Unexpected text after a quoted CSV field.");
        } else {
          const start=i;
          while (i<text.length && !",\r\n".includes(text[i])) {
            if (text[i]==='"') throw Error("Unexpected quotation mark in CSV.");
            i++;
          }
          field=text.slice(start,i);
        }
        row.push(field.trim());
        if (text[i]!==",") break;
        i++;
      } while (true);
      if (text[i]==="\r") i++;
      if (text[i]==="\n") i++;
      if (row.length>1 || row[0]) yield row;
    }
  }

  function* read(text,columns,key) {
    const input=records(text);
    const header=input.next().value || [];
    if (header.length!==columns.length || !columns.every(k=>header.includes(k)))
      throw Error("Use the downloaded CSV header for this view. Expected "+columns.join(", ")+".");
    const seen=new Set();
    let n=1;
    for (const values of input) {
      n++;
      if (values.length!==header.length) throw Error("CSV row "+n+" · Expected "+header.length+" columns.");
      const row=Object.fromEntries(header.map((k,i)=>[k,values[i]]));
      if (!row[key] || seen.has(row[key])) throw Error("CSV row "+n+" · Missing or duplicate "+key+" "+row[key]);
      seen.add(row[key]);
      yield row;
    }
  }

  function positions(rows) {
    const count={N:0,E:0,S:0,W:0};
    return new Map(rows.map(r=>[r.slot,r.side+(++count[r.side])]));
  }

  // Resolve all target positions at once so CSV order cannot affect swaps.
  function reposition(rows,moves) {
    if (!moves.size) return rows;
    const next={N:1,E:1,S:1,W:1};
    for (const r of rows) next[r.side]=Math.max(next[r.side],Number(r.slot.slice(1))+1);
    const targets=new Map();
    for (const r of rows) {
      if (!moves.has(r.slot)) continue;
      const pos=moves.get(r.slot);
      if (!r.added || !/^[NESW][1-9]\d*$/.test(pos) || targets.has(pos))
        throw Error(r.slot+" · Invalid, locked or duplicate position "+pos);
      const side=pos[0];
      targets.set(pos,r);
      if (side!==r.side) {
        const slot=side+next[side]++;
        if (r.instance==="clamp_"+r.slot) r.instance="";
        if (["power","ground"].includes(r.direction) && r.name.endsWith("_"+r.slot))
          r.name=r.name.slice(0,-r.slot.length)+slot;
        r.slot=slot;
        r.side=side;
      }
    }
    const moved=new Set(targets.values());
    const result=[];
    for (const side of "NESW") {
      const edge=rows.filter(r=>r.side===side);
      const rest=edge.filter(r=>!moved.has(r));
      let i=0;
      for (let n=1;n<=edge.length;n++) result.push(targets.get(side+n) || rest[i++]);
      if (i!==rest.length) throw Error("Position outside edge "+side+".");
    }
    return result;
  }

  // Earlier downloads could be opened as Mac Roman or Windows-1252 and
  // saved again as UTF-8. Repair only display labels, never identifiers.
  function fillerLabel(text) {
    return text.replace(/[¬Â]µm/g,"µm").replace(/‚Äì|â€“/g,"–");
  }

  // A filler upload is a patch. Resolve every row against the original
  // inventory before any replacement can change slice numbers or offsets.
  function patchFillers(input,inventory,view,state) {
    const lookup=new Map(inventory.map(item=>[item.values[5],item]));
    const fixed=new Map(view.fixed_fillers.map(f=>[f.instance,{...f}]));
    const used=new Set(view.cells.map(c=>c.instance));
    const replacements=new Map();
    const catalog=Object.keys(view.filler_catalog);
    let serial=1, changed=0;
    function resolve(value,id) {
      if (catalog.includes(value)) return value;
      const options=catalog.filter(m=>view.filler_catalog[m]===value || view.filler_codes[m]===value);
      if (options.length!==1) throw Error(id+" · Unknown or ambiguous filler "+value+". Use the full master name.");
      return options[0];
    }
    for (const r of input) {
      const name=r.instance_or_slice, item=lookup.get(name);
      if (!item) throw Error(name+" · Unknown instance or slice. Download the current filler list.");
      const [edge,offset,source,type,location,,master]=item.values;
      const moved=r.edge!==edge || !r.offset_um || Number(r.offset_um)!==offset;
      const place=typeof item.id==="number" && r.source==="Fixed";
      const release=r.source==="Auto estimate" && fixed.get(name)?.in_gap &&
        /^IO_FILLER_SPLIT_\d+$/.test(name) && !view.preview_gaps;
      if ((!place && !release && r.source!==source) || fillerLabel(r.location)!==location || (moved && !fixed.has(name)))
        throw Error(name+" · Source or location changed. Only fixed fillers can move.");
      const label=fillerLabel(r.type);
      const byType=label!==type ? resolve(label,name) : null;
      const byMaster=r.master!==master ? resolve(r.master,name) : null;
      if (byType && byMaster && byType!==byMaster) throw Error(name+" · Type and master disagree.");
      const target=byMaster || byType || master;
      if (release) {
        if (moved || target!==master) throw Error(name+" · Release a slice without moving or editing it.");
        fixed.delete(name);
        changed++;
        continue;
      }
      if (!place && !moved && target===master) continue;
      changed++;
      if (fixed.has(name)) {
        Object.assign(fixed.get(name),{master:target,side:r.edge,offset_um:r.offset_um});
      } else if (typeof item.id==="string") {
        replacements.set(name,target);
      } else {
        // Make just this estimate explicit, preserving its exact interval.
        const width=view.filler_widths[target], span=view.filler_widths[master];
        const count=Math.round(span/width);
        if (count<1 || fmt(count*width)!==span)
          throw Error(name+" · Choose a filler that fits the "+span+" µm span exactly.");
        for (let i=0;i<count;i++) {
          while (used.has("IO_FILLER_SPLIT_"+serial)) serial++;
          const instance="IO_FILLER_SPLIT_"+serial++;
          fixed.set(instance,{instance,side:edge,master:target,offset_um:String(fmt(offset+i*width)),
            in_gap:place ? "fixed" : "yes"});
        }
      }
    }
    if (!changed) return 0;
    state.fillers.fixed=[...fixed.values()];
    const chains=new Map();
    for (const c of view.cells) {
      if (c.kind!=="filler" || !c.filler_site) continue;
      if (!chains.has(c.filler_site)) chains.set(c.filler_site,[]);
      chains.get(c.filler_site).push(c);
    }
    for (const [key,chain] of chains) {
      if (!chain.some(c=>replacements.has(c.instance))) continue;
      chain.sort((a,b)=>along(a)-along(b));
      if (key.endsWith(":before")) chain.reverse();
      state.fillers[key]=chain.map(c=>replacements.get(c.instance) || c.master);
    }
    return changed;
  }

  return {download,downloadText,read,positions,reposition,patchFillers,fillerFields};
})();
