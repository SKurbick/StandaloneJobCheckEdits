#!/usr/bin/env python3
"""Одноразовая актуализация баркодов в таблице card_data по данным WB."""

import argparse
import asyncio
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import settings
from db import Database1
from logging_setup import get_logger
from token_provider import TokenProvider
from wb_api import WBApiFactory, create_client_session


SELECT_CARDS = """
SELECT a.nm_id, a.account, cd.barcode
FROM article AS a
JOIN card_data AS cd ON cd.article_id = a.nm_id
WHERE cd.barcode IS NULL
ORDER BY a.account, a.nm_id;
"""

UPDATE_BARCODES = """
UPDATE card_data
SET barcode = data.barcode,
    last_update_time = data.updated_at
FROM UNNEST($1::bigint[], $2::text[], $3::timestamp[]) AS data(article_id, barcode, updated_at)
WHERE card_data.article_id = data.article_id
  AND card_data.barcode IS NULL;
"""


def parse_args():
    """Разбирает параметры запуска скрипта."""
    parser = argparse.ArgumentParser(
        description="Актуализирует card_data.barcode первым SKU из первой размерной группы карточки WB."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Записать изменения в БД; без этого флага выполняется только проверка.",
    )
    return parser.parse_args()


def find_tokens_file(tokens_file_name: str) -> Path:
    """Находит файл токенов по абсолютному пути или в ближайших каталогах проекта."""
    configured_path = Path(tokens_file_name).expanduser()
    if configured_path.is_absolute():
        candidates = [configured_path]
    else:
        candidates = [
            Path.cwd() / configured_path,
            PROJECT_ROOT / configured_path,
            PROJECT_ROOT.parent / configured_path,
        ]

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    checked_paths = ", ".join(str(candidate) for candidate in candidates)
    raise FileNotFoundError(f"Файл токенов не найден. Проверены пути: {checked_paths}")


async def actualize_barcodes(apply_changes: bool) -> None:
    """Получает первый SKU карточек WB и обновляет только изменившиеся баркоды в card_data."""
    logger = get_logger("actualize_card_data_barcodes")
    tokens_file = find_tokens_file(settings.TOKENS_FILE_NAME)
    logger.info("Используется файл токенов: {}", tokens_file)
    token_provider = TokenProvider(tokens_file, logger=logger)

    async with Database1() as db:
        async with db.acquire() as connection:
            rows = await connection.fetch(SELECT_CARDS)

        articles_by_account = defaultdict(list)
        old_barcodes = {}
        for row in rows:
            article_id = int(row["nm_id"])
            articles_by_account[row["account"]].append(article_id)
            old_barcodes[article_id] = row["barcode"]

        logger.info(
            "Найдено {} карточек в {} кабинетах. Режим: {}",
            len(rows),
            len(articles_by_account),
            "запись" if apply_changes else "проверка",
        )

        updates = []
        missing_tokens = []
        not_found = []
        failed_accounts = []

        async with create_client_session() as session:
            wb_api = WBApiFactory(session=session, logger=logger)
            account_tasks = []
            for account, article_ids in articles_by_account.items():
                token = token_provider.get_optional(account)
                if not token:
                    missing_tokens.append(account)
                    logger.warning("Кабинет {!r} пропущен: токен не найден", account)
                    continue

                async def fetch_account_cards(account=account, article_ids=article_ids, token=token):
                    """Асинхронно получает карточки одного кабинета WB и изолирует ошибку его запроса."""
                    try:
                        cards = await wb_api.ListOfCardsContent(token).get_list_of_cards_async(
                            nm_ids_list=article_ids,
                            limit=100,
                            account=account,
                        )
                        return account, article_ids, cards, None
                    except Exception as error:
                        return account, article_ids, {}, error

                account_tasks.append(fetch_account_cards())

            account_results = await asyncio.gather(*account_tasks)

            for account, article_ids, cards, error in account_results:
                if error is not None:
                    failed_accounts.append(account)
                    logger.error("Ошибка получения карточек кабинета {!r}: {}", account, error)
                    continue

                for article_id in article_ids:
                    card = cards.get(article_id)
                    if not card or not card.get("barcode"):
                        not_found.append(article_id)
                        continue
                    barcode = str(card["barcode"])
                    if old_barcodes[article_id] != barcode:
                        updates.append((article_id, barcode))

                logger.info(
                    "Кабинет {!r}: запрошено {}, получено {}",
                    account,
                    len(article_ids),
                    len(cards),
                )

        if apply_changes and updates:
            updated_at = datetime.now()
            async with db.acquire() as connection:
                async with connection.transaction():
                    status = await connection.execute(
                        UPDATE_BARCODES,
                        [article_id for article_id, _ in updates],
                        [barcode for _, barcode in updates],
                        [updated_at] * len(updates),
                    )
            logger.info("Результат обновления БД: {}", status)

        logger.info(
            "Итог: проверено={}, изменится={}, не найдено={}, без токена={}, ошибок кабинетов={}",
            len(rows),
            len(updates),
            len(not_found),
            len(missing_tokens),
            len(failed_accounts),
        )
        if updates and not apply_changes:
            logger.info("Для записи изменений запустите скрипт с флагом --apply")
        if not_found:
            logger.warning("Артикулы без полученного баркода: {}", not_found)


def main() -> None:
    """Запускает актуализацию баркодов в выбранном режиме."""
    args = parse_args()
    asyncio.run(actualize_barcodes(apply_changes=args.apply))


if __name__ == "__main__":
    main()
