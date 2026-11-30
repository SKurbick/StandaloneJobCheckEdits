import importlib.util
import unittest
from unittest.mock import MagicMock, patch
from article_state import ARTICLE_STATE_MESSAGES, ArticleState


class FakeSheet:
    def __init__(self, values):
        self._values = values

    def get_all_values(self):
        return self._values


class GoogleSheetHelpersTest(unittest.IsolatedAsyncioTestCase):
    def test_barcode_keeps_leading_zero_with_user_entered_image_formula(self):
        gs = object.__new__(self.GoogleSheet)
        gs.sheet = MagicMock()
        headers = ['Артикул', 'Баркод', 'Фото']
        gs.sheet.row_values.return_value = headers
        gs.sheet.get_all_values.return_value = [headers, [123, 'old', 'old']]
        formula = '=IMAGE("https://example.com/a.jpg")'
        gs.insert_wild_data_correct({'123': {'Баркод': '04610618770026', 'Фото': formula}},
                                    sheet_header='артикул')
        gs.sheet.update.assert_called_once_with('B2:C2', [["'04610618770026", formula]],
                                                value_input_option='USER_ENTERED')

    def test_groups_wild_and_photo_with_other_nonadjacent_columns(self):
        headers = ['Артикул', 'ЛК', 'wild', 'Фото', 'Название', 'Цена']
        old_photo = '=IMAGE("https://example.com/old.jpg")'
        new_photo = '=IMAGE("https://example.com/new.jpg")'
        gs = object.__new__(self.GoogleSheet)
        gs.sheet = MagicMock()
        gs.sheet.row_values.return_value = headers
        gs.sheet.get_all_values.return_value = [
            headers,
            [123, 'ЛК', 'old', old_photo, '=A2', 100],
            [456, 'ЛК', 'keep', old_photo, '=A3', 200],
            [789, 'ЛК', 'partial', old_photo, '=A4', 300],
        ]
        gs.insert_wild_data_correct({
            '123': {'wild': 'new', 'Фото': new_photo, 'Цена': 150},
            '789': {'wild': 'updated'},
        }, sheet_header='артикул')
        gs.sheet.get_all_values.assert_called_once_with(value_render_option='FORMULA')
        calls = gs.sheet.update.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].args, ('C2:D4', [
            ['new', new_photo], ['keep', old_photo], ['updated', old_photo],
        ]))
        self.assertEqual(calls[1].args, ('F2:F4', [[150], [200], [300]]))
        self.assertTrue(all(call.kwargs == {'value_input_option': 'USER_ENTERED'} for call in calls))

    def test_exact_article_header_wins_over_photo_link_header(self):
        gs = object.__new__(self.GoogleSheet)
        gs.sheet = MagicMock()
        headers = ['Артикул', 'Фото', 'ссылка на фото артикула']
        gs.sheet.row_values.return_value = headers
        gs.sheet.get_all_values.return_value = [headers, [123, 'old', 'url']]
        gs.insert_wild_data_correct({'123': {'Фото': 'new'}}, sheet_header='артикул')
        gs.sheet.update.assert_called_once_with('B2:B2', [['new']], value_input_option='USER_ENTERED')

    def test_missing_photo_header_does_not_create_a_column(self):
        gs = object.__new__(self.GoogleSheet)
        gs.sheet = MagicMock()
        gs.sheet.row_values.return_value = ['Артикул', 'wild']
        gs.insert_wild_data_correct({'123': {'Фото': '=IMAGE("https://example.com/a.jpg")'}},
                                    sheet_header='артикул')
        gs.sheet.update.assert_not_called()

    def test_permanent_messages_include_each_original_value(self):
        headers = ['Артикул', 'ЛК', 'Установить новую цену', 'Установить новую скидку %', 'Новый остаток']
        original = {'price':'1000', 'discount':'0', 'qty':'500'}

        class RecordsSheet:
            def get_all_records(self, **kwargs):
                return [dict(zip(headers, [123, 'Вектор2', '1000', '0', '500']))]

        for state in (ArticleState.IN_TRASH, ArticleState.NOT_FOUND):
            with self.subTest(state=state):
                gs = object.__new__(self.GoogleSheet)
                gs.sheet = RecordsSheet()
                reason = ARTICLE_STATE_MESSAGES[state]
                with patch('google_sheet.safe_batch_update') as write:
                    gs.update_rows({'123':{'Артикул':123, 'account':'Вектор2'}},
                        edit_column_messages={field:{('Вектор2','123'):{'message':reason, 'value':value}}
                                              for field,value in original.items()})
                messages = {u['range']:u['values'][0][0] for u in write.call_args.kwargs['updates']}
                self.assertEqual(messages['C2'], reason + '; было: 1000')
                self.assertEqual(messages['D2'], reason + '; было: 0')
                self.assertEqual(messages['E2'], reason + '; было: 500')

    def test_permanent_message_does_not_replace_newer_command(self):
        class RecordsSheet:
            def get_all_records(self, **kwargs):
                return [{'Артикул':123, 'ЛК':'Вектор2', 'Новый остаток':'600'}]

        gs = object.__new__(self.GoogleSheet)
        gs.sheet = RecordsSheet()
        with patch('google_sheet.safe_batch_update') as write:
            gs.update_rows({'123':{'Артикул':123, 'account':'Вектор2'}},
                edit_column_messages={'qty':{('Вектор2','123'):{
                    'message':ARTICLE_STATE_MESSAGES[ArticleState.NOT_FOUND], 'value':'500'}}})
        self.assertFalse(any(u['range'] == 'C2' for u in write.call_args.kwargs['updates']))

    async def test_diagnostics_cannot_replace_numeric_commands_and_next_read_sees_them(self):
        headers = ['Артикул', 'ЛК', 'Цена на WB без скидки', 'Скидка %',
                   'Установить новую цену', 'Установить новую скидку %', 'Новый остаток',
                   'ФБС', 'Чистая прибыль 1ед.']
        values = [headers, ['123', 'Вектор2', '900', '10', '1000', '0', '0', '500', '12,50']]

        class RecordsSheet(FakeSheet):
            def get_all_records(self, **kwargs):
                row = dict(zip(headers, self._values[1]))
                row['Артикул'] = int(row['Артикул'])
                return [row]

        gs = object.__new__(self.GoogleSheet)
        gs.sheet = RecordsSheet(values)
        error = 'ВРЕМЕННАЯ ОШИБКА: WB HTTP 429'
        with patch('google_sheet.safe_batch_update') as write:
            gs.update_rows({'123': {
                'Артикул':123, 'account':'Вектор2', 'ФБС':500,
                'Установить новую цену':error, 'Установить новую скидку %':error,
                'Новый остаток':error,
            }}, edit_column_clean={'price_discount':set(), 'qty':set()},
                edit_column_messages={field:{('Вектор2', '123'):error} for field in ('price', 'discount', 'qty')})
        updates = write.call_args.kwargs['updates']
        self.assertFalse(any(u['range'] in {'E2', 'F2', 'G2'} for u in updates))
        self.assertFalse(any(u['values'] == [[error]] for u in updates))
        edits = await gs.get_edit_data({'123':{'vendor_code':'wild123'}},
            {'Цены/Скидки':1, 'Остаток':1}, {123:999})
        self.assertEqual(edits['nm_ids_edit_data']['Вектор2']['123']['price_discount'], {
            'Установить новую цену':'1000', 'Установить новую скидку %':'0'})
        self.assertEqual(edits['qty_edit_data']['Вектор2']['stocks'], [{'chrtId':999, 'amount':0}])

    def test_fractional_profit_allows_edit_but_empty_profit_does_not(self):
        for profit, allowed in [('12,50', True), ('-0.25', True), ('1\u00a0234,56 ₽', True), ('', False)]:
            row = {'Чистая прибыль 1ед.': profit, 'Установить новую цену': '100',
                   'Установить новую скидку %': '50'}
            result = self.GoogleSheet.get_article_dict({'Цены/Скидки': 1}, row, {'vendor_code': 'wild1'})
            self.assertEqual('price_discount' in result, allowed)

    def test_discovers_only_pending_unknown_cards_and_missing_chrt_ids(self):
        gs = object.__new__(self.GoogleSheet)
        gs.sheet = FakeSheet([
            ['Артикул', 'ЛК', 'Установить новую цену', 'Установить новую скидку %', 'Новый остаток'],
            ['2177895320', ' ВЕКТОР2 ', '100', '50', '500'],
            ['123', 'Вектор2', '', '', '0'],
            ['456', 'Вектор2', '', '', ''],
            ['789', 'Вектор2', '', '50', ''],
        ])
        missing = gs.get_missing_edit_articles(
            {'123': {'vendor_code': 'old'}, '789': {'vendor_code': 'old'}},
            {'Цены/Скидки': 1, 'Остаток': 1}, {})
        self.assertEqual(missing, {'Вектор2': {2177895320, 123}})

    @classmethod
    def setUpClass(cls):
        if importlib.util.find_spec("gspread") is None or importlib.util.find_spec("pandas") is None:
            raise unittest.SkipTest("GoogleSheet tests require standalone Google Sheets dependencies")
        from google_sheet import GoogleSheet

        cls.GoogleSheet = GoogleSheet

    def test_get_column_letter(self):
        self.assertEqual(self.GoogleSheet.get_column_letter(1), "A")
        self.assertEqual(self.GoogleSheet.get_column_letter(26), "Z")
        self.assertEqual(self.GoogleSheet.get_column_letter(27), "AA")

    def test_check_status_service_sheet_parses_int_values(self):
        google_sheet = object.__new__(self.GoogleSheet)
        google_sheet.sheet = FakeSheet(
            [
                ["ВКЛ - 1 /ВЫКЛ - 0", "Остаток"],
                ["1", "0"],
                [],
                ["Цены/Скидки", "Габариты"],
                ["1", "not-int"],
            ]
        )

        self.assertEqual(
            google_sheet.check_status_service_sheet(),
            {
                "ВКЛ - 1 /ВЫКЛ - 0": 1,
                "Остаток": 0,
                "Цены/Скидки": 1,
                "Габариты": "not-int",
            },
        )

    def test_get_article_dict_ignores_dimension_edit_fields(self):
        row = {
            "Чистая прибыль 1ед.": "100",
            "Установить новую цену": "500",
            "Установить новую скидку %": "10",
            "Новая\nДлина (см)": "20",
            "Новая\nШирина (см)": "30",
            "Новая\nВысота (см)": "40",
        }

        result = self.GoogleSheet.get_article_dict(
            {"Цены/Скидки": 1, "Габариты": 1},
            row,
            {"vendor_code": "wild123"},
        )

        self.assertNotIn("dimensions", result)
        self.assertEqual(
            result["price_discount"],
            {"Установить новую цену": "500", "Установить новую скидку %": "10"},
        )


    async def test_sheet_account_matches_differently_formatted_db_account(self):
        google_sheet = object.__new__(self.GoogleSheet)
        headers = [
            "Артикул",
            "ЛК",
            "Чистая прибыль 1ед.",
            "Установить новую цену",
            "Установить новую скидку %",
            "Новый остаток",
        ]
        google_sheet.sheet = FakeSheet(
            [headers, ["767130070", "\u00a0СТАРТ0854\u00a0", "100", "", "", "0"]]
        )

        result = await google_sheet.get_edit_data(
            {
                "767130070": {
                    "account": " старт0854 ",
                    "vendor_code": "wild802",
                }
            },
            {"Цены/Скидки": 0, "Остаток": 1},
            {767130070: 1120421845},
        )

        self.assertIn("Старт0854", result["nm_ids_edit_data"])
        self.assertEqual(
            result["qty_edit_data"]["Старт0854"]["stocks"],
            [{"chrtId": 1120421845, "amount": 0}],
        )
        self.assertEqual(
            result["requested_edits"]["Старт0854"][767130070],
            {"qty"},
        )


if __name__ == "__main__":
    unittest.main()
