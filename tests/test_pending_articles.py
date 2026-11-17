import os
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from services.pending_articles import PendingArticlesService
from repositories import CurrentStocksQuantityTable


class PendingArticlesTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_card_loading_keeps_database_untouched(self):
        db = MagicMock()
        factory = MagicMock(return_value=SimpleNamespace(
            get_list_of_cards_async=AsyncMock(side_effect=TimeoutError())))
        logger = MagicMock()
        await PendingArticlesService(factory, {'Вектор2':'unused'}, logger).ensure_registered(
            {'Вектор2':{2177895320}}, db)
        db.acquire.assert_not_called()
        logger.warning.assert_called_once()


@unittest.skipUnless(os.getenv('TEST_LOCAL_DATABASE') == '1', 'Opt-in local PostgreSQL integration test')
class PendingArticlesDatabaseTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import asyncpg
        from dotenv import dotenv_values
        env = dotenv_values(Path(__file__).resolve().parents[1] / '.env.local')
        self.assertEqual(env['DB_HOST'], '127.0.0.1')
        self.assertEqual(env['DB_NAME'], 'check_edits_local')
        self.conn = await asyncpg.connect(host=env['DB_HOST'], port=int(env['DB_PORT']),
            user=env['DB_USER'], password=env['DB_PASSWORD'], database=env['DB_NAME'])
        await self.conn.execute('''
            CREATE TEMP TABLE article(nm_id bigint PRIMARY KEY, account text, vendor_code text,
                local_vendor_code text, sizes jsonb, UNIQUE(account, vendor_code));
            CREATE TEMP TABLE card_data(article_id bigint PRIMARY KEY REFERENCES article(nm_id),
                chrt_id bigint, barcode text, subject_name text, length integer, width integer,
                height integer, photo_link text);
            CREATE TEMP TABLE current_stocks_quantity(article_id bigint REFERENCES article(nm_id),
                barcode text, quantity_type text, quantity integer, updated_data_time timestamp,
                UNIQUE(article_id, quantity_type, barcode));
        ''')

    async def asyncTearDown(self):
        await self.conn.close()

    async def test_register_repeat_and_conflict_preserve_stock(self):
        nm_id = 2177895320
        card = {'chrt_id':3891756296, 'barcode':'2061066662609', 'subject_name':'Test',
                'length':10, 'width':10, 'height':10, 'vendor_code':'wild1/new',
                'local_vendor_code':'wild1', 'sizes':[{'chrtID':3891756296}]}
        conn = self.conn

        class DB:
            @asynccontextmanager
            async def acquire(self):
                yield conn

        factory = MagicMock(return_value=SimpleNamespace(
            get_list_of_cards_async=AsyncMock(return_value={nm_id:card})))
        logger = MagicMock()
        service = PendingArticlesService(factory, {'Вектор2':'unused'}, logger)
        await service.ensure_registered({'Вектор2':{nm_id}}, DB())
        self.assertEqual(await conn.fetchval('SELECT chrt_id FROM card_data WHERE article_id=$1', nm_id), card['chrt_id'])
        self.assertEqual(await conn.fetchval('SELECT count(*) FROM current_stocks_quantity'), 0)
        self.assertEqual(await CurrentStocksQuantityTable(conn).update_fbs_quantity([(nm_id, 500)]), [])
        await conn.execute("INSERT INTO current_stocks_quantity(article_id,barcode,quantity_type,quantity) VALUES($1,$2,'ФБО',123)", nm_id, card['barcode'])
        await service.ensure_registered({'Вектор2':{nm_id}}, DB())
        self.assertEqual(await conn.fetchval('SELECT count(*) FROM article'), 1)
        self.assertEqual(await conn.fetchval('SELECT count(*) FROM card_data'), 1)
        self.assertEqual(await conn.fetchval('SELECT count(*) FROM current_stocks_quantity'), 2)
        self.assertEqual(await conn.fetchval("SELECT quantity FROM current_stocks_quantity WHERE quantity_type='ФБС'"), 500)
        self.assertEqual(await conn.fetchval("SELECT quantity FROM current_stocks_quantity WHERE quantity_type='ФБО'"), 123)
        await PendingArticlesService(factory, {'Старт':'unused'}, logger).ensure_registered({'Старт':{nm_id}}, DB())
        self.assertEqual(await conn.fetchval('SELECT account FROM article'), 'Вектор2')
        logger.warning.assert_called_once()

        # Repeated confirmations update the FBS row without adding duplicates.
        self.assertEqual(await CurrentStocksQuantityTable(conn).update_fbs_quantity([(nm_id, 0)]), [])
        self.assertEqual(await conn.fetchval('SELECT count(*) FROM current_stocks_quantity'), 2)
        self.assertEqual(await conn.fetchval("SELECT quantity FROM current_stocks_quantity WHERE quantity_type='ФБС'"), 0)
        self.assertEqual(await conn.fetchval("SELECT quantity FROM current_stocks_quantity WHERE quantity_type='ФБО'"), 123)
        self.assertEqual(await conn.fetchval("SELECT barcode FROM current_stocks_quantity WHERE quantity_type='ФБС'"), card['barcode'])
        self.assertIsNotNone(await conn.fetchval("SELECT updated_data_time FROM current_stocks_quantity WHERE quantity_type='ФБС'"))
        self.assertEqual(await CurrentStocksQuantityTable(conn).update_fbs_quantity([(9000000001, 7)]), [9000000001])

    async def test_standard_edit_stage_registers_new_card_before_sending_commands(self):
        await self.run_standard_edit_stage(stock_success=True)

    async def test_rejected_stock_does_not_create_fbs_row(self):
        await self.run_standard_edit_stage(stock_success=False)

    async def run_standard_edit_stage(self, stock_success):
        from article_state import ArticleState
        from domain import validate_data
        from google_sheet import GoogleSheet
        from repositories import CurrentStocksQuantityTable
        with patch('loguru.logger.add'), patch('loguru.logger.info'):
            import job_check_edits_standalone as impl
        nm, account = 2177895320, 'Вектор2'
        values = [
            ['Артикул', 'ЛК', 'Чистая прибыль 1ед.', 'Установить новую цену', 'Установить новую скидку %', 'Новый остаток'],
            [str(nm), account, '0,25', '1000', '0', '500'],
        ]
        gs = object.__new__(GoogleSheet)
        gs.sheet = SimpleNamespace(get_all_values=lambda:values)
        gs.update_rows = MagicMock()
        card = {'chrt_id':3891756296, 'barcode':'2061066662609', 'subject_name':'Test',
                'length':10, 'width':10, 'height':10, 'vendor_code':'wild1/new',
                'local_vendor_code':'wild1', 'sizes':[{'chrtID':3891756296}]}
        content = SimpleNamespace(get_list_of_cards_async=AsyncMock(return_value={nm:card}),
            get_article_states_async=AsyncMock(return_value={nm:ArticleState.ACTIVE}))
        price = SimpleNamespace(add_new_price_and_discount_async=AsyncMock(return_value={nm:None}))
        async def send_stocks(**kwargs):
            self.assertEqual(await self.conn.fetchval('SELECT count(*) FROM current_stocks_quantity'), 0)
            stock = {'chrtId':card['chrt_id'], 'amount':500}
            return {'successful':[stock] if stock_success else [],
                    'failed':[] if stock_success else [stock]}

        stocks = SimpleNamespace(edit_amount_from_warehouses_async=AsyncMock(side_effect=send_stocks))
        factory = SimpleNamespace(account_concurrency=None, ListOfCardsContent=lambda **kw:content,
            ListOfGoodsPricesAndDiscounts=lambda **kw:price,
            WarehouseMarketplaceWB=lambda **kw:SimpleNamespace(get_account_warehouse_async=AsyncMock(return_value=[{'id':1}])),
            LeftoversMarketplace=lambda **kw:stocks)
        service = object.__new__(impl.ServiceGoogleSheet)
        service.add_new_data_from_table = AsyncMock(return_value={str(nm):{'Артикул':nm, 'account':account}})
        conn = self.conn

        class DB:
            @asynccontextmanager
            async def acquire(self):
                yield conn

            async def fetch(self, query, *args):
                return await conn.fetch(query, *args)

        with (
            patch.object(impl, 'ServiceGoogleSheet', return_value=service) as service_class,
            patch.object(impl, 'gs_connection', return_value=gs),
            patch.object(impl, 'get_wb_tokens', return_value={account:'unused'}),
            patch.object(impl, 'WB_API_FACTORY', factory, create=True),
            patch.object(impl, 'validate_data', validate_data),
            patch.object(impl, 'CurrentStocksQuantityTable', CurrentStocksQuantityTable, create=True),
            patch.object(impl, 'logger', MagicMock()) as logger,
            patch.object(impl.settings, 'FBS_STOCKS_DISABLED_ACCOUNTS', ''),
            patch.object(impl.asyncio, 'sleep', new_callable=AsyncMock),
        ):
            service_class.check_status.return_value = {'ВКЛ - 1 /ВЫКЛ - 0':1,
                'Остаток':1, 'Цены/Скидки':1, 'Габариты':0, 'Отрицательная \nЧП':0}
            result = await impl.check_edits_columns(DB())
        self.assertEqual(result, {account:{str(nm)}}, logger.mock_calls)
        price.add_new_price_and_discount_async.assert_awaited_once_with([
            {'nmID':nm, 'price':1000, 'discount':0}])
        stocks.edit_amount_from_warehouses_async.assert_awaited_once_with(
            warehouse_id=1, edit_barcodes_list=[{'chrtId':card['chrt_id'], 'amount':500}])
        if stock_success:
            self.assertEqual(await conn.fetchval("SELECT quantity FROM current_stocks_quantity WHERE article_id=$1", nm), 500)
        else:
            self.assertEqual(await conn.fetchval('SELECT count(*) FROM current_stocks_quantity'), 0)
        self.assertEqual(gs.update_rows.call_args.kwargs['edit_column_clean']['price_discount'], {nm})
        self.assertEqual(gs.update_rows.call_args.kwargs['edit_column_clean']['qty'], {nm} if stock_success else set())
