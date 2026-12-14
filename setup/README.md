# Chipyard setup

`scripts/build-setup.sh` runs this. It sets up the same things as before:
Pixi env, submodules, toolchain collateral, sbt pre-compile, FireSim,
FireMarshal, CIRCT and clean-up. The difference is that independent work now
runs concurrently, and you choose what gets set up.

```
./build-setup.sh                 # uses your config, or opens the picker the first time
./build-setup.sh --configure     # change your config
./build-setup.sh --preset minimal --dry-run   # show what would run
./build-setup.sh --serial        # the old one-step-at-a-time script
```

All the old flags still work (`--skip N`, `--skip-firesim`,
`--use-lean-pixi`, `--build-circt`, ...). They override the config for that
run only.

## Configuration

Setup looks for a config in this order:

1. `--config PATH`
2. `$CHIPYARD_SETUP_CONFIG`
3. `~/.chipyard-setup.ini`

If none is found and you are on a terminal, a picker opens (stdlib `curses`,
no extra dependencies). You start from a preset and change only what you care
about:

- `full`: everything `build-setup.sh` always did.
- `minimal`: core generators, the toolchain, sbt pre-compile and CIRCT; no
  FireSim, FireMarshal, ctags or extras.

Afterwards it asks whether to save your choices. The default location is
`~/.chipyard-setup.ini`; give it a name instead and it saves to
`~/.chipyard-setup-NAME.ini`. Because the config lives in your home folder,
every Chipyard checkout reuses it. When there is no terminal (CI), setup uses
the `full` preset.

The file is plain INI (see `cysetup/config.py` for every key):

```ini
[setup]
preset = minimal
clone_jobs = auto    ; or a number
build_slots = auto
make_jobs = auto

[steps]
ctags = on

[submodules]
; on | off   (an optional generator that is on is also compiled into chipyard)
generators/gemmini = on
generators/cva6 = on
software/coremark = on
```

Anything not listed follows the preset, including submodules added to
Chipyard after you saved the file.

How much of each submodule gets set up:

- Every submodule is on or off. An optional generator that is on is cloned
  and compiled into the `chipyard` sbt project. There is no clone-only level:
  `build.sbt` includes every optional generator that is checked out, so a
  later `make` would compile it anyway.
- Core submodules are always cloned and compiled. "Core" is read from
  `build.sbt`: every submodule holding a project that `chipyard` or `tapeout`
  needs, minus the optional generators.
- Which generators are optional (compiled into `chipyard` when on) is also read from
  `build.sbt`: the `"name" -> project` pairs in the `chipyard` project's
  `optionalModules` list.
- Toolchain sources follow step 3 (see `--list-components` below).
- Some submodules are forced on, and the picker marks them with `*`. This
  happens when a step needs them (for example, FireMarshal needs
  `software/firemarshal`), or when a selected generator depends on another
  one in sbt (radiance needs gemmini).

## What runs when

```
git-init ─┬─ clone:<submodule> ×N   (clone_jobs at a time; what sbt needs first)
pixi ─────┼──┬─ sbt          load build.sbt once, download deps, then compile each
          │  │               project as soon as its submodules are cloned
          │  ├─ toolchain:spike, :pk, :riscv-tests, :libgloss, ...  (each when its source arrives)
          │  ├─ circt, ctags
          │  ├─ firesim:sim-src ─ firesim:platforms ─┬─ firesim
          │  │                                       └─ firesim-precompile
          │  └─ marshal ─ marshal-precompile
          └─ clean (last)
```

- **Clones.** `git-init` registers every selected submodule up front. After
  that, each clone only writes inside its own submodule, so clones run in
  parallel without fighting over `.git/config`. Failed clones are retried.
  `clone_jobs = auto` runs 4–16 at a time by CPU count; beyond ~16 GitHub
  throttles. Lower it on a slow link.
- **sbt.** Setup starts one sbt server and drives it over its JSON-RPC
  socket, the same protocol `sbt --client` uses.
  - Dependencies come from sbt itself: the `cySetupGraph` task in `build.sbt`
    dumps each project's folder and project dependencies. Setup maps those
    folders to submodules, so a new generator needs no setup changes. Add its
    sbt project and submodule, and it compiles once its submodules are cloned.
  - Because sbt loads before the clones finish, the selection is passed in
    `$CHIPYARD_SBT_GENERATORS`. Otherwise sbt checks for `.git` folders.
  - If a submodule with its own `build.sbt` arrives after sbt has loaded,
    setup reloads sbt before compiling projects that depend on it.
  - Safety net: once sbt has loaded, its real graph is checked against the
    selection. A submodule sbt needs but setup did not select (because the
    reading of `build.sbt` below missed it) is cloned on the spot, with a
    warning that names it. With `--skip 2` it fails instead, naming it.
  - If no server can start (for example, another sbt server is running on
    this build), setup compiles once after all clones finish.
- **Builds share the machine.** Native builds (toolchain parts, buildroot,
  CIRCT from source) draw compile jobs from one GNU make jobserver that setup
  owns, so all of them together run at most `make_jobs` jobs, however many
  are building. Every 2 s setup measures the CPUs busy with processes that are
  not its own (other users on a shared server) and shrinks the pool by that
  much, growing it back when they finish. The footer shows the current size.
  - `make_jobs = auto` is every CPU this process may use (affinity mask and
    cgroup quota, so containers and `taskset` are respected).
  - `build_slots = auto` limits how many builds run at once by **memory**:
    (available memory − 4 GB − the sbt JVM heaps) ÷ 2 GB, at most 6.
  - The two sbt builds (Chipyard's and FireSim's) each take an 8 GB heap
    (`JAVA_HEAP_SIZE`); they run side by side only if memory allows both.
  - FireMarshal passes its own `-jN` to make, which bypasses a jobserver, so
    setup lends it a share of the pool's jobs (`MARSHAL_JLEVEL`) while it runs.
- **FireSim.** Its own `build-setup.sh` fetches its submodules one at a time;
  setup fetches them in parallel first, so that script has nothing left to
  fetch. rocket-chip's nested chisel checkout (1.9 GB, unused by FireSim's
  build) is skipped. FireSim's sbt precompile waits for the FPGA platform
  repos, because FireSim's `sbt-git` plugin checks `git status` at load and
  fails on a half-cloned submodule. Cloning them after its sbt has loaded
  instead was tried: the precompile finishes earlier, but FireSim's own setup
  (which needs the platform repos) then finishes later by about as much.
- **Failures.** A failure skips only what depends on it. Everything else
  carries on, and at the end setup prints the tail of each failed task's log.

## How setup learns dependencies

Nothing lists submodule dependencies by hand. Setup reads them from the files
you already edit when you add something:

| What | Read from | When |
|---|---|---|
| Core submodules, what a generator needs cloned with it | `build.sbt`, read loosely by `components.sbt_model` | before anything runs |
| Which generators are optional ("build" level) | `optionalModules` in the `chipyard` project | before anything runs |
| Compile order | sbt's own project graph (`cySetupGraph`) | once sbt has loaded |
| What each toolchain component builds from, and needs first | `component` lines in `scripts/build-toolchain-extra.sh` (`--list-components`) | before anything runs |
| FireSim's sources and platform repos | FireSim's git index | during step 6 |

Reading `build.sbt` is deliberately forgiving: comments and strings are
ignored, helper `val`s and `def`s are looked through, and any project named
in a project's definition counts as a dependency. So reformatting or
refactoring `build.sbt` does not break it. When it is wrong anyway, the cost
is an extra clone (over-reading) or a late one (the safety net above), not a
failed setup.

## Adding a submodule

- **A generator or library compiled by sbt:** add the submodule and its sbt
  project to `build.sbt`, as you would without setup. If `chipyard` depends
  on it, it becomes core. If you add it to `optionalModules`, it becomes an
  optional generator, on or off in the picker.
- **A toolchain component:** add a `component NAME --src SUBMODULE [--after
  COMPONENT]` line and a `build_NAME` function to
  `scripts/build-toolchain-extra.sh`.
- **Anything else** (software, tools): nothing. It shows up under its top
  folder and is cloned recursively in the `full` preset.
- **Optional, in `cysetup/components.py`:** a description for the picker,
  whether to clone it non-recursively, clone order, which presets include it,
  and partial-checkout recipes (like cva6's). A new step that needs a
  submodule also goes there (`needed_by`).

## Output

Every task's output scrolls past at the same verbosity as before. Each line
is prefixed with the task's name in that task's own color. On a terminal, the
bottom rows are pinned and show what is running, for how long, and each
task's latest line.

Logs are written to:

- `setup/logs/<timestamp>/<task>.log` (also reachable as `setup/logs/latest/`)
- `build-setup.log`, which combines all tasks

When output is not a terminal, setup prints plain prefixed lines plus a
"still running" summary every minute.

## Layout

| File | What it does |
|---|---|
| `chipyard-setup.py` | Entry point, run by `scripts/build-setup.sh` |
| `cysetup/components.py` | Reads `build.sbt` and the toolchain script; submodule metadata (descriptions, clone depth, recipes, presets) |
| `cysetup/config.py` | Config lookup, load/save, and selection resolution |
| `cysetup/tui.py` | The picker |
| `cysetup/plan.py` | Builds the task graph, plus each task body (including the sbt lane) |
| `cysetup/scheduler.py` | Dependency-driven runner with pools; tasks can be added mid-run |
| `cysetup/resources.py` | Auto sizing (CPUs, memory) and the shared, load-aware make jobserver |
| `cysetup/sbt.py` | sbt server client |
| `cysetup/console.py` | Prefixed output, pinned footer, and logs |
