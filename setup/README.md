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
clone_jobs = 12
build_slots = 2

[steps]
ctags = on

[submodules]
; off | clone | build   (build = clone and compile it into the chipyard sbt project)
generators/gemmini = build
generators/cva6 = clone
software/coremark = clone
```

Anything not listed follows the preset, including submodules added to
Chipyard after you saved the file.

How much of each submodule gets set up:

- Optional generators have three levels. **build** clones the generator and
  compiles it into the `chipyard` sbt project. **clone** only clones it, and
  sbt leaves it out. **off** skips it.
- Every other submodule is either cloned or not.
- Core generators are always cloned, because the `chipyard` project depends on
  them directly.
- Toolchain sources follow step 3.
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
          │  ├─ firesim ─ firesim-precompile
          │  └─ marshal ─ marshal-precompile
          └─ clean (last)
```

- **Clones.** `git-init` registers every selected submodule up front. After
  that, each clone only writes inside its own submodule, so clones run in
  parallel without fighting over `.git/config`. Failed clones are retried.
  The default is 12 at a time. GitHub handles 8–16 well, so lower it on a
  slow link.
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
  - If no server can start (for example, another sbt server is running on
    this build), setup compiles once after all clones finish.
- **Builds.** CPU-heavy tasks (toolchain parts, buildroot, CIRCT from source)
  share `build_slots`, and each one runs `make -j$(nproc)`.
- **Failures.** A failure skips only what depends on it. Everything else
  carries on, and at the end setup prints the tail of each failed task's log.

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
| `cysetup/components.py` | Submodule metadata: groups, descriptions, clone depth, nested-init recipes, presets |
| `cysetup/config.py` | Config lookup, load/save, and selection resolution |
| `cysetup/tui.py` | The picker |
| `cysetup/plan.py` | Builds the task graph, plus each task body (including the sbt lane) |
| `cysetup/scheduler.py` | Dependency-driven runner with pools |
| `cysetup/sbt.py` | sbt server client |
| `cysetup/console.py` | Prefixed output, pinned footer, and logs |
