"""User-registered input identities; datasets never enter model context as arrays."""

from pathlib import Path
import json

from .backends.eit_case import inspect_case as inspect_eit
from .environments import Environments
from .libraries import Libraries, binding_settings, require_map_command
from .projects import identifier
from .scientific_store import Records


def validated_source(path, kind, library_id):
    path = Path(path).expanduser().resolve()
    if library_id == "fttt" or kind == "fttt_case":
        if library_id != "fttt" or kind != "fttt_case":
            raise ValueError("FTTT requires an fttt_case HDF5 file")
        inspect_fttt(path)
    elif library_id == "eit" or kind == "eit_case":
        if library_id != "eit" or kind != "eit_case":
            raise ValueError("EIT requires an eit_case NPZ or HDF5 acquisition")
        inspect_eit(path)
    elif library_id in {"mri", "deconvolution"}:
        from .resources.imaging_data import case_metadata
        if kind != library_id + "_case":
            raise ValueError("Imaging dataset type must match its library")
        case_metadata(path, library_id)
    elif library_id == "ct" or kind == "ct_case":
        if path.is_dir():
            path = path / "catalog.json"
        if not path.is_file():
            raise ValueError("CT input must be catalog.json or its containing directory")
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("CT catalog is too large to validate safely")
        catalog = json.loads(path.read_text(encoding="utf-8"))
        cases = catalog.get("cases")
        if not isinstance(cases, list) or not cases:
            raise ValueError("CT catalog must contain a nonempty cases list")
        for case in cases:
            relative = Path(case["path"])
            source = (path.parent / relative).resolve()
            if relative.is_absolute() or not source.is_relative_to(path.parent.resolve()):
                raise ValueError("CT catalog case path escapes its directory")
            if not source.is_dir():
                raise ValueError("CT catalog case directory is unavailable: " + str(relative))
    elif not path.exists():
        raise FileNotFoundError(path)
    return path


def inspect_fttt(path):
    import h5py
    from .backends.io import h5node
    with h5py.File(path, "r") as handle:
        if handle.attrs.get("record_type") != "FTTTCase":
            raise ValueError("Expected an FTTTCase HDF5 first-arrival dataset")
        grid = h5node(handle, "grid")
        measurement = h5node(handle, "measurement")
        if measurement.attrs.get("domain") != "features" or measurement.attrs.get("observable") != "first_arrival":
            raise ValueError("FTTT requires first-arrival travel times in the features domain")
        shape = [int(n) for n in grid.attrs["shape"]]
        for field in ("geometry/tx_pos_m", "geometry/rx_pos_m", "ground_truth", "measurement/valid_mask"):
            h5node(handle, field)
        for field in ("grid/roi_mask", "ground_truth/sound_speed_mps", "measurement/ray_weights"):
            h5node(handle, field, optional=True)
        arrivals = [name for name in ("tof_s", "delta_tof_s") if h5node(measurement, name, optional=True) is not None]
        if len(arrivals) != 1:
            raise ValueError("FTTT requires exactly one of tof_s and delta_tof_s")
        return {"case_id": str(handle.attrs["case_id"]), "shape": shape, "arrival_field": arrivals[0],
                "reference_available": "sound_speed_mps" in handle["ground_truth"]}


class DataAssets:
    def __init__(self, settings):
        self.settings, self.records = settings, Records(settings)

    def from_attachment(self, session_id, attachment_id, kind, array_attachments=None):
        """Bind a session-owned upload in place; numerical interpretation stays explicit."""
        from .agent.attachments import AttachmentStore
        from .projects import Projects

        projects = Projects(self.settings)
        project = projects.project(projects.session(session_id)['project_id'])
        path, name, _ = AttachmentStore(self.settings.workspace, session_id).original(attachment_id)
        if kind in {"mri_case", "deconvolution_case"}:
            return self._imaging_attachment(session_id, attachment_id, kind, array_attachments, path, name, project)
        if array_attachments:
            raise ValueError("Companion arrays apply only to MRI/deconvolution request files")
        suffixes = {'eit_case': {'.npz', '.h5', '.hdf5'}, 'fttt_case': {'.h5', '.hdf5'}, 'property_map': {'.npy', '.mat'}, 'nbpslice2d': {'.mat'}, 'pressure': {'.h5', '.hdf5', '.mat'}}
        if path.suffix.lower() not in suffixes.get(kind, set()):
            raise ValueError('Choose a dataset type matching the uploaded numerical file')
        if kind in {'fttt_case', 'eit_case'}:
            validated_source(path, kind, kind.removesuffix('_case'))
        key = 'dataset-' + attachment_id.removeprefix('attachment-') + '-' + kind
        existing = self.records.get('dataset', key)
        if existing:
            return existing
        return self.records.put('dataset', key, {
            'name': name, 'source_path': str(path), 'kind': kind, 'library_id': kind.removesuffix('_case') if kind.endswith('_case') else 'usct',
            'environment_id': Environments(self.settings).current()['environment_id'],
            'project_id': project.id, 'visibility': project.data_class, 'license_ref': '',
            'source_attachment': {'session_id': session_id, 'attachment_id': attachment_id},
        })

    def _imaging_attachment(self, session_id, attachment_id, kind, arrays, request, name, project):
        """Restore explicit filenames from session-owned uploads in a private case."""
        import hashlib
        import shutil
        import tempfile
        from .agent.attachments import AttachmentStore
        from .resources.imaging_data import referenced_files

        if request.suffix.lower() not in {".json", ".yaml", ".yml"}:
            raise ValueError("Imaging attachments require a JSON/YAML request file")
        if not isinstance(arrays, dict) or not arrays:
            raise ValueError("Supply array_attachments mapping request-relative filenames to uploaded array IDs")
        identity = hashlib.sha256(json.dumps(arrays, sort_keys=True).encode()).hexdigest()[:12]
        key = "dataset-" + attachment_id.removeprefix("attachment-") + "-" + kind + "-" + identity
        existing = self.records.get("dataset", key)
        if existing:
            return existing
        store = AttachmentStore(self.settings.workspace, session_id)
        members = []
        for filename, member_id in arrays.items():
            relative = Path(filename)
            if relative.is_absolute() or ".." in relative.parts or relative.suffix.lower() not in {".npy", ".npz"}:
                raise ValueError("Companion filenames must be relative NPY/NPZ paths without parent traversal")
            member, _, _ = store.original(member_id)
            if member.suffix.lower() != relative.suffix.lower():
                raise ValueError("Companion filename must match its uploaded array format")
            members.append((relative, member))
        root = self.settings.data_root / "uploads"
        root.mkdir(parents=True, exist_ok=True)
        destination = Path(tempfile.mkdtemp(prefix=key + "-", dir=root))
        try:
            path = destination / ("request" + request.suffix.lower())
            shutil.copy2(request, path)
            for relative, member in members:
                output = destination / relative
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(member, output)
            library = kind.removesuffix("_case")
            validated_source(path, kind, library)
            if set(referenced_files(path, library)) != {path, *(destination / relative for relative, _ in members)}:
                raise ValueError("Supply exactly the array files referenced by the uploaded request")
            return self.records.put("dataset", key, {
                "name": name, "source_path": str(path), "kind": kind, "library_id": library,
                "environment_id": Environments(self.settings).current()["environment_id"],
                "project_id": project.id, "visibility": project.data_class, "license_ref": "",
                "source_attachment": {"session_id": session_id, "attachment_id": attachment_id,
                                      "array_attachments": arrays},
            })
        except Exception:
            shutil.rmtree(destination)
            raise

    def register(
        self,
        *,
        source_path,
        kind="case",
        library_id="usct",
        environment_id="local",
        visibility="local_sensitive",
        project_id=None,
        license_ref="",
        name=None,
    ):
        env = Environments(self.settings).require(environment_id)
        path = Path(source_path).expanduser().resolve()
        approved_roots = [self.settings.data_root, *self.settings.project_roots]
        if project_id is not None:
            from .projects import Projects
            project = Projects(self.settings).project(project_id)
            if project.trusted and project.executor_id == "local":
                approved_roots.append(Path(project.root_uri))
        if not any(
            path.is_relative_to(p.resolve())
            for p in approved_roots
        ):
            raise PermissionError(
                "Dataset is outside the user-approved data/project roots"
            )
        if not path.exists():
            raise FileNotFoundError(path)
        if visibility not in {"synthetic_public", "approved_external", "local_sensitive", "private_test"}:
            raise ValueError("Unknown dataset visibility")
        if kind not in {"case", "openbreastus", "nbpslice2d", "ct_case", "eit_case", "fttt_case", "pressure", "property_map", "mri_case", "deconvolution_case"}:
            raise ValueError("Unsupported dataset type")
        display_name = (path.parent.name if library_id == "ct" and path.name == "catalog.json" else path.name)
        if library_id == 'ct' and path.is_file() and (path.suffix.lower() != '.json' or
                'cases' not in json.loads(path.read_text(encoding='utf-8'))):
            path = self._import_ct(path)
        path = validated_source(path, kind, library_id)
        return self.records.put(
            "dataset",
            identifier("dataset"),
            {
                "name": name or display_name,
                "source_path": str(path),
                "kind": kind,
                "library_id": library_id,
                "environment_id": env["environment_id"],
                "visibility": visibility,
                "project_id": project_id,
                "license_ref": license_ref,
            },
        )

    def _import_ct(self, path):
        from .backends.adapters import Benchlab
        binding = Libraries(self.settings).binding('ct')
        if not binding:
            raise ValueError('Install or attach imaging-lab before importing CT requests')
        key = identifier('ct-import')
        destination = self.settings.data_root / 'ct-imports' / key
        backend = Benchlab(binding['source_path'], 'ct', settings=binding_settings(self.settings),
                           python_executable=binding['python_executable'])
        return Path(backend.import_ct_source(path, destination, key)['source'])

    def inspect(self, asset_id, **selection):
        item = self.records.get("dataset", asset_id)
        if item is None:
            raise KeyError(asset_id)
        inspection = self._inspect_source(item, selection)
        return self.records.put("dataset", asset_id, {"inspection": inspection}, merge=True)

    def _inspect_source(self, item, selection):
        if item["library_id"] in {"fttt", "eit"}:
            inspect_case = inspect_eit if item["library_id"] == "eit" else inspect_fttt
            return inspect_case(item["source_path"])
        if item["library_id"] in {"mri", "deconvolution"}:
            from .resources.imaging_data import read_case, read_array
            path = Path(item["source_path"])
            request, metadata = read_case(path, item["library_id"])
            return {
                **metadata, "model": request["model"],
                "arrays": [{"name": name, "shape": list(array.shape), "dtype": str(array.dtype)}
                           for name, ref in request["inputs"].items()
                           for array in [read_array(ref, path.parent)]],
                "scope": "input_contract", "source_path": str(path),
            }
        library = Libraries(self.settings).binding(item["library_id"])
        if not library:
            raise ValueError("Install or attach the dataset backend first")
        from .backends.adapters import Benchlab

        backend = Benchlab(
            library["source_path"],
            item["library_id"],
            settings=binding_settings(self.settings),
            python_executable=library["python_executable"],
        )
        if item["kind"] == "pressure":
            import h5py

            arrays = []
            with h5py.File(item["source_path"]) as handle:
                handle.visititems(
                    lambda name, value: (
                        arrays.append(
                            {
                                "path": name,
                                "shape": list(value.shape),
                                "dtype": str(value.dtype),
                            }
                        )
                        if isinstance(value, h5py.Dataset)
                        else None
                    )
                )
            return {
                "arrays": arrays,
                "source_path": item["source_path"],
                "scope": "header_only",
            }
        if item["library_id"] == "usct":
            args = ["inspect", item["source_path"], "--dataset", item["kind"]]
            if item["kind"] == "property_map":
                require_map_command(library, "inspect", "--dataset", "property_map")
                for key in ("dataset_name", "sample_axis", "sample_index", "image_axes", "sound_speed_units"):
                    if selection.get(key) is not None:
                        args += ["--" + key.replace("_", "-"), str(selection[key])]
            return backend.query(args)
        root = Path(item["source_path"])
        return backend.query([
            "data", "list", "--root", str(root.parent if root.is_file() else root), "--json",
        ])

    def preview(self, asset_id, options):
        from .backends.adapters import Benchlab
        from .domain_flows.models import DatasetPlan

        item = self.records.get("dataset", asset_id)
        if not item or item["kind"] != "property_map":
            raise ValueError("Select a numerical sound-speed map")
        plan = DatasetPlan.model_validate({**options, "kind": "property_map"}).model_dump(mode="json")
        names = ("dataset_name", "sample_axis", "sample_index", "image_axes", "sound_speed_units",
                 "source_spacing_m", "field_of_view_m", "crop_pixels", "water_padding_pixels",
                 "flip_y", "flip_x", "anti_alias", "reference_sound_speed_mps", "ring_radius_m",
                 "ring_center_m", "ring_start_angle_deg")
        params = {name: plan[name] for name in names}
        params.update(output_shape=plan["shape"], n_transducers=plan["transducers"])
        binding = Libraries(self.settings).binding("usct")
        if not binding:
            raise ValueError("Install or attach USCT BenchLab first")
        require_map_command(binding, "data", "preview-map")
        output = self.preview_path(asset_id)
        result = Benchlab(binding["source_path"], "usct", settings=binding_settings(self.settings),
                          python_executable=binding["python_executable"]).query(
            ["data", "preview-map", "--input", item["source_path"], "--out", str(output),
             "--options-json", json.dumps(params)])
        return {"preview": result, "asset_id": asset_id}

    def preview_path(self, asset_id):
        if self.records.get("dataset", asset_id) is None:
            raise KeyError(asset_id)
        return self.settings.workspace / "data-previews" / (asset_id + ".png")

    async def upload(self, request):
        """Stream to this service host, also when reached over its existing SSH tunnel."""
        from starlette.concurrency import run_in_threadpool

        params = request.query_params
        environment = Environments(self.settings).require(params["environment_id"])
        name = params["filename"]
        kind = params.get("kind", "property_map")
        allowed = {"eit_case": {".npz", ".h5", ".hdf5"}, "fttt_case": {".h5", ".hdf5"}, "property_map": {".npy", ".mat"}, "nbpslice2d": {".mat", ".zip"}}
        if Path(name).name != name or "\\" in name or Path(name).suffix.lower() not in allowed.get(kind, set()):
            raise ValueError("Choose a file matching the selected dataset type")
        limit = 512 * 1024 * 1024
        declared = request.headers.get("content-length")
        if declared and not 0 < int(declared) <= limit:
            raise ValueError("Dataset upload must be between 1 byte and 512 MiB")
        directory = self.settings.data_root / "uploads" / identifier("input")
        directory.mkdir(parents=True, exist_ok=False)
        partial, destination = directory / ".upload.part", directory / name
        size = 0
        try:
            with partial.open("wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("Dataset upload exceeds 512 MiB")
                    await run_in_threadpool(output.write, chunk)
            if size == 0 or declared and size != int(declared):
                raise ValueError("Dataset upload was incomplete")
            partial.replace(destination)
            return self.register(source_path=str(destination), kind=kind,
                                 library_id=kind.removesuffix("_case") if kind.endswith("_case") else "usct",
                                 environment_id=environment["environment_id"],
                                 project_id=params.get("project_id"), visibility="local_sensitive", name=name)
        except BaseException:
            partial.unlink(missing_ok=True)
            destination.unlink(missing_ok=True)
            directory.rmdir()
            raise
