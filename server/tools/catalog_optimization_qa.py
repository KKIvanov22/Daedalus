"""Real publisher-source optimization API/tool controls; no synthetic ratings."""
import asyncio
import json
import time
import uuid

from sqlalchemy import event, select
from unittest.mock import patch

from server.assistant.catalog_optimization import OptimizationRequest, optimize_specs
from server.assistant.catalog_store import CatalogStore
from server.assistant.catalog_tools import CatalogTools
from server.assistant.toolsets import tool_names
from server.core.config import settings
from server.database import SessionLocal
from server.models import AssistantMessage, ComponentCatalogDailyUsage, ComponentCatalogPart


def build_request(fixture):
    first = next(item for item in fixture["content"]["attributes"] if item["key"] == "pin_count")
    literal = next(item for item in fixture["content"]["attributes"] if item["key"] == fixture["text_case"]["key"])
    text_condition = {"kind":"text","key":fixture["text_case"]["condition_key"],"value":fixture["text_case"]["condition_value"]}
    pins = []
    for index,key in enumerate(("part_id","variant_part_id")):
        part_id=fixture[key]
        part=fixture["parts"][index]
        revision=part["head_revision_id"]
        pins.append({"part_id":part_id,"revision_id":revision,"expected_head_revision_id":revision,"role":"baseline" if index==0 else "alternative"})
    return OptimizationRequest(candidates=pins,scenarios=[
        {
            "scenario_id":"package-scope","label":"Publisher package condition",
            "condition_scope":{"status":"complete","conditions":first["conditions"]},
            "constraints":[{"kind":"quantity","key":first["key"],"rating_kind":first["rating_kind"],"bound":first["bound"],"relation":"eq","value":first["value"],"unit":first["unit"]}],
            "objectives":[{"key":first["key"],"rating_kind":first["rating_kind"],"bound":first["bound"],"preference":"lower","target_unit":first["unit"]}],
        },
        {
            "scenario_id":"ordering-row","label":"Publisher ordering-row condition",
            "condition_scope":{"status":"complete","conditions":[text_condition]},
            "constraints":[{"kind":"text","key":literal["key"],"rating_kind":"informational","relation":"eq","value":literal["value"]}],
            "objectives":[{"key":first["key"],"rating_kind":first["rating_kind"],"bound":first["bound"],"preference":"lower","target_unit":first["unit"]}],
        },
    ])


def verify(api,owner,fixture):
    board=fixture["board_id"]
    user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    parts=[api.request(f"/assistant/catalog/parts/{fixture[key]}",token=owner) for key in ("part_id","variant_part_id")]
    fixture["parts"]=parts
    request=build_request(fixture)
    query=request.model_dump(mode="json")
    path=f"/assistant/boards/{board}/catalog/optimize"
    foreign=api.register()
    api.request(path,query,foreign,404)
    api.request(path,query,None,401)
    api.request(path,{"padding":"x"*131072},owner,413)
    api.request(path,{**query,"candidates":[query["candidates"][0]]*2},owner,422)

    def counters():
        with SessionLocal() as db:
            parts=list(db.execute(select(ComponentCatalogPart.part_id,ComponentCatalogPart.version,ComponentCatalogPart.stored_bytes,ComponentCatalogPart.withdrawal_reserved_bytes).where(ComponentCatalogPart.owner_user_id==user).order_by(ComponentCatalogPart.part_id)))
            daily=list(db.execute(select(ComponentCatalogDailyUsage.day,ComponentCatalogDailyUsage.reviews).where(ComponentCatalogDailyUsage.scope=="user",ComponentCatalogDailyUsage.scope_id==user)))
            return parts,daily

    before=counters()
    result=api.request(path,query,owner)
    assert result["schema"]=="component_alternative_optimization/1"
    assert result["status"]=="insufficient_evidence" and result["robust_source_frontier"] is None
    assert [item["scenario_id"] for item in result["scenarios"]]==["package-scope","ordering-row"]
    assert result["scenarios"][0]["evaluations"][0]["constraint_status"]=="passes"
    assert result["scenarios"][0]["evaluations"][1]["constraint_status"]=="unknown"
    assert all(item["source_frontier"] is None for item in result["scenarios"])
    assert all(len(item["pairs"])==1 for item in result["scenarios"])
    assert counters()==before

    with SessionLocal() as db:
        statements=[]
        def observe(_conn,_cursor,statement,_parameters,_context,_many):statements.append(statement)
        connection=db.connection();event.listen(connection,"before_cursor_execute",observe)
        try:
            store=CatalogStore(db)
            with patch.object(store,"record",wraps=store.record) as bodies:
                native=optimize_specs(store,uuid.UUID(board),user,request)
            assert bodies.call_count==4 and native.status=="insufficient_evidence"
        finally:event.remove(connection,"before_cursor_execute",observe)
        assert statements and all(value.lstrip().upper().startswith("SELECT") and "FOR UPDATE" not in value.upper() for value in statements)

    assert "optimize_component_alternatives" in tool_names("catalog_compare")
    envelope=api.request("/boards/"+board,token=owner)
    bridge=CatalogTools(session_factory=SessionLocal,board_id=board,revision_id=envelope["revision_id"],revision=envelope["revision"],user_id=user,secret=settings.jwt_secret_key,max_bytes=settings.assistant_max_tool_bytes)
    async def run():
        async def check():pass
        return await bridge.execute("optimize_component_alternatives",request,call_id="actual-owned-optimization",check=check)
    tool=asyncio.run(run())
    assert tool.status=="ok" and len(tool.data["catalog_records"])==2
    assert {item["revision_id"] for item in tool.data["catalog_records"]}=={part["head_revision_id"] for part in parts}
    assert tool.data["result"]["robust_source_frontier"] is None
    assert counters()==before
    fixture.update(optimization_query=query,optimization_path=path)
    fixture.update(optimization_candidates=[{"manufacturer":part["identity"]["manufacturer"],"mpn":part["identity"]["mpn"],"package":part["identity"]["package"],"version":part["version"]} for part in parts])
    return {"read_only":True,"multi_case_source_evaluation":True,"unknown_source_abstention":True,"current_head_pins":True,"account_and_project_scope":True,"tool_registered_and_dispatched":True,"select_only":True,"fixture_is_explicit_publisher_source_control":True,"inference_used":False,"optimization_candidates":fixture["optimization_candidates"]}


def model_turn(api,owner,fixture):
    """One actual configured-provider optimizer turn; never substitutes a tool or answer."""
    board_id=fixture["board_id"]
    board=api.request("/boards/"+board_id,token=owner)
    session=api.request("/assistant/sessions",{"board_id":board_id,"expected_rev":board["revision"],"provider_consent":True},owner,201)["session_id"]
    prompt=("Select the catalog_compare toolset, then call optimize_component_alternatives exactly once with this exact JSON request. "
        "Do not replace it with a lookup, search, pairwise comparison, calculation, or invented result. After the tool returns, report its status, whether a robust source frontier exists, and the precise missing or out-of-scope evidence. "
        "Do not recommend a replacement or claim that the two package labels are equivalent; this review only tests unknown-safe source evaluation. Request: "+json.dumps(fixture["optimization_query"],separators=(",",":")))
    message=api.request(f"/assistant/sessions/{session}/messages",{"client_request_id":str(uuid.uuid4()),"expected_rev":board["revision"],"text":prompt},owner,202)["message_id"]
    deadline=time.monotonic()+210
    while time.monotonic()<deadline:
        history=api.request(f"/assistant/sessions/{session}",token=owner)
        row=next(item for item in history["messages"] if item["message_id"]==message)
        if row["status"] not in {"pending","running"}:break
        time.sleep(1)
    else:
        api.request(f"/assistant/sessions/{session}/cancel",{},owner)
        raise AssertionError("Actual optimizer model turn exceeded its bounded verification deadline")
    with SessionLocal() as db:
        saved=db.get(AssistantMessage,uuid.UUID(message))
        model=saved.model if saved else None
        usage=saved.usage if saved else None
    proof={"session_id":session,"message_id":message,"status":row["status"],"model":model,"usage":usage,
        "inference_used":True,"fabricated_answer":False,"provider_error_code":row.get("error_code")}
    if row["status"]!="completed":
        return {"verification":"not_completed",**proof}
    runs=api.request(f"/assistant/sessions/{session}/messages/{message}/evidence",token=owner)["runs"]
    selected=[item for item in runs if item["tool"]=="optimize_component_alternatives" and item["result"]["status"]=="ok"]
    assert len(selected)==1, {**proof,"tools":[item["tool"] for item in runs],"error":"exactly one successful optimizer call was required"}
    call=selected[0]
    result=call["result"]["data"]["result"]
    expected={(item["part_id"],item["revision_id"]) for item in fixture["optimization_query"]["candidates"]}
    observed={(item["requested"]["part_id"],item["requested"]["revision_id"]) for item in result["candidates"]}
    assert observed==expected and result["status"]=="insufficient_evidence" and result["robust_source_frontier"] is None
    assert len(result["scenarios"])==2 and all(item["source_frontier"] is None for item in result["scenarios"])
    response=row["response"]
    assert call["call_id"] in response["evidence_ids"]
    assert usage and usage["total_tokens"]<=settings.assistant_max_total_tokens
    answer=response["answer_markdown"].casefold()
    assert "insufficient" in answer and "frontier" in answer
    return {"verification":"passed",**proof,"tools":[item["tool"] for item in runs],"optimizer_status":result["status"],"robust_source_frontier":result["robust_source_frontier"],"evidence_cited":True}
