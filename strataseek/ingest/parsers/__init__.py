"""Parser 注册。按扩展名派发到对应实现。"""
from strataseek.ingest.parsers.base import Parser, Section
from strataseek.ingest.parsers.docx import DocxParser
from strataseek.ingest.parsers.markdown import MarkdownParser
# from strataseek.ingest.parsers.xlsx import XlsxParser
# from strataseek.ingest.parsers.pdf import PdfParser

_REGISTRY: list[Parser] = [
    MarkdownParser(),
    DocxParser(),
    # XlsxParser(),
    # PdfParser(),
]


def get_parser(source_uri: str) -> Parser:
    """按扩展名派发，找不到就抛异常。"""
    for parser in _REGISTRY:
        if parser.can_parse(source_uri):
            return parser
    raise ValueError(f"没有解析器能处理：{source_uri}")


__all__ = ["Parser", "Section", "get_parser"]
