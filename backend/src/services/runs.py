import json

from fastapi import HTTPException
from sqlalchemy import select

from src.constants.workflow import Decision, Role, RunStatus
from src.domain.spec import PARAMETERS
from src.models.review import Review
from src.models.run import Run
from src.services.audit import record, utc_stamp
from src.services.catalog import get_dataset
from src.services.queue import notify_worker


def run_info(run, review):
    fields = ('id', 'label', 'dataset_id', 'created_at', 'status', 'settings')
    info = {**{key: getattr(run, key) for key in fields},
            'decision': review.decision if review else None}
    info['parent_run_id'] = run.parent_run_id
    info['correction_signature'] = run.correction_signature
    info['suspended_features'] = run.suspended_features or []
    info['stale'] = run.stale
    info['review_source'] = review.source if review else None
    return info


def list_runs(session, actor):
    statement = select(Run, Review).outerjoin(Review, Run.id == Review.run_id).order_by(Run.id.desc()).limit(100)
    if actor.role == Role.VIEWER:
        statement = statement.where(Review.decision == Decision.APPROVED)
    return [run_info(run, review) for run, review in session.execute(statement) if not run.stale]


def get_run(session, run_id, actor):
    run = session.get(Run, run_id)
    review = session.get(Review, run_id)
    if run is None:
        raise LookupError('找不到可查看的运行')
    if actor.role == Role.VIEWER and (not review or review.decision != Decision.APPROVED):
        raise LookupError('找不到可查看的运行')
    if run.stale and actor.role == Role.VIEWER:
        raise LookupError('该运行已被更正后的结果取代')
    return run, review


def create_run(session, payload, actor):
    get_dataset(session, payload.dataset_id)
    if payload.settings.keys() - PARAMETERS.keys():
        raise ValueError('存在本项目未定义的运行参数')
    json.dumps(payload.settings, allow_nan=False)
    run = Run(label=payload.label, dataset_id=payload.dataset_id, created_by=actor.id,
              created_at=utc_stamp(), status=RunStatus.QUEUED, settings=payload.settings)
    session.add(run)
    session.flush()
    record(session, 'run.queued', run.id, actor.id)
    session.commit()
    notify_worker()
    return run_info(run, None)


def export_table(session, run_id, key, actor):
    run, review = get_run(session, run_id, actor)
    if review is None or review.decision != Decision.APPROVED:
        raise HTTPException(409, '复核通过后可下载正式 CSV')
    if run.stale:
        raise HTTPException(409, '该运行已被更正后的结果取代，请下载最新批准版本')
    suspended = set(run.suspended_features or [])
    if key == 'items':
        rows = [row for row in run.result['items'] if row['feature'] not in suspended]
        columns = list(dict.fromkeys(column for row in run.result['items'] for column in row))
        return {'key': key, 'columns': columns, 'rows': rows,
                'suspended_features': sorted(suspended)}
    if key == 'metrics':
        rows = [{'metric': metric, 'value': value if type(value) in (int, float) else json.dumps(value, ensure_ascii=False)}
                for metric, value in run.result['metrics'].items()]
        if suspended:
            rows.append({'metric': 'suspended_features',
                         'value': json.dumps(sorted(suspended), ensure_ascii=False)})
        return {'key': key, 'columns': ['metric', 'value'], 'rows': rows,
                'suspended_features': sorted(suspended)}
    raise LookupError('找不到结果表')
