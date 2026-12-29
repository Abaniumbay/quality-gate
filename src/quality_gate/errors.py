"""The one error every part raises when its input cannot be judged."""


class Rejected(Exception):
    """The input cannot be judged (a bad configuration, an unreadable report, an unknown base).

    The command reports it and exits with status 2 without writing a report, so a broken setup is
    never mistaken for a passing or failing change.
    """
