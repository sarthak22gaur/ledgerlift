"""Write made-up statement files that the real parsers can read."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path

AMEX_HEADER = (
    "Date", "Description", "Amount", "Extended Details", "Appears On Your Statement As",
    "Address", "City/State", "Zip Code", "Country", "Reference", "Category",
)

# Day, description, amount and optionally a reference. A purchase has a positive amount.
Row = tuple


def write_pdf(path: Path, text: str, lines_per_page: int = 55) -> Path:
    """Write text to a PDF, one line below the other, without any library."""
    lines = text.strip("\n").split("\n")
    pages = [lines[i : i + lines_per_page] for i in range(0, len(lines), lines_per_page)]
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for number, page in enumerate(pages):
        shown = "".join(
            "({}) Tj T*\n".format(line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)"))
            for line in page
        )
        stream = f"BT /F1 9 Tf 12 TL 40 760 Td\n{shown}ET".encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * number} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    data, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def month(year: int, number: int) -> tuple[date, date]:
    start = date(year, number, 1)
    return start, (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def _money(value: float) -> str:
    return f"{value:,.2f}"


def _signed(value: float) -> str:
    return f"{'-' if value < 0 else ''}${_money(abs(value))}"


def _day(day: date) -> str:
    return f"{day:%b} {day.day}, {day.year}"


def chase_card(
    folder: Path, last4: str, period: tuple[date, date], rows: Iterable[Row],
    beginning: float = 100.0, off_by: float = 0, name: str | None = None,
) -> Path:
    """A Chase credit card statement. `off_by` makes its balances wrong."""
    rows = list(rows)
    start, end = period
    text = [
        f"Account Number: XXXX XXXX XXXX {last4}",
        f"Previous Balance ${_money(beginning)}",
        f"New Balance ${_money(beginning + sum(row[2] for row in rows) + off_by)}",
        f"Opening/Closing Date {start:%m/%d/%y} - {end:%m/%d/%y}",
        "www.chase.com",
        "AACCCCOOUUNNTT AACCTTIIVVIITTYY",  # headings come out doubled
        "PAYMENTS AND OTHER CREDITS",
        *(f"{day:%m/%d} {text} {_money(amount)}" for day, text, amount in rows if amount < 0),
        "PURCHASE",
        *(f"{day:%m/%d} {text} {_money(amount)}" for day, text, amount in rows if amount >= 0),
        f"{end.year} Totals Year-to-Date",
    ]
    return write_pdf(folder / (name or f"{end:%Y%m%d}-statements-{last4}-.pdf"), "\n".join(text))


def chase_checking(
    folder: Path, last4: str, period: tuple[date, date], rows: Iterable[Row], beginning: float = 1000.0
) -> Path:
    """A Chase checking statement. Here money out has a negative amount."""
    rows = list(rows)
    start, end = period
    ending = beginning + sum(row[2] for row in rows)
    text = [
        f"00000000123{last4}",
        f"{start:%B} {start.day}, {start.year} through {end:%B} {end.day}, {end.year}",
        "JPMorgan Chase Bank, N.A.",
        "Account Number:",
        "*start*summary",
        "CHECKING SUMMARY",
        f"Beginning Balance ${_money(beginning)}",
        f"Ending Balance ${_money(ending)}",
        "*end*summary",
        "*start*transaction detail",
        "TRANSACTION DETAIL",
        "DATE DESCRIPTION AMOUNT BALANCE",
    ]
    for title, wanted in (("Deposits and Additions", True), ("Electronic Withdrawals", False)):
        text.append(title)
        text += [
            f"{day:%m/%d} {name} {_money(amount)} {_money(beginning)}"
            for day, name, amount in rows if (amount > 0) == wanted
        ]
    text += [f"Ending Balance ${_money(ending)}", "*end*transaction detail"]
    return write_pdf(folder / f"{end:%Y%m%d}-statements-{last4}-.pdf", "\n".join(text))


def capital_one(
    folder: Path, last4: str, period: tuple[date, date], rows: Iterable[Row], beginning: float = 50.0
) -> Path:
    """A Capital One credit card statement."""
    rows = list(rows)
    start, end = period
    text = [
        f"Venture X Card | Visa Infinite ending in {last4}",
        f"{_day(start)} - {_day(end)} | {(end - start).days + 1} days in Billing Cycle",
        f"Previous Balance ${_money(beginning)}",
        f"New Balance ${_money(beginning + sum(row[2] for row in rows))}",
        f"JANE EXAMPLE #{last4}: Payments, Credits and Adjustments",
        *(f"{day:%b} {day.day} {day:%b} {day.day} {name} - ${_money(-amount)}" for day, name, amount in rows if amount < 0),
        f"JANE EXAMPLE #{last4}: Transactions",
        *(f"{day:%b} {day.day} {day:%b} {day.day} {name} ${_money(amount)}" for day, name, amount in rows if amount >= 0),
    ]
    return write_pdf(folder / f"Statement_{end:%m%Y}_{last4}.pdf", "\n".join(text))


def deserve(folder: Path, last4: str, period: tuple[date, date], rows: Iterable[Row], beginning: float = 30.0) -> Path:
    """A Deserve credit card statement."""
    rows = list(rows)
    start, end = period
    text = [
        "Deserve EDU",
        f"Account Number: 900000050080{last4}",
        f"Statement Period: {start:%m/%d/%y} to {end:%m/%d/%y}",
        f"Previous Balance ${_money(beginning)}",
        f"New Balance ${_money(beginning + sum(row[2] for row in rows))}",
        "Payments and Credits",
        *(
            f"{1000000000 + n} {day:%m/%d/%y} {day:%m/%d/%y} {name} (${_money(-amount)})"
            for n, (day, name, amount) in enumerate(rows) if amount < 0
        ),
        "New Charges",
        *(
            f"{last4} {1000000000 + n} {day:%m/%d/%y} {day:%m/%d/%y} {name} ${_money(amount)}"
            for n, (day, name, amount) in enumerate(rows) if amount >= 0
        ),
    ]
    return write_pdf(folder / f"{end:%B_%Y}_STATEMENT.pdf", "\n".join(text))


def sofi(folder: Path, name: str, period: tuple[date, date], checking: Iterable[Row], savings: Iterable[Row]) -> Path:
    """A SoFi statement of two accounts. In this and the next two, money out has a negative amount."""
    start, end = period
    text = ["SoFi Bank, N.A.", f"Monthly Statement Period {_day(start)} - {_day(end)}"]
    for title, last4, rows in (("Checking", "4567", checking), ("Savings", "8901", savings)):
        text.append(f"{title} Account - {last4}")
        text += [f"{_day(day)} {name_} {_signed(amount)} $500.00" for day, name_, amount in rows]
    return write_pdf(folder / name, "\n".join(text))


def wealthfront_cash(folder: Path, period: tuple[date, date], rows: Iterable[Row], beginning: float = 100.0) -> Path:
    """A Wealthfront cash account statement."""
    rows = list(rows)
    start, end = period
    text = [
        f"Individual Cash Account | {start:%B} {start.day} - {end.day}, {end.year}",
        "Wealthfront: 8W000TEST",
        f"Starting Balance ${_money(beginning)}",
        f"Ending Balance ${_money(beginning + sum(row[2] for row in rows))}",
        "Deposits/Credits to Wealthfront Brokerage",
        *(f"{day:%m/%d/%Y} {name} Received -- {_signed(amount)}" for day, name, amount in rows if amount >= 0),
        "Withdrawals/Debits from Wealthfront Brokerage",
        *(f"{day:%m/%d/%Y} {name} Disbursed -- {_signed(amount)}" for day, name, amount in rows if amount < 0),
    ]
    return write_pdf(folder / f"STATEMENT_{end:%Y-%m}_example.pdf", "\n".join(text))


def green_dot(folder: Path, period: tuple[date, date], rows: Iterable[Row]) -> Path:
    """A Wealthfront statement from Green Dot Bank."""
    start, end = period
    text = [
        "Green Dot Bank",
        "Account Number 0000-0000-0000-12",
        f"STATEMENT PERIOD {start:%b. %d, %Y} to {end:%b. %d, %Y}",
        "TRANSACTIONS",
        *(f"{day:%m/%d/%Y} {name} {'-' if amount < 0 else '+'} ${_money(abs(amount))}" for day, name, amount in rows),
    ]
    return write_pdf(folder / f"GREEN_DOT_STATEMENT_{end:%Y-%m}_example.pdf", "\n".join(text))


def amex(folder: Path, name: str, rows: Iterable[Row]) -> Path:
    """An American Express activity export."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(AMEX_HEADER)
        for day, text, amount, *reference in rows:
            quoted = f"'{reference[0]}'" if reference and reference[0] else ""
            writer.writerow([f"{day:%m/%d/%Y}", text, f"{amount:.2f}", "", text, "", "", "", "", quoted, ""])
    return path
