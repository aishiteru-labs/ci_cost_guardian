from html.parser import HTMLParser

from ci_cost_guardian.cli import main
from ci_cost_guardian.engine import analyze_path
from ci_cost_guardian.html_report import format_html_report
from ci_cost_guardian.models import AnalysisError


class Audit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.scripts = 0

    def handle_starttag(self, tag, attrs):
        assert tag not in {"iframe", "img", "link", "object", "embed", "base", "svg"}
        assert all(k not in {"src", "href"} and not k.startswith("on") for k, v in attrs)
        self.scripts += tag == "script"
        if tag not in {"input", "meta"}:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack.pop() == tag


def test_self_contained(capsys):
    for lang in ("en", "pt-BR"):
        assert main(["demo", "--format", "html", "--lang", lang]) == 0
        doc = capsys.readouterr().out
        assert doc.startswith("<!doctype html>") and f'lang="{lang}"' in doc
        assert "url(" not in doc and "@import" not in doc
        assert "https://nodejs.org/" in doc  # Literal comment, never an asset.
        assert "CCG006" in doc and "<nav hidden>" in doc and "<main>" in doc
        assert ("Assumptions" if lang == "en" else "Premissas") in doc
        audit = Audit()
        audit.feed(doc)
        assert audit.scripts == 1 and not audit.stack


def test_html_untrusted(tmp_path):
    evil = """</script><script>alert("'&")</script>"""
    path = tmp_path / "<bad>&.yml"
    path.write_text(
        "jobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: " + evil + "\n"
    )
    report = analyze_path(path)
    report.target = evil
    report.errors.append(AnalysisError(evil, evil))
    report.findings[0].title = evil
    doc = format_html_report(report, 0.5)
    assert evil not in doc and "&lt;bad&gt;&amp;" in doc
    assert doc.count("&lt;/script&gt;&lt;script&gt;alert(&quot;&#x27;&amp;&quot;)") >= 6
    assert "default-src 'none'" in doc
    audit = Audit()
    audit.feed(doc)
    assert not audit.stack and audit.scripts == 1
