from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class Run(Base):
    __tablename__ = 'analysis_runs'

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(140))
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'), index=True)
    created_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    created_at: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), index=True)
    settings: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 更正工作流：非空表示该运行是 parent_run_id 的更正复算。
    parent_run_id: Mapped[int | None] = mapped_column(ForeignKey('analysis_runs.id'), nullable=True, index=True)
    correction_signature: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 已签发运行被更正暂停的测项；其余测项仍可正式导出。
    suspended_features: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # 复算期间又有新更正入账：旧结果晚到也不能恢复签发。
    stale: Mapped[bool] = mapped_column(default=False, index=True)
