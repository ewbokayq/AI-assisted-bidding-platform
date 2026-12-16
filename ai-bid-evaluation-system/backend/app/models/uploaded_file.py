from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import relationship

from app.core.database import Base


class UploadedFile(Base):
    __tablename__ = "uploaded_files"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    file_type = Column(String(20), nullable=False, comment="tender 或 bid")
    original_filename = Column(String(255), nullable=False)
    saved_filename = Column(String(255), nullable=False)
    file_path = Column(String(500), nullable=False)
    file_size = Column(Integer, nullable=False, default=0)
    file_ext = Column(String(50), nullable=True)
    parse_status = Column(String(20), nullable=False, default="not_parsed", comment="not_parsed / parsing / success / failed")
    upload_time = Column(DateTime, server_default=func.now(), nullable=False)

    project = relationship("Project", back_populates="files")
    parsed_document = relationship(
        "ParsedDocument",
        back_populates="uploaded_file",
        cascade="all, delete-orphan",
        uselist=False,
    )
