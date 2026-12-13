"""Retired example adapters for historical execution and evidence regression tests."""
import base64
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from agentos.store import Row
from agentos.worker_plugins import WorkerPlugins

REPOSITORY = r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+"


@dataclass(frozen=True)
class WeatherObservation:
    receipt: int
    query: str
    result: Row
    member_reply: str = ""
    run_id: str = ""


def repository_id(value: str) -> str:
    repo = value.strip().rstrip("/")
    if "://" in repo:
        address = urlsplit(repo)
        if address.scheme != "https" or address.netloc.lower() != "github.com":
            raise ValueError("invalid_repository")
        repo = address.path.strip("/")
    repo = repo.removesuffix(".git")
    if not re.fullmatch(REPOSITORY, repo) or repo.split("/")[1] in (".", ".."):
        raise ValueError("invalid_repository")
    return repo.lower()


def weather_location(value: str) -> tuple[str, str]:
    city, _, region = value.replace("，", ",").partition(",")
    return city.strip(), region.strip()

TOOL_PARAMS = {
    "weather": (
        "city",
        (
            "Look up current weather using the user's city name, including Chinese names. "
            "If a country is needed to distinguish places, append its country code after a comma. "
            "Query each requested city and report the observed city, time, units and conditions."
        ),
    ),
    "github_readme": (
        "repo",
        (
            "Read the README of the specified public GitHub repository by owner/repository or URL. "
            "Cite the README URL for claims from it. Verify commands against the recorded text. "
            "A truncated receipt supports only claims about its excerpt. Use a requested saved "
            "snapshot for follow-ups and refresh when requested."
        ),
    ),
}


class Adapter:
    def __init__(self, http: httpx.AsyncClient, plugins: WorkerPlugins | None = None):
        self.http = http
        self.plugins = plugins

    async def get(self, url: str, params: Row | None = None) -> Row:
        response = await self.http.get(
            url,
            params=params,
            headers={"User-Agent": "AgentOS-Workspace", "Accept": "application/json"},
        )
        response.raise_for_status()
        data: Row = response.json()
        return data

    async def call(self, name: str, args: Row) -> object:
        if name == "github_readme":
            repo = repository_id(str(args.get("repo", "")))
            readme = await self.get(f"https://api.github.com/repos/{repo}/readme")
            content = base64.b64decode(readme["content"])
            return {
                "repository": repo,
                "source": readme["html_url"],
                "text": content.decode("utf-8", "replace"),
                "truncated": readme.get("size", 0) > len(content),
            }
        if name != "weather":
            if self.plugins and name in self.plugins.definitions:
                return await self.plugins.call(name, args)
            raise ValueError("invalid_tool")
        result, _ = await self.weather(str(args.get("city", "")), [])
        return result

    async def weather(
        self, query: str, observations: list[WeatherObservation]
    ) -> tuple[Row, int | None]:
        """Return the weather result and its original receipt when reusing a forecast."""
        city, region = weather_location(query)
        if not city or len(city) > 120:
            raise ValueError("invalid_city")
        language = "zh" if re.search(r"[\u3400-\u9fff]", city) else "en"
        geo = await self.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            {"name": city, "count": 8, "language": language},
        )
        places: list[Row] = geo.get("results", [])
        if region:
            place_region = region.casefold()
            places = [
                p
                for p in places
                if place_region
                in [str(p.get(k, "")).casefold() for k in ("country", "country_code", "admin1")]
            ]
        if not places:
            return {"choices": [], "requested": city}, None
        places.sort(key=lambda p: p.get("population", 0), reverse=True)
        if len(places) > 1 and places[0].get("population", 0) <= 10 * places[1].get(
            "population", 0
        ):
            return {
                "choices": [
                    {k: p.get(k) for k in ("name", "admin1", "country")} for p in places[:5]
                ]
            }, None
        place = places[0]
        place_id = place.get("id")
        if place_id is not None:
            for observation in observations:
                if observation.result.get("place_id") == place_id:
                    return observation.result, observation.receipt
        result = await self.get(
            "https://api.open-meteo.com/v1/forecast",
            {
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "current": "temperature_2m,weather_code",
                "timezone": "auto",
            },
        )
        return {
            "city": place["name"],
            "place_id": place_id,
            "country": place.get("country"),
            "country_code": place.get("country_code"),
            "current": result["current"],
            "units": result.get("current_units", {}),
            "timezone": result.get("timezone"),
            "source": "https://open-meteo.com/",
        }, None
