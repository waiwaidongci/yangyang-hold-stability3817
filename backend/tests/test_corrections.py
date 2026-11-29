import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

_TMP = tempfile.mkdtemp(prefix='correction-tests-')
os.environ.setdefault('DATABASE_URL', f'sqlite:///{_TMP}/test.db')
os.environ.setdefault('SEED_DEMO', 'false')
os.environ.setdefault('ARTIFACT_DIR', f'{_TMP}/artifacts')

from src.config.database import Base, Session, engine  # noqa: E402
from src.constants.workflow import Role  # noqa: E402
from src.domain.corrections import TARGET  # noqa: E402
from src.domain.fixtures import demo_rows  # noqa: E402
from src.domain.spec import FEATURES  # noqa: E402
from src.main import app  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.services import execution, queue, runs as runs_service  # noqa: E402
from src.utils.csv_files import write_rows  # noqa: E402
from src.utils.security import hash_password  # noqa: E402
from migrations.bootstrap import bootstrap  # noqa: E402

PASSWORD = 'Demo-2611!'


@pytest.fixture(autouse=True)
def _silence_queue(monkeypatch):
    monkeypatch.setattr(queue, 'notify_worker', lambda: None)
    monkeypatch.setattr(runs_service, 'notify_worker', lambda: None)
    monkeypatch.setattr('src.services.execution.notify_worker', lambda: None)


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    bootstrap()
    with Session.begin() as session:
        for role in Role:
            session.add(Account(email=f'{role.value}@demo.local', role=role.value,
                                password_hash=hash_password(PASSWORD)))
    with TestClient(app) as test_client:
        yield test_client


def _login(client, role):
    response = client.post('/api/auth/login', json={'email': f'{role}@demo.local', 'password': PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()['access_token']


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _import_demo(client, token, name):
    csv_text = write_rows(['id', 'store_id', 'split', *FEATURES, TARGET], demo_rows(), protect_formulas=False)
    response = client.post('/api/datasets', headers=_auth(token),
                           json={'name': name, 'csv': csv_text})
    assert response.status_code == 201, response.text
    return response.json()['id']


def _start_run(client, token, dataset_id, label='更正流程试算'):
    response = client.post('/api/runs', headers=_auth(token),
                           json={'dataset_id': dataset_id, 'label': label, 'settings': {}})
    assert response.status_code == 202, response.text
    return response.json()['id']


def _drain_queue():
    """模拟顺序 worker：处理到队列为空，包括 stale 后补排的新复算。"""
    processed = []
    while True:
        job = execution.claim()
        if job is None:
            return processed
        execution.execute(job)
        processed.append(job[0])


def _approve(client, admin_token, run_id, note='已核对输入、计算和业务建议'):
    response = client.post(f'/api/runs/{run_id}/review', headers=_auth(admin_token),
                           json={'decision': 'approved', 'note': note})
    assert response.status_code == 201, response.text
    return response.json()


def _run_detail(client, token, run_id):
    response = client.get(f'/api/runs/{run_id}', headers=_auth(token))
    assert response.status_code == 200, response.text
    return response.json()


def _correction(client, token, dataset_id, record_id, field, new_value, reason='晚到检定记录更正'):
    response = client.post(f'/api/datasets/{dataset_id}/corrections', headers=_auth(token),
                           json={'dataset_id': dataset_id, 'record_id': record_id, 'field': field,
                                 'new_value': new_value, 'reason': reason})
    assert response.status_code == 201, response.text
    return response.json()


def test_full_lifecycle_small_reading_correction_auto_restores_and_filters_export(client):
    analyst = _login(client, 'analyst')
    admin = _login(client, 'admin')
    viewer = _login(client, 'viewer')
    dataset_id = _import_demo(client, analyst, '读数更正台账')
    run_id = _start_run(client, analyst, dataset_id)
    _drain_queue()
    _approve(client, admin, run_id)

    record_id = demo_rows()[0]['id']
    field = 'texture_delta_ra_um'
    receipt = _correction(client, analyst, dataset_id, record_id, field,
                          float(demo_rows()[0][field]) + 0.05)
    assert receipt['affected_features'] == [field]
    assert len(receipt['recomputed_runs']) == 1
    recompute_id = receipt['recomputed_runs'][0]['recompute_run_id']

    parent = _run_detail(client, admin, run_id)
    assert parent['suspended_features'] == [field]
    assert parent['decision'] == 'approved'

    # 暂停期间正式导出仍发其余测项。
    export = client.get(f'/api/runs/{run_id}/export/items', headers=_auth(viewer))
    assert export.status_code == 200
    assert field not in export.text
    assert 'edge_radius_delta_mm' in export.text

    _drain_queue()
    recompute = _run_detail(client, admin, recompute_id)
    assert recompute['status'] == 'completed'
    assert recompute['decision'] == 'approved'
    assert recompute['review_source'] == 'auto_restored'
    assert recompute['result']['details']['correction_comparison']['unchanged'] is True

    # 原签发依据仍可由分析员/负责人查看，viewer 看不到被取代的旧运行。
    assert _run_detail(client, admin, run_id)['stale'] is True
    hidden = client.get(f'/api/runs/{run_id}', headers=_auth(viewer))
    assert hidden.status_code == 404
    current = _run_detail(client, viewer, recompute_id)
    assert current['decision'] == 'approved'

    events = client.get('/api/audit', headers=_auth(admin)).json()
    actions = {event['action'] for event in events}
    assert {'correction.recorded', 'run.recompute_queued', 'run.replaced_by_recompute'} <= actions
    assert 'review.auto_restored' in actions

    listed = client.get('/api/runs', headers=_auth(admin)).json()
    assert all(item['id'] != run_id for item in listed)
    assert any(item['id'] == recompute_id for item in listed)


def test_blind_score_correction_suspends_every_feature_using_that_score(client):
    analyst = _login(client, 'analyst')
    admin = _login(client, 'admin')
    dataset_id = _import_demo(client, analyst, '盲评分更正台账')
    run_id = _start_run(client, analyst, dataset_id)
    _drain_queue()
    _approve(client, admin, run_id)

    record_id = demo_rows()[0]['id']
    receipt = _correction(client, analyst, dataset_id, record_id, TARGET,
                          float(demo_rows()[0][TARGET]) + 0.01)
    assert set(receipt['affected_features']) == set(FEATURES)
    _drain_queue()
    parent = _run_detail(client, admin, run_id)
    assert set(parent['suspended_features']) == set(FEATURES)
    recompute_id = receipt['recomputed_runs'][0]['recompute_run_id']
    recompute = _run_detail(client, admin, recompute_id)
    assert recompute['review_source'] == 'auto_restored'

    # 所有测项暂停时，items 正式导出只剩表头，暂停清单写入 metrics。
    items_export = client.get(f'/api/runs/{recompute_id}/export/items', headers=_auth(admin))
    assert items_export.status_code == 200
    lines = [line for line in items_export.text.splitlines() if line.strip()]
    assert len(lines) == 1
    metrics_export = client.get(f'/api/runs/{recompute_id}/export/metrics', headers=_auth(admin))
    assert 'suspended_features' in metrics_export.text


def test_changed_direction_requires_manual_review_and_blocks_restore(client):
    analyst = _login(client, 'analyst')
    admin = _login(client, 'admin')
    dataset_id = _import_demo(client, analyst, '方向变化台账')
    run_id = _start_run(client, analyst, dataset_id)
    _drain_queue()
    _approve(client, admin, run_id)

    qj_rows = [row for row in demo_rows() if row['store_id'] == 'SJ-QJ']
    field = 'texture_delta_ra_um'
    receipt = None
    for row in qj_rows:
        receipt = _correction(client, analyst, dataset_id, row['id'], field,
                              -float(row[field]), '门店仪器方向接反')
    recompute_id = receipt['recomputed_runs'][0]['recompute_run_id']
    _drain_queue()

    recompute = _run_detail(client, admin, recompute_id)
    assert recompute['status'] == 'completed'
    assert recompute['decision'] is None
    comparison = recompute['result']['details']['correction_comparison']
    assert comparison['unchanged'] is False
    assert comparison['direction_or_decision_changed'] is True

    # 需人工重新复核；复核前不能正式导出。
    blocked = client.get(f'/api/runs/{recompute_id}/export/items', headers=_auth(admin))
    assert blocked.status_code == 409
    approved = _approve(client, admin, recompute_id, note='方向确有变化，重新复核通过')
    assert approved['source'] == 'manual'
    export = client.get(f'/api/runs/{recompute_id}/export/items', headers=_auth(admin))
    assert export.status_code == 200


def test_correction_landing_during_running_recompute_makes_late_result_stale(client, monkeypatch):
    analyst = _login(client, 'analyst')
    admin = _login(client, 'admin')
    dataset_id = _import_demo(client, analyst, '并发更正规整')
    run_id = _start_run(client, analyst, dataset_id)
    _drain_queue()
    _approve(client, admin, run_id)

    first = _correction(client, analyst, dataset_id, demo_rows()[0]['id'],
                        'texture_delta_ra_um',
                        float(demo_rows()[0]['texture_delta_ra_um']) + 0.05)
    first_recompute = first['recomputed_runs'][0]['recompute_run_id']

    # worker 已领取（RUNNING）后又有新更正入账。
    job = execution.claim()
    assert job[0] == first_recompute
    second = _correction(client, analyst, dataset_id, demo_rows()[1]['id'],
                         'edge_radius_delta_mm',
                         float(demo_rows()[1]['edge_radius_delta_mm']) - 0.04)
    assert second['recomputed_runs'][0]['recompute_run_id'] != first_recompute
    second_recompute = second['recomputed_runs'][0]['recompute_run_id']

    # 带着旧更正版本的晚到结果落账：不得恢复签发。
    execution.execute(job)
    late = _run_detail(client, admin, first_recompute)
    assert late['stale'] is True
    assert late['decision'] is None
    restore = client.post(f'/api/runs/{first_recompute}/review', headers=_auth(admin),
                          json={'decision': 'approved', 'note': '尝试给晚到结果补批'})
    assert restore.status_code == 409

    _drain_queue()
    fresh = _run_detail(client, admin, second_recompute)
    assert fresh['status'] == 'completed'
    assert fresh['stale'] is False
    assert fresh['decision'] == 'approved'
    assert fresh['review_source'] == 'auto_restored'


def test_worker_recovery_requeues_interrupted_and_replaces_stale_recompute(client):
    analyst = _login(client, 'analyst')
    admin = _login(client, 'admin')
    dataset_id = _import_demo(client, analyst, 'worker 崩溃恢复')
    run_id = _start_run(client, analyst, dataset_id)
    _drain_queue()
    _approve(client, admin, run_id)

    first = _correction(client, analyst, dataset_id, demo_rows()[0]['id'],
                        'texture_delta_ra_um',
                        float(demo_rows()[0]['texture_delta_ra_um']) + 0.05)
    first_recompute = first['recomputed_runs'][0]['recompute_run_id']
    job = execution.claim()
    assert job[0] == first_recompute  # RUNNING 中崩溃
    second = _correction(client, analyst, dataset_id, demo_rows()[1]['id'],
                         'edge_radius_delta_mm',
                         float(demo_rows()[1]['edge_radius_delta_mm']) - 0.04)

    execution.recover_jobs()
    # 晚到的旧复算落为 failed，且补排的最新版本进入队列。
    late = _run_detail(client, admin, first_recompute)
    assert late['status'] == 'failed'
    assert late['stale'] is True
    fresh_id = second['recomputed_runs'][0]['recompute_run_id']
    next_job = execution.claim()
    assert next_job[0] == fresh_id
    execution.execute(next_job)
    fresh = _run_detail(client, admin, fresh_id)
    assert fresh['decision'] == 'approved'
    assert fresh['review_source'] == 'auto_restored'


def test_correction_validation_and_role_rules(client):
    analyst = _login(client, 'analyst')
    viewer = _login(client, 'viewer')
    dataset_id = _import_demo(client, analyst, '校验台账')

    forbidden = client.post(
        f'/api/datasets/{dataset_id}/corrections', headers=_auth(viewer),
        json={'dataset_id': dataset_id, 'record_id': demo_rows()[0]['id'],
              'field': 'mass_delta_g', 'new_value': 1.0, 'reason': 'viewer 不能录入'})
    assert forbidden.status_code == 403

    missing = client.post(
        f'/api/datasets/{dataset_id}/corrections', headers=_auth(analyst),
        json={'dataset_id': dataset_id, 'record_id': 'NO-SUCH-ID',
              'field': 'mass_delta_g', 'new_value': 1.0, 'reason': '不存在的记录'})
    assert missing.status_code == 404

    bad_field = client.post(
        f'/api/datasets/{dataset_id}/corrections', headers=_auth(analyst),
        json={'dataset_id': dataset_id, 'record_id': demo_rows()[0]['id'],
              'field': 'store_id', 'new_value': 1.0, 'reason': '分区与编号不可更正'})
    assert bad_field.status_code == 422

    out_of_range = client.post(
        f'/api/datasets/{dataset_id}/corrections', headers=_auth(analyst),
        json={'dataset_id': dataset_id, 'record_id': demo_rows()[0]['id'],
              'field': 'mass_delta_g', 'new_value': 99999.0, 'reason': '超出范围'})
    assert out_of_range.status_code == 422

    same_value = client.post(
        f'/api/datasets/{dataset_id}/corrections', headers=_auth(analyst),
        json={'dataset_id': dataset_id, 'record_id': demo_rows()[0]['id'],
              'field': 'mass_delta_g', 'new_value': float(demo_rows()[0]['mass_delta_g']),
              'reason': '没有实际变化'})
    assert same_value.status_code == 422

    listing = client.get(f'/api/datasets/{dataset_id}/corrections', headers=_auth(viewer))
    assert listing.status_code == 200
    assert listing.json() == []

    # 原始台账不被更正改写，原签发依据的输入保持可查。
    detail = client.get(f'/api/datasets/{dataset_id}', headers=_auth(analyst)).json()
    assert detail['rows'][0]['mass_delta_g'] == demo_rows()[0]['mass_delta_g']


def test_correction_without_approved_run_is_booked_without_recompute(client):
    analyst = _login(client, 'analyst')
    dataset_id = _import_demo(client, analyst, '未签发更正')
    receipt = _correction(client, analyst, dataset_id, demo_rows()[0]['id'],
                          'gloss_delta_gu',
                          float(demo_rows()[0]['gloss_delta_gu']) + 0.2)
    assert receipt['recomputed_runs'] == []
    assert execution.claim() is None
    with Session() as session:
        from src.models.correction import Correction
        from sqlalchemy import select
        entry = session.scalar(select(Correction).order_by(Correction.id.desc()))
        assert entry.old_value != entry.new_value


def test_chained_corrections_track_interim_values_and_replay_versions(client):
    analyst = _login(client, 'analyst')
    admin = _login(client, 'admin')
    dataset_id = _import_demo(client, analyst, '连续更正同格')
    run_id = _start_run(client, analyst, dataset_id)
    _drain_queue()
    _approve(client, admin, run_id)

    record_id = demo_rows()[0]['id']
    field = 'mass_delta_g'
    original = float(demo_rows()[0][field])
    first = _correction(client, analyst, dataset_id, record_id, field, original + 10.0)
    second = _correction(client, analyst, dataset_id, record_id, field, original + 20.0)
    assert first['old_value'] == original
    assert second['old_value'] == original + 10.0
    assert first['signature'] != second['signature']

    # 改回当前值会被拒绝（注意：与原始值不同但与当前值相同）。
    duplicate = client.post(
        f'/api/datasets/{dataset_id}/corrections', headers=_auth(analyst),
        json={'dataset_id': dataset_id, 'record_id': record_id, 'field': field,
              'new_value': original + 20.0, 'reason': '重复当前值'})
    assert duplicate.status_code == 422

    _drain_queue()
    latest_recompute = second['recomputed_runs'][0]['recompute_run_id']
    with Session() as session:
        from src.models.dataset import Dataset
        from src.models.run import Run
        from src.services.corrections import corrected_rows
        dataset = session.get(Dataset, dataset_id)
        interim = corrected_rows(session, dataset, first['signature'])
        final = corrected_rows(session, dataset, second['signature'])
        assert float(interim[0][field]) == original + 10.0
        assert float(final[0][field]) == original + 20.0
        # 原始台账始终未改。
        assert float(dataset.rows[0][field]) == original
        run = session.get(Run, latest_recompute)
        assert run.stale is False and run.correction_signature == second['signature']
