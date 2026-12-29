import logging
import os
from datetime import datetime, timedelta
from html import escape
from urllib.parse import quote

import requests
import streamlit as st
from kiteconnect import KiteConnect
#common utilities for authenticating with Kite and handling token errors across multiple app

try:
    from kiteconnect.exceptions import PermissionException, TokenException
except ImportError:  # pragma: no cover - depends on kiteconnect version
    PermissionException = None
    TokenException = None

try:
    from streamlit.errors import StreamlitSecretNotFoundError
except ImportError:  # pragma: no cover - older Streamlit versions
    StreamlitSecretNotFoundError = None


logger = logging.getLogger(__name__)

KITE_MARKET_DATA_AVAILABLE_KEY = "kite_market_data_available"
KITE_HISTORICAL_DATA_AVAILABLE_KEY = "kite_historical_data_available"
KITE_USE_FREE_KEY_STATE_KEY = "kite_use_free_key"
# Marks the free-key login redirect; Kite returns to a new Streamlit session with empty state.
KITE_PLAN_QUERY_PARAM = "kite_plan"
NIFTY_50_INSTRUMENT_TOKEN = 256265
KITE_LOGIN_URL = "https://kite.zerodha.com/connect/login"
FREE_KEY_IN_USE_MESSAGE = (
    "Paid Kite key unavailable. Using the free key: holdings load without historic data."
)
PAID_HISTORICAL_DENIED_MESSAGE = (
    "Paid historic data unavailable. Holdings load without historic data."
)
PAID_MARKET_DATA_MESSAGE = (
    "Live market quotes (LTP/Quote) require the paid Kite Connect plan."
)
PAID_HISTORICAL_DATA_MESSAGE = (
    "Historical candle data requires the paid Kite Connect plan."
)


def get_secret_value(secret_name: str) -> str:
    """Load secrets from Streamlit secrets first, then environment variables."""
    try:
        if secret_name in st.secrets:
            return st.secrets[secret_name]
    except Exception as exc:  # pragma: no cover - depends on local Streamlit config
        if StreamlitSecretNotFoundError is None or not isinstance(exc, StreamlitSecretNotFoundError):
            raise
    return os.getenv(secret_name, "")


def get_query_param_value(param_name: str) -> str:
    """Return the first non-empty query param value as a string."""
    value = st.query_params.get(param_name, "")
    if isinstance(value, list):
        return value[0] if value else ""
    return value or ""


def is_token_error(exc: Exception) -> bool:
    """Detect Kite token/session expiry errors without depending on message text."""
    if TokenException is not None and isinstance(exc, TokenException):
        return True

    exc_name = exc.__class__.__name__.lower()
    return "token" in exc_name or "session" in exc_name


def is_permission_error(exc: Exception) -> bool:
    """Detect Kite plan/endpoint permission errors (e.g. free Personal plan calling paid APIs)."""
    if PermissionException is not None and isinstance(exc, PermissionException):
        return True

    exc_name = exc.__class__.__name__.lower()
    if "permission" in exc_name:
        return True

    message = str(exc).lower()
    return "insufficient permission" in message or "not permitted" in message


def is_api_key_error(exc: Exception) -> bool:
    """Detect a rejected API key/secret or plan, as opposed to an expired session."""
    if is_permission_error(exc):
        return True

    message = str(exc).lower()
    # Kite reports ordinary session expiry as "Incorrect `api_key` or `access_token`".
    if "access_token" in message:
        return False
    return any(marker in message for marker in ("api_key", "api key", "checksum"))


def get_configured_kite_plan() -> str:
    """Return 'free', 'paid', or 'auto' from KITE_API_PLAN secret/env."""
    try:
        raw_value = get_secret_value("KITE_API_PLAN")
    except OSError:
        raw_value = os.getenv("KITE_API_PLAN", "")
    value = str(raw_value or "").strip().lower()
    if value in {"free", "paid"}:
        return value
    return "auto"


def has_free_key() -> bool:
    """Return True when both free-plan credentials are configured."""
    return bool(
        get_secret_value("ZERODHA_API_KEY_FREE") and get_secret_value("ZERODHA_API_SECRET_FREE")
    )


def is_free_plan_active() -> bool:
    """Return True when configured as free or after this session switched to the free key."""
    return get_configured_kite_plan() == "free" or bool(
        st.session_state.get(KITE_USE_FREE_KEY_STATE_KEY)
    )


def switch_to_free_key() -> bool:
    """Drop the paid session and use the free key; return False when that is not possible."""
    if is_free_plan_active() or not has_free_key():
        return False
    clear_auth_state()
    st.session_state[KITE_USE_FREE_KEY_STATE_KEY] = True
    return True


def is_market_data_available() -> bool:
    """Return False on the free plan or after a quote/LTP permission error in this session."""
    if is_free_plan_active():
        return False
    return bool(st.session_state.get(KITE_MARKET_DATA_AVAILABLE_KEY, True))


def is_historical_data_available() -> bool:
    """Return False on the free plan or after a historical-data permission error in this session."""
    if is_free_plan_active():
        return False
    return bool(st.session_state.get(KITE_HISTORICAL_DATA_AVAILABLE_KEY, True))


def mark_market_data_unavailable() -> None:
    """Cache that paid quote/LTP endpoints are unavailable for this session."""
    st.session_state[KITE_MARKET_DATA_AVAILABLE_KEY] = False


def mark_historical_data_unavailable() -> None:
    """Cache that paid historical candle endpoints are unavailable for this session."""
    st.session_state[KITE_HISTORICAL_DATA_AVAILABLE_KEY] = False


def clear_auth_state() -> None:
    """Remove any local auth state before forcing a fresh login."""
    st.session_state.pop("access_token", None)
    st.session_state.pop(KITE_MARKET_DATA_AVAILABLE_KEY, None)
    st.session_state.pop(KITE_HISTORICAL_DATA_AVAILABLE_KEY, None)
    st.query_params.clear()


def check_historical_access(kite: KiteConnect) -> bool:
    """Make one small candle request and return True when historical data is usable."""
    if not is_historical_data_available():
        return False
    now = datetime.now()
    try:
        kite.historical_data(NIFTY_50_INSTRUMENT_TOKEN, now - timedelta(days=7), now, "day")
    except Exception as exc:
        if is_permission_error(exc):
            # The paid login still works for holdings, so no second login is needed.
            mark_historical_data_unavailable()
        elif is_api_key_error(exc) and switch_to_free_key():
            st.rerun()
        elif is_token_error(exc):
            clear_auth_state()
            st.rerun()
        else:
            logger.warning("Historical data check failed: %s", exc)
            st.warning(f"Could not check historical data access: {exc}")
        return False
    return True


@st.cache_data(ttl=10 * 60, show_spinner=False)
def _login_page_rejects_key(api_key: str) -> bool:
    """Ask Kite's login page about a key; valid keys redirect, rejected keys return HTTP 400."""
    response = requests.get(
        KITE_LOGIN_URL,
        params={"api_key": api_key, "v": "3"},
        allow_redirects=False,
        timeout=3,
    )
    if response.status_code == 429 or response.status_code >= 500:
        response.raise_for_status()  # Raised errors are not cached.
    return response.status_code in {400, 403} and "api_key" in response.text


def is_key_rejected(api_key: str) -> bool:
    """Return True only when Kite explicitly rejects the key; an unreachable Kite is not a rejection."""
    if not api_key:
        return True
    try:
        return _login_page_rejects_key(api_key)
    except requests.RequestException as exc:
        # Log the type only: the exception text contains the request URL and API key.
        logger.warning("Kite key check failed: %s", type(exc).__name__)
        return False


def render_plan_notice() -> None:
    """Tell the user when paid features are unavailable in this session."""
    if st.session_state.get(KITE_USE_FREE_KEY_STATE_KEY):
        st.warning(FREE_KEY_IN_USE_MESSAGE)
    elif get_configured_kite_plan() != "free" and not is_historical_data_available():
        st.warning(PAID_HISTORICAL_DENIED_MESSAGE)


def _free_login_url(api_key: str) -> str:
    redirect_params = quote(f"{KITE_PLAN_QUERY_PARAM}=free", safe="")
    return f"{KiteConnect(api_key=api_key).login_url()}&redirect_params={redirect_params}"


def bootstrap_kite_app(page_title: str) -> tuple[KiteConnect, str, str]:
    """Render the common Kite auth flow and return an authenticated client."""
    free_key_configured = has_free_key()
    if (
        "access_token" not in st.session_state
        and free_key_configured
        and get_query_param_value(KITE_PLAN_QUERY_PARAM) == "free"
    ):
        st.session_state[KITE_USE_FREE_KEY_STATE_KEY] = True

    if (
        "access_token" not in st.session_state
        and free_key_configured
        and not is_free_plan_active()
        and not get_query_param_value("request_token")
        and is_key_rejected(get_secret_value("ZERODHA_API_KEY"))
    ):
        switch_to_free_key()

    use_free_key = free_key_configured and is_free_plan_active()
    key_suffix = "_FREE" if use_free_key else ""
    api_key = get_secret_value(f"ZERODHA_API_KEY{key_suffix}")
    api_secret = get_secret_value(f"ZERODHA_API_SECRET{key_suffix}")

    #st.title(page_title)

    if not api_key or not api_secret:
        st.error(
            "Missing credentials. Set ZERODHA_API_KEY and ZERODHA_API_SECRET in "
            ".streamlit/secrets.toml or environment variables."
        )
        st.stop()

    kite = KiteConnect(api_key=api_key)

    if "access_token" not in st.session_state:
        request_token = get_query_param_value("request_token")

        if not request_token:
            login_url = _free_login_url(api_key) if use_free_key else kite.login_url()
            #print(f"Login URL: {login_url}")
            if use_free_key:
                render_plan_notice()
                st.info("Please login to Zerodha with the free key to continue.")
            else:
                st.info("Please login to Zerodha to continue.")
            st.markdown(
                f"""
                <a href="{escape(login_url, quote=True)}" target="_self" style="
                    display: inline-flex;
                    align-items: center;
                    justify-content: center;
                    min-height: 2.5rem;
                    padding: 0.5rem 1rem;
                    border-radius: 0.5rem;
                    background: #ff4b4b;
                    color: white;
                    font-weight: 600;
                    text-decoration: none;
                ">Login to Kite</a>
                """,
                unsafe_allow_html=True,
            )
            st.stop()

        try:
            data = kite.generate_session(request_token, api_secret)
            st.session_state.access_token = data["access_token"]
            st.query_params.clear()
            st.rerun()
        except Exception as exc:
            logger.exception("Authentication failed while exchanging request_token")
            if is_api_key_error(exc) and switch_to_free_key():
                st.rerun()
            if is_token_error(exc):
                clear_auth_state()
                st.error("Your Kite login session expired or is invalid. Please login again.")
            else:
                st.error("Authentication failed. Please try logging in again.")
            st.stop()

    kite.set_access_token(st.session_state.access_token)
    return kite, api_key, api_secret
