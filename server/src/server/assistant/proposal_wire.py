"""Lossless closed model-tool transport derived from canonical command types.

Every wire property is required. Optional canonical fields use an explicit
presence union; typed maps use entry arrays so providers need no open objects.
Decoding always revalidates the authoritative ProposalIntent and grants no
proposal, actor, approval or publication authority.
"""
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import types
from typing import Annotated, Literal, Union, get_args, get_origin
import uuid

from pydantic import BaseModel, BeforeValidator, Field, create_model
from pydantic_core import PydanticUndefined

from .dcp import DcpModel
from .proposal_operations import MAX_INTENT_BYTES, OPERATION_PAYLOADS, ProposalIntent

# Entry arrays and explicit presence markers increase transport size. The
# canonical intent still has its independent, authoritative 128 KiB bound.
MAX_WIRE_BYTES=4*MAX_INTENT_BYTES


def _presence_boolean(value):
    if type(value) is not bool:raise ValueError("Presence must be an explicit boolean")
    return value


class AbsentValue(DcpModel):
    present: Annotated[Literal[False],BeforeValidator(_presence_boolean)]


def _nonnullable(annotation):
    while get_origin(annotation) is Annotated:annotation=get_args(annotation)[0]
    if get_origin(annotation) in (Union,types.UnionType):
        choices=[item for item in get_args(annotation) if item is not type(None) and not (get_origin(item) is Annotated and get_args(item)[0] is type(None))]
        if len(choices)!=1:raise TypeError("Canonical wire decoding requires an unambiguous non-null value type")
        return _nonnullable(choices[0])
    return annotation


@lru_cache(maxsize=128)
def _map_type(key_type,value_type):
    name="CanonicalMapEntry"+hashlib.sha256(repr((key_type,value_type)).encode()).hexdigest()[:16]
    return create_model(name,__base__=DcpModel,key=(key_type,...),value=(_annotation(value_type),...))


def _annotation(annotation):
    origin=get_origin(annotation)
    if origin is Annotated:
        base,*metadata=get_args(annotation)
        return Annotated[_annotation(base),*metadata]
    if origin is dict:
        key,value=get_args(annotation)
        return list[_map_type(key,value)]
    if origin is list:return list[_annotation(get_args(annotation)[0])]
    if origin in (Union,types.UnionType):return Union[tuple(_annotation(item) for item in get_args(annotation))]
    if isinstance(annotation,type) and issubclass(annotation,BaseModel):return _model(annotation)
    return annotation


def _required_field(info,annotation=None):
    field=deepcopy(info)
    field.annotation=_annotation(info.annotation) if annotation is None else annotation
    field.default=PydanticUndefined;field.default_factory=None
    return field.annotation,field


@lru_cache(maxsize=128)
def _model(source):
    fields={name:_wire_field(source,name,info) for name,info in source.model_fields.items()}
    # Source model-level validators run after decoding. Applying their JSON
    # Schema conditions to presence wrappers would change their meaning.
    return create_model(source.__name__+"ModelWire",__base__=DcpModel,**fields)


def _wire_field(source,name,info,*,root=False):
    if info.is_required():return _required_field(info)
    present=create_model(source.__name__+"_"+name+"_Present",__base__=DcpModel,
        present=(Annotated[Literal[True],BeforeValidator(_presence_boolean)],...),value=_required_field(info))
    # Optional top-level intent extensions remain readable when older stored
    # calls omit them. Provider declarations still require every property via
    # strict_schema; newly encoded calls always carry explicit presence.
    default=AbsentValue(present=False) if root else PydanticUndefined
    return Union[AbsentValue,present],Field(default=default,description=info.description)


def _convert_value(annotation,value,*,encode):
    if value is None:return None
    annotation=_nonnullable(annotation);origin=get_origin(annotation)
    if origin is dict:
        _,value_type=get_args(annotation)
        if encode:return [{"key":key,"value":_convert_value(value_type,item,encode=True)} for key,item in value.items()]
        result={}
        for entry in value:
            # Wire key validation has already normalized UUIDs and whitespace.
            # Reject duplicates before a dictionary could silently discard one.
            if entry.key in result:raise ValueError("Canonical map contains duplicate normalized keys")
            result[entry.key]=_convert_value(value_type,entry.value,encode=False)
        return result
    if origin is list:return [_convert_value(get_args(annotation)[0],item,encode=encode) for item in value]
    if isinstance(annotation,type) and issubclass(annotation,BaseModel):return _convert_model(annotation,value,encode=encode)
    return value


def _convert_model(source,value,*,encode):
    result={}
    for name,info in source.model_fields.items():
        if encode:
            if info.is_required():result[name]=_convert_value(info.annotation,value[name],encode=True)
            elif name in value:result[name]={"present":True,"value":_convert_value(info.annotation,value[name],encode=True)}
            else:result[name]={"present":False}
        else:
            item=getattr(value,name)
            if info.is_required():result[name]=_convert_value(info.annotation,item,encode=False)
            elif item.present:result[name]=_convert_value(info.annotation,item.value,encode=False)
    return result


def _detached(value):
    return value.model_dump(mode="python",exclude_unset=True,warnings=False) if isinstance(value,BaseModel) else value


def _json_uuid(value):
    if isinstance(value,uuid.UUID):return str(value)
    raise TypeError("Model proposal transport requires typed JSON values")


@dataclass(frozen=True)
class ProposalWireContract:
    operations: tuple[str,...]
    model: type[BaseModel]

    def decode(self,value) -> ProposalIntent:
        raw=_detached(value)
        # Serialize only for a size check; validate the original Python values
        # so an invalid bool cannot turn into an integer during normalization.
        try:size=len(json.dumps(raw,ensure_ascii=False,allow_nan=False,default=_json_uuid,separators=(",",":")).encode())
        except (TypeError,ValueError,UnicodeError) as error:raise ValueError("Model proposal transport requires finite typed JSON values") from error
        if size>MAX_WIRE_BYTES:
            raise ValueError("Model proposal transport exceeds its byte budget")
        wire=self.model.model_validate(raw)
        decoded={}
        for name,info in ProposalIntent.model_fields.items():
            if not info.is_required():
                item=getattr(wire,name)
                if item.present:decoded[name]=_convert_value(info.annotation,item.value,encode=False)
            elif name=="operations":
                decoded[name]=[{"type":item.type,"payload":_convert_model(OPERATION_PAYLOADS[item.type],item.payload,encode=False)} for item in wire.operations]
            else:decoded[name]=_convert_value(info.annotation,getattr(wire,name),encode=False)
        return ProposalIntent.model_validate(decoded)

    def encode(self,value) -> dict:
        intent=ProposalIntent.model_validate(_detached(value))
        raw=intent.model_dump(mode="python",exclude_unset=True)
        wire={}
        for name,info in ProposalIntent.model_fields.items():
            if not info.is_required():
                wire[name]={"present":True,"value":_convert_value(info.annotation,raw[name],encode=True)} if name in raw else {"present":False}
            elif name=="operations":
                if any(item["type"] not in self.operations for item in raw[name]):raise ValueError("Operation is outside the selected contract")
                wire[name]=[{"type":item["type"],"payload":_convert_model(OPERATION_PAYLOADS[item["type"]],item["payload"],encode=True)} for item in raw[name]]
            else:wire[name]=_convert_value(info.annotation,raw[name],encode=True)
        result=self.model.model_validate(wire).model_dump(mode="json")
        self.decode(result)
        return result


@lru_cache(maxsize=64)
def _contract(names):
    operations=[]
    for name in names:
        operations.append(create_model("".join(word.title() for word in name.split("_"))+"ModelWireOperation",__base__=DcpModel,
            type=(Literal[name],...),payload=(_model(OPERATION_PAYLOADS[name]),...)))
    item=operations[0] if len(operations)==1 else Annotated[Union[tuple(operations)],Field(discriminator="type")]
    fields={name:_required_field(info,list[item]) if name=="operations" else _wire_field(ProposalIntent,name,info,root=True) for name,info in ProposalIntent.model_fields.items()}
    suffix=hashlib.sha256("\n".join(names).encode()).hexdigest()[:16]
    return ProposalWireContract(names,create_model("ProposalModelWire"+suffix,__base__=DcpModel,**fields))


def proposal_wire_contract(operations) -> ProposalWireContract:
    if not isinstance(operations,(list,tuple)) or not operations or any(type(name) is not str or name not in OPERATION_PAYLOADS for name in operations):
        raise ValueError("Select registered canonical operation names")
    if len(set(operations))!=len(operations):raise ValueError("Select each canonical operation once")
    selected=set(operations)
    return _contract(tuple(name for name in OPERATION_PAYLOADS if name in selected))
