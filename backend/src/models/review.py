from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class Review(Base):
    __tablename__ = 'reviews'

    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'), primary_key=True)
    # 系统按“方向和判定均未变”自动恢复原批准时没有操作人，留空并在 source 标记。
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    decision: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(24), default='manual')
