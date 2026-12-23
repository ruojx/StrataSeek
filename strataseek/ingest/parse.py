"""按 Markdown 标题分节，保留原文中的字符区间。"""

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+)$")
_FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")


@dataclass
class Section:
    heading_path: list[str]
    content: str
    char_start: int
    char_end: int


def parse_markdown(text: str) -> list[Section]:
    """区间为左闭右开 [char_start, char_end)，保留正文内部的空格和换行。"""
    sections: list[Section] = []
    headings: list[tuple[int, str]] = []
    body_start = 0
    offset = 0
    fence = ""

    def save_body(end: int) -> None:
        # 只跳过两端的空行，保留正文第一行的缩进和末行的空格。
        raw = text[body_start:end]
        content = raw.strip("\r\n")
        if not content.strip():
            return
        start = body_start + len(raw) - len(raw.lstrip("\r\n"))
        path = [title for _, title in headings]
        sections.append(Section(path, content, start, start + len(content)))

    for line in text.splitlines(keepends=True):
        line_start = offset
        offset += len(line)
        stripped = line.rstrip("\r\n")

        # 代码围栏中的 "# 注释" 属于正文。
        marker = _FENCE.match(stripped)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if marker:
            fence = marker[1]
            continue

        match = _HEADING.match(stripped)
        if not match:
            continue

        save_body(line_start)
        level = len(match[1])
        title = re.sub(r"[ \t]+#+[ \t]*$", "", match[2]).strip()
        # 同级标题会替换上一节，上级标题会结束其下的所有子节。
        while headings and headings[-1][0] >= level:
            headings.pop()
        headings.append((level, title))
        body_start = offset

    save_body(len(text))
    return sections
