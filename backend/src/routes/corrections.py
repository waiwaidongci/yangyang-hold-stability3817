from fastapi import APIRouter

from src.controllers.dependencies import Actor, Db, Writer
from src.schemas.corrections import CorrectionCreate, CorrectionInfo, CorrectionReceipt
from src.services import corrections

router = APIRouter(prefix='/datasets/{dataset_id}/corrections')


@router.get('', response_model=list[CorrectionInfo])
def list_all(dataset_id: int, session: Db, actor: Actor):
    return corrections.list_corrections(session, dataset_id)


@router.post('', response_model=CorrectionReceipt, status_code=201)
def submit(dataset_id: int, payload: CorrectionCreate, session: Db, actor: Writer):
    if payload.dataset_id != dataset_id:
        raise ValueError('路径与请求体的 dataset_id 不一致。')
    return corrections.submit_correction(session, payload, actor)
