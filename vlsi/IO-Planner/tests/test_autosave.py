def test_recovery(run_wirebond_js):
    run_wirebond_js(r"""
const base={output:"out",source:"test",width:200,height:100,cells:[],assignments:{},pads:{},fillers:{}};
saved=edits(base);
assert(!autosave.read(base));
plan={...base,fillers:{fixed:[{instance:"F1"}]}};
autosave.commit("preview");
assert(storage.size===1);
assert(!autosave.read({...base,width:201}));
assert(!autosave.read({...base,pads:{N1:{name:"changed"}}}));
assert(autosave.read(base).applied.fillers.fixed[0].instance==="F1");

const sheet=$("pinSheet");
sheet.open=true;
let value="initial";
autosave.watch(sheet,()=>({value}));
value="changed";
sheet.input();
window.pagehide();
const record=autosave.read(base);
assert(record.panel.data.value==="changed" && record.applied.fillers.fixed.length===1);
sheet.open=false;
sheet.close();
assert(!autosave.read(base).panel);
saved=edits(plan);
autosave.commit("build");
assert(!storage.size);

saved=edits(base);
autosave.read(base);
autosave.commit("preview");
const key=[...storage.keys()][0];
storage.set(key,"another tab");
autosave.commit("preview");
assert(storage.get(key)==="another tab" && notice.textContent.includes("paused"));
""")
