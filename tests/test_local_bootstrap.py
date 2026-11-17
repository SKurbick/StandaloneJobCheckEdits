import unittest
from unittest.mock import AsyncMock

from scripts.bootstrap_local_wb import CONTENT, PRICES, ReadOnlyWB


class BootstrapReadTest(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_reads_all_pages_without_restricting_to_sheet_articles(self):
        client = ReadOnlyWB(None, "unused")
        client.request = AsyncMock(side_effect=[
            {"cards": [{"nmID": n} for n in range(100)],
             "cursor": {"total": 100, "nmID": 99, "updatedAt": "next"}},
            {"cards": [{"nmID": 101}], "cursor": {"total": 1}},
        ])
        result = await client.catalog()
        self.assertEqual(len(result), 101)
        self.assertEqual(client.request.call_args_list[1].kwargs["json"]["settings"]["cursor"],
                         {"limit": 100, "nmID": 99, "updatedAt": "next"})

    async def test_catalog_repeated_cursor_fails_instead_of_silently_truncating(self):
        client = ReadOnlyWB(None, "unused")
        client.request = AsyncMock(return_value={"cards": [{"nmID": 1}],
            "cursor": {"total": 100, "nmID": 1, "updatedAt": "same"}})
        with self.assertRaisesRegex(RuntimeError, "did not advance"):
            await client.catalog()

    async def test_loader_rejects_write_endpoints(self):
        client = ReadOnlyWB(None, "unused")
        for method, url in (("POST", PRICES), ("PUT", CONTENT),
                            ("POST", "https://content-api.wildberries.ru/content/v2/cards/update")):
            with self.subTest(method=method, url=url), self.assertRaises(ValueError):
                await client.request(method, url)
