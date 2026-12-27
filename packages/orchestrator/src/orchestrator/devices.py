"""Which device is which, and whose it is.

The router offers two facts about a device and neither is an identity. Its **address** is stable
for most hardware, but some devices randomise it (the TV box here arrived under three). Its
**name** is stable until someone renames it, is shared by every phone that calls itself "iPhone",
and is sometimes missing: the router then reports ``Unknown`` or the bare address.

So ownership is looked up by address first and by name second, and the name lookup covers every
name that address has *ever* reported. A renamed phone keeps its owner, a phone the router
briefly forgets the name of keeps both, and a newly randomised address still inherits the owner
its name points at.

Names that many devices share (:data:`_GENERIC`) never join two addresses, because that would
hand a guest's iPhone to whoever owns the first one. Those rows carry the end of their address,
so they can be told apart.

Pure: no database and no config file, like :mod:`orchestrator.quota`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

#: Factory names that say what a thing is, not which one it is.
_GENERIC = frozenset({
    "iphone", "ipad", "ipod", "applewatch", "watch", "macbook", "macbookair", "macbookpro",
    "imac", "mac", "android", "phone", "tablet", "laptop", "desktop", "pc", "localhost",
})
_SUFFIX = re.compile(r"\(([0-9A-Za-z:]{5})\)$")


def is_nameless(host: str | None, mac: str) -> bool:
    """Whether the router had no name for the device, whatever it wrote in the name's place."""
    text = (host or "").strip()
    return not text or text.casefold() == "unknown" or text.upper() == mac.upper()


def is_generic(name: str) -> bool:
    return re.sub(r"[\s_-]", "", name).casefold() in _GENERIC


def _short(mac: str) -> str:
    return mac[-5:]


class Directory:
    """Every address the router has reported, resolved to one label and one owner per device.

    ``names`` maps an address to the real names it has reported, latest first (empty if it never
    had one). ``owners`` is ``quotas.devices``: an address or a name to an owner, where an empty
    owner on an address means "nobody, whatever its name says".
    """

    def __init__(
        self,
        names: Mapping[str, Sequence[str]],
        aliases: Mapping[str, str] | None = None,
        owners: Mapping[str, str] | None = None,
    ) -> None:
        self._names = names
        self._aliases = {k.upper(): v for k, v in (aliases or {}).items()}
        self._owners = dict(owners or {})
        self._owners_upper = {k.upper(): v for k, v in self._owners.items()}
        self._label: dict[str, str] = {}
        self._macs: dict[str, list[str]] = {}
        self._owner: dict[str, str] = {}

        by_name: dict[str, dict[str, list[str]]] = {}
        for mac in names:
            owner, name = self._owner_of_mac(mac), self._current_name(mac)
            if not name:
                self._add(f"Unnamed ({_short(mac)})", owner, [mac])
            elif not self._joins(mac, name):
                self._add(f"{name} ({_short(mac)})", owner, [mac])
            else:
                by_name.setdefault(name, {}).setdefault(owner, []).append(mac)
        for name, groups in by_name.items():
            # One name, two owners: two devices. The one the name itself points at keeps it bare.
            named = self._owners.get(name)
            bare = named if named in groups else max(groups)
            for owner, macs in groups.items():
                label = name if owner == bare else f"{name} ({_short(min(macs))})"
                self._add(label, owner, macs)

    def _add(self, label: str, owner: str, macs: list[str]) -> None:
        if label in self._macs:  # two addresses ending alike: spell this one out
            label = f"{label} {min(macs)}"
        self._macs[label] = macs
        self._owner[label] = owner
        for mac in macs:
            self._label[mac] = label

    def _current_name(self, mac: str) -> str:
        return self._aliases.get(mac.upper()) or next(iter(self._names.get(mac, ())), "")

    def _joins(self, mac: str, name: str) -> bool:
        """Whether this name is particular enough to say two addresses are one device."""
        return mac.upper() in self._aliases or not is_generic(name)

    def _owner_of_mac(self, mac: str) -> str:
        if mac.upper() in self._owners_upper:
            return self._owners_upper[mac.upper()]
        known = [self._aliases.get(mac.upper(), ""), *self._names.get(mac, ())]
        return next((self._owners[n] for n in known if self._owners.get(n)), "")

    # --- lookups ----------------------------------------------------------------------

    def label(self, mac: str, reported: str = "") -> str:
        """What the device at this address is called, and grouped under."""
        if mac in self._label:
            return self._label[mac]
        name = self._aliases.get(mac.upper()) or ("" if is_nameless(reported, mac) else reported)
        if not name:
            return f"Unnamed ({_short(mac)})"
        return name if self._joins(mac, name) else f"{name} ({_short(mac)})"

    def labels(self) -> list[str]:
        return list(self._macs)

    def macs(self, label: str) -> list[str]:
        return list(self._macs.get(label, ()))

    def owner(self, label: str) -> str:
        """The owner's key, or "" for nobody."""
        if label in self._owner:
            return self._owner[label]
        return self._owners.get(label, "")

    def resolve(self, name: str) -> str:
        """The current label for a name written down earlier, in config or on a download.

        Follows a rename. A name that fits several devices, or none, is returned as it is.
        """
        if name in self._macs:
            return name
        if tail := _SUFFIX.search(name):
            hits = {lb for mac, lb in self._label.items() if _short(mac) == tail.group(1)}
        else:
            hits = {self._label[mac] for mac, past in self._names.items() if name in past}
        return hits.pop() if len(hits) == 1 else name

    # --- changing an owner ------------------------------------------------------------

    def assign(self, label: str, owner: str) -> dict[str, str]:
        """``quotas.devices`` with this device given to ``owner`` ("" for nobody).

        The address is always written, so the owner survives a rename. The name is written as
        well when it is particular to this device, so that a fresh random address inherits it.
        """
        macs = self.macs(label)
        gone = {m.upper() for m in macs}
        out = {k: v for k, v in self._owners.items() if k.upper() not in gone}
        if macs:
            name = self._current_name(macs[0])
            particular = bool(name) and self._joins(macs[0], name) and not any(
                self._current_name(m) == name for m in self._names if m.upper() not in gone
            )
        else:
            name, particular = label, True
        if owner:
            if particular:
                out[name] = owner
            out.update(dict.fromkeys(macs, owner))
            return out
        if particular:
            out.pop(name, None)
        # An older name, or one shared with another device, may still point at someone.
        left = Directory(self._names, self._aliases, out)
        out.update({m: "" for m in macs if left._owner_of_mac(m)})
        return out
