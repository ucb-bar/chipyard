# Hammer IO Planner

Plan an IO ring in the browser or generate placement files from the command line.
Both editors use Hammer's `vlsi.core.technology` to select the installed
plugin. The server loads its defaults and types into a Hammer database, then
applies the project configs and resolves file references. Hammer IO Planner keeps design
choices and edits. ChipTop supplies its IO manifest, and Hammer supplies the
floorplan and library paths.

The directory is `vlsi/IO-Planner/`. Planner-specific YAML keys use the
lowercase prefix `io-planner.`, including `io-planner.hammer_configs` and
`io-planner.wirebond`. Update any custom project files and saved paths in
`IO_PROJECT`, `IO_DESIGN` or `technology.sky130.io_design` accordingly.

## Shipped designs

Each file in `design/` contains the planner inputs for one design. Choose a
project explicitly to use its pinout. With no `IO_PROJECT` override, Make
uses `TECH_CONF` and starts a new design from the elaborated pins.

| Planner project | Contents | Dependency |
|---|---|---|
| [sky130-caravel.yml](design/sky130-caravel.yml) | 63 fixed pad sites, supply masters, fillers and taps | `example-sky130-cadence.yml` (3588 × 5188 µm) |
| [sky130-larger.yml](design/sky130-larger.yml) | 166 pads in spread order, supply masters, fillers and taps | `example-sky130-larger-cadence.yml` (10000 × 25000 µm) |

For SKY130, run one of the following from `vlsi/`. Use the same `CONFIG`,
`TECH_CONF` and `IO_PROJECT` when running `par` after **Save and build**.

```bash
make CONFIG=Sky130ShuttleConfig TECH_CONF=example-sky130-cadence.yml IO_PROJECT=IO-Planner/design/sky130-caravel.yml io-planner
make CONFIG=Sky130ShuttleConfig TECH_CONF=example-sky130-larger-cadence.yml IO_PROJECT=IO-Planner/design/sky130-larger.yml io-planner
```

Both projects read the die dimensions and core margins from the selected
Hammer configuration. Each checks its expected size with `die_um` and
binds sites to the elaborated pins. The supply catalog in each project
uses that design's rail names. The pin sheet generates the CSV template
on demand. Saved edits go to `design/<project>.slots.yml` and published
outputs go to `out/<project>/`.

## Canvas navigation

The wirebond planner, flip-chip floorplanner and IO router start in **Auto detect**.
The canvas toolbar shows which device the planner inferred from your last scroll gesture.
If it guesses wrong, choose **Trackpad** or **Mouse** there. The browser remembers
your choice across all three views.

- **Trackpad** — Scroll with two fingers to pan. Pinch to zoom at the pointer.
- **Mouse** — Turn the wheel to zoom at the pointer. Drag to pan in the wirebond
  planner and router. In the floorplanner, middle-drag or hold Space or Alt while dragging.

Ctrl or Cmd while scrolling zooms in either mode. Press **F** to fit the whole die
in the canvas.

## SKY130 wirebond

From the Chipyard checkout, use the environment that contains this checkout's
Hammer SKY130 plugin (`hammer.technology.sky130.io_planner`) and PyYAML.

```bash
source env.sh
cd vlsi
make CONFIG=Sky130ShuttleConfig io-planner
```

The target elaborates ChipTop if needed and starts the server. Chisel emits
the IO inventory alongside FIRRTL, before Verilog generation, synthesis or P&R.
By default it uses the floorplan in `TECH_CONF`. A new `sky130_scl` project
contains the elaborated pads, four corners and a fixed south POR supply tap.
The tap is a planner default. The elaboration artifact still contains only pins.
Register supply cells in **Pin sheet → Supply masters**,
then add pads. Innovus fills gaps by default with the installed ordinary
fillers, widest first. The planner displays an estimate of those slices.
Use `make CONFIG=Sky130ShuttleConfig io-config` to generate only the artifact.

Open [localhost:8090](http://localhost:8090). The wirebond planner follows your
system theme by default. In the header, choose the moon for dark mode, the sun
for light mode or the monitor to follow the system. The browser saves your
choice across sessions.

Select an edge marker, a cell or
a row to inspect its instance, master, orientation and bond center. The outer
dots are selection handles. Zoom in to see the bond metal inside the cells.
Exchange a signal with a compatible GPIO or unused slot, then **Save and build**.
Signal swaps leave power clamps, reset, corners and taps in their assigned slots.
**Reset edits** followed by **Save and build** restores the source plan.

### Finding cells on the die

Type any part of a signal, slot, instance path or master in **Pad map**.
Matching ignores case. Use `*` for any sequence and `?` for one character.
For example, `uart*?xd` finds both `uart_0_rxd` and `uart_0_txd`.
Brackets in names such as `data[3]` are literal.

The die highlights every result, including visible macros and filler
previews. Choose an edge to narrow the search, or **All** to include
macros. Press **F** to see the entire die. Clear the search to restore
the normal colors.

The **Pin sheet** uses the same wildcards. **Apply & show matches** applies
pending sheet edits and highlights the filtered rows across all pages.
Changing the search or edge in **Pad map** starts a new search.

### Checking the power ring and core margins

The SKY130 **Power ring** checkbox shows the estimated Cadence core supply
tracks. Click **N**, **E**, **S** or **W** to inspect an edge. Press **F**
to return to the full die.

**Free** is the distance from the inner ring edge to the core. For each
side, the planner takes the Hammer toplevel margin and subtracts the
deepest IO footprint, the ring offset, both track widths and the spacing
between them. It includes corners, placed fillers and enabled automatic
fillers. Preview-only slices have no effect. Negative values flag overlap.

For example, a 249.78 µm margin with 210.965 µm of IO and 34 µm for the
ring leaves 4.815 µm. Increasing that margin to 300 µm leaves 55.035 µm
and moves the core boundary inward. The ring follows the IO cells.
This rectangular estimate shares its dimensions with the Cadence driver.
Check the actual routing and spacing in Innovus.

### Measuring on the die

Press **R** or click **Ruler**, then click two points or drag between them.
The readout shows the straight-line distance, signed ΔX and ΔY, and tick
spacing in µm. Positive Y points up. Zoom in to distinguish narrow slices.

- Endpoints snap to nearby die, core, visible power ring, cell, bond, macro and filler edges.
  Hold **Alt** for free placement or **Shift** to lock the nearest axis.
- Pan with two fingers or the middle mouse button. Zooming and panning
  keep the measurement at its original die coordinates.
- Start a new measurement to replace the previous one. Press **Esc** or
  right-click to clear it and leave ruler mode. Measurements are temporary
  and do not change the IO plan.

### Recovering work after a refresh

The wirebond editor autosaves applied changes in this browser. **Pin sheet**
and **Edit fillers** also save unfinished rows after a short pause, including
imported CSV edits. Finish changes in the supply master and supply generation
dialogs to include them in the sheet draft. Look for **Autosaved locally**.

Open the same project at the same browser address and port to recover your
work. The planner checks the project, manifest name, die size and saved
plan, then validates applied changes and reopens any unfinished editor.
**Cancel** discards that editor's changes. After recovery, **Undo** returns
the applied plan to the last saved version. Earlier undo history is lost.

Only **Save and build** writes project edits and Hammer exports. It also
clears the browser draft. Use it before moving to another browser or clearing
site data. If another tab changed the draft or browser storage is full, the
planner displays a warning. Keep the tab open until you save your work.

The default `example-sky130-larger-cadence.yml` defines a 10000 × 25000 µm die.
For the Caravel-sized 3588 × 5188 µm die, run from `vlsi/` with the smaller
floorplan selected for both planning and P&R.

```bash
make CONFIG=Sky130ShuttleConfig TECH_CONF=example-sky130-cadence.yml io-planner
# After Save & build, in another terminal from vlsi/
make CONFIG=Sky130ShuttleConfig TECH_CONF=example-sky130-cadence.yml par
```

The top-level placement constraint supplies the die size and core margins.
Selecting the smaller die alone still spreads the elaborated pins. For
the original fixed offsets, select the [Caravel project](#shipped-designs).

To export the selected plan without starting the server, add
`IO_PLANNER_ARGS=--build` to the `io-planner` command.

### One IO manifest per elaboration

`HasIOBinders` records one entry per IO cell, including packed bit indices,
direction, role and actual instance path. The SKY130 wrapper supplies the
physical master and includes no-connect cells instantiated in RTL. The only
field in the record in `<long_name>.io.hammer.json` is `pins`.

The SKY130 Hammer plugin supplies GPIO, corner and filler choices, bond-pin
patterns and LEF paths relative to `technology.sky130.sky130A`. The planner
reads geometry for these and the elaborated pads from the configured LEFs.
Designers supply their own power and ground pad definitions.

Make passes the artifact as a Hammer project config before user overrides.
The single key `vlsi.inputs.io_manifest` contains a record in a one-element
list so Hammer preserves its nested fields. For a standalone project, set
the same key to a JSON path. To override it for
one planner session, use `--io-manifest /path/to/design.io.hammer.json`.

A new draft spreads the pins across the four edges. The default output
directory is `out/<long_name>.<tech-config-name>.<width>x<height>/` under
`IO-Planner/`. The planner saves edits there as `design.slots.yml`.

An optional project can specify `io-planner.wirebond` with `sites`, `layout`, `automatic`, `supply_masters`
and an optional `die_um` size check. Exports record the die dimensions. Die dimensions never select a template.
A project can specify fixed site offsets or spread its pads across each edge.

Restart the server after changing input files. Explicit planner projects
store edits beside the project in `<project>.slots.yml`. The sidecar stores
`pads`, `assignments`, `fillers` and any catalog changes in `master_edits`. The elaboration artifact, Hammer
configs and PDK files stay unchanged.

### Show placed macros

The **Macros** checkbox toggles the read-only placement overlay. Click a
block to see its master, instance, orientation, origin, size and source.
**Zoom to cell** enlarges the selected block. Press **F** to see the die again.

The wirebond planner uses Hammer `hardmacro` constraints with dimensions
or a known master. It also reads the matching Innovus run's `<top>.def`
or `temp_placement.def` when available. To choose another run, pass
`IO_PLANNER_ARGS="--par-dir /path/to/par-rundir"` to Make. The overlay checks
the DEF design name and die dimensions. It uses `CLASS BLOCK` sizes from
Hammer's extra library LEFs and `vlsi.technology.extra_macro_sizes`.
Explicit Hammer placements override DEF positions for the same instance.
A previous run shows historical placement. Restart after updating the run.
Macros with no known placement or dimensions are omitted.

### Planning pins in the sheet

Open **Pin sheet** to work from the current ring. Select an edge and **GPIO only**
to enter a pin list without stepping through supplies. **Clear signals** turns
the visible active GPIOs into unused sites in the draft. The dedicated reset
pad and corner cells stay fixed.

1. Type or paste a column of names into **Pin name**. Paste a second column
   alongside it for directions (`input`, `output`, `inout` or `unused`). Blank
   instances use the Hammer naming convention. Use **Copy rows** for a
   tab-separated table with a slot column. Paste that table back with its
   header to match rows by slot, even if you sorted them externally.
2. To exchange two compatible GPIOs, enter the other signal's name. The
   direction and instance travel with the signal. Fillers stay at the site.
   **Swap pads** on the canvas uses the same assignments.
3. Choose an **IO cell** from the project catalog. A supply master determines its category and direction.
   On a spread edge, **+ Add pad** appends a site. Pasting multiple names at
   that new row extends the edge. Use **×** to remove an added pad.
   Fixed layouts keep their original sites.
4. Enter slices in **Before** and **After** in order from the pad outward.
   For example, `20, C20, 5` places an ordinary 20 µm slice at the pad, a
   connected 20 µm slice next and a 5 µm slice last. The sheet lists available
   codes and also accepts full master names. Below the table, each automatic
   priority has a dropdown. Selecting a code already in the list swaps the
   two positions. Choose **Remove** to drop a priority or **+ Add** to append one.
5. **Apply to plan** validates the whole sheet and updates the canvas.
   **Undo** reverts the batch. **Save and build** writes the sidecar and exports.

New signal names, instance paths and master changes must agree with the design
before running P&R. The sheet does not change RTL, synthesis or supply wiring.

### Editing filtered rows in a spreadsheet

In **Pin sheet**, choose **Download CSV** for all rows matching the current
view, edge, search and filler source, across every page. The file includes
pending edits. Keep the column headers. You can sort rows and omit unchanged
ones. **Upload CSV** validates the entire file before merging edits into the
open draft. An error leaves the draft intact. Use **Apply to plan** to review
the result on the die, then **Save and build** to persist it.

- **All pads**, **GPIO only**, **Supplies** and **Pads with attached fillers**
  use `slot` as the key. Swap compatible signals by exchanging their `name`
  cells. The direction and instance follow the signal unless explicitly
  edited. Use full master names and enter filler lists in `before` and
  `after` as in the sheet. Only added pads can change `position` (e.g. `E3`
  for the third position on the east edge). The **Supplies** view edits
  placed pads. Use **Supply masters** to register new cell types.
- **All IO fillers** uses `instance_or_slice` as the key. Edit `master` or
  `type` using a master name, a listed type or a filler code. Fixed instances
  can also change `edge` and `offset_um`. Leave `location` intact.
  Editing an automatic estimate or preview slice places the replacement at
  its original offset. Smaller replacements must tile the span exactly.
  To pin an unchanged estimate, set `source` to `Fixed`. To return a generated
  gap override to Innovus, change only its `source` to `Auto estimate`.
  Named taps and attached fillers keep their explicit placements.
  Download a fresh CSV after geometry changes because
  estimated slice numbers can change.

### Register supply masters

A fresh design starts with an empty supply catalog. Open **Pin sheet → Supply
masters** to enter individual rows with **+ Add master** or use a spreadsheet.

1. Choose **Download CSV template** to generate a six-column header.
2. Enter one row per master. Use the exact library master name and
   unrotated R0 dimensions in µm. For SKY130, choose `core`, `io` or `analog`
   for the domain. The `direction` column describes the rail role. Use
   `power` for a supply and `ground` for its return, even if the RTL port is
   `inout`. Masters sharing
   a rail must agree on domain and direction.
3. Save as UTF-8 CSV and choose **Import CSV**. The planner appends the
   entire file to the draft after validating it. Each master name must be
   unique. **Export CSV** adds optional columns only when the draft uses them.

For example, a power and ground pair could use these rows.

```csv
name,rail,domain,direction,width_um,height_um
MY_PWR_PAD,VDD,core,power,75,200
MY_GND_PAD,VSS,core,ground,75,200
```

The SKY130 `clamp` and `variant` columns are descriptive. To display bond
metal, supply `pin`, `bond_x_min_um`, `bond_y_min_um`, `bond_x_max_um` and
`bond_y_max_um` together in R0 coordinates. Leave these fields blank to
display only the footprint. The planner does not look up supply masters in
the PDK. Check dimensions, connectivity, ESD requirements and library
availability before running P&R.

**Apply to sheet** makes the entries available for individual pads and
**Generate supply pads**. Apply the sheet, then **Save and build** to persist
the catalog and include it in the exported Hammer manifest. A project can also
define its catalog in `io-planner.wirebond.supply_masters`.

### Generate supply pads

In **Pin sheet → Generate supply pads**, select a master and enter the desired
total per rail. The dialog counts existing pads across masters for the same
rail. It only adds the difference. Remove unwanted additions in the sheet.
A spread plan can gain new slots. A fixed pinout still uses its original
slots, which you can edit individually.

Neither CPF nor IR-drop analysis is required. Hammer supply names and
simple CPF `create_global_connection` mappings for the IO domain provide
optional net hints. The planner leaves net binding to the implementation
flow. With neither source, the rail and master remain selectable.

- For **manual sizing**, leave both current fields blank.
- For **current-based sizing**, enter the rail peak current and your allowed
  per-pad current in mA. The generator rounds their ratio up. Provide a
  separate estimate for each return path. Results are preliminary and assume
  equal sharing. Verify the actual pad, bond wire, package and routing limits.
- Choose eligible edges. Pairing puts new power and ground pads in consecutive
  slots within a domain. Unmatched pads remain individual. The generator
  favors edges missing that rail, then distributes groups across the available
  space. Existing signal order and attached fillers stay intact.
- **Add to sheet** previews the proposed rows. Use **Position** on added rows
  to change the edge or order. Order increases from the left on N/S and
  from the bottom on E/W. **Apply to plan** reruns placement and updates
  the canvas. **Save and build** writes the actual pads and positions.
  Current inputs are only used for the draft.
- **Supply & ESD review** flags missing counterparts and isolated supply pads.
  Designers choose the adjacent fillers and review electrical compatibility.
  The planner does not check filler adjacency against the supply master.

### Finding fillers in the pin sheet

Choose **All IO fillers** from the row filter for one row per slice, sorted
by edge and offset. **Attached** and **Fixed** are explicit instances.
**Auto estimate** shows the expected result of the automatic filler order.
When automatic filling is off, **Preview only** shows possible placements.
Browsing the list does not add any of these suggestions to the plan.

Filter by edge or source, or search for a master, instance or location.
**Copy rows** copies all matching fillers across pages. **Show on die** zooms
to the selected slice. If the sheet has pending changes, **Apply & show**
applies the draft to the canvas first. Use **Pads with attached fillers**
to edit the pad rows that have entries in **Before** or **After**.

### Editing fillers

The planner estimates how Innovus will fill the space between explicit
placements. Right-click a shaded band between pads and choose **Zoom to
individual slices** to see the boundaries. Unchanged estimates stay out of the
IO file. **Fix placement** pins one at the shown offset. **Use automatic fill**
returns a generated override to Innovus. The legend checkbox only hides or
shows the estimates.

To leave gaps empty, choose **Edit fillers → Automatic gap filling → Disable
Innovus gap filling**, or set `automatic: []` in the wirebond project.
**Preview only** still shows which ordinary slices would fit. Use **Place
this filler** to place one explicitly.

Right-click a filler or use the sidebar and choose **Change filler type…**.
The picker lists every filler in the project's Hammer catalog. It marks the
current type and shows how many copies of each alternative fit the selected
width. Disabled entries explain why they don't fit. Select a type to see
its full master name, then choose **Apply to plan**.
For example, choose 20 ordinary 1 µm slices to split a 20 µm filler. Click the
first slice and Shift-click the fifth to select five adjacent slices. Choose
one 5 µm filler to group them. A range must stay within one pad sequence,
fixed group or automatic gap. Changing the master can change its electrical
connections.

Editing an automatic estimate overrides only the chosen span. Returning
to the estimated master and offset releases the override. Changing the
priority order also releases matching generated overrides. Named taps,
pad attachments and deliberately pinned instances stay explicit.
The exported plan records pad offsets on edges with gap overrides so the
new cells stay in their original gap. You can remove the
explicit slices under **Fixed fillers**. Before P&R, restore any split
SKY130 tap to the 20 µm footprint required by its routing hook or remove
the tap and plan its connection separately.

Select a pad or filler, then **Edit fillers**. The location menu lists configured
sites first. Add, remove or change slices, then drag rows or use the arrows to
set their order. Switch locations to edit several sites together. **Apply to plan**
checks the entire draft with Hammer's placement solver. **Undo** reverts the
last preview. **Save and build** publishes the plan.

- At a pad, the first slice touches the pad and subsequent slices extend outward.
  For example, `E12:before` extends down from E12 and `W13:after` extends up from
  W13. Each new row anchors to its predecessor. Spread layouts can move
  neighboring pads to accommodate the change.
- The SKY130 solver distributes free space in whole 1 µm steps. Every open
  gap must be at least 1 µm. Fixed placements with fractional gaps fail
  validation. Explicit slices can still sit flush against a pad or each other.
- Under **Fixed fillers** in either dialog, add, edit or remove named
  slices. Set the master, edge and offset in µm from the left or bottom.
  The editor shows 25 rows per page and opens to the selected fixed filler.
  Edits on other pages stay in the draft.
  A new `sky130_scl` draft reserves `IO_FILLER_POR_TAP` as an ordinary
  20 µm south slice. Its left edge is 324 µm from the right die edge.
  Add `IO_FILLER_RESET_TAP` explicitly if your design uses the reset tap.
  These instance names enable separate Cadence placement and routing hooks.
  A saved fixed filler list takes precedence over the default. If the planner
  warns about a missing POR tap, clear the indicated 20 µm span and add the
  named slice there before **Save and build**. Removing a tap disables its hook.
  Check the [SKY130 IO planning notes](../hammer/hammer/technology/sky130/README.md)
  before changing filler connections.
- **Automatic gap filling** sets the manifest’s `automatic` order in the
  generated Hammer YAML. The Cadence driver passes the ordered list to
  `add_io_fillers` on all four sides. An empty list disables this step.
  New SKY130 drafts default to ordinary 20, 10, 5 and 1 µm slices.
  Choose connected masters only when their rail connections are intended.
  Actual gap filling happens in Innovus.
  Diamonds mark isolated explicit slices. Adjacent slices of the same master
  appear as a solid band until you zoom in. You can still click or right-click
  individual slices at any zoom level. **Auto fill estimate** shades free intervals
  using the priority order and LEF widths. Click a slice to inspect its master,
  rotation, size and coordinates. Explicit fillers show the instance name.
  Estimated fillers show a preview number and the unfilled space in that gap.
  Use **Previous** and **Next** to step through narrow estimated slices.
  The estimate creates no placed instances in the IO file. Verify supply connections,
  remaining gaps and DRC in the finished layout, especially after changing supply ties.

## Handoff to Hammer and Innovus

| Generated file | Use |
|---|---|
| `io-design.yml` | Self-contained snapshot published by **Save & build**. The SKY130 Cadence Make flow picks it up automatically. |
| `ChipTop.refined.io` | Innovus v3 placement generated by the same planner as the driver. Use it for inspection and comparison. |

The SKY130 Cadence driver detects IO cells from the elaborated manifest.
If every pin specifies an `io_cell` master, P&R requires the designer's
`io-design.yml`. If none do, Make skips plan lookup and Innovus places block
ports using `vlsi.inputs.pin.assignments`. Mixed inventories are rejected.
The former `technology.sky130.use_io_cells` flag has no effect.

Check supplies, guard slices, taps and gap coverage before
using the export. Geometry validation alone cannot establish connectivity.
Use the output path shown by the planner for your project.

From `vlsi/`, use the same `CONFIG`, `TECH_CONF` and `IO_PROJECT` for planning
and P&R. With the default large floorplan, run

```bash
make CONFIG=Sky130ShuttleConfig io-planner
# Click Save & build, then in another terminal from vlsi/
make CONFIG=Sky130ShuttleConfig par
```

By default Make selects the export for that elaboration, project and die size.
Browser autosaves and unpublished previews do not affect P&R.

### Reuse a saved plan across SKY130 configurations

When a new CONFIG has the same physical interface and die size, set
`io_design` in the existing `technology.sky130` section of the Cadence
technology YAML. For example, to reuse the large single-core Shuttle layout
for the dual-core design, replace `io_design: null` in
`example-sky130-larger-cadence.yml` with the following entry.

```yaml
  io_design: IO-Planner/out/chipyard.harness.TestHarness.Sky130ShuttleConfig.example-sky130-larger-cadence.10000x25000/io-design.yml
```

Run `make CONFIG=Sky130DualShuttleConfig par` from `vlsi/`. Make reads the
published YAML and the Cadence driver generates the Innovus `.io` file.
The same setting can go in a design override in `INPUT_CONFS` as
`technology.sky130.io_design`. Paths are relative to `vlsi/` unless absolute
or resolved with Hammer's `prependlocal` directive.

For a single run, `IO_DESIGN=/path/to/io-design.yml` takes precedence over the
YAML setting. An explicit path that is missing or incompatible stops the run.
Clear the override and set `io_design: null` or omit the key to use the
current configuration's planner export again. The planner always edits its
own workspace. Selecting a shared plan for P&R does not modify the source.

Make checks the saved pins against the elaboration and stages the selected
IO settings in `$(OBJ_DIR)/io-planner.json`. A changed plan refreshes
`par-input.json` during `syn-to-par` without invalidating synthesis.
`make CONFIG=Sky130ShuttleConfig redo-par` loads the staged settings over
the existing `par-input.json` for a forced rerun. Use this only with matching
synthesis and floorplan inputs.

For a direct driver run using the default large floorplan and matching
`par-input.json`, the following starts P&R in a separate run directory.
Run from `vlsi/` with the environment active.

```bash
design=chipyard.harness.TestHarness.Sky130ShuttleConfig
obj="$PWD/build/$design-ChipTop"
plan="IO-Planner/out/$design.example-sky130-larger-cadence.10000x25000/io-design.yml"
./hammer-driver-cadence -e env.yml \
  -p "$obj/par-input.json" -p "$plan" \
  --obj_dir "$obj" --par_rundir "$obj/par-io-planner" \
  -o "$obj/io-planner-par-output.json" par
```

The driver regenerates `sky130-io-plan.io` from the manifest using the actual
floorplan and loaded LEFs. Its `par.tcl` reads that file, inserts IO fillers,
applies power intent, connects rings and pad supplies, and promotes and assigns
top-level pins. Hammer generates `floorplan.tcl`, `power_straps.tcl` and
`power_spec.cpf` using the base configuration and `vlsi/sky130.cpf`. This
wirebond flow requires no separate redistribution routing Tcl or bump map.

The planner flags drafts that differ from the inventory. The Cadence driver
checks the plan against the pins in its selected manifest before placement.
After changing RTL or CONFIG, regenerate the planner snapshot from the new
artifact before applying it. A snapshot overrides the complete manifest.

## Technology plugins

Run `python server.py --project /path/to/project.yml` from this directory.
The planner imports `<vlsi.core.technology>.io_planner` and reads its
`plugin` object to choose the editor. The package belongs to the technology.
A pins-only ChipTop manifest works with either editor. An explicit,
conflicting package is rejected.

| Technology | Package | Implementation |
|---|---|---|
| SKY130 | `wirebond` | [SKY130 library declaration](../hammer/hammer/technology/sky130/io_planner.py) |
| External flip-chip libraries | `flipchip` | Shared bump editor and router with each external plugin's IO roles and libraries |

A new technology supplies one object in its Hammer plugin's `io_planner.py`.
[Hammer's data classes](../hammer/hammer/vlsi/io_planner.py) describe the library.
[The shared planner](tools/io_planner.py) selects `WirebondPlanner` or
`FlipChipPlanner`, computes the geometry and supplies the browser with shapes.
The technology plugin needs no web code, drawing callbacks or planner YAML.

### Wirebond

An example library with a half-micron filler pitch can declare its masters
and geometry as follows. Dimensions are in µm. Each LEF path is relative to
the directory specified by the Hammer setting named in `lef_root`.

```python
from hammer.vlsi.io_planner import Filler, Ring, Wirebond

plugin = Wirebond(
    name="Demo",
    lef_root="technology.demo.install_dir",
    lefs=("io/pads.lef",),
    bond_layer="TOP",
    bond_pins=("PAD",),
    gpio_cells=("GPIO",),
    corner_cell="CORNER",
    grid=0.005,
    filler_pitch=0.5,
    fillers=(Filler("FILL5"), Filler("FILL_HALF")),
    ring=Ring(layer="TOP", offset=4, width=10, spacing=2),
)
```

The shared planner reads dimensions and pin polygons from the LEFs.
`grid` controls placement resolution. `filler_pitch` controls the minimum
open gap and its allowed multiples. The optional `ring` enables the
follow-IO overlay. Supply masters and specific filler assignments remain
designer inputs. The library can declare `supply_domains`, additional
`supply_fields` and an optional `cpf_io_domain` for rail hints.

The [wirebond solver](../hammer/hammer/vlsi/wirebond.py) is shared by the
planner and Cadence flow. The solver validates geometry and produces
Innovus IO text. The planner also exports `io-design.yml`.

### Flip-chip

A flip-chip plugin can declare the following object when Hammer already
provides the library's IO roles.

```python
from hammer.vlsi.io_planner import FlipChip

plugin = FlipChip()
```

The fields in the table below can also be supplied as constructor arguments,
for example `FlipChip(layer="RDL", bump_layers=["RDL"])`. Explicit Hammer
settings override these defaults, followed by the design manifest.
Existing plugins that declare `technology.<name>.io.package: flipchip`
can omit the Python entry point.
Install the external technology plugin and its libraries before starting
the server.

## Flip-chip flow

A project can include `vlsi.inputs.bumps.assignments` and `io-planner.io.padring`
inline. Saved edits in `io-planner.bumps.edited_file` and `io-planner.io.padring_file`
take precedence over the original assignments and pad order.

Start the server with `python server.py --project path/to/project.yml`.
The settings editor reads and saves the selected YAML.
Ring generation and routing use that same project. Relative paths for the
pad ring and edited bumps are resolved from the project directory.
Add `--build` to an explicit project to generate its placement files and exit.

Add `--io-manifest /path/to/design.io.hammer.json` to seed
the bump grid from a compatible ChipTop. Existing signal assignments,
supply bumps and no-connect sites stay fixed during initial assignment.
New signals use the manifest's ordered `signal_sites` list of `{x, y}`
coordinates when present. Otherwise free on-die grid sites are used from
top left in row order. Specify the site list for sparse package patterns.
The planner exports standard `vlsi.inputs.bumps.assignments`.

The plugin supplies its `<name>.tech.json` library, stackup description and
install roots. The following fields can come from the manifest or from
the flip-chip plugin's existing `technology.<name>.io` settings.

| Keys | Expected values |
|---|---|
| `package` | `flipchip` when the Python entry point is absent |
| `corner`, `filler_prefix`, `fillers` | Corner master, filler name prefix and ordered list of gap fillers |
| `edges` | A map from each edge to `orient`, `pad`, `vdd`, `vddio`, `poc`, `rte` and `cut` |
| `corners` | Corner positions mapped to instance `name` and `orient` |
| `grid`, `clamp_interval` | Placement grid in µm and integer pad interval |
| `layer`, `ring_pins`, `power_bumps` | Routing layer and maps from cell family to pin-to-net mappings |
| `bump_pins`, `bump_layers`, `name_to_cell` | Pin lists by family, allowed layers and instance-prefix mapping |

The browser reads the resolved design through `/api/hammer-settings`.
For command-line use, pass the same project to each tool.

```bash
project=path/to/project.yml
python tools/planner_tech.py --config "$project" --check-pdk
python tools/io_ring.py --config "$project"
python tools/route.py --config "$project"
python tools/ap_tcl.py --config "$project"
```

## Tests

Run `python -m pytest -q tests` in `vlsi/IO-Planner`. Tests use a synthetic
flip-chip package and LEFs, and exercise both SKY130 die sizes with the adjacent
driver when available. The synthetic fixture tests the plugin interface.
Validate library geometry separately with the installed technology plugin.
