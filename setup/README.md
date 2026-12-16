# Chipyard setup

For VS Code, see [Chipyard Tools](vscode/README.md) to install the optional
Chisel source navigator and read-only submodule browser.

`scripts/build-setup.sh` runs this. It sets up the same things as before:
Pixi env, submodules, toolchain collateral, sbt pre-compile, FireSim,
FireMarshal, CIRCT and clean-up. The difference is that independent work now
runs concurrently, and you choose what gets set up.

```sh
./build-setup.sh                   # review the loaded choices and start setup
./build-setup.sh -n                # same as --no-prompt, skip the form and save prompt
./build-setup.sh --dry-run         # preview the plan without writing files
./build-setup.sh --preset minimal  # run the minimal preset directly
cy --config                        # edit settings without running setup
```

## Configuration

The form shows the loaded path. Edits override its values. Setup uses the
first available file in this order, without merging files.

1. `./build-setup.sh --config PATH` explicitly selects a file and requires it to exist.
2. `$CHIPYARD_SETUP_CONFIG` selects a file for both setup and cy.
3. `.chipyard-setup.ini` at the checkout root holds the project's setup choices.
4. `~/.chipyard-setup.ini` supplies personal defaults when the project has no setup file.

If no file exists, setup starts with the full preset. The minimal preset
includes core generators, the toolchain, sbt precompile and CIRCT. Relative
config paths start at the Chipyard root, even in a subdirectory.

On a terminal, `./build-setup.sh` opens the form on every ordinary run.
Press **Shift+Enter**, **Ctrl+Enter**, **Cmd+Enter** or `s` from any row
to confirm the form. Plain Enter acts on the current row. Press `q` to cancel.

Before the build starts, the form asks **Save setup choices for future runs?**
Press Enter or `y` to save and start, `n` to run once without saving, or
Esc to return to the form. Press `e` to edit the destination, Ctrl-U to clear
it and Enter to accept the path. Saved choices survive a failed build.
There is no prompt after the build finishes.
The default destination is the checkout's `.chipyard-setup.ini`, so changing
a home configuration creates a copy in the checkout.
If an environment override remains set, it still takes priority next time.

To share a setup across machines, save the form and commit the root
`.chipyard-setup.ini` alongside your code. A fresh clone loads those choices
automatically. Run `./build-setup.sh --no-prompt` to use them without opening
the form. Leave `clone_jobs`, `build_slots` and `make_jobs` on `auto` to
adapt to each machine. Logs and per-run snapshots under `setup/logs/` stay
Git-ignored.

`cy --config` uses the same form. Press Enter on **Save setup to** to edit the
path. Press `s` to save changes without starting setup. The separate cy
preferences stay in `~/.chipyard-cy.ini` or `$CY_CONFIG`. Use `cy --config list`
to check the active setup file and priority order.

- Non-interactive runs, `-n` (`--no-prompt`) and `--preset NAME` skip the form.
  Successful unattended runs create the local config only if it is missing.
  An explicit preset bypasses file lookup.
- `--dry-run` skips the form and writes nothing. Add `--configure` to review
  or change the selection before a dry run or a preset run.
- Command-line options like `--skip N`, `--make-jobs` and `--use-lean-pixi`
  override the form for one run. The run's log directory contains
  `config.ini` with those overrides. Pass that file to `--config` to replay
  the run. The default saved form retains the reusable choices.
- `--serial` selects the legacy shell flow, which has its own flags and
  does not use this form or INI file.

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

- An enabled optional generator is cloned and compiled into the `chipyard`
  sbt project. Turning it off leaves any existing checkout and local edits
  intact. Setup excludes it from compilation unless another selected project
  requires it, such as Radiance requiring Gemmini.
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
  - Setup passes the resolved selection in `$CHIPYARD_SBT_GENERATORS` so sbt
    can load before cloning finishes. Successful setup runs that include
    submodule initialization or Scala precompilation record the selection in
    `.cy/sbt-generators` for subsequent `make` and sbt runs. An empty selection
    disables all optional generators. Without either selection, sbt discovers
    initialized submodules by their `.git` entries. Rerun setup after editing
    the INI to apply your new choices.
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

## What gets pushed to GitHub

Selecting fewer submodules changes the local checkout. The parent commit
continues to record every submodule path and pinned commit as a
[Git link](https://git-scm.com/docs/gitsubmodules), even for an empty
submodule directory. The picker and the clone steps leave those entries
and `.gitmodules` intact. A fork or push of the same commit has the same
submodule layout. The local setup file, run logs and generated root
`env.sh` are ignored.

Disabling a module does not remove a previous checkout. Already initialized
optional generators can still be compiled. Use a fresh checkout to reproduce
a smaller selection. Check `git diff --cached --submodule=short` before
committing changes. A staged submodule revision, an edited `.gitmodules`,
or tracked Pixi manifest and lockfile changes can still be committed.
A custom config path may be outside the default ignore rules.

See the [read-only reference proposal](readonly-submodules.md) for browsing
uninitialized submodules without changing their checkout state.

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

Each task label uses the fixed color of its numbered setup step in both
the scrolling output and the pinned status footer. On 256-color terminals
the enabled steps in the form use the same colors. For example, Git
initialization and every submodule clone share step 2's blue, toolchain
tasks share step 3's amber, and sbt uses step 5's violet. Skipping steps
or changing the order in which tasks start leaves these colors unchanged.
The footer shows what is running, for how long, and each task's latest line.

Each run has its own directory under `setup/logs/`. The `latest` symlink
points to the newest run.

- `setup/logs/latest/steps/02-submodules.log` combines Git initialization
  and all clone tasks in output order. Other steps use the same numbered
  naming scheme, including `03-toolchain.log` and `05-precompile.log`.
- `setup/logs/latest/<task>.log` contains one task's output.
- `setup/logs/latest/config.ini` records setup choices including run-only overrides.
- `build-setup.log` combines the output of the latest invocation.

The concurrent runner writes step logs as tasks produce output. The legacy
`--serial` runner splits its combined log by step on exit, including on
failure. It produces no task logs or run config.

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
| `cysetup/step_logs.py` | Run directories and grouping by numbered step |
| `cysetup/console.py` | Prefixed output, pinned footer, and logs |
| `cy/` | `cy`, the front end to make that `source env.sh` puts on `PATH` (via `scripts/pixi-env.sh`) (see `cy/README.md`) |
