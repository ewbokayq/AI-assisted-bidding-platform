from sqlalchemy import Column, DateTime, Integer, String, Text, func
from sqlalchemy.orm import relationship

from app.core.database import Base


class Project(Base):
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, index=True)
    project_name = Column(String(255), nullable=False, comment="项目名称")
    tender_unit = Column(String(255), nullable=False, comment="招标单位")
    remark = Column(Text, nullable=True, comment="备注")
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    files = relationship(
        "UploadedFile",
        back_populates="project",
        cascade="all, delete-orphan",
    )
