from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import relationship

from app.core.database import Base


class ParsedDocument(Base):
    __tablename__ = "parsed_documents"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    file_id = Column(Integer, ForeignKey("uploaded_files.id"), nullable=False, index=True, unique=True)
    parse_status = Column(String(20), nullable=False, default="pending", comment="pending / parsing / success / failed")
    markdown_path = Column(String(500), nullable=True)
    json_path = Column(String(500), nullable=True)
    text_path = Column(String(500), nullable=True)
    content_preview = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    parse_time = Column(DateTime, nullable=True)
    create_time = Column(DateTime, server_default=func.now(), nullable=False)
    update_time = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    project = relationship("Project")
    uploaded_file = relationship("UploadedFile", back_populates="parsed_document")
