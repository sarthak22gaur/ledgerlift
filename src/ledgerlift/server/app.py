"""The web app over one ledger: the JSON API and the built pages."""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, closing
from threading import Lock
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from ledgerlift.paths import Paths
from ledgerlift.server.addresses import AddressGuard, error_response
from ledgerlift.server.settings import Settings, SettingsError
from ledgerlift.server.ui import pages
from ledgerlift.server.worker import Refresher
from ledgerlift.services import reads, rules
from ledgerlift.services.coverage import coverage_report
from ledgerlift.services.filters import (
    first_values,
    parse_filters,
    parse_monthly_filters,
    parse_page,
)
from ledgerlift.services.statements import list_statements
from ledgerlift.store import get_connection, rules_pending

logger = logging.getLogger(__name__)

Params = dict[str, str]
Read = Callable[[sqlite3.Connection, Params], Any]


class BadRequest(Exception):
    """The request can't be understood. The message is shown to the user."""


# --- Reads ----------------------------------------------------------------------


def _sort_direction(params: Params) -> str:
    return "asc" if params.get("sortDir") == "asc" else "desc"


def _overview(conn: sqlite3.Connection, params: Params) -> Any:
    filters = parse_filters(params)
    return {
        "metrics": reads.overview_metrics(conn, filters),
        "cashflow": reads.cashflow_series(conn, filters),
        "categories": reads.category_breakdown(conn, filters),
        "merchants": reads.top_merchants(conn, filters),
        "recentResult": reads.transactions(conn, filters, 1, 10),
        "dateRange": reads.date_range(conn),
    }


def _monthly(conn: sqlite3.Connection, params: Params) -> Any:
    return reads.monthly_overview(conn, params.get("month"), parse_monthly_filters(params))


def _transactions(conn: sqlite3.Connection, params: Params) -> Any:
    return reads.transactions(
        conn,
        parse_filters(params),
        parse_page(params.get("page")),
        sort_by=params.get("sortBy", "transaction_date"),
        sort_dir=_sort_direction(params),
    )


def _merchants(conn: sqlite3.Connection, params: Params) -> Any:
    return reads.all_merchants(
        conn,
        parse_filters(params),
        parse_page(params.get("page")),
        sort_by=params.get("sortBy", "amount"),
        sort_dir=_sort_direction(params),
    )


def _calendar(conn: sqlite3.Connection, params: Params) -> Any:
    def valid(key: str, pattern: str) -> str | None:
        value = params.get(key, "")
        return value if re.fullmatch(pattern, value, re.ASCII) else None

    filters = parse_filters(params)
    metric = "net" if params.get("metric") == "net" else "expenses"
    year = valid("year", r"\d{4}")
    month = valid("month", r"0[1-9]|1[0-2]")
    day = valid("day", r"\d{4}-\d{2}-\d{2}")
    return {
        "yearSeries": reads.calendar_year_series(conn, filters, metric),
        "monthSeries": reads.calendar_month_series(conn, filters, metric, year) if year else None,
        "yearHeatmap": (
            reads.calendar_year_heatmap(conn, filters, metric, year) if year and not month else None
        ),
        "dayHeatmap": (
            reads.calendar_day_heatmap(conn, filters, metric, year, month) if year and month else None
        ),
        "dayTransactions": (
            reads.transactions(
                conn, {**filters, "startDate": day, "endDate": day}, 1, 100, "transaction_date", "asc"
            )
            if day
            else None
        ),
        "dowSeries": reads.day_of_week_series(conn, filters, metric),
        "seasonSeries": reads.season_series(conn, filters, metric),
        "moySeries": reads.month_of_year_series(conn, filters, metric),
    }


def _review_transfers(conn: sqlite3.Connection, params: Params) -> Any:
    filters = parse_filters(params)
    return {
        "pairs": reads.transfer_pairs(conn, filters),
        "unmatched": reads.transfer_candidates(conn, filters, parse_page(params.get("page"))),
    }


def _rules(conn: sqlite3.Connection, params: Params) -> Any:
    return {
        "merchantRules": rules.list_merchant_rules(conn),
        "categoryRules": rules.list_category_rules(conn),
        "merchantOverrides": rules.list_merchant_overrides(conn),
        "categoryOverrides": rules.list_category_overrides(conn),
        "accounts": rules.list_accounts(conn),
        "counterparties": rules.list_counterparties(conn),
    }


def _impact(column: str, param: str, prefix: str = "") -> Read:
    def read(conn: sqlite3.Connection, params: Params) -> Any:
        return reads.rule_impact(conn, column, prefix + _required(params, param))

    return read


# Paths are below /api.
READS: dict[str, Read] = {
    "/overview": _overview,
    "/monthly": _monthly,
    "/transactions": _transactions,
    "/categories": lambda conn, params: reads.category_breakdown(conn, parse_filters(params)),
    "/merchants": _merchants,
    "/accounts": lambda conn, params: reads.account_summary(conn, parse_filters(params)),
    "/calendar": _calendar,
    "/review/categorization": lambda conn, params: reads.categorization_review(
        conn, parse_filters(params), parse_page(params.get("page"))
    ),
    "/review/unresolved": lambda conn, params: reads.unresolved_transactions(
        conn, parse_filters(params), parse_page(params.get("page"))
    ),
    "/review/transfers": _review_transfers,
    "/filter-options": lambda conn, params: reads.filter_options(conn),
    "/statements": lambda conn, params: list_statements(conn),
    "/coverage": lambda conn, params: coverage_report(conn),
    "/rules": _rules,
    "/rules/merchants/impact": _impact("merchant_rule_id", "rule_label"),
    "/rules/categories/impact": _impact("category_rule_id", "rule_label"),
    "/rules/merchant-overrides/impact": _impact("merchant_rule_id", "id", "override:"),
    "/rules/category-overrides/impact": _impact("category_rule_id", "id", "override:"),
}


# --- Rule changes ---------------------------------------------------------------


def _required(params: Params, name: str) -> str:
    value = params.get(name)
    if not value:
        raise BadRequest(f"Missing {name} query param")
    return value


def _rule_id(params: Params) -> int:
    match = re.match(r"\s*([+-]?\d{1,15})(?!\d)", _required(params, "rule_id"), re.ASCII)
    if match is None:
        raise BadRequest("rule_id must be an integer")
    return int(match[1])


Save = Callable[[sqlite3.Connection, Any], Any]

# Path below /api -> (key of the saved list in the response, body, save, delete).
RULE_CHANGES: dict[str, tuple[str, type[BaseModel], Save, Read]] = {
    "/rules/merchants": (
        "rules", rules.MerchantRuleEntry, rules.save_merchant_rule,
        lambda conn, params: rules.delete_merchant_rule(conn, _rule_id(params)),
    ),
    "/rules/categories": (
        "rules", rules.CategoryRuleEntry, rules.save_category_rule,
        lambda conn, params: rules.delete_category_rule(conn, _rule_id(params)),
    ),
    "/rules/merchant-overrides": (
        "overrides", rules.OverrideEntry, rules.save_merchant_override,
        lambda conn, params: {
            "overrides": rules.delete_merchant_override(conn, _required(params, "id"))
        },
    ),
    "/rules/category-overrides": (
        "overrides", rules.OverrideEntry, rules.save_category_override,
        lambda conn, params: {
            "overrides": rules.delete_category_override(conn, _required(params, "id"))
        },
    ),
    "/rules/accounts": (
        "accounts", rules.AccountEntry, rules.save_account,
        lambda conn, params: {
            "accounts": rules.delete_account(
                conn, _required(params, "institution"), _required(params, "account"), params.get("last4")
            )
        },
    ),
    "/rules/counterparties": (
        "counterparties", rules.CounterpartyEntry, rules.save_counterparty,
        lambda conn, params: {
            "counterparties": rules.delete_counterparty(conn, _required(params, "name"))
        },
    ),
}


class SettingsBody(BaseModel):
    model_config = ConfigDict(strict=True)

    allowed_addresses: list[str]


# --- Application ----------------------------------------------------------------


def _describe(error: ValidationError) -> str:
    return "; ".join(
        ": ".join(filter(None, (".".join(map(str, e["loc"])), e["msg"].removeprefix("Value error, "))))
        for e in error.errors()
    )


def _parse[M: BaseModel](model: type[M], body: bytes) -> M:
    try:
        return model.model_validate_json(body)
    except ValidationError as exc:
        raise BadRequest(_describe(exc)) from exc


def _handle_http_error(request: Request, exc: HTTPException) -> Response:
    codes = {404: "not_found", 405: "method_not_allowed"}
    response = error_response(exc.status_code, codes.get(exc.status_code, "http_error"), exc.detail)
    response.headers.update(exc.headers or {})
    return response


def _handle_bad_request(request: Request, exc: Exception) -> Response:
    return error_response(400, "invalid_request", str(exc))


def _handle_settings_error(request: Request, exc: Exception) -> Response:
    return error_response(500, "settings_unreadable", str(exc))


def _handle_unexpected(request: Request, exc: Exception) -> Response:
    logger.error("%s %s failed", request.method, request.url.path, exc_info=exc)
    return error_response(500, "internal_error", "Something went wrong. The log has the details.")


def create_app(paths: Paths, port: int) -> Starlette:
    """Build the app for a ledger that init_db has already prepared.

    `port` is the one the server listens on. It is part of the addresses to accept.
    """
    settings = Settings(paths.settings)
    write_lock = Lock()  # held for one short write at a time
    refresher = Refresher(paths)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        await run_in_threadpool(refresher.start)
        yield
        await run_in_threadpool(refresher.stop)

    def reading(read: Read) -> Callable:
        def endpoint(request: Request) -> Response:
            with closing(get_connection(paths.db)) as conn:
                return JSONResponse(read(conn, first_values(request.query_params.multi_items())))

        return endpoint

    def changing_rules(change: Callable[[sqlite3.Connection], Any]) -> Any:
        with write_lock, closing(get_connection(paths.db)) as conn:
            result = change(conn)
            if rules_pending(conn):
                refresher.request()
        return result

    def saving(key: str, model: type[BaseModel], save: Save) -> Callable:
        async def endpoint(request: Request) -> Response:
            entry = _parse(model, await request.body())
            saved = await run_in_threadpool(changing_rules, lambda conn: save(conn, entry))
            return JSONResponse({key: saved})

        return endpoint

    def deleting(delete: Read) -> Callable:
        def endpoint(request: Request) -> Response:
            params = first_values(request.query_params.multi_items())
            return JSONResponse(changing_rules(lambda conn: delete(conn, params)))

        return endpoint

    def get_status(request: Request) -> Response:
        return JSONResponse(refresher.status())

    def get_settings(request: Request) -> Response:
        return JSONResponse({"allowed_addresses": settings.allowed_addresses()})

    async def put_settings(request: Request) -> Response:
        body = _parse(SettingsBody, await request.body())

        def work() -> list[str]:
            with write_lock:
                return settings.set_allowed_addresses(body.allowed_addresses)

        try:
            return JSONResponse({"allowed_addresses": await run_in_threadpool(work)})
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    routes = [Route(path, reading(read), methods=["GET"]) for path, read in READS.items()]
    for path, (key, model, save, delete) in RULE_CHANGES.items():
        routes.append(Route(path, saving(key, model, save), methods=["POST"]))
        routes.append(Route(path, deleting(delete), methods=["DELETE"]))
    routes.append(Route("/status", get_status, methods=["GET"]))
    routes.append(Route("/settings", get_settings, methods=["GET"]))
    routes.append(Route("/settings", put_settings, methods=["PUT"]))

    return Starlette(
        routes=[Mount("/api", routes=routes), Mount("/", app=pages())],
        lifespan=lifespan,
        middleware=[Middleware(AddressGuard, port=port, settings=settings)],
        exception_handlers={
            HTTPException: _handle_http_error,
            BadRequest: _handle_bad_request,
            SettingsError: _handle_settings_error,
            Exception: _handle_unexpected,
        },
    )
