"""Fingerprint the installed deterministic validation implementation."""
import hashlib
from importlib.resources import files
from importlib.metadata import version
import platform
import shapely

from .board_changes import content_hash


def validation_engine_fingerprint():
    names=("validation.py","connectivity.py","zone_fill.py","geometry.py","pad_geometry.py","drill_geometry.py",
           "board.py","serialization.py","migrations.py","board_changes.py","postcheck_runner.py","validation_provenance.py")
    root=files("server.domain")
    return content_hash({"modules":{name:hashlib.sha256(root.joinpath(name).read_bytes()).hexdigest() for name in names},
        "python":platform.python_version(),"shapely":version("shapely"),"geos":shapely.geos_version_string})
