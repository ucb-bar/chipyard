"""Check matching and die overlays with arbitrary library and instance names."""


def test_substring_wildcards(run_wirebond_js):
    run_wirebond_js(r"""
const pin="sys/io.bank[2]/gpio_08_rx";
for (const pattern of ["  Io.BaNk  ","[2]","*bank*gpio*?8*r?","**","o?08","gpio_??_rx"]) {
  const test=searchMatcher(pattern);
  assert(test(pin) && test(pin));
}
assert(!searchMatcher("io?bank[3]")(pin));
assert(!searchMatcher("gpio*sys")(pin));
assert(!searchMatcher("gpio_?_rx")(pin));
assert(!searchMatcher("io.bank")("ioxbank"));
assert(!searchMatcher("abc*bc")("abc"));
assert(searchMatcher("a.+(b)^{3}|$")("abc/a.+(b)^{3}|$"));
assert(searchMatcher("1?3")(123));
assert(!searchMatcher("*")(undefined));
""")


def test_search_groups_only_adjacent_hits(run_wirebond_js):
    run_wirebond_js(r"""
plan={height:200};
bands.push({cells:["a","b","c","d"].map(instance=>({instance})),
            vertical:false,x:10,y:180,run:{count:4,width:2.5,depth:20}},
           {first:1,vertical:true,x:0,y:5,run:{count:3,width:3,depth:9}});
assert(matchedSlices(new Set())==="");
assert(matchedSlices(new Set(["a","b","d",2,3]))===
       "M10 0h5v20h-5ZM17.5 0h2.5v20h-2.5ZM0 186h9v6h-9Z");
assert(matchedSlices(new Set(["1"]))==="");
""")
