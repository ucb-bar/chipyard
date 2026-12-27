def test_catalog_drives_replacements(run_wirebond_js):
    run_wirebond_js(r"""
class Option {
  constructor(text,value) {this.text=text; this.value=value;}
}
const picker=$("fillerType");
picker.replaceChildren=()=>{picker.options=[];};
picker.add=option=>picker.options.push(option);
$("changeFiller").showModal=()=>{};
plan={
  filler_catalog:{slim:"Slim",alt:"Variant",odd:"Odd",wide:"Wide",large:"Large"},
  filler_widths:{wide:7.5,slim:2.5,alt:7.5,large:15,odd:4}
};
let choices=fillerChoices([{master:"wide"}],7.5);
chooseFiller(choices,"",false);
assert(picker.options.length===5 && picker.value==="wide");
assert($("applyType").disabled);
const byMaster=master=>picker.options.find(o=>o.value===master);
assert(byMaster("large").disabled && byMaster("odd").disabled);
assert(byMaster("slim").text==="3 × Slim");
assert(byMaster("alt").text==="1 × Variant" && !byMaster("alt").disabled);
picker.value="alt";
picker.onchange();
assert(!$("applyType").disabled && $("fillerMaster").textContent==="alt");
let applied;
replaceSlices=(master,count)=>{applied={master,count};};
$("changeFiller").close=()=>{};
$("applyType").onclick();
assert(applied.master==="alt" && applied.count===1);

// A preview can be placed as-is, even without a change in type.
chooseFiller(choices,"",true);
assert(picker.value==="wide" && !$("applyType").disabled);
$("applyType").onclick();
assert(applied.master==="wide" && applied.count===1);

// A group can be consolidated into either matching master.
choices=fillerChoices(Array(3).fill({master:"slim"}),7.5);
assert(choices.filter(c=>c.count===1).length===2);
assert(choices.find(c=>c.current).master==="slim");
""")
