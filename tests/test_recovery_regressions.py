import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from services.card_actualization import CardActualizationService
from wb_api import CommissionTariffs


class RecoveryRegressionTest(unittest.IsolatedAsyncioTestCase):
    async def test_prices_from_wb_reach_database_model(self):
        cards = SimpleNamespace(get_list_of_cards_async=AsyncMock(return_value={1: {
            "local_vendor_code": "wild1", "vendor_code": "wild1/test", "subject_name": "Test",
            "length": 10, "width": 10, "height": 10,
        }}))
        prices = SimpleNamespace(get_log_for_nm_ids_async=AsyncMock(return_value={1: {
            "Цена на WB без скидки": 1000, "Скидка %": 20,
        }}))
        tariffs = SimpleNamespace(
            get_tariffs_box_from_marketplace_async=AsyncMock(return_value={"boxDeliveryBase": "50", "boxDeliveryLiter": "10"}),
            get_commission_on_subject_async=AsyncMock(return_value={"Test": 15}),
        )
        factory = SimpleNamespace(ListOfCardsContent=lambda **kw: cards,
            ListOfGoodsPricesAndDiscounts=lambda **kw: prices, CommissionTariffs=lambda **kw: tariffs)
        service = CardActualizationService(None, factory, MagicMock())
        data = await service.get_actually_data_by_account("Account", "unused", [1])
        self.assertEqual(data[1]["price"], 1000)
        self.assertEqual(data[1]["discount"], 20)
        self.assertEqual(data[1]["logistic_from_wb_wh_to_opp"], 50)

    async def test_current_fbs_tariffs_use_marketplace_fields(self):
        response = SimpleNamespace(json=AsyncMock(return_value={"response": {"data": {"warehouseList": [
            {"warehouseName": "Склад WB РФ", "boxDeliveryBase": "wrong", "boxDeliveryLiter": "wrong"},
            {"warehouseName": "Свой склад РФ", "boxDeliveryBase": "-", "boxDeliveryLiter": "-",
             "boxDeliveryMarketplaceBase": "78,2", "boxDeliveryMarketplaceLiter": "23,8"},
        ]}}}))
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=response)
        context.__aexit__ = AsyncMock(return_value=False)
        client = CommissionTariffs("unused", session=SimpleNamespace(get=MagicMock(return_value=context)))
        self.assertEqual(await client.get_tariffs_box_from_marketplace_async(),
                         {"boxDeliveryBase": "78,2", "boxDeliveryLiter": "23,8"})
