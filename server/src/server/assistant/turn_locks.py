"""Consistent actor/parent/session/message lock order for turn publication.

Metadata discovery grants no access. Every parent and scope is refreshed under
its lock before returning. Stable parent IDs use NO KEY UPDATE so unrelated
foreign-key key-share checks do not create a reverse lock dependency.
"""
from dataclasses import dataclass
import uuid

from sqlalchemy import select

from server.models import AssistantMessage, AssistantSession, PcbBoard, Project, User


@dataclass(frozen=True)
class LockedTurn:
    user_id: uuid.UUID
    project_id: uuid.UUID
    board: PcbBoard
    session: AssistantSession
    message: AssistantMessage


def lock_turn(db,message_id,*,owner_user_id=None,board_id=None,session_id=None):
    query=select(AssistantMessage.session_id,AssistantSession.board_id,AssistantSession.owner_user_id,PcbBoard.project_id).join(
        AssistantSession,AssistantSession.session_id==AssistantMessage.session_id).join(PcbBoard,PcbBoard.board_id==AssistantSession.board_id).join(
        Project,Project.project_id==PcbBoard.project_id).where(AssistantMessage.message_id==message_id,Project.owner_user_id==AssistantSession.owner_user_id)
    if owner_user_id is not None:query=query.where(AssistantSession.owner_user_id==owner_user_id)
    if board_id is not None:query=query.where(AssistantSession.board_id==board_id)
    if session_id is not None:query=query.where(AssistantSession.session_id==session_id)
    meta=db.execute(query).first()
    if meta is None:return None
    # SQLAlchemy key_share=True, read=False emits PostgreSQL FOR NO KEY UPDATE.
    if db.scalar(select(User.user_id).where(User.user_id==meta.owner_user_id).with_for_update(key_share=True)) is None:return None
    if db.scalar(select(Project.project_id).where(Project.project_id==meta.project_id,Project.owner_user_id==meta.owner_user_id).with_for_update(key_share=True)) is None:return None
    board=db.scalar(select(PcbBoard).where(PcbBoard.board_id==meta.board_id,PcbBoard.project_id==meta.project_id).with_for_update(
        key_share=True).execution_options(populate_existing=True))
    if board is None:return None
    session=db.scalar(select(AssistantSession).where(AssistantSession.session_id==meta.session_id,AssistantSession.board_id==meta.board_id,
        AssistantSession.owner_user_id==meta.owner_user_id).with_for_update().execution_options(populate_existing=True))
    if session is None:return None
    message=db.scalar(select(AssistantMessage).where(AssistantMessage.message_id==message_id,AssistantMessage.session_id==meta.session_id).with_for_update().execution_options(populate_existing=True))
    if message is None:return None
    return LockedTurn(meta.owner_user_id,meta.project_id,board,session,message)
