import json
import logging

from sqlalchemy import select

from src.config.database import Session
from src.constants.workflow import RunStatus
from src.domain.corrections import compare_results
from src.domain.evaluation import analyze
from src.domain.records import parse_rows
from src.models.dataset import Dataset
from src.models.run import Run
from src.services import corrections
from src.services.audit import record, utc_stamp
from src.services.queue import notify_worker


def recover_jobs():
    with Session.begin() as session:
        interrupted = session.scalars(
            select(Run).where(Run.status == RunStatus.RUNNING, Run.stale.is_(False))).all()
        for run in interrupted:
            run.status = RunStatus.QUEUED
        # 已被新更正取代的复算不会再被 claim 领取，需立即补排最新版本。
        stale_running = session.scalars(
            select(Run).where(Run.status == RunStatus.RUNNING, Run.stale.is_(True),
                              Run.parent_run_id.is_not(None))).all()
        for stale_run in stale_running:
            stale_run.status = RunStatus.FAILED
            stale_run.error = '复算期间有新更正入账，该晚到结果已作废。'
            record(session, 'run.recompute_superseded', stale_run.id)
            _queue_next_recompute(session, stale_run)
    if stale_running:
        notify_worker()


def claim():
    with Session.begin() as session:
        run = session.scalar(select(Run).where(Run.status == RunStatus.QUEUED, Run.stale.is_(False))
                             .order_by(Run.id).limit(1).with_for_update(skip_locked=True))
        if run is None:
            return None
        run.status = RunStatus.RUNNING
        dataset = session.get(Dataset, run.dataset_id)
        record(session, 'run.started', run.id)
        if run.parent_run_id is None:
            rows = dataset.rows
        else:
            rows = corrections.corrected_rows(session, dataset, run.correction_signature)
        return run.id, rows, run.settings


def execute(job):
    run_id, rows, settings = job
    result = None
    error_message = None
    try:
        result = analyze(parse_rows(rows), settings)
        if not result['items']:
            raise ValueError('输入台账未生成可复核条目')
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except ValueError as error:
        result = None
        error_message = str(error)
    except Exception:
        logging.getLogger(__name__).exception('计算运行 %s 失败', run_id)
        result = None
        error_message = '计算遇到内部错误，请检查台账后重试。'
    needs_wakeup = False
    with Session.begin() as session:
        run = session.get(Run, run_id)
        run.status = RunStatus.FAILED if error_message is not None else RunStatus.COMPLETED
        run.result = result
        run.error = error_message
        record(session, 'run.' + run.status, run.id)
        if error_message is None and run.parent_run_id is not None:
            needs_wakeup = _settle_recompute(session, run)
    if needs_wakeup:
        notify_worker()


def _settle_recompute(session, run) -> bool:
    """复算落账时核对更正版本：旧结果晚到不得恢复签发。"""
    current_signature = corrections.latest_signature(session, run.dataset_id)
    if current_signature != run.correction_signature:
        run.stale = True
        record(session, 'run.recompute_superseded', run.id)
        return _queue_next_recompute(session, run)

    parent = session.get(Run, run.parent_run_id)
    comparison = compare_results(parent.result, run.result)
    # JSON 列不会跟踪原地修改，整体替换后才会落库。
    run.result = {**run.result,
                  'details': {**run.result['details'], 'correction_comparison': comparison}}
    if comparison['unchanged']:
        corrections.auto_restore(
            session, run,
            '更正后台账重算：店内方向、逐店留一稳定性与业务判定均未变化，自动恢复原批准。')
        parent.stale = True
        record(session, 'run.replaced_by_recompute', parent.id)
    else:
        corrections.require_manual_review(session, run)
    return False


def _queue_next_recompute(session, stale_run) -> bool:
    """复算与更正并发时，按最新更正版本再排一个复算。"""
    parent = session.get(Run, stale_run.parent_run_id)
    signature = corrections.latest_signature(session, stale_run.dataset_id)
    pending = session.scalar(
        select(Run).where(Run.parent_run_id == parent.id,
                          Run.status.in_([RunStatus.QUEUED, RunStatus.RUNNING]),
                          Run.id != stale_run.id)
        .order_by(Run.id.desc()).limit(1))
    if pending is not None:
        pending.correction_signature = signature
        return False
    fresh = Run(
        label='更正后重新复算', dataset_id=stale_run.dataset_id, created_by=stale_run.created_by,
        created_at=utc_stamp(), status=RunStatus.QUEUED, settings=dict(stale_run.settings),
        parent_run_id=parent.id, correction_signature=signature,
        suspended_features=list(parent.suspended_features or []), stale=False,
    )
    session.add(fresh)
    session.flush()
    record(session, 'run.recompute_queued', fresh.id)
    return True
