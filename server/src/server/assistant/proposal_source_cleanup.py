"""Bounded indexed sweep of unavailable, unpublished model draft bodies."""
from sqlalchemy import func, select, tuple_

from server.models import AssistantEditProposal, AssistantEditSourceSweep, AssistantEditTransaction, PcbBoard, Project, User
from .proposal_sources import source_states


def expire_model_sources(db,limit=200):
    if type(limit) is not int or not 1<=limit<=10000:raise ValueError("Invalid model source cleanup batch")
    p=AssistantEditProposal
    cursor=db.scalar(select(AssistantEditSourceSweep).where(AssistantEditSourceSweep.name=="model_drafts").with_for_update(skip_locked=True))
    if cursor is None:
        exists=db.scalar(select(AssistantEditSourceSweep.name).where(AssistantEditSourceSweep.name=="model_drafts"))
        db.rollback()
        if exists is None:raise RuntimeError("Model draft source cleanup cursor is missing")
        return {"scanned":0,"erased":0,"skipped":1}
    query=select(p.proposal_id,p.created_at,p.owner_user_id,p.project_id,p.board_id).where(p.source_message_id.is_not(None),p.erased_at.is_(None))
    if cursor.after_created_at is not None:
        query=query.where(tuple_(p.created_at,p.proposal_id)>tuple_(cursor.after_created_at,cursor.after_proposal_id))
    rows=list(db.execute(query.order_by(p.created_at,p.proposal_id).limit(limit)))
    cursor.after_created_at,cursor.after_proposal_id=(rows[-1].created_at,rows[-1].proposal_id) if rows else (None,None)
    # Advance the scan independently of individual busy parents. A skipped or
    # interrupted item is revisited on wrap; effective access is already denied.
    db.commit()
    ids=[row.proposal_id for row in rows]
    states=source_states(db,ids,db.scalar(select(func.clock_timestamp())))
    committed=set(db.scalars(select(AssistantEditTransaction.proposal_id).where(AssistantEditTransaction.proposal_id.in_(ids)))) if ids else set()
    db.rollback()
    counts={"scanned":len(rows),"erased":0,"skipped":0}
    from .proposal_authorization import revoke_proposal_approvals
    for item in rows:
        if item.proposal_id in committed or states.get(item.proposal_id)!="source_unavailable":continue
        try:
            if db.scalar(select(User.user_id).where(User.user_id==item.owner_user_id).with_for_update(key_share=True,skip_locked=True)) is None:
                counts["skipped"]+=1;continue
            if db.scalar(select(Project.project_id).where(Project.project_id==item.project_id,Project.owner_user_id==item.owner_user_id).with_for_update(key_share=True,skip_locked=True)) is None:
                counts["skipped"]+=1;continue
            if db.scalar(select(PcbBoard.board_id).where(PcbBoard.board_id==item.board_id,PcbBoard.project_id==item.project_id).with_for_update(key_share=True,skip_locked=True)) is None:
                counts["skipped"]+=1;continue
            row=db.scalar(select(p).where(p.proposal_id==item.proposal_id,p.erased_at.is_(None)).with_for_update(key_share=True,skip_locked=True).execution_options(populate_existing=True))
            if row is None:counts["skipped"]+=1;continue
            now=db.scalar(select(func.clock_timestamp()))
            if source_states(db,[row.proposal_id],now).get(row.proposal_id)!="source_unavailable" or db.scalar(select(AssistantEditTransaction.transaction_id).where(AssistantEditTransaction.proposal_id==row.proposal_id)) is not None:continue
            revoke_proposal_approvals(db,row,now,reason="revoked")
            row.payload_json,row.erased_at,row.erasure_reason=None,now,"source_unavailable"
            db.commit();counts["erased"]+=1
        finally:db.rollback()
    return counts
