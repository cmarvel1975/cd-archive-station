"""A message from the app (like "added to the download queue") is shown as words, never as [object Object]."""
import re
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parents[1].joinpath("src", "ui", "index.html").read_text(encoding="utf-8")


class MessageTests(unittest.TestCase):
    def test_op_helpers_give_the_message_when_there_is_no_result(self):
        for name in ("mvOp", "iarchOp", "bookOp"):
            body = re.search(r"async function %s\(body\) \{(.*?)\}\n" % name, HTML).group(1)
            self.assertIn("opResult(", body, name)
        self.assertRegex(HTML, r"function opResult\(r\) \{[^\n]*r\.message")

    def test_toast_never_shows_an_object(self):
        self.assertRegex(HTML, r"function toast\(msg\) \{[^\n]*typeof msg")


if __name__ == "__main__":
    unittest.main()
