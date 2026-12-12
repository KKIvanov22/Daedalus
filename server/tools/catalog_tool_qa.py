"""Real owned catalog tool evidence and optional paid model-turn verification."""
import asyncio
from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
import time
from types import SimpleNamespace
import uuid

from sqlalchemy import func, select

from server.assistant.catalog_tools import CatalogTools, CatalogLookupArgs, CatalogSearchArgs, CatalogDetailArgs
from server.assistant.catalog_compare import CatalogComparisonRequest
from server.core.config import settings
from server.database import SessionLocal
from server.jobs.assistant_worker import claim, control, finish, update
from server.models import AssistantMessage


@contextmanager
def idle_inference(root):
    compose=["docker","compose","-f",str(root/"compose.yaml")]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(AssistantMessage).where(AssistantMessage.status.in_(["pending","running"])))==0,"Refusing to pause active inference"
    container=subprocess.check_output([*compose,"ps","-q","assistant-worker"],cwd=root,text=True).strip()
    assert re.fullmatch(r"[a-f0-9]{12,64}",container)
    def state():return json.loads(subprocess.check_output(["docker","inspect","--format","{{json .State}}",container],text=True))
    assert state()["Running"] and not state()["Paused"]
    try:
        subprocess.run([*compose,"pause","assistant-worker"],cwd=root,check=True,timeout=30)
        assert state()["Paused"]
        yield
    finally:
        subprocess.run([*compose,"unpause","assistant-worker"],cwd=root,check=True,timeout=30)
        assert state()["Running"] and not state()["Paused"]
        print(json.dumps({"inference_worker_restored":True}),flush=True)


def native_evidence(api,owner,fixture,browser):
    root=Path(__file__).resolve().parents[2]
    board=api.request("/boards/"+fixture["board_id"],token=owner)
    user=api.request("/auth/me",token=owner)["user_id"]
    rev=board["revision"]
    session_id=None;message_id=None
    with idle_inference(root):
        try:
            session_id=api.request("/assistant/sessions",{"board_id":fixture["board_id"],"expected_rev":rev,"provider_consent":True},owner,201)["session_id"]
            message_id=uuid.UUID(api.request(f"/assistant/sessions/{session_id}/messages",{"client_request_id":str(uuid.uuid4()),"expected_rev":rev,"text":"Local verification: inspect actual catalog tool evidence; cancel before inference."},owner,202)["message_id"])
            assert claim()==message_id
            bridge=CatalogTools(session_factory=SessionLocal,board_id=fixture["board_id"],revision_id=board["revision_id"],revision=rev,user_id=user,secret=settings.jwt_secret_key,max_bytes=settings.assistant_max_tool_bytes)
            async def execute():
                async def check():await asyncio.to_thread(control,message_id,heartbeat=True)
                async def tool(name,args,call_id):
                    result=await bridge.execute(name,args,call_id=call_id,check=check)
                    assert result.status in {"ok","partial"},result.data
                    update(message_id,"tool_result",result.model_dump(mode="json",by_alias=True),SimpleNamespace(id=call_id,name=name,arguments=args.model_dump(mode="json")))
                    return result.data["result"]
                identity=fixture["content"]["identity"];quantity=fixture["quantity"]
                lookup=await tool("get_component_specs",CatalogLookupArgs(selector={"kind":"mpn",**identity},field_filter=[{"key":quantity["key"],"target_unit":quantity["target_unit"]},{"key":quantity["key"],"rating_kind":"guaranteed","bound":"maximum"}]),"native-catalog-lookup")
                assert lookup["status"]=="matched" and [item["status"] for item in lookup["fields"]]==["matched","scope_not_reviewed"]
                assert lookup["fields"][0]["conversions"][0]["value"]==quantity["expected_value"]
                assert all(item["receipt"]["status"]=="unparsed" for item in lookup["provenance"]["sources"])
                search=await tool("search_component_catalog",CatalogSearchArgs(constraints=[{"kind":"quantity","key":quantity["key"],"rating_kind":"informational","bound":"exact","condition_scope":{"status":"unspecified","conditions":[]},"relation":"ge","value":quantity["expected_value"],"unit":quantity["target_unit"]}],limit=5),"native-catalog-search")
                assert search["scanned"]==2 and {item["record"]["part_id"] for item in search["candidates"]}=={item["part_id"] for item in fixture["comparison_candidates"]}
                comparison=await tool("compare_component_specs",CatalogComparisonRequest(candidates=fixture["comparison_candidates"],fields=[{"kind":"quantity","key":quantity["key"],"rating_kind":rating,"bound":bound,"condition_scope":{"status":"unspecified","conditions":[]},"target_unit":quantity["target_unit"],"preference":"lower"} for rating,bound in [("informational","exact"),("guaranteed","maximum")]]),"native-catalog-comparison")
                assert comparison["frontier_status"]=="insufficient_evidence" and comparison["preferred_frontier"] is None
                assert all(item["cells"][0]["status"]=="matched" and item["cells"][0]["converted_value"]==quantity["expected_value"] and item["cells"][1]["status"]=="scope_not_reviewed" for item in comparison["candidates"])
                reference=lookup["record"]
                index=next(index for index,item in enumerate(fixture["content"]["attributes"]) if item["key"]==quantity["key"])
                fragments=[];cursor=None
                while True:
                    detail=await tool("get_component_spec_detail",CatalogDetailArgs(part_id=reference["part_id"],revision_id=reference["revision_id"],section="attributes",attribute_index=index,max_characters=128,cursor=cursor),"native-catalog-detail-"+str(len(fragments)))
                    assert detail["offset"]==len("".join(fragments))
                    fragments.append(detail["content_fragment"])
                    if detail["complete"]:break
                    cursor=detail["next_cursor"]
                    assert len(fragments)<50
                attribute=json.loads("".join(fragments))
                assert attribute["value"]==fixture["content"]["attributes"][index]["value"] and attribute["conditions_status"]=="unspecified" and attribute["citations"]
                return reference
            reference=asyncio.run(execute())
            finish(message_id,error="cancelled")
            result=browser(root,{**fixture,"session_id":session_id,"message_id":str(message_id),"rev":rev,"pinned_revision_id":reference["revision_id"],"pinned_sha256":reference["sha256"]},tools=True)
            with SessionLocal() as db:
                message=db.get(AssistantMessage,message_id)
                assert message.status=="cancelled" and message.response is None and message.reserved_tokens==0
            return {"verification":"passed","session_id":session_id,"message_id":str(message_id),"browser":result,"inference_used":False}
        finally:
            if session_id:
                api.request(f"/assistant/sessions/{session_id}/cancel",{},owner)
            if message_id:finish(message_id,error="cancelled")


def model_turn(api,owner,fixture,browser):
    """Exactly one real turn; no fallback model, answer substitution or retry loop."""
    board=api.request("/boards/"+fixture["board_id"],token=owner)
    session=api.request("/assistant/sessions",{"board_id":fixture["board_id"],"expected_rev":board["revision"],"provider_consent":True},owner,201)["session_id"]
    identity=fixture["content"]["identity"];quantity=fixture["quantity"]
    prompt=(f"Use the owned reviewed catalog for exact manufacturer {identity['manufacturer']}, MPN {identity['mpn']}, package {identity['package']}. "
        f"Make one get_component_specs call with both filters for {quantity['key']}: informational/exact and guaranteed/maximum, each with unspecified conditions and display unit {quantity['target_unit']}; include source provenance and citations. "
        f"Search this project's catalog for the informational exact {quantity['key']} source value ge {quantity['expected_value']} {quantity['target_unit']} with unspecified conditions and outcome all; explain the actual met and unknown candidates. "
        f"Compare these explicit current source revision pins: {json.dumps(fixture['comparison_candidates'])}. "
        f"The second exact identity is {json.dumps(fixture['comparison_identity'])}. These are two labels reviewed from the SAME publisher PDF, not independent corroboration or proven distinct replacement products. "
        f"Compare two quantity fields for {quantity['key']}: informational/exact and guaranteed/maximum, both with unspecified conditions and display unit {quantity['target_unit']}. "
        "For this source-only comparison explicitly prefer lower for both fields; report missing-scope abstention rather than choosing a preferred frontier from an unreviewed guaranteed limit. "
        "Call the single multi-field lookup, the independent search, and the comparison of the supplied exact pins together in one response because all arguments are already known. Do not wait for unrelated read results or repeat an identity lookup, inspect unrelated candidate details, or request get_component_spec_detail; the lookup result includes source citations and provenance. "
        "For finish_answer.evidence_ids, copy the exact call_id strings from each successful lookup, search, and comparison result envelope; do not copy tool names or selector IDs. Use actual lookup, search AND comparison evidence, preserve authority and condition status, and state whether any board applicability or guaranteed operating limit has been established. Do not inherit values between identities.")
    message=api.request(f"/assistant/sessions/{session}/messages",{"client_request_id":str(uuid.uuid4()),"expected_rev":board["revision"],"text":prompt},owner,202)["message_id"]
    deadline=time.monotonic()+210
    while time.monotonic()<deadline:
        history=api.request(f"/assistant/sessions/{session}",token=owner)
        row=next(item for item in history["messages"] if item["message_id"]==message)
        if row["status"] not in {"pending","running"}:break
        time.sleep(1)
    else:
        api.request(f"/assistant/sessions/{session}/cancel",{},owner)
        raise AssertionError("Actual catalog model turn exceeded its bounded verification deadline")
    evidence=api.request(f"/assistant/sessions/{session}/messages/{message}/evidence",token=owner)["runs"]
    with SessionLocal() as db:
        saved=db.get(AssistantMessage,uuid.UUID(message))
        assert saved.reserved_tokens==0
        model=saved.model;usage=saved.usage
    proof={"session_id":session,"message_id":message,"status":row["status"],"model":model,"usage":usage,"tools":[item["tool"] for item in evidence],"inference_used":True}
    if row["status"] != "completed":
        return {"verification":"not_completed",**proof,"error_code":row.get("error_code"),"fabricated_answer":False}
    tool_names=[item["tool"] for item in evidence]
    names=set(tool_names)
    assert {"get_component_specs","search_component_catalog","compare_component_specs"}.issubset(names),proof
    assert tool_names.count("get_component_specs")==1 and tool_names.count("search_component_catalog")==1 and "get_component_spec_detail" not in names,proof
    for name in ["get_component_specs","search_component_catalog","compare_component_specs"]:
        assert any(item["tool"]==name and item["call_id"] in row["response"]["evidence_ids"] and item["result"]["status"] in {"ok","partial"} for item in evidence),row["response"]
    lookups=[item["result"]["data"]["result"] for item in evidence if item["tool"]=="get_component_specs" and item["call_id"] in row["response"]["evidence_ids"] and item["result"]["status"]=="ok"]
    requested_scopes={(quantity["key"],"informational","exact",quantity["target_unit"],"matched"),(quantity["key"],"guaranteed","maximum",quantity["target_unit"],"scope_not_reviewed")}
    assert any({(field["request"]["key"],field["request"]["rating_kind"],field["request"]["bound"],field["request"]["target_unit"],field["status"]) for field in result.get("fields",[])}>=requested_scopes
        and result.get("record",{}).get("part_id")==fixture["part_id"]
        and any(source.get("receipt",{}).get("status")=="unparsed" for source in result.get("provenance",{}).get("sources",[]))
        and any(attribute.get("attribute",{}).get("citations") for attribute in result.get("attributes",[])) for result in lookups),proof
    searches=[item["result"]["data"]["result"] for item in evidence if item["tool"]=="search_component_catalog" and item["call_id"] in row["response"]["evidence_ids"] and item["result"]["status"]=="ok"]
    assert any(result.get("query",{}).get("outcome")=="all"
        and result.get("classification_counts")=={"total":3,"met":2,"not_met":0,"unknown":1}
        and any(candidate.get("status")=="unknown" and candidate.get("checks",[{}])[0].get("reason")=="declared_missing" for candidate in result.get("candidates",[]))
        for result in searches),proof
    assert usage["total_tokens"] <= settings.assistant_max_total_tokens
    comparisons=[item["result"]["data"]["result"] for item in evidence if item["tool"]=="compare_component_specs" and item["call_id"] in row["response"]["evidence_ids"] and item["result"]["status"] in {"ok","partial"}]
    expected={(item["part_id"],item["revision_id"]) for item in fixture["comparison_candidates"]}
    expected_fields={(quantity["key"],"informational","exact","lower","unspecified"),(quantity["key"],"guaranteed","maximum","lower","unspecified")}
    comparison_proven=False
    for result in comparisons:
        candidates={(item["requested"]["part_id"],item["requested"]["revision_id"]) for item in result.get("candidates",[])}
        fields={(field["key"],field["rating_kind"],field["bound"],field["preference"],field["condition_scope"]["status"]) for field in result.get("fields",[])}
        if candidates==expected and fields==expected_fields and result.get("frontier_status")=="insufficient_evidence" and result.get("preferred_frontier") is None:
            assert all(field["condition_scope"]["conditions"]==[] and field.get("target_unit")==quantity["target_unit"] for field in result["fields"])
            assert all(item["status"]=="matched" and item["is_current"] for item in result["candidates"])
            comparison_proven=True
    assert comparison_proven,proof
    pins=[pin for item in evidence for pin in item["result"]["data"].get("catalog_records",[]) if pin["part_id"]==fixture["part_id"]]
    assert pins
    result=browser(Path(__file__).resolve().parents[2],{**fixture,"session_id":session,"message_id":message,"rev":board["revision"],"pinned_revision_id":pins[0]["revision_id"],"pinned_sha256":pins[0]["sha256"],"model_backed":True},tools=True)
    return {"verification":"passed",**proof,"response":row["response"],"browser":result}
