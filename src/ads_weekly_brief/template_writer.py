"""Deterministic writer: a fixed investigation plus Portuguese sentence templates.

Used when there is no API key and as the fallback when the agent fails validation
twice. It calls the same tools as the agent, so it cites the same kind of facts and
passes the same validator. Same data in, same report out.
"""

from __future__ import annotations

from ads_weekly_brief.facts import CHANNEL_LABELS, Fact, metric_label
from ads_weekly_brief.report import CampaignNote, ChannelNote, Report
from ads_weekly_brief.tools import Alert, Toolbox


def ref(fact: Fact, signed: bool = True) -> str:
    display = fact.display if signed else fact.display.lstrip("+-")
    return f"{display} [{fact.id}]"


def paren(fact: Fact | None) -> str:
    return f" ({ref(fact)})" if fact else ""


def moved(fact: Fact | None, up: str = "subiu", down: str = "caiu") -> str:
    """'subiu R$ 1.234 [F7]' / 'caiu ...' / 'ficou estável', from the sign of a SQL delta."""
    if fact is None or fact.sign == 0:
        return "ficou estável"
    return f"{up if fact.sign > 0 else down} {ref(fact, signed=False)}"


class TemplateWriter:
    def __init__(self, toolbox: Toolbox):
        self.tb = toolbox
        self._funnels: dict[tuple[str | None, str | None], dict] = {}

    def _funnel(self, channel: str | None = None, campaign_id: str | None = None) -> dict:
        """Funnel breakdown, queried once per scope."""
        key = (channel, campaign_id)
        if key not in self._funnels:
            self._funnels[key] = self.tb.get_funnel_breakdown(
                channel=channel, campaign_id=campaign_id
            )
        return self._funnels[key]

    def _f(self, scope_key: str, metric: str, field: str) -> Fact | None:
        return self.tb.registry.by_key(f"{scope_key}|{metric}|{field}")

    def _need(self, scope_key: str, metric: str, field: str) -> Fact:
        fact = self._f(scope_key, metric, field)
        if fact is None:
            raise RuntimeError(f"Fato ausente: {scope_key}|{metric}|{field}")
        return fact

    # ------------------------------------------------------------------ sections

    def _summary(self, alerts: list[Alert]) -> list[str]:
        t = "total"
        spend_cur = self._need(t, "spend", "current_value")
        rev_cur = self._need(t, "conversion_value", "current_value")
        rev_delta = self._f(t, "conversion_value", "delta_pct")
        roas_cur = self._f(t, "roas", "current_value")
        roas_prev = self._f(t, "roas", "previous_value")
        cpa_cur = self._f(t, "cpa", "current_value")

        revenue = (
            f"a receita {moved(rev_delta)} para {ref(rev_cur)}"
            if rev_delta
            else f"a receita foi de {ref(rev_cur)}"
        )
        first = (
            f"O gasto total foi de {ref(spend_cur)}"
            f"{paren(self._f(t, 'spend', 'delta_pct'))} e {revenue}."
        )
        parts = []
        if roas_cur:
            parts.append(
                f"O ROAS total ficou em {ref(roas_cur)}"
                + (f" (antes, {ref(roas_prev)})" if roas_prev else "")
            )
        if cpa_cur:
            parts.append(
                f"o CPA em {ref(cpa_cur)}{paren(self._f(t, 'cpa', 'delta_pct'))}"
                if parts
                else f"O CPA ficou em {ref(cpa_cur)}"
            )
        second = (" e ".join(parts) + ".") if parts else "Não houve conversões para calcular CPA."
        if alerts:
            third = f"O principal ponto de atenção é este: {self._alert_headline(alerts[0])}."
        else:
            third = "Nenhum alerta foi disparado pelas regras em SQL nesta semana."
        return [first, second, third]

    def _channel(self, channel: str) -> ChannelNote:
        k = f"channel:{channel}"
        label = CHANNEL_LABELS.get(channel, channel)
        spend = self._need(k, "spend", "current_value")
        conv = self._need(k, "conversions", "current_value")
        rev = self._need(k, "conversion_value", "current_value")
        sentences = [
            f"No {label}, o gasto foi de {ref(spend)}{paren(self._f(k, 'spend', 'delta_pct'))}, "
            f"com {ref(conv)} conversões{paren(self._f(k, 'conversions', 'delta_pct'))} "
            f"e receita de {ref(rev)}{paren(self._f(k, 'conversion_value', 'delta_pct'))}."
        ]
        kpis = []
        for metric in ("cpa", "roas", "ctr", "cpc", "cpm"):
            cur = self._f(k, metric, "current_value")
            if cur is None:
                continue
            change = self._f(k, metric, "delta_abs" if metric == "ctr" else "delta_pct")
            kpis.append(f"{metric_label(metric)} de {ref(cur)}{paren(change)}")
        if kpis:
            sentences.append("Indicadores: " + "; ".join(kpis) + ".")
        funnel = self._funnel(channel=channel)
        driver = funnel["main_driver"]
        if driver:
            fact = self._f(k, driver, "delta_pct")
            if fact:
                sentences.append(
                    f"No funil, o componente que mais mudou foi {metric_label(driver)} ({ref(fact)})."
                )
        return ChannelNote(channel, " ".join(sentences))

    def _mover(self, row: dict) -> CampaignNote:
        cid = row["campaign_id"]
        k = f"campaign:{cid}"
        delta = self._need(k, "conversion_value", "delta_abs")
        pct = self._f(k, "conversion_value", "delta_pct")
        prev = self._need(k, "conversion_value", "previous_value")
        cur = self._need(k, "conversion_value", "current_value")
        verb = "subiu" if delta.sign > 0 else "caiu"
        sentences = [
            f"A receita {verb} {ref(delta, signed=False)}"
            + (f" ({ref(pct, signed=False)})" if pct else "")
            + f", indo de {ref(prev)} para {ref(cur)}."
        ]
        funnel = self._funnel(campaign_id=cid)
        driver = funnel["main_driver"]
        driver_fact = self._f(k, driver, "delta_pct") if driver else None
        cpa = self._f(k, "cpa", "current_value")
        extra = []
        if driver_fact:
            extra.append(
                f"O componente do funil que mais mudou foi {metric_label(driver)} ({ref(driver_fact)})"
            )
        if cpa:
            cpa_change = paren(self._f(k, "cpa", "delta_pct"))
            extra.append(
                f"o CPA ficou em {ref(cpa)}{cpa_change}"
                if extra
                else f"O CPA ficou em {ref(cpa)}{cpa_change}"
            )
        if extra:
            sentences.append("; ".join(extra) + ".")
        return CampaignNote(cid, " ".join(sentences))

    def _alert_headline(self, alert: Alert) -> str:
        f = alert.facts
        if alert.alert_type == "reconciliation_gap":
            label = CHANNEL_LABELS.get(alert.channel or "", alert.channel)
            return f"a captura server-side de {label} ficou em {ref(f['current'])}"
        if alert.alert_type == "incomplete_data":
            label = CHANNEL_LABELS.get(alert.channel or "", alert.channel)
            return f"{label} tem {ref(f['current'])} dias com dados na semana atual"
        if alert.alert_type == "cpa_spike":
            return f"o CPA de {alert.campaign_name} variou {ref(f['change_pct'])}"
        if alert.alert_type == "spend_spike":
            return f"o gasto de {alert.campaign_name} variou {ref(f['change_pct'])}"
        return f"{alert.campaign_name} gastou {ref(f['current'])} sem conversões"

    def _alert(self, alert: Alert) -> str:
        f = alert.facts
        name = alert.campaign_name
        label = CHANNEL_LABELS.get(alert.channel or "", alert.channel or "")
        if alert.alert_type == "reconciliation_gap":
            text = f"Reconciliação de conversões em {label}: a captura server-side ficou em {ref(f['current'])}"
            if "previous" in f:
                text += f", contra {ref(f['previous'])} na semana anterior"
            if alert.flags.get("dropped") and "change" in f:
                text += f", uma queda de {ref(f['change'], signed=False)}"
            if alert.flags.get("below_threshold"):
                text += f"; o limiar mínimo é {ref(f['threshold'])}"
            return (
                text + ". As conversões reportadas pela plataforma nesse canal devem ser lidas "
                "com cautela até a causa ser encontrada."
            )
        if alert.alert_type == "incomplete_data":
            return (
                f"Dados incompletos em {label}: {ref(f['current'])} dias com dados na semana atual "
                f"e {ref(f['previous'])} na anterior, de {ref(f['threshold'])} esperados. As "
                "variações desse canal podem refletir falta de dados."
            )
        if alert.alert_type == "cpa_spike":
            return (
                f"CPA em alta em {name}: {ref(f['current'])} contra {ref(f['previous'])} na semana "
                f"anterior ({ref(f['change_pct'])}), acima do limiar de alerta de {ref(f['threshold'])}."
            )
        if alert.alert_type == "spend_spike":
            return (
                f"Gasto em alta em {name}: {ref(f['current'])} contra {ref(f['previous'])} na "
                f"semana anterior ({ref(f['change_pct'])}), acima do limiar de alerta de "
                f"{ref(f['threshold'])}. Confirme se o aumento foi planejado."
            )
        return f"Gasto sem conversão em {name}: {ref(f['current'])} na semana atual, sem nenhuma conversão registrada."

    def _next_steps(self, alerts: list[Alert], movers_up: list[dict]) -> list[str]:
        steps: list[str] = []
        cpa_alerted = {a.campaign_id for a in alerts if a.alert_type == "cpa_spike"}
        spend_alerted = {a.campaign_id for a in alerts if a.alert_type == "spend_spike"}
        for alert in alerts:
            label = CHANNEL_LABELS.get(alert.channel or "", alert.channel or "")
            name = alert.campaign_name
            if alert.alert_type == "reconciliation_gap":
                steps.append(
                    f"Sugestão: auditar o tracking server-side de {label} (Pixel/CAPI e "
                    "deduplicação por event_id) antes de mudar orçamento com base nas conversões "
                    "da plataforma."
                )
            elif alert.alert_type == "incomplete_data":
                steps.append(
                    f"Sugestão: verificar a ingestão de dados de {label} e reprocessar a semana."
                )
            elif alert.alert_type == "cpa_spike":
                k = f"campaign:{alert.campaign_id}"
                driver = self._funnel(campaign_id=alert.campaign_id)["main_driver"]
                fact = self._f(k, driver, "delta_pct") if driver else None
                if driver == "cpc" and fact:
                    steps.append(
                        f"Sugestão: revisar lances, palavras-chave e concorrência em {name}, onde o "
                        f"CPC variou {ref(fact)}."
                    )
                elif driver == "cvr" and fact:
                    steps.append(
                        f"Sugestão: revisar oferta, página de destino e público de {name}, onde a "
                        f"taxa de conversão variou {ref(fact)}."
                    )
                else:
                    steps.append(
                        f"Sugestão: investigar a alta de CPA em {name} antes de ampliar o investimento."
                    )
            elif alert.alert_type == "spend_spike":
                if alert.campaign_id in cpa_alerted:
                    continue  # the CPA suggestion already covers this campaign
                steps.append(
                    f"Sugestão: confirmar se o aumento de gasto em {name} foi planejado e "
                    "acompanhar se o CPA e o ROAS da campanha se sustentam com o novo volume."
                )
            else:
                steps.append(
                    f"Sugestão: pausar ou revisar {name}, que gastou sem converter nesta semana."
                )
        # Never suggest more budget for a campaign whose spend jump is still to be confirmed.
        if movers_up and movers_up[0]["campaign_id"] not in spend_alerted:
            steps.append(
                f"Sugestão: avaliar ampliar aos poucos o orçamento de {movers_up[0]['campaign_name']}, "
                "a campanha com a maior alta de receita da semana, acompanhando o ROAS."
            )
        if not steps:
            steps.append("Sugestão: manter a alocação atual e acompanhar a próxima semana.")
        return steps[:4]

    # ---------------------------------------------------------------------- run

    def write(self) -> Report:
        top_n = self.tb.thresholds.top_n
        self.tb.get_week_overview()
        self.tb.check_conversion_reconciliation()
        self.tb.check_data_quality()
        alerts = self.tb.triggered_alerts()
        up = self.tb.rank_campaigns("conversion_value", "up", None, top_n)["campaigns"]
        down = self.tb.rank_campaigns("conversion_value", "down", None, top_n)["campaigns"]
        return Report(
            summary=self._summary(alerts),
            channels=[self._channel(ch) for ch in self.tb.channels()],
            movers_up=[self._mover(r) for r in up],
            movers_down=[self._mover(r) for r in down],
            alerts=[self._alert(a) for a in alerts],
            next_steps=self._next_steps(alerts, up),
        )
