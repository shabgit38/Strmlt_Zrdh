import json
import unittest
from contextlib import nullcontext
from datetime import date
from unittest.mock import patch

import pandas as pd

import getHldgBrk


class HoldingsBreakdownOrderTests(unittest.TestCase):
    def test_exited_index_sync_adds_only_fully_exited_summaries(self):
        class FakeResponse:
            def __init__(self, body=b""):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return self.body

        exited_rows = pd.DataFrame(
            [
                {
                    "row_type": "SUMMARY",
                    "symbol": "FULL",
                    "holding_status": "Exited",
                    "total_qty": 0,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "PARTIAL",
                    "holding_status": "Exited",
                    "total_qty": 0,
                },
                {
                    "row_type": "SUMMARY",
                    "symbol": "REOPENED",
                    "holding_status": "Exited",
                    "total_qty": 4,
                },
            ]
        )

        with (
            patch.object(
                getHldgBrk,
                "_get_supabase_indices_config",
                return_value=("https://supabase.example", "key", "indices"),
            ),
            patch.object(
                getHldgBrk,
                "load_exited_holdings_breakdown_from_supabase",
                return_value=exited_rows,
            ),
            patch.object(
                getHldgBrk,
                "urlopen",
                side_effect=[
                    FakeResponse(b'[{"Index":"Exited Holdings","Constituents":"OLD, old"}]'),
                    FakeResponse(),
                ],
            ) as urlopen,
        ):
            getHldgBrk.sync_exited_holdings_index()

        written_request = urlopen.call_args_list[1].args[0]
        payload = json.loads(written_request.data)
        self.assertEqual(payload["Constituents"], "FULL, OLD")

    def test_active_breakdown_shows_batches_oldest_first_without_exited_batches(self):
        breakdown_df = pd.DataFrame(
            [
                {
                    "row_type": "SUMMARY",
                    "symbol": "ABC",
                    "id": 10,
                    "total_qty": 3,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "id": 12,
                    "trade_date": "2026-09-10",
                    "batch_qty": 2,
                    "batch_price": 12.0,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "id": 11,
                    "trade_date": "2026-09-01",
                    "batch_qty": 1,
                    "batch_price": 10.0,
                    "holding_status": "Exited",
                    "exit_qty": 1,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "id": 13,
                    "trade_date": "2026-09-05",
                    "batch_qty": 1,
                    "batch_price": 11.0,
                },
            ]
        )
        active_df = getHldgBrk._active_breakdown_df(breakdown_df)

        with (
            patch.object(getHldgBrk.st, "expander", return_value=nullcontext()),
            patch.object(getHldgBrk.st, "dataframe") as display_dataframe,
            patch.object(getHldgBrk, "_summary_display_df", return_value=pd.DataFrame()),
            patch.object(getHldgBrk, "_summary_column_config", return_value={}),
            patch.object(getHldgBrk, "_style_pnl_columns", side_effect=lambda frame: frame),
        ):
            getHldgBrk.display_holdings_breakdown_preview(active_df)

        displayed_batches = display_dataframe.call_args_list[1].args[0]
        self.assertEqual(
            displayed_batches["Date"].tolist(),
            ["2026-09-05", "2026-09-10"],
        )

    def test_active_breakdown_matches_batch_to_summary_by_isin(self):
        breakdown_df = pd.DataFrame(
            [
                {
                    "row_type": "SUMMARY",
                    "symbol": "SGBMAY29I",
                    "isin": "IN000SGB",
                    "total_qty": 3,
                    "id": 10,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "SGBMAY29I-GB",
                    "isin": "IN000SGB",
                    "batch_qty": 3,
                    "id": 11,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "OTHER",
                    "isin": "IN000OTHER",
                    "batch_qty": 1,
                    "id": 12,
                },
            ]
        )

        active_df = getHldgBrk._active_breakdown_df(breakdown_df)

        self.assertEqual(active_df["id"].tolist(), [10, 11])

    def test_full_batch_exit_marks_summary_exited(self):
        holdings_df = pd.DataFrame(
            [
                {"id": 10, "row_type": "SUMMARY", "symbol": "ABC", "ltp": 12.5},
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "batch_qty": 5,
                    "batch_price": 10.0,
                    "holding_status": "Exited",
                    "exit_qty": 5,
                }
            ]
        )

        with (
            patch.object(getHldgBrk, "load_holdings_breakdown_for_symbols", return_value=holdings_df),
            patch.object(getHldgBrk, "update_holdings_breakdown_row") as update_row,
        ):
            getHldgBrk._recalculate_or_create_holdings_summary("ABC", {})

        record = update_row.call_args.args[1]
        self.assertEqual(record["total_qty"], 0)
        self.assertEqual(record["holding_status"], "Exited")

    def test_partial_batch_exit_clears_summary_exited_status(self):
        holdings_df = pd.DataFrame(
            [
                {"id": 10, "row_type": "SUMMARY", "symbol": "ABC", "ltp": 12.5, "holding_status": "Exited"},
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "batch_qty": 3,
                    "batch_price": 10.0,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "batch_qty": 2,
                    "batch_price": 10.0,
                    "holding_status": "Exited",
                    "exit_qty": 2,
                },
            ]
        )

        with (
            patch.object(getHldgBrk, "load_holdings_breakdown_for_symbols", return_value=holdings_df),
            patch.object(getHldgBrk, "update_holdings_breakdown_row") as update_row,
        ):
            getHldgBrk._recalculate_or_create_holdings_summary("ABC", {})

        record = update_row.call_args.args[1]
        self.assertEqual(record["total_qty"], 3)
        self.assertEqual(record["holding_status"], "Hldg")

    def test_sell_order_suggestion_uses_event_trade_date_for_exit(self):
        today = date.today()
        timestamp = f"{today.isoformat()} 10:00:00"
        symbol_df = pd.DataFrame(
            [
                {"row_type": "SUMMARY", "symbol": "ABC"},
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "id": 1,
                    "batch_qty": 5,
                    "batch_price": 10.0,
                    "trade_date": today.isoformat(),
                },
            ]
        )
        order = {
            "status": "COMPLETE",
            "order_id": "order-1",
            "tradingsymbol": "ABC",
            "filled_quantity": 2,
            "average_price": 12.5,
            "order_timestamp": timestamp,
            "transaction_type": "SELL",
            "product": "CNC",
            "exchange": "NSE",
        }

        suggestions = getHldgBrk.build_holdings_breakdown_order_suggestions(
            [order],
            symbol_df,
        )
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions.loc[0, "Symbol"], "ABC")
        self.assertEqual(suggestions.loc[0, "Exit Date"], today)
        self.assertEqual(suggestions.loc[0, "Exit Qty"], 2)
        self.assertEqual(suggestions.loc[0, "Exit Price"], 12.5)
        self.assertEqual(suggestions.loc[0, "Source Order ID"], "order-1")

        with (
            patch.object(getHldgBrk.st, "session_state", {}),
            patch.object(
                getHldgBrk,
                "load_holdings_breakdown_for_symbols",
                return_value=symbol_df,
            ),
            patch.object(getHldgBrk, "_batch_after_exit") as apply_batch_exit,
            patch.object(getHldgBrk, "write_breakdown_rows"),
            patch.object(getHldgBrk, "sync_exited_holdings_index"),
        ):
            affected_symbols = getHldgBrk._save_holdings_breakdown_entries(
                suggestions,
                {},
            )

        self.assertEqual(affected_symbols, ["ABC"])
        apply_batch_exit.assert_called_once()
        self.assertEqual(apply_batch_exit.call_args.kwargs["exit_date"], today)

    def test_reconciliation_includes_mtf_quantity_and_avoids_false_discrepancy(self):
        holdings_df = pd.DataFrame(
            [
                {
                    "tradingsymbol": "TATASTEEL",
                    "isin": "INE081A01020",
                    "quantity": 100,
                    "t1_quantity": 10,
                    "average_price": 150.0,
                    "mtf": {"quantity": 40, "average_price": 155.0},
                }
            ]
        )
        breakdown_df = pd.DataFrame(
            [
                {
                    "row_type": "SUMMARY",
                    "symbol": "TATASTEEL",
                    "isin": "INE081A01020",
                    "total_qty": 150,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "TATASTEEL",
                    "isin": "INE081A01020",
                    "id": 1,
                    "batch_qty": 110,
                    "batch_price": 150.0,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "TATASTEEL",
                    "isin": "INE081A01020",
                    "id": 2,
                    "trade_type": "MTF",
                    "batch_qty": 40,
                    "batch_price": 155.0,
                },
            ]
        )

        suggestions = getHldgBrk.build_holdings_breakdown_reconciliation_suggestions(
            holdings_df,
            breakdown_df,
        )
        self.assertTrue(suggestions.empty)

    def test_reconciliation_suggests_buy_and_sell_without_double_counting_pending_sell(self):
        today = date.today()
        holdings_df = pd.DataFrame(
            [
                {
                    "tradingsymbol": "BUYME",
                    "isin": "INE001",
                    "quantity": 15,
                    "t1_quantity": 0,
                    "average_price": 200.0,
                },
                {
                    "tradingsymbol": "MTFONLY",
                    "isin": "INE002",
                    "quantity": 0,
                    "t1_quantity": 0,
                    "average_price": 0.0,
                    "mtf": {"quantity": 5, "average_price": 300.0},
                },
                {
                    "tradingsymbol": "SELLME",
                    "isin": "INE003",
                    "quantity": 6,
                    "t1_quantity": 0,
                    "average_price": 100.0,
                },
                {
                    "tradingsymbol": "PENDSELL",
                    "isin": "INE004",
                    "quantity": 8,
                    "t1_quantity": 0,
                    "average_price": 50.0,
                },
            ]
        )
        breakdown_df = pd.DataFrame(
            [
                {"row_type": "SUMMARY", "symbol": "BUYME", "isin": "INE001", "total_qty": 10},
                {"row_type": "BATCH", "symbol": "BUYME", "isin": "INE001", "id": 1, "batch_qty": 10, "batch_price": 190.0},
                {"row_type": "SUMMARY", "symbol": "SELLME", "isin": "INE003", "total_qty": 10},
                {"row_type": "BATCH", "symbol": "SELLME", "isin": "INE003", "id": 2, "batch_qty": 10, "batch_price": 90.0, "trade_date": today.isoformat()},
                {"row_type": "SUMMARY", "symbol": "PENDSELL", "isin": "INE004", "total_qty": 10},
                {"row_type": "BATCH", "symbol": "PENDSELL", "isin": "INE004", "id": 3, "batch_qty": 10, "batch_price": 45.0, "trade_date": today.isoformat()},
            ]
        )
        pending_sells = pd.DataFrame(
            [
                {
                    "Symbol": "PENDSELL",
                    "Exit?": True,
                    "Exit Qty": 2,
                    "Exit Price": 60.0,
                    "Exit Date": today,
                    "Source Order ID": "ord-9",
                    getHldgBrk.BREAKDOWN_BATCH_ID_COLUMN: "3",
                }
            ]
        )

        suggestions = getHldgBrk.build_holdings_breakdown_reconciliation_suggestions(
            holdings_df,
            breakdown_df,
            sell_order_suggestions=pending_sells,
        )

        by_symbol = {row["Symbol"]: row for _, row in suggestions.iterrows()}
        self.assertEqual(set(by_symbol), {"BUYME", "MTFONLY", "SELLME"})
        self.assertEqual(by_symbol["BUYME"]["Qty"], 5)
        self.assertEqual(by_symbol["BUYME"]["Price"], 220.0)
        self.assertFalse(by_symbol["BUYME"]["Exit?"])
        self.assertEqual(by_symbol["MTFONLY"]["Qty"], 5)
        self.assertEqual(by_symbol["MTFONLY"]["Price"], 300.0)
        self.assertEqual(by_symbol["MTFONLY"]["Trade Type"], "MTF")
        self.assertEqual(by_symbol["SELLME"]["Exit Qty"], 4)
        self.assertTrue(by_symbol["SELLME"]["Exit?"])


class FakeBreakdownTable:
    """In-memory replacement for the Supabase holdings breakdown table."""

    def __init__(self, rows):
        self.rows = [dict(row, id=index + 1) for index, row in enumerate(rows)]
        self.writes = 0

    def load(self, symbols=None):
        # Supabase returns every column, even when all of its values are blank.
        columns = list(dict.fromkeys(column for row in self.rows for column in row))
        return pd.DataFrame(
            [row for row in self.rows if symbols is None or row["symbol"] in symbols], columns=columns
        )

    def upload(self, *rows):
        df = getHldgBrk.clean_holdings_breakdown_for_supabase(pd.DataFrame(rows))
        return self.run(
            getHldgBrk.upsert_holdings_breakdown_in_supabase,
            df,
            getHldgBrk._mapped_holdings_upload_columns(pd.DataFrame(rows)),
        )

    def insert(self, record):
        self.writes += 1
        self.rows.append(dict(record, id=max((row["id"] for row in self.rows), default=0) + 1))

    def update(self, row_id, record):
        self.writes += 1
        next(row for row in self.rows if row["id"] == row_id).update(record)

    def delete(self, row_id):
        self.writes += 1
        self.rows = [row for row in self.rows if row["id"] != row_id]

    def sync(self, orders):
        return self.run(getHldgBrk.update_holdings_breakdown_from_orders, orders)

    def run(self, function, *args, **kwargs):
        with (
            patch.object(getHldgBrk, "load_holdings_breakdown_from_supabase", self.load),
            patch.object(getHldgBrk, "load_holdings_breakdown_for_symbols", self.load),
            patch.object(getHldgBrk, "insert_holdings_breakdown_row", self.insert),
            patch.object(getHldgBrk, "update_holdings_breakdown_row", self.update),
            patch.object(getHldgBrk, "delete_holdings_breakdown_row", self.delete),
            patch.object(getHldgBrk, "sync_exited_holdings_index", return_value=0),
        ):
            return function(*args, **kwargs)

    def summary(self, symbol):
        return next(
            row for row in self.rows if row["symbol"] == symbol and row["row_type"] == "SUMMARY"
        )

    def exits(self):
        return [
            (row["batch_price"], row["exit_qty"], row["exit_price"])
            for row in self.rows
            if row["row_type"] == "BATCH" and row.get("holding_status") == "Exited"
        ]


def make_order(order_id, side, quantity, price, *, symbol="ABC", product="CNC", exchange="NSE"):
    return {
        "order_id": order_id,
        "tradingsymbol": symbol,
        "transaction_type": side,
        "filled_quantity": quantity,
        "average_price": price,
        "product": product,
        "exchange": exchange,
        "status": "COMPLETE",
        "order_timestamp": f"{date.today().isoformat()} 10:00:0{order_id[-1]}",
    }


def summary_row(quantity, **extra):
    return {"row_type": "SUMMARY", "symbol": "ABC", "total_qty": quantity, "buy_avg": 100.0, **extra}


def batch_row(quantity, price, trade_date="2026-01-01", **extra):
    return {
        "row_type": "BATCH",
        "symbol": "ABC",
        "batch_qty": quantity,
        "batch_price": price,
        "trade_date": trade_date,
        **extra,
    }


class TodayOrderSyncTests(unittest.TestCase):
    def test_buy_and_fifo_sell_are_saved_once(self):
        table = FakeBreakdownTable(
            [summary_row(10), batch_row(5, 90.0, "2026-02-01"), batch_row(5, 100.0, "2026-01-01")]
        )
        orders = [make_order("o2", "SELL", 7, 120.0), make_order("o1", "BUY", 3, 110.0)]

        self.assertEqual(table.sync(orders), (["ABC"], []))
        self.assertEqual(table.exits(), [(100.0, 5, 120.0)])
        self.assertEqual(table.summary("ABC")["total_qty"], 6)
        self.assertEqual(table.summary("ABC")["buy_avg"], 100.0)  # (3*90 + 3*110) / 6

        writes = table.writes
        self.assertEqual(table.sync(orders), ([], []))
        self.assertEqual(table.writes, writes)
        self.assertTrue(
            getHldgBrk.build_holdings_breakdown_order_suggestions(orders, table.load()).empty
        )
        self.assertEqual(
            {getHldgBrk.order_breakdown_status(order, table.load()) for order in orders}, {"Saved"}
        )

    def test_batch_is_exited_only_after_its_last_share_is_sold(self):
        table = FakeBreakdownTable([summary_row(10), batch_row(10, 100.0)])
        first, second = make_order("o1", "SELL", 4, 120.0), make_order("o2", "SELL", 6, 130.0)
        table.sync([first])
        self.assertEqual(len(table.rows), 2)
        self.assertEqual(table.exits(), [])
        self.assertEqual(table.summary("ABC")["total_qty"], 6)

        table.sync([first, second])
        self.assertEqual(len(table.rows), 2)
        self.assertEqual(table.exits(), [(100.0, 6, 130.0)])
        self.assertEqual(table.summary("ABC")["holding_status"], "Exited")

        writes = table.writes
        table.sync([first, second])
        self.assertEqual(table.writes, writes)

    def test_next_sync_repairs_summary_left_stale_by_a_failed_save(self):
        for side, total_qty, buy_avg in (("SELL", 6, 100.0), ("BUY", 14, 102.86)):
            with self.subTest(side):
                table = FakeBreakdownTable([summary_row(10), batch_row(10, 100.0)])
                orders = [make_order("o1", side, 4, 110.0)]
                target = "_recalculate_or_create_holdings_summary"
                with patch.object(getHldgBrk, target, side_effect=RuntimeError("offline")):
                    _, notices = table.sync(orders)
                self.assertIn("offline", notices[0])
                self.assertEqual(table.summary("ABC")["total_qty"], 10)

                self.assertEqual(table.sync(orders), (["ABC"], []))
                self.assertEqual(table.summary("ABC")["total_qty"], total_qty)
                self.assertAlmostEqual(table.summary("ABC")["buy_avg"], buy_avg, places=2)

    def test_exits_saved_in_the_old_format_are_not_repeated(self):
        table = FakeBreakdownTable(
            [
                summary_row(6),
                batch_row(6, 100.0),
                batch_row(4, 100.0, holding_status="Exited", exit_qty=4, source_order_ids="o1"),
            ]
        )
        self.assertEqual(table.sync([make_order("o1", "SELL", 4, 120.0)]), ([], []))
        self.assertEqual(table.writes, 0)

    def test_intraday_cnc_round_trip_is_recorded_as_exited(self):
        table = FakeBreakdownTable([])
        orders = [make_order("o1", "BUY", 5, 100.0), make_order("o2", "SELL", 5, 104.0)]
        table.sync(orders)
        self.assertEqual(table.exits(), [(100.0, 5, 104.0)])
        self.assertEqual(table.summary("ABC")["holding_status"], "Exited")

    def test_non_holding_orders_are_ignored(self):
        table = FakeBreakdownTable([])
        orders = [
            make_order("o1", "BUY", 5, 100.0, product="MIS"),
            make_order("o2", "BUY", 75, 100.0, product="NRML", exchange="NFO"),
        ]
        self.assertEqual(table.sync(orders), ([], []))
        self.assertEqual(table.rows, [])

    def test_unmatched_sell_is_left_for_review(self):
        table = FakeBreakdownTable([summary_row(3), batch_row(3, 100.0)])
        affected, notices = table.sync([make_order("o1", "SELL", 5, 120.0)])
        self.assertEqual(affected, [])
        self.assertIn("3 of the 5 CNC", notices[0])
        self.assertEqual(table.writes, 0)

    def test_mtf_summary_totals_every_batch(self):
        table = FakeBreakdownTable([])
        table.sync(
            [
                make_order("o1", "BUY", 5, 100.0, product="MTF"),
                make_order("o2", "BUY", 5, 110.0, product="MTF"),
            ]
        )
        self.assertEqual(table.summary("ABC")["total_qty"], 10)
        self.assertEqual(table.summary("ABC")["buy_avg"], 105.0)

    def test_buy_does_not_overwrite_summary_without_batches(self):
        table = FakeBreakdownTable([summary_row(10, trade_type="MTF")])
        affected, notices = table.sync([make_order("o1", "BUY", 5, 100.0, product="MTF")])
        self.assertEqual(affected, [])
        self.assertIn("no batches", notices[0])
        self.assertEqual(table.summary("ABC")["total_qty"], 10)


def exited(quantity, exit_date="2026-02-01", **extra):
    return {"holding_status": "Exited", "exit_qty": quantity, "exit_price": 120.0, "exit_date": exit_date, **extra}


def held_rows(table):
    return [row for row in table.rows if row.get("holding_status") != "Exited"]


class SharedSaveTests(unittest.TestCase):
    def summaries(self, table):
        return [
            (row.get("trade_type"), row["total_qty"], row["buy_avg"], row.get("holding_status"))
            for row in table.rows
            if row["row_type"] == "SUMMARY"
        ]

    def edit(self, table, row_id, **values):
        original = getHldgBrk.build_breakdown_editor_rows(table.load())
        edited = original.copy()
        for column, value in values.items():
            edited.loc[edited["_row_id"].eq(str(row_id)), column.replace("_", " ")] = value
        plan = getHldgBrk.plan_breakdown_edits(original, edited)
        if not plan["errors"]:
            table.update = lambda key, record, rows=table: next(
                row for row in rows.rows if row["id"] == int(key)
            ).update(record)
            table.run(getHldgBrk.save_breakdown_edits, original, plan, {})
        return plan["errors"]

    def test_each_trade_type_exits_on_its_own(self):
        table = FakeBreakdownTable([])
        orders = [make_order("o1", "BUY", 5, 100.0), make_order("o2", "BUY", 5, 110.0, product="MTF")]
        table.sync(orders)
        orders.append(make_order("o3", "SELL", 5, 120.0, product="MTF"))
        self.assertEqual(table.sync(orders), (["ABC"], []))
        self.assertEqual(self.summaries(table), [("CNC", 5, 100.0, "Hldg"), ("MTF", 0, 0.0, "Exited")])
        orders.append(make_order("o4", "BUY", 2, 130.0, product="MTF"))
        table.sync(orders)
        self.assertEqual(self.summaries(table)[1:], [("MTF", 0, 0.0, "Exited"), ("MTF", 2, 130.0, "Hldg")])
        writes = table.writes
        self.assertEqual(table.sync(orders), ([], []))
        self.assertEqual(table.writes, writes)

    def test_changing_a_batch_trade_type_moves_it_between_summaries(self):
        table = FakeBreakdownTable(
            [summary_row(5, trade_type="CNC"), batch_row(3, 100.0, trade_type="CNC"), batch_row(2, 100.0, trade_type="CNC")]
        )
        self.assertEqual(self.edit(table, 2, Trade_Type="MTF"), [])
        self.assertEqual(self.summaries(table), [("CNC", 2, 100.0, "Hldg"), ("MTF", 3, 100.0, "Hldg")])
        # The CNC summary has no batches left, so the MTF one takes over.
        self.assertEqual(self.edit(table, 3, Trade_Type="MTF"), [])
        self.assertEqual(self.summaries(table), [("MTF", 5, 100.0, "Hldg")])
        # A stock with one summary keeps that row.
        for row_id in (2, 3):
            self.assertEqual(self.edit(table, row_id, Trade_Type="CNC"), [])
        self.assertEqual(self.summaries(table), [("CNC", 5, 100.0, "Hldg")])

    def test_undoing_an_exit_reopens_its_summary(self):
        table = FakeBreakdownTable(
            [
                summary_row(5, trade_type="CNC"), batch_row(5, 100.0, trade_type="CNC"),
                summary_row(0, trade_type="MTF", **exited(4)), batch_row(4, 90.0, trade_type="MTF", **exited(4)),
            ]
        )
        self.assertEqual(self.edit(table, 4, Status=None), [])
        self.assertEqual(self.summaries(table), [("CNC", 5, 100.0, "Hldg"), ("MTF", 4, 90.0, "Hldg")])

    def test_old_combined_summaries_are_split(self):
        for trade_type in ("CNC + MTF", "CNC", "MTF", None):
            with self.subTest(trade_type):
                table = FakeBreakdownTable(
                    [
                        summary_row(9, trade_type=trade_type),
                        batch_row(5, 100.0, trade_type="CNC"),
                        batch_row(1, 0.0, trade_type="BONUS"),
                        batch_row(3, 90.0, trade_type="MTF"),
                    ]
                )
                self.assertIn(
                    "After saving: CNC 6 @ 83.33, MTF 3 @ 90.00",
                    getHldgBrk._summary_update_note("ABC", table.load()).replace("MTF 3 @ 90.00, CNC 6 @ 83.33", "CNC 6 @ 83.33, MTF 3 @ 90.00"),
                )
                table.run(getHldgBrk.write_breakdown_rows, {}, recalculate={"ABC"})
                self.assertEqual(
                    [row[:2] for row in sorted(self.summaries(table))], [("CNC", 6), ("MTF", 3)]
                )
                self.assertEqual(getHldgBrk._summary_update_note("ABC", table.load()), "")
                self.assertTrue(getHldgBrk._summary_matches_batches(table.load()))
                groups = getHldgBrk.group_breakdown_rows(getHldgBrk.build_breakdown_editor_rows(table.load()))
                self.assertEqual(sorted(len(batches) for _, _, batches in groups), [1, 2])
                comparison = getHldgBrk.build_holdings_comparison(
                    pd.DataFrame([{"tradingsymbol": "ABC", "quantity": 6, "mtf": {"quantity": 3}}]), table.load()
                )
                self.assertEqual(comparison.loc[0, "Status"], "Matches")

    def test_other_trade_type_does_not_touch_a_summary_without_batches(self):
        table = FakeBreakdownTable([summary_row(10, trade_type="MTF")])
        self.assertEqual(table.sync([make_order("o1", "BUY", 5, 90.0)]), (["ABC"], []))
        self.assertEqual(self.summaries(table), [("MTF", 10, 100.0, None), ("CNC", 5, 90.0, "Hldg")])

    def test_new_rows_get_a_trade_type_and_status(self):
        table = FakeBreakdownTable([])
        table.sync([make_order("o1", "BUY", 5, 100.0)])
        self.assertEqual({(row["trade_type"], row["holding_status"]) for row in table.rows}, {("CNC", "Hldg")})
        table.sync([make_order("o1", "BUY", 5, 100.0), make_order("o2", "BUY", 5, 110.0, product="MTF")])
        self.assertEqual([row["trade_type"] for row in table.rows if row["row_type"] == "BATCH"], ["CNC", "MTF"])
        self.assertEqual(self.summaries(table), [("CNC", 5, 100.0, "Hldg"), ("MTF", 5, 110.0, "Hldg")])

    def test_sells_only_use_batches_of_the_same_trade_type(self):
        table = FakeBreakdownTable(
            [summary_row(10), batch_row(5, 90.0, trade_type="CNC"), batch_row(5, 100.0, "2026-02-01", trade_type="MTF")]
        )
        table.sync([make_order("o1", "SELL", 3, 120.0, product="MTF")])
        self.assertEqual([row["batch_qty"] for row in table.rows[1:3]], [5, 2])
        writes = table.writes
        _, notices = table.sync([make_order("o2", "SELL", 3, 120.0, product="MTF")])
        self.assertIn("2 of the 3 MTF", notices[0])
        self.assertEqual(table.writes, writes)

    def test_buying_an_exited_stock_again_creates_a_new_summary(self):
        for with_batch in (True, False):
            with self.subTest(with_batch=with_batch):
                old = [summary_row(0, trade_date="2026-01-01", **exited(5))]
                if with_batch:
                    old.append(batch_row(5, 100.0, **exited(5)))
                table = FakeBreakdownTable(old)
                before = [dict(row) for row in table.rows]
                buy = make_order("o1", "BUY", 4, 150.0)
                self.assertEqual(table.sync([buy]), (["ABC"], []))
                self.assertEqual(table.rows[: len(old)], before)
                new_batch, new_summary = table.rows[len(old):]
                self.assertEqual((new_summary["row_type"], new_summary["total_qty"]), ("SUMMARY", 4))
                self.assertEqual((new_summary["holding_status"], new_summary["buy_avg"]), ("Hldg", 150.0))
                writes = table.writes
                table.sync([buy])
                self.assertEqual(table.writes, writes)

                editor_df = getHldgBrk.build_breakdown_editor_rows(table.load())
                groups = getHldgBrk.group_breakdown_rows(editor_df)
                self.assertEqual([len(batches) for _, _, batches in groups], [1, int(with_batch)])
                old_ids = [str(row["id"]) for row in table.rows[: len(old)]]
                remaining = editor_df[editor_df["_row_id"].isin(old_ids)]
                plan = getHldgBrk.plan_breakdown_edits(editor_df, remaining)
                self.assertEqual(plan["errors"], [])

                table.sync([buy, make_order("o2", "SELL", 4, 160.0)])
                self.assertEqual(table.rows[: len(old)], before)
                self.assertEqual([row for row in held_rows(table)], [])

    def test_interrupted_second_buy_still_creates_its_summary(self):
        table = FakeBreakdownTable([summary_row(0, **exited(5)), batch_row(5, 100.0, **exited(5))])
        buy = make_order("o1", "BUY", 4, 150.0)
        with patch.object(getHldgBrk, "_recalculate_or_create_holdings_summary", side_effect=RuntimeError("offline")):
            table.sync([buy])
        table.sync([buy])
        self.assertEqual(table.rows[0]["holding_status"], "Exited")
        self.assertEqual([row["total_qty"] for row in held_rows(table) if row["row_type"] == "SUMMARY"], [4])

    def test_entries_never_change_existing_batches(self):
        table = FakeBreakdownTable([summary_row(5), batch_row(5, 100.0, trade_type="MTF")])
        entry = {"Symbol": "abc", "Date": date(2026, 1, 1), "Qty": 5, "Price": 100.0, "Trade Type": "", "Exit?": False}
        table.run(getHldgBrk._insert_added_breakdown_entries, pd.DataFrame([entry]), {})
        self.assertEqual([row["trade_type"] for row in table.rows if row["row_type"] == "BATCH"], ["MTF", "CNC"])
        self.assertEqual([row[:2] for row in self.summaries(table)], [("CNC", 5), ("MTF", 5)])
        for change in ({"Qty": -1}, {"Price": 0.0}, {"Exit?": True}):
            with self.assertRaises(ValueError):
                table.run(getHldgBrk._insert_added_breakdown_entries, pd.DataFrame([{**entry, **change}]), {})
        self.assertEqual(len(table.rows), 4)

    def test_summary_without_batches_keeps_its_shares(self):
        entry = {"Symbol": "ABC", "Date": date(2026, 1, 1), "Qty": 4, "Price": 100.0, "Trade Type": "CNC", "Exit?": False}
        table = FakeBreakdownTable([summary_row(10)])
        with self.assertRaisesRegex(ValueError, "without batches"):
            table.run(getHldgBrk._insert_added_breakdown_entries, pd.DataFrame([entry]), {})
        sold = {**entry, "Exit?": True, "Exit Date": date(2026, 2, 1), "Exit Qty": 4, "Exit Price": 120.0}
        table.run(getHldgBrk._insert_added_breakdown_entries, pd.DataFrame([sold]), {})
        self.assertEqual(table.summary("ABC")["total_qty"], 10)

    def test_upload_leaves_exited_and_other_trade_types_alone(self):
        table = FakeBreakdownTable(
            [
                summary_row(5),
                batch_row(5, 100.0, trade_type="MTF"),
                batch_row(2, 90.0, **exited(2)),
            ]
        )
        before = [dict(row) for row in table.rows[1:]]
        batch = {"Row Type": "BATCH", "Symbol": "ABC", "Date": "2026-01-01"}
        rows = [
            {"Row Type": "SUMMARY", "Symbol": "ABC", "Total Qty": 99, "Buy Avg": 1.0},
            {**batch, "Batch Qty": 3, "Batch Price": 100.0, "Trade Type": "CNC"},
            {**batch, "Batch Qty": 7, "Batch Price": 90.0},
        ]
        notices = table.upload(*rows)
        self.assertIn("already Exited", " ".join(notices))
        self.assertEqual(table.rows[1:3], before)
        self.assertEqual([(row["batch_qty"], row["trade_type"]) for row in table.rows[3:4]], [(3, "CNC")])
        self.assertEqual([row[:2] for row in self.summaries(table)], [("CNC", 3), ("MTF", 5)])
        table.upload(*rows)
        self.assertEqual(len(table.rows), 5)

    def test_upload_creates_and_updates_a_stock(self):
        table = FakeBreakdownTable([])
        rows = [
            {"Row Type": "SUMMARY", "Symbol": "NEW", "Sector": "Banks", "Total Qty": 4, "Buy Avg": 10.0, "Trade Type": None},
            {"Row Type": "BATCH", "Symbol": "NEW", "Date": "2026-01-01", "Batch Qty": 4, "Batch Price": 10.0, "Trade Type": None},
        ]
        self.assertEqual(table.upload(*rows), [])
        self.assertEqual(sorted(row["row_type"] for row in table.rows), ["BATCH", "SUMMARY"])
        self.assertEqual({(row["trade_type"], row["holding_status"]) for row in table.rows}, {("CNC", "Hldg")})
        rows[1]["Batch Qty"] = 6
        table.upload(*rows)
        self.assertEqual((len(table.rows), table.summary("NEW")["total_qty"]), (2, 6))

    def test_blanks_are_filled_without_guessing_mtf(self):
        table = FakeBreakdownTable(
            [
                summary_row(5), batch_row(5, 100.0),
                {**summary_row(4), "symbol": "MIX"}, {**batch_row(4, 10.0), "symbol": "MIX"},
                {**summary_row(3, trade_type="SWING", holding_status="Review"), "symbol": "OWN"},
                {**batch_row(3, 10.0, trade_type="SWING", holding_status="Review"), "symbol": "OWN"},
                {**summary_row(2, sector="OPTIONS"), "symbol": "OPT"},
                {**summary_row(0, **exited(2)), "symbol": "OLD"},
            ]
        )
        holdings_df = pd.DataFrame([{"tradingsymbol": "MIX", "quantity": 0, "mtf": {"quantity": 4}}])
        blanks_df = getHldgBrk.plan_breakdown_blanks(table.load(), holdings_df)
        self.assertNotIn("OWN", set(blanks_df["Symbol"]))
        values = blanks_df.set_index("_row_id")
        self.assertEqual(values.loc[[1, 2, 3, 4], "Trade Type"].tolist(), ["CNC", "CNC", "", ""])
        self.assertIn("Kite has 4 MTF", values.loc[4, "Note"])
        self.assertEqual(values.loc[[7, 8], "Trade Type"].tolist(), ["", "CNC"])

    def test_one_save_stores_all_of_a_stocks_rows(self):
        table = FakeBreakdownTable(
            [
                summary_row(9), batch_row(5, 100.0), batch_row(3, 90.0), batch_row(1, 80.0, **exited(1)),
                {**summary_row(2), "symbol": "OTHER"}, {**batch_row(2, 10.0), "symbol": "OTHER"},
            ]
        )
        other = [dict(row) for row in table.rows[4:]]
        original = getHldgBrk.build_breakdown_editor_rows(table.load())
        changes = {
            "2": {"Trade Type": "CNC", "Batch Qty": 6, "Status": "hldg"},
            "3": {"Trade Type": "MTF"},
            "4": {"Trade Type": "CNC"},
        }
        plan = getHldgBrk.plan_symbol_save(original, changes, "ABC", table.load(["ABC"]))
        self.assertEqual((plan["errors"], plan["symbols"]), ([], {"ABC"}))
        table.update = lambda key, record: next(
            row for row in table.rows if row["id"] == int(key)
        ).update(record)
        table.run(getHldgBrk.save_breakdown_edits, original, plan, {})
        self.assertEqual(self.summaries(table)[0], ("CNC", 6, 100.0, "Hldg"))
        self.assertEqual(self.summaries(table)[2], ("MTF", 3, 90.0, "Hldg"))
        self.assertEqual(
            [(row["trade_type"], row.get("holding_status")) for row in table.rows[1:4]],
            [("CNC", "Hldg"), ("MTF", None), ("CNC", "Exited")],
        )
        self.assertEqual(table.rows[4:6], other)
        original = getHldgBrk.build_breakdown_editor_rows(table.load())
        plan = getHldgBrk.plan_symbol_save(original, {}, "ABC", table.load(["ABC"]))
        self.assertFalse(plan["updates"] or plan["recalculate"])

    def save_symbol(self, table, changes):
        original = getHldgBrk.build_breakdown_editor_rows(table.load())
        plan = getHldgBrk.plan_symbol_save(original, changes, "ABC", table.load(["ABC"]))
        if not plan["errors"]:
            update = table.update
            with patch.object(table, "update", lambda key, record: update(int(key), record)):
                table.run(getHldgBrk.save_breakdown_edits, original, plan, {})
        return " ".join(plan["errors"])

    def test_summary_status_and_type_can_be_typed_when_they_match_the_batches(self):
        for total in (0, 15):  # A summary left with an old quantity is cleared too.
            with self.subTest(total=total):
                table = FakeBreakdownTable(
                    [
                        summary_row(total, holding_status="", trade_type=None),
                        batch_row(5, 242.0, **exited(5)), batch_row(10, 85.5, **exited(10)),
                    ]
                )
                changes = {
                    "1": {"Status": "Exited", "Trade Type": "CNC"},
                    "2": {"Trade Type": "CNC"},
                    "3": {"Trade Type": "CNC"},
                }
                self.assertEqual(self.save_symbol(table, changes), "")
                self.assertEqual(self.summaries(table), [("CNC", 0, 0.0, "Exited")])
                self.assertEqual([row["trade_type"] for row in table.rows], ["CNC"] * 3)
                self.assertIn("so it can't be held", self.save_symbol(table, {"1": {"Status": "Hldg"}}))

    def test_summary_can_be_exited_together_with_its_last_batch(self):
        table = FakeBreakdownTable([summary_row(5, trade_type="CNC"), batch_row(5, 100.0, trade_type="CNC")])
        exit_values = {
            "Status": "Exited", "Exit Date": "2026-03-01", "Exit Qty": 5, "Exit Price": 150.0,
        }
        self.assertIn("while it has held batches", self.save_symbol(table, {"1": {"Status": "Exited"}}))
        self.assertEqual(self.save_symbol(table, {"1": {"Status": "Exited"}, "2": exit_values}), "")
        self.assertEqual(self.summaries(table), [("CNC", 0, 0.0, "Exited")])
        self.assertEqual(self.save_symbol(table, {"1": {"Status": "Hldg"}, "2": {"Status": "Hldg"}}), "")
        self.assertEqual(self.summaries(table), [("CNC", 5, 100.0, "Hldg")])

    def test_summary_type_must_match_its_batches(self):
        table = FakeBreakdownTable([summary_row(5, trade_type="CNC"), batch_row(5, 100.0, trade_type="CNC")])
        self.assertIn("its batches are CNC", self.save_symbol(table, {"1": {"Trade Type": "MTF"}}))
        self.assertEqual(self.save_symbol(table, {"1": {"Trade Type": None}}), "")
        self.assertEqual(self.summaries(table), [("CNC", 5, 100.0, "Hldg")])
        changes = {"1": {"Trade Type": "mtf"}, "2": {"Trade Type": "mtf"}}
        self.assertEqual(self.save_symbol(table, changes), "")
        self.assertEqual(self.summaries(table), [("MTF", 5, 100.0, "Hldg")])

    def test_one_invalid_row_blocks_the_stocks_save(self):
        table = FakeBreakdownTable([summary_row(8), batch_row(5, 100.0), batch_row(3, 90.0)])
        original = getHldgBrk.build_breakdown_editor_rows(table.load())
        changes = {"2": {"Batch Qty": 6}, "3": {"Batch Qty": 0}}
        plan = getHldgBrk.plan_symbol_save(original, changes, "ABC", table.load())
        self.assertIn("whole Batch Qty above 0", " ".join(plan["errors"]))


class KiteComparisonTests(unittest.TestCase):
    def compare(self, kite_quantity, breakdown_quantity, orders=(), summary_quantity=None):
        """Compare a holding whose orders are already part of the breakdown quantity."""
        source_ids = ",".join(
            order["order_id"] + (f":{order['filled_quantity']}" if order["transaction_type"] == "SELL" else "")
            for order in orders
        )
        self.breakdown_df = pd.DataFrame(
            [
                summary_row(breakdown_quantity if summary_quantity is None else summary_quantity),
                batch_row(breakdown_quantity, 100.0, id=2, source_order_ids=source_ids),
            ]
        )
        self.holdings_df = pd.DataFrame(
            [{"tradingsymbol": "ABC", "quantity": kite_quantity, "average_price": 100.0}]
        )
        self.orders = list(orders)
        comparison = getHldgBrk.build_holdings_comparison(
            self.holdings_df, self.breakdown_df, self.orders
        )
        self.assertEqual(len(comparison), 1)
        return comparison.loc[0, "Status"], comparison.loc[0, "Difference"]

    def suggestions(self):
        return getHldgBrk.build_holdings_breakdown_reconciliation_suggestions(
            self.holdings_df, self.breakdown_df, orders=self.orders
        )

    def test_todays_trades_match_before_and_after_kite_settles_them(self):
        buy, sell = make_order("o1", "BUY", 5, 100.0), make_order("o2", "SELL", 3, 100.0)
        for orders, expected in (([buy], 15), ([sell], 7), ([buy, sell], 12)):
            for kite_quantity in (10, expected):
                with self.subTest(expected=expected, kite=kite_quantity):
                    status, difference = self.compare(kite_quantity, expected, orders)
                    self.assertTrue(status.startswith("Matches"))
                    self.assertEqual(difference, 0)
                    self.assertTrue(self.suggestions().empty)

    def test_difference_on_a_traded_stock_is_shown_without_a_suggestion(self):
        status, difference = self.compare(20, 15, [make_order("o1", "BUY", 3, 100.0)])
        self.assertIn("Kite has 5 more; traded today", status)
        self.assertEqual(difference, 5)
        self.assertTrue(self.suggestions().empty)

    def test_differences_and_summary_mismatch_are_reported(self):
        self.assertEqual(self.compare(10, 10), ("Matches", 0))
        self.assertEqual(self.compare(8, 10), ("Kite has 2 fewer", -2))
        self.assertEqual(len(self.suggestions()), 1)
        self.assertEqual(self.compare(10, 10, summary_quantity=9), ("Summary differs from batches", 0))

    def test_stocks_without_an_isin_are_compared_separately(self):
        breakdown_df = pd.DataFrame(
            [
                {**row, "symbol": symbol, "isin": float("nan")}
                for symbol in ("ABC", "XYZ")
                for row in (summary_row(5), batch_row(5, 100.0))
            ]
        )
        holdings_df = pd.DataFrame(
            [{"tradingsymbol": symbol, "isin": "", "quantity": 5} for symbol in ("ABC", "XYZ")]
        )
        comparison = getHldgBrk.build_holdings_comparison(holdings_df, breakdown_df)
        self.assertEqual(comparison["Symbol"].tolist(), ["ABC", "XYZ"])
        self.assertEqual(comparison["Status"].tolist(), ["Matches", "Matches"])

    def test_unsaved_sell_needs_review(self):
        order = make_order("o1", "SELL", 5, 120.0)
        breakdown_df = pd.DataFrame([summary_row(3), batch_row(3, 100.0, id=2)])
        pending = getHldgBrk.build_holdings_breakdown_order_suggestions([order], breakdown_df)
        comparison = getHldgBrk.build_holdings_comparison(
            pd.DataFrame([{"tradingsymbol": "ABC", "quantity": 0}]), breakdown_df, [order], pending
        )
        self.assertEqual(comparison.loc[0, "Status"], "Today's order needs review")

    def test_missing_share_price(self):
        for kite_average, price in ((110.0, 160.0), (83.33, 0.0), (50.0, None), (0.0, None)):
            with self.subTest(kite_average):
                self.compare(12, 10)
                self.holdings_df["average_price"] = kite_average
                suggested = self.suggestions().loc[0, "Price"]
                if price is None:
                    self.assertTrue(pd.isna(suggested))
                else:
                    self.assertEqual(suggested, price)


class BreakdownEditorTests(unittest.TestCase):
    def setUp(self):
        self.use(
            summary_row(15),
            batch_row(10, 100.0, "2026-01-01", source_order_ids="old"),
            batch_row(5, 130.0, "2026-02-01"),
            {**summary_row(4), "symbol": "SOLO", "trade_type": "MTF"},
        )

    def use(self, *rows):
        self.table = FakeBreakdownTable(rows)
        self.table.update = lambda row_id, record, update=self.table.update: update(int(row_id), record)
        self.table.delete = lambda row_id, delete=self.table.delete: delete(int(row_id))
        self.original = getHldgBrk.build_breakdown_editor_rows(self.table.load())

    def edit(self, row_id=None, **values):
        """Return the table with one row changed, or with a new row when row_id is None."""
        values = {key.replace("_", " "): value for key, value in values.items()}
        edited = self.original.copy()
        if row_id is None:
            return pd.concat([edited, pd.DataFrame([values])], ignore_index=True)
        for column, value in values.items():
            edited.loc[edited["_row_id"].eq(str(row_id)), column] = value
        return edited

    def without(self, *row_ids):
        return self.original[~self.original["_row_id"].isin([str(row_id) for row_id in row_ids])]

    def errors(self, edited, today_order_ids=None):
        return " ".join(
            getHldgBrk.plan_breakdown_edits(self.original, edited, today_order_ids)["errors"]
        )

    def save(self, edited):
        plan = getHldgBrk.plan_breakdown_edits(self.original, edited)
        self.assertEqual(plan["errors"], [])
        self.table.run(getHldgBrk.save_breakdown_edits, self.original, plan, {})

    def row(self, row_id):
        return next(row for row in self.table.rows if row["id"] == row_id)

    def test_all_rows_are_shown_and_unchanged_rows_are_not_written(self):
        self.use(summary_row(0, holding_status="Exited"), batch_row(4, 100.0, holding_status="Exited", exit_qty=4, exit_price=120.0))
        self.assertEqual(self.original["Row Type"].tolist(), ["SUMMARY", "BATCH"])
        self.assertEqual(self.original.loc[1, "P&L"], 80.0)
        plan = getHldgBrk.plan_breakdown_edits(self.original, self.edit(Symbol=None))
        self.assertFalse(plan["updates"] or plan["inserts"] or plan["deletes"] or plan["errors"])

    def test_change_add_and_delete_update_the_summary(self):
        self.save(self.edit(2, Batch_Qty=8))
        self.assertEqual(self.table.summary("ABC")["total_qty"], 13)
        self.assertEqual(self.row(2)["source_order_ids"], "old")
        self.setUp()
        self.save(self.edit(Symbol="abc", Date=pd.Timestamp("2026-03-01"), Batch_Qty=5, Batch_Price=160.0))
        self.assertEqual((self.table.summary("ABC")["total_qty"], self.table.summary("ABC")["buy_avg"]), (20, 122.5))
        self.setUp()
        self.save(self.without(3))
        self.assertEqual((self.table.summary("ABC")["total_qty"], self.table.summary("ABC")["buy_avg"]), (10, 100.0))

    def test_details_only_edit_writes_one_row(self):
        self.save(self.edit(2, Sector="Banks"))
        self.assertEqual((self.table.writes, self.row(2)["sector"]), (1, "Banks"))

    def test_exit_and_reopen_a_batch(self):
        exit_values = {"Status": "Exited", "Exit_Date": pd.Timestamp("2026-03-01"), "Exit_Price": 150.0}
        self.assertIn("Exited needs an Exit Date", self.errors(self.edit(2, Status="Exited")))
        self.assertIn("equal to Batch Qty", self.errors(self.edit(2, Exit_Qty=4, **exit_values)))
        self.save(self.edit(2, Exit_Qty=10, **exit_values))
        self.assertEqual(self.table.summary("ABC")["total_qty"], 5)
        self.assertEqual(self.row(2)["present_value"], 1500.0)
        self.original = getHldgBrk.build_breakdown_editor_rows(self.table.load())
        self.save(self.edit(2, Status=None))
        self.assertEqual(self.table.summary("ABC")["total_qty"], 15)
        self.assertIsNone(self.row(2)["exit_price"])

    def save_batch(self, **values):
        """Save edits of batch 2 as its edit form does; return the errors."""
        plan = getHldgBrk.plan_symbol_save(
            self.original,
            {"2": {key.replace("_", " "): value for key, value in values.items()}},
            "ABC",
            self.table.load(["ABC"]),
        )
        if not plan["errors"]:
            self.table.run(getHldgBrk.save_breakdown_edits, self.original, plan, {})
            self.original = getHldgBrk.build_breakdown_editor_rows(self.table.load())
        return " ".join(plan["errors"])

    def batch_and_summary(self):
        row, summary = self.row(2), self.table.summary("ABC")
        return (
            row["batch_qty"], row["exit_qty"], row["holding_status"],
            summary["total_qty"], round(summary["buy_avg"], 2),
        )

    def test_partial_exits_lower_the_batch_and_summary(self):
        details = {"Exit_Date": pd.Timestamp("2026-03-01"), "Exit_Price": 150.0}
        self.assertEqual(self.save_batch(Exit_Qty=4, **details), "")
        self.assertEqual(self.batch_and_summary(), (6, 4, "Hldg", 11, 113.64))
        # Other edits don't count the exit again.
        self.assertEqual(self.save_batch(Sector="Banks"), "")
        self.assertEqual(self.batch_and_summary(), (6, 4, "Hldg", 11, 113.64))
        # The same exit entered again is another sale.
        self.assertEqual(self.save_batch(Exit_Qty=4, **details), "")
        self.assertEqual(self.batch_and_summary(), (2, 4, "Hldg", 7, 121.43))
        self.assertEqual(self.save_batch(Exit_Qty=1, **details), "")
        self.assertEqual(self.batch_and_summary(), (1, 1, "Hldg", 6, 125.0))
        self.assertEqual(self.save_batch(Status="Hold"), "")
        # The last exit's details are never used for the full exit.
        self.assertIn("Exited needs an Exit Date", self.save_batch(Status="Exited"))
        self.assertEqual(self.save_batch(Status="Exited", Exit_Qty=1, **details), "")
        self.assertEqual(self.batch_and_summary(), (1, 1, "Exited", 5, 130.0))
        self.assertEqual(self.save_batch(Status="Hldg"), "")
        self.assertEqual(self.batch_and_summary(), (1, None, "Hldg", 6, 125.0))

    def test_edit_form_starts_with_blank_exit_fields_for_a_held_batch(self):
        details = {"Exit_Date": pd.Timestamp("2026-03-01"), "Exit_Price": 150.0}
        self.assertEqual(self.save_batch(Exit_Qty=4, **details), "")
        row_df = self.original[self.original["_row_id"].eq("2")]
        form_df, note = getHldgBrk._batch_edit_form(row_df)
        self.assertTrue(form_df[["Exit Date", "Exit Qty", "Exit Price"]].isna().all(axis=None))
        self.assertIn("Last exit: 4 @ 150.00 on 2026-03-01", note)
        typed_df = getHldgBrk._typed_breakdown_rows(form_df)
        self.assertEqual(getHldgBrk.collect_breakdown_grid_edits(form_df, typed_df), ({}, [], []))

    def test_exit_qty_and_status_must_agree(self):
        details = {"Exit_Date": pd.Timestamp("2026-03-01"), "Exit_Price": 150.0}
        before = [dict(row) for row in self.table.rows]
        for status, quantity, message in (
            ("Hldg", 11, "can't be more than the 10"),
            ("Hldg", 10, "Set Status to Exited"),
            ("Exited", 4, "use Hldg"),
            ("Exited", 11, "equal to Batch Qty"),
            ("Hldg", -1, "whole Exit Qty"),
            ("Hldg", 1.5, "whole Exit Qty"),
        ):
            with self.subTest(status=status, quantity=quantity):
                self.assertIn(message, self.save_batch(Status=status, Exit_Qty=quantity, **details))
        self.assertIn("needs an Exit Date", self.save_batch(Exit_Qty=4))
        self.assertEqual(self.table.rows, before)

    def test_an_exited_batch_can_be_corrected_to_a_partial_exit(self):
        details = {"Exit_Date": pd.Timestamp("2026-03-01"), "Exit_Price": 150.0}
        self.assertEqual(self.save_batch(Status="Exited", Exit_Qty=10, **details), "")
        self.assertEqual(self.save_batch(Status="Hldg", Exit_Qty=5), "")
        self.assertEqual(self.batch_and_summary(), (5, 5, "Hldg", 10, 115.0))

    def test_exit_details_are_checked_for_full_and_partial_exits(self):
        valid = {"Exit_Date": pd.Timestamp("2026-03-01"), "Exit_Price": 150.0}
        full, partial = {"Status": "Exited", "Exit_Qty": 10, **valid}, {"Exit_Qty": 4, **valid}
        for values in (full, partial, {**full, "Exit_Price": 0.0}):  # Options can expire worthless.
            self.assertEqual(self.errors(self.edit(2, **values)), "")
        for values in (full, partial):
            for change, message in (
                ({"Exit_Date": pd.Timestamp("2025-12-31")}, "before the buy date"),
                ({"Exit_Date": pd.Timestamp("2999-01-01")}, "in the future"),
                ({"Exit_Date": None}, "needs an Exit Date"),
                ({"Exit_Price": None}, "needs an Exit Date"),
                ({"Exit_Price": -5.0}, "can't be negative"),
                ({"Exit_Qty": -3}, "whole Exit Qty"),
                ({"Exit_Qty": 1.5}, "whole Exit Qty"),
            ):
                with self.subTest(status=values.get("Status"), change=change):
                    self.assertIn(message, self.errors(self.edit(2, **{**values, **change})))

    def test_status_and_trade_type_are_shown_as_stored(self):
        self.use(
            summary_row(10), batch_row(10, 100.0, trade_type="mtf", holding_status="HLDG"),
            {**summary_row(0, holding_status="Exited\r\n", trade_type="CNC"), "symbol": "SOLD"},
        )
        self.assertEqual(self.original["Status"].tolist(), ["", "HLDG", "Exited"])
        self.assertEqual(self.original["Trade Type"].tolist(), ["", "mtf", "CNC"])
        self.assertEqual(
            getHldgBrk.collect_breakdown_grid_edits(self.original, self.original), ({}, [], [])
        )
        self.use(summary_row(10), batch_row(10, 100.0))
        self.save(self.edit(2, Sector="Banks"))
        self.assertEqual((self.row(2)["sector"], self.row(2).get("holding_status")), ("Banks", None))

    def test_missing_status_follows_from_shares_and_batches(self):
        self.use(
            summary_row(0, holding_status=""), batch_row(4, 100.0, **exited(4)),
            {**summary_row(5), "symbol": "SOLD"},
            {**batch_row(5, 100.0, exit_qty=5, exit_price=9.0, exit_date="2026-02-01"), "symbol": "SOLD"},
            {**summary_row(3, holding_status="Exited\r\n"), "symbol": "TYPED"},
            {**summary_row(3, holding_status="HLDG"), "symbol": "UPPER"},
        )
        blanks_df = getHldgBrk.plan_breakdown_blanks(self.table.load(), pd.DataFrame()).set_index("_row_id")
        self.assertEqual(blanks_df.loc[[1, 3, 4], "Status"].tolist(), ["Exited", "Hldg", ""])
        self.assertIn("exit details but no status", blanks_df.loc[4, "Note"])

    def test_usual_terms_are_accepted_in_any_case(self):
        for change in (str.lower, str.upper, str.title):
            for term in ("CNC", "MTF", "BONUS"):
                with self.subTest(change(term)):
                    self.setUp()
                    self.save(self.edit(2, Trade_Type=change(term)))
                    self.assertEqual(self.row(2)["trade_type"], term)
            with self.subTest(change("hldg")):
                self.setUp()
                self.save(self.edit(2, Status=change("hldg"), Sector="Banks"))
                self.assertEqual(self.row(2)["holding_status"], "Hldg")
                self.assertEqual(getHldgBrk._held_status(change("hldg")), "Hldg")
            with self.subTest(change("exited")):
                self.setUp()
                self.save(
                    self.edit(2, Status=change("exited"), Exit_Date=pd.Timestamp("2026-03-01"), Exit_Qty=10, Exit_Price=1.0)
                )
                self.assertEqual(self.row(2)["holding_status"], "Exited")

    def test_saved_lower_case_terms_are_understood(self):
        table = FakeBreakdownTable(
            [
                summary_row(5, trade_type="mtf", holding_status="hldg"),
                batch_row(5, 100.0, trade_type="mtf", holding_status="HLDG"),
                batch_row(2, 90.0, trade_type="cnc", **{**exited(2), "holding_status": "exited"}),
            ]
        )
        table.sync([make_order("o1", "SELL", 2, 120.0, product="MTF")])
        self.assertEqual((table.rows[0]["total_qty"], table.rows[0]["holding_status"]), (3, "Hldg"))
        self.assertEqual((table.rows[1]["batch_qty"], len(table.rows)), (3, 3))

    def test_status_accepts_any_text(self):
        self.save(self.edit(2, Status=" Long term "))
        self.original = getHldgBrk.build_breakdown_editor_rows(self.table.load())
        self.save(self.edit(1, Status="Review"))
        self.assertEqual((self.row(2)["holding_status"], self.row(1)["holding_status"]), ("Long term", "Review"))
        self.assertEqual(self.table.summary("ABC")["total_qty"], 15)

        # Partial sells and recalculated summaries keep the text; selling everything replaces it.
        self.table.sync([make_order("o1", "SELL", 4, 120.0)])
        self.assertEqual((self.row(2)["holding_status"], self.row(1)["holding_status"]), ("Long term", "Review"))
        self.assertEqual(self.table.summary("ABC")["total_qty"], 11)
        self.table.sync([make_order("o1", "SELL", 4, 120.0), make_order("o2", "SELL", 11, 120.0)])
        self.assertEqual((self.row(2)["holding_status"], self.row(1)["holding_status"]), ("Exited", "Exited"))

    def test_exited_status_keeps_its_meaning(self):
        self.assertIn("Exited needs an Exit Date", self.errors(self.edit(2, Status="exited")))
        self.assertIn("while it has held batches", self.errors(self.edit(1, Status="EXITED")))
        self.assertIn("partial exit needs", self.errors(self.edit(2, Status="Hold", Exit_Price=5.0)))
        self.save(
            self.edit(2, Status="EXITED", Exit_Date=pd.Timestamp("2026-03-01"), Exit_Qty=10, Exit_Price=150.0)
        )
        self.assertEqual(self.row(2)["holding_status"], "Exited")
        self.original = getHldgBrk.build_breakdown_editor_rows(self.table.load())
        self.save(self.edit(2, Status="Hold"))
        self.assertEqual((self.row(2)["holding_status"], self.row(2)["exit_qty"]), ("Hold", None))
        self.assertEqual(self.table.summary("ABC")["total_qty"], 15)

    def test_summary_amounts_are_editable_only_without_batches(self):
        self.assertIn("calculated from its batches", self.errors(self.edit(1, Total_Qty=20)))
        self.save(self.edit(4, Total_Qty=6, Buy_Avg=50.0))
        self.assertEqual((self.row(4)["total_qty"], self.row(4)["invested"]), (6, 300.0))
        self.assertIn(
            "holds 4 share(s) without batches",
            self.errors(self.edit(Symbol="SOLO", Date=pd.Timestamp("2026-03-01"), Batch_Qty=1, Batch_Price=9.0)),
        )

    def test_invalid_values_are_rejected(self):
        valid = {"Symbol": "ABC", "Date": pd.Timestamp("2026-03-01"), "Batch_Qty": 5, "Batch_Price": 10.0}
        self.assertEqual(self.errors(self.edit(**valid)), "")
        self.assertEqual(self.errors(self.edit(**{**valid, "Batch_Price": 0.0, "Trade_Type": "BONUS"})), "")
        for change in (
            {"Symbol": None}, {"Date": None}, {"Date": pd.Timestamp("2999-01-01")}, {"Batch_Qty": 0},
            {"Batch_Qty": 1.5}, {"Batch_Price": None}, {"Batch_Price": 0.0}, {"Total_Qty": 5},
            {"Exit_Price": 5.0},
        ):
            with self.subTest(change=change):
                self.assertTrue(self.errors(self.edit(**{**valid, **change})))

    def test_summaries_and_batches_stay_together(self):
        self.assertIn("no batches left", self.errors(self.without(2, 3)))
        self.assertIn("still need the summary", self.errors(self.without(1)))
        self.assertIn("still need the summary", self.errors(self.edit(1, Symbol="NEW")))
        self.assertIn("already has a summary", self.errors(self.edit(4, Symbol="ABC")))
        self.save(self.without(1, 2, 3))
        self.assertEqual([row["symbol"] for row in self.table.rows], ["SOLO"])

    def test_deleting_a_summary_with_its_batches(self):
        self.save(self.without(1, 2, 3))
        self.assertEqual([row["symbol"] for row in self.table.rows], ["SOLO"])

    def test_deleting_one_batch_keeps_the_rest(self):
        self.save(self.without(2))
        self.assertEqual(self.table.summary("ABC")["total_qty"], 5)

    def save_grid(self, edited):
        """Save an edited grid as the page does."""
        changes, inserts, deletes = getHldgBrk.collect_breakdown_grid_edits(self.original, edited)
        plan = getHldgBrk.plan_symbol_save(
            self.original, changes, "ABC", self.table.load(["ABC"]), inserts=inserts, deletes=deletes
        )
        if not plan["errors"]:
            self.table.run(getHldgBrk.save_breakdown_edits, self.original, plan, {})
            self.original = getHldgBrk.build_breakdown_editor_rows(self.table.load())
        return " ".join(plan["errors"])

    def test_one_save_edits_adds_and_deletes_rows(self):
        new_batch = {
            "Symbol": "ABC", "Trade Type": "CNC", "Status": "Hldg",
            "Date": pd.Timestamp("2026-03-01"), "Batch Qty": 4, "Batch Price": 50.0,
        }
        untouched = {"Symbol": "ABC", "Trade Type": "CNC", "Status": "Hldg"}
        edited = self.edit(2, Batch_Qty=8)
        edited = edited[edited["_row_id"].ne("3")]
        edited = pd.concat([edited, pd.DataFrame([new_batch, untouched])], ignore_index=True)
        self.assertEqual(self.save_grid(edited), "")
        self.assertEqual(
            [(row["row_type"], row.get("batch_qty")) for row in self.table.rows if row["symbol"] == "ABC"],
            [("SUMMARY", None), ("BATCH", 8), ("BATCH", 4)],
        )
        self.assertEqual(self.table.summary("ABC")["total_qty"], 12)
        self.assertEqual(self.table.summary("SOLO")["total_qty"], 4)

    def test_one_invalid_row_stops_adds_and_deletes_too(self):
        edited = self.without(3)
        edited = pd.concat([edited, pd.DataFrame([{"Symbol": "ABC", "Batch Qty": 4}])], ignore_index=True)
        before = [dict(row) for row in self.table.rows]
        self.assertIn("enter a Date", self.save_grid(edited))
        self.assertEqual(self.table.rows, before)

    def test_a_new_stock_gets_its_summary(self):
        edited = getHldgBrk.build_breakdown_editor_rows(pd.DataFrame())
        new_batch = {
            "Symbol": "NEW", "Date": pd.Timestamp("2026-03-01"), "Batch Qty": 4, "Batch Price": 50.0,
        }
        for rows in ([], self.table.rows):  # Also with an empty table.
            with self.subTest(rows=len(rows)):
                self.use(*rows)
                changes, inserts, deletes = getHldgBrk.collect_breakdown_grid_edits(
                    edited, pd.concat([edited, pd.DataFrame([new_batch])], ignore_index=True)
                )
                plan = getHldgBrk.plan_symbol_save(
                    self.original, changes, "NEW", pd.DataFrame(), inserts=inserts, deletes=deletes
                )
                self.assertEqual(plan["errors"], [])
                self.table.run(getHldgBrk.save_breakdown_edits, self.original, plan, {})
                summary = self.table.summary("NEW")
                self.assertEqual(
                    (summary["total_qty"], summary["buy_avg"], summary["trade_type"], summary["holding_status"]),
                    (4, 50.0, "CNC", "Hldg"),
                )

    def test_deleting_one_of_two_summaries_needs_its_batches_deleted_too(self):
        self.use(
            summary_row(5, trade_type="CNC"), batch_row(5, 100.0, trade_type="CNC"),
            summary_row(3, trade_type="MTF"), batch_row(3, 100.0, trade_type="MTF"),
        )
        self.assertIn("still need the summary", self.errors(self.without(3)))
        self.assertEqual(self.save_grid(self.without(3, 4)), "")
        self.assertEqual([row["id"] for row in self.table.rows], [1, 2])

    def test_every_row_is_shown_once_with_exited_stocks_last(self):
        self.use(
            {**summary_row(0, holding_status="Exited"), "symbol": "AAA"},
            {**batch_row(2, 5.0, holding_status="Exited", exit_qty=2, exit_price=6.0), "symbol": "AAA"},
            summary_row(5, isin="IN1"),
            {**batch_row(5, 100.0, isin="IN1"), "symbol": "ABC-GB"},
            {**batch_row(1, 1.0), "symbol": "LONE"},
        )
        groups = getHldgBrk.group_breakdown_rows(self.original)
        self.assertEqual(
            [(symbol, len(summary), len(batches)) for symbol, summary, batches in groups],
            [("ABC", 1, 1), ("LONE", 0, 1), ("AAA", 1, 1)],
        )

    def test_new_trade_type_is_saved(self):
        self.save(self.edit(2, Trade_Type="Swing"))
        self.assertEqual(self.row(2)["trade_type"], "SWING")

    def test_renaming_a_summary_renames_its_batches(self):
        self.save(getHldgBrk.apply_breakdown_row_edit(self.original, "1", {"Symbol": "NEW"}))
        self.assertEqual(self.table.summary("NEW")["total_qty"], 15)
        self.assertEqual(len(self.table.rows), 4)

    def test_batches_whose_summary_has_another_symbol_are_protected(self):
        self.use(summary_row(5, isin="IN1"), {**batch_row(5, 100.0, isin="IN1"), "symbol": "ABC-GB"})
        self.assertIn("stored as ABC", self.errors(self.edit(2, Batch_Qty=4)))
        self.assertIn("calculated from its batches", self.errors(self.edit(1, Total_Qty=4)))

    def test_todays_order_links_cannot_be_removed(self):
        for edited in (self.without(2), self.edit(2, Symbol="SOLO"), self.edit(2, Source_Order_IDs="")):
            self.assertIn("today", self.errors(edited, {"old"}))
        self.assertEqual(self.errors(self.edit(2, Batch_Qty=8), {"old"}), "")

    def test_save_stops_when_rows_changed_elsewhere(self):
        for change in (
            lambda: self.table.update(3, {"batch_qty": 4}),
            lambda: self.table.insert(batch_row(1, 90.0)),
        ):
            self.setUp()
            change()
            writes = self.table.writes
            with self.assertRaisesRegex(ValueError, "changed since"):
                self.save(self.edit(2, Batch_Qty=8))
            self.assertEqual(self.table.writes, writes)


if __name__ == "__main__":
    unittest.main()