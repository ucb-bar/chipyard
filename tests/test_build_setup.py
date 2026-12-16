"""Offline regression tests for build-setup and cy --config."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "setup"))
sys.path.insert(0, str(ROOT / "setup/cy"))

from cysetup import config, main, plan, step_logs, tui
from cysetup.components import Component, STEPS
from cytool import jobs, repo


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "chipyard"
        self.root.mkdir()
        self.local = self.root / config.FILENAME
        self.home = Path(tmp.name) / config.FILENAME
        env = patch.dict(os.environ, HOME=tmp.name, CY_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(config.ENV_VAR, None)
        repo.find_root.cache_clear()
        self.addCleanup(repo.find_root.cache_clear)
        for name in ("common.mk", "variables.mk", "build.sbt"):
            (self.root / name).touch()

    def test_lookup_and_make_jobs(self):
        for path, count in ((self.home, 2), (self.local, 3), (self.root / "alternate.ini", 4)):
            path.write_text(f"[setup]\nmake_jobs = {count}\n")
            if count == 4:
                os.environ[config.ENV_VAR] = path.name
            self.assertEqual(config.find_config(None, self.root), str(path))
            self.assertEqual(jobs.setting(), (count, str(path)))
        self.assertEqual(config.find_config(str(self.home), self.root), str(self.home))
        with self.assertRaises(SystemExit):
            config.find_config("missing.ini", self.root)
        os.environ[config.ENV_VAR] = "missing.ini"
        self.assertEqual(jobs.setting(), (3, str(self.local)))

    def test_form_overrides_home_and_saves_locally(self):
        original = "[setup]\npreset = minimal\nmake_jobs = 2\n"
        self.home.write_text(original)
        comps = {"toolchains/example": Component("toolchains/example", group="toolchain")}
        def edit(cfg, components, root):
            self.assertEqual(cfg.source, str(self.home))
            cfg.make_jobs = 4
            cfg.choices["toolchains/example"] = "clone"
            return True
        with patch.object(main, "interactive", return_value=True), patch.object(tui, "pick", side_effect=edit):
            cfg, _, prompted = main.choose_config(main.parse([]), comps, self.root)
        self.assertFalse(self.local.exists())
        with patch("builtins.input", side_effect=["y", ""]):
            main.save_after_run(cfg, comps, self.root, prompted)
        self.assertEqual(self.home.read_text(), original)
        saved = config.load(str(self.local))
        self.assertEqual(saved.make_jobs, 4)
        self.assertEqual(saved.choices["toolchains/example"], "clone")
        with patch.object(main, "interactive", return_value=True), patch.object(tui, "pick", return_value=True) as pick:
            cfg, _, _ = main.choose_config(main.parse([]), comps, self.root)
            self.assertEqual(cfg.source, str(self.local))
            self.assertEqual(pick.call_count, 1)
            for flags in (["-n"], ["--no-prompt"], ["--dry-run"], ["--preset", "minimal"]):
                self.assertFalse(main.choose_config(main.parse(flags), comps, self.root)[2])
            self.assertEqual(pick.call_count, 1)
        cfg.make_jobs = 6
        with patch("builtins.input", return_value="n"):
            main.save_after_run(cfg, comps, self.root, True)
        other = self.root / "custom.ini"
        with patch("builtins.input", side_effect=["y", str(other)]):
            main.save_after_run(cfg, comps, self.root, True)
        self.assertEqual(config.load(str(other)).make_jobs, 6)
        self.assertEqual(config.load(str(self.local)).make_jobs, 4)

    def make_checkout(self):
        self.command("git", "init", "-q")
        (self.root / "scripts").mkdir()
        (self.root / "setup").mkdir()
        for name in ("scripts/utils.sh", "scripts/build-setup.sh", "scripts/replace-content.py",
                     "setup/chipyard-setup.py", ".gitignore"):
            shutil.copy(ROOT / name, self.root / name)
        (self.root / "setup/cysetup").symlink_to(ROOT / "setup/cysetup")
        (self.root / "scripts/build-toolchain-extra.sh").write_text("exit 0\n")
        tags = self.root / "scripts/gen-tags.sh"
        tags.write_text("#!/bin/sh\necho 'tag output'\nexit 0\n")
        tags.chmod(0o755)
        return tags

    def command(self, *command, status=0):
        result = subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout

    def test_step_logs_and_run_overrides(self):
        tags = self.make_checkout()
        flags = [v for _, n, _ in STEPS if n != 4 for v in ("--skip", str(n))]
        build = ["bash", "scripts/build-setup.sh", *flags]
        latest = self.root / "setup/logs/latest"
        self.command(*build, "--dry-run")
        self.assertFalse(latest.exists())
        self.assertFalse(self.local.exists())
        self.command(*build, "--make-jobs", "3")
        self.assertEqual(config.load(str(latest / "config.ini")).make_jobs, 3)
        self.assertEqual(config.load(str(self.local)).make_jobs, config.AUTO)
        self.assertIn("[ctags] tag output", (latest / "steps/04-ctags.log").read_text())
        self.assertIn("tag output", (latest / "ctags.log").read_text())
        self.assertIn("tag output", (self.root / "build-setup.log").read_text())
        self.command("git", "check-ignore", config.FILENAME, status=1)
        self.command("git", "check-ignore", str(latest.resolve() / "config.ini"))
        before = latest.resolve()
        self.local.write_text("[setup]\npreset = minimal\n")
        tags.write_text("#!/bin/sh\necho 'failed task'\nexit 7\n")
        self.command(*build, "--preset", "full", status=1)
        self.assertNotEqual(before, latest.resolve())
        self.assertIn("FAILED", (latest / "steps/04-ctags.log").read_text())
        self.assertEqual(self.local.read_text(), "[setup]\npreset = minimal\n")
        self.command(*build, "--serial", status=7)
        self.assertIn("failed task", (latest / "steps/04-ctags.log").read_text())

    def test_committed_setup_follows_clone(self):
        self.make_checkout()
        self.home.write_text("[setup]\npreset = full\nmake_jobs = 8\n")
        config.save(config.SetupConfig(preset="minimal"), {}, str(self.local))
        self.command("git", "add", ".gitignore", config.FILENAME)
        self.command("git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                     "commit", "-qm", "Share setup choices")
        clone = self.root.parent / "another-checkout"
        self.command("git", "clone", "-q", ".", str(clone))
        cfg, _, _ = main.choose_config(main.parse(["--no-prompt"]), {}, clone)
        self.assertEqual(cfg.source, str(clone / config.FILENAME))
        self.assertEqual(cfg.preset, "minimal")
        self.assertEqual(cfg.make_jobs, config.AUTO)

    def test_sbt_excludes_previously_cloned_generators(self):
        ara = self.root / "generators/ara"
        ara.mkdir(parents=True)
        (ara / ".git").touch()
        (ara / "local.scala").write_text("local edits")
        comps = {p: Component(p, sbt_generator=True) for p in ("generators/ara", "generators/gemmini")}
        cfg = config.SetupConfig(preset="minimal", choices={"generators/gemmini": "on"})
        sel = config.resolve(cfg, comps, str(self.root))
        setup = plan.Plan(str(self.root), cfg, sel, comps, plan.Options(), str(self.root))
        with patch.object(plan, "SbtServer") as server, patch.object(plan, "_sbt_batch") as batch:
            server.return_value.start.side_effect = plan.SbtError("batch only")
            plan.run_sbt_lane(Mock(env={}), setup)
            self.assertEqual(server.call_args.args[1]["CHIPYARD_SBT_GENERATORS"], "gemmini")
            self.assertEqual(batch.call_args.args[2]["CHIPYARD_SBT_GENERATORS"], "gemmini")
        selection = self.root / ".cy/sbt-generators"
        setup.save_sbt_generators()
        self.assertEqual(selection.read_text().strip(), "gemmini")
        os.utime(selection, (10, 10))
        setup.save_sbt_generators()
        self.assertEqual(selection.stat().st_mtime, 10)
        cfg.choices.clear()
        setup.sel = config.resolve(cfg, comps, str(self.root))
        setup.save_sbt_generators()
        self.assertEqual(selection.read_text().strip(), "")
        self.assertEqual((ara / "local.scala").read_text(), "local edits")

    def test_grouping(self):
        for name, step in (("git-init", "submodules"), ("clone:generators/extra", "submodules"),
                           ("toolchain:pk", "toolchain"), ("sbt", "precompile"),
                           ("firesim:platforms", "firesim"), ("firesim-precompile", "firesim-precompile")):
            self.assertEqual(step_logs.task_step(name), step)

    def test_partial_setup_keeps_gitlinks(self):
        self.make_checkout()
        origin = self.root.parent / "source"
        self.command("git", "init", "-q", str(origin))
        (origin / "file").write_text("example")
        self.command("git", "-C", str(origin), "add", "file")
        self.command("git", "-C", str(origin), "-c", "user.name=Test", "-c", "user.email=test@example.org",
                     "commit", "-qm", "source")
        for name in ("selected", "other"):
            self.command("git", "-c", "protocol.file.allow=always", "submodule", "add", "-q",
                         str(origin), "software/" + name)
        self.command("git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "links")
        tree = self.command("git", "write-tree")
        self.command("git", "submodule", "deinit", "--all")
        self.home.write_text("[setup]\npreset = minimal\n[submodules]\nsoftware/selected = on\n")
        flags = [v for _, n, _ in STEPS if n != 2 for v in ("--skip", str(n))]
        self.command("bash", "scripts/build-setup.sh", *flags)
        self.assertTrue((self.root / "software/selected/file").exists())
        self.assertFalse((self.root / "software/other/file").exists())
        self.assertEqual(self.command("git", "write-tree"), tree)
        self.assertEqual(self.command("git", "diff", "HEAD", "--", ".gitmodules", "software"), "")
        log = (self.root / "setup/logs/latest/steps/02-submodules.log").read_text()
        self.assertIn("[git-init]", log)
        self.assertIn("[clone:software/selected]", log)
        self.assertNotIn("software/other", log)

    def test_reload_make_function_in_open_shell(self):
        self.make_checkout()
        shutil.copytree(ROOT / "setup/cy", self.root / "setup/cy", ignore=shutil.ignore_patterns("__pycache__"))
        folder = self.root / "sims/example"
        folder.mkdir(parents=True)
        (folder / "Makefile").write_text(".PHONY: help\nhelp:\n\t@echo simulator-help\n")
        self.command("git", "add", "sims/example/Makefile")
        self.local.write_text("[setup]\nmake_jobs = 1\n")
        # A shell opened before the flag-only CLI change still passes __make.
        script = """
            _CY_MAKE_BIN="$CY_ROOT/setup/cy/bin/cy"
            function make { "$_CY_MAKE_BIN" __make "$@"; }
            source ../../setup/cy/env.sh || exit 1
            make help
        """
        for shell, flags in (("bash", ["--noprofile", "--norc"]), ("zsh", ["-f"])):
            with self.subTest(shell=shell):
                if not shutil.which(shell):
                    self.skipTest(f"{shell} unavailable")
                result = subprocess.run([shell, *flags, "-ic", script], cwd=folder, text=True,
                                        capture_output=True, timeout=20, env=dict(os.environ, TERM="xterm"))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stdout.strip(), "simulator-help")
                self.assertNotIn("__make", result.stderr)

    def test_cy_flags_and_make_targets(self):
        self.make_checkout()
        folder = self.root / "sims/example"
        folder.mkdir(parents=True)
        targets = "config flags tree docs runs builds archive completion help __make __shell __complete"
        (folder / "Makefile").write_text(f".PHONY: {targets}\n{targets}:\n\t@echo target-$@\n")
        self.command("git", "add", "sims/example/Makefile")
        self.local.write_text("[setup]\npreset = minimal\nmake_jobs = 1\n")
        cy = str(ROOT / "setup/cy/bin/cy")
        def run_here(*args):
            return subprocess.check_output([cy, *args], cwd=folder, text=True, stderr=subprocess.STDOUT,
                                           timeout=20)
        self.assertIn("saved: preset minimal", run_here("--config", "list"))
        self.assertIn("target-config", self.command(cy, "example", "config"))
        self.assertIn("target-config", run_here("--internal-make", "config"))
        for target in targets.split():
            with self.subTest(target=target):
                self.assertIn("target-" + target, run_here(target))
        self.assertIn("--config", run_here("--internal-complete", "bash", "8", "cy --con", ":="))
        self.assertIn("config\t", run_here("--internal-complete", "zsh", "1", "cy", "con"))
        self.assertIn("completion\t", run_here("--internal-complete", "zsh", "2", "cy", "--config", ""))
