"""Provedores de dados para o coletor web do EPC-IA.

Há dois modos:

* OpenAIWebFootballProvider: automatiza a pesquisa com Responses API + web_search.
* JsonFootballProvider: importa um JSON já validado, útil para testes sem API key.
"""

import json
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, List, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from src.utils.web_football_models import FixtureBatch, WebFixture


@dataclass
class RetrievedBatch:
    data: FixtureBatch
    consulted_urls: List[str]


def _valid_http_urls(urls: Iterable[str]) -> List[str]:
    result: List[str] = []
    seen = set()

    for raw in urls:
        if not raw or not isinstance(raw, str):
            continue
        value = raw.strip()
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        normalized = value.rstrip("/")
        if normalized not in seen:
            seen.add(normalized)
            result.append(value)

    return result


class OpenAIWebFootballProvider:
    """Pesquisa partidas na web e devolve objetos Pydantic estritos."""

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
    ):
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError(
                "Pacote openai ausente. Execute: pip install -U openai"
            ) from exc

        resolved_key = api_key or os.getenv("OPENAI_API_KEY")
        if not resolved_key:
            raise RuntimeError(
                "OPENAI_API_KEY não configurada. "
                "Use --provider json para importar dados sem chamar a API."
            )

        self.client = OpenAI(api_key=resolved_key)
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-5.6")
        self.reasoning_effort = reasoning_effort or os.getenv(
            "OPENAI_REASONING_EFFORT", "low"
        )

    @staticmethod
    def _extract_consulted_urls(response) -> List[str]:
        try:
            payload = response.model_dump()
        except AttributeError:
            return []

        urls: List[str] = []
        for item in payload.get("output", []):
            if item.get("type") != "web_search_call":
                continue
            action = item.get("action") or {}
            for source in action.get("sources") or []:
                if isinstance(source, dict) and source.get("url"):
                    urls.append(source["url"])
        return _valid_http_urls(urls)

    def _search(self, prompt: str) -> RetrievedBatch:
        response = self.client.responses.parse(
            model=self.model,
            reasoning={"effort": self.reasoning_effort},
            tools=[{"type": "web_search"}],
            tool_choice="required",
            include=["web_search_call.action.sources"],
            input=[
                {
                    "role": "system",
                    "content": (
                        "Você é um coletor verificável de dados de futebol. "
                        "Pesquise a web em tempo real. Nunca complete números por "
                        "memória ou estimativa. Quando um campo não estiver "
                        "confirmado, devolva null. Não confunda finalizações totais "
                        "com finalizações no gol. Use horário ISO 8601 com offset. "
                        "Para resultados e estatísticas, compare pelo menos duas "
                        "fontes independentes. Inclua em source_urls somente URLs "
                        "que você realmente consultou."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            text_format=FixtureBatch,
        )

        parsed = response.output_parsed
        if parsed is None:
            raise RuntimeError("A busca terminou sem uma saída estruturada válida.")

        consulted = self._extract_consulted_urls(response)
        return RetrievedBatch(data=parsed, consulted_urls=consulted)

    def discover_date(
        self,
        target_date: date,
        timezone_name: str,
        competition_names: Iterable[str],
    ) -> RetrievedBatch:
        competitions = "\n".join(f"- {name}" for name in competition_names)
        prompt = f"""
Pesquise os jogos de futebol da data exata {target_date.isoformat()}, considerando
o fuso {timezone_name}, somente nas competições permitidas abaixo.

Competições permitidas:
{competitions}

Cada linha da lista usa o formato "competition_name | competition_country".
Preencha esses dois campos separadamente e exatamente com os textos da lista.
Retorne cada partida uma única vez. Para partidas futuras, use status NS e deixe
gols e estatísticas como null. Para partidas encerradas, confirme o placar e use
FT, AET ou PEN. Nesta etapa, priorize calendário, horário e placar; as
estatísticas detalhadas serão coletadas separadamente. Não inclua amistosos ou
outras competições fora da lista.
"""
        return self._search(prompt)

    def enrich_fixture(
        self,
        fixture: WebFixture,
        timezone_name: str,
    ) -> RetrievedBatch:
        prompt = f"""
Pesquise e confira a súmula estatística desta partida específica:

- competição: {fixture.competition_name}
- mandante: {fixture.home_team.name}
- visitante: {fixture.away_team.name}
- início conhecido: {fixture.kickoff_at}
- fuso de referência: {timezone_name}

Retorne exatamente uma partida. Confirme data, placar e status. Preencha, para
cada equipe, apenas estatísticas publicadas: finalizações totais, no gol, para
fora, bloqueadas, dentro/fora da área, posse, escanteios, faltas, cartões
amarelos/vermelhos, defesas, passes, precisão, xG, ataques perigosos e
assistências. Use null para métricas não encontradas. Compare no mínimo duas
fontes independentes; se houver divergência não resolvida, reduza confidence e
descreva-a em warnings.
"""
        return self._search(prompt)


class JsonFootballProvider:
    """Lê o mesmo contrato estruturado de um arquivo local."""

    def __init__(self, path: str):
        source_path = Path(path)
        if not source_path.exists():
            raise RuntimeError(f"Arquivo JSON não encontrado: {source_path}")

        with source_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)

        if isinstance(payload, list):
            payload = {"fixtures": payload, "warnings": []}

        if hasattr(FixtureBatch, "model_validate"):
            self.batch = FixtureBatch.model_validate(payload)
        else:
            self.batch = FixtureBatch.parse_obj(payload)

    @staticmethod
    def _fixture_date(
        fixture: WebFixture,
        timezone_name: str,
    ) -> Optional[date]:
        try:
            value = datetime.fromisoformat(
                fixture.kickoff_at.replace("Z", "+00:00")
            )
            if value.tzinfo is None:
                value = value.replace(tzinfo=ZoneInfo(timezone_name))
            return value.astimezone(ZoneInfo(timezone_name)).date()
        except ValueError:
            return None

    def discover_date(
        self,
        target_date: date,
        timezone_name: str,
        competition_names: Iterable[str],
    ) -> RetrievedBatch:
        allowed = {item.split(" | ", 1)[0] for item in competition_names}
        fixtures = [
            fixture
            for fixture in self.batch.fixtures
            if self._fixture_date(fixture, timezone_name) == target_date
            and fixture.competition_name in allowed
        ]
        urls = _valid_http_urls(
            url
            for fixture in fixtures
            for url in fixture.source_urls
        )
        return RetrievedBatch(
            data=FixtureBatch(fixtures=fixtures, warnings=self.batch.warnings),
            consulted_urls=urls,
        )

    def enrich_fixture(
        self,
        fixture: WebFixture,
        timezone_name: str,
    ) -> RetrievedBatch:
        del timezone_name
        matches = [
            item
            for item in self.batch.fixtures
            if item.home_team.name == fixture.home_team.name
            and item.away_team.name == fixture.away_team.name
            and item.kickoff_at == fixture.kickoff_at
        ]
        urls = _valid_http_urls(
            url
            for item in matches
            for url in item.source_urls
        )
        return RetrievedBatch(
            data=FixtureBatch(fixtures=matches, warnings=[]),
            consulted_urls=urls,
        )
