"""Run wirebond UI checks without a Hammer project or a browser."""
from pathlib import Path
import shutil
import subprocess

import pytest


RUNTIME = shutil.which("node") or shutil.which("gjs")
SCRIPT = Path(__file__).resolve().parents[1] / "web" / "wirebond.js"


@pytest.fixture
def run_wirebond_js(tmp_path):
    if not RUNTIME:
        pytest.skip("Requires Node.js or GJS")
    # Leave DOMContentLoaded pending so tests can supply a synthetic plan.
    setup = r"""
const elements=new Map(), storage=new Map();
function element(id) {
  return {id,addEventListener(k,f){this[k]=f;},append(){},classList:{toggle(){}}};
}
const window=element("window"), notice=element("notice");
const document={...element("document"),createElement:element,querySelectorAll:()=>[notice],
  getElementById(id) {
    if (!elements.has(id)) elements.set(id,element(id));
    return elements.get(id);
  }};
const localStorage={
  getItem:key=>storage.get(key)??null,
  setItem:(key,value)=>storage.set(key,value),
  removeItem:key=>storage.delete(key)
};
class ResizeObserver {observe(){}}
function bindCanvasNavigation(){}
function setTimeout(){return 1;}
function clearTimeout(){}
function assert(ok){if (!ok) throw Error("Failed planner assertion: "+notice.textContent);}
"""

    def run(checks):
        script = tmp_path / "wirebond.js"
        script.write_text(setup + SCRIPT.read_text() + checks)
        subprocess.run([RUNTIME, str(script)], check=True)

    return run
