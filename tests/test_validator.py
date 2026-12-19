"""The validator is the guardrail: these cases try to slip numbers past it."""

from dataclasses import replace

import pytest

from ads_weekly_brief.config import Thresholds
from ads_weekly_brief.report import CampaignNote, ChannelNote
from ads_weekly_brief.template_writer import TemplateWriter
from ads_weekly_brief.tools import Toolbox
from ads_weekly_brief.validator import (
    extract_numbers,
    format_issues,
    normalize_number,
    split_sentences,
    validate_report,
)
from ads_weekly_brief.warehouse import Warehouse


@pytest.fixture
def tb(tiny_db):
    with Warehouse(tiny_db) as wh:
        toolbox = Toolbox(wh, Thresholds())
        toolbox.get_week_overview()
        toolbox.check_conversion_reconciliation()
        yield toolbox


@pytest.fixture
def base(tb):
    return TemplateWriter(tb).write()


def fact(tb, key):
    f = tb.registry.by_key(key)
    assert f is not None, key
    return f


def check(tb, report):
    return validate_report(report, tb.registry, tb.triggered_alerts(), tb.channels())


def with_summary(report, first):
    return replace(report, summary=[first, *report.summary[1:]])


def messages(issues):
    return " | ".join(str(i) for i in issues)


def test_template_report_is_valid(tb, base):
    assert check(tb, base) == []


def test_cited_number_passes(tb, base):
    spend = fact(tb, "channel:google|spend|current_value")
    text = f"O Google gastou {spend.display} [{spend.id}] na semana."
    assert check(tb, with_summary(base, text)) == []


def test_number_not_in_any_fact(tb, base):
    spend = fact(tb, "channel:google|spend|current_value")
    text = f"O Google gastou R$ 1.051 [{spend.id}] na semana."
    issues = check(tb, with_summary(base, text))
    assert "não existe nos fatos" in messages(issues)


def test_number_from_a_fact_that_is_not_cited(tb, base):
    google = fact(tb, "channel:google|spend|current_value")
    meta = fact(tb, "channel:meta|spend|current_value")
    text = f"O Google gastou {google.display} e a Meta {meta.display} [{google.id}]."
    issues = check(tb, with_summary(base, text))
    assert len(issues) == 1
    assert f"«{meta.display}» não é de nenhum fato citado" in messages(issues)


def test_citation_in_another_sentence_does_not_count(tb, base):
    google = fact(tb, "channel:google|spend|current_value")
    text = f"O Google gastou {google.display}. Isso está no fato [{google.id}]."
    report = replace(base, alerts=[*base.alerts, text])
    assert "não é de nenhum fato citado" in messages(check(tb, report))


def test_computed_number_is_rejected(tb, base):
    google = fact(tb, "channel:google|spend|current_value")  # 1.050
    meta = fact(tb, "channel:meta|spend|current_value")  # 300
    text = f"Somando os canais, o gasto foi de R$ 1.350 [{google.id}] [{meta.id}]."
    # R$ 1.350 is the total, but the total fact was not cited: the model added it up.
    assert "R$ 1.350" in messages(check(tb, with_summary(base, text)))


def test_reformatted_number_is_rejected(tb, base):
    google = fact(tb, "channel:google|spend|current_value")
    text = f"O Google gastou R$ 1.050,00 [{google.id}]."
    assert check(tb, with_summary(base, text)) != []


def test_unknown_fact_id(tb, base):
    text = "O gasto subiu bastante [F9999]."
    assert "F9999 não existe" in messages(check(tb, with_summary(base, text)))


@pytest.mark.parametrize("word", ["dobrou", "metade", "três", "dez", "triplicou"])
def test_spelled_out_numbers_and_hidden_math(tb, base, word):
    spend = fact(tb, "channel:google|spend|delta_pct")
    text = f"O gasto do Google {word} {spend.display} [{spend.id}]."
    assert "por extenso" in messages(check(tb, with_summary(base, text)))


def test_number_glued_to_letters_is_still_a_number(tb, base):
    spend = fact(tb, "channel:google|spend|current_value")
    text = f"O gasto do Google foi {spend.display} [{spend.id}], cerca de x2 do normal."
    assert "«2»" in messages(check(tb, with_summary(base, text)))


def test_direction_must_match_sign(tb, base):
    up = fact(tb, "channel:google|spend|delta_pct")  # +50,0%
    text = f"O gasto do Google caiu {up.display} [{up.id}]."
    assert "fala em queda" in messages(check(tb, with_summary(base, text)))


def test_direction_is_checked_per_clause(tb, base):
    up = fact(tb, "channel:google|spend|delta_pct")  # +50,0%
    down = fact(tb, "channel:meta|spend|delta_pct")  # -14,3%
    ok = f"O gasto do Google subiu {up.display} [{up.id}], enquanto o da Meta caiu {down.display} [{down.id}]."
    assert check(tb, with_summary(base, ok)) == []
    swapped = f"O gasto do Google caiu {up.display} [{up.id}], enquanto o da Meta subiu {down.display} [{down.id}]."
    assert len(check(tb, with_summary(base, swapped))) == 2


def test_campaign_names_with_digits_are_text(tb, base):
    tb.registry.add_entity("g-9", "Black Friday 2026", "google")
    spend = fact(tb, "channel:google|spend|current_value")
    text = f"A campanha Black Friday 2026 e o id g-9 não são números; o Google gastou {spend.display} [{spend.id}]."
    assert check(tb, with_summary(base, text)) == []


def test_period_dates_must_be_cited(tb, base):
    start = tb.period_facts["current_start"]
    ok = f"A semana começou em {start.display} [{start.id}]."
    assert check(tb, with_summary(base, ok)) == []
    assert check(tb, with_summary(base, f"A semana começou em {start.display}.")) != []


def test_summary_needs_three_single_sentences(tb, base):
    assert "exatamente 3" in messages(check(tb, replace(base, summary=base.summary[:2])))
    two = base.summary[0] + " " + base.summary[1]
    assert "única frase" in messages(check(tb, with_summary(base, two)))


def test_each_channel_once_citing_its_own_facts(tb, base):
    missing = replace(base, channels=[n for n in base.channels if n.channel != "meta"])
    assert "canal 'meta'" in messages(check(tb, missing))
    google = fact(tb, "channel:google|spend|current_value")
    wrong = [
        ChannelNote("meta", f"Gasto de {google.display} [{google.id}].")
        if n.channel == "meta"
        else n
        for n in base.channels
    ]
    assert "precisa citar fatos desse canal" in messages(check(tb, replace(base, channels=wrong)))


def test_mover_must_cite_its_campaign(tb, base):
    google = fact(tb, "channel:google|spend|current_value")
    report = replace(
        base, movers_up=[CampaignNote("m-1", f"Gasto {google.display} [{google.id}].")]
    )
    assert "fato desta campanha" in messages(check(tb, report))
    report = replace(base, movers_up=[CampaignNote("x-1", "Nada.")])
    assert "Campanha desconhecida" in messages(check(tb, report))


def test_next_steps_are_suggestions(tb, base):
    report = replace(base, next_steps=["Revise o CAPI."])
    assert "Sugestão:" in messages(check(tb, report))
    assert "pelo menos uma" in messages(check(tb, replace(base, next_steps=[])))


def test_suggestion_cannot_invent_numbers(tb, base):
    report = replace(base, next_steps=["Sugestão: aumentar o orçamento em 20%."])
    assert "não existe nos fatos" in messages(check(tb, report))


def test_triggered_alerts_are_mandatory(tb, base):
    issues = check(tb, replace(base, alerts=[]))
    kinds = messages(issues)
    for alert in ("reconciliation_gap", "cpa_spike", "incomplete_data"):
        assert alert in kinds


def test_retry_message_lists_every_issue(tb, base):
    issues = check(tb, replace(base, alerts=[], next_steps=["x"]))
    text = format_issues(issues)
    assert text.count("\n- ") == len(issues)
    assert "última tentativa" in text


def test_helpers():
    assert normalize_number("+R$ 1.234") == normalize_number("R$1.234")
    assert split_sentences("Subiu 20,7%. Depois caiu [F2].") == [
        "Subiu 20,7%.",
        "Depois caiu [F2].",
    ]


def test_extract_numbers(tb):
    text = "Gasto de R$ 1.050 [F3], CTR +0,12 p.p., ROAS 3,44 e queda de -14,3% em 07/12/2026."
    assert extract_numbers(text, tb.registry) == [
        "R$ 1.050",
        "+0,12 p.p.",
        "3,44",
        "-14,3%",
        "07/12/2026",
    ]


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("O gasto subiu bastante [F9999].", "unknown_fact"),
        ("O gasto foi de R$ 1.051 [F1].", "invented_number"),
        ("O gasto do Google dobrou [F1].", "number_words"),
    ],
)
def test_issue_kinds(tb, base, text, kind):
    assert kind in {i.kind for i in check(tb, with_summary(base, text))}


def test_issue_kinds_direction_and_alerts(tb, base):
    up = fact(tb, "channel:google|spend|delta_pct")
    assert {i.kind for i in check(tb, with_summary(base, f"Caiu {up.display} [{up.id}]."))} == {
        "direction"
    }
    assert {i.kind for i in check(tb, replace(base, alerts=[]))} == {"missing_alert"}
