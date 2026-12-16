# cy: Chipyard's front end to make

`cy` runs Chipyard's make commands from anywhere in the checkout, shows what
each folder offers with links into the docs, completes commands, variables
and config names on Tab, turns experiments on and off, and archives what a
run produced.

```sh
source env.sh                       # loads cy, completion and experiment flags
cy --tree                             # every make folder, its commands, doc links
cy verilator run-binary BINARY=...  # = cd sims/verilator && make run-binary BINARY=...
cd sims/vcs && cy debug CONFIG=GemminiRocketConfig   # inside a folder, name only the command
cy --archive                          # zip up the last run's results
```

Bare names select folders and Make targets. All cy commands start with a
flag. For example, `cy --config` opens the editor, while `cy verilator config`
requests the Make target named `config` in `sims/verilator`. If a target
shares a folder alias, use `cy -- NAME` inside the Make directory to force
the target. Plain `make NAME` also works.

## Commands

| Command | What it does |
|---|---|
| `cy [FOLDER] [TARGET] [VAR=v ...]` | Run Make in FOLDER (`sims/verilator` or `verilator`). Inside a Make directory, omit FOLDER. With no target, Make runs its default. |
| `cy --tree [FOLDER] [--all] [--urls]` | Folders, their commands with descriptions, and doc links (clickable: short titles where the terminal supports hyperlinks, full URLs otherwise, e.g. tmux without its `hyperlinks` feature). `--all` also shows helper targets other commands depend on. |
| `cy --docs [FOLDER [COMMAND]]` | Print the doc link for a folder or a command. |
| `cy --flags` | Editor for experiments (↑/↓, ←/→ to change, `s` save, `q` quit). `cy --flags list / enable / disable / reset NAME` for scripts. |
| `cy --config` | Edit cy preferences and [setup choices](../README.md#configuration). The form shows the loaded config and priority. Press Enter on **Save setup to** to edit the checkout-local path. Press `s` to save without building. Scripts can use `cy --config list`, `cy --config KEY [VALUE]` and `cy --config --unset KEY`. |
| `cy --help` | Print cy usage. Use `cy FOLDER help` for that Makefile’s help target. |
| `cy --runs` | Recorded runs, newest first: when, exit code (128+N when stopped by signal N, 130 for Ctrl-C), time, files, started by cy or make. |
| `cy --builds` | Current and past generated builds of each config; `diff`, `prune`. |
| `cy --archive [#] [-o FILE]` | Zip a run's results: # from `cy --runs` (1 is the newest, the default), or a run id. |
| `cy --archive --since 2h [FOLDER]` | Zip what a folder changed in a time window (for runs made with plain make). |
| `cy --completion bash/zsh` | Not needed normally: `source env.sh` already loads completion. On a terminal it says so; piped, it prints the script, for shells that do not source env.sh: `source <(cy --completion zsh)`. |

## Nothing is listed by hand

cy learns everything from Chipyard's own files, so a new simulator folder,
make target, generator `chipyard.mk` fragment, experiment or docs page shows
up without touching cy.

| What | Where cy reads it |
|---|---|
| Folders | Every folder of the Chipyard repo (not a submodule's) with a tracked `Makefile`, at most two levels deep, outside `src/`. Short names (`verilator`) are the last path part when unique. |
| Commands | make's own database for that folder: `make -f Makefile -f setup/cy/cytool/introspect.mk -pRrq SHELL=/bin/true`. That reads every include exactly as a real run would (generator `chipyard.mk` fragments, Hammer's generated rules once `buildfile` has run). `SHELL=/bin/true` makes every recipe and `$(shell ...)` a no-op, so looking never builds anything; `-q` alone still remakes included makefiles. Commands are the phony targets. The default goal is marked `*`. |
| Descriptions | The folder's `HELP_COMMANDS` (what `make help` prints), else the comment above the rule, else "runs a + b" for a target that only groups others. |
| Variables (completion) | The `HELP_*_VARIABLES` lists `make help` prints. |
| Experiments | Variables whose help text starts with `EXPERIMENTAL`, including `USE_CHISEL7` and `FIRESIM_USE_CIRCT`. |
| `CONFIG=` values | Classes under `generators/` and `fpga/` that extend `Config` and end in `Config`, the rule `make find-configs` uses, read from the Scala sources so Tab does not start sbt. Cached until a source changes. |
| Doc links | `docs/**/*.rst`: a command links to the section showing `make ... <command>`, preferring pages about its folder. A folder links to the page that names its path and shows the most of its commands, or its chapter's overview when one tutorial per board or technology ties. URLs and anchors follow the published site (page route = rst path lowercased; anchors = github-slugger of the heading), checked against every heading of the live site. |

Folders whose docs show a command that make does not define yet (the
simulators' `run-asm-tests`, which the first build generates) list it dimmed.

To give a new command a description, add it to `HELP_COMMANDS` in its
makefile (that also puts it in `make help`). To add an experiment, add the
variable to a `HELP_*_VARIABLES` list with text starting `EXPERIMENTAL:`.
Append `(cy default: on)` to enable it by default in cy.

## Past builds

Generated collateral stays at `<folder>/generated-src/<long name>/` and the
simulator at `<folder>/simulator-<package>-<CONFIG>`, so make and sbt reuse
everything as before. What changes: when the generator is about to replace a
finished build (new sources, new options), common.mk first copies that build to

    generated-src/<long name>.history/<YYYY-MM-DD--HH-MM-SS>/

named for when it was generated (FireSim's style), with its simulator in
`simulator/`. Object files and libraries (.o, .a, .so) are left out: only
relinking needs them. Every build also gets `.build-info.json`: when, git
commit and dirty files, submodule commits, CONFIG, make goals, user, host.
This happens for plain `make` too; `BUILD_HISTORY=0` turns it off.

- Cost: a copy of about a third of the build folder (RocketConfig: ~135 MB per
  version) and well under a second, only when the generator reruns. Rebuilding
  the simulator, rerunning tests and a no-op make keep nothing.
- The sbt jar (`.classpath_cache/`) is shared by every build and untouched;
  only what the generator writes is versioned.

```
cy --builds [FOLDER] [CONFIG]            # current and past builds: when, commit, size
cy --builds diff CONFIG [OLD [NEW]]      # files that changed (default: last past vs current)
cy --builds prune --keep N | --older-than 30d [-n]
```

Every version is kept until pruned; the current build never is.

## Parallel jobs

Every make cy starts (`cy ...`, and plain `make` through env.sh's make
function) gets build-setup's compile-job setting, `make_jobs` in its saved
configuration (`cy --config`, build-setup section, "Compile jobs"):

- a number N: `make -jN`;
- `auto` (the default): build-setup's load-aware jobserver, a pool of every
  usable CPU that gives CPUs back while other users' work keeps them busy.
  make and all its sub-makes (Verilator's C++ build, ...) draw from it.

Your own `-j` always wins: `-j8`, `-j`, `--jobs=8`, `-kj8`, or a `-j` already
in `MAKEFLAGS`. cy's first line shows which applied, and the run record
keeps it. A clean Verilator TinyRocketConfig build on 32 CPUs: 22 s with
auto, 91 s with `-j1`.

## Experiments

In Bash and Zsh, `source env.sh` calls `cy --flags --env` to read the
experiment defaults and your saved choices. The shell exports enabled flags
and unsets disabled ones. Plain `make`, `command make`, sbt and scripts
launched from this shell inherit the result. The default for
`FIRESIM_USE_CIRCT` is `1` unless you already exported a value. The FireSim
revision must support this variable for it to change compiler selection.

```sh
cy --flags list
cy --flags disable firesim-use-circt  # unset FIRESIM_USE_CIRCT
cy --flags reset FIRESIM_USE_CIRCT    # restore the original value or default 1
cy --flags enable chisel7             # export USE_CHISEL7=1
cy --flags disable chisel7            # unset USE_CHISEL7
cy --flags reset                      # restore inherited values and defaults
```

Saving in `cy --flags` or running enable, disable or reset updates the
current shell immediately. Other open terminals pick up changes when you
source `env.sh` again. `pixi deactivate` restores the previous environment.
Use the `cy` shell function for live changes. Calling the executable by path
or in a subshell only updates the saved settings for the parent shell.

An explicit Make assignment such as `make FIRESIM_USE_CIRCT=0` wins for that
invocation. Without activation, `cy` still passes experiment assignments to
Makefiles that advertise them.

## Runs and archives

Every make run started by cy is recorded in `.cy/runs/<id>/`, and so is
plain `make` typed at the top of a make folder (`sims/verilator`, `vlsi`, ...)
in a shell that sourced env.sh: env.sh defines a `make` function that runs
such a build through cy, quietly, with the same output and exit code and
no extra command-line flags from the experiment editor. Everywhere else it is the
real make: other directories, subdirectories of a folder, `-C`/`-f`, dry
runs (`-n`, `-q`, `-p`, `-t`), `--help`/`--version`, sub-makes, and every
script (non-interactive shells never get the function). `command make`
skips it once; `cy --config record-make off` turns it off for new shells.
`cy --runs` shows which runs came from `make` and which from `cy`.

If `make help` reports `No rule to make target '__make'` after an update,
the terminal still has an older `make` function. From `sims/verilator`, run
`source ../../setup/cy/env.sh` once in each affected terminal. This refreshes
the function and completion without rerunning build-setup. Both `make help`
and `cy help` run the simulator's help target there. Use `cy --help` for the
cy command list.

Each record holds
`output.log` (everything it printed, while it still scrolls by normally
through a pseudo-terminal, colors and Ctrl-C included) and `run.json` (the
command, exit code, timing, host, experiments, git commit with dirty files
and submodule commits, and every file in the folder the run created or
changed). "Changed" means modified while the run was going: two runs in the
same folder at the same time each pick up the other's files too.

`cy --archive` turns a run into one zip in `archives/`, named
`<date>-<time>_<folder>_<command>_<CONFIG>.zip`:

```
run.json  output.log  manifest.json  files/sims/verilator/output/.../rv64ui-p-simple.out ...
```

- Deflate level 6, zip's usual default: nearly all of level 9's size gain in a
  fraction of the time. Files that are already compressed (`.gz`, `.fst`,
  `.jar`, images, ...) are stored as they are.
- Build intermediates (`.o`, `.a`, `.so`, `.d`, `.class`) are left out, and so
  is any file over `archive-max-file` (100M; usually waveforms). The manifest
  lists everything left out, with its size and why.
- `cy --config auto-archive on` archives every run when it finishes;
  `cy --archive-after ...` / `cy --no-archive ...` override that for one run.

## Settings

`cy --config` stores cy preferences in `~/.chipyard-cy.ini` or `$CY_CONFIG`.
The setup section loads the first file found via `$CHIPYARD_SETUP_CONFIG`,
the checkout's `.chipyard-setup.ini`, then `~/.chipyard-setup.ini`. Changes
default to the checkout, even when the form loaded a home file.
Commit the checkout's `.chipyard-setup.ini` to share those setup choices
with other clones. Personal cy preferences remain separate.

| Setting | Default | |
|---|---|---|
| `record-make` | `on` | Record plain `make` runs too (the env.sh `make` function; new shells). |
| `completion` | `on` | Tab completion, loaded by `setup/cy/env.sh` in bash and zsh (new shells). |
| `hyperlinks` | `auto` | Doc links in `cy --tree` as short clickable titles (terminal hyperlinks). `auto` uses them on a terminal that passes them through, and otherwise prints the full URLs, which terminals make clickable themselves. tmux passes hyperlinks only with `set -as terminal-features ',*:hyperlinks'` (tmux 3.4+) in `~/.tmux.conf`; cy asks tmux. GNU screen never does. `on` forces them; `off` always prints URLs. |
| `auto-archive` | `off` | Archive each run when it finishes. |
| `archive-dir` | `<chipyard>/archives` | Where archives go. |
| `archive-max-file` | `100M` | Bigger files are listed, not stored (`0` = no limit). |
| `docs-url` | `https://chipyard.readthedocs.io/en/latest/` | Docs the links point at (for a release, or a local build). |

## Layout (under setup/cy/)

| Path | |
|---|---|
| `bin/cy` | Entry point (Python 3.8+, standard library only). |
| `env.sh` | Sourced by `scripts/pixi-env.sh`. Sets PATH, completion, experiment exports and the `cy` and `make` functions. |
| `completion/cy.bash`, `cy.zsh` | Thin shell glue; candidates come from `cy --internal-complete`. |
| `cytool/repo.py` | Checkout root, make folders, short names. |
| `cytool/makedb.py`, `introspect.mk` | Asking make what a folder offers. |
| `cytool/docs.py` | rst index, doc URLs and anchors. |
| `cytool/configs.py` | `CONFIG=` names from the Scala sources. |
| `cytool/settings.py` | Settings and experiment states. |
| `cytool/runner.py` | Running make, logging, run records. |
| `cytool/builds.py` | Listing, comparing and pruning kept builds (`cy --builds`). |
| `cytool/jobs.py` | The -j each run gets (build-setup's make_jobs, load-aware when auto). |
| `cytool/archive.py` | Zips. |
| `cytool/complete.py` | Completion candidates. |
| `cytool/tui.py` | The `cy --config` / `cy --flags` editors (curses). |
| `cytool/main.py` | Command line, and the `make` function's entry (`cy --internal-make`). |
