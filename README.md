# LedgerLift

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

See where your money goes, without giving anyone access to your bank.

LedgerLift reads the statements you download from your bank and turns them into one searchable history: spending by month, category and merchant, across all your accounts. It runs on your own computer and opens in your browser. There is no account to create, and your statements are not uploaded anywhere.

## Is it for you?

It suits you if you

- have accounts at the [banks below](#supported-banks),
- are fine with downloading your statements about once a month, and
- want your financial history in files you own.

It is not for you if you want automatic bank connections, a phone app, budgets, investment tracking or bill payments. LedgerLift has none of these.

## Supported banks

| Bank | Accounts | File to download |
|---|---|---|
| American Express | Credit cards | CSV, with all additional transaction details included |
| Capital One | Credit cards | PDF statement |
| Chase | Checking, credit cards | PDF statement |
| Deserve | Credit cards | PDF statement |
| SoFi | Checking and savings | PDF statement |
| Wealthfront | Cash account, including Green Dot statements | PDF statement |

These are US statements in English. Each bank needs its own reader, so files from other banks don't work until someone [adds one](CONTRIBUTING.md#adding-a-bank). Scanned or photographed statements don't work either, because LedgerLift needs the text in the PDF.

## Install

You need an internet connection to install, but no Python, developer tools or GitHub account.

These commands install the newest version on the [releases page](https://github.com/sarthak22gaur/ledgerlift/releases). If that page has no release yet, they fail with a "404" error. Until then, you can [run LedgerLift from its source code](CONTRIBUTING.md#set-up).

**macOS or Linux.** Open Terminal, paste this line and press Return:

```bash
curl -fsSL https://github.com/sarthak22gaur/ledgerlift/releases/latest/download/install.sh | sh
```

**Windows.** Open PowerShell, paste this line and press Enter:

```powershell
irm https://github.com/sarthak22gaur/ledgerlift/releases/latest/download/install.ps1 | iex
```

LedgerLift then opens in your browser. The window you pasted the line into runs it, so leave that open while you use it.

**Next time,** open a new Terminal or PowerShell window and run:

```bash
ledgerlift
```

To close LedgerLift, choose **Settings → About → Close LedgerLift**, or press Ctrl+C in its window.

<details>
<summary>What the install line does</summary>

It downloads LedgerLift from this repository's releases, checks that the download is complete, and installs it for your user only with [uv](https://docs.astral.sh/uv/), a tool that installs Python programs. If you don't have uv, it adds it in `.local/bin` in your home folder. uv downloads Python 3.13 if it needs to, without touching any other Python. So that new windows find the `ledgerlift` command, uv may add its folder to your PATH.

You can read the scripts first: [install.sh](scripts/install.sh) and [install.ps1](scripts/install.ps1).

</details>

## First use

1. To look around first, choose **Try sample data**. It opens a made-up household of two people that is kept apart from your own data.
2. Download a few months of statements from your bank's website.
3. Drop the files on the page, or click **Choose files**. LedgerLift finds out which bank and account each file belongs to, and shows what it would add. Nothing is saved until you click **Import**.
4. Answer what it asks. It only asks when it can't be sure, for example which of two cards a file belongs to.
5. Open **Review → Uncategorized** and give the merchants listed there a category. LedgerLift remembers it for next time.

Many merchants get a category by themselves. Where one is wrong, correct it, and all totals follow.

### More than one person

Open **Settings → People → Add someone**, then say whose each account is: yours, theirs or shared. When you add statements after that, LedgerLift knows whose they are by the account number. If a file has none, or a new one, it asks **Whose is this?** You can also choose the person before you drop the files. Change the owner of an account under **Statements → Accounts**.

Choose whose numbers to see at the top of each page: everyone's, one person's with or without what is shared, or only what is shared. **Home** also compares what each person spent.

Money that goes from one person to another isn't income or spending. In one person's numbers it is listed as **Within the household**. When LedgerLift isn't sure whether two payments belong together, it asks under **Review → Transfers**. It finds more by itself if you add the names your banks use under **Settings → People → Names on statements**.

### Transfers it missed or got wrong

Under **Transactions**, open the menu of a transaction and choose **This was a transfer**. Then pick the other account and the matching payment. To take a transfer apart, choose **Not a transfer** in the same menu.

## Every month

1. Open LedgerLift. **Home** lists the statements that are missing.
2. Download them from your bank and drop them on the page. Adding a file twice, or CSV files that cover some of the same days, doesn't count a purchase twice.
3. Look at the balance check of each file. It compares the transactions with the balances printed on the statement, so you know that nothing was missed. Some statements have no balances to compare, and LedgerLift says so.
4. Go through **Review**.
5. Make a backup.

## Backups

Choose **Settings → Backup → Download backup**. You get one file with everything: statements, transactions, accounts, rules and your corrections. Keep it off this computer, for example on an external drive. **It isn't protected by a password,** so keep it somewhere private.

To go back to a backup, or to move to another computer, install LedgerLift and choose the file under **Settings → Backup → Restore a backup**. You see what is in it before anything changes, and the ledger it replaces is kept.

Nobody else has a copy of your data. If you lose the computer without a backup, it is gone.

## Privacy

- Your statements, transactions and rules are in one folder on your computer. **Settings → Data** shows where.
- LedgerLift sends nothing to its author or anyone else: no usage statistics, no error reports, no check for updates. Only installing and updating use the internet.
- It never asks for your bank login.
- Other devices can't open it, because it only answers requests from your own computer.

What it does **not** do:

- It has no login. Anyone who can use your computer can open it.
- It doesn't encrypt your files. Use your system's disk encryption: FileVault on macOS, BitLocker on Windows, or LUKS on Linux.
- It can't protect files you share yourself, such as backups, exports or the log under **Settings → About**.

### Opening it from another device

LedgerLift has no remote access of its own. If you run your own private proxy, such as Tailscale Serve, add its hostname under **Settings → About → Other addresses**. A plain name such as `my-mac.example.ts.net` means the default port; write `name:8443` for another one.

> **Warning: there is no login.** Anyone who can reach that address can read, change, download and delete everything. The list of addresses is not a password. Limit who can connect in the proxy itself, and never make the address public, for example with Tailscale Funnel.

## Update

Close LedgerLift, then run the [install line](#install) again. Your data and settings stay. If a new version has to change how the ledger is stored, it makes a copy first. To be safe, make a backup too.

`uv tool upgrade` doesn't work, because LedgerLift is not in Python's package index.

## Uninstall

Close LedgerLift, then run this in a new Terminal or PowerShell window:

```bash
uv tool uninstall ledgerlift
```

This keeps your data. To delete that too, delete this folder. **This can't be undone.**

| System | Folder |
|---|---|
| macOS | `~/Library/Application Support/LedgerLift` |
| Linux | `~/.local/share/LedgerLift` |
| Windows | `%LOCALAPPDATA%\LedgerLift` |

## If something goes wrong

| What you see | What to do |
|---|---|
| The install line ends with "404" | There is no release yet, or GitHub can't be reached. See the [releases page](https://github.com/sarthak22gaur/ledgerlift/releases). |
| `ledgerlift` is not found | Open a new Terminal or PowerShell window. If that doesn't help, run the install line again. |
| "LedgerLift isn't running" in the browser | Its window was closed. Open Terminal or PowerShell and run `ledgerlift`. |
| "LedgerLift is already open with this ledger" | It runs in another window. Use that one, or close it first. |
| "LedgerLift can't read this bank yet" | The bank isn't supported, or it changed its statements. |
| "This PDF has no text in it" | It is a scan or a photo. Download the original from your bank. |
| "This PDF can't be opened" | It may be damaged or protected with a password. Download it again, or save a copy without the password. |
| "The balances don't add up" | LedgerLift missed something in that file, so it didn't import it. Your other data is unchanged. Please report it. |
| A category is wrong | Correct it under **Transactions** or **Review**, or add a rule under **Settings → Rules**. |

[Report other problems here](https://github.com/sarthak22gaur/ledgerlift/issues/new/choose). **Never attach a real statement, a backup, the log or a screenshot with real transactions.** Issues are public.

## What to expect

One person maintains LedgerLift in their spare time. Help and fixes are best-effort, with no promise of an answer or a date. Banks change their statements now and then, and a file that worked last month can stop working until someone updates its reader. The balance check catches most such cases.

LedgerLift is used most on macOS. Linux and Windows support is newer and less tried.

Known limits:

- American Express files don't include the card number. If you have several Amex accounts, LedgerLift asks which one a file belongs to. In a ledger with several people it also asks whose a file is, unless you choose that when you add it.
- If two exports cover the same day and have no reference numbers, two identical purchases on that day can look like one. LedgerLift lists what it matched before you import.

Check numbers that matter, for example for taxes, against your statements. LedgerLift comes without any warranty.

## For developers

[CONTRIBUTING.md](CONTRIBUTING.md) explains how to run LedgerLift from source, add a bank and make a release. The [reference](docs/reference.md) covers the commands, environment variables, storage and how categories are decided.

## License

[MIT](LICENSE). You may use, change and share LedgerLift, also commercially, if you keep the copyright and license notice.
