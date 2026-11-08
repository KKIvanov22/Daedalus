"""Actual owned publisher-source comparison controls; no inferred part data."""
import asyncio
import uuid

from sqlalchemy import event, select
from unittest.mock import patch

from server.assistant.catalog_compare import CatalogComparisonRequest,compare_specs
from server.assistant.catalog_store import CatalogStore
from server.assistant.catalog_tools import CatalogTools
from server.core.config import settings
from server.database import SessionLocal
from server.models import ComponentCatalogPart,ComponentCatalogDailyUsage


def verify(api,owner,fixture):
    board=fixture["board_id"];user=uuid.UUID(api.request("/auth/me",token=owner)["user_id"])
    first=api.request("/assistant/catalog/parts/"+fixture["part_id"],token=owner)
    second=api.request("/assistant/catalog/parts/"+fixture["comparison_part_id"],token=owner)
    fields=[]
    for key in [fixture["quantity"]["key"],fixture["text_case"]["key"]]:
        item=next(value for value in fixture["content"]["attributes"] if value["key"]==key)
        fields.append({"kind":item["kind"],"key":key,"rating_kind":item["rating_kind"],"condition_scope":{"status":item["conditions_status"],"conditions":item["conditions"]},"preference":"lower" if item["kind"]=="quantity" else "none",**({"bound":item["bound"],"target_unit":fixture["quantity"]["target_unit"]} if item["kind"]=="quantity" else {})})
    query={"candidates":[{"part_id":item["part_id"],"revision_id":item["head_revision_id"],"expected_head_revision_id":item["head_revision_id"]} for item in [first,second]],"fields":fields}
    path=f"/assistant/boards/{board}/catalog/compare"
    foreign=api.register()
    api.request(path,query,foreign,404);api.request(path,query,None,401)
    api.request(path,{"padding":"x"*131072},owner,413)
    api.request(path,{**query,"candidates":[query["candidates"][0]]*2},owner,422)
    def counters():
        with SessionLocal() as db:
            return (list(db.execute(select(ComponentCatalogPart.part_id,ComponentCatalogPart.version,ComponentCatalogPart.stored_bytes,ComponentCatalogPart.withdrawal_reserved_bytes).where(ComponentCatalogPart.owner_user_id==user).order_by(ComponentCatalogPart.part_id))),list(db.execute(select(ComponentCatalogDailyUsage.day,ComponentCatalogDailyUsage.reviews).where(ComponentCatalogDailyUsage.scope=="user",ComponentCatalogDailyUsage.scope_id==user))))
    before=counters()
    result=api.request(path,query,owner)
    assert result["frontier_status"]=="complete_for_requested_preferences" and result["preferred_frontier"]==[0,1]
    assert result["pairs"][0]["preference_result"]=="tie" and result["pairs"][0]["fields"][0]["left_minus_right"]["value"]=="0"
    assert all(item["cells"][0]["converted_value"]==fixture["quantity"]["expected_value"] for item in result["candidates"])
    absent={**fields[0],"rating_kind":"guaranteed","bound":"maximum"}
    unknown=api.request(path,{**query,"fields":[absent]},owner)
    assert unknown["preferred_frontier"] is None and unknown["frontier_status"]=="insufficient_evidence"
    assert all(item["cells"][0]["status"]=="scope_not_reviewed" for item in unknown["candidates"])
    assert counters()==before
    with SessionLocal() as db:
        statements=[]
        def observe(_conn,_cursor,statement,_parameters,_context,_many):statements.append(statement)
        connection=db.connection();event.listen(connection,"before_cursor_execute",observe)
        try:
            store=CatalogStore(db)
            with patch.object(store,"record",wraps=store.record) as bodies:
                native=compare_specs(store,uuid.UUID(board),user,CatalogComparisonRequest(**query))
            assert bodies.call_count==2 and native.preferred_frontier==[0,1]
        finally:event.remove(connection,"before_cursor_execute",observe)
        assert statements and all(value.lstrip().upper().startswith("SELECT") and "FOR UPDATE" not in value.upper() for value in statements)
    envelope=api.request("/boards/"+board,token=owner)
    bridge=CatalogTools(session_factory=SessionLocal,board_id=board,revision_id=envelope["revision_id"],revision=envelope["revision"],user_id=user,secret=settings.jwt_secret_key,max_bytes=settings.assistant_max_tool_bytes)
    async def run():
        async def check():pass
        return await bridge.execute("compare_component_specs",CatalogComparisonRequest(**query),call_id="actual-owned-comparison",check=check)
    tool=asyncio.run(run())
    assert tool.status=="ok" and len(tool.data["catalog_records"])==2 and tool.data["result"]["preferred_frontier"]==[0,1]
    assert counters()==before
    # A real amendment changes only the review note. Current selection must
    # fence the old head; an explicit historical pin remains reproducible.
    values={**fixture["content"],"review_note":"Explicit comparison head-fence QA; no source value or qualification was changed."}
    amended=api.request(f"/assistant/boards/{board}/catalog/reviews",{"client_request_id":str(uuid.uuid4()),"expected_revision_id":first["head_revision_id"],"content":values},owner,201)
    changed=api.request(path,query,owner)
    assert changed["candidates"][0]["status"]=="head_changed" and changed["candidates"][0]["record"] is None
    assert all(item["observation"] is None for item in changed["candidates"][0]["cells"])
    history_query={**query,"candidates":[{key:value for key,value in query["candidates"][0].items() if key!="expected_head_revision_id"},query["candidates"][1]]}
    historical=api.request(path,history_query,owner)
    assert historical["frontier_status"]=="complete_for_requested_preferences" and historical["candidates"][0]["is_current"] is False
    assert historical["candidates"][0]["record"]["sha256"]==first["head_sha256"]
    listed=api.request(f"/assistant/boards/{board}/catalog?mpn={fixture['content']['identity']['mpn']}",token=owner)
    assert {value["part_id"] for value in listed["parts"]}=={first["part_id"],second["part_id"]}
    assert api.request(f"/assistant/boards/{board}/catalog?mpn={fixture['content']['identity']['mpn'].lower()}",token=owner)["parts"]==[]
    return {"comparison_read_only":True,"real_tie_and_unknown_scopes":True,"stale_head_withheld":True,"explicit_history_reproduced":True,"amended_revision_id":amended["revision"]["revision_id"],"initial_revision_id":first["head_revision_id"],"fields":fields}
