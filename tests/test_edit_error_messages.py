import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from article_state import ArticleState


class EditErrorMessagesTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        if any(importlib.util.find_spec(name) is None for name in ("aiohttp", "asyncpg", "gspread", "pandas", "loguru", "dotenv")):
            raise unittest.SkipTest("Edit workflow tests require standalone dependencies")
        with patch("loguru.logger.add"), patch("loguru.logger.info"):
            import job_check_edits_standalone
        cls.impl = job_check_edits_standalone

    def setUp(self):
        logger_patch = patch.object(self.impl, "logger", MagicMock())
        logger_patch.start()
        self.addCleanup(logger_patch.stop)

    async def run_edit(self, state, upload_error=None, with_qty=False):
        account = "Вектор2"
        state_client = SimpleNamespace(
            get_article_states_async=AsyncMock(return_value={202: state}),
            check_failure_reason="cards/list: HTTP 429: превышен лимит запросов WB; попытка 3/3",
        )
        price_client = SimpleNamespace(
            add_new_price_and_discount_async=AsyncMock(return_value={202: upload_error}),
        )
        factory = MagicMock(account_concurrency=None)
        factory.ListOfCardsContent.return_value = state_client
        factory.ListOfGoodsPricesAndDiscounts.return_value = price_client
        stocks_client = SimpleNamespace(edit_amount_from_warehouses_async=AsyncMock())
        factory.LeftoversMarketplace.return_value = stocks_client
        service = object.__new__(self.impl.ServiceGoogleSheet)
        service.add_new_data_from_table = AsyncMock(return_value={"202": {"Артикул": 202, "account": account}})
        edits = {
            "requested_edits": {account: {202: {"discount"}}},
            "requested_values": {account: {202: {'discount':'43'}}},
            "nm_ids_edit_data": {account: {"202": {}}},
            "qty_edit_data": {},
        }
        if with_qty:
            edits['qty_edit_data'][account] = {'stocks':[{'chrtId':303, 'amount':500}], 'nm_ids':[202]}

        async def validate(db_data, active_data):
            return {202: {"price_discount": {"discount": 43}, "net_profit": 100}} if active_data else {}

        with (
            patch.object(self.impl.ServiceGoogleSheet, "check_status", return_value={
                "Отрицательная \nЧП": 0, "Цены/Скидки": 1, "Остаток": int(with_qty),
            }),
            patch.object(self.impl, "get_wb_tokens", return_value={account: "dummy"}),
            patch.object(self.impl, "WB_API_FACTORY", factory, create=True),
            patch.object(self.impl, "validate_data", side_effect=validate),
            patch.object(self.impl.asyncio, "sleep", new_callable=AsyncMock),
        ):
            result = await service.change_cards_and_tables_data({}, edits)
        return result, price_client, service

    async def test_failed_price_command_does_not_clear_or_send_stock_command(self):
        (rows, clean, messages), prices, service = await self.run_edit(
            ArticleState.ACTIVE, 'TimeoutError', with_qty=True)
        self.assertFalse(rows)
        self.assertFalse(clean['price_discount'])
        self.assertFalse(clean['qty'])
        self.assertTrue(all(not values for values in messages.values()))
        service.add_new_data_from_table.assert_not_awaited()

    async def test_precheck_failure_allows_next_attempt(self):
        (rows, clean, messages), _, _ = await self.run_edit(ArticleState.CHECK_FAILED)
        self.assertFalse(rows)
        self.assertFalse(clean['price_discount'])
        self.assertTrue(all(not values for values in messages.values()))
        (_, clean, _), prices, _ = await self.run_edit(ArticleState.ACTIVE)
        self.assertEqual(clean['price_discount'], {202})
        prices.add_new_price_and_discount_async.assert_awaited_once()

    async def test_precheck_failure_preserves_numeric_requests_for_retry(self):
        (rows, clean, messages), prices, service = await self.run_edit(ArticleState.CHECK_FAILED)
        self.assertFalse(messages['discount'])
        self.assertFalse(messages['price'])
        self.assertFalse(clean["price_discount"])
        self.assertFalse(rows)
        prices.add_new_price_and_discount_async.assert_not_awaited()
        service.add_new_data_from_table.assert_not_awaited()

    async def test_trash_and_not_found_return_message_with_original_value(self):
        for state in (ArticleState.IN_TRASH, ArticleState.NOT_FOUND):
            with self.subTest(state=state):
                (rows, clean, messages), prices, service = await self.run_edit(state)
                self.assertTrue(rows)
                self.assertTrue(all(not ids for ids in clean.values()))
                self.assertEqual(messages['discount'][("Вектор2", "202")]['value'], '43')
                self.assertIn('НЕ ВЫПОЛНЕНО', messages['discount'][("Вектор2", "202")]['message'])
                prices.add_new_price_and_discount_async.assert_not_awaited()
                service.add_new_data_from_table.assert_not_awaited()

    async def test_upload_failure_preserves_numeric_requests_for_retry(self):
        failure = "НЕ ПОДТВЕРЖДЕНО WB: цена/скидка; HTTP 403: доступ запрещён"
        (rows, clean, messages), prices, service = await self.run_edit(ArticleState.ACTIVE, failure)
        self.assertFalse(messages["discount"])
        self.assertFalse(messages["price"])
        self.assertFalse(clean["price_discount"])
        self.assertFalse(rows)
        prices.add_new_price_and_discount_async.assert_awaited_once()
        service.add_new_data_from_table.assert_not_awaited()

    async def test_accepted_upload_cleans_edit_field(self):
        (_, clean, messages), prices, service = await self.run_edit(ArticleState.ACTIVE)
        self.assertEqual(clean["price_discount"], {202})
        self.assertFalse(messages["discount"])
        prices.add_new_price_and_discount_async.assert_awaited_once()
        service.add_new_data_from_table.assert_awaited_once()
