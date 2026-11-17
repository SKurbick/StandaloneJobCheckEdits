#!/usr/bin/env python3
"""Check local schema, import/idempotency, triggers and optional Sheets coverage."""
import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import asyncpg
from dotenv import dotenv_values, load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from repositories import ArticleTable, CardData, CurrentStocksQuantityTable, CostPriceTable
from scripts.bootstrap_local_wb import import_account


async def verify(args):
    env = dotenv_values(ROOT / ".env.local")
    if env.get("DB_HOST") != "127.0.0.1" or env.get("DB_NAME") != "check_edits_local":
        raise RuntimeError("Verification is restricted to the isolated local database")
    conn = await asyncpg.connect(host=env["DB_HOST"], port=int(env["DB_PORT"]),
                                 user=env["DB_USER"], password=env["DB_PASSWORD"], database=env["DB_NAME"])
    try:
        # Real SQL integration check; roll back every test row and setting.
        transaction = conn.transaction()
        await transaction.start()
        try:
            test_id = 9000000001
            snapshot = {"cards": [{"nmID": test_id, "vendorCode": "wild9000000001/test",
                "subjectName": "verification", "dimensions": {"length": 20, "width": 10, "height": 10,
                "weightBrutto": 0.25}, "sizes": [{"chrtID": 9000000002, "skus": ["900000000001"]}]}],
                "prices": [{"nmID": test_id, "discount": 20, "sizes": [{"sizeID": 9000000002, "price": 1000}]}],
                "tariffs": {"commission": {"report": [{"subjectName": "verification", "kgvpMarketplace": 15}]},
                    "box": {"response": {"data": {"warehouseList": [{"warehouseName": "Свой склад РФ",
                        "boxDeliveryMarketplaceBase": "50", "boxDeliveryMarketplaceLiter": "10"}]}}}},
                "warnings": [], "fetched_at": datetime.now(timezone.utc).isoformat()}
            for _ in range(2):
                result = await import_account(conn, "Verification", snapshot)
                assert result["cards"] == 1
            assert await conn.fetchval("SELECT count(*) FROM current_stocks_quantity WHERE article_id=$1", test_id) == 0
            articles = await ArticleTable(conn).get_all_nm_ids()
            assert articles[str(test_id)]["local_vendor_code"] == "wild9000000001"
            assert isinstance(articles[str(test_id)]["sizes"], list)
            assert await CurrentStocksQuantityTable(conn).update_fbs_quantity([(test_id, 7)]) == []
            assert await conn.fetchval("SELECT quantity FROM current_stocks_quantity WHERE article_id=$1 AND quantity_type='ФБС'", test_id) == 7
            await CardData(conn).get_chrt_ids()
            await CardData(conn).get_actual_information_to_db({test_id})
            await CostPriceTable(conn).get_current_data()
            await conn.execute("UPDATE unit_economics SET cost_price=300 WHERE article_id=$1", test_id)
            row = await conn.fetchrow("SELECT * FROM unit_economics WHERE article_id=$1", test_id)
            expected = {"discounted_price": "800", "will_receive_wb": "120", "wb_expenses": "180",
                        "simplified_tax_system": "64", "will_be_credited_bank_account": "620",
                        "net_profit": "256", "profitability_percent": "85.33", "marginality_percent": "32",
                        "net_profit_by_personal_terms": "300", "marginality_percent_on_personal_terms": "37.5"}
            for key, value in expected.items():
                assert row[key] == Decimal(value), (key, row[key], value)
            # Zero denominator and missing inputs must produce NULL, not errors or fake profit.
            await conn.execute("UPDATE unit_economics SET cost_price=0, price=0 WHERE article_id=$1", test_id)
            row = await conn.fetchrow("SELECT * FROM unit_economics WHERE article_id=$1", test_id)
            assert row["profitability_percent"] is None and row["marginality_percent"] is None
            await conn.execute("UPDATE unit_economics SET cost_price=NULL WHERE article_id=$1", test_id)
            assert await conn.fetchval("SELECT net_profit FROM unit_economics WHERE article_id=$1", test_id) is None
            await conn.execute("INSERT INTO settings VALUES('default_percent_by_tax',8) ON CONFLICT(setting_name) DO UPDATE SET num_value=8")
            await conn.execute("DELETE FROM unit_economics WHERE article_id=$1", test_id)
            await conn.execute("INSERT INTO unit_economics(article_id,price,discount,cost_price,commission_wb,logistic_from_wb_wh_to_opp) VALUES($1,1000,20,300,15,60)", test_id)
            assert await conn.fetchval("SELECT simplified_tax_system FROM unit_economics WHERE article_id=$1", test_id) == 64
            print("PASS: import, repeated import, bigint IDs, repositories, 10 derived fields, NULL/zero, default tax")
        finally:
            await transaction.rollback()
        report = {"tables": {}}
        for table in ("article", "card_data", "unit_economics", "cost_price", "settings", "current_stocks_quantity"):
            report["tables"][table] = await conn.fetchval(f"SELECT count(*) FROM {table}")
        report["coverage"] = dict(await conn.fetchrow("""
            SELECT count(*) FILTER (WHERE price IS NULL) AS missing_price,
                   count(*) FILTER (WHERE chrt_id IS NULL) AS missing_chrt_id,
                   count(*) FILTER (WHERE commission_wb IS NULL) AS missing_commission,
                   count(*) FILTER (WHERE logistic_from_wb_wh_to_opp IS NULL) AS missing_logistics
            FROM card_data
        """))
        report["economics_without_cost"] = await conn.fetchval("SELECT count(*) FROM unit_economics WHERE cost_price IS NULL")
        # Exercise the actual legacy DB -> Sheet conversion, without constructing
        # a Google connector or issuing a Sheet write.
        load_dotenv(ROOT / ".env.local", override=True)
        import legacy
        legacy.configure_infrastructure()
        reader = legacy._impl.ServiceGoogleSheet.__new__(legacy._impl.ServiceGoogleSheet)
        article_ids = {row["nm_id"] for row in await conn.fetch("SELECT nm_id FROM article")}
        converted = await reader.get_actually_data_from_db(conn, article_ids)
        assert len(converted) == len(article_ids)
        report["db_to_sheet_conversion"] = len(converted)
        if args.google:
            import gspread
            from account_names import normalize_account_name
            client = gspread.service_account(filename=str(ROOT / (env.get("CREEDS_FILE_NAME") or "creds.json")))
            client.set_timeout(30)
            spreadsheet = client.open(env["SPREADSHEET"])
            sheet = spreadsheet.worksheet(env["SHEET"])
            rows = sheet.get_all_records()
            required_headers = {"Артикул", "ЛК", "Новый остаток", "Установить новую скидку %",
                                "Установить новую цену", "Чистая прибыль 1ед."}
            missing_headers = sorted(required_headers - set(sheet.row_values(1)))
            mapping = {str(row["nm_id"]): row["account"] for row in await conn.fetch("SELECT nm_id,account FROM article")}
            missing, mismatch = [], []
            valid = 0
            for row in rows:
                nm_id = str(row.get("Артикул", "")).strip()
                account = normalize_account_name(row.get("ЛК", ""))
                if not nm_id.isdigit() or not account:
                    continue
                valid += 1
                if nm_id not in mapping:
                    missing.append({"nm_id": nm_id, "account": account})
                elif normalize_account_name(mapping[nm_id]) != account:
                    mismatch.append({"nm_id": nm_id, "sheet_account": account, "wb_account": mapping[nm_id]})
            report["google"] = {"rows": valid, "missing": missing, "account_mismatch": mismatch,
                                "missing_required_headers": missing_headers,
                                "photo_sheet_present": any(s.title == "ФОТО" for s in spreadsheet.worksheets())}
            # The legacy service explicitly reads these names independently of .env.
            controls = client.open("UNIT 2.0 (tested)").worksheet("ВКЛ/ВЫКЛ Бот").get_all_values()
            report["google"]["control_sheet_readable"] = len(controls) >= 5
        (ROOT / "local_data").mkdir(exist_ok=True)
        (ROOT / "local_data" / "verification_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        summary = {**report}
        if "google" in summary:
            summary["google"] = {**summary["google"],
                "missing": len(summary["google"]["missing"]),
                "account_mismatch": len(summary["google"]["account_mismatch"])}
        print(json.dumps(summary, ensure_ascii=False))
    finally:
        await conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--google", action="store_true", help="Also read Google Sheets, never writes")
    asyncio.run(verify(parser.parse_args()))
