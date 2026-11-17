"""Register WB cards required by pending Sheet commands before reading edits."""

import json

try:
    from ..account_names import normalize_account_name
except ImportError:
    from account_names import normalize_account_name


class PendingArticlesService:
    def __init__(self, content_client_factory, tokens, logger):
        self.content_client_factory = content_client_factory
        self.tokens = tokens
        self.logger = logger

    async def ensure_registered(self, accounts, db):
        for account, article_ids in accounts.items():
            token = self.tokens.get(normalize_account_name(account))
            if not token:
                self.logger.warning("Нет токена для загрузки новых карточек. account={}", account)
                continue
            try:
                cards = await self.content_client_factory(token=token).get_list_of_cards_async(
                    nm_ids_list=sorted(article_ids), account=account)
                async with db.acquire() as conn:
                    async with conn.transaction():
                        for article_id in article_ids:
                            card = cards.get(article_id)
                            if not card or not card.get('chrt_id') or not card.get('barcode'):
                                self.logger.warning(
                                    "Карточка не загружена из WB; задание сохранено. account={} nm_id={}",
                                    account, article_id)
                                continue
                            await self.register_card(conn, account, article_id, card)
            except Exception as error:
                self.logger.warning(
                    "Не удалось загрузить новые карточки; задания сохранены. account={} error={}: {!r}",
                    account, type(error).__name__, error)

    @staticmethod
    async def register_card(conn, account, article_id, card):
        await conn.execute("""
            INSERT INTO article(nm_id, account, vendor_code, local_vendor_code, sizes)
            VALUES($1,$2,$3,$4,$5::jsonb) ON CONFLICT DO NOTHING
        """, article_id, account, card['vendor_code'], card['local_vendor_code'],
            json.dumps(card['sizes']))
        stored = await conn.fetchrow(
            "SELECT account, vendor_code FROM article WHERE nm_id=$1", article_id)
        if (not stored or normalize_account_name(stored['account']) != normalize_account_name(account)
                or stored['vendor_code'] != card['vendor_code']):
            raise ValueError(f"Conflicting article mapping for nm_id={article_id}")
        await conn.execute("""
            INSERT INTO card_data(article_id, chrt_id, barcode, subject_name,
                                  length, width, height, photo_link)
            VALUES($1,$2,$3,$4,$5,$6,$7,$8)
            ON CONFLICT(article_id) DO UPDATE SET
                chrt_id=EXCLUDED.chrt_id, barcode=EXCLUDED.barcode
        """, article_id, card['chrt_id'], card['barcode'], card['subject_name'],
            card['length'], card['width'], card['height'], card.get('photo_link'))
