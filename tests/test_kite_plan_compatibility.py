import os
import unittest
from unittest.mock import Mock, patch

import pandas as pd
import requests
from kiteconnect.exceptions import InputException, PermissionException, TokenException

import holdings_market_data
import kite_analytics
import kite_auth
import portfolio_terminal_component
import setAlerts


class KitePlanCompatibilityTests(unittest.TestCase):
    def test_is_permission_error_detects_kite_permission_errors(self):
        self.assertTrue(kite_auth.is_permission_error(PermissionException("Insufficient permission for that call.")))
        self.assertTrue(kite_auth.is_permission_error(RuntimeError("Insufficient permission for that call.")))
        self.assertFalse(kite_auth.is_permission_error(TokenException("Invalid token.")))
        self.assertFalse(kite_auth.is_permission_error(RuntimeError("Network timeout")))

    def test_clear_auth_state_resets_cached_plan_flags(self):
        session_state = {
            "access_token": "tok",
            kite_auth.KITE_MARKET_DATA_AVAILABLE_KEY: False,
            kite_auth.KITE_HISTORICAL_DATA_AVAILABLE_KEY: False,
        }
        with (
            patch.object(kite_auth.st, "session_state", session_state),
            patch.object(kite_auth.st, "query_params") as query_params,
        ):
            kite_auth.clear_auth_state()

        self.assertEqual(session_state, {})
        query_params.clear.assert_called_once()

    def test_key_is_rejected_only_on_explicit_kite_rejection(self):
        cases = [
            (Mock(status_code=302, text=""), False),
            (Mock(status_code=400, text="Invalid `api_key`."), True),
            (Mock(status_code=400, text="Something else"), False),
            (requests.Timeout("slow"), False),
        ]
        for index, (outcome, expected) in enumerate(cases):
            with self.subTest(index=index), patch.object(
                kite_auth.requests, "get", side_effect=[outcome]
            ):
                self.assertEqual(kite_auth.is_key_rejected(f"test-key-{index}"), expected)

    def _run_historical_check(self, error, *, free_key="free"):
        secrets = {"ZERODHA_API_KEY_FREE": free_key, "ZERODHA_API_SECRET_FREE": free_key}
        session_state = {"access_token": "tok"}
        kite = Mock()
        kite.historical_data.side_effect = error
        with (
            patch.object(kite_auth, "st") as fake_st,
            patch.object(kite_auth, "get_secret_value", side_effect=lambda name: secrets.get(name, "")),
        ):
            fake_st.session_state = session_state
            result = kite_auth.check_historical_access(kite)
        self.assertEqual(kite.historical_data.call_count, 1)
        return result, session_state, fake_st

    def test_historical_check_success_keeps_paid_key(self):
        result, state, _ = self._run_historical_check(None)
        self.assertTrue(result)
        self.assertEqual(state, {"access_token": "tok"})

    def test_historical_check_permission_error_keeps_paid_login(self):
        result, state, fake_st = self._run_historical_check(PermissionException("Insufficient permission"))
        self.assertFalse(result)
        self.assertEqual(state["access_token"], "tok")
        self.assertFalse(state[kite_auth.KITE_HISTORICAL_DATA_AVAILABLE_KEY])
        self.assertNotIn(kite_auth.KITE_USE_FREE_KEY_STATE_KEY, state)
        fake_st.rerun.assert_not_called()

    def test_historical_check_rejected_key_switches_to_free(self):
        _, state, fake_st = self._run_historical_check(InputException("Invalid `api_key`."))
        self.assertEqual(state, {kite_auth.KITE_USE_FREE_KEY_STATE_KEY: True})
        fake_st.rerun.assert_called_once()

    def test_historical_check_expired_session_stays_on_paid_key(self):
        _, state, fake_st = self._run_historical_check(
            TokenException("Incorrect `api_key` or `access_token`.")
        )
        self.assertEqual(state, {})
        fake_st.rerun.assert_called_once()

    def test_historical_check_network_error_changes_nothing(self):
        result, state, fake_st = self._run_historical_check(RuntimeError("Network timeout"))
        self.assertFalse(result)
        self.assertEqual(state, {"access_token": "tok"})
        fake_st.warning.assert_called_once()

    def test_fetch_live_ltp_fails_once_and_skips_repeat_calls(self):
        session_state = {}
        call_count = 0

        def ltp(*_instruments):
            nonlocal call_count
            call_count += 1
            raise PermissionException("Insufficient permission for that call.")

        fake_kite = type("FakeKite", (), {"ltp": staticmethod(ltp)})()
        with (
            patch.object(kite_auth.st, "session_state", session_state),
            patch.dict(os.environ, {"KITE_API_PLAN": "auto"}, clear=False),
            patch.object(kite_auth, "get_secret_value", return_value=""),
        ):
            first = holdings_market_data.fetch_live_ltp(fake_kite, ["RELIANCE"])
            second = holdings_market_data.fetch_live_ltp(fake_kite, ["INFY"])

        self.assertTrue(first.empty)
        self.assertTrue(second.empty)
        self.assertEqual(call_count, 1)
        self.assertFalse(session_state[kite_auth.KITE_MARKET_DATA_AVAILABLE_KEY])

    def test_historic_dashboard_fails_once_on_permission_error(self):
        session_state = {}
        call_count = 0

        def fake_history(_kite, _token, _as_of_date):
            nonlocal call_count
            call_count += 1
            raise PermissionException("Insufficient permission for that call.")

        token_rows = [
            {"Ticker": "RELIANCE", "instrument_token": 1},
            {"Ticker": "INFY", "instrument_token": 2},
        ]
        with (
            patch.object(kite_auth.st, "session_state", session_state),
            patch.object(kite_auth, "get_secret_value", return_value=""),
            patch.object(kite_analytics, "load_analytics_history", side_effect=fake_history),
        ):
            returns_df, ladder_df, failed, close_df = kite_analytics.build_historic_dashboard_frames(
                object(), token_rows, "2026-12-22"
            )
            kite_analytics.build_historic_dashboard_frames(object(), token_rows, "2026-12-22")

        self.assertTrue(returns_df.empty)
        self.assertTrue(ladder_df.empty)
        self.assertEqual(failed, [])
        self.assertTrue(close_df.empty)
        self.assertEqual(call_count, 1)
        self.assertFalse(session_state[kite_auth.KITE_HISTORICAL_DATA_AVAILABLE_KEY])

    def test_price_ladder_skips_paid_calls_when_configured_free(self):
        session_state = {}
        fake_kite = type(
            "FakeKite",
            (),
            {"ltp": lambda self, *_args: self.fail("ltp should not be called")},
        )()
        with (
            patch.object(kite_auth.st, "session_state", session_state),
            patch.object(kite_auth, "get_secret_value", return_value="free"),
            patch.object(
                kite_analytics,
                "load_analytics_history",
                side_effect=AssertionError("historical_data should not be called"),
            ),
        ):
            dashboard_df, movers_df, skipped = kite_analytics.build_price_ladder_and_day_movers_frames(
                fake_kite,
                [{"Ticker": "RELIANCE", "instrument_token": 1}],
                "2026-12-22",
            )

        self.assertTrue(dashboard_df.empty)
        self.assertTrue(movers_df.empty)
        self.assertEqual(skipped, [])

    def test_calculators_keeps_positions_and_contract_metadata_on_permission_error(self):
        session_state = {}

        class FakeKite:
            def positions(self):
                return {
                    "net": [
                        {
                            "tradingsymbol": "NIFTY26DEC24000CE",
                            "quantity": 75,
                            "average_price": 120.0,
                            "last_price": 140.0,
                            "pnl": 1500.0,
                        }
                    ]
                }

            def ltp(self, *_instruments):
                raise PermissionException("Insufficient permission for that call.")

            def quote(self, *_instruments):
                raise PermissionException("Insufficient permission for that call.")

        contracts = {
            "NIFTY26DEC24000CE": {
                "symbol": "NIFTY26DEC24000CE",
                "expiry": "2026-12-31",
                "strike": 24000.0,
                "optionType": "CE",
                "lotSize": 75,
            }
        }
        request = {
            "type": "marketData",
            "requestId": "req-1",
            "symbols": ["NIFTY26DEC24000CE"],
            "equitySymbols": ["RELIANCE"],
            "includeSpots": True,
            "includePositions": True,
        }
        with (
            patch.object(kite_auth.st, "session_state", session_state),
            patch.object(portfolio_terminal_component.st, "session_state", session_state),
            patch.object(kite_auth, "get_secret_value", return_value=""),
            patch.object(
                portfolio_terminal_component,
                "bootstrap_kite_app",
                return_value=(FakeKite(), "k", "s"),
            ),
            patch.object(
                portfolio_terminal_component,
                "_option_contracts_by_symbol",
                return_value=contracts,
            ),
        ):
            live_data = portfolio_terminal_component._fetch_calculators_live_data(request)

        self.assertEqual(len(live_data["positions"]), 1)
        self.assertEqual(live_data["positions"][0]["symbol"], "NIFTY26DEC24000CE")
        self.assertEqual(live_data["options"]["NIFTY26DEC24000CE"]["strike"], 24000.0)
        self.assertIn("paid Kite Connect plan", live_data["error"])
        self.assertFalse(session_state[kite_auth.KITE_MARKET_DATA_AVAILABLE_KEY])

    def test_alerts_ltp_and_context_fail_once_and_create_gives_manual_message(self):
        session_state = {}
        ltp_calls = 0
        history_calls = 0

        class FakeKite:
            def ltp(self, *_instruments):
                nonlocal ltp_calls
                ltp_calls += 1
                raise PermissionException("Insufficient permission for that call.")

        def fake_history(_kite, _token, _as_of_date):
            nonlocal history_calls
            history_calls += 1
            raise PermissionException("Insufficient permission for that call.")

        alerts = [
            {"uuid": "1", "status": "disabled", "lhs_exchange": "NSE", "lhs_tradingsymbol": "RELIANCE"},
            {"uuid": "2", "status": "disabled", "lhs_exchange": "NSE", "lhs_tradingsymbol": "INFY"},
        ]
        inst_df = pd.DataFrame(
            [
                {"tradingsymbol": "RELIANCE", "instrument_token": 1, "exchange": "NSE"},
                {"tradingsymbol": "INFY", "instrument_token": 2, "exchange": "NSE"},
            ]
        )
        with (
            patch.object(kite_auth.st, "session_state", session_state),
            patch.object(setAlerts.st, "session_state", session_state),
            patch.object(kite_auth, "get_secret_value", return_value=""),
            patch.object(setAlerts, "_load_alert_instrument_tokens", return_value=inst_df),
            patch.object(setAlerts, "load_analytics_history", side_effect=fake_history),
        ):
            enriched = setAlerts.enrich_alerts_with_ltp(FakeKite(), alerts)
            setAlerts.enrich_alerts_with_ltp(FakeKite(), alerts)
            setAlerts.enrich_alerts_with_price_context(FakeKite(), enriched)
            setAlerts.enrich_alerts_with_price_context(FakeKite(), enriched)

            with (
                patch.object(
                    setAlerts,
                    "create_alert",
                    side_effect=RuntimeError("The rule condition is already met"),
                ),
                self.assertRaisesRegex(RuntimeError, "adjust the trigger price manually"),
            ):
                setAlerts._create_alert_with_condition_adjustment(
                    FakeKite(),
                    "key",
                    "token",
                    {
                        "name": "Test",
                        "lhs_exchange": "NSE",
                        "lhs_tradingsymbol": "RELIANCE",
                        "operator": "<=",
                        "rhs_constant": "100",
                    },
                )

        self.assertEqual(ltp_calls, 1)
        self.assertEqual(history_calls, 1)
        self.assertTrue(all(alert["ltp"] is None for alert in enriched))


if __name__ == "__main__":
    unittest.main()
