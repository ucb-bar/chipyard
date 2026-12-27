"""Check browser-side sheet exchange with an available JavaScript runtime."""
from pathlib import Path
import shutil
import subprocess

import pytest


RUNTIME = shutil.which("node") or shutil.which("gjs")
SCRIPT = Path(__file__).resolve().parents[1] / "web" / "sheet_csv.js"


@pytest.mark.skipif(not RUNTIME, reason="Requires Node.js or GJS")
def test_sheet_csv(tmp_path):
    test = tmp_path / "sheet.js"
    test.write_text(SCRIPT.read_text() + r'''
function assert(ok) { if (!ok) throw Error("assertion failed"); }
function rejects(fn) {
  try { fn(); } catch (e) { return; }
  throw Error("Expected rejection");
}
const read=text=>[...sheetCSV.read(text,["slot","after"],"slot")];
// Capture the file passed to the browser, including its encoding marker.
let downloaded;
globalThis.Blob=class { constructor(parts) { downloaded=parts.join(""); } };
globalThis.document={createElement:()=>({click(){}})};
globalThis.URL={createObjectURL:()=>""};
globalThis.setTimeout=()=>{};
sheetCSV.download("sheet.csv",[["slot","after"],["E1","20 µm, 5 µm"]]);
assert(downloaded.startsWith("\ufeffslot,after\r\n"));
assert(read(downloaded)[0].after==="20 µm, 5 µm");
sheetCSV.downloadText("masters.csv","name,rail\r\n");
assert(downloaded==="\ufeffname,rail\r\n");
const parsed=read('\ufeffafter,slot\r\n"20, 5",E1\r\n,E2\r\n');
assert(parsed[0].after==="20, 5" && parsed[1].after==="");
rejects(()=>read("slot,after\nN1,5\nN1,10"));
rejects(()=>read("slot,slot\nN1,5"));
rejects(()=>read('slot,after\nN1,"5'));
const rows=[{slot:"E1",side:"E"},{slot:"E2",side:"E",added:true,name:"signal",instance:"pad"}];
assert(sheetCSV.reposition(rows,new Map([["E2","E1"]]))[0].slot==="E2");
rejects(()=>sheetCSV.reposition(rows,new Map([["E1","E2"]])));
rejects(()=>sheetCSV.reposition(rows,new Map([["E2","E3"]])));

const fmt=n=>+n.toFixed(6), along=c=>c.box[0];
const view={filler_widths:{wide:6,small:2}, filler_catalog:{wide:"Wide 6 µm",small:"Small"},
  filler_codes:{wide:"6",small:"2"}, fixed_fillers:[], cells:[
    {kind:"filler",filler_site:"N1:before",instance:"first",master:"wide",box:[12]},
    {kind:"filler",filler_site:"N1:before",instance:"last",master:"small",box:[10]}]};
const inventory=[
  {id:1,values:["N",20,"Preview only","Wide 6 µm","20 – 26 µm","Preview filler #1","wide"]},
  {id:"first",values:["N",12,"Attached","Wide 6 µm","N1","first","wide"]}];
const [preview,attached]=inventory.map(({values})=>
  Object.fromEntries(sheetCSV.fillerFields.map((k,i)=>[k,String(values[i])])));
const patch=(...records)=>{
  const state={fillers:{}};
  sheetCSV.patchFillers(records,inventory,view,state);
  return state.fillers;
};
assert(!patch(preview,attached).fixed);
assert(!patch({...preview,type:"Wide 6 ¬µm",location:"20 ‚Äì 26 ¬µm"}).fixed);
assert(!patch({...preview,type:"Wide 6 Âµm",location:"20 â€“ 26 Âµm"}).fixed);
rejects(()=>patch({...preview,location:"20 ‚Äì 27 ¬µm"}));
const pinned=patch({...preview,source:"Fixed"}).fixed;
assert(pinned.length===1 && pinned[0].in_gap==="fixed");
const changed=patch({...preview,type:"Small"},{...attached,master:"small"});
assert(changed.fixed.map(r=>r.offset_um).join(",")==="20,22,24");
assert(changed.fixed.every(r=>r.in_gap==="yes"));
assert(changed["N1:before"].join(",")==="small,small");
rejects(()=>patch({...preview,offset_um:"21"}));
rejects(()=>patch({...attached,master:"bad"}));
const id=pinned[0].instance;
view.fixed_fillers=pinned;
inventory.push({id,values:["N",20,"Fixed","Wide 6 µm","Fixed offset",id,"wide"]});
const release={...preview,instance_or_slice:id,source:"Auto estimate",location:"Fixed offset"};
assert(patch(release).fixed.length===0);
rejects(()=>patch({...release,offset_um:"22"}));
rejects(()=>patch({...release,type:"Small"}));
view.preview_gaps=[{}];
rejects(()=>patch(release));
''')
    subprocess.run([RUNTIME, str(test)], check=True)
