"""The web app over one ledger: the JSON API and the built pages."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, closing
from datetime import date
from pathlib import Path
from threading import Lock
from typing import Any

from pydantic import BaseModel, ConfigDict
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route, Router

from ledgerlift import __version__, pipeline
from ledgerlift.accounts import SHARED, Owner
from ledgerlift.config import LOG_NAME
from ledgerlift.linking import NeedsAnswers
from ledgerlift.parsers import STATEMENT_TYPES
from ledgerlift.parsers.base import ParseError
from ledgerlift.paths import Paths
from ledgerlift.server.addresses import AddressGuard, error_response
from ledgerlift.server.ledgers import Ledgers, why_not_replaceable
from ledgerlift.server.requests import BadRequest, parse, receive_file
from ledgerlift.server.settings import Settings, SettingsError
from ledgerlift.server.ui import pages
from ledgerlift.server.worker import Worker
from ledgerlift.services import AlreadyCovered, NotPossible, imports, people, reads, rules, statements, transfers, views
from ledgerlift.services.coverage import coverage_report
from ledgerlift.services.filters import (
    first_values,
    parse_filters,
    parse_monthly_filters,
    parse_page,
)
from ledgerlift.services.queries import Scope
from ledgerlift.services.rule_files import KINDS, RuleFileError, UnclearKind, export_zip, import_upload
from ledgerlift.services.rule_preview import RuleDraft, preview_rule, rule_text
from ledgerlift.services.unresolved import count_unresolved, group_page, unresolved_csv, unresolved_groups
from ledgerlift.store import get_connection, list_source_files, rules_pending

logger = logging.getLogger(__name__)

Params = dict[str, str]
Read = Callable[[sqlite3.Connection, Params], Any]
ScopedRead = Callable[[sqlite3.Connection, Scope, Params], Any]


# --- Reads ----------------------------------------------------------------------


def _sort_direction(params: Params) -> str:
    return "asc" if params.get("sortDir") == "asc" else "desc"


def _overview(conn: sqlite3.Connection, scope: Scope, params: Params) -> Any:
    filters = parse_filters(params)
    return {
        "metrics": reads.overview_metrics(conn, scope, filters),
        "cashflow": reads.cashflow_series(conn, scope, filters),
        "categories": reads.category_breakdown(conn, scope, filters),
        "merchants": reads.top_merchants(conn, scope, filters),
        "recentResult": reads.transactions(conn, scope, filters, 1, 10),
        "dateRange": reads.date_range(conn, scope),
        "byPerson": views.spending_by_person(conn, filters) if scope is None else [],
    }


def _monthly(conn: sqlite3.Connection, scope: Scope, params: Params) -> Any:
    return reads.monthly_overview(conn, scope, params.get("month"), parse_monthly_filters(params))


def _transactions(conn: sqlite3.Connection, scope: Scope, params: Params) -> Any:
    return reads.transactions(
        conn, scope,
        parse_filters(params),
        parse_page(params.get("page")),
        sort_by=params.get("sortBy", "transaction_date"),
        sort_dir=_sort_direction(params),
    )


def _merchants(conn: sqlite3.Connection, scope: Scope, params: Params) -> Any:
    return reads.all_merchants(
        conn, scope,
        parse_filters(params),
        parse_page(params.get("page")),
        sort_by=params.get("sortBy", "amount"),
        sort_dir=_sort_direction(params),
    )


def _calendar(conn: sqlite3.Connection, scope: Scope, params: Params) -> Any:
    def valid(key: str, pattern: str) -> str | None:
        value = params.get(key, "")
        return value if re.fullmatch(pattern, value, re.ASCII) else None

    filters = parse_filters(params)
    metric = "net" if params.get("metric") == "net" else "expenses"
    year = valid("year", r"\d{4}")
    month = valid("month", r"0[1-9]|1[0-2]")
    day = valid("day", r"\d{4}-\d{2}-\d{2}")
    return {
        "yearSeries": reads.calendar_year_series(conn, scope, filters, metric),
        "monthSeries": reads.calendar_month_series(conn, scope, filters, metric, year) if year else None,
        "yearHeatmap": (
            reads.calendar_year_heatmap(conn, scope, filters, metric, year) if year and not month else None
        ),
        "dayHeatmap": (
            reads.calendar_day_heatmap(conn, scope, filters, metric, year, month) if year and month else None
        ),
        "dayTransactions": (
            reads.transactions(
                conn, scope, {**filters, "startDate": day, "endDate": day}, 1, 100, "transaction_date", "asc"
            )
            if day
            else None
        ),
        "dowSeries": reads.day_of_week_series(conn, scope, filters, metric),
        "seasonSeries": reads.season_series(conn, scope, filters, metric),
        "moySeries": reads.month_of_year_series(conn, scope, filters, metric),
    }


def _review_transfers(conn: sqlite3.Connection, scope: Scope, params: Params) -> Any:
    filters = parse_filters(params)
    return {
        "possible": transfers.possible_transfers(conn, scope),
        "pairs": reads.transfer_pairs(conn, scope, filters),
        "unmatched": reads.transfer_candidates(conn, scope, filters, parse_page(params.get("page"))),
    }


def _unresolved_kind(params: Params) -> str:
    return "merchants" if params.get("what") == "merchants" else "categories"


def _review_counts(conn: sqlite3.Connection, scope: Scope, params: Params) -> Any:
    """How many transactions each review page has, and how many questions about transfers."""
    return {
        "categorization": reads.categorization_review(conn, scope, {}, 1, 1)["total"],
        "unresolved": sum(group.count for group in unresolved_groups(conn, scope, "categories")),
        "transfers": reads.transfer_candidates(conn, scope, {}, 1, 1)["total"],
        "possibleTransfers": len(transfers.possible_transfers(conn, scope)),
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


# Paths are below /api. These are about the accounts of the view that `person` and `shared` name.
VIEW_READS: dict[str, ScopedRead] = {
    "/overview": _overview,
    "/monthly": _monthly,
    "/transactions": _transactions,
    "/categories": lambda conn, scope, params: reads.category_breakdown(conn, scope, parse_filters(params)),
    "/merchants": _merchants,
    "/accounts": lambda conn, scope, params: reads.account_summary(conn, scope, parse_filters(params)),
    "/calendar": _calendar,
    "/review/categorization": lambda conn, scope, params: reads.categorization_review(
        conn, scope, parse_filters(params), parse_page(params.get("page"))
    ),
    "/review/unresolved": lambda conn, scope, params: reads.unresolved_transactions(
        conn, scope, parse_filters(params), parse_page(params.get("page"))
    ),
    "/review/unresolved/groups": lambda conn, scope, params: group_page(
        unresolved_groups(conn, scope, _unresolved_kind(params)), parse_page(params.get("page"))
    ),
    "/review/transfers": _review_transfers,
    "/review/counts": _review_counts,
    "/filter-options": lambda conn, scope, params: reads.filter_options(conn, scope),
    "/statements": lambda conn, scope, params: statements.list_statements(conn, scope),
    "/coverage": lambda conn, scope, params: coverage_report(conn, scope),
}

# These are the same for the whole household.
READS: dict[str, Read] = {
    "/people": lambda conn, params: people.list_people(conn),
    "/review/transfers/choices": lambda conn, params: transfers.other_side_choices(
        conn, _required(params, "transaction")
    ),
    "/rules": _rules,
    "/rules/accounts": lambda conn, params: {
        "accounts": rules.list_accounts(conn),
        "kinds": [{"id": kind.id, "label": kind.label} for kind in STATEMENT_TYPES.values()],
    },
    "/rules/merchants/suggestion": lambda conn, params: {
        "text": rule_text([_required(params, "description")])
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


def _owner_param(params: Params, name: str) -> Owner | None:
    """A person's ID or "shared", if the page sent one."""
    value = params.get(name)
    if not value:
        return None
    return Owner(None) if value == SHARED else Owner(_whole_number(params, name))


def _whole_number(params: Params, name: str) -> int:
    match = re.match(r"\s*([+-]?\d{1,15})(?!\d)", _required(params, name), re.ASCII)
    if match is None:
        raise BadRequest(f"{name} must be an integer")
    return int(match[1])


Save = Callable[[sqlite3.Connection, Any], Any]

# Path below /api -> (key of the saved list in the response, body, save, delete).
RULE_CHANGES: dict[str, tuple[str, type[BaseModel], Save, Read]] = {
    "/rules/merchants": (
        "rules", rules.MerchantRuleEntry, rules.save_merchant_rule,
        lambda conn, params: rules.delete_merchant_rule(conn, _whole_number(params, "rule_id")),
    ),
    "/rules/categories": (
        "rules", rules.CategoryRuleEntry, rules.save_category_rule,
        lambda conn, params: rules.delete_category_rule(conn, _whole_number(params, "rule_id")),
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
            "accounts": rules.delete_account(conn, _whole_number(params, "id"))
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

    id: int | None = None
    statement_type: str | None = None  # of the new account
    name: str | None = None  # of the new account
    owner_id: int | None = None  # of the new account. Null: shared. With one person, it isn't needed

    @property
    def owner(self) -> Owner | None:
        return Owner(self.owner_id) if "owner_id" in self.model_fields_set else None


class ImportChange(BaseModel):
    model_config = ConfigDict(strict=True)

    account: AccountChoice | None = None
    answers: dict[str, str] = {}
    import_anyway: bool | None = None
    again: bool = False  # read the file again
    same_for: list[str] = []  # other files that are waiting for the same answer


class StatementChange(BaseModel):
    model_config = ConfigDict(strict=True)

    account: AccountChoice
    answers: dict[str, str] = {}
    anyway: bool = False  # even if that account has a statement for the same days


class SettingsBody(BaseModel):
    model_config = ConfigDict(strict=True)

    allowed_addresses: list[str]


# --- Errors ---------------------------------------------------------------------


def _handle_http_error(request: Request, exc: HTTPException) -> Response:
    codes = {404: "not_found", 405: "method_not_allowed"}
    response = error_response(exc.status_code, codes.get(exc.status_code, "http_error"), exc.detail)
    response.headers.update(exc.headers or {})
    return response


def _handle_bad_request(request: Request, exc: Exception) -> Response:
    return error_response(400, "invalid_request", str(exc))


def _handle_not_possible(request: Request, exc: Exception) -> Response:
    return error_response(409, "not_possible", str(exc))


def _handle_unknown_person(request: Request, exc: Exception) -> Response:
    return error_response(404, "unknown_person", str(exc))


def _handle_settings_error(request: Request, exc: Exception) -> Response:
    return error_response(500, "settings_unreadable", str(exc))


def _handle_unexpected(request: Request, exc: Exception) -> Response:
    logger.error("%s %s failed", request.method, request.url.path, exc_info=exc)
    return error_response(500, "internal_error", "Something went wrong. The log has the details.")


# --- Adding files ---------------------------------------------------------------


async def _receive(request: Request, paths: Paths) -> tuple[Path, str]:
    """Store an uploaded statement next to the inbox's other files, or refuse it."""
    name = request.query_params.get("name") or ""
    partial = await receive_file(
        request, paths.inbox, imports.MAX_FILE_SIZE, lambda start: imports.check_first_bytes(name, start)
    )
    return partial, name


def import_routes(
    paths: Paths, worker: Worker, inbox: imports.Inbox, check_files: Callable[[], None]
) -> list[Route]:
    def listing() -> Response:
        return JSONResponse({"items": inbox.describe()})

    def get_items(request: Request) -> Response:
        return listing()

    async def add_file(request: Request) -> Response:
        owner = _owner_param(first_values(request.query_params.multi_items()), "person")

        def check_owner() -> None:
            with closing(get_connection(paths.db)) as conn:
                people.check_owner(conn, owner)

        if owner is not None:
            await run_in_threadpool(check_owner)
        partial, name = await _receive(request, paths)
        item = await run_in_threadpool(inbox.add, partial, name, owner)
        check_files()
        return JSONResponse(item.describe(), status_code=201)

    async def change_item(request: Request) -> Response:
        body = parse(ImportChange, await request.body())
        choice = body.account
        new = (choice.statement_type, choice.name, choice.owner) if choice and choice.statement_type else None
        await _run(worker, "check", lambda conn: inbox.change(
            conn, request.path_params["id"], choice.id if choice and not new else None, new,
            body.answers, body.import_anyway, body.again, body.same_for,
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

    def count_uncategorized(request: Request) -> Response:
        """How many transactions of the files just imported have no category yet."""
        files = {item.id for item in inbox.items() if item.state == imports.IMPORTED}
        view = views.parse_view(first_values(request.query_params.multi_items()))
        with closing(get_connection(paths.db)) as conn:
            return JSONResponse({"count": count_unresolved(conn, views.accounts_in(conn, view), files)})

    return [
        Route("/imports", get_items, methods=["GET"]),
        Route("/imports/uncategorized", count_uncategorized, methods=["GET"]),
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
        body = parse(StatementChange, await request.body())

        def work(conn: sqlite3.Connection) -> dict[str, Any]:
            try:
                statements.change_account(
                    conn, paths, request.path_params["id"], body.account.id, body.account.name, body.answers,
                    body.anyway, body.account.owner,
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

    return [
        Route("/statements/{id}", change_statement, methods=["PATCH"]),
        Route("/statements/{id}", remove, methods=["DELETE"]),
        Route("/statements/{id}/removal", removal, methods=["GET"]),
        Route("/statements/{id}/reprocess", reprocess, methods=["POST"]),
        Route("/reprocess", reprocess_all, methods=["POST"]),
        Route("/scan", scan, methods=["POST"]),
    ]


# --- People ---------------------------------------------------------------------


def people_routes(worker: Worker, inbox: imports.Inbox) -> list[Route]:
    async def change(work: Callable[[sqlite3.Connection], Any]) -> Response:
        def job(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            work(conn)
            inbox.preview(conn)  # whose a file is can be clear now, or not any more
            return people.list_people(conn)

        return JSONResponse(await _run(worker, "people", job))

    async def add(request: Request) -> Response:
        body = parse(people.NewPerson, await request.body())
        return await change(lambda conn: people.add_person(conn, body))

    async def edit(request: Request) -> Response:
        body = parse(people.PersonChange, await request.body())
        return await change(lambda conn: people.change_person(conn, request.path_params["id"], body))

    async def remove(request: Request) -> Response:
        """With `to`, a person's ID or "shared", their accounts go there."""
        to = _owner_param(first_values(request.query_params.multi_items()), "to")
        return await change(lambda conn: people.remove_person(conn, request.path_params["id"], to))

    async def set_owners(request: Request) -> Response:
        body = parse(people.AccountOwners, await request.body())
        return await change(lambda conn: people.set_owners(conn, body.accounts))

    return [
        Route("/people", add, methods=["POST"]),
        Route("/people/owners", set_owners, methods=["PUT"]),
        Route("/people/{id:int}", edit, methods=["PATCH"]),
        Route("/people/{id:int}", remove, methods=["DELETE"]),
    ]


# --- Files to download, and rule files ------------------------------------------


def _attachment(content: bytes, name: str, media_type: str) -> Response:
    return Response(
        content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


Download = tuple[bytes, str, str]  # content, file name, media type


def _export(conn: sqlite3.Connection, params: Params) -> Download:
    view = views.parse_view(params)
    scope, label = views.accounts_in(conn, view), views.file_label(conn, view)
    kind = "json" if params.get("format") == "json" else "csv"
    net = params.get("net") == "1"
    parts = ["ledgerlift-transactions", label, "without-transfers" if net else "", date.today().isoformat()]
    name = f"{'-'.join(filter(None, parts))}.{kind}"
    media_type = "application/json" if kind == "json" else "text/csv"
    return pipeline.export_content(conn, scope, kind, net), name, media_type


def _export_unresolved(conn: sqlite3.Connection, params: Params) -> Download:
    what, view = _unresolved_kind(params), views.parse_view(params)
    scope, label = views.accounts_in(conn, view), views.file_label(conn, view)
    parts = ["ledgerlift", "merchants-without-a-rule" if what == "merchants" else "uncategorized", label]
    return unresolved_csv(unresolved_groups(conn, scope, what)), f"{'-'.join(filter(None, parts))}.csv", "text/csv"


def _export_rules(conn: sqlite3.Connection, params: Params) -> Download:
    return export_zip(conn), f"ledgerlift-rules-{date.today().isoformat()}.zip", "application/zip"


DOWNLOADS: dict[str, Callable[[sqlite3.Connection, Params], Download]] = {
    "/export": _export,
    "/review/unresolved/export": _export_unresolved,
    "/rules/export": _export_rules,
}


# --- One open ledger ------------------------------------------------------------


class OpenLedger:
    """A ledger that init_db has already prepared, with its background work and its API."""

    def __init__(self, paths: Paths, sample: bool = False) -> None:
        self.paths = paths
        self._sample = sample
        self.worker = Worker(paths)
        self._inbox = imports.Inbox(paths)
        self._write_lock = Lock()  # held for one short write at a time
        self.routes = Router(self._routes())

    def start(self) -> None:
        with closing(get_connection(self.paths.db)) as conn:
            waiting = self._inbox.load(conn)
        self.worker.start()
        if waiting:
            self._check_files()

    def stop(self) -> None:
        self.worker.stop()

    def _check_files(self) -> None:
        self.worker.submit("check", lambda conn: self._inbox.check(
            conn, self.worker.progress, self.worker.stopping, more_coming=lambda: self.worker.queued("check")
        ))

    def _reading(self, respond: Callable[[sqlite3.Connection, Params], Response]) -> Callable:
        def endpoint(request: Request) -> Response:
            with closing(get_connection(self.paths.db)) as conn:
                return respond(conn, first_values(request.query_params.multi_items()))

        return endpoint

    def _reading_view(self, read: ScopedRead) -> Callable:
        """A view that nobody can have any more is an error. A bad filter doesn't change the view."""
        def respond(conn: sqlite3.Connection, params: Params) -> Response:
            scope = views.accounts_in(conn, views.parse_view(params))
            return JSONResponse(read(conn, scope, params))

        return self._reading(respond)

    def _change_rules(self, change: Callable[[sqlite3.Connection], Any]) -> Any:
        with self._write_lock, closing(get_connection(self.paths.db)) as conn:
            result = change(conn)
            if rules_pending(conn):
                self.worker.request_refresh()
        return result

    def _saving(self, key: str, model: type[BaseModel], save: Save) -> Callable:
        async def endpoint(request: Request) -> Response:
            entry = parse(model, await request.body())
            saved = await run_in_threadpool(self._change_rules, lambda conn: save(conn, entry))
            return JSONResponse({key: saved})

        return endpoint

    def _deleting(self, delete: Read) -> Callable:
        def endpoint(request: Request) -> Response:
            params = first_values(request.query_params.multi_items())
            return JSONResponse(self._change_rules(lambda conn: delete(conn, params)))

        return endpoint

    def _downloading(self, make: Callable[[sqlite3.Connection, Params], Download]) -> Callable:
        def respond(conn: sqlite3.Connection, params: Params) -> Response:
            content, name, media_type = make(conn, params)
            if self._sample:  # nobody should take it for their own data later
                name = name.replace("ledgerlift-", "ledgerlift-sample-", 1)
            return _attachment(content, name, media_type)

        return self._reading(respond)

    async def _preview_rule(self, request: Request) -> Response:
        draft = parse(RuleDraft, await request.body())

        def work() -> dict[str, Any]:
            with closing(get_connection(self.paths.db)) as conn:
                return preview_rule(conn, draft)

        return JSONResponse(await run_in_threadpool(work))

    async def _import_rules(self, request: Request) -> Response:
        """Replace rules with those of a file. With preview=1, only say what that would change.

        If the file could hold several kinds of rules, answers with those, to be sent back as `kind`.
        """
        name = request.query_params.get("name") or ""
        preview = request.query_params.get("preview") == "1"
        kind = request.query_params.get("kind")
        if kind is not None and kind not in KINDS:
            raise BadRequest("LedgerLift doesn't know this kind of rules")
        content = await request.body()
        try:
            changes = await run_in_threadpool(
                self._change_rules, lambda conn: import_upload(conn, name, content, keep=not preview, kind=kind)
            )
        except UnclearKind as exc:
            return JSONResponse({"changes": [], "kinds": [{"id": kind, "label": KINDS[kind]} for kind in exc.kinds]})
        return JSONResponse({"changes": changes, "kinds": []})

    async def _answer_transfers(self, request: Request) -> Response:
        """Save what the user said about possible transfers, and match all transfers again."""
        body = parse(transfers.TransferAnswers, await request.body())
        await _run(self.worker, None, lambda conn: transfers.save_answers(conn, body))
        return JSONResponse({})

    def _status(self, request: Request) -> Response:
        return JSONResponse({**self.worker.status(), "sample": self._sample})

    def _routes(self) -> list[Route]:
        routes = [
            Route("/status", self._status, methods=["GET"]),
            *(
                Route(path, self._reading(lambda conn, params, read=read: JSONResponse(read(conn, params))), methods=["GET"])
                for path, read in READS.items()
            ),
            *(Route(path, self._reading_view(read), methods=["GET"]) for path, read in VIEW_READS.items()),
        ]
        routes += [Route(path, self._downloading(download), methods=["GET"]) for path, download in DOWNLOADS.items()]
        for path, (key, model, save, delete) in RULE_CHANGES.items():
            routes.append(Route(path, self._saving(key, model, save), methods=["POST"]))
            routes.append(Route(path, self._deleting(delete), methods=["DELETE"]))
        routes.append(Route("/rules/merchants/preview", self._preview_rule, methods=["POST"]))
        routes.append(Route("/rules/import", self._import_rules, methods=["POST"]))
        routes += import_routes(self.paths, self.worker, self._inbox, self._check_files)
        routes += statement_routes(self.paths, self.worker, self._inbox)
        routes += people_routes(self.worker, self._inbox)
        routes.append(Route("/review/transfers/answers", self._answer_transfers, methods=["POST"]))
        return routes


# --- Application ----------------------------------------------------------------

_LOG_SHOWN = 10 * 2**20  # only the end of a long log is downloaded


def app_routes(paths: Paths, settings: Settings) -> list[Route]:
    """What belongs to the app on this computer, whichever ledger is open."""

    def get_info(request: Request) -> Response:
        return JSONResponse({
            "version": __version__,
            "locations": {
                "ledger": str(paths.db),
                "statements": str(paths.raw),
                "drop_folder": str(paths.statements),
                "backups": str(paths.backups),
            },
            "set_by": paths.db_env_var,
            "replace_blocked": why_not_replaceable(paths),
        })

    def get_log(request: Request) -> Response:
        try:
            with open(paths.logs / LOG_NAME, "rb") as fh:
                fh.seek(max(0, fh.seek(0, 2) - _LOG_SHOWN))
                content = fh.read()
        except OSError as exc:
            raise NotPossible("There is no log yet.") from exc
        return _attachment(content, LOG_NAME, "text/plain")

    def quit_app(request: Request) -> Response:
        stop = getattr(request.app.state, "stop", None)
        if stop is None:
            raise NotPossible("LedgerLift can't close itself here.")
        stop()
        return JSONResponse({})

    def get_settings(request: Request) -> Response:
        return JSONResponse({"allowed_addresses": settings.allowed_addresses()})

    lock = Lock()

    async def put_settings(request: Request) -> Response:
        body = parse(SettingsBody, await request.body())

        def work() -> list[str]:
            with lock:
                return settings.set_allowed_addresses(body.allowed_addresses)

        try:
            return JSONResponse({"allowed_addresses": await run_in_threadpool(work)})
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc

    return [
        Route("/info", get_info, methods=["GET"]),
        Route("/log", get_log, methods=["GET"]),
        Route("/quit", quit_app, methods=["POST"]),
        Route("/settings", get_settings, methods=["GET"]),
        Route("/settings", put_settings, methods=["PUT"]),
    ]


def create_app(paths: Paths, port: int) -> Starlette:
    """Build the app for a ledger that init_db has already prepared.

    `port` is the one the server listens on. It is part of the addresses to accept.
    """
    settings = Settings(paths.settings)
    ledgers = Ledgers(paths, OpenLedger)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with ledgers.running():
            yield

    api = Router([*app_routes(paths, settings), *ledgers.endpoints(), Mount("/", app=ledgers)])
    return Starlette(
        routes=[Mount("/api", app=api), Mount("/", app=pages())],
        lifespan=lifespan,
        middleware=[Middleware(AddressGuard, port=port, settings=settings)],
        exception_handlers={
            HTTPException: _handle_http_error,
            BadRequest: _handle_bad_request,
            RuleFileError: _handle_not_possible,
            NotPossible: _handle_not_possible,
            views.UnknownPerson: _handle_unknown_person,
            SettingsError: _handle_settings_error,
            Exception: _handle_unexpected,
        },
    )
