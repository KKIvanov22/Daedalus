"""Read installed distribution metadata without importing app code or secrets."""
import importlib.metadata
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import sys


def inventory():
    version=sys.implementation.version
    suffix={"alpha":"a","beta":"b","candidate":"rc","final":""}[version.releaselevel]
    implementation=f"{version.major}.{version.minor}.{version.micro}"+(f"{suffix}{version.serial}" if suffix else "")
    environment={"implementation_name":sys.implementation.name,"implementation_version":implementation,
        "os_name":os.name,"platform_machine":platform.machine(),"platform_release":platform.release(),"platform_system":platform.system(),
        "platform_version":platform.version(),"python_full_version":platform.python_version(),"platform_python_implementation":platform.python_implementation(),
        "python_version":".".join(platform.python_version_tuple()[:2]),"sys_platform":sys.platform}
    packages=[];seen=set()
    for distribution in importlib.metadata.distributions():
        name=re.sub(r"[-_.]+","-",distribution.metadata["Name"]).lower()
        if name in seen:raise ValueError("Duplicate installed distribution identity")
        seen.add(name)
        source=json.loads(distribution.read_text("direct_url.json") or "{}")
        packages.append({"name":name,"version":distribution.version,"editable":source.get("dir_info",{}).get("editable",False),
            "local_source":source.get("url","").startswith("file:"),"direct_source":bool(source)})
    project_files={name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in ["pyproject.toml","uv.lock"] if Path(name).is_file()}
    return {"schema":"python_runtime_inventory/1","marker_environment":environment,"packages":sorted(packages,key=lambda item:item["name"]),"project_files_sha256":project_files}


if __name__=="__main__":print(json.dumps(inventory(),sort_keys=True,separators=(",",":")))
