"""CLI compatibility entry; also runs in isolated library environments."""
from pathlib import Path
import runpy

if __name__ == '__main__':
    runpy.run_path(str(Path(__file__).parents[1] / 'resources/benchlab_physics_probe.py'), run_name='__main__')
