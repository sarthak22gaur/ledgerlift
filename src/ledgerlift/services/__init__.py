"""Everything the app and the CLI can do with a ledger, without printing or HTTP."""


class NotPossible(Exception):
    """Something the user asked for can't be done. The message tells them why."""


class AlreadyCovered(Exception):
    """The account has a statement for these days already, so the user has to confirm."""
