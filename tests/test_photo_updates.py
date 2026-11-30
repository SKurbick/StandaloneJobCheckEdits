import unittest
from unittest.mock import AsyncMock, MagicMock, patch


class PhotoUpdatesTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with patch('loguru.logger.add'), patch('loguru.logger.info'):
            import job_check_edits_standalone
        cls.impl = job_check_edits_standalone

    def test_photo_link_handles_missing_links_and_no_photo_marker(self):
        helper = self.impl.ServiceGoogleSheet._get_photos_and_filter_empty_value
        for link, expected in [
            ('https://example.com/a.jpg', 'https://example.com/a.jpg'),
            (' https://example.com/a.jpg ', 'https://example.com/a.jpg'),
            ('https://example.com/a"b.jpg', 'https://example.com/a"b.jpg'),
            ('НЕТ', 'Нет'), ('Нет', 'Нет'),
            (None, None), ('', None), ('None', None), ('invalid', None),
        ]:
            with self.subTest(link=link):
                data, photos = helper([{123: {'wild': 'wild1', 'Фото': link, 'Цена': None}}])
                self.assertNotIn('Фото', data[123])
                self.assertEqual(data[123].get('ссылка на фото артикула'), expected)
                self.assertEqual('ссылка на фото артикула' in data[123], expected is not None)
                self.assertNotIn('Цена', data[123])
                self.assertEqual(photos, {123: {'Фото': link}})

    async def test_job_writes_photo_link_and_keeps_raw_photo_export(self):
        service = object.__new__(self.impl.ServiceGoogleSheet)
        service.gs_connect = MagicMock()
        service.creds_json = 'unused'
        service.spreadsheet = 'test'
        link = 'https://example.com/a.jpg'
        fields = ('article_id subject_name discount length width height barcode '
                  'logistic_from_wb_wh_to_opp commission_wb price rating '
                  'local_vendor_code photo_link weight_brutto').split()
        card = dict.fromkeys(fields, 1)
        card.update(article_id=123, local_vendor_code='wild1', photo_link=link)
        converted = service._ServiceGoogleSheet__convert_to_dict(card)
        self.assertNotIn('ссылка на фото артикула', converted)
        card['photo_link'] = None
        self.assertIsNone(service._ServiceGoogleSheet__convert_to_dict(card)['Фото'])
        service.get_actually_data_to_table_refactor = AsyncMock(return_value=[{123: converted}])
        with (
            patch.object(self.impl.ServiceGoogleSheet, 'check_status', return_value={'ВКЛ - 1 /ВЫКЛ - 0': 1}),
            patch.object(self.impl, 'GoogleSheet') as photo_sheet,
        ):
            await service.add_actually_data_to_table(db=object())
        written = service.gs_connect.insert_wild_data_correct.call_args.kwargs['data_dict']
        self.assertEqual(written['123']['ссылка на фото артикула'], link)
        self.assertEqual(written['123']['wild'], 'wild1')
        self.assertNotIn('Фото', written['123'])
        photo_sheet.return_value.insert_wild_data_correct_preinsert.assert_called_once_with(
            data_dict={'123': {'Фото': link}}, sheet_header='артикул')

    def test_insertion_updates_link_and_wild_without_writing_photo_column(self):
        from google_sheet import GoogleSheet
        link = 'https://example.com/a.jpg'
        data, _ = self.impl.ServiceGoogleSheet._get_photos_and_filter_empty_value([
            {123: {'wild': 'wild1', 'Фото': link}},
        ])
        helper = object.__new__(GoogleSheet)
        helper.sheet = MagicMock()
        headers = ['Артикул', 'ЛК', 'wild', 'Фото', 'ссылка на фото артикула']
        helper.sheet.row_values.return_value = headers
        helper.sheet.get_all_values.return_value = [
            headers, [123, 'ЛК', 'old', '=IMAGE(E2)', 'old'],
        ]
        helper.insert_wild_data_correct({str(k): v for k, v in data.items()}, sheet_header='артикул')
        calls = helper.sheet.update.call_args_list
        self.assertEqual([call.args for call in calls], [
            ('C2:C2', [['wild1']]), ('E2:E2', [[link]]),
        ])
