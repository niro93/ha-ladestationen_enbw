"""Offline checks for EnBW responses and shared rate limits."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, AsyncMock

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "ladestationen_enbw"
sys.path.insert(0, str(PACKAGE))
try:
    import aiohttp
except ModuleNotFoundError:
    from types import SimpleNamespace
    sys.modules["aiohttp"] = SimpleNamespace(ClientError=OSError)

from api import EnbwApi, EnbwAuthError, EnbwApiError, EnbwRateLimit, RequestGate, retry_delay
from helpers import index_points, station_model


def point(*types, evse="A"):
    return {"evseId": evse, "status": "AVAILABLE",
            "connectors": [{"chargePlugTypeGroup": kind} for kind in types]}


class StationTest(unittest.TestCase):
    def test_ac(self):
        groups = index_points({"chargePoints": [point("Type 2")]})
        self.assertEqual(station_model(groups), "AC-Ladesäule")

    def test_mixed(self):
        for kind in ("CCS", "CHAdeMO"):
            groups = index_points({"chargePoints": [point(kind, kind, "TYPE2")]})
            self.assertEqual(station_model(groups), "DC-Ladesäule")
            self.assertEqual(len(groups[kind.upper()]), 1)

    def test_incomplete(self):
        for value in (None, [], [None], [point()], [point("CCS"), point("CCS")]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                index_points({"chargePoints": value})

    def test_documents(self):
        for path in [ROOT / "hacs.json", *PACKAGE.rglob("*.json")]:
            json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((PACKAGE / "strings.json").read_bytes(),
                         (PACKAGE / "translations/de.json").read_bytes())

    def test_retry_after(self):
        self.assertEqual(retry_delay("120"), 120)
        self.assertEqual(retry_delay("bad"), 300)
        self.assertEqual(retry_delay("Wed, 21 Oct 2015 07:28:00 GMT"), 1)


class ApiTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = MagicMock()
        self.response = AsyncMock()
        self.session.get.return_value.__aenter__.return_value = self.response
        self.gate = RequestGate()
        self.api = EnbwApi(self.session, "example", self.gate)

    async def test_shared_delay(self):
        self.response.status = 429
        self.response.headers = {"Retry-After": "120"}
        other = EnbwApi(self.session, "example", self.gate)
        for client in (self.api, other):
            with self.assertRaises(EnbwRateLimit):
                await client.station("1")
        self.session.get.assert_called_once()

    async def test_auth(self):
        self.response.status = 403
        with self.assertRaises(EnbwAuthError):
            await self.api.station("1")

    async def test_server_error(self):
        self.response.status = 503
        with self.assertRaisesRegex(EnbwApiError, "503"):
            await self.api.station("1")

    async def test_timeout(self):
        self.session.get.side_effect = TimeoutError
        with self.assertRaises(EnbwApiError):
            await self.api.station("1")
