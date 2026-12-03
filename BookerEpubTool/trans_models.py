from pydantic import BaseModel, Field, field_validator, parse_obj_as
from typing import *

class Meta(BaseModel):
    name: str
    slug: str
    name_cn: str

class Chunk(BaseModel):
    raw: str
    fmt: str = ''
    trans : str = ''
    toc: List[List[str]] = []

class TocExtResult(BaseModel):
    no: int
    chapter_title: bool
    reason: str

class TocLevelChange(BaseModel):
    line: int
    before: int
    after: int

class TocTextChange(BaseModel):
    line: int
    before: str
    after: str

class TocChanges(BaseModel):
    level_changes: List[TocLevelChange]
    text_changes: List[TocTextChange]

class Term(BaseModel):
    source: str = Field(..., description='源语言中的术语原文')
    target: str = Field(..., description='术语在目标语言中的统一译法')

class ChunkTerms(BaseModel):
    terms: List[Term] = Field(default_factory=list, description='该分块中提取的术语对照')