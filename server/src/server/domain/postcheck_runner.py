"""Bounded child process for actual checks on one committed canonical revision."""
import json
import os
from pathlib import Path
import sys

from .board_changes import canonical_json, content_hash
from .serialization import from_payload, to_payload
from .validation import DEFAULT_RULES, evaluate_editor_board
from .validation_provenance import validation_engine_fingerprint

MAX_INPUT_BYTES=32*1024*1024
MAX_RESULT_BYTES=16*1024*1024


def evaluate(payload):
    if payload.get("schema")!="edit_post_check_input/1":raise ValueError("Invalid post-check input")
    board=from_payload(payload["board"])
    normalized=to_payload(board)
    if canonical_json(normalized)!=canonical_json(payload["board"]) or content_hash(normalized)!=payload["committed_sha256"]:
        raise ValueError("Post-check canonical binding differs")
    engine=validation_engine_fingerprint()
    if engine!=payload["expected_engine_sha256"]:raise ValueError("Post-check engine differs from approval")
    report,_=evaluate_editor_board(board)
    value={"schema":"edit_post_checks/1","phase":"post_commit","transaction_id":payload["transaction_id"],"revision_id":payload["revision_id"],
        "board_id":str(board.id),"revision":board.revision,"board_sha256":payload["committed_sha256"],"engine":"canonical_editor/1","engine_sha256":engine,
        "rules":[{"rule_id":rule.rule_id,"category":rule.category.value} for rule in DEFAULT_RULES],"report":to_payload(report),"is_valid":report.is_valid,
        "not_run":[{"analysis":name,"reason":"No bound analysis scenario was executed"} for name in ("spice","thermal")]}
    if payload.get("analysis_requests"):
        from server.assistant.proposal_analysis_contracts import AnalysisSource, validate_analysis_requests
        from server.assistant.proposal_analysis_engine import analysis_engine_fingerprint, evaluate_post_commit
        if payload["expected_analysis_engine_sha256"]!=analysis_engine_fingerprint():raise ValueError("Post-commit scenario engine differs from approval")
        requests=validate_analysis_requests(payload["analysis_requests"])
        sources=[AnalysisSource.model_validate(item) for item in payload["analysis_sources"]]
        value["bound_analyses"]=[item.model_dump(mode="json") for item in evaluate_post_commit(board,requests,sources)]
        value["not_run"][1]["reason"]="No spatial/transient thermal solve; requested scenario estimates are recorded separately"
    return value


def main():
    if len(sys.argv)!=5:return 2
    source,target=Path(sys.argv[1]),Path(sys.argv[2])
    memory,cpu=int(sys.argv[3]),int(sys.argv[4])
    if not 128<=memory<=1024 or not 5<=cpu<=600:return 2
    if os.name=="posix":
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(memory*1024*1024,memory*1024*1024))
        resource.setrlimit(resource.RLIMIT_CPU,(cpu,cpu+1))
        resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_RESULT_BYTES,MAX_RESULT_BYTES))
    try:
        if source.stat().st_size>MAX_INPUT_BYTES:return 2
        result=evaluate(json.loads(source.read_bytes()))
        raw=canonical_json(result).encode("utf-8")
        if len(raw)>MAX_RESULT_BYTES:return 3
        temporary=target.with_suffix(".tmp")
        temporary.write_bytes(raw)
        temporary.replace(target)
        return 0
    except (ValueError,TypeError,KeyError,MemoryError,OSError):return 4


if __name__=="__main__":sys.exit(main())
