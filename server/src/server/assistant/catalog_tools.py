"""Server-scoped read-only catalog tools and lossless bounded record sections."""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from typing import Annotated, Literal
import uuid

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import select

from server.models import PcbBoard, PcbBoardRevision, Project
from .catalog_lookup import LookupRecord, SpecFieldFilter, SpecLookupRequest, lookup_specs
from .catalog_review_check import ReviewHead
from .catalog_search import CatalogConstraint, CatalogSearchRequest, search_catalog
from .catalog_compare import CatalogComparisonRequest, compare_specs
from .catalog_optimization import OptimizationRequest, optimize_specs
from .catalog_store import CatalogStore
from .dcp import DcpModel, ToolResult, packet
from .reads import CursorCodec


class CatalogLookupArgs(SpecLookupRequest):
    field_filter: Annotated[list[SpecFieldFilter], Field(max_length=4)] = Field(default_factory=list)
    limit: Annotated[int, Field(strict=True, ge=1, le=5)] = 5
    view: Literal["identity", "fields"] = "fields"

    @model_validator(mode="after")
    def identity_view(self):
        if self.view == "identity" and self.field_filter:
            raise ValueError("Identity view has no field filter")
        return self


class CatalogSearchArgs(CatalogSearchRequest):
    constraints: Annotated[list[CatalogConstraint], Field(min_length=1,max_length=4)]
    outcome: Literal["all","met","not_met","unknown"] = "met"
    limit: Annotated[int, Field(strict=True,ge=1,le=5)] = 5


DetailSection = Literal["overview","attributes","conditions","citations","sources","source_references","revision_evidence","identity_evidence","missing","review_note"]


class CatalogDetailArgs(DcpModel):
    part_id: uuid.UUID
    revision_id: uuid.UUID
    section: DetailSection
    attribute_index: Annotated[int,Field(strict=True,ge=0,le=63)] | None = None
    source_index: Annotated[int,Field(strict=True,ge=0,le=7)] | None = None
    cursor: Annotated[str,Field(strict=True,max_length=2048)] | None = None
    max_characters: Annotated[int,Field(strict=True,ge=128,le=2048)] = 1024

    @model_validator(mode="after")
    def selection(self):
        if self.section in {"conditions","citations"} and self.attribute_index is None:
            raise ValueError("Select the original attribute index")
        if self.attribute_index is not None and self.section not in {"attributes","conditions","citations"}:
            raise ValueError("This section has no attribute index")
        if self.section == "revision_evidence" and self.source_index is None:
            raise ValueError("Select a source index")
        if self.source_index is not None and self.section not in {"sources","source_references","revision_evidence"}:
            raise ValueError("This section has no source index")
        return self


class CatalogDetailResult(DcpModel):
    schema_: Literal["component_spec_detail/1"] = Field(alias="schema",default="component_spec_detail/1")
    project_id: uuid.UUID
    read_started_at: AwareDatetime
    record: LookupRecord
    current_head: ReviewHead
    is_current: bool
    section: DetailSection
    attribute_index: Annotated[int,Field(strict=True,ge=0,le=63)] | None
    source_index: Annotated[int,Field(strict=True,ge=0,le=7)] | None
    encoding: Literal["section_json/1"] = "section_json/1"
    section_sha256: Annotated[str,Field(pattern=r"^[0-9a-f]{64}$")]
    section_characters: Annotated[int,Field(strict=True,ge=1)]
    offset: Annotated[int,Field(strict=True,ge=0)]
    content_fragment: Annotated[str,Field(min_length=1,max_length=2048)]
    fragment_is_full_section: bool
    complete: bool
    next_cursor: Annotated[str,Field(max_length=2048)] | None


CATALOG_TOOLS = {
    "optimize_component_alternatives": (OptimizationRequest,"Evaluate two to four exact current catalog revision pins (one baseline) against source-qualified constraints and numeric objectives in two to four distinct complete condition cases. Every case is evaluated independently; the robust source frontier contains only alternatives that pass every declared source constraint and remain nondominated in every case. Compare against the explicit baseline, follow all evidence, and inspect exact citations before recommending. This is human-reviewed source comparison only: it does not bind parts to board components, prove package/pinout/electrical/thermal equivalence or applicability, simulate candidates, or modify the board. No weighted winner is invented; explicit Pareto tradeoffs and unknown evidence remain visible."),
    "compare_component_specs": (CatalogComparisonRequest,"Compare two to four explicit owned catalog revision pins across fully qualified quantity/text fields. This reads the exact supplied pins and scopes; do not repeat those same lookups first. It returns field observations and immutable record references, not source citations; use get_component_specs for source citations and provenance. Specify numeric lower/higher preferences explicitly; none means no preference. Deltas use canonical units (absolute-temperature subtraction yields delta_K). Missing/withdrawn/changed/incompatible scopes block preference dominance. Source-only Pareto frontier is computed only when all preferred comparisons are known; it never certifies replacement, package/pinout equivalence or board applicability. Historical pins remain historical."),
    "get_component_specs": (CatalogLookupArgs,"Read exact owned project catalog identities and human-reviewed source claims. No alias/family matching. Resolve ambiguous candidates explicitly. Field filters preserve rating/bound/full condition scopes; unspecified/partial conditions never become guaranteed applicability. Values retain sources, original receipt status and immutable revision/hash. Missing/withdrawn scopes have no fallback. Use identity view to discover pins without claims; use get_component_spec_detail for oversized records. Maximum four filters/five candidate identities."),
    "search_component_catalog": (CatalogSearchArgs,"Select owned current catalog candidates with exact source predicates, using the claim index before canonical rechecks. Default outcome met; unknown claims never qualify. Each constraint must supply rating/bound/whole condition scope. Counts cover all outcomes in the identity scope; pages follow creation time, not preference. Maximum four predicates/five results. Source predicates do not certify replacement, pinout, package equivalence or board applicability. Follow next_cursor; inspect returned review pins and qualifications before conclusions."),
    "get_component_spec_detail": (CatalogDetailArgs,"Read a lossless section of an exact owned immutable review pin. Original attribute/source indexes are zero based. For large results follow signed next_cursor until complete, concatenate content_fragment in offset order and parse section_json/1 JSON; fragment_is_full_section is true only for a whole section in one response. A trailing page alone is not full evidence. Inspect conditions/citations/sources before engineering conclusions. Overview contains counts and original keys/indexes, without source values. Historical pins remain historical; receipt unparsed never means automated spec verification."),
}


def identity_snapshot(data):
    return {key:data[key] for key in ["schema","project_id","read_started_at","selector","status","candidate_count","candidates","next_cursor","record","current_head","is_current","selection"] if key in data}


def record_references(data):
    records=[data.get("record"),*(item.get("record") for item in data.get("candidates",[]) if isinstance(item,dict))]
    records.extend(evaluation.get("record") for scenario in data.get("scenarios",[]) if isinstance(scenario,dict)
        for evaluation in scenario.get("evaluations",[]) if isinstance(evaluation,dict))
    unique={}
    for record in records:
        if record is not None:
            unique.setdefault((record["revision_id"],record["sha256"]),record)
    return [{"part_id":record["part_id"],"revision_id":record["revision_id"],"sha256":record["sha256"],"manufacturer":record["identity"]["manufacturer"],"mpn":record["identity"]["mpn"],"package":record["identity"]["package"],"version":record["version"],"state":record["state"]} for record in unique.values()]


_MODEL_RECORD_FIELDS = ("part_id", "revision_id", "sha256", "version", "state", "identity")
_MODEL_RECEIPT_FIELDS = ("schema", "status", "sha256", "source_id", "requested_url", "final_url", "fetched_at", "size_bytes", "content_type")


def _record_model_view(value):
    if not isinstance(value, dict):
        return value
    return {key: value[key] for key in _MODEL_RECORD_FIELDS if key in value}


def _provenance_model_view(value):
    if not isinstance(value, dict):
        return value
    result = {key: item for key, item in value.items() if key not in {"source_references", "reviewed_by_user_id"}}
    sources = []
    for source in value.get("sources", []):
        if not isinstance(source, dict):
            continue
        projected = {key: source[key] for key in ("document_id", "parse_id", "pdf_sha256", "document_revision", "revision_evidence") if key in source}
        receipt = source.get("receipt")
        if isinstance(receipt, dict):
            projected["receipt"] = {key: receipt[key] for key in _MODEL_RECEIPT_FIELDS if key in receipt}
        sources.append(projected)
    if "sources" in value:
        result["sources"] = sources
    return result


def catalog_model_view(output):
    """Keep exact source claims/citations while omitting repeated archive metadata from provider context."""
    if not isinstance(output, dict) or output.get("tool") not in CATALOG_TOOLS:
        return output
    data = output.get("data")
    if not isinstance(data, dict) or data.get("schema") != "catalog_tool/1":
        return output
    result = data.get("result")
    if not isinstance(result, dict):
        return output
    projected = dict(result)
    if result.get("schema") == "component_spec_lookup/1":
        for key in ("record", "current_head"):
            if key in result:
                projected[key] = _record_model_view(result[key])
        if "provenance" in result:
            projected["provenance"] = _provenance_model_view(result["provenance"])
    elif result.get("schema") == "component_catalog_search/1":
        projected["candidates"] = [{
            **candidate,
            **({"head": _record_model_view(candidate["head"])} if isinstance(candidate.get("head"), dict) else {}),
            **({"record": _record_model_view(candidate["record"])} if isinstance(candidate.get("record"), dict) else {}),
        } for candidate in result.get("candidates", [])]
    elif result.get("schema") == "component_spec_comparison/1":
        projected["candidates"] = [{
            **candidate,
            **({"record": _record_model_view(candidate["record"])} if isinstance(candidate.get("record"), dict) else {}),
            **({"current_head": _record_model_view(candidate["current_head"])} if isinstance(candidate.get("current_head"), dict) else {}),
        } for candidate in result.get("candidates", [])]
    elif result.get("schema") == "component_spec_optimization/1":
        def compact_records(value):
            if isinstance(value, list):
                return [compact_records(item) for item in value]
            if isinstance(value, dict):
                return {key: _record_model_view(item) if key in {"record", "head", "current_head"} and isinstance(item, dict) else compact_records(item) for key, item in value.items()}
            return value
        projected = compact_records(projected)
    records = data.get("catalog_records", [])
    projected_records = [{key: item[key] for key in ("part_id", "revision_id", "sha256", "manufacturer", "mpn", "package", "version", "state") if key in item} for item in records if isinstance(item, dict)]
    model_data = {
        "schema": "catalog_tool/1",
        "model_view": "catalog_tool_model_view/1",
        "omitted_fields": ["record byte sizes and previous-revision metadata", "duplicated source references", "reviewer user IDs", "publisher transport validators and peer addresses", "fetcher, source-policy and parser implementation digests"],
        "project_id": data.get("project_id"),
        "result": projected,
        "catalog_records": projected_records,
    }
    return {**output, "data": model_data}


def section_value(record,args):
    review=record.review
    bound={item.document_id:item for item in review.sources} if review else {}
    ordered_sources=[bound[item.document_id] for item in review.content.sources] if review else []
    if args.section == "overview":
        return {"state":record.state,"interpretation":"human_reviewed_source_claims" if review else None,"units_version":review.units_version if review else None,
            "reviewed_by_user_id":str(record.reviewed_by_user_id),"reviewed_at":record.created_at.isoformat(),
            "attributes":[{"index":index,"key":item.key,"kind":item.kind,"rating_kind":item.rating_kind,"bound":getattr(item,"bound",None),"conditions_status":item.conditions_status,"condition_count":len(item.conditions),"citation_count":len(item.citations)} for index,item in enumerate(review.content.attributes if review else [])],
            "sources":[{"index":index,"document_id":str(item.document_id),"parse_id":str(item.parse_id),"pdf_sha256":item.receipt.sha256} for index,item in enumerate(ordered_sources)],
            "missing_count":len(review.content.missing) if review else 0,"withdrawal_reason":record.withdrawal_reason}
    if review is None:
        raise HTTPException(409,"Withdrawn record has no reviewed source claims")
    if args.section in {"attributes","conditions","citations"}:
        if args.attribute_index is not None:
            if args.attribute_index >= len(review.content.attributes): raise HTTPException(404,"Attribute index not found in this revision")
            item=review.content.attributes[args.attribute_index]
            return item.model_dump(mode="json") if args.section == "attributes" else [value.model_dump(mode="json") for value in getattr(item,args.section)]
        return [item.model_dump(mode="json") for item in review.content.attributes]
    if args.section in {"sources","source_references","revision_evidence"}:
        values=ordered_sources if args.section == "sources" else review.content.sources
        if args.source_index is not None:
            if args.source_index >= len(values): raise HTTPException(404,"Source index not found in this revision")
            item=values[args.source_index]
            return [value.model_dump(mode="json") for value in item.revision_evidence] if args.section == "revision_evidence" else item.model_dump(mode="json",by_alias=True)
        return [item.model_dump(mode="json",by_alias=True) for item in values]
    if args.section == "identity_evidence": return [item.model_dump(mode="json") for item in review.content.identity_evidence]
    if args.section == "missing": return [item.model_dump(mode="json") for item in review.content.missing]
    return review.content.review_note


class CatalogTools:
    def __init__(self,*,session_factory,board_id,revision_id,revision,user_id,secret,max_bytes):
        self.session_factory=session_factory
        self.board_id,self.revision_id,self.user_id=map(lambda value:uuid.UUID(str(value)),[board_id,revision_id,user_id])
        self.revision,self.secret,self.max_bytes=revision,secret,max_bytes
        self.cursors=CursorCodec(secret)

    def _scope(self,db):
        current=db.scalar(select(PcbBoard.current_revision).join(PcbBoardRevision,PcbBoardRevision.board_id==PcbBoard.board_id).join(Project,Project.project_id==PcbBoard.project_id).where(PcbBoard.board_id==self.board_id,PcbBoardRevision.revision_id==self.revision_id,PcbBoardRevision.revision==self.revision,Project.owner_user_id==self.user_id))
        if current is None: raise HTTPException(404,"Board revision not found")
        if current != self.revision: raise HTTPException(409,"Pinned board revision is stale")

    def _detail(self,store,args):
        started=datetime.now(timezone.utc)
        project=store.documents.board_project(self.board_id,self.user_id)
        part=store.owned(args.part_id,self.user_id)
        if part.project_id != project.project_id: raise HTTPException(404,"Catalog part not found for this project")
        _raw,record,metadata=store.record(args.part_id,args.revision_id,self.user_id)
        value=section_value(record,args)
        encoded=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))
        sha=hashlib.sha256(encoded.encode()).hexdigest()
        binding={"tool":"catalog_detail","board":str(self.board_id),"board_revision":str(self.revision_id),"user":str(self.user_id),"project":str(project.project_id),"record":metadata["revision"]["record_sha256"],"section":sha,"query":args.model_dump(mode="json",exclude={"cursor"})}
        offset=self.cursors.offset(args.cursor,binding)
        if offset >= len(encoded): raise ValueError("Cursor is outside this record section")
        reference=LookupRecord(part_id=record.part_id,revision_id=record.revision_id,sha256=metadata["revision"]["record_sha256"],record_bytes=metadata["revision"]["record_bytes"],version=record.version,state=record.state,identity=record.identity,previous_revision_id=record.previous_revision_id,previous_sha256=record.previous_sha256)
        head=metadata["part"]
        end=min(offset+args.max_characters,len(encoded))
        return CatalogDetailResult(project_id=project.project_id,read_started_at=started,record=reference,current_head=ReviewHead(part_id=record.part_id,revision_id=head["head_revision_id"],sha256=head["head_sha256"],version=head["version"],state=head["state"],identity=head["identity"]),is_current=metadata["is_current"],section=args.section,attribute_index=args.attribute_index,source_index=args.source_index,section_sha256=sha,section_characters=len(encoded),offset=offset,content_fragment=encoded[offset:end],fragment_is_full_section=offset==0 and end==len(encoded),complete=end==len(encoded),next_cursor=self.cursors.next(end,binding) if end<len(encoded) else None)

    def _read(self,tool,args):
        with self.session_factory() as db:
            self._scope(db)
            store=CatalogStore(db)
            if tool == "get_component_specs":
                result=lookup_specs(store,self.board_id,self.user_id,SpecLookupRequest.model_validate(args.model_dump(exclude={"view"})))
                data=result.model_dump(mode="json",by_alias=True)
                if args.view == "identity":
                    data=identity_snapshot(data)
                    data.update(source_schema=data.pop("schema"),schema="catalog_identity/1",complete=False,omitted=["attributes","fields","declared_missing","provenance"],guidance="Identity view has no claim data. Read fields or pinned record sections.")
            elif tool == "search_component_catalog":
                data=search_catalog(store,self.board_id,self.user_id,args,self.secret).model_dump(mode="json",by_alias=True)
            elif tool == "compare_component_specs":
                data=compare_specs(store,self.board_id,self.user_id,args).model_dump(mode="json",by_alias=True)
            elif tool == "optimize_component_alternatives":
                data=optimize_specs(store,self.board_id,self.user_id,args).model_dump(mode="json",by_alias=True)
            elif tool == "get_component_spec_detail":
                data=self._detail(store,args).model_dump(mode="json",by_alias=True)
            else: raise ValueError("Unknown catalog tool")
            self._scope(db)
            return data

    async def execute(self,tool,args,*,call_id,check):
        base=dict(call_id=call_id,tool=tool,board_id=str(self.board_id),rev=self.revision,evidence=[],warnings=[])
        try:
            await check()
            data=await asyncio.to_thread(self._read,tool,args)
            await check()
        except HTTPException as error:
            status="invalid_request" if error.status_code in {400,404,409,422} else "unavailable" if error.status_code in {429,503} else "failed"
            return ToolResult(**base,status=status,data={"http_status":error.status_code,"error":error.detail})
        except ValueError:
            return ToolResult(**base,status="invalid_request",data={"error":"Invalid catalog section or cursor"})
        references=record_references(data)
        status="partial" if data.get("complete") is False or data.get("status") in {"ambiguous","head_changed"} else "ok"
        base["evidence"]=[f"board:{self.board_id}:{self.revision}",*(f"catalog:{item['revision_id']}:{item['sha256']}" for item in references)]
        result=ToolResult(**base,status=status,data={"schema":"catalog_tool/1","project_id":data["project_id"],"result":data,"catalog_records":references})
        # Include the entire tool envelope and JSON escaping in byte accounting.
        if len(json.dumps(packet(result),separators=(",",":")).encode()) > self.max_bytes:
            result.status="partial"
            recovery={"schema":"catalog_tool_recovery/1",**{key:data[key] for key in ["project_id","read_started_at","status","record","current_head"] if key in data},"complete":False,"next_cursor":None,"omitted":["claim_payload_exceeds_tool_budget"],"guidance":"No omitted page was delivered. Restart with identity view and a smaller candidate limit, then get_component_spec_detail with an exact part/revision, narrow section and smaller max_characters. Reduce search predicates/page size."}
            result.data={"schema":"catalog_tool/1","project_id":data["project_id"],"result":recovery,"catalog_records":references}
        return result
