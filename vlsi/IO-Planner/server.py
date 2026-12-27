#!/usr/bin/env python3
"""Serve Hammer IO Planner (web/, out/ and build/) uncached, with a small local API.

  python3 server.py --project path/to/project.yml          # plugin-selected editor
  python3 server.py --project path/to/project.yml --build  # headless export

Wirebond API (127.0.0.1 only):
  GET  /api/plan             saved pad plan, geometry and allowed swaps
  POST /api/supply-csv       convert a supply catalog to or from CSV without saving
  POST /api/preview          validate pad assignments and filler sequences without writing
  POST /api/build            validate, export and save assignments
  GET  /exports/<filename>   download one of the generated files

Flip-chip API (127.0.0.1 only):
  GET  /api/bumps            bump map for the floorplanner
  POST /api/bumps/save       moved bumps -> io-planner.bumps.edited_file (the original is never changed)
  POST /api/bumps/revert     drop the edited bump file
  GET  /api/padring          inline or edited edge order with every clamp listed
  POST /api/padring/generate a padring made from the bumps (tools/padring_from_bumps.py), writing nothing
  POST /api/preview          the ring io_ring.py would build from {"edges"}, writing nothing
  POST /api/build            build the ring from {"edges"}, save padring.yml (no routing)
  GET  /api/config           active project YAML
  POST /api/config           check and save the edited project, rebuild (no routing)
  GET  /api/hammer-settings  IO roles and design settings resolved through Hammer
  GET  /api/tech             library data for the viewer, read live (never written to disk)
  POST /api/route            run tools/route.py -> build/routes.json
  POST /api/route/cancel     stop a running route.py
  POST /api/route/settings   update io-planner.route keys (checked by route.py first), then route
"""
import argparse
import functools
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent     # the project root
TOOLS = HERE / "tools"
PROJECT_FILE: Path  # selected by --project in main()
IO_RING = TOOLS / "io_ring.py"
ROUTE = TOOLS / "route.py"
ROUTE_TIMEOUT = 600   # seconds; routing signals can take a while
MAX_BODY = 2 * 1024 * 1024


def padring_path() -> Path:
    """Where io_ring.py reads the padring from (io-planner.io.padring_file, else the default)."""
    sys.path.insert(0, str(TOOLS))
    try:
        import planner_tech
        import io_ring
        cfg = planner_tech.load_planner_config(PROJECT_FILE)
        return io_ring.padring_path(cfg, PROJECT_FILE)
    finally:
        sys.path.pop(0)


def original_bump_file(cfg: dict, get):
    """Identify the base bump assignments for the floorplanner."""
    import planner_tech
    if not get(cfg, "vlsi.inputs.bumps.assignments"):
        return None
    if cfg.get("vlsi.inputs.io_manifest", {}).get("pins"):
        return Path(cfg.get("_io-planner.io_source", "IO manifest")).name
    skipped = cfg.get(planner_tech.MISSING_CONFIGS_KEY) or []
    names = [str(x) for x in get(cfg, "io-planner.hammer_configs") or [] if str(x) not in skipped]
    return names[-1] if names else PROJECT_FILE.name


def check_bump_moves(orig: list, new, nx: int, ny: int) -> list:
    """Problems with a moved bump list: it must be the same bumps, in the same order, on
    distinct grid positions."""
    if not isinstance(new, list) or len(new) != len(orig):
        return [f"expected {len(orig)} bumps, got {len(new) if isinstance(new, list) else 'none'}"]
    problems, seen = [], {}
    for i, (a, b) in enumerate(zip(orig, new)):
        if not isinstance(b, dict) or str(b.get("name")) != str(a.get("name")):
            problems.append(f"bump {i + 1}: expected {a.get('name')}, got {b.get('name') if isinstance(b, dict) else b}")
            continue
        x, y = b.get("x"), b.get("y")
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (x, y)) or not (1 <= x <= nx and 1 <= y <= ny):
            problems.append(f"{a.get('name')}: position {x}, {y} is outside the {nx} x {ny} grid")
            continue
        if (x, y) in seen:
            problems.append(f"{a.get('name')} and {seen[(x, y)]} are both at {x}, {y}")
        seen[(x, y)] = a.get("name")
    return problems[:20]


def replace_route_block(text: str, block: dict) -> str:
    """io-planner.yml text with its top-level io-planner.route block rewritten from block (one key per
    line, short values in flow style); every other line is left exactly as it was. Appends
    the block if the file has none."""
    import re
    import yaml

    def val(v) -> str:
        return yaml.safe_dump(v, default_flow_style=True, width=10 ** 6).strip().removesuffix("...").strip()
    new = ["io-planner.route:"]
    for k, v in block.items():
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):   # net_classes: one item per class
            new.append(f"  {k}:")
            for x in v:
                new += [("  - " if i == 0 else "    ") + f"{kk}: {val(vv)}" for i, (kk, vv) in enumerate(x.items())]
        else:
            new.append(f"  {k}: {val(v)}")
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(r"io-planner\.route\s*:\s*(#.*)?$", l)), None)
    if start is None:
        return text.rstrip("\n") + "\n\n" + "\n".join(new) + "\n"
    end = start + 1
    while end < len(lines) and (lines[end].startswith((" ", "\t")) or not lines[end].strip()):
        end += 1
    while end > start + 1 and not lines[end - 1].strip():   # keep the blank lines after the block
        end -= 1
    return "\n".join(lines[:start] + new + lines[end:]) + "\n"


def drc_min_width(layer: str):
    """The layer's min_width from build/drc.yml (tools/parse_rules.py's output), matching the
    full layer name case-insensitively, or None when drc.yml is
    missing, unreadable or has no number for that layer."""
    import yaml
    try:
        doc = yaml.safe_load((HERE / "build" / "drc.yml").read_text()) or {}
    except (OSError, yaml.YAMLError):
        return None
    rules = doc.get("rules") if isinstance(doc, dict) else None
    if not isinstance(rules, dict):
        return None
    want = str(layer or "").strip().upper()
    for name, entries in rules.items():
        if str(name).upper() != want:
            continue
        for e in entries if isinstance(entries, list) else [entries]:
            rule = e.get("rule", e) if isinstance(e, dict) else None
            if isinstance(rule, dict) and "min_width" in rule:
                try:
                    v = float(rule["min_width"])
                except (TypeError, ValueError):
                    return None
                return v if v > 0 else None
    return None


def pdk_route_layer():
    """io-planner.route.layer as io-planner.yml and its Hammer plugin give it, or None if they can't be read."""
    sys.path.insert(0, str(TOOLS))
    try:
        import planner_tech
        return planner_tech.config_opt(planner_tech.load_planner_config(PROJECT_FILE), "io-planner.route.layer")
    except Exception:
        return None
    finally:
        sys.path.pop(0)


def check_strap_width(route_block) -> str:
    """An error message when io-planner.route.strap_width or signal_width is a number under its
    layer's drc.yml min width, else "". ("min" and "pin" aren't checked here: route.py picks
    those widths.) The layer is the block's own, else the Hammer plugin's."""
    if not isinstance(route_block, dict):
        return ""
    layer = str(route_block.get("layer") or pdk_route_layer() or "").strip()
    if not layer:
        return ""
    min_w = drc_min_width(layer)
    if min_w is None:
        return ""
    widths = [(f"io-planner.route.{key}", route_block.get(key)) for key in ("strap_width", "signal_width")]
    classes = route_block.get("net_classes")
    if isinstance(classes, list):
        widths += [(f"net class {c.get('name')}", c.get("width")) for c in classes if isinstance(c, dict)]
    for what, w in widths:
        if isinstance(w, (int, float)) and not isinstance(w, bool) and w < min_w:
            return f"{what}: {w} um is under {layer}'s min width of {min_w} um (build/drc.yml)"
    return ""


def run_io_ring(*extra: str) -> subprocess.CompletedProcess:
    if "--config" not in extra:
        extra = ("--config", str(PROJECT_FILE), *extra)
    return subprocess.run([sys.executable, str(IO_RING), *extra], cwd=HERE,
                          capture_output=True, text=True, timeout=120)


# route.py runs started from the page, so Cancel can stop them (the server is threaded: the
# cancel request is handled while the route request is still waiting).
ROUTE_RUNS = set()
ROUTE_RUNS_LOCK = threading.Lock()


class Cancelled(Exception):
    pass


def route_proc(args):
    """Run route.py with args; (returncode, output). Raises Cancelled if Cancel stopped it,
    subprocess.TimeoutExpired if it ran past ROUTE_TIMEOUT. An interrupted run writes nothing,
    so the last routes.json stays as it was."""
    if "--config" not in args:
        args = ["--config", str(PROJECT_FILE), *args]
    p = subprocess.Popen([sys.executable, str(ROUTE)] + args, cwd=HERE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    p.cancelled = False
    with ROUTE_RUNS_LOCK:
        ROUTE_RUNS.add(p)
    try:
        out, _ = p.communicate(timeout=ROUTE_TIMEOUT)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise
    finally:
        with ROUTE_RUNS_LOCK:
            ROUTE_RUNS.discard(p)
    if p.cancelled:
        raise Cancelled()
    return p.returncode, out


def cancel_routes() -> int:
    """Stop every route.py run in progress; how many there were."""
    with ROUTE_RUNS_LOCK:
        runs = list(ROUTE_RUNS)
    for p in runs:
        p.cancelled = True
        p.kill()
    return len(runs)


# Saves (padring, bumps, io-planner.yml) only rebuild the ring: routing can take minutes, so it
# runs only from the IO Router's Route button (or its Routing panel), which shows the old
# routes.json as out of date until then.
NOT_ROUTED = "Not routed: press Route in the IO Router to update the routes."


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Expires", "0")
        super().end_headers()

    def send_json(self, status: int, data: dict):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] == "/api/config":
            try:
                body = PROJECT_FILE.read_bytes()
            except OSError as exc:
                return self.send_error(404, str(exc))
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.split("?")[0] == "/api/padring":
            return self.get_padring()
        if self.path.split("?")[0] == "/api/hammer-settings":
            return self.get_hammer_settings()
        if self.path.split("?")[0] == "/api/tech":
            return self.get_tech()
        if self.path.split("?")[0] == "/api/bumps":
            return self.get_bumps()
        if self.path.split("?")[0] in ("/", "/index.html"):   # the pages live in web/
            self.send_response(302)
            self.send_header("Location", "/web/index.html")
            self.end_headers()
            return
        return super().do_GET()

    def do_POST(self):
        if self.path.split("?")[0] == "/api/build":
            return self.build()
        if self.path.split("?")[0] == "/api/preview":
            return self.preview()
        if self.path.split("?")[0] == "/api/bumps/save":
            return self.save_bumps()
        if self.path.split("?")[0] == "/api/bumps/revert":
            return self.revert_bumps()
        if self.path.split("?")[0] == "/api/padring/generate":
            return self.generate_padring()
        if self.path.split("?")[0] == "/api/route":
            return self.route()
        if self.path.split("?")[0] == "/api/route/cancel":
            return self.send_json(200, {"ok": True, "stopped": cancel_routes()})
        if self.path.split("?")[0] == "/api/route/settings":
            return self.route_settings()
        if self.path.split("?")[0] == "/api/config":
            return self.save_config()
        self.send_json(404, {"ok": False, "output": "unknown API path"})

    def get_bumps(self):
        sys.path.insert(0, str(TOOLS))
        try:
            import planner_tech
            cfg = planner_tech.load_planner_config(PROJECT_FILE)
            from io_planner import FlipChipPlanner
            data = FlipChipPlanner(cfg).bump_map()
            orig = planner_tech.load_planner_config(PROJECT_FILE, edited_bumps=False)
            data["original"] = original_bump_file(orig, planner_tech.config_opt)
            data["edited"] = cfg.get(planner_tech.EDITED_BUMPS_KEY)   # None: the original bumps
            if data["edited"]:
                before = planner_tech.config_opt(orig, "vlsi.inputs.bumps.assignments") or []
                data["moved"] = sum((a.get("x"), a.get("y")) != (b["x"], b["y"]) for a, b in zip(before, data["bumps"]))
            self.send_json(200, data)
        except Exception as e:
            self.send_json(500, {"ok": False, "output": f"{type(e).__name__}: {e}"})
        finally:
            sys.path.pop(0)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            self.send_json(400, {"ok": False, "output": "empty or too large request"})
            return None
        return json.loads(self.rfile.read(n))

    def save_bumps(self):
        sys.path.insert(0, str(TOOLS))
        try:
            import planner_tech
            import yaml
            body = self.read_json()
            if body is None:
                return
            cfg_path = PROJECT_FILE
            own = yaml.safe_load(cfg_path.read_text()) or {}
            orig_cfg = planner_tech.load_planner_config(cfg_path, edited_bumps=False)
            get = planner_tech.config_opt
            src = original_bump_file(orig_cfg, get)
            if src is None:   # the bumps under the moved ones are gone, so the moved ones are all there is
                orig_cfg = planner_tech.load_planner_config(cfg_path)
            orig = get(orig_cfg, "vlsi.inputs.bumps.assignments") or []
            new = body.get("bumps")
            problems = check_bump_moves(orig, new, int(get(orig_cfg, "vlsi.inputs.bumps.x")), int(get(orig_cfg, "vlsi.inputs.bumps.y")))
            if problems:
                return self.send_json(200, {"ok": False, "output": "Not saved:\n" + "\n".join(problems)})
            edited = planner_tech.edited_bumps_path(own, cfg_path)
            moved = sum((a["x"], a["y"]) != (b["x"], b["y"]) for a, b in zip(orig, new))
            if src is None and not moved:
                note = "No bumps moved."
            elif not moved:   # same as the original: no edited file needed
                if edited.exists():
                    edited.unlink()
                note = f"No bumps moved from {src}: using it as is (no {edited.name})."
            else:
                lines = [f"# Bump assignments edited in the IO Floorplanner: {src} with {moved} bump(s) moved.",
                         f"# Written by server.py (Save Bumps). {src} itself is not changed; while this file",
                         "# exists Hammer IO Planner uses it instead. Delete it (or press Revert Bumps) to go back."]
                if src is None:
                    lines = ["# Bump assignments edited in the IO Floorplanner, written by server.py (Save Bumps).",
                             "# The file they were first made from is gone, so this is the only copy."]
                lines.append("vlsi.inputs.bumps.assignments:")
                for a, b in zip(orig, new):
                    entry = dict(a)            # every key as in the original, in the same order
                    entry["x"], entry["y"] = b["x"], b["y"]
                    lines.append("- " + yaml.safe_dump(entry, default_flow_style=True, sort_keys=False, width=10 ** 6).strip())
                edited.parent.mkdir(parents=True, exist_ok=True)
                tmp = edited.with_name("." + edited.name + ".tmp")
                tmp.write_text("\n".join(lines) + "\n")
                os.replace(tmp, edited)
                note = f"Saved {moved} moved bump(s) to {edited.parent.name}/{edited.name}" + (f" ({src} not changed)." if src else ".")
            r = run_io_ring()
            out = r.stdout + r.stderr
            if r.returncode:
                note += "\nio_ring.py failed, so io-design.yml was NOT updated:\n" + out
            else:
                note += "\n" + out + NOT_ROUTED
            self.send_json(200, {"ok": True, "moved": moved, "file": edited.name if moved else None, "output": note})
        except subprocess.TimeoutExpired:
            self.send_json(500, {"ok": False, "output": "io_ring.py took too long"})
        except Exception as e:
            self.send_json(500, {"ok": False, "output": f"{type(e).__name__}: {e}"})
        finally:
            sys.path.pop(0)

    def save_config(self):
        """Check a sibling copy of the active project before saving it and rebuilding the ring."""
        try:
            body = self.read_json()
            if body is None:
                return
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                return self.send_json(400, {"ok": False, "output": "no project YAML text"})
            import yaml
            try:
                doc = yaml.safe_load(text)
            except yaml.YAMLError as e:
                return self.send_json(200, {"ok": False, "output": f"Not saved: invalid project YAML ({e})"})
            err = check_strap_width(doc.get("io-planner.route") if isinstance(doc, dict) else None)
            if err:
                return self.send_json(200, {"ok": False, "output": "Not saved: " + err})
            target = PROJECT_FILE
            fd, tmp = tempfile.mkstemp(prefix=".io-planner_", suffix=".yml", dir=PROJECT_FILE.parent)
            os.close(fd)
            try:
                Path(tmp).write_text(text)
                r = run_io_ring("--config", tmp, "--dry-run")
                if r.returncode:
                    out = (r.stdout + r.stderr).replace(Path(tmp).name, target.name)
                    return self.send_json(200, {"ok": False, "output": "Not saved:\n" + out})
                os.replace(tmp, target)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            r = run_io_ring()
            out = f"Saved {target.name}.\n" + r.stdout + r.stderr
            if r.returncode == 0:
                out += NOT_ROUTED
            self.send_json(200, {"ok": r.returncode == 0, "output": out})
        except subprocess.TimeoutExpired:
            self.send_json(500, {"ok": False, "output": "io_ring.py took too long"})
        except Exception as e:
            self.send_json(500, {"ok": False, "output": f"{type(e).__name__}: {e}"})

    def route_settings(self):
        """Change io-planner.route keys from the Routing panel, then route."""
        try:
            body = self.read_json()
            if body is None:
                return
            new = body.get("settings")
            allowed = {"strap_width": ("min", "pin"), "spacing": ("rule",), "layer": None, "strap_align": ("edge", "center"),
                       "signals": None, "signal_width": ("min",), "min_segment": (), "pin_run": (), "bump_strap_width": (),
                       "net_classes": None, "engine": ("grid", "topo")}
            if not isinstance(new, dict) or not new or set(new) - set(allowed):
                return self.send_json(400, {"ok": False, "output": f"settings may only set {', '.join(allowed)}"})
            for k, v in new.items():
                words = allowed[k]
                if k == "layer":
                    ok = isinstance(v, str) and v.strip() and " " not in v.strip()
                elif k == "strap_align":
                    ok = v in words
                elif k == "signals":
                    ok = isinstance(v, bool)
                elif k == "engine":
                    ok = v in words
                elif k == "net_classes":
                    ok = isinstance(v, list) and all(
                        isinstance(c, dict) and set(c) <= {"name", "width", "nets"} and isinstance(c.get("name"), str)
                        and (c.get("width") == "min" or (isinstance(c.get("width"), (int, float))
                                                         and not isinstance(c.get("width"), bool) and c["width"] > 0))
                        and isinstance(c.get("nets"), list) and all(isinstance(n, str) for n in c["nets"])
                        for c in v)
                else:
                    ok = (isinstance(v, str) and v in words) or (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0)
                if not ok:
                    return self.send_json(200, {"ok": False, "output": f"{k}: not a valid value ({v!r})"})
            import yaml
            target = PROJECT_FILE
            text = target.read_text()
            route_block = (yaml.safe_load(text) or {}).get("io-planner.route") or {}
            merged = dict(route_block, **new)
            err = check_strap_width(merged)
            if err:
                return self.send_json(200, {"ok": False, "output": "Not saved: " + err})
            changed = merged != route_block
            if changed:
                text = replace_route_block(text, merged)
                fd, tmp = tempfile.mkstemp(prefix=".io-planner_", suffix=".yml", dir=PROJECT_FILE.parent)
                os.close(fd)
                out_tmp = Path(tmp).with_suffix(".routes.json")
                try:
                    Path(tmp).write_text(text)
                    code, out = route_proc(["--config", tmp, "--out", str(out_tmp)])
                    if code:
                        out = out.replace(Path(tmp).name, target.name)
                        return self.send_json(200, {"ok": False, "output": "Not saved: " + out.strip()})
                    os.replace(tmp, target)
                finally:
                    for f in (tmp, out_tmp):
                        if os.path.exists(f):
                            os.remove(f)
            code, out = route_proc([])
            self.send_json(200, {"ok": code == 0, "changed": changed, "output": out.strip()})
        except subprocess.TimeoutExpired:
            self.send_json(500, {"ok": False, "output": "route.py took too long"})
        except Cancelled:
            self.send_json(200, {"ok": False, "cancelled": True, "changed": False, "output": "Routing cancelled"})
        except Exception as e:
            self.send_json(500, {"ok": False, "output": f"{type(e).__name__}: {e}"})

    def route(self):
        """Run tools/route.py now (the viewer's Route button)."""
        try:
            code, out = route_proc([])
            self.send_json(200, {"ok": code == 0, "output": out.strip()})
        except subprocess.TimeoutExpired:
            self.send_json(500, {"ok": False, "output": "route.py took too long"})
        except Cancelled:
            self.send_json(200, {"ok": False, "cancelled": True, "output": "Routing cancelled"})

    def revert_bumps(self):
        sys.path.insert(0, str(TOOLS))
        try:
            import planner_tech
            import yaml
            cfg_path = PROJECT_FILE
            edited = planner_tech.edited_bumps_path(yaml.safe_load(cfg_path.read_text()) or {}, cfg_path)
            src = original_bump_file(planner_tech.load_planner_config(cfg_path, edited_bumps=False), planner_tech.config_opt)
            had = edited.exists()
            if had and src is None:   # deleting them would leave no bumps at all
                return self.send_json(200, {"ok": False, "output": f"Not reverted: there are no other bumps to go back to, so {edited.name} is kept."})
            if had:
                edited.unlink()
            r = run_io_ring()
            note = (f"Deleted {edited.parent.name}/{edited.name}: back to {src}." if had else f"Already using {src or 'no bumps'}.") + "\n" + r.stdout + r.stderr
            if r.returncode == 0:
                note += NOT_ROUTED
            self.send_json(200, {"ok": True, "output": note})
        except Exception as e:
            self.send_json(500, {"ok": False, "output": f"{type(e).__name__}: {e}"})
        finally:
            sys.path.pop(0)

    def get_hammer_settings(self):
        sys.path.insert(0, str(TOOLS))
        try:
            import planner_tech
            cfg = planner_tech.load_planner_config(PROJECT_FILE)
            self.send_json(200, planner_tech.viewer_settings(cfg))
        except Exception as exc:
            self.send_json(400, {"error": str(exc)})
        finally:
            sys.path.pop(0)

    def get_tech(self):
        sys.path.insert(0, str(TOOLS))
        try:
            import planner_tech
            from io_planner import FlipChipPlanner
            data = FlipChipPlanner(planner_tech.load_planner_config(PROJECT_FILE)).geometry(PROJECT_FILE.parent)
            self.send_json(200, data)
        except Exception as e:   # PlannerError and anything else: tell the page, don't crash
            self.send_json(500, {"ok": False, "output": f"{e}"})
        finally:
            sys.path.pop(0)

    def get_padring(self):
        try:
            sys.path.insert(0, str(TOOLS))
            try:
                import planner_tech
                import io_ring
                cfg = planner_tech.load_planner_config(PROJECT_FILE)
                io_ring.load_cells(cfg)   # the PDK's cells and clamp_interval
            finally:
                sys.path.pop(0)
            path = io_ring.padring_path(cfg, PROJECT_FILE)
            data, source = io_ring.read_padring(cfg, PROJECT_FILE)
            edges = {e: [str(x) for x in (data.get(e) or [])] for e in ("left", "top", "right")}
            if data.get("bottom"):   # a four-sided ring (the bottom edge is optional)
                edges["bottom"] = [str(x) for x in data["bottom"]]
            # Older files leave some clamps to io_ring.py's clamp_interval. List them all, so each is a
            # cell on the page; it saves them back with clamp_interval 0, which builds the same ring.
            # A file with mistakes in it is shown as it is, for the page to point them out.
            spaces = {t: Decimal(str(v)) for t, v in (planner_tech.config_opt(cfg, "io-planner.io.spaces") or {}).items()}
            if not io_ring.check_padring({**data, **edges}, spaces):
                ci = data.get("clamp_interval")
                edges = io_ring.list_clamps(edges, io_ring.CLAMP_INTERVAL if ci is None else ci, spaces)
            self.send_json(200, {"ok": True, "source": source, "file": path.name, "edges": edges})
        except Exception as e:   # report, don't crash the server
            self.send_json(500, {"ok": False, "output": f"{type(e).__name__}: {e}"})

    def generate_padring(self):
        """A padring made from the bump names and positions, for the page to show and then save
        through /api/build (which only replaces padring.yml if io_ring.py accepts the ring).
        The body may hold the page's {"bumps"}, so moves that aren't saved yet count too."""
        sys.path.insert(0, str(TOOLS))
        try:
            import planner_tech
            import padring_from_bumps
            body = self.read_json()
            if body is None:
                return
            cfg = planner_tech.load_planner_config(PROJECT_FILE)
            get = planner_tech.config_opt
            if body.get("bumps") is not None:
                saved = get(cfg, "vlsi.inputs.bumps.assignments") or []
                problems = check_bump_moves(saved, body["bumps"], int(get(cfg, "vlsi.inputs.bumps.x")), int(get(cfg, "vlsi.inputs.bumps.y")))
                if problems:
                    return self.send_json(200, {"ok": False, "output": "The bumps on the page don't match the saved ones:\n" + "\n".join(problems)})
                cfg["vlsi.inputs.bumps.assignments"] = [{**a, "x": b["x"], "y": b["y"]} for a, b in zip(saved, body["bumps"])]
            edges, notes = padring_from_bumps.generate(cfg)
            self.send_json(200, {"ok": True, "edges": edges, "output": "\n".join(notes)})
        except Exception as e:   # PlannerError and anything else: tell the page, don't crash
            self.send_json(500, {"ok": False, "output": f"{e}"})
        finally:
            sys.path.pop(0)

    def read_edges(self):
        """The {"edges": {...}, "clamp_interval": n} request body as (edges, n), or None after sending an error."""
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            self.send_json(400, {"ok": False, "output": "empty or too large request"})
            return None
        body = json.loads(self.rfile.read(n))
        edges, ci = body.get("edges"), body.get("clamp_interval")
        if ci is not None and (not isinstance(ci, int) or isinstance(ci, bool)):
            self.send_json(400, {"ok": False, "output": "clamp_interval must be a whole number"})
            return None
        if not isinstance(edges, dict) or not all(
                isinstance(v, list) and all(isinstance(x, str) for x in v) for v in edges.values()):
            self.send_json(400, {"ok": False, "output": "edges must map each edge to a list of text"})
            return None
        return edges, ci

    def preview(self):
        try:
            req = self.read_edges()
            if req is None:
                return
            edges, ci = req
            sys.path.insert(0, str(TOOLS))
            try:
                import io_ring
            finally:
                sys.path.pop(0)
            with tempfile.TemporaryDirectory() as tmp:
                sig, out = Path(tmp) / "padring.yml", Path(tmp) / "expanded.json"
                io_ring.write_padring({e: edges.get(e, []) for e in io_ring.RING_EDGES}, sig, ci)
                r = run_io_ring("--padring", str(sig), "--dry-run", "--expanded-json", str(out))
                if r.returncode:
                    return self.send_json(200, {"ok": False, "output": (r.stdout + r.stderr).replace(str(sig), "the list")})
                self.send_json(200, {"ok": True, "edges": json.loads(out.read_text())})
        except subprocess.TimeoutExpired:
            self.send_json(500, {"ok": False, "output": "io_ring.py took too long"})
        except Exception as e:
            self.send_json(500, {"ok": False, "output": f"{type(e).__name__}: {e}"})

    def build(self):
        try:
            req = self.read_edges()
            if req is None:
                return
            edges, ci = req
            sys.path.insert(0, str(TOOLS))
            try:
                import io_ring
            finally:
                sys.path.pop(0)
            path = padring_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            # Try the new lists first; only keep them if io_ring.py accepts them.
            fd, tmp = tempfile.mkstemp(prefix=".padring_", suffix=".yml", dir=path.parent)
            os.close(fd)
            try:
                io_ring.write_padring({e: edges.get(e, []) for e in io_ring.RING_EDGES}, Path(tmp), ci)
                r = run_io_ring("--padring", tmp)
                output = (r.stdout + r.stderr).replace(Path(tmp).name, path.name)
                if r.returncode:
                    return self.send_json(200, {"ok": False, "output": output})
                os.replace(tmp, path)
                output += NOT_ROUTED
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            self.send_json(200, {"ok": True, "file": path.name, "output": output})
        except subprocess.TimeoutExpired:
            self.send_json(500, {"ok": False, "output": "io_ring.py took too long"})
        except Exception as e:
            self.send_json(500, {"ok": False, "output": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt, *args):   # keep the terminal quiet except for the API
        # args[0] is the request line for normal requests, but a number for error reports
        # (send_error logs "code %d, message %s"), so don't assume it's text.
        if args and "/api/" in str(args[0]):
            super().log_message(fmt, *args)

    def log_error(self, fmt, *args):     # e.g. a missing favicon.ico: not worth printing
        pass


class WirebondHandler(Handler):
    """Serve only the wirebond editor and its project's exports, never the flip-chip APIs."""

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/plan":
            return self.plan()
        if path == "/":
            self.path = "/web/wirebond.html"
        elif path.startswith("/exports/") and path[9:] in self.server.export_names:
            self.path = "/" + (self.server.project.output / path[9:]).relative_to(HERE).as_posix()
        elif path not in ("/web/wirebond.html", "/web/wirebond.js", "/web/wirebond.css", "/web/navigation.js",
                         "/web/pin_sheet.js", "/web/sheet_csv.js"):
            return self.send_error(404)
        return http.server.SimpleHTTPRequestHandler.do_GET(self)

    def do_HEAD(self):
        self.send_error(405)

    def do_POST(self):
        if self.path not in ("/api/preview", "/api/build", "/api/supply-csv"):
            return self.send_error(404)
        if self.headers.get_content_type() != "application/json":
            return self.send_json(415, {"error": "Expected application/json"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BODY:
                raise ValueError
            body = json.loads(self.rfile.read(size))
        except ValueError:
            return self.send_json(400, {"error": "Expected a JSON object"})
        if self.path == "/api/supply-csv":
            from supply_csv import export_masters, import_masters
            if not isinstance(body, dict) or not isinstance(body.get("masters"), list):
                return self.send_json(400, {"error": "Expected a list of supply masters"})
            adapter = self.server.project.adapter
            try:
                if "csv" in body:
                    rows = import_masters(adapter, body["csv"], body["masters"])
                    return self.send_json(200, {"entries": rows})
                return self.send_json(200, {"csv": export_masters(adapter, body["masters"])})
            except ValueError as exc:
                return self.send_json(400, {"error": str(exc)})
        if not isinstance(body, dict) or not isinstance(body.get("assignments"), dict):
            return self.send_json(400, {"error": "Missing assignments"})
        self.plan(body["assignments"], self.path == "/api/build", body.get("fillers"), body.get("pads"),
                  body.get("supply_request"), body.get("master_edits"))

    def plan(self, assignments=None, build=False, fillers=None, pads=None, supply_request=None, master_edits=None):
        try:
            view = self.server.project.evaluate(assignments, build, fillers, pads, supply_request, master_edits)
            if build:
                self.server.export_names = view["files"]
            self.send_json(200, view)
        except (ValueError, OSError) as exc:
            self.send_json(400, {"error": str(exc)})


def main():
    global PROJECT_FILE
    p = argparse.ArgumentParser(description="Hammer IO Planner")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--io-manifest", type=Path, help="Override the project with an elaborated *.io.hammer.json")
    p.add_argument("--par-dir", type=Path, help="Innovus run directory for the read-only macro overlay")
    p.add_argument("--project", type=Path, required=True, help="Hammer project YAML. The technology selects the editor.")
    p.add_argument("--build", action="store_true", help="Export the selected project and exit")
    args = p.parse_args()
    if args.io_manifest:
        os.environ["HAMMER_IO_MANIFEST"] = str(args.io_manifest.resolve())
    PROJECT_FILE = args.project.resolve()
    project = None
    sys.path.insert(0, str(TOOLS))
    from planner_tech import PlannerError, load_planner_config
    from io_planner import open_planner, WirebondPlanner
    import yaml
    try:
        planner = open_planner(load_planner_config(PROJECT_FILE, edited_bumps=False))
        if isinstance(planner, WirebondPlanner):
            from wirebond import Project
            project = Project(PROJECT_FILE, par_dir=args.par_dir, planner=planner)
            view = project.evaluate(build=args.build)
        elif args.build:
            result = run_io_ring()
            print(result.stdout, end="")
            print(result.stderr, end="", file=sys.stderr)
            return result.returncode
    except (PlannerError, OSError, ValueError, KeyError, ImportError, yaml.YAMLError) as exc:
        p.error(str(exc))
    if project and args.build:
        if view["design_warning"]:
            print("Draft only: " + view["design_warning"], file=sys.stderr)
        print(f"{len(view['cells'])} cells, {view['signals']} signals")
        for name in view["files"]:
            print(project.output / name)
        return
    handler = functools.partial(WirebondHandler if project else Handler, directory=str(HERE))
    with http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler) as httpd:
        httpd.project = project
        if project:
            httpd.export_names = view["files"]
        print(f"Serving Hammer IO Planner at http://localhost:{args.port}/  (no caching; Ctrl-C to stop)")
        httpd.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
