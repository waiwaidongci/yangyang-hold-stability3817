from sqlalchemy import select

from src.constants.workflow import Decision, ReviewSource, RunStatus
from src.domain.corrections import (
    affected_features,
    apply_corrections,
    correction_signature,
    find_row_index,
    validate_field,
    validate_value,
)
from src.models.correction import Correction
from src.models.review import Review
from src.models.run import Run
from src.services.audit import record, utc_stamp
from src.services.catalog import get_dataset
from src.services.queue import notify_worker


def list_corrections(session, dataset_id):
    get_dataset(session, dataset_id)
    statement = select(Correction).where(Correction.dataset_id == dataset_id).order_by(Correction.id)
    return [_info(entry) for entry in session.scalars(statement)]


def submit_correction(session, payload, actor):
    dataset = get_dataset(session, payload.dataset_id)
    validate_field(payload.field)
    find_row_index(dataset.rows, payload.record_id)
    validate_value(payload.field, payload.new_value)

    history = list(session.scalars(
        select(Correction).where(Correction.dataset_id == dataset.id).order_by(Correction.id)))
    # 同一单元格可被多次更正：入账前先重放到当前版本，再核对差异。
    current_rows = apply_corrections(dataset.rows, [_entry_material(entry) for entry in history])
    index = find_row_index(current_rows, payload.record_id)
    old_value = float(current_rows[index][payload.field])
    if old_value == float(payload.new_value):
        raise ValueError('更正值与当前入账值相同，无需更正。')

    signature = correction_signature([
        *[_entry_material(entry) for entry in history],
        {'record_id': payload.record_id, 'field': payload.field, 'new_value': payload.new_value},
    ])
    suspended = tuple(affected_features(payload.field))
    entry = Correction(
        dataset_id=dataset.id, record_id=payload.record_id, field=payload.field,
        old_value=old_value, new_value=payload.new_value, reason=payload.reason,
        signature=signature, created_by=actor.id, created_at=utc_stamp(),
        affected_features=list(suspended),
    )
    session.add(entry)
    session.flush()

    issued = session.scalars(
        select(Run).join(Review, Run.id == Review.run_id)
        .where(Run.dataset_id == dataset.id, Run.status == RunStatus.COMPLETED,
               Review.decision == Decision.APPROVED, Run.stale.is_(False))
        .order_by(Run.id)
    ).all()
    recomputed = []
    for run in issued:
        current = set(run.suspended_features or [])
        current.update(suspended)
        run.suspended_features = sorted(current)
        # 每个已签发运行只保留一个待处理更正复算；已在计算中的复算不能改目标版本，
        # 否则它带着旧读数算出的晚到结果会误判为最新，只能让它落为 stale 再补排。
        pending = session.scalar(
            select(Run).where(Run.parent_run_id == run.id, Run.status == RunStatus.QUEUED)
            .order_by(Run.id.desc()).limit(1))
        if pending is not None:
            pending.correction_signature = signature
            pending.label = f'更正复算 #{entry.id}'
            target = pending
        else:
            for outdated in session.scalars(
                select(Run).where(Run.parent_run_id == run.id, Run.stale.is_(False))
            ):
                outdated.stale = True
            target = Run(
                label=f'更正复算 #{entry.id}', dataset_id=dataset.id, created_by=actor.id,
                created_at=utc_stamp(), status=RunStatus.QUEUED, settings=dict(run.settings),
                parent_run_id=run.id, correction_signature=signature,
                suspended_features=list(current), stale=False,
            )
            session.add(target)
            session.flush()
            record(session, 'run.recompute_queued', target.id, actor.id)
        recomputed.append({'run_id': run.id, 'recompute_run_id': target.id})

    record(session, 'correction.recorded', entry.id, actor.id)
    session.commit()
    if recomputed:
        notify_worker()
    return {**_info(entry), 'suspended_features': list(suspended), 'recomputed_runs': recomputed}


def corrected_rows(session, dataset, signature):
    """按截止到某个更正签名的入账条目重放出台账，原始 rows 始终不改。"""
    history = session.scalars(
        select(Correction).where(Correction.dataset_id == dataset.id).order_by(Correction.id)).all()
    entries = []
    for entry in history:
        entries.append(_entry_material(entry))
        if entry.signature == signature:
            break
    else:
        raise LookupError('找不到该运行对应的更正版本')
    if not entries:
        return list(dataset.rows)
    return apply_corrections(dataset.rows, entries)


def latest_signature(session, dataset_id):
    entry = session.scalar(
        select(Correction).where(Correction.dataset_id == dataset_id)
        .order_by(Correction.id.desc()).limit(1))
    return entry.signature if entry else None


def auto_restore(session, run, note):
    """方向、稳定性和判定都未变时恢复原批准；复核记录仍独立留痕。"""
    review = Review(run_id=run.id, reviewer_id=None, decision=Decision.APPROVED,
                    note=note, created_at=utc_stamp(), source=ReviewSource.AUTO_RESTORED)
    session.add(review)
    record(session, 'review.auto_restored', run.id)
    return review


def require_manual_review(session, run):
    record(session, 'run.recompute_review_required', run.id)


def _entry_material(entry):
    return {'record_id': entry.record_id, 'field': entry.field, 'new_value': entry.new_value}


def _info(entry: Correction):
    return {
        'id': entry.id, 'dataset_id': entry.dataset_id, 'record_id': entry.record_id,
        'field': entry.field, 'old_value': entry.old_value, 'new_value': entry.new_value,
        'reason': entry.reason, 'signature': entry.signature,
        'affected_features': entry.affected_features, 'created_by': entry.created_by,
        'created_at': entry.created_at,
    }
