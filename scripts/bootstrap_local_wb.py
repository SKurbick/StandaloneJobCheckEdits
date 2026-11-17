#!/usr/bin/env python3
"""Read WB catalog into the isolated local DB. Never sends WB write requests."""
import argparse
import asyncio
import datetime as dt
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

import aiohttp
import asyncpg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from account_names import normalize_account_mapping
from domain import process_local_vendor_code

CACHE = ROOT / "local_data" / "wb"
CONTENT = "https://content-api.wildberries.ru/content/v2/get/cards/list"
PRICES = "https://discounts-prices-api.wildberries.ru/api/v2/list/goods/filter"
TARIFFS = "https://common-api.wildberries.ru/api/v1/tariffs/"


def number(value):
    if value is None or value in ("", "-"):
        return None
    return Decimal(str(value).replace(",", "."))


class ReadOnlyWB:
    def __init__(self, session, token):
        self.session = session
        self.headers = {"Authorization": token}

    async def request(self, method, url, **kwargs):
        if (method, url) not in {
            ("POST", CONTENT), ("GET", PRICES),
            ("GET", TARIFFS + "box"), ("GET", TARIFFS + "commission"),
        }:
            raise ValueError("Endpoint is not an allowed WB read operation")
        for attempt in range(4):
            try:
                async with self.session.request(method, url, headers=self.headers, **kwargs) as response:
                    if response.status == 429 or response.status >= 500:
                        if attempt == 3:
                            raise RuntimeError(f"WB HTTP {response.status}: retries exhausted")
                        delay = min(60, max(3 * (attempt + 1), int(response.headers.get("X-Ratelimit-Retry", "0"))))
                    elif response.status != 200:
                        # Response bodies can include account details; keep logs free of them.
                        raise RuntimeError(f"WB HTTP {response.status} at {url}")
                    else:
                        result = await response.json()
                        if result.get("error"):
                            raise RuntimeError(f"WB returned an error at {url}")
                        await asyncio.sleep(0.7)
                        return result
            except (aiohttp.ClientError, asyncio.TimeoutError):
                if attempt == 3:
                    raise RuntimeError(f"WB network failure at {url}") from None
                delay = 3 * (attempt + 1)
            await asyncio.sleep(delay)

    async def catalog(self):
        cards = {}
        cursor = {"limit": 100}
        seen = set()
        while True:
            result = await self.request("POST", CONTENT, json={"settings": {
                "sort": {"ascending": True}, "cursor": cursor, "filter": {"withPhoto": -1},
            }})
            page = result["cards"]
            for card in page:
                cards[int(card["nmID"])] = card
            next_cursor = result["cursor"]
            print(f"  catalog: {len(cards)} cards", flush=True)
            if int(next_cursor["total"]) < 100:
                return list(cards.values())
            key = (next_cursor["updatedAt"], next_cursor["nmID"])
            if key in seen:
                raise RuntimeError("WB catalog cursor did not advance")
            seen.add(key)
            cursor = {"limit": 100, "updatedAt": key[0], "nmID": key[1]}

    async def prices(self):
        prices = []
        offset = 0
        while True:
            result = await self.request("GET", PRICES, params={"limit": 1000, "offset": offset})
            page = result["data"]["listGoods"]
            prices.extend(page)
            if len(page) < 1000:
                return prices
            offset += 1000

    async def snapshot(self):
        cards = await self.catalog()
        prices = await self.prices()
        warnings = []
        tariffs = {}
        for endpoint in ("box", "commission"):
            try:
                kwargs = {"params": {"date": str(dt.date.today())}} if endpoint == "box" else {}
                tariffs[endpoint] = await self.request("GET", TARIFFS + endpoint, **kwargs)
            except RuntimeError as error:
                warnings.append(str(error))
                tariffs[endpoint] = {}
        return {"fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "cards": cards, "prices": prices, "tariffs": tariffs, "warnings": warnings}


async def import_account(conn, account, snapshot):
    prices = {int(row["nmID"]): row for row in snapshot["prices"]}
    commissions = {row["subjectName"]: number(row.get("kgvpMarketplace"))
                   for row in snapshot["tariffs"].get("commission", {}).get("report", [])}
    boxes = snapshot["tariffs"].get("box", {}).get("response", {}).get("data", {}).get("warehouseList", [])
    by_name = {row.get("warehouseName"): row for row in boxes}
    box = (by_name.get("Маркетплейс: Центральный федеральный округ")
           or by_name.get("Свой склад РФ") or by_name.get("Маркетплейс"))
    marketplace = box is not None and box.get("warehouseName") != "Маркетплейс"
    base = number(box.get("boxDeliveryMarketplaceBase" if marketplace else "boxDeliveryBase")) if box else None
    extra = number(box.get("boxDeliveryMarketplaceLiter" if marketplace else "boxDeliveryLiter")) if box else None
    now = dt.datetime.now()
    counts = {"cards": 0, "multiple_sizes": [], "missing_size": [], "missing_price": [],
              "missing_commission": [], "missing_logistics": [], "warnings": snapshot["warnings"],
              "fetched_at": snapshot["fetched_at"]}
    async with conn.transaction():
        for card in snapshot["cards"]:
            article_id = int(card["nmID"])
            vendor_code = card["vendorCode"]
            local_code = process_local_vendor_code(vendor_code)
            sizes = card.get("sizes") or []
            size = sizes[0] if sizes else {}
            if len(sizes) > 1:
                counts["multiple_sizes"].append(article_id)
            if not size.get("chrtID"):
                counts["missing_size"].append(article_id)
            skus = size.get("skus") or []
            barcode = str(skus[0]) if skus else None
            dimensions = card.get("dimensions") or {}
            length, width, height = (int(dimensions.get(key) or 0) for key in ("length", "width", "height"))
            logistic = None
            if base is not None and extra is not None:
                volume = Decimal(length * width * height) / 1000
                logistic = base + max(Decimal(0), volume - 1) * extra
            commission = commissions.get(card.get("subjectName"))
            price_info = prices.get(article_id, {})
            price_sizes = price_info.get("sizes") or []
            # Match the same size as Content rather than an arbitrary price size.
            price_size = next((s for s in price_sizes if s.get("sizeID") == size.get("chrtID")),
                              price_sizes[0] if price_sizes else {})
            price = price_size.get("price")
            discount = price_info.get("discount")
            if price is None:
                counts["missing_price"].append(article_id)
            if commission is None:
                counts["missing_commission"].append(article_id)
            if logistic is None:
                counts["missing_logistics"].append(article_id)
            photos = card.get("photos") or []
            photo = photos[0].get("tm") if photos else None
            await conn.execute("""
                INSERT INTO article(nm_id, account, vendor_code, local_vendor_code, sizes)
                VALUES($1,$2,$3,$4,$5::jsonb) ON CONFLICT(nm_id) DO UPDATE SET
                account=EXCLUDED.account, vendor_code=EXCLUDED.vendor_code,
                local_vendor_code=EXCLUDED.local_vendor_code, sizes=EXCLUDED.sizes
            """, article_id, account, vendor_code, local_code, json.dumps(sizes))
            await conn.execute("""
                INSERT INTO card_data(article_id, subject_name, photo_link, price, discount,
                    length, width, height, barcode, logistic_from_wb_wh_to_opp, commission_wb,
                    last_update_time, chrt_id, weight_brutto)
                VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
                ON CONFLICT(article_id) DO UPDATE SET subject_name=EXCLUDED.subject_name,
                    photo_link=EXCLUDED.photo_link, price=EXCLUDED.price, discount=EXCLUDED.discount,
                    length=EXCLUDED.length, width=EXCLUDED.width, height=EXCLUDED.height,
                    barcode=EXCLUDED.barcode, logistic_from_wb_wh_to_opp=EXCLUDED.logistic_from_wb_wh_to_opp,
                    commission_wb=EXCLUDED.commission_wb, last_update_time=EXCLUDED.last_update_time,
                    chrt_id=EXCLUDED.chrt_id, weight_brutto=EXCLUDED.weight_brutto
            """, article_id, card.get("subjectName"), photo, int(price) if price is not None else None,
                discount, length, width, height, barcode, logistic, commission, now,
                size.get("chrtID"), number(dimensions.get("weightBrutto")))
            await conn.execute("""
                INSERT INTO unit_economics(article_id, price, discount, commission_wb,
                    logistic_from_wb_wh_to_opp, percent_by_tax, cost_price, last_update_time)
                VALUES($1,$2,$3,$4,$5,8,
                    (SELECT purchase_price FROM cost_price WHERE local_vendor_code=$6
                     ORDER BY created_at DESC LIMIT 1),$7)
                ON CONFLICT(article_id) DO UPDATE SET price=EXCLUDED.price,discount=EXCLUDED.discount,
                    commission_wb=EXCLUDED.commission_wb,
                    logistic_from_wb_wh_to_opp=EXCLUDED.logistic_from_wb_wh_to_opp,
                    cost_price=EXCLUDED.cost_price,last_update_time=EXCLUDED.last_update_time
            """, article_id, number(price), number(discount), commission, logistic, local_code, now)
            counts["cards"] += 1
    return counts


async def main(args):
    env = dotenv_values(ROOT / ".env.local")
    if env.get("DB_HOST") != "127.0.0.1" or env.get("DB_NAME") != "check_edits_local":
        raise RuntimeError("Bootstrap is restricted to the isolated check_edits_local database")
    conn = await asyncpg.connect(host=env["DB_HOST"], port=int(env["DB_PORT"]),
                                 user=env["DB_USER"], password=env["DB_PASSWORD"], database=env["DB_NAME"])
    CACHE.mkdir(parents=True, exist_ok=True)
    tokens_path = ROOT / (env.get("TOKENS_FILE_NAME") or "tokens.json")
    tokens = normalize_account_mapping(json.loads(tokens_path.read_text()))
    report = {"accounts": {}, "failed": {}}
    account_limit = asyncio.Semaphore(args.concurrency)
    import_lock = asyncio.Lock()
    token_locks = {token: asyncio.Lock() for token in tokens.values()}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as session:
            async def load_account(index, account, token):
                print(f"[{index}/{len(tokens)}] {account}", flush=True)
                cache = CACHE / (hashlib.sha256(account.encode()).hexdigest()[:16] + ".json")
                try:
                    if cache.exists() and not args.refresh:
                        snapshot = json.loads(cache.read_text())
                    else:
                        async with account_limit, token_locks[token]:
                            snapshot = await ReadOnlyWB(session, token).snapshot()
                        temp = cache.with_suffix(".tmp")
                        temp.write_text(json.dumps(snapshot, ensure_ascii=False))
                        temp.replace(cache)
                    async with import_lock:
                        report["accounts"][account] = await import_account(conn, account, snapshot)
                    summary = report["accounts"][account]
                    print(f"  {account}: imported={summary['cards']} multi_size={len(summary['multiple_sizes'])} "
                          f"missing_prices={len(summary['missing_price'])} "
                          f"missing_logistics={len(summary['missing_logistics'])}", flush=True)
                except Exception as error:
                    # Never print arbitrary response payloads or credentials.
                    message = str(error) if isinstance(error, (RuntimeError, asyncpg.DataError)) else type(error).__name__
                    report["failed"][account] = message
                    print(f"  FAILED: {message}", flush=True)
                (ROOT / "local_data" / "bootstrap_report.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2))
            await asyncio.gather(*[
                load_account(index, account, token)
                for index, (account, token) in enumerate(tokens.items(), 1)
                if not args.account or account in args.account
            ])
        print(f"Done: accounts={len(report['accounts'])}, failed={len(report['failed'])}", flush=True)
    finally:
        await conn.close()
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", action="append", help="Normalized account; repeat for several")
    parser.add_argument("--refresh", action="store_true", help="Fetch again instead of resuming saved snapshots")
    parser.add_argument("--concurrency", type=int, default=3, help="Number of simultaneous account downloads")
    args = parser.parse_args()
    if args.concurrency < 1:
        parser.error("--concurrency must be positive")
    raise SystemExit(asyncio.run(main(args)))
