"""把现有来源前缀放入独立段落，保留链接与原来的富消息正文。"""
from copy import deepcopy
from html.parser import HTMLParser

from sync_worker.core.text import prepend_source_header_html


class _HeaderParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag == "a":
            self.href = None

    def handle_data(self, text):
        self.parts.append({"type": "url", "text": text, "url": self.href} if self.href else text)


def prepend_rich_source_header(rich, message, enabled):
    prefix = prepend_source_header_html("", message, enabled=enabled)
    if not prefix:
        return rich
    parser = _HeaderParser()
    parser.feed(prefix)
    result = deepcopy(rich)
    result["blocks"].insert(0, {"type": "paragraph", "text": parser.parts})
    return result
