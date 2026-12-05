"""Explicit local CT model inputs: fingerprint at preparation, verify on staging.

No model loading, network lookup or implicit download is performed here. These
files are data inputs, separate from the code-only library snapshot.
"""
from pathlib import Path
import shutil

from ..provenance import file_identity

RESOURCE_FIELDS = ('weights', 'model_config')


def resource_files(path):
    path = Path(path)
    if path.is_symlink() or not path.exists():
        raise ValueError('Model resource is missing or a symlink: ' + str(path))
    if path.is_dir():
        entries = sorted(path.rglob('*'))
        if any(item.is_symlink() for item in entries):
            raise ValueError('Model directories must not contain symlinks')
        files = [item for item in entries if item.is_file()]
        if not files:
            raise ValueError('Model resource directory is empty')
        return files
    if not path.is_file():
        raise ValueError('Model resource must be a local file or directory')
    adjacent = path.with_suffix('.json')
    if adjacent.is_symlink():
        raise ValueError('Adjacent model configuration must not be a symlink')
    return [path, adjacent] if path.suffix == '.safetensors' and adjacent.is_file() else [path]


def resolve_resources(case, parameters, data_root):
    """Resolve paths once; bundle relocation may supply a verified resource map."""
    result = {}
    for field in RESOURCE_FIELDS:
        value = parameters.get(field)
        if not value:
            continue
        mapped = case.get('model_resource_paths', {}).get(value)
        base = Path(data_root) / case.get('model_resource_root', '')
        path = (Path(data_root) / mapped if mapped else base / value).absolute()
        # Resource files participate in the same approved data-root boundary as
        # observations; reject URLs and arbitrary host filesystem references.
        if not path.resolve().is_relative_to(Path(data_root).resolve()):
            raise ValueError('Model resource must be inside data_root: ' + str(path))
        if path.is_symlink():
            raise ValueError('Model resource must not be a symlink')
        path = path.resolve()
        files = resource_files(path)
        result[field] = {'value': value, 'path': str(path), 'directory': path.is_dir(),
                         'files': [file_identity(item) for item in files]}
    return result


def stage_resources(resources, destination):
    """Copy only fingerprinted inputs and reject changed or newly added files."""
    destination = Path(destination)
    paths = {}
    for field, resource in resources.items():
        source = Path(resource['path'])
        files = resource_files(source)
        if [file_identity(item) for item in files] != resource['files']:
            raise ValueError('Model resource changed since preparation: ' + field)
        target = destination / field
        target.mkdir(parents=True, exist_ok=True)
        for item, identity in zip(files, resource['files'], strict=True):
            relative = item.relative_to(source) if resource['directory'] else Path(item.name)
            copied = target / relative
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, copied)
            if file_identity(copied)['content_id'] != identity['content_id']:
                raise ValueError('Model resource changed while staging: ' + field)
        paths[field] = str(target if resource['directory'] else target / source.name)
    return paths


def stage_config(case, config, public, destination):
    """Preflight and execution consume identical resource staging rules."""
    import yaml
    resources = case.get('model_resources', {})
    if not resources:
        return config
    value = yaml.safe_load(Path(config).read_text(encoding='utf-8'))
    value['parameters'].update(stage_resources(resources, Path(public).parent / 'models'))
    path = Path(destination) / 'algorithm-staged.yaml'
    path.write_text(yaml.safe_dump(value), encoding='utf-8')
    return path
