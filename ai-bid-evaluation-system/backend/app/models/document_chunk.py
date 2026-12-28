from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.mysql import LONGTEXT

from app.core.database import Base


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    file_id = Column(Integer, ForeignKey("uploaded_files.id"), nullable=False, index=True)
    version_key = Column(String(64), nullable=True, index=True)
    chunk_index = Column(Integer, nullable=False, index=True)
    title = Column(String(500), nullable=False)
    title_path = Column(String(1000), nullable=False)
    level = Column(Integer, nullable=False, default=1)
    content = Column(LONGTEXT, nullable=False)
    page_start = Column(Integer, nullable=True)
    page_end = Column(Integer, nullable=True)
    content_length = Column(Integer, nullable=False, default=0)
    chunk_type = Column(String(50), nullable=False, default="section")
    section_title = Column(String(500), nullable=True)
    section_path = Column(String(1000), nullable=True)
    chunk_part_index = Column(Integer, nullable=False, default=1)
    chunk_part_total = Column(Integer, nullable=False, default=1)
    chunk_level_rule = Column(String(100), nullable=True)
    metadata_json = Column(LONGTEXT, nullable=True)
    embedding_status = Column(String(20), nullable=False, default="not_indexed")
    embedding_error = Column(LONGTEXT, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
