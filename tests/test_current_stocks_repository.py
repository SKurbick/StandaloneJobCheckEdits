import unittest

from repositories import CurrentStocksQuantityTable


class FakeDB:
    def __init__(self):
        self.query = None
        self.args = None
        self.rows = []

    async def fetch(self, query, *args):
        self.query = query
        self.args = args
        return self.rows


class CurrentStocksQuantityTableTest(unittest.IsolatedAsyncioTestCase):
    async def test_update_fbs_quantity_saves_confirmed_quantity_for_fbs(self):
        db = FakeDB()
        db.rows = [{"article_id": 767130070}]

        missing = await CurrentStocksQuantityTable(db).update_fbs_quantity([(767130070, 0)])

        self.assertEqual(db.args, ([767130070], [0]))
        self.assertEqual(missing, [])
        self.assertIn("INSERT INTO current_stocks_quantity", db.query)
        self.assertIn("stocks.article_id = updates.article_id", db.query)
        self.assertIn("'ФБС'", db.query)
        self.assertIn("SET quantity = updates.quantity", db.query)

    async def test_update_fbs_quantity_returns_articles_that_were_not_found(self):
        db = FakeDB()
        db.rows = [{"article_id": 111}]

        missing = await CurrentStocksQuantityTable(db).update_fbs_quantity(
            [(111, 5), (222, 10)]
        )

        self.assertEqual(missing, [222])

    async def test_update_fbs_quantity_accepts_article_ids_above_int32(self):
        db = FakeDB()
        article_ids = [1515804580, 2177895320]
        db.rows = [{"article_id": article_id} for article_id in article_ids]

        missing = await CurrentStocksQuantityTable(db).update_fbs_quantity(
            [(article_ids[0], 0), (article_ids[1], 500)]
        )

        self.assertEqual(db.args, (article_ids, [0, 500]))
        self.assertIn("$1::bigint[]", db.query)
        self.assertEqual(missing, [])
