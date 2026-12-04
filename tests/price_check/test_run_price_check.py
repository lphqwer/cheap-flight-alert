import pytest

from execution.price_check.run_price_check import main, parse_args


def test_parses_slot_and_dry_run():
    args = parse_args(["--slot", "evening", "--dry-run"])
    assert (args.slot, args.dry_run) == ("evening", True)
    assert main(["--slot", "morning"]) == 0


def test_rejects_unknown_slot():
    with pytest.raises(SystemExit):
        parse_args(["--slot", "noon"])
