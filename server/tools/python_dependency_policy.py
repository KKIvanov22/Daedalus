"""Fail-closed comparison of frozen exports, runtime inventories and audit results."""
import re

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version


MARKER_KEYS={"implementation_name","implementation_version","os_name","platform_machine","platform_release","platform_system","platform_version","python_full_version","platform_python_implementation","python_version","sys_platform"}


def selected_requirements(export,environment):
    if set(environment)!=MARKER_KEYS or any(not isinstance(value,str) or len(value)>2048 for value in environment.values()):raise ValueError("Incomplete runtime marker environment")
    selected={};parts=[]
    for raw in export.splitlines():
        line=raw.strip()
        if not line or line.startswith("#"):continue
        continuing=line.endswith("\\");parts.append(line[:-1].strip() if continuing else line)
        if continuing:continue
        logical=" ".join(parts);parts=[]
        head,*hashes=re.split(r"\s+--hash=",logical)
        requirement=Requirement(head)
        if requirement.url is not None:raise ValueError("Registry audit export contains a direct source")
        pins=list(requirement.specifier)
        if len(pins)!=1 or pins[0].operator!="==" or "*" in pins[0].version:raise ValueError("Audit requires exact frozen versions")
        if not hashes or any(not re.fullmatch(r"sha256:[0-9a-f]{64}",value) for value in hashes):raise ValueError("Audit export lacks complete artifact hashes")
        if requirement.marker and not requirement.marker.evaluate(environment={**environment,"extra":""}):continue
        name=canonicalize_name(requirement.name);version=str(Version(pins[0].version))
        if name in selected and selected[name]["version"]!=version:raise ValueError("Ambiguous frozen marker selection")
        item=selected.setdefault(name,{"name":name,"version":version,"hashes":set()});item["hashes"].update(hashes)
    if parts:raise ValueError("Incomplete frozen requirement line")
    if not selected:raise ValueError("Empty production dependency export")
    return {name:{**value,"hashes":sorted(value["hashes"])} for name,value in sorted(selected.items())}


def bind_inventory(inventory,export,project,expected_project_files):
    if set(inventory)!={"schema","marker_environment","packages","project_files_sha256"} or inventory["schema"]!="python_runtime_inventory/1":raise ValueError("Unexpected runtime inventory contract")
    if set(expected_project_files)!={"pyproject.toml","uv.lock"} or inventory["project_files_sha256"]!=expected_project_files:raise ValueError("Deployed manifest/lock bytes differ from the frozen release")
    expected=selected_requirements(export,inventory["marker_environment"])
    packages=inventory["packages"]
    if not isinstance(packages,list) or not 1<=len(packages)<=1000:raise ValueError("Invalid installed dependency count")
    actual={}
    for item in packages:
        if set(item)!={"name","version","editable","local_source","direct_source"} or not isinstance(item["name"],str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*",item["name"]):raise ValueError("Invalid installed dependency identity")
        if not isinstance(item["version"],str) or len(item["version"])>128:raise ValueError("Invalid installed dependency version")
        if any(type(item[key]) is not bool for key in ["editable","local_source","direct_source"]):raise ValueError("Invalid dependency source metadata")
        Version(item["version"])
        if item["name"] in actual:raise ValueError("Duplicate installed dependency identity")
        actual[item["name"]]=item
    name=canonicalize_name(project["name"])
    local=actual.pop(name,None)
    if local is None or Version(local["version"])!=Version(project["version"]) or not all(local[key] for key in ["editable","local_source","direct_source"]):raise ValueError("First-party installation does not match the frozen local project")
    if set(actual)!=set(expected):raise ValueError("Installed dependency names differ from the exact production export")
    for name,item in actual.items():
        if Version(item["version"])!=Version(expected[name]["version"]) or any(item[key] for key in ["editable","local_source","direct_source"]):raise ValueError("Installed dependency version/source differs from the frozen registry export: "+name)
    return expected,local


def hashed_requirements(expected):
    return "".join(f"{name}=={value['version']} \\\n"+" \\\n".join("    --hash="+digest for digest in value["hashes"])+"\n" for name,value in expected.items())


def audit_outcome(value,expected,returncode):
    if not isinstance(value,dict) or not isinstance(value.get("dependencies"),list) or value.get("fixes"):raise ValueError("Malformed or mutating audit result")
    seen=set();vulnerabilities=[]
    for item in value["dependencies"]:
        name=canonicalize_name(item["name"])
        if name in seen or name not in expected or Version(item["version"])!=Version(expected[name]["version"]) or item.get("skip_reason"):raise ValueError("Audit skipped, duplicated or substituted an installed dependency")
        seen.add(name)
        if not isinstance(item.get("vulns"),list):raise ValueError("Audit lacks explicit vulnerability outcomes")
        for finding in item["vulns"]:
            if not isinstance(finding.get("id"),str) or not finding["id"] or len(finding["id"])>200:raise ValueError("Audit finding lacks a valid identity")
            vulnerabilities.append({"package":name,"version":item["version"],"id":finding["id"],"aliases":finding.get("aliases",[]),"fix_versions":finding.get("fix_versions",[])})
    if seen!=set(expected) or returncode!=(1 if vulnerabilities else 0):raise ValueError("Audit exit code or complete dependency coverage differs")
    return {"packages_audited":len(seen),"vulnerabilities":vulnerabilities,"passed":not vulnerabilities}


def runtime_coverage(targets,runtimes,*,discovery_complete):
    expected=set(targets)
    collected=bool(expected) and discovery_complete and len(expected)==len(targets) and len(runtimes)==len(expected) and {(item["service"],item["container_id"]) for item in runtimes}==expected
    return collected,collected and all(item["audit_status"] in {"passed","vulnerable"} for item in runtimes)
