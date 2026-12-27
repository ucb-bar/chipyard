"""Check the wirebond overlay, edge zoom and ruler in die coordinates."""


def test_ring_overlay(run_wirebond_js):
    run_wirebond_js(r"""
plan={width:500, height:400, core:[52,60,440,349], cells:[], macros:[]};
drawPowerRing();
assert($("ringPanel").hidden);
plan.power_ring={layer:"test", width:13, spacing:3, offset:5,
  tracks:[
    {role:"power",net:"VP",outer:[25,25,475,380],inner:[38,38,462,367]},
    {role:"ground",net:"VG",outer:[41,41,459,364],inner:[54,54,446,351]}
  ], edges:{N:{margin:51,depth:15,clearance:2},W:{margin:52,depth:20,clearance:-2}}};
const paths=[],buttons=[];
let group;
document.createElementNS=(_,tag)=>{
  const node={style:{},setAttribute(k,v){this[k]=v;},append(p){paths.push(p);}};
  if (tag==="g") group=node;
  return node;
};
$("ringNets").replaceChildren=$("ringEdges").replaceChildren=()=>{};
$("ringEdges").insertRow=()=>({insertCell:()=>({append:b=>buttons.push(b)})});
drawPowerRing();
assert(!$("ringPanel").hidden && $("ringWarning").textContent.includes("overlap"));
assert(paths.length===2 && paths[0].d==="M25 20H475V375H25ZM38 33H462V362H38Z");
assert(group.style.display==="none");
viewFrame=1;
buttons[0].onclick();
assert(group.style.display==="" && box[1]+box[3]/2===50);
buttons[1].onclick();
assert(box[0]+box[2]/2===53);
// At 10 px/µm the pointer is 2 px away from the ring's inner edge.
box=[0,0,100,100];
die.getBoundingClientRect=()=>({left:0,top:0,width:1000,height:1000});
const pointer={clientX:542,clientY:800};
assert(rulerPoint(pointer)[0]===54);
$("showRing").checked=false;
$("showRing").onchange();
assert(group.style.display==="none" && rulerPoint(pointer)[0]===54.2);
""")
