import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
CODEX_ROOT = REPO_ROOT / "codex"
AGENT_ROOT = CODEX_ROOT / "agents"
AGENT_CONTRACTS = {
    "advisor": ("gpt-6.3-astra", "high"),
    "explorer": ("gpt-6-luna", "medium"),
    "worker": ("gpt-6.3-astra", "medium"),
}
REQUIRED_STRING_FIELDS = (
    "name",
    "description",
    "model",
    "model_reasoning_effort",
    "developer_instructions",
)


class PortableConfigTests(unittest.TestCase):
    def _copy_portable_repo(self, destination):
        shutil.copytree(CODEX_ROOT, destination / "codex")
        shutil.copytree(REPO_ROOT / "scripts", destination / "scripts")

    def _run_bash_script(self, repo_root, script_name, codex_home, check=True, args=()):
        environment = os.environ.copy()
        environment["CODEX_HOME"] = str(codex_home)
        return subprocess.run(
            ["bash", str(repo_root / "scripts" / script_name), *args],
            cwd=repo_root,
            env=environment,
            check=check,
            capture_output=True,
            text=True,
        )

    def _verify(self, repo, home):
        return subprocess.run(
            [sys.executable, str(repo / "scripts/portable_config.py"),
             "verify", "--codex-home", str(home)],
            cwd=repo, capture_output=True, text=True,
        )

    def _tree_state(self, *roots):
        return {path: (path.read_bytes(), path.stat().st_mtime_ns)
                for root in roots for path in root.rglob("*") if path.is_file()}

    def test_installable_files_and_agent_contracts(self):
        installed_files = sorted(
            path.relative_to(CODEX_ROOT)
            for path in CODEX_ROOT.rglob("*")
            if path.is_file()
        )
        self.assertEqual(
            installed_files,
            [
                Path("AGENTS.md"),
                Path("agents/advisor.toml"),
                Path("agents/explorer.toml"),
                Path("agents/worker.toml"),
                Path("config.shared.toml"),
            ],
        )

        for name, (model, effort) in AGENT_CONTRACTS.items():
            with self.subTest(agent=name):
                data = tomllib.loads(
                    (AGENT_ROOT / f"{name}.toml").read_text(encoding="utf-8")
                )
                for field in REQUIRED_STRING_FIELDS:
                    self.assertIsInstance(data.get(field), str)
                    self.assertTrue(data[field].strip())
                self.assertEqual(data["name"], name)
                self.assertEqual(data["model"], model)
                self.assertEqual(data["model_reasoning_effort"], effort)

    def test_shared_defaults(self):
        shared = tomllib.loads((CODEX_ROOT / "config.shared.toml").read_text())
        desktop = shared.pop("desktop")
        self.assertEqual(desktop["localeOverride"], "ko-KR")
        for theme in ("appearanceLightChromeTheme", "appearanceDarkChromeTheme"):
            self.assertIn("D2Coding", desktop[theme]["fonts"]["code"])
        self.assertEqual(shared, {
            "default_permissions": ":danger-full-access", "approval_policy": "never",
            "features": {"memories": True, "omit_skill_descriptions": False},
            "model": "gpt-6.3-astra", "model_reasoning_effort": "medium",
            "agents": {"max_concurrent_threads_per_session": 6,
                       "default_subagent_model": "gpt-6.3-astra",
                       "default_subagent_reasoning_effort": "medium"},
            "memories": {"extract_model": "gpt-6-luna",
                         "consolidation_model": "gpt-6.1-terra"},
        })

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_installer_installs_reinstalls_and_preserves_local_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            repo_root = temp_root / "repo"
            codex_home = temp_root / ".codex"
            agent_root = codex_home / "agents"
            self._copy_portable_repo(repo_root)
            agent_root.mkdir(parents=True)

            stale_names = [
                "executor.toml",
                "code_mapper.toml",
                "decision_reviewer.toml",
                "docs_researcher.toml",
                "frontend_worker.toml",
                "reviewer.toml",
                "routine_worker.toml",
                "verification_worker.toml",
            ]
            for name in stale_names:
                (agent_root / name).write_text("stale\n", encoding="utf-8")
            (agent_root / "worker.toml").write_text("old worker\n", encoding="utf-8")
            personal_agent = agent_root / "personal.toml"
            personal_agent.write_text("personal\n", encoding="utf-8")
            state_path = codex_home / ".portable-config-agent-files"
            state_path.write_text(
                "\n".join([*stale_names, "worker.toml", "../outside.toml"]) + "\n",
                encoding="utf-8",
            )
            config_path = codex_home / "config.toml"
            config_path.write_text(
                'sentinel = true\napproval_policy = "on-request"\n'
                'approvals_reviewer = "user"\nsandbox_mode = "read-only"\n'
                '[sandbox_workspace_write]\nnetwork_access = false\n'
                '[agents.personal]\nmodel = "personal-model"\n',
                encoding="utf-8",
            )

            result = self._run_bash_script(repo_root, "install.sh", codex_home)
            self.assertIn("Verified managed files and declared shared settings.", result.stdout)
            self._run_bash_script(repo_root, "install.sh", codex_home)

            self.assertEqual(
                (codex_home / "AGENTS.md").read_bytes(),
                (repo_root / "codex" / "AGENTS.md").read_bytes(),
            )
            for name in AGENT_CONTRACTS:
                filename = f"{name}.toml"
                self.assertEqual(
                    (agent_root / filename).read_bytes(),
                    (repo_root / "codex" / "agents" / filename).read_bytes(),
                )
            for name in stale_names:
                self.assertFalse((agent_root / name).exists())
            self.assertEqual(personal_agent.read_text(encoding="utf-8"), "personal\n")
            self.assertEqual(
                state_path.read_text(encoding="utf-8").splitlines(),
                [f"{name}.toml" for name in AGENT_CONTRACTS],
            )
            config = tomllib.loads(config_path.read_text(encoding="utf-8"))
            self.assertTrue(config.pop("sentinel"))
            self.assertEqual(config.pop("approvals_reviewer"), "user")
            self.assertEqual(config["agents"].pop("personal"), {"model": "personal-model"})
            self.assertEqual(config, tomllib.loads((CODEX_ROOT / "config.shared.toml").read_text()))

    def _config_case(self, local, shared=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        repo, home = root / "repo", root / "home"
        self._copy_portable_repo(repo)
        shutil.copytree(CODEX_ROOT, home)
        (home / "config.toml").write_text(local, encoding="utf-8")
        if shared is not None:
            (repo / "codex/config.shared.toml").write_text(shared, encoding="utf-8")
        return repo, home

    def test_shared_desktop_merges_only_named_leaves_and_rejects_legacy_drift(self):
        local = ('[desktop]\nselected-avatar-id = "private"\n'
                 '[desktop.appearanceDarkChromeTheme.fonts]\nui = "old"\ncustom = "private"\n'
                 '[features]\ncustom = false\n')
        repo, home = self._config_case(local)
        script = str(repo / "scripts/portable_config.py")
        for action in ("install", "sync"):
            subprocess.run([sys.executable, script, action, "--codex-home", str(home)], check=True)
        config = (home / "config.toml").read_text()
        data = tomllib.loads(config)
        self.assertEqual(data["desktop"]["selected-avatar-id"], "private")
        self.assertEqual(data["desktop"]["appearanceDarkChromeTheme"]["fonts"]["custom"], "private")
        self.assertFalse(data["features"]["custom"])
        self.assertEqual(tomllib.loads((repo / "codex/config.shared.toml").read_text()),
                         tomllib.loads((CODEX_ROOT / "config.shared.toml").read_text()))
        for key, value in (("sandbox_mode", '"read-only"'), ("sandbox_workspace_write", '{}')):
            (home / "config.toml").write_text(f"{key} = {value}\n" + config)
            result = self._verify(repo, home)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f"Conflicting legacy setting: config.toml:{key}", result.stderr)

    def test_verify_is_read_only_and_compares_only_declared_keys(self):
        local = ('model = "shared"\nmodel_reasoning_effort = false\n'
                 'secret = "private-token"\n[agents]\ncustom = true\n'
                 'default_subagent_model = "private-model"\n')
        repo, home = self._config_case(local, 'model = "shared"\n')
        (home / "agents/personal.toml").write_text("personal\n")
        before = self._tree_state(repo, home)
        result = self._verify(repo, home)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, self._tree_state(repo, home))
        for identity in ("Host:", "OS:", f"Source repository: {repo.resolve()}",
                         "Source HEAD revision: unknown", f"Codex home: {home.resolve()}",
                         "Observed at (UTC):"):
            self.assertIn(identity, result.stdout)
        self.assertNotIn("private-token", result.stdout + result.stderr)
        self.assertNotIn("private-model", result.stdout + result.stderr)

    def test_verify_reports_missing_files_without_writing(self):
        for relative in ("config.toml", "AGENTS.md",
                         *(f"agents/{name}.toml" for name in AGENT_CONTRACTS)):
            with self.subTest(file=relative):
                repo, home = self._config_case('model = "shared"\n', 'model = "shared"\n')
                (home / relative).unlink()
                before = self._tree_state(repo, home)
                result = self._verify(repo, home)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Missing file: {relative}", result.stderr)
                self.assertEqual(before, self._tree_state(repo, home))
        repo, home = self._config_case("")
        shutil.rmtree(home)
        self.assertNotEqual(self._verify(repo, home).returncode, 0)
        self.assertFalse(home.exists())

    def test_verify_reports_byte_drift_in_each_managed_file(self):
        for relative in ("AGENTS.md",
                         *(f"agents/{name}.toml" for name in AGENT_CONTRACTS)):
            with self.subTest(file=relative):
                repo, home = self._config_case('model = "shared"\n', 'model = "shared"\n')
                with (home / relative).open("ab") as stream:
                    stream.write(b"\n# local change\n")
                before = self._tree_state(repo, home)
                result = self._verify(repo, home)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"File mismatch: {relative}", result.stderr)
                self.assertEqual(before, self._tree_state(repo, home))

    def test_verify_reports_declared_key_drift_without_values(self):
        cases = [
            ('model = "private-value"\n', 'model = "shared"\n', "Key mismatch: config.toml:model"),
            ('secret = "private-value"\n', 'model = "shared"\n', "Missing key: config.toml:model"),
            ('[agents]\ndefault_subagent_model = "private-value"\n',
             '[agents]\ndefault_subagent_model = "shared"\n',
             "Key mismatch: config.toml:agents.default_subagent_model"),
            ('[agents]\nmax_concurrent_threads_per_session = true\n',
             '[agents]\nmax_concurrent_threads_per_session = 1\n',
             "Key mismatch: config.toml:agents.max_concurrent_threads_per_session"),
            ('agents = "private-value"\n', '[agents]\ndefault_subagent_model = "shared"\n',
             "Missing key: config.toml:agents.default_subagent_model"),
        ]
        for local, shared, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic):
                repo, home = self._config_case(local, shared)
                before = self._tree_state(repo, home)
                result = self._verify(repo, home)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(diagnostic, result.stderr)
                self.assertNotIn("private-value", result.stdout + result.stderr)
                self.assertEqual(before, self._tree_state(repo, home))

    def test_verify_rejects_unreadable_config_content_without_echoing_it(self):
        for relative in ("config.toml", "codex/config.shared.toml"):
            with self.subTest(file=relative):
                repo, home = self._config_case('model = "shared"\n', 'model = "shared"\n')
                path = home / relative if relative == "config.toml" else repo / relative
                path.write_text('model = "private-value" invalid\n')
                before = self._tree_state(repo, home)
                result = self._verify(repo, home)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Invalid TOML: {relative}", result.stderr)
                self.assertNotIn("private-value", result.stdout + result.stderr)
                self.assertEqual(before, self._tree_state(repo, home))

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_verify_shell_wrapper_honors_explicit_home_and_exit_code(self):
        repo, home = self._config_case('model = "shared"\n', 'model = "shared"\n')
        result = self._run_bash_script(repo, "verify.sh", home / "missing", args=("--codex-home", str(home)))
        self.assertIn(f"Codex home: {home.resolve()}", result.stdout)
        result = self._run_bash_script(repo, "verify.sh", home / "missing", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((home / "missing").exists())

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_merge_preserves_comments_unmanaged_and_is_idempotent(self):
        local = ('# personal\nmodel = "old" # model note\n'
                 'model_reasoning_effort = "low" # retained\n'
                 '[agents] # agents note\ncustom = true # custom note\n'
                 'default_subagent_model = "old-sub" # sub note\n'
                 '[projects."/private/work"]\ntrust_level = "trusted" # trust note\n')
        repo, home = self._config_case(local, 'model = "new"\n[agents]\ndefault_subagent_model = "new-sub"\n')
        self._run_bash_script(repo, "install.sh", home)
        first = (home / "config.toml").read_text()
        self._run_bash_script(repo, "install.sh", home)
        self.assertEqual(first, (home / "config.toml").read_text())
        for comment in ("# personal", "# model note", "# retained", "# agents note", "# custom note", "# sub note", "# trust note"):
            self.assertIn(comment, first)
        data = tomllib.loads(first)
        self.assertEqual(data["model"], "new")
        self.assertEqual(data["model_reasoning_effort"], "low")
        self.assertEqual(data["agents"], {"custom": True, "default_subagent_model": "new-sub"})
        self.assertEqual(data["projects"]["/private/work"]["trust_level"], "trusted")

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_extract_only_present_whitelisted_values(self):
        local = ('model = "future-model" # private comment\nsecret = "token"\n'
                 '[agents]\nmax_concurrent_threads_per_session = 9\n'
                 '[agents.personal]\nmodel = "private"\n[plugins]\nenabled = true\n'
                 '[memories]\nextract_model = "local-extractor"\ngenerate_memories = false\n')
        repo, home = self._config_case(local)
        self._run_bash_script(repo, "sync-from-local.sh", home)
        shared = (repo / "codex/config.shared.toml").read_text()
        self.assertEqual(tomllib.loads(shared), {
            "model": "future-model", "agents": {"max_concurrent_threads_per_session": 9},
            "memories": {"extract_model": "local-extractor"},
        })
        self.assertNotIn("private", shared)
        self.assertNotIn("token", shared)
        self.assertEqual((home / "config.toml").read_text(), local)
        self._run_bash_script(repo, "sync-from-local.sh", home)
        self.assertEqual((repo / "codex/config.shared.toml").read_text(), shared)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_memory_models_install_verify_and_sync_preserve_local_controls(self):
        local = ('[features]\nmemories = false\n'
                 '[memories] # local policy\n'
                 'extract_model = "old-extractor" # extractor note\n'
                 'consolidation_model = "old-consolidator" # consolidator note\n'
                 'generate_memories = false\nuse_memories = false\n'
                 'max_rollout_age_days = 7\n')
        repo, home = self._config_case(local)
        self._run_bash_script(repo, "install.sh", home)
        first = (home / "config.toml").read_text()
        config = tomllib.loads(first)
        self.assertEqual(config["features"], {"memories": True, "omit_skill_descriptions": False})
        self.assertEqual(config["memories"], {
            "extract_model": "gpt-6-luna", "consolidation_model": "gpt-6.1-terra",
            "generate_memories": False, "use_memories": False, "max_rollout_age_days": 7,
        })
        for comment in ("# local policy", "# extractor note", "# consolidator note"):
            self.assertIn(comment, first)
        self._run_bash_script(repo, "install.sh", home)
        self.assertEqual((home / "config.toml").read_text(), first)
        for field, model in (("extract_model", "gpt-6-luna"),
                             ("consolidation_model", "gpt-6.1-terra")):
            with self.subTest(field=field):
                (home / "config.toml").write_text(first.replace(model, "drifted-model"))
                result = self._verify(repo, home)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"Key mismatch: config.toml:memories.{field}", result.stderr)
        (home / "config.toml").write_text(first)
        self.assertEqual(self._verify(repo, home).returncode, 0)
        self._run_bash_script(repo, "sync-from-local.sh", home)
        exported = tomllib.loads((repo / "codex/config.shared.toml").read_text())
        self.assertEqual(exported, tomllib.loads((CODEX_ROOT / "config.shared.toml").read_text()))
        self.assertEqual((home / "config.toml").read_text(), first)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_invalid_toml_and_unknown_shared_reject_before_writes(self):
        cases = [
            ('model = "one"\nmodel = "two"\n', None),
            ('model = [\n', None),
            ('model = "local"\n', 'model = "one"\nmodel = "two"\n'),
            ('', '[desktop]\nselected-avatar-id = "private"\n'),
            ('', '[desktop]\nenabled-reasoning-efforts = [1]\n'),
            ('', '[desktop.appearanceDarkChromeTheme.fonts]\ncustom = "private"\n'),
            ('model = "local"\n', '[plugins]\nenabled = true\n'),
            ('model = "local"\n', '[agents.personal]\nmodel = "private"\n'),
            ('model = "local"\n', 'memories = "invalid"\n'),
            ('model = "local"\n', '[memories]\nextract_model = false\n'),
            ('model = "local"\n', '[memories]\ngenerate_memories = true\n'),
        ]
        for local, shared in cases:
            for script in ("install.sh", "sync-from-local.sh"):
                with self.subTest(local=local, shared=shared, script=script):
                    repo, home = self._config_case(local, shared)
                    (home / "AGENTS.md").write_text("changed local guidance\n")
                    before = {path: path.read_bytes() for base in (repo / "codex", home) for path in base.rglob("*") if path.is_file()}
                    result = self._run_bash_script(repo, script, home, check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual({path: path.read_bytes() for path in before}, before)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_invalid_worker_rejects_install_and_sync_before_writes(self):
        for script in ("install.sh", "sync-from-local.sh"):
            with self.subTest(script=script):
                repo, home = self._config_case('model = "local"\n')
                source = repo / "codex" if script == "install.sh" else home
                (source / "agents/worker.toml").write_text('name = "worker"\n')
                before = {path: path.read_bytes() for base in (repo / "codex", home)
                          for path in base.rglob("*") if path.is_file()}
                result = self._run_bash_script(repo, script, home, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("worker.toml", result.stderr)
                self.assertEqual({path: path.read_bytes() for path in before}, before)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_empty_shared_retains_all_local_values(self):
        local = 'model = "retained" # local\n[agents]\ndefault_subagent_model = "retained-sub"\n'
        repo, home = self._config_case(local, "# no declarations\n")
        self._run_bash_script(repo, "install.sh", home)
        self.assertEqual((home / "config.toml").read_text(), local)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_missing_local_config_can_install_but_sync_rejects(self):
        for script in ("install.sh", "sync-from-local.sh"):
            with self.subTest(script=script):
                repo, home = self._config_case("")
                (home / "config.toml").unlink()
                before = (repo / "codex/config.shared.toml").read_bytes()
                result = self._run_bash_script(repo, script, home, check=False)
                if script == "install.sh":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(tomllib.loads((home / "config.toml").read_text()), tomllib.loads((CODEX_ROOT / "config.shared.toml").read_text()))
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("config.toml", result.stderr)
                    self.assertEqual((repo / "codex/config.shared.toml").read_bytes(), before)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_sync_copies_only_managed_agents(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            repo_root = temp_root / "repo"
            codex_home = temp_root / ".codex"
            local_agents = codex_home / "agents"
            self._copy_portable_repo(repo_root)
            local_agents.mkdir(parents=True)

            (codex_home / "AGENTS.md").write_text("local guidance\n", encoding="utf-8")
            for name in AGENT_CONTRACTS:
                filename = f"{name}.toml"
                source = AGENT_ROOT / filename
                (local_agents / filename).write_text(
                    source.read_text(encoding="utf-8") + "\n# local\n",
                    encoding="utf-8",
                )
            (local_agents / "personal.toml").write_text("personal\n", encoding="utf-8")
            (codex_home / "config.toml").write_text("", encoding="utf-8")

            self._run_bash_script(repo_root, "sync-from-local.sh", codex_home)

            self.assertEqual(
                (repo_root / "codex" / "AGENTS.md").read_text(encoding="utf-8"),
                "local guidance\n",
            )
            for name in AGENT_CONTRACTS:
                filename = f"{name}.toml"
                self.assertEqual(
                    (repo_root / "codex" / "agents" / filename).read_bytes(),
                    (local_agents / filename).read_bytes(),
                )
            self.assertFalse((repo_root / "codex" / "agents" / "personal.toml").exists())

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_sync_missing_input_does_not_partially_update(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            repo_root = temp_root / "repo"
            codex_home = temp_root / ".codex"
            local_agents = codex_home / "agents"
            self._copy_portable_repo(repo_root)
            local_agents.mkdir(parents=True)

            before_guidance = (repo_root / "codex" / "AGENTS.md").read_bytes()
            before_worker = (repo_root / "codex" / "agents" / "worker.toml").read_bytes()
            (codex_home / "AGENTS.md").write_text("new guidance\n", encoding="utf-8")
            (codex_home / "config.toml").write_text("", encoding="utf-8")
            shutil.copy2(AGENT_ROOT / "worker.toml", local_agents / "worker.toml")

            result = self._run_bash_script(
                repo_root, "sync-from-local.sh", codex_home, check=False
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("advisor.toml", result.stderr)
            self.assertEqual(
                (repo_root / "codex" / "AGENTS.md").read_bytes(), before_guidance
            )
            self.assertEqual(
                (repo_root / "codex" / "agents" / "worker.toml").read_bytes(),
                before_worker,
            )


if __name__ == "__main__":
    unittest.main()
