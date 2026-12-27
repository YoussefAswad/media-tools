"""Which device is which. The cases are the ones the router's own history here contains."""

from __future__ import annotations

from orchestrator.devices import Directory
from orchestrator.wan_usage import DeviceUsage, fold_identities

A, B, C = "AA:AA:AA:AA:AA:01", "AA:AA:AA:AA:AA:02", "AA:AA:AA:AA:AA:03"


def test_a_renamed_device_keeps_its_owner() -> None:
    who = Directory({A: ["Sams-phone", "Pixel-9"]}, None, {"Pixel-9": "sam"})
    assert who.labels() == ["Sams-phone"]
    assert who.owner("Sams-phone") == "sam"


def test_two_iphones_are_two_devices() -> None:
    who = Directory({A: ["iPhone"], B: ["iPhone"]})
    assert who.labels() == ["iPhone (AA:01)", "iPhone (AA:02)"]
    owners = who.assign("iPhone (AA:01)", "jamie")
    assert owners == {A: "jamie"}  # never the name, which a guest's phone also has
    after = Directory({A: ["iPhone"], B: ["iPhone"]}, None, owners)
    assert after.owner("iPhone (AA:01)") == "jamie" and after.owner("iPhone (AA:02)") == ""


def test_nameless_devices_are_not_one_device() -> None:
    who = Directory({A: [], B: []})
    rows = [DeviceUsage((m,), "Unknown", "", 5, 0) for m in (A, B)]
    assert [d.host for d in fold_identities(rows, who)] == ["Unnamed (AA:01)", "Unnamed (AA:02)"]


def test_a_random_address_still_inherits_by_name() -> None:
    names = {A: ["Android-TV-Box"]}
    owners = Directory(names).assign("Android-TV-Box", "shared")
    assert owners == {"Android-TV-Box": "shared", A: "shared"}
    later = Directory({**names, B: ["Android-TV-Box"]}, None, owners)
    assert later.macs("Android-TV-Box") == [A, B]
    assert later.owner("Android-TV-Box") == "shared"


def test_one_name_with_two_owners_is_two_rows() -> None:
    names = {A: ["Spare-Phone"], B: ["Spare-Phone"]}
    who = Directory(names, None, {"Spare-Phone": "sam", B: "alex"})
    assert who.owner("Spare-Phone") == "sam"
    assert who.owner("Spare-Phone (AA:02)") == "alex"
    # taking one away leaves the other alone, and does not fall back to the shared name
    after = Directory(names, None, who.assign("Spare-Phone (AA:02)", ""))
    assert after.owner("Spare-Phone") == "sam"
    assert after.owner("Spare-Phone (AA:02)") == ""


def test_taking_an_owner_away_beats_an_older_name() -> None:
    names = {A: ["new", "old"]}
    who = Directory(names, None, {"old": "sam"})
    assert Directory(names, None, who.assign("new", "")).owner("new") == ""


def test_a_name_written_down_before_a_rename_still_finds_the_device() -> None:
    who = Directory({A: ["new", "old"], B: ["Bobs-phone", "iPhone"], C: ["iPhone"]})
    assert who.resolve("old") == "new"
    assert who.resolve("iPhone (AA:02)") == "Bobs-phone"
    assert who.resolve("iPhone") == "iPhone"  # fits two devices, so it is not guessed


def test_an_alias_makes_a_generic_name_particular() -> None:
    who = Directory({A: ["iPhone"], B: ["iPhone"]}, {A.lower(): "Sam", B: "Sam"}, {"Sam": "sam"})
    assert who.labels() == ["Sam"] and who.owner("Sam") == "sam"


def test_addresses_ending_alike_never_merge() -> None:
    other = "BB:BB:BB:BB:AA:01"
    who = Directory({A: [], other: []})
    assert len(who.labels()) == 2 and who.label(A) != who.label(other)
