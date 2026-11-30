# /// script
# requires-python = ">=3.11"
# dependencies = ["pip-audit==2.10.1", "PyYAML==6.0.3", "packaging==26.4"]
# ///
"""Audit every server Compose runtime against its frozen production lock.

Run through `uv run --frozen --script` to isolate the scanner from application
environments. Docker inspection executes only the adjacent stdlib inventory
helper over stdin. It never imports application configuration or reads env vars.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

import yaml

from python_dependency_policy import audit_outcome, bind_inventory, hashed_requirements, runtime_coverage


def digest(body):return hashlib.sha256(body).hexdigest()


def wire(value):return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()


def process(arguments,root,*,input=None,timeout=60):
    result=subprocess.run(arguments,cwd=root,input=input,capture_output=True,text=True,encoding="utf-8",timeout=timeout)
    if len(result.stdout.encode())>8*1024*1024:raise ValueError("Inspection output exceeds its bounded input")
    return result


def require(arguments,root,*,input=None,timeout=60):
    result=process(arguments,root,input=input,timeout=timeout)
    if result.returncode:raise ValueError("Inspection command failed with exit code "+str(result.returncode))
    return result.stdout


def service_names(root,requested):
    config=yaml.safe_load((root/"compose.yaml").read_bytes())
    names=[]
    for name,value in config["services"].items():
        build=value.get("build");context=build if isinstance(build,str) else build.get("context") if isinstance(build,dict) else None
        if context and (root/context).resolve()==(root/"server").resolve():names.append(name)
    if not names or requested and not set(requested)<=set(names):raise ValueError("Requested scope is not a configured server build")
    return sorted(set(requested or names))


def main():
    root=Path(__file__).resolve().parents[2]
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True,help="Fresh directory for retained exact inventories, hashed inputs and raw scanner evidence")
    parser.add_argument("--service",action="append",help="Explicit subset; default is every Compose service built from this server context")
    args=parser.parse_args();output=args.output_dir.resolve();output.mkdir(parents=True,exist_ok=False)
    sources=[root/"compose.yaml",root/".gitignore",root/"server/.dockerignore",root/"server/pyproject.toml",root/"server/uv.lock",Path(__file__).resolve(),Path(__file__).with_suffix(".py.lock"),Path(__file__).with_name("python_dependency_inventory.py"),Path(__file__).with_name("python_dependency_policy.py")]
    source_hashes={path.relative_to(root).as_posix():digest(path.read_bytes()) for path in sources}
    project=tomllib.loads((root/"server/pyproject.toml").read_text())["project"]
    docker,uv=shutil.which("docker"),shutil.which("uv")
    if not docker or not uv:raise ValueError("Docker and uv are required for exact release inspection")
    names=service_names(root,args.service)
    report={"schema":"python_release_dependencies/1","status":"running","started_at":datetime.now(timezone.utc).isoformat(),
        "services":names,"source_sha256":source_hashes,"pip_audit_version":version("pip-audit"),"packaging_version":version("packaging"),
        "scope":"Installed project-venv registry dependencies in every selected server container; excludes the verified local first-party project, global build tools, interpreter, OS libraries and non-Python services",
        "mutations_performed":False,"ignored_advisories":[],"runtimes":[],"audits":[],"errors":[]}
    def save():
        pending=output/"report.pending.json";pending.write_bytes(wire(report)+b"\n");pending.replace(output/"report.json")
    save()
    try:
        export=require([uv,"export","--frozen","--no-dev","--no-emit-project","--no-annotate","--no-header","--format","requirements-txt"],root/"server")
        (output/"frozen-production-requirements.txt").write_bytes(export.encode("utf-8"))
        report["export_sha256"]=digest(export.encode())
        inventory_source=Path(__file__).with_name("python_dependency_inventory.py").read_text()
        targets=[];initial={}
        for service in names:
            identifiers=require([docker,"compose","ps","--all","--quiet",service],root).split()
            if not identifiers:raise ValueError("Configured service has no release runtime: "+service)
            initial[service]=sorted(identifiers)
            for identifier in identifiers:
                if not re.fullmatch(r"[0-9a-f]{64}",identifier):raise ValueError("Unexpected container identity")
                targets.append((service,identifier))
        groups={};observations={}
        def inspect(target):
            service,identifier=target
            image=require([docker,"inspect","--format={{.Image}}",identifier],root).strip()
            if not re.fullmatch(r"sha256:[0-9a-f]{64}",image):raise ValueError("Unexpected release image identity")
            body=require([docker,"exec","-i",identifier,"/app/.venv/bin/python","-"],root,input=inventory_source,timeout=30)
            inventory=json.loads(body)
            return service,identifier,image,inventory
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(inspect,target) for target in targets]
            for target,future in zip(targets,futures):
                service,identifier=target
                try:
                    service,identifier,image,inventory=future.result()
                    body=wire(inventory);(output/f"inventory-{identifier}.json").write_bytes(body+b"\n")
                    entry={"service":service,"container_id":identifier,"image":image,"inventory_sha256":digest(body+b"\n"),"lock_matches":False,"audit_status":"not_audited_due_to_lock_mismatch"}
                    report["runtimes"].append(entry);observations[identifier]=(image,body)
                    expected,local=bind_inventory(inventory,export,project,{"pyproject.toml":source_hashes["server/pyproject.toml"],"uv.lock":source_hashes["server/uv.lock"]})
                    requirements=hashed_requirements(expected);key=digest(requirements.encode())
                    groups.setdefault(key,{"requirements":requirements,"expected":expected})
                    entry.update(lock_matches=True,first_party_project=local,registry_packages=len(expected),audit_input_sha256=key,audit_status="pending")
                except Exception as error:
                    report["errors"].append({"service":service,"container_id":identifier,"type":type(error).__name__,"message":str(error) if isinstance(error,ValueError) else "Runtime inspection failed"})
                save()
        for key,group in groups.items():
            requirements=output/f"requirements-{key}.txt";requirements.write_bytes(group["requirements"].encode("utf-8"))
            artifact=output/f"pip-audit-{key}.json"
            result=process([sys.executable,"-m","pip_audit","--requirement",str(requirements),"--require-hashes","--no-deps","--disable-pip","--strict","--format","json","--progress-spinner","off","--timeout","15","--output",str(artifact)],root,timeout=180)
            if artifact.stat().st_size>8*1024*1024:raise ValueError("Audit artifact exceeds its bounded input")
            value=json.loads(artifact.read_bytes())
            outcome=audit_outcome(value,group["expected"],result.returncode)
            report["audits"].append({"input_sha256":key,"artifact":artifact.name,"artifact_sha256":digest(artifact.read_bytes()),**outcome})
            for entry in report["runtimes"]:
                if entry.get("audit_input_sha256")==key:entry["audit_status"]="passed" if outcome["passed"] else "vulnerable"
            save()
        # A release/configuration change during collection cannot create a
        # mixed-snapshot clean report. Recheck every container and source.
        for service,identifiers in initial.items():
            if sorted(require([docker,"compose","ps","--all","--quiet",service],root).split())!=identifiers:raise ValueError("Compose release changed during dependency inspection")
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[pool.submit(inspect,target) for target in targets]
            for future in futures:
                service,identifier,image,inventory=future.result()
                if identifier not in observations or observations[identifier]!=(image,wire(inventory)):raise ValueError("Runtime dependency snapshot changed during audit")
        for path in sources:
            if digest(path.read_bytes())!=source_hashes[path.relative_to(root).as_posix()]:raise ValueError("Frozen release sources changed during audit")
    except Exception as error:
        report["errors"].append({"type":type(error).__name__,"message":str(error) if isinstance(error,ValueError) else "Dependency inspection/audit did not complete"})
    collected,complete=runtime_coverage(targets if "targets" in locals() else [],report["runtimes"],discovery_complete=set(initial if "initial" in locals() else {})==set(names))
    passed=complete and not report["errors"] and bool(report["audits"]) and all(entry["audit_status"]=="passed" for entry in report["runtimes"])
    report.update(status="passed" if passed else "failed",finished_at=datetime.now(timezone.utc).isoformat(),complete_inventory_coverage=collected,complete_runtime_coverage=complete,known_vulnerabilities=sum(len(value["vulnerabilities"]) for value in report["audits"]) if complete else None)
    save();print(json.dumps({"status":report["status"],"services":len(names),"runtimes":len(report["runtimes"]),"audited_dependency_sets":len(report["audits"]),"known_vulnerabilities":report["known_vulnerabilities"],"errors":len(report["errors"])},indent=2))
    return 0 if passed else 1


if __name__=="__main__":sys.exit(main())
