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
    async def test_update_fbs_quantity_updates_only_existing_article_and_type(self):
        db = FakeDB()
        db.rows = [{"article_id": 767130070}]

        missing = await CurrentStocksQuantityTable(db).update_fbs_quantity([(767130070, 0)])

        self.assertEqual(db.args, ([767130070], [0]))
        self.assertEqual(missing, [])
        self.assertNotIn("INSERT", db.query)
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
