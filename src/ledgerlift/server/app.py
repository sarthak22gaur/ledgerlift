"""The web app over one ledger: the JSON API and the built pages."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
import sqlite3
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, closing
from pathlib import Path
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

from ledgerlift import linking
from ledgerlift.linking import NeedsAnswers
from ledgerlift.parsers import STATEMENT_TYPES
from ledgerlift.parsers.base import ParseError
from ledgerlift.paths import Paths
from ledgerlift.server.addresses import AddressGuard, error_response
from ledgerlift.server.settings import Settings, SettingsError
from ledgerlift.server.ui import pages
from ledgerlift.server.worker import Worker
from ledgerlift.services import AlreadyCovered, NotPossible, imports, reads, rules, statements
from ledgerlift.services.coverage import coverage_report
from ledgerlift.services.filters import (
    first_values,
    parse_filters,
    parse_monthly_filters,
    parse_page,
)
from ledgerlift.store import get_connection, list_source_files, rules_pending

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
    "/statements": lambda conn, params: statements.list_statements(conn),
    "/coverage": lambda conn, params: coverage_report(conn),
    "/rules": _rules,
    "/rules/accounts": lambda conn, params: {
        "accounts": rules.list_accounts(conn),
        "kinds": [{"id": kind.id, "label": kind.label} for kind in STATEMENT_TYPES.values()],
    },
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
                conn, _required(params, "institution"), _required(params, "account")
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


class AccountChoice(BaseModel):
    """An account that exists, or a new one."""

    model_config = ConfigDict(strict=True)

    institution: str | None = None
    account: str | None = None
    statement_type: str | None = None  # of the new account
    name: str | None = None  # of the new account

    @property
    def existing(self) -> tuple[str, str] | None:
        return (self.institution, self.account) if self.institution and self.account else None


class ImportChange(BaseModel):
    model_config = ConfigDict(strict=True)

    account: AccountChoice | None = None
    answers: dict[str, str] = {}
    import_anyway: bool | None = None
    again: bool = False  # read the file again


class StatementChange(BaseModel):
    model_config = ConfigDict(strict=True)

    account: AccountChoice
    answers: dict[str, str] = {}
    anyway: bool = False  # even if that account has a statement for the same days


class Answers(BaseModel):
    model_config = ConfigDict(strict=True)

    answers: dict[str, str] = {}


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


def _handle_not_possible(request: Request, exc: Exception) -> Response:
    return error_response(409, "not_possible", str(exc))


def _handle_settings_error(request: Request, exc: Exception) -> Response:
    return error_response(500, "settings_unreadable", str(exc))


def _handle_unexpected(request: Request, exc: Exception) -> Response:
    logger.error("%s %s failed", request.method, request.url.path, exc_info=exc)
    return error_response(500, "internal_error", "Something went wrong. The log has the details.")


# --- Adding files ---------------------------------------------------------------


async def _receive(request: Request, paths: Paths) -> tuple[Path, str]:
    """Store an uploaded file next to the inbox's other files, or refuse it."""
    name = request.query_params.get("name") or ""
    too_large = NotPossible(f"This file is larger than {imports.MAX_FILE_SIZE // 2**20} MB.")
    announced = request.headers.get("content-length", "")
    if announced.isdigit() and int(announced) > imports.MAX_FILE_SIZE:
        raise too_large
    paths.inbox.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=paths.inbox, prefix=".incoming-", delete=False) as fh:
        partial = Path(fh.name)
        try:
            size, start = 0, b""
            async for chunk in request.stream():
                size += len(chunk)
                if size > imports.MAX_FILE_SIZE:
                    raise too_large
                if len(start) < 4096:
                    start += chunk[:4096]
                fh.write(chunk)
            if not size:
                raise NotPossible("This file is empty.")
            imports.check_first_bytes(name, start)
        except BaseException:
            fh.close()
            partial.unlink(missing_ok=True)
            raise
    return partial, name


def import_routes(
    paths: Paths, worker: Worker, inbox: imports.Inbox, check_files: Callable[[], None]
) -> list[Route]:
    def listing() -> Response:
        return JSONResponse({"items": inbox.describe()})

    def get_items(request: Request) -> Response:
        return listing()

    async def add_file(request: Request) -> Response:
        partial, name = await _receive(request, paths)
        item = await run_in_threadpool(inbox.add, partial, name)
        check_files()
        return JSONResponse(item.describe(), status_code=201)

    async def change_item(request: Request) -> Response:
        body = _parse(ImportChange, await request.body())
        choice = body.account
        new = (choice.statement_type, choice.name) if choice and choice.statement_type else None
        await _run(worker, "check", lambda conn: inbox.change(
            conn, request.path_params["id"], choice.existing if choice and not new else None, new,
            body.answers, body.import_anyway, body.again,
        ))
        return listing()

    async def remove_item(request: Request) -> Response:
        await _run(worker, "check", lambda conn: inbox.remove(conn, request.path_params["id"]))
        return listing()

    async def start(request: Request) -> Response:
        """Import everything that is ready, or only the file given by its id."""
        only = request.query_params.get("id")
        worker.submit("import", lambda conn: inbox.import_ready(conn, worker.progress, worker.stopping, only))
        return listing()

    return [
        Route("/imports", get_items, methods=["GET"]),
        Route("/imports/files", add_file, methods=["POST"]),
        Route("/imports/start", start, methods=["POST"]),
        Route("/imports/{id}", change_item, methods=["PATCH"]),
        Route("/imports/{id}", remove_item, methods=["DELETE"]),
    ]


async def _run(worker: Worker, kind: str | None, job: Callable[[sqlite3.Connection], Any]) -> Any:
    """Do something on the worker and wait for it."""
    return await asyncio.wrap_future(worker.submit(kind, job))


# --- Saved statements -----------------------------------------------------------


def statement_routes(paths: Paths, worker: Worker, inbox: imports.Inbox) -> list[Route]:
    def ask(file_hash: str, path: Path) -> None:
        inbox.add_saved(file_hash, path)

    async def change_statement(request: Request) -> Response:
        """Answers with what the user has to settle first. Without anything, the statement was moved."""
        body = _parse(StatementChange, await request.body())
        existing = body.account.existing

        def work(conn: sqlite3.Connection) -> dict[str, Any]:
            try:
                statements.change_account(
                    conn, paths, request.path_params["id"], existing, body.account.name, body.answers,
                    body.anyway,
                )
            except NeedsAnswers as exc:
                questions = [imports.describe_question(question, conn) for question in exc.questions]
                return {"questions": questions, "covered": False}
            except AlreadyCovered:
                return {"questions": [], "covered": True}
            inbox.preview(conn)
            return {"questions": [], "covered": False}

        return JSONResponse(await _run(worker, "move", work))

    async def reprocess(request: Request) -> Response:
        """Read one file again and say how that went."""
        file_hash = request.path_params["id"]

        def work(conn: sqlite3.Connection) -> str | None:
            try:
                statements.reprocess(conn, paths, file_hash)
            except NeedsAnswers:
                file = statements.statement_file(conn, file_hash)
                ask(file_hash, paths.raw / file["relative_path"])
                inbox.check(conn)
                return "It needs an answer first. Your earlier data is unchanged."
            except ParseError as exc:
                return str(exc)
            inbox.preview(conn)
            return None

        return JSONResponse({"problem": await _run(worker, "reprocess", work)})

    async def reprocess_all(request: Request) -> Response:
        """Read every file again in the background. Answers with the names of those that can't be."""
        def look() -> list[str]:
            with closing(get_connection(paths.db)) as conn:
                return statements.lost_originals(conn, paths)

        def work(conn: sqlite3.Connection) -> None:
            files = [row["file_hash"] for row in list_source_files(conn)]
            statements.reprocess_all(conn, paths, files, ask, worker.progress, worker.stopping)
            inbox.check(conn)

        lost = await run_in_threadpool(look)
        worker.submit("reprocess", work)
        return JSONResponse({"lost": lost}, status_code=202)

    async def scan(request: Request) -> Response:
        def work(conn: sqlite3.Connection) -> dict[str, int]:
            found = imports.scan_folders(conn, paths, inbox)
            inbox.check(conn, worker.progress, worker.stopping)
            return found

        return JSONResponse(await _run(worker, "scan", work))

    async def removal(request: Request) -> Response:
        effect = await _run(
            worker, None, lambda conn: statements.removal_effect(conn, request.path_params["id"])
        )
        return JSONResponse(dataclasses.asdict(effect))

    async def remove(request: Request) -> Response:
        def work(conn: sqlite3.Connection) -> None:
            statements.remove(conn, paths, request.path_params["id"])
            inbox.preview(conn)

        await _run(worker, "remove", work)
        return JSONResponse({})

    def describe_repeats(repeats: list[linking.Repeats], conn: sqlite3.Connection) -> dict[str, Any]:
        return {
            "accounts": [
                {
                    "institution": item.institution,
                    "account": item.account_name,
                    "files": item.files,
                    "repeated": [imports.describe_purchase(purchase) for purchase in item.merged],
                    "questions": [imports.describe_question(question, conn) for question in item.questions],
                    "unlinked": [{"id": file, "name": name} for file, name in item.unlinked.items()],
                }
                for item in repeats
            ]
        }

    async def find_repeats(request: Request) -> Response:
        return JSONResponse(
            await _run(worker, None, lambda conn: describe_repeats(statements.find_repeats(conn), conn))
        )

    async def merge_repeats(request: Request) -> Response:
        body = _parse(Answers, await request.body())
        return JSONResponse(await _run(
            worker, "merge", lambda conn: describe_repeats(statements.merge_repeats(conn, body.answers), conn)
        ))

    return [
        Route("/statements/overlaps", find_repeats, methods=["GET"]),
        Route("/statements/overlaps", merge_repeats, methods=["POST"]),
        Route("/statements/{id}", change_statement, methods=["PATCH"]),
        Route("/statements/{id}", remove, methods=["DELETE"]),
        Route("/statements/{id}/removal", removal, methods=["GET"]),
        Route("/statements/{id}/reprocess", reprocess, methods=["POST"]),
        Route("/reprocess", reprocess_all, methods=["POST"]),
        Route("/scan", scan, methods=["POST"]),
    ]


def create_app(paths: Paths, port: int) -> Starlette:
    """Build the app for a ledger that init_db has already prepared.

    `port` is the one the server listens on. It is part of the addresses to accept.
    """
    settings = Settings(paths.settings)
    write_lock = Lock()  # held for one short write at a time
    worker = Worker(paths)
    inbox = imports.Inbox(paths)

    def prepare() -> None:
        with closing(get_connection(paths.db)) as conn:
            waiting = inbox.load(conn)
        worker.start()
        if waiting:
            check_files()

    def check_files() -> None:
        worker.submit("check", lambda conn: inbox.check(
            conn, worker.progress, worker.stopping, more_coming=lambda: worker.queued("check")
        ))

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        await run_in_threadpool(prepare)
        yield
        await run_in_threadpool(worker.stop)

    def reading(read: Read) -> Callable:
        def endpoint(request: Request) -> Response:
            with closing(get_connection(paths.db)) as conn:
                return JSONResponse(read(conn, first_values(request.query_params.multi_items())))

        return endpoint

    def changing_rules(change: Callable[[sqlite3.Connection], Any]) -> Any:
        with write_lock, closing(get_connection(paths.db)) as conn:
            result = change(conn)
            if rules_pending(conn):
                worker.request_refresh()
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
        return JSONResponse(worker.status())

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
    routes += import_routes(paths, worker, inbox, check_files)
    routes += statement_routes(paths, worker, inbox)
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
            NotPossible: _handle_not_possible,
            SettingsError: _handle_settings_error,
            Exception: _handle_unexpected,
        },
    )
