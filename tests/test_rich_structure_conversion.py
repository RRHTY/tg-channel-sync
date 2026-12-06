"""原生 RichMessage、公用块结构与官方 Rich HTML 之间的回归。"""
import json
from pathlib import Path
import tempfile
import unittest

from pyrogram.raw.types import InputDocument, InputPhoto
from sync_worker.rich_messages.content import filter_rich_message, rich_plain_text
from sync_worker.rich_messages.desktop_import import normalize_import_rich_message
from sync_worker.rich_messages.html_blocks import render_rich_html
from sync_worker.rich_messages.html_text import render_text
from sync_worker.rich_messages.raw_import import raw_rich_message
from sync_worker.rich_messages.raw_text import raw_text


def tl(kind, **fields):
    return {"_": kind, **fields}


def plain(text):
    return tl("types.TextPlain", text=text)


class RichStructureConversionTests(unittest.TestCase):
    def test_raw_blocks_preserve_new_flags_and_styled_content(self):
        empty = tl("textEmpty")
        raw = tl("richMessage", rtl=True, photos=[], documents=[], blocks=[
            tl("pageBlockHeading2", text=plain("QA")),
            tl("types.PageBlockParagraph", text=tl("types.TextConcat", texts=[plain("A"), tl("textBold", text=plain("B"))])),
            tl("pageBlockTable", title=empty, bordered=True, striped=False, compact=True, rows=[tl("pageTableRow", cells=[tl("pageTableCell", text=plain("cell"), header=True, align_center=True, valign_middle=True)])]),
            tl("pageBlockBlockquoteBlocks", collapsed=True, blocks=[tl("pageBlockParagraph", text=plain("quote"))], caption=plain("credit")),
            tl("pageBlockButtonRow", align_center=True, buttons=[tl("pageButton", text=plain("Copy"), type=tl("inlineButtonTypeCopy", copy_text="payload"))]),
        ])
        rich = raw_rich_message(raw)
        self.assertTrue(rich["is_rtl"])
        self.assertEqual(rich["blocks"][0]["size"], 2)
        self.assertTrue(rich["blocks"][2]["is_compact"])
        self.assertEqual(rich["blocks"][3]["type"], "expandable_blockquote")
        _, edited = filter_rich_message(rich, [(1, "replace", "AB", "edited", 0, True, 0)])
        self.assertIn("edited", rich_plain_text(edited))
        self.assertNotIn("payload", rich_plain_text(edited))
        html, attachments = render_rich_html(edited)
        self.assertIn('<blockquote expandable="True">', html)
        self.assertIn('compact="True"', html)
        self.assertIn('type="copy_text" text="payload"', html)
        self.assertEqual(attachments, [])

    def test_raw_media_keeps_server_references_without_fabricating_bot_file_ids(self):
        caption = tl("pageCaption", text=plain("caption"), credit=plain("credit"))
        raw = tl("richMessage", rtl=False,
                 photos=[tl("photo", id=1, access_hash=2, file_reference=b"qa")],
                 documents=[tl("document", id=3, access_hash=4, file_reference=b"qa", attributes=[tl("documentAttributeFilename", file_name="qa.txt")])],
                 blocks=[tl("pageBlockPhoto", photo_id=1, caption=caption, spoiler=True), tl("pageBlockDocument", document_id=3, caption=caption)])
        rich = raw_rich_message(raw)
        self.assertIsInstance(rich["blocks"][0]["photo"]["media"], InputPhoto)
        self.assertIsInstance(rich["blocks"][1]["document"]["media"], InputDocument)
        self.assertTrue(filter_rich_message(rich, [(1, "skip_media", "qa.txt", "", 0, True, 0)])[0])
        html, attachments = render_rich_html(rich)
        self.assertIn('src="tg://photo?id=media_0"', html)
        self.assertIn('src="tg://document?id=media_1"', html)
        self.assertIsInstance(attachments[0]["media"], InputPhoto)
        self.assertEqual(attachments[1]["file_name"], "qa.txt")

    def test_rich_html_escapes_attributes_and_keeps_references_dates(self):
        html = render_text([
            {"type": "url", "text": "<b>plain</b>", "url": 'https://example.com/?a="&b=2'},
            {"type": "reference", "name": "note", "text": "body"},
            {"type": "reference_link", "reference_name": "note", "text": "ref"},
        ])
        self.assertIn("&lt;b&gt;plain&lt;/b&gt;", html)
        self.assertIn("&quot;&amp;b=2", html)
        self.assertIn('<tg-reference name="note">body</tg-reference>', html)
        date = raw_text(tl("textDate", text=tl("textBold", text=plain("date")), date=1700000000, relative=True))
        self.assertEqual(date["text"]["type"], "bold")
        self.assertIn('format="r"', render_text(date))

    def test_desktop_fixture_renders_all_supported_blocks_and_media(self):
        fixture = json.loads((Path(__file__).parent / "fixtures" / "desktop_rich_export.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(dir="temp") as folder:
            media = Path(folder) / "media"
            media.mkdir()
            for name in ("photo.jpg", "video-audio.mp4", "animation.mp4", "audio.mp3", "voice.ogg", "document.txt"):
                (media / name).write_bytes(b"QA")
            rendered = [render_rich_html(normalize_import_rich_message(msg["rich_message"], folder)) for msg in fixture["messages"]]
        self.assertIn('<code class="language-python">', rendered[0][0])
        self.assertIn('<li value="3" type="I">', rendered[0][0])
        self.assertEqual([item["type"] for item in rendered[1][1]], ["photo", "video", "animation", "audio", "voice_note", "document"])
        self.assertIn("<tg-collage>", rendered[2][0])
        self.assertIn("<tg-slideshow>", rendered[2][0])

    def test_unmapped_raw_or_html_types_are_explicit_failures(self):
        with self.assertRaisesRegex(ValueError, "片段"):
            raw_rich_message(tl("richMessage", rtl=False, part=True, blocks=[]))
        with self.assertRaisesRegex(ValueError, "pageBlockUnsupported"):
            raw_rich_message(tl("richMessage", rtl=False, blocks=[tl("pageBlockUnsupported")]))
        with self.assertRaisesRegex(ValueError, "future"):
            render_rich_html({"blocks": [{"type": "future"}]})

    def test_reference_and_anchor_links_resolve_after_reading_the_whole_message(self):
        paragraph = tl("pageBlockParagraph", text=tl("textConcat", texts=[
            tl("textUrl", text=plain("footnote"), url="#qa%20note"),
            tl("textAnchor", text=plain("reference body"), name="qa note"),
            tl("textAnchor", text=tl("textEmpty"), name="anchor"),
            tl("textUrl", text=plain("jump"), url="#anchor"),
        ]))
        rich = raw_rich_message(tl("richMessage", rtl=False, blocks=[paragraph]))
        texts = rich["blocks"][0]["text"]
        self.assertEqual([item["type"] for item in texts], ["reference_link", "reference", "anchor", "anchor_link"])
        self.assertEqual(texts[0]["reference_name"], "qa note")
        html, _ = render_rich_html(rich)
        self.assertIn('<tg-reference name="qa note">reference body</tg-reference>', html)
