"""Progressive discovery and installed bindings; only confirmed recipes install code."""

import json
from functools import lru_cache
from pathlib import Path
import re
import subprocess
import sys
import time

from .backends.adapters import Benchlab
from .backends.command import CommandFailed
from .backends.imaging import provider_id
from . import capability_catalog
from .environments import Environments
from .host_jobs import HostJobs, command
from .projects import identifier
from .scientific_store import Records
from .ssh_jobs import TERMINAL
from .runtime import python_command


def seed():
    """Compatibility facade for the small packaged index and installation recipes."""
    return capability_catalog.release_catalog()


def binding_settings(settings):
    """Hydrate active bindings on both service startup and each numerical runner."""
    for row in Records(settings).list("binding"):
        settings.backend_roots[row["library_id"]] = Path(row["source_path"])
        settings.backend_pythons[row["library_id"]] = row["python_executable"]
        settings.runtime_roots = list(
            dict.fromkeys(
                [*settings.runtime_roots, *map(Path, row.get("runtime_roots", []))]
            )
        )
        settings.source_layout = "export"
    return settings


def _accepts_map_command(source, python, command):
    backend = Benchlab(source, "usct", python_executable=python)
    # argparse checks the subcommand and --dataset choice before handling --help.
    argv = [backend.interpreter(), "-m", backend.module, *command, "--help"]
    try:
        backend.command_runner(argv, cwd=backend.root, env=backend.environment(), timeout_s=30)
    except CommandFailed as error:
        if error.result.returncode != 2:
            raise
        return False
    return True


_frozen_map_command = lru_cache(maxsize=32)(_accepts_map_command)


def require_map_command(binding, *command):
    probe = _frozen_map_command if binding.get("source_manifest") else _accepts_map_command
    if not probe(binding["source_path"], binding["python_executable"], command):
        raise ValueError(
            f"当前 USCT 算法库缺少通用声速图命令（{' '.join(command)}）。"
            "请打开「成像算法库」，为 USCT 关联工作台配套的 BenchLab 源码目录和对应的 Python 解释器，验证后重试。"
        )


def verify_binding_source(binding):
    """Validate new frozen exports; legacy bindings remain explicitly unverified.

    Never trust a manifest's path to select arbitrary content. The declaration is
    checked against the manifest inside the approved source root.
    """
    declared = (binding or {}).get("source_manifest")
    if not declared:
        return None
    from .library_installer import verify_source_snapshot

    digest = declared.get("sha256")
    if not isinstance(digest, str) or binding.get("source_revision") != "sha256-" + digest:
        raise ValueError("Source binding identity does not match its frozen manifest")
    return verify_source_snapshot(binding["source_path"], digest)


class Libraries:
    def __init__(self, settings):
        self.settings, self.records = settings, Records(settings)
        self.environment = Environments(settings)
        self.jobs = HostJobs(settings, "libraries")

    def binding(self, library_id):
        library_id = provider_id(library_id)
        row = self.records.get("binding", library_id)
        if row is None and library_id in self.settings.backend_roots:
            row = {
                "library_id": library_id,
                "source_path": str(self.settings.backend_roots[library_id]),
                "python_executable": self.settings.backend_pythons.get(library_id)
                or self.settings.backend_python
                or (sys.executable if not getattr(sys, "frozen", False) else ""),
                "revision": "legacy",
                "status": "configured_unverified",
            }
        return row

    def snapshot(self, binding):
        if not binding:
            return None
        snapshot = binding.get("catalog_snapshot")
        if snapshot is None and binding.get("catalog_snapshot_id"):
            snapshot = self.records.get("capability_snapshot", binding["catalog_snapshot_id"])
        # Embedded contracts belong to saved runs/bundles, not the active installation.
        # Preserve known v1 contracts for replay; active v1 indexes rediscover as v2.
        frozen = binding.get("catalog_snapshot") is not None
        return snapshot if capability_catalog.matches(snapshot, binding, allow_legacy=frozen) else None

    def ensure_catalog(self, binding):
        """Publish a complete snapshot before linking it from a binding.

        This is an explicit install/attach/detail/freeze operation, never a side
        effect of listing capabilities or starting the application.
        """
        if binding.get("catalog_snapshot") is not None and not self.snapshot(binding):
            raise ValueError("Frozen capability snapshot does not match its source binding")
        snapshot = self.snapshot(binding)
        if snapshot is None:
            verify_binding_source(binding)
            key = capability_catalog.snapshot_id(binding)
            snapshot = self.records.get("capability_snapshot", key)
            if not capability_catalog.matches(snapshot, binding):
                snapshot = capability_catalog.generate(binding)
                snapshot = self.records.put("capability_snapshot", key, snapshot)
        return {**binding, "catalog_snapshot_id": snapshot["id"]}

    def freeze_binding(self, binding):
        """Freeze source and its contract together; callers keep selected rows only."""
        from .library_installer import export_source

        frozen = dict(binding)
        if binding.get("source_manifest") and not binding.get("source_checkout"):
            verify_binding_source(binding)
        else:
            source = binding.get("source_checkout") or binding["source_path"]
            root, revision, manifest = export_source(
                source, self.settings.workspace / "sources" / binding["library_id"],
                binding["library_id"],
            )
            frozen.update(source_checkout=source, source_path=str(root), source_revision=revision,
                          source_manifest={"path": str(root / "source-manifest.json"),
                                           "sha256": manifest["sha256"]})
            if revision != binding.get("source_revision"):
                frozen.pop("catalog_snapshot", None)
                frozen.pop("catalog_snapshot_id", None)
        frozen = self.ensure_catalog(frozen)
        return {**frozen, "catalog_snapshot": self.snapshot(frozen)}

    def _catalog(self):
        release = seed()
        bindings = {row["library_id"]: row for row in self.records.list("binding")}
        for provider in self.settings.backend_roots:
            if provider not in bindings:
                bindings[provider] = self.binding(provider)
        rows, revisions = [], [release["revision"]]
        for provider in release["libraries"]:
            binding = bindings.get(provider)
            snapshot = self.snapshot(binding)
            selected = snapshot["algorithms"] if snapshot else [
                row for row in release["algorithms"] if provider_id(row["library_id"]) == provider]
            metadata = capability_catalog.catalog_metadata(binding, snapshot, release["revision"])
            if snapshot:
                revisions.append(metadata["catalog_revision"])
            for row in selected:
                rows.append({**capability_catalog.index_row(row), **metadata})
            if snapshot:
                domains = {row['library_id'] for row in selected}
                for row in release['algorithms']:
                    if provider_id(row['library_id']) == provider and row['library_id'] not in domains:
                        rows.append({**row, **metadata, 'catalog_status': 'index_only',
                            'detail_available': False, 'source': 'release_index',
                            'availability': 'unsupported_by_active_source'})
        return {**release, "algorithms": rows, "revision": "|".join(revisions)}, bindings

    def catalog(self, environment_id="local", library_id=None):
        env = self.environment.require(environment_id)
        catalog, bindings = self._catalog()
        return [{**row, **self.discovery_status(row, bindings.get(provider_id(row["library_id"]))),
                 "provider_id": provider_id(row["library_id"]),
                 "environment_id": env["environment_id"],
                 "repository": catalog["libraries"][provider_id(row["library_id"])]}
                for row in catalog["algorithms"] if not library_id or row["library_id"] == library_id]

    @staticmethod
    def discovery_status(item, binding):
        """A successful library import is not numerical/device acceptance.

        Match both method and variant; old bindings lacking variant discovery
        remain usable for explicit validation, but are not advertised as ready.
        """
        if item.get('availability') == 'unsupported_by_active_source':
            return {'availability': 'unsupported_by_active_source', 'readiness': 'unsupported_by_active_source',
                    'runnable': False, 'native_algorithm_found': False, 'native_variant_found': False,
                    'blockers': ['unsupported_by_active_source'], 'verification_level': 'catalog',
                    'next_step': 'Attach the pinned imaging-lab source and its Python environment to use this domain.'}
        candidates = [r for r in (binding or {}).get("algorithms", [])
                      if r.get("algorithm_id", r.get("name")) == item["algorithm_id"]
                      and r.get("modality", (binding or {}).get("library_id")) == item["library_id"]]
        variants = set()
        for row in candidates:
            for value in [*row.get("variants", []), *row.get("geometry_types", []),
                          *row.get("supported_physics_models", [])]:
                variants.add(value.get("id") if isinstance(value, dict) else value)
            if row.get("variant"):
                variants.add(row["variant"])
        found = item["variant"] in variants
        if item.get("catalog_status") == "ready":
            # A source-bound generated contract is itself native discovery evidence.
            # Legacy bindings may not retain a separate runtime discovery receipt.
            found = True
            if not candidates:
                candidates = [item]
        blockers = []
        if not binding:
            blockers.append("library_not_configured")
        elif not candidates:
            blockers.append("native_algorithm_not_discovered")
        elif not found:
            blockers.append("native_variant_not_discovered")
        else:
            blockers.append("numerical_runtime_not_verified")
        external = any("matlab" in str(r).lower() or "wust" in str(r).lower()
                       for r in item.get("runtime_requirements", []))
        linked = (binding or {}).get("external_runtime", {})
        missing_runtime = external and not (linked.get("wust_version") and linked.get("matlab_executable"))
        if binding and found and missing_runtime:
            blockers.append("external_runtime_not_configured")
        native = candidates[0] if candidates else {}
        dependencies = native.get('dependencies', {})
        if not isinstance(dependencies, dict):  # Older native receipts list dependency names only.
            dependencies = {}
        missing = [name for name, installed in dependencies.get('required', {}).items() if installed is False]
        missing.extend(row['module'] for row in dependencies.get('conditional', [])
                       if row.get('installed') is False and item['library_id'] == 'mri'
                       and row.get('condition') == 'model.sampling=' + item['variant'])
        missing = sorted(set(missing))
        missing_dependency = native.get('dependency_installed') is False or bool(missing)
        if found and missing_dependency:
            blockers.append("native_dependency_missing")
        deployment_blockers = item.get('deployment_blockers', [])
        if deployment_blockers:
            blockers.append('deployment_unsupported')
        dependency_details = {}
        if missing:
            python = binding['python_executable']
            install = command([python, '-m', 'pip', 'install', *missing])
            dependency_details = {'missing_dependencies': missing, 'python_executable': python,
                'dependency_installed': False,
                'runtime_status': {**native.get('runtime_status', {}), 'state': 'unavailable',
                    'reasons': [*native.get('runtime_status', {}).get('reasons', []),
                                'Missing dependency: ' + ', '.join(missing)]},
                'dependency_install_command': install,
                'next_step': 'Missing ' + ', '.join(missing) + '. Run ' + install
                             + '; then reattach this Python environment to refresh library readiness.'}
        if not binding:
            availability = 'not_configured'
        elif missing_runtime or missing_dependency:
            availability = 'dependency_missing'
        elif deployment_blockers:
            availability = 'deployment_unsupported'
        elif native.get('runnable') is False:
            availability = 'conditions_unmet'
        elif item.get('detail_available') is False:
            availability = 'catalog_unavailable'
        elif native.get('runnable') is True:
            availability = 'conditions_satisfied'
        else:
            availability = 'not_verified'
        return {
            **({key: candidates[0][key] for key in capability_catalog.READINESS_FIELDS
                if key in candidates[0]} if candidates else {}),
            **({'runnable': False, 'deployment_blockers': deployment_blockers} if deployment_blockers else {}),
            **({'runnable': False} if missing_dependency else {}),
            **dependency_details,
            "native_algorithm_found": bool(candidates),
            "native_variant_found": found,
            "checked_at": (binding or {}).get("checked_at"),
            "availability": availability,
            "execution_status": "not_verified_for_current_task",
            "blockers": blockers,
            "verification_level": "discovered" if found else "catalog",
            "readiness": "not_configured" if not binding else
                         "requires_runtime" if found and (missing_runtime or missing_dependency) else "configured_unverified",
        }

    def summary(self, environment_id="local", library_id=None):
        groups = {}
        for row in self.catalog(environment_id, library_id):
            library = groups.setdefault(row["library_id"], {})
            item = library.setdefault(
                row["algorithm_id"],
                {
                    "id": row["algorithm_id"],
                    "family": row["family"],
                    "readiness": row["readiness"],
                    "variants": [],
                    "observation_domains": row["required_observation_domains"],
                },
            )
            item["variants"].append(row["variant"])
        return {library: list(methods.values()) for library, methods in groups.items()}

    def discover(self, environment_id="local", library_id=None, task_type=None,
                 query="", offset=0, limit=6):
        """Browse metadata, then inspect only the requested algorithm variants.

        The catalog owns domains and task labels. Missing labels stay missing;
        search does not infer scientific suitability or numerical readiness.
        """
        env = self.environment.require(environment_id)
        catalog, bindings = self._catalog()
        rows = catalog["algorithms"]
        domains = sorted({row["library_id"] for row in rows})
        if library_id is not None and library_id not in domains:
            raise ValueError("Unknown algorithm domain. Available: " + ", ".join(domains))
        if offset < 0 or not 1 <= limit <= 30:
            raise ValueError("Use offset >= 0 and limit between 1 and 30")
        result = {"environment_id": env["environment_id"],
                  "catalog_revision": catalog["revision"],
                  "execution_status": "not_verified_for_current_task"}
        terms = query.casefold().split()
        if not library_id and not task_type and not terms:
            result["domains"] = []
            for domain in domains:
                members = [row for row in rows if row["library_id"] == domain]
                result["domains"].append({
                    "library_id": domain,
                    "algorithm_count": len({row["algorithm_id"] for row in members}),
                    "variant_count": len(members),
                    "task_types": sorted({task for row in members for task in row.get("task_types", [])}),
                    "observation_domains": sorted({value for row in members
                                                   for value in row.get("required_observation_domains", [])}),
                })
            return result

        search_fields = ("library_id", "algorithm_id", "display_name", "variant", "family",
                         "description", "objective", "task_types", "outputs",
                         "required_observation_domains", "required_inputs", "model_requirements")
        matches = []
        for row in rows:
            if library_id and row["library_id"] != library_id:
                continue
            if task_type and task_type not in row.get("task_types", []):
                continue
            text = json.dumps([row[key] for key in search_fields if key in row], ensure_ascii=False).casefold()
            if all(term in text for term in terms):
                matches.append(row)
        matches.sort(key=lambda row: (row["library_id"], row["algorithm_id"], row["variant"]))

        fields = ("library_id", "algorithm_id", "variant", "family", "description",
                  "objective", "task_types", "outputs", "required_observation_domains",
                  "required_inputs", "supported_devices", "implemented")
        status_fields = ("readiness", "verification_level", "blockers", "checked_at", "availability", "next_step",
                         "missing_dependencies", "python_executable", "dependency_install_command",
                         "implemented", "dependency_installed", "runnable", "runtime_status",
                         "deployment_blockers")
        candidates = []
        for row in matches[offset:offset + limit]:
            provider = provider_id(row["library_id"])
            status = self.discovery_status(row, bindings.get(provider))
            candidate = {
                **{key: row[key] for key in fields if key in row},
                "provider_id": provider,
                **{key: status[key] for key in status_fields if key in status},
                **{key: row[key] for key in ("source", "detail_available", "catalog_status")},
            }
            if candidates and len(json.dumps([*candidates, candidate], ensure_ascii=False).encode()) > 4000:
                break
            candidates.append(candidate)
        return {**result, "algorithms": candidates, "total": len(matches), "offset": offset,
                "next_offset": offset + len(candidates) if offset + len(candidates) < len(matches) else None}

    def describe(self, library_id, algorithm_id, variant=None, environment_id="local", *, binding=None):
        value, _ = self._describe_with_binding(library_id, algorithm_id, variant, environment_id, binding)
        return value

    def _describe_with_binding(self, library_id, algorithm_id, variant, environment_id, binding):
        self.environment.require(environment_id)
        explicit = binding is not None
        binding = binding if explicit else self.binding(library_id)
        if binding:
            if provider_id(library_id) != binding["library_id"]:
                raise ValueError("Algorithm domain does not match the selected source binding")
            # Older installations are migrated on explicit detail demand, not at startup.
            if not self.snapshot(binding):
                previous_revision = binding.get("revision", 0)
                binding = self.ensure_catalog(binding) if binding.get("source_revision") else self.freeze_binding(binding)
                if not explicit:
                    binding = self.records.put("binding", binding["library_id"],
                        {key: value for key, value in binding.items() if key != "catalog_snapshot"},
                        expected=previous_revision if isinstance(previous_revision, int) else 0)
            snapshot = self.snapshot(binding)
            rows = snapshot["algorithms"]
        else:
            snapshot = None
            release = seed()
            rows = release["algorithms"]
        item = next((row for row in rows if row["library_id"] == library_id
                     and row["algorithm_id"] == algorithm_id
                     and (not variant or row["variant"] == variant)), None)
        if item is None:
            if binding and not any(row['library_id'] == library_id for row in rows):
                hint = next((row for row in seed()['algorithms'] if row['library_id'] == library_id
                             and row['algorithm_id'] == algorithm_id and (not variant or row['variant'] == variant)), None)
                if hint:
                    status = self.discovery_status({'availability': 'unsupported_by_active_source'}, binding)
                    return {**hint, **status, 'provider_id': provider_id(library_id),
                            'catalog_status': 'index_only', 'detail_available': False,
                            'source_revision': binding.get('source_revision'),
                            'detail_message': status['next_step']}, binding
            available = [f"{row['algorithm_id']}/{row['variant']}" for row in rows if row["library_id"] == library_id]
            raise ValueError("Unknown catalog algorithm/variant. Available: " + ", ".join(available))
        if library_id == 'ct' and algorithm_id == 'fdk' and self.settings.execution == 'local-trusted':
            item = {**item, 'deployment_blockers': [], 'runnable': item.get('native_runnable', False)}
        status = self.discovery_status({**item, "catalog_status": "ready"} if snapshot else item, binding)
        metadata = capability_catalog.catalog_metadata(binding, snapshot, None if snapshot else release["revision"])
        value = {**item, **status,
                 "provider_id": provider_id(library_id), **metadata}
        if snapshot:
            value.update(default_origin="native_default", binding_revision=binding.get("revision"),
                         gpu_readiness=binding.get("gpu_status", "unverified"))
        else:
            value["detail_message"] = "Install or attach this library to load its versioned parameter schema."
        return value, binding

    def configuration(self, library_id, algorithm_id, variant=None, parameters=None,
                      environment_id="local", *, binding=None):
        """Use the stored native schema; only parameter-dependent USCT models query live."""
        value, selected = self._describe_with_binding(library_id, algorithm_id, variant, environment_id, binding)
        if not value["detail_available"]:
            return value
        if library_id == "usct":
            value["config_schema"] = value.get("configuration_schema", value["config_schema"])
            if parameters:
                value["config_schema"] = Benchlab(
                    selected["source_path"], library_id,
                    python_executable=selected["python_executable"],
                ).parameter_schema(algorithm_id, {**value["default_parameters"], **parameters})
        return value

    def check_updates(self, environment_id="local", library_id=None):
        """Check installed algorithm libraries against upstream repository HEAD."""
        self.environment.require(environment_id)
        release = seed()
        targets = [provider_id(library_id)] if library_id else list(release["libraries"])
        updates = {}
        checked_at = time.time()
        for lib_id in targets:
            recipe = release["libraries"].get(lib_id)
            binding = self.binding(lib_id)
            if not recipe or not binding or binding.get("status") != "ready":
                continue
            repo_url = binding.get("repository_url") or recipe["repository_url"]
            installed = (binding.get("upstream_revision") or "").strip()
            info = _fetch_upstream_head(repo_url)
            if info.get("error"):
                updates[lib_id] = {
                    "library_id": lib_id,
                    "repository_url": repo_url,
                    "installed_revision": installed,
                    "latest_revision": None,
                    "has_update": False,
                    "status": "unreachable",
                    "error": info["error"],
                    "checked_at": checked_at,
                }
                continue
            latest = info["revision"]
            is_git_sha = bool(re.fullmatch(r"[0-9a-fA-F]{7,40}", installed))
            has_update = bool(latest and is_git_sha and not latest.lower().startswith(installed.lower()))
            updates[lib_id] = {
                "library_id": lib_id,
                "repository_url": repo_url,
                "installed_revision": installed,
                "latest_revision": latest,
                "latest_message": info.get("message", ""),
                "latest_date": info.get("date", ""),
                "has_update": has_update,
                "status": "update_available" if has_update else ("local_source" if not is_git_sha else "up_to_date"),
                "checked_at": checked_at,
            }
        return {"environment_id": environment_id, "checked_at": checked_at, "updates": updates}

    def plan(
        self,
        library_id,
        *,
        mode="install",
        source_path="",
        python_executable="",
        profile=None,
        environment_id="local",
        environment_mode=None,
        runtime_id=None,
        python_version="",
        target_device="cpu",
        external_runtime=None,
        install_wust=True,
        target_revision="",
    ):
        library_id = provider_id(library_id)
        env = self.environment.require(environment_id)
        recipe = seed()["libraries"][library_id]
        existing_binding = self.binding(library_id)
        if mode == "update":
            if not existing_binding or not existing_binding.get("python_executable"):
                raise ValueError("尚未安装或关联此算法库，请先完成首次安装。")
            if target_revision and not re.fullmatch(r"[0-9a-fA-F]{7,40}", str(target_revision).strip()):
                raise ValueError("Invalid target git revision for library update")
            profile = profile or existing_binding.get("profile") or recipe["profiles"][0]
            python_executable = python_executable or existing_binding["python_executable"]
            runtime_id = runtime_id or existing_binding.get("runtime_id")
            environment_mode = "reuse"
            target_device = existing_binding.get("target_device") or target_device
        profile = recipe["profiles"][0] if profile is None else profile
        if mode not in {"install", "attach", "update"} or profile not in recipe["profiles"]:
            raise ValueError("Unsupported library recipe")
        if library_id == "eit" and target_device != "cpu":
            raise ValueError("EIT BenchLab supports CPU execution")
        if target_device not in {"cpu", "cuda"}:
            raise ValueError("Unsupported target device")
        runtimes = [r for r in self.runtimes() if r["library_id"] == library_id]
        runtime = next((r for r in runtimes if r["id"] == runtime_id), None)
        if runtime_id and runtime is None:
            raise ValueError("Selected runtime is unavailable on this host")
        if runtime is None and not python_executable:
            runtime = next(
                (r for r in reversed(runtimes) if r["profile"] == profile), None
            )
        environment_mode = environment_mode or (
            "reuse" if runtime or python_executable else "new"
        )
        if environment_mode not in {"reuse", "new"}:
            raise ValueError("Choose an existing or new runtime")
        if environment_mode == "reuse":
            python_executable = python_executable or (runtime or {}).get(
                "python_executable", ""
            )
            if not python_executable:
                raise ValueError(
                    "Select the Python executable of the existing environment"
                )
            runtime = next(
                (r for r in runtimes if r["python_executable"] == python_executable),
                None,
            )
        else:
            runtime, python_executable = None, ""
        runtime_id = (runtime or {}).get("id") or identifier("runtime")
        if mode == "attach" and not source_path:
            raise ValueError("Select the existing source directory")
        root = Path(self.settings.workspace).parent
        external = {}
        if library_id == "usct":
            from .library_installer import runtime_paths
            external = {**runtime_paths(), **(existing_binding or {}).get("external_runtime", {})}
            if external_runtime is not None:
                external.update(external_runtime)
        install_wust = (
            mode != "update"
            and library_id == "usct"
            and install_wust
            and not external.get("runtime_root")
        )
        if install_wust:
            external["runtime_root"] = str(root / "external" / "wust" / recipe["wust_recipe"]["revision"][:12])
        chosen_revision = str(target_revision).strip() if (mode == "update" and target_revision) else recipe["revision"]
        if mode == "update":
            # Only fetch in place inside CIRA's managed external/ checkout; never mutate a user's personal repo.
            managed_root = (root / "external").resolve()
            prev_checkout = Path(existing_binding.get("source_checkout") or "").expanduser()
            try:
                in_managed = bool(
                    existing_binding.get("source_checkout")
                    and prev_checkout.resolve().is_relative_to(managed_root)
                    and (prev_checkout / ".git").exists()
                )
            except OSError:
                in_managed = False
            resolved_source = str(prev_checkout.resolve()) if in_managed else str(root / "external" / library_id / "upstream")
        elif source_path:
            resolved_source = str(Path(source_path).expanduser().resolve())
        else:
            resolved_source = str(root / "external" / library_id / chosen_revision[:12])
        previous_algorithms = []
        if mode == "update" and existing_binding:
            snap = self.snapshot(existing_binding)
            if snap:
                previous_algorithms = sorted(
                    f"{row['library_id']}:{row['algorithm_id']}:{row['variant']}"
                    for row in snap.get("algorithms", [])
                )
        value = {
            **recipe,
            "external_runtime": external,
            "install_wust": install_wust,
            "source_revision": chosen_revision,
            "previous_upstream_revision": (existing_binding or {}).get("upstream_revision", "") if mode == "update" else "",
            "previous_algorithms": previous_algorithms,
            "library_id": library_id,
            "mode": mode,
            "profile": profile,
            "environment_id": env["environment_id"],
            "environment_mode": environment_mode,
            "runtime_id": runtime_id,
            "python_version": python_version or recipe["python_min"],
            "target_device": (
                "cuda" if profile in {"cuda11", "cuda12"} else target_device
            ),
            "source_export_root": str(self.settings.workspace / "sources" / library_id),
            "source_path": resolved_source,
            "python_executable": python_executable,
            "environment_path": str(
                Path(python_executable).parent.parent
                if environment_mode == "reuse"
                else root
                / "envs"
                / library_id
                / (profile + "-" + runtime_id.removeprefix("runtime-"))
            ),
            "status": "awaiting_confirmation",
            "operations": (
                ["update_source"] if mode == "update"
                else ["download_source"] if mode == "install"
                else ["connect_existing"]
            )
            + ["snapshot_source"]
            + (
                ["prepare_python", "create_environment", "install_dependencies"]
                if environment_mode == "new"
                else (["sync_dependencies"] if mode == "update" else [])
            )
            + ["verify_dependencies"]
            + (["install_wust"] if install_wust else [])
            + (["verify_wave_runtime"] if library_id == "usct" else [])
            + ["discover_algorithms", "check_device", "generate_catalog"],
        }
        return self.records.put("install_plan", identifier("install"), value)

    def runtimes(self):
        rows = self.records.list("library_runtime")
        known = {r["python_executable"] for r in rows}
        for binding in self.records.list("binding"):
            if (
                binding.get("python_executable")
                and binding["python_executable"] not in known
            ):
                rows.append(
                    {
                        "id": "existing-" + binding["library_id"],
                        "library_id": binding["library_id"],
                        "profile": binding.get("profile", "base"),
                        "environment_id": binding.get(
                            "environment_id",
                            self.environment.current()["environment_id"],
                        ),
                        "python_executable": binding["python_executable"],
                        "status": binding.get("status"),
                        **binding.get("runtime", {}),
                    }
                )
        return rows

    def latest_jobs(self):
        latest = {}
        for plan in sorted(
            self.records.list("install_plan"),
            key=lambda p: p.get("started_at", p["updated"]),
        ):
            if plan["status"] != "awaiting_confirmation":
                latest[plan["library_id"]] = plan
        return [self.status(p["id"]) for p in latest.values()]

    def confirm(self, plan_id):
        plan = self.records.get("install_plan", plan_id)
        if plan is None:
            raise KeyError(plan_id)
        if plan["status"] == "awaiting_confirmation":
            plan = self.records.put(
                "install_plan",
                plan_id,
                {
                    **plan,
                    "status": "running",
                    "started_at": time.time(),
                    "approved_by": "user",
                },
            )
        self.dispatch(plan)
        return self.status(plan_id)

    def dispatch(self, plan):
        if plan["status"] != "running":
            return
        directory = self.settings.workspace / "install-plans"
        directory.mkdir(exist_ok=True)
        from .config import write_json

        path = directory / (plan["id"] + ".json")
        write_json(path, plan)
        self.jobs.run(
            "local",
            job_id=plan["id"],
            command=command(
                python_command("cira.library_installer", str(path))
            ),
            cwd=str(directory),
            timeout_seconds=7200,
            wait_seconds=0,
        )

    def status(self, plan_id):
        plan = self.records.get("install_plan", plan_id)
        if plan is None:
            raise KeyError(f"Unknown install plan: {plan_id}")
        progress = (
            self.settings.workspace / "install-plans" / (plan_id + ".progress.json")
        )
        if progress.is_file():
            plan.update(json.loads(progress.read_text(encoding="utf-8")))
        if plan["status"] == "running":
            try:
                receipt = self.jobs.status(plan_id)
            except FileNotFoundError:
                self.dispatch(plan)
                receipt = self.jobs.status(plan_id)
            plan["receipt"] = receipt
            if receipt["status"] in TERMINAL:
                plan["finished_at"] = receipt.get("finished_at", time.time())
                plan["status"] = (
                    "completed"
                    if receipt["status"] == "completed"
                    else receipt["status"]
                )
                path = (
                    self.settings.workspace
                    / "install-plans"
                    / (plan_id + ".binding.json")
                )
                if plan["status"] == "completed" and path.is_file():
                    binding = json.loads(path.read_text(encoding="utf-8"))
                    snapshot = binding.pop("catalog_snapshot", None)
                    if snapshot is not None:
                        if not capability_catalog.matches(snapshot, binding):
                            raise ValueError("Installed capability snapshot does not match its source")
                        capability_catalog.validate_snapshot(snapshot)
                        self.records.put("capability_snapshot", snapshot["id"], snapshot)
                        binding["catalog_snapshot_id"] = snapshot["id"]
                    if plan.get("mode") == "update":
                        prev_set = set(plan.get("previous_algorithms") or [])
                        next_rows = (snapshot or {}).get("algorithms", [])
                        next_set = {
                            f"{row['library_id']}:{row['algorithm_id']}:{row['variant']}"
                            for row in next_rows
                        }
                        added_methods = sorted({key.split(":")[1] for key in (next_set - prev_set)})
                        removed_methods = sorted({key.split(":")[1] for key in (prev_set - next_set)})
                        plan["update_summary"] = {
                            "previous_upstream_revision": plan.get("previous_upstream_revision", ""),
                            "upstream_revision": binding.get("upstream_revision", ""),
                            "reused_environment": bool(binding.get("reused_environment", True)),
                            "installed_packages": list(binding.get("installed_packages") or []),
                            "added_algorithms": added_methods,
                            "removed_algorithms": removed_methods,
                        }
                    runtime = self.records.put(
                        "library_runtime",
                        plan.get("runtime_id") or identifier("runtime"),
                        {
                            **binding.get("runtime", {}),
                            "library_id": plan["library_id"],
                            "environment_id": plan["environment_id"],
                            "profile": plan["profile"],
                            "python_executable": binding["python_executable"],
                            "status": "ready",
                            "checked_at": binding["checked_at"],
                        },
                    )
                    self.records.put(
                        "library_source",
                        plan["library_id"] + ":" + binding["source_revision"],
                        {
                            "library_id": plan["library_id"],
                            "source_path": binding["source_path"],
                            "source_checkout": binding["source_checkout"],
                            "source_revision": binding["source_revision"],
                            "upstream_revision": binding["upstream_revision"],
                        },
                    )
                    self.records.put(
                        "binding",
                        plan["library_id"],
                        {
                            **binding,
                            "binding_id": identifier("binding"),
                            "environment_id": plan["environment_id"],
                            "status": "ready",
                            "runtime_id": runtime["id"],
                            "runtime_revision": runtime["revision"],
                        },
                    )
                    binding_settings(self.settings)
                elif plan["status"] == "completed":
                    plan["status"] = "failed"
                    plan["error"] = "安装进程已结束，但未生成环境验证回执"
                if plan["status"] != "completed":
                    tail = self.jobs.status(
                        plan_id,
                        offset=max(0, receipt.get("log_bytes", 0) - 16000),
                        limit=16000,
                    )
                    lines = tail.get("output", "").strip().splitlines()
                    reasons = [line for line in lines if line.startswith("ERROR:")]
                    plan["error"] = (
                        "\n".join(reasons[-3:])
                        or plan.get("error")
                        or receipt.get("error")
                        or (lines[-1] if lines else "安装进程退出，请查看日志")
                    )
            self.records.put("install_plan", plan_id, plan)
        return plan

    def log(self, plan_id):
        receipt = self.jobs.status(plan_id, limit=0)
        return self.jobs.status(
            plan_id, offset=max(0, receipt.get("log_bytes", 0) - 16000), limit=16000
        )

    def retry(self, plan_id):
        previous = self.status(plan_id)
        if previous["status"] == "running":
            return previous
        value = {
            k: v
            for k, v in previous.items()
            if k
            not in {
                "id",
                "revision",
                "updated",
                "receipt",
                "error",
                "phase",
                "phase_started_at",
                "started_at",
                "finished_at",
                "approved_by",
            }
        }
        value["status"] = "awaiting_confirmation"
        plan = self.records.put("install_plan", identifier("install"), value)
        return self.confirm(plan["id"])

    def cancel(self, plan_id):
        plan = self.records.get("install_plan", plan_id)
        if plan["status"] == "running":
            self.jobs.cancel(plan_id)
        return self.records.put(
            "install_plan", plan_id, {**plan, "status": "cancelled"}
        )

    def reconcile(self):
        pending = [
            p for p in self.records.list("install_plan") if p["status"] == "running"
        ]
        for plan in pending:
            if time.time() - plan["updated"] >= 1:
                self.status(plan["id"])
        return len(pending)


_GITHUB_REPO_RE = re.compile(
    r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)


def _fetch_upstream_head(repository_url: str) -> dict:
    """Query latest commit SHA/summary from GitHub API (with proxy memory), falling back to git ls-remote."""
    from . import net_proxy

    match = _GITHUB_REPO_RE.match((repository_url or "").strip())
    if match:
        owner, repo = match.group(1), match.group(2)
        api_url = f"https://api.github.com/repos/{owner}/{repo}/commits?per_page=1"
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "CIRA-Research-Agent/1.0",
        }
        import httpx

        def _query(proxy: str | None) -> dict | None:
            kwargs = {"timeout": httpx.Timeout(6.0, connect=4.0), "trust_env": proxy is None}
            if proxy:
                kwargs["proxy"] = proxy
            with httpx.Client(**kwargs) as client:
                resp = client.get(api_url, headers=headers)
            if resp.status_code == 200:
                items = resp.json()
                if isinstance(items, list) and items:
                    top = items[0]
                    sha = str(top.get("sha") or "")
                    commit = top.get("commit") or {}
                    msg = str(commit.get("message") or "").strip().splitlines()
                    date = str((commit.get("committer") or {}).get("date") or "")[:10]
                    if sha:
                        return {"revision": sha, "message": msg[0][:120] if msg else "", "date": date}
            return None

        try:
            hit = net_proxy.run_with_proxy_fallback(
                "api.github.com",
                _query,
                is_success=lambda result: bool(result),
            )
            if hit:
                return hit
        except Exception:
            pass

    # Fallback: lightweight `git ls-remote <url> HEAD` (works even when GitHub REST API is rate-limited).
    import os
    env = net_proxy.build_proxy_env({**os.environ, "GIT_TERMINAL_PROMPT": "0"}, probe_ports=True)
    try:
        res = subprocess.run(
            ["git", "ls-remote", repository_url, "HEAD"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, env=env,
        )
        if res.returncode == 0 and res.stdout.strip():
            sha = res.stdout.strip().split()[0]
            if re.fullmatch(r"[0-9a-fA-F]{40}", sha):
                return {"revision": sha, "message": "", "date": ""}
        return {"error": (res.stderr or "无法连接上游算法库仓库").strip().splitlines()[-1][:200]}
    except Exception as exc:
        return {"error": str(exc)[:200]}
