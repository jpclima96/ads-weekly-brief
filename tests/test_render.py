from datetime import datetime

import pytest

from ads_weekly_brief.pipeline import generate_brief

FIXED = datetime(2026, 12, 14, 8, 0)


@pytest.fixture(scope="module")
def brief(demo_db):
    return generate_brief(demo_db, writer="template", generated_at=FIXED)


def test_markdown_sections_in_order(brief):
    md = brief.markdown
    headings = [
        "## Resumo",
        "## O que mudou em cada canal",
        "## Campanhas que mais puxaram para cima",
        "## Campanhas que mais puxaram para baixo",
        "## Alertas",
        "## Próximos passos",
    ]
    positions = [md.index(h) for h in headings]
    assert positions == sorted(positions)


def test_markdown_citations_are_footnotes_and_dollars_escaped(brief):
    md = brief.markdown
    assert "[^F" in md
    assert "R\\$" in md
    assert "[F1]" not in md
    for fact in brief.context.cited_facts():
        assert f"[^{fact.id}]:" in md


def test_footer_says_how_it_was_written(brief):
    md = brief.markdown
    assert "template" in md.lower()
    assert "14/12/2026" in md
    assert "07/12/2026" in md and "13/12/2026" in md


def test_html_is_self_contained_and_escaped(brief):
    html = brief.html
    assert html.startswith("<!DOCTYPE html>") or html.lower().startswith("<!doctype html>")
    assert "<style>" in html
    assert "<script" not in html
    assert 'href="#F' in html
    assert "http://" not in html and "https://" not in html.replace("https://github.com", "")


def test_html_escapes_text(brief):
    from dataclasses import replace

    from ads_weekly_brief.render import render_html, render_markdown

    report = replace(brief.report, next_steps=["Sugestão: revisar <script>x</script> & cia."])
    context = replace(brief.context, report=report)
    html = render_html(context)
    assert "<script>x" not in html
    assert "&lt;script&gt;x&lt;/script&gt; &amp; cia." in html
    assert "<script>x" in render_markdown(context)  # Markdown is plain text


def test_template_that_fails_validation_is_never_shipped(demo_db, monkeypatch):
    from ads_weekly_brief import template_writer

    original = template_writer.TemplateWriter.write

    def broken(self):
        report = original(self)
        report.next_steps.append("Sugestão: aumentar o orçamento em 20%.")
        return report

    monkeypatch.setattr(template_writer.TemplateWriter, "write", broken)
    with pytest.raises(RuntimeError, match="Template inválido"):
        generate_brief(demo_db, writer="template", generated_at=FIXED)
