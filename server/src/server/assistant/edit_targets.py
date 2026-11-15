"""Lossless canonical target discovery and field pages; no mutation authority."""
from typing import Annotated, Literal, get_args
import uuid

from pydantic import Field, StrictBool, model_validator

from server.domain.board_changes import canonical_json, content_hash
from server.domain.inverse_transactions import BoardField, Collection
from server.domain.serialization import to_payload
from .dcp import DcpModel

EditCollection=Literal["board",*get_args(Collection)]
FieldName=Annotated[str,Field(strict=True,min_length=1,max_length=80)]
Digest=Annotated[str,Field(strict=True,pattern=r"^[a-f0-9]{64}$")]
BOARD_FIELDS=("id","schema_version","revision",*get_args(BoardField))


class ListEditTargetsArgs(DcpModel):
    collection: EditCollection
    query: Annotated[str,Field(strict=True,max_length=200)] = ""
    limit: Annotated[int,Field(strict=True,ge=1,le=50)] = 20
    cursor: Annotated[str,Field(strict=True,max_length=2048)] | None = None


class GetEditTargetArgs(DcpModel):
    collection: EditCollection
    target: uuid.UUID
    fields: Annotated[list[FieldName],Field(max_length=16,json_schema_extra={"uniqueItems":True})] = Field(default_factory=list)
    max_characters: Annotated[int,Field(strict=True,ge=128,le=4096)] = 1024
    cursor: Annotated[str,Field(strict=True,max_length=2048)] | None = None

    @model_validator(mode="after")
    def distinct_fields(self):
        if len(set(self.fields))!=len(self.fields):raise ValueError("Canonical fields must be distinct")
        if not self.fields and self.cursor:raise ValueError("Field discovery does not accept a cursor")
        return self


class EditTargetIdentity(DcpModel):
    id: uuid.UUID
    label_field: Literal["reference","name","generic_type"] | None
    label_fragment: Annotated[str,Field(max_length=160)] | None
    label_complete: StrictBool


class EditTargetsPage(DcpModel):
    schema_: Literal["edit_targets/1"] = Field(alias="schema",default="edit_targets/1")
    board_id: uuid.UUID
    revision: Annotated[int,Field(strict=True,ge=1)]
    collection: EditCollection
    total: Annotated[int,Field(strict=True,ge=0)]
    offset: Annotated[int,Field(strict=True,ge=0)]
    targets: Annotated[list[EditTargetIdentity],Field(max_length=50)]
    complete: StrictBool
    next_cursor: Annotated[str,Field(max_length=2048)] | None


class EditTargetPage(DcpModel):
    schema_: Literal["edit_target/1"] = Field(alias="schema",default="edit_target/1")
    board_id: uuid.UUID
    revision: Annotated[int,Field(strict=True,ge=1)]
    collection: EditCollection
    target_id: uuid.UUID
    available_fields: Annotated[list[FieldName],Field(max_length=64)]
    entity_sha256: Digest
    entity_hash_scope: Literal["canonical_entity","board_fields"]
    fields: Annotated[list[FieldName],Field(max_length=16)]
    encoding: Literal["canonical_fields_json/1"] | None
    section_sha256: Digest | None
    section_characters: Annotated[int,Field(strict=True,ge=0)]
    offset: Annotated[int,Field(strict=True,ge=0)]
    content_fragment: Annotated[str,Field(max_length=4096)] | None
    fragment_is_full_section: StrictBool
    complete: StrictBool
    next_cursor: Annotated[str,Field(max_length=2048)] | None
    units: Literal["canonical_nm_and_named_units"] = "canonical_nm_and_named_units"
    authority: Literal["read_only"] = "read_only"


def _items(projection,collection):
    if collection not in get_args(EditCollection):raise ValueError("Unknown canonical collection")
    if collection=="board":return [projection._board]
    return getattr(projection._board,collection)


def _index(projection,collection):
    cache=getattr(projection,"_edit_target_indexes",None)
    if cache is None:cache={};projection._edit_target_indexes=cache
    if collection not in cache:
        items=_items(projection,collection)
        indexed={str(item.id):item for item in items}
        if len(indexed)!=len(items):raise ValueError("Canonical collection has duplicate identities")
        cache[collection]=indexed
    return cache[collection]


def _label(item):
    for field in ("reference","name","generic_type"):
        value=getattr(item,field,None)
        if isinstance(value,str):return field,value
    return None,None


def _binding(projection,owner,tool,query):
    if owner is None:raise ValueError("Exact canonical reads require an authenticated owner scope")
    return {"tool":tool,"board":projection.board_id,"revision":projection.rev,"owner":str(uuid.UUID(str(owner))),"query":query}


def list_targets(projection,args,cursors,owner,fits):
    args=ListEditTargetsArgs.model_validate(args.model_dump(mode="python"))
    binding=_binding(projection,owner,"list_edit_targets",args.model_dump(mode="json",exclude={"cursor"}))
    offset=cursors.offset(args.cursor,binding)
    terms=args.query.casefold().split()
    matches=[]
    for identity,item in _index(projection,args.collection).items():
        field,label=_label(item)
        if all(term in f"{identity} {label or ''}".casefold() for term in terms):matches.append((identity,field,label))
    if offset>len(matches):raise ValueError("Cursor is outside this target inventory")
    targets=[]
    def page(end):
        return EditTargetsPage(board_id=projection.board_id,revision=projection.rev,collection=args.collection,total=len(matches),offset=offset,
            targets=targets,complete=end==len(matches),next_cursor=cursors.next(end,binding) if end<len(matches) else None).model_dump(mode="json",by_alias=True)
    end=offset
    for identity,field,label in matches[offset:offset+args.limit]:
        targets.append(EditTargetIdentity(id=identity,label_field=field,label_fragment=label[:160] if label is not None else None,label_complete=label is None or len(label)<=160))
        if not fits(page(end+1)):
            targets.pop();break
        end+=1
    result=page(end)
    if (not targets and end<len(matches)) or not fits(result):raise ValueError("Tool byte budget cannot fit a target identity page")
    return result,result["complete"]


def target_fields(projection,args,cursors,owner,fits):
    args=GetEditTargetArgs.model_validate(args.model_dump(mode="python"))
    item=_index(projection,args.collection).get(str(args.target))
    if item is None:raise ValueError("Canonical target not found in this board revision")
    source={name:to_payload(getattr(item,name)) for name in BOARD_FIELDS} if args.collection=="board" else to_payload(item)
    if len(source)>64:raise ValueError("Canonical target has unsupported field metadata")
    if any(field not in source for field in args.fields):raise ValueError("Select only available canonical fields; no wildcards or nested paths")
    digest=content_hash(source)
    metadata=dict(board_id=projection.board_id,revision=projection.rev,collection=args.collection,target_id=args.target,
        available_fields=sorted(source),entity_sha256=digest,entity_hash_scope="board_fields" if args.collection=="board" else "canonical_entity",fields=args.fields)
    binding=_binding(projection,owner,"get_edit_target",{**args.model_dump(mode="json",exclude={"cursor"}),"entity_sha256":digest})
    if not args.fields:
        result=EditTargetPage(**metadata,encoding=None,section_sha256=None,section_characters=0,offset=0,content_fragment=None,fragment_is_full_section=False,complete=True,next_cursor=None).model_dump(mode="json",by_alias=True)
        if not fits(result):raise ValueError("Tool byte budget cannot fit canonical field discovery")
        return result,True
    encoded=canonical_json({field:source[field] for field in args.fields})
    offset=cursors.offset(args.cursor,binding)
    if offset>=len(encoded):raise ValueError("Cursor is outside this canonical field section")
    section_hash=content_hash({field:source[field] for field in args.fields})
    def page(end):
        return EditTargetPage(**metadata,encoding="canonical_fields_json/1",section_sha256=section_hash,section_characters=len(encoded),offset=offset,
            content_fragment=encoded[offset:end],fragment_is_full_section=offset==0 and end==len(encoded),complete=end==len(encoded),
            next_cursor=cursors.next(end,binding) if end<len(encoded) else None).model_dump(mode="json",by_alias=True)
    maximum=min(len(encoded),offset+args.max_characters)
    if fits(page(maximum)):return page(maximum),maximum==len(encoded)
    low,high=offset+1,maximum-1
    end=None
    while low<=high:
        middle=(low+high)//2
        if fits(page(middle)):end=middle;low=middle+1
        else:high=middle-1
    if end is None:raise ValueError("Tool byte budget cannot fit a canonical field fragment")
    result=page(end)
    return result,result["complete"]
