"""Frozen development/audit scope study; optional real tokenizer, no inference."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
from importlib.resources import files
import json
from pathlib import Path
import platform
import sys
import zipfile

import shapely

from server.assistant.evaluation_scope import ScopeStudy, measure_world, wire


def main():
    root=Path(__file__).resolve().parents[2]
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partition",choices=["development","audit"],required=True)
    parser.add_argument("--manifest",type=Path,default=root/"docs/assistant/scope_benchmark.manifest.json")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--count-tokens",action="store_true",help="Send only these synthetic payloads to the configured model's tokenizer; never generate an answer")
    args=parser.parse_args();raw=args.manifest.read_bytes();study=ScopeStudy.model_validate_json(raw)
    output=args.output.resolve();output.parent.mkdir(parents=True,exist_ok=True)
    snapshot=output.with_suffix(".sources.zip");hashes={}
    if snapshot.exists():parser.error("Use a fresh output path; retained study snapshots cannot be overwritten")
    with output.open("xb"):pass
    with zipfile.ZipFile(snapshot,"x",compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("scope_benchmark.manifest.json",raw)
        package=Path(str(files("server")))
        paths=[("server/tools/benchmark_assistant_scope.py",Path(__file__).resolve())]
        paths.extend((f"server/src/server/{folder}/{path.name}",path) for folder in ["assistant","domain"] for path in sorted((package/folder).glob("*.py")))
        for name,path in paths:
            body=path.read_bytes();hashes[name]=hashlib.sha256(body).hexdigest();archive.writestr(name,body)
    report={"schema":"assistant_scope_report/1","partition":args.partition,"started_at":datetime.now(timezone.utc).isoformat(),
        "manifest_sha256":hashlib.sha256(raw).hexdigest(),"manifest":json.loads(raw),"source_sha256":hashes,"source_snapshot_sha256":hashlib.sha256(snapshot.read_bytes()).hexdigest(),
        "runtime":{"python":platform.python_version(),"system":platform.system(),"machine":platform.machine(),"processor":platform.processor(),"pydantic":version("pydantic"),"shapely":version("shapely"),"geos":shapely.geos_version_string,"httpx":version("httpx")},
        "measurement_scope":"In-process immutable projection and read/serialization wall times; excludes database, HTTP, browser and inference",
        "token_count_scope":"Exact serialized content payload only; excludes instructions, declarations, history and generated output",
        "inference_used":False,"answer_quality":None,"dollars_per_task":None,"image_only_baseline":None,"worlds":[]}
    counter=None;counter_error=None
    if args.count_tokens:
        from dotenv import load_dotenv
        from server.assistant.providers import ProviderError, adapter_for, resolve_config
        load_dotenv(Path(__file__).resolve().parents[1]/".env",override=False)
        try:
            config=resolve_config();counter=getattr(adapter_for(config),"count_text_tokens",None)
            report["tokenizer"]={"provider":config.provider,"model":config.model}
            if counter is None:counter_error="provider_token_count_unsupported"
        except ProviderError as error:counter_error=error.code
    seeds=getattr(study,args.partition+"_seeds")
    for seed in seeds:
        for topology in study.topologies:
            payloads={}
            try:
                value=measure_world(study,seed,topology,capture=lambda kind,body:payloads.__setitem__(kind,body))
                value["payload_sha256"]={kind:hashlib.sha256(body).hexdigest() for kind,body in payloads.items()}
                value["content_tokens"]={}
                for kind,body in payloads.items():
                    if not args.count_tokens:metric={"status":"not_requested","tokens":None}
                    elif counter_error:metric={"status":"unavailable","tokens":None,"error_code":counter_error}
                    else:
                        try:metric={"status":"measured","tokens":asyncio.run(counter(body.decode("utf-8")))}
                        except ProviderError as error:
                            counter_error=error.code;metric={"status":"unavailable","tokens":None,"error_code":counter_error}
                    value["content_tokens"][kind]=metric
            except Exception as error:
                value={"seed":seed,"topology":topology,"passed":False,"error_type":type(error).__name__,"error":str(error)}
            report["worlds"].append(value)
            print(json.dumps({"seed":seed,"topology":topology,"native_gates_passed":value["passed"]}),flush=True)
            report["finished_at"]=datetime.now(timezone.utc).isoformat()
            pending=output.with_suffix(output.suffix+".pending");pending.write_bytes(wire(report)+b"\n");pending.replace(output)
    report["world_records"]=len(report["worlds"])
    report["seed_clusters"]=len(seeds)
    report["independent_real_designs"]=False
    report["native_gates_passed"]=all(value["passed"] for value in report["worlds"])
    metrics=[metric for value in report["worlds"] for metric in value.get("content_tokens",{}).values()]
    report["all_content_tokens_measured"]=len(metrics)==4*len(report["worlds"]) and all(value["status"]=="measured" for value in metrics)
    report["full_A11_acceptance_proven"]=False
    pending=output.with_suffix(output.suffix+".pending");pending.write_bytes(wire(report)+b"\n");pending.replace(output)
    print(json.dumps({key:report[key] for key in ["world_records","seed_clusters","native_gates_passed","all_content_tokens_measured","inference_used","full_A11_acceptance_proven"]},indent=2))
    return 0 if report["native_gates_passed"] else 1


if __name__=="__main__":sys.exit(main())
