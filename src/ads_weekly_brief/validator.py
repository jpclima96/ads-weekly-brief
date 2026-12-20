"""The mandatory validator: every number in the text must come from a cited fact.

Rules (all deterministic):
1. every cited id [Fn] exists;
2. every number in a sentence equals the display of a fact cited in that same sentence
   (the sign is ignored here; direction is checked by rule 4);
3. no numbers written out in words, and no hidden arithmetic ("dobrou", "metade");
4. a clause that says "subiu" cannot cite a negative change, and vice versa;
5. structure: 3 one-sentence summary items, one note per channel citing that channel,
   movers cite their own campaign, next steps start with "Sugestão:";
6. every alert triggered by alerts.sql is cited in the alert section.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ads_weekly_brief.facts import CHANNEL_LABELS, Fact, FactRegistry
from ads_weekly_brief.report import Report
from ads_weekly_brief.tools import Alert

CITATION = re.compile(r"\[(F\d+)\]")
_DATE = r"\d{2}/\d{2}/\d{4}"
_NUMBER = (
    r"(?:[+\-−]\s?)?(?:R\$\s?)?(?:[+\-−]\s?)?"
    r"\d+(?:\.\d{3})*(?:,\d+)?"
    r"(?:\s?%|\s?p\.\s?p\.)?"
)
# A number may follow a letter ("x2", "Q4" are still numbers); it may not start in the
# middle of another number ("1.050" is one token, not "1" and "050").
NUMBER_TOKEN = re.compile(rf"(?<![\d/]){_DATE}|(?<![\d,.]){_NUMBER}")
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÀÇ\"“(])")
# A comma followed by a space separates clauses; "20,7" (decimal comma) does not.
CLAUSE_BREAK = re.compile(r";|,\s|\s(?:e|mas|enquanto|porém|já|com)\s", re.IGNORECASE)

NUMBER_WORDS = re.compile(
    r"\b(dois|duas|três|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|quinze|vinte|"
    r"trinta|quarenta|cinquenta|cem|cento|mil|milhão|milhões|bilhão|metade|dobro|dobrou|"
    r"dobraram|triplo|triplicou|triplicaram|quadruplicou)\b",
    re.IGNORECASE,
)
UP_WORDS = re.compile(
    r"\b(subiu|subiram|sobe|aumentou|aumentaram|cresceu|cresceram|alta|aumento|crescimento|"
    r"avançou|avançaram|disparou|dispararam|elevou|elevaram)\b",
    re.IGNORECASE,
)
DOWN_WORDS = re.compile(
    r"\b(caiu|caíram|cai|recuou|recuaram|diminuiu|diminuíram|queda|redução|recuo|"
    r"despencou|despencaram|encolheu|reduziu|reduziram)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Issue:
    section: str
    message: str
    # unknown_fact | uncited_number | invented_number | number_words | direction |
    # missing_alert | structure | format
    kind: str = "structure"

    def __str__(self) -> str:
        return f"[{self.section}] {self.message}"


def normalize_number(token: str) -> str:
    """Compare numbers ignoring spaces and sign: '+R$ 1.234' == 'R$1.234'."""
    return re.sub(r"[\s\u00a0+\-−]", "", token)


def split_sentences(text: str) -> list[str]:
    return [s for s in SENTENCE_BREAK.split(text.strip()) if s.strip()]


def _strip_entities(text: str, registry: FactRegistry) -> str:
    """Campaign names and ids are text; remove them before looking for numbers."""
    names = set(registry.entities)
    names.update(e["name"] for e in registry.entities.values())
    for name in sorted(names, key=len, reverse=True):
        text = text.replace(name, " ")
    return text


def extract_numbers(text: str, registry: FactRegistry) -> list[str]:
    clean = CITATION.sub(" ", _strip_entities(text, registry))
    return [m.group(0).strip() for m in NUMBER_TOKEN.finditer(clean)]


def _cited(text: str) -> list[str]:
    return CITATION.findall(text)


def _check_sentence(
    section: str, sentence: str, registry: FactRegistry, issues: list[Issue]
) -> None:
    ids = _cited(sentence)
    facts: list[Fact] = []
    for fact_id in ids:
        fact = registry.get(fact_id)
        if fact is None:
            issues.append(
                Issue(section, f"O fato {fact_id} não existe: «{sentence}»", "unknown_fact")
            )
        else:
            facts.append(fact)

    displays = {normalize_number(f.display): f for f in facts}
    for token in extract_numbers(sentence, registry):
        if normalize_number(token) in displays:
            continue
        elsewhere = [
            f for f in registry.all() if normalize_number(f.display) == normalize_number(token)
        ]
        if elsewhere:
            hint = ", ".join(f"{f.id} ({f.label})" for f in elsewhere[:3])
            issues.append(
                Issue(
                    section,
                    f"O número «{token}» não é de nenhum fato citado nesta frase. Ele aparece em "
                    f"{hint}: cite o fato certo na mesma frase. Frase: «{sentence}»",
                    "uncited_number",
                )
            )
        else:
            cited = ", ".join(f"{f.id}={f.display}" for f in facts) or "nenhum"
            issues.append(
                Issue(
                    section,
                    f"O número «{token}» não existe nos fatos (fatos citados: {cited}). Copie o "
                    f"valor exatamente como está no fato ou remova o número. Frase: «{sentence}»",
                    "invented_number",
                )
            )

    clean = _strip_entities(CITATION.sub(" ", sentence), registry)
    for match in NUMBER_WORDS.finditer(clean):
        issues.append(
            Issue(
                section,
                f"Não escreva números por extenso nem contas implícitas («{match.group(0)}»): "
                f"use apenas valores dos fatos, citados. Frase: «{sentence}»",
                "number_words",
            )
        )

    for clause in CLAUSE_BREAK.split(sentence):
        up, down = bool(UP_WORDS.search(clause)), bool(DOWN_WORDS.search(clause))
        if up == down:
            continue
        expected = 1 if up else -1
        for fact_id in _cited(clause):
            fact = registry.get(fact_id)
            if fact and fact.kind in ("delta_abs", "delta_pct") and fact.sign == -expected:
                word = "subida" if up else "queda"
                issues.append(
                    Issue(
                        section,
                        f"O texto fala em {word}, mas {fact.id} ({fact.label}) é {fact.display}. "
                        f"Trecho: «{clause.strip()}»",
                        "direction",
                    )
                )


def validate_report(
    report: Report,
    registry: FactRegistry,
    alerts: Iterable[Alert],
    channels: Iterable[str],
) -> list[Issue]:
    issues: list[Issue] = []

    # Structure
    if len(report.summary) != 3:
        issues.append(
            Issue(
                "resumo", f"O resumo precisa de exatamente 3 frases (veio {len(report.summary)})."
            )
        )
    for i, text in enumerate(report.summary):
        if len(split_sentences(text)) != 1:
            issues.append(
                Issue(f"resumo[{i + 1}]", f"Cada item do resumo deve ser uma única frase: «{text}»")
            )

    expected = list(channels)
    seen = [n.channel for n in report.channels]
    for channel in expected:
        if seen.count(channel) != 1:
            issues.append(Issue("canais", f"Escreva exatamente um item para o canal '{channel}'."))
    for note in report.channels:
        if note.channel not in expected:
            issues.append(Issue("canais", f"Canal desconhecido: '{note.channel}'."))
            continue
        cited = [registry.get(i) for i in _cited(note.text)]
        if not any(f and f.channel == note.channel for f in cited):
            label = CHANNEL_LABELS.get(note.channel, note.channel)
            issues.append(
                Issue(
                    f"canal[{note.channel}]", f"O texto de {label} precisa citar fatos desse canal."
                )
            )

    for section, notes in (("para_cima", report.movers_up), ("para_baixo", report.movers_down)):
        if len(notes) > 5:
            issues.append(Issue(section, "Liste no máximo 5 campanhas."))
        for note in notes:
            if note.campaign_id not in registry.entities:
                issues.append(Issue(f"{section}[{note.campaign_id}]", "Campanha desconhecida."))
                continue
            cited = [registry.get(i) for i in _cited(note.text)]
            if not any(f and f.campaign_id == note.campaign_id for f in cited):
                issues.append(
                    Issue(
                        f"{section}[{note.campaign_id}]",
                        "O texto precisa citar pelo menos um fato desta campanha.",
                    )
                )

    if not report.next_steps:
        issues.append(Issue("proximos_passos", "Inclua pelo menos uma sugestão."))
    for i, text in enumerate(report.next_steps):
        if not text.startswith("Sugestão:"):
            issues.append(Issue(f"proximos_passos[{i + 1}]", f"Comece com 'Sugestão:': «{text}»"))

    for section, text in report.texts():
        if not text.strip():
            issues.append(Issue(section, "Texto vazio."))
            continue
        for sentence in split_sentences(text):
            _check_sentence(section, sentence, registry, issues)

    # Mandatory alerts
    alert_ids = {i for text in report.alerts for i in _cited(text)}
    for alert in alerts:
        if not alert_ids.intersection(alert.fact_ids):
            scope = alert.campaign_name or CHANNEL_LABELS.get(alert.channel or "", "total")
            options = ", ".join(f"{f.id}={f.display}" for f in alert.facts.values())
            issues.append(
                Issue(
                    "alertas",
                    f"O alerta '{alert.alert_type}' ({scope}) é obrigatório: descreva-o na seção "
                    f"de alertas citando pelo menos um destes fatos: {options}.",
                    "missing_alert",
                )
            )
    return issues


def format_issues(issues: list[Issue]) -> str:
    lines = [f"O relatório não passou na validação ({len(issues)} problema(s)):"]
    lines += [f"- {issue}" for issue in issues]
    lines.append(
        "Corrija todos os itens e chame submit_report de novo. Esta é a última tentativa: "
        "se falhar, o relatório sai pelo modo template."
    )
    return "\n".join(lines)
