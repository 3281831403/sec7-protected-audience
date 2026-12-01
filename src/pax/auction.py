"""Protected Audience style auction: eligibility, k-anonymity and second price.

One auction runs four ordered stages: bids are parsed, each bidder is checked
against the group's expiry and ad budget, the surviving bids are filtered by
k-anonymity over the *eligible* audience, and the winner is awarded at the
second price.  Nothing is mutated unless the award succeeds.
"""

from __future__ import annotations

GROUPS_PER_AD = 2
MAX_ADS = 20
MAX_BID = 1000
GROUP_PARAMS = ("exp", "ads")
BID_FIELDS = ("group", "ad", "bid")
_NAME_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789_-")


def _norm_owner(value):
    if not isinstance(value, str):
        raise ValueError("invalid group")
    scheme, sep, rest = value.strip().partition("://")
    if not sep or scheme.lower() != "https" or not rest:
        raise ValueError("invalid group")
    if "?" in rest or "#" in rest:
        raise ValueError("invalid group")
    authority = rest.split("/", 1)[0]
    if "@" in authority:
        raise ValueError("invalid group")
    host, colon, port = authority.partition(":")
    host = host.lower()
    if host.endswith("."):
        host = host[:-1]
    if not host or any(not label or len(label) > 63 for label in host.split(".")):
        raise ValueError("invalid group")
    if not colon:
        return "https://" + host
    if not (port.isascii() and port.isdigit()):
        raise ValueError("invalid group")
    number = int(port)
    if not 0 < number < 65536:
        raise ValueError("invalid group")
    if number == 443:
        return "https://" + host
    return "https://" + host + ":" + str(number)


def _check_name(name):
    if not isinstance(name, str):
        raise ValueError("invalid group")
    text = name.strip()
    if not text or len(text) > 24 or any(ch not in _NAME_CHARS for ch in text.lower()):
        raise ValueError("invalid group")
    return text


def key_of(owner, name):
    """Return the auction key of one interest group."""
    return _norm_owner(owner) + "/" + _check_name(name).lower()


def parse_group(raw):
    """Parse ``<owner>|<name>|exp=<seconds>|ads=<budget>``."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("invalid group")
    parts = raw.split("|")
    if len(parts) < 2:
        raise ValueError("invalid group")
    owner = _norm_owner(parts[0])
    name = _check_name(parts[1])
    seen = {}
    warnings = []
    for part in parts[2:]:
        part = part.strip()
        if not part:
            continue
        field, sep, value = part.partition("=")
        field = field.strip().lower()
        if not sep or not field:
            raise ValueError("invalid group")
        if field not in GROUP_PARAMS:
            warnings.append("unknown:" + field)
            continue
        if field in seen:
            warnings.append("duplicate:" + field)
            continue
        seen[field] = value.strip()
    if "exp" not in seen:
        raise ValueError("invalid group")
    expires = seen["exp"]
    if not (expires.isascii() and expires.isdigit()):
        raise ValueError("invalid group")
    ads = 1
    if "ads" in seen:
        text = seen["ads"]
        if text.isascii() and text.isdigit() and 1 <= int(text) <= MAX_ADS:
            ads = int(text)
        else:
            warnings.append("ads-invalid")
    return {
        "owner": owner,
        "name": name,
        "expires_at": int(expires),
        "ads": ads,
        "warnings": sorted(set(warnings)),
    }


def parse_bid(raw):
    """Parse ``group=<owner>/<name>;ad=ad-<n>;bid=<1..1000>``."""
    if not isinstance(raw, str):
        raise ValueError("invalid bid")
    fields = {}
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        field, sep, value = part.partition("=")
        field = field.strip().lower()
        if not sep or field not in BID_FIELDS or field in fields:
            raise ValueError("invalid bid")
        fields[field] = value.strip()
    for field in BID_FIELDS:
        if field not in fields:
            raise ValueError("invalid bid")
    owner, sep, name = fields["group"].rpartition("/")
    if not sep or not owner or not name:
        raise ValueError("invalid bid")
    ad = fields["ad"]
    if not ad.startswith("ad-") or not (ad[3:].isascii() and ad[3:].isdigit()):
        raise ValueError("invalid bid")
    if int(ad[3:]) < 1:
        raise ValueError("invalid bid")
    amount = fields["bid"]
    if not (amount.isascii() and amount.isdigit()):
        raise ValueError("invalid bid")
    value = int(amount)
    if not 1 <= value <= MAX_BID:
        raise ValueError("invalid bid")
    return {"key": key_of(owner, name), "ad": ad, "bid": value}


def _is_stale(deadline, now):
    return now > deadline


def _check_state(state):
    if not isinstance(state, dict):
        raise ValueError("invalid state")
    if not isinstance(state.get("groups"), dict) or not isinstance(state.get("wins"), dict):
        raise ValueError("invalid state")
    for group in state["groups"].values():
        if not isinstance(group, dict):
            raise ValueError("invalid state")
        for field in ("expires_at", "ads", "spent"):
            if not isinstance(group.get(field), int):
                raise ValueError("invalid state")


def eligible(state, bid, now):
    """Return whether one bid may take part in the auction at ``now``."""
    _check_state(state)
    if not isinstance(bid, dict):
        raise ValueError("invalid bid")
    if not isinstance(now, int) or isinstance(now, bool):
        raise ValueError("invalid time")
    group = state["groups"].get(bid.get("key"))
    if group is None:
        return {"ok": False, "codes": ["unknown-group"]}
    codes = []
    if _is_stale(group["expires_at"], now):
        codes.append("group-expired")
    if group["spent"] >= group["ads"]:
        codes.append("ad-budget-exhausted")
    return {"ok": not codes, "codes": sorted(codes)}


def _copy(state):
    return {
        "groups": {key: dict(value) for key, value in state["groups"].items()},
        "wins": dict(state["wins"]),
    }


def _report(bid, outcome, reason):
    return {
        "group": bid["key"],
        "ad": bid["ad"],
        "bid": bid["bid"],
        "outcome": outcome,
        "reason": reason,
    }


def auction(state, bids, now):
    """Run one auction and return the award plus per-bid reports."""
    _check_state(state)
    if not isinstance(now, int) or isinstance(now, bool):
        raise ValueError("invalid time")
    if not isinstance(bids, (list, tuple)):
        raise ValueError("invalid bids")
    parsed = []
    for item in bids:
        if isinstance(item, str):
            parsed.append(parse_bid(item))
        elif isinstance(item, dict) and set(item) >= {"key", "ad", "bid"}:
            parsed.append({"key": item["key"], "ad": item["ad"], "bid": item["bid"]})
        else:
            raise ValueError("invalid bids")
    checked = [(bid, eligible(state, bid, now)) for bid in parsed]
    live = [bid for bid, verdict in checked if verdict["ok"]]
    audience = {}
    for bid in live:
        audience.setdefault(bid["ad"], set()).add(bid["key"])
    final = []
    reports = []
    for bid, verdict in checked:
        if not verdict["ok"]:
            reports.append(_report(bid, "loss", ",".join(verdict["codes"])))
            continue
        if len(audience.get(bid["ad"], ())) < GROUPS_PER_AD:
            reports.append(_report(bid, "loss", "k-anonymity"))
            continue
        final.append(bid)
    if not final:
        reports.sort(key=lambda row: (row["group"], row["ad"], row["bid"]))
        return {
            "state": _copy(state),
            "winner": "",
            "ad": "",
            "price": 0,
            "reports": tuple(reports),
            "codes": ["no-eligible-bids"],
        }
    final.sort(key=lambda bid: (-bid["bid"], bid["key"]))
    winner = final[0]
    runner = final[1] if len(final) > 1 else None
    price = runner["bid"] if runner is not None else 1
    if price < 1:
        price = 1
    new = _copy(state)
    new["groups"][winner["key"]]["spent"] += 1
    new["wins"][winner["key"]] = new["wins"].get(winner["key"], 0) + 1
    for bid in final[1:]:
        reports.append(_report(bid, "loss", "outbid"))
    reports.append(_report(winner, "win", ""))
    reports.sort(key=lambda row: (row["group"], row["ad"], row["bid"]))
    return {
        "state": new,
        "winner": winner["key"],
        "ad": winner["ad"],
        "price": price,
        "reports": tuple(reports),
        "codes": [],
    }


def advance(state, now):
    """Drop stale groups; the win history is kept and repeat calls are inert."""
    _check_state(state)
    if not isinstance(now, int) or isinstance(now, bool):
        raise ValueError("invalid time")
    new = _copy(state)
    dropped = []
    for key in sorted(new["groups"]):
        if _is_stale(new["groups"][key]["expires_at"], now):
            del new["groups"][key]
            dropped.append(key)
    return {"state": new, "dropped": tuple(dropped)}


def summary(state):
    """Aggregate groups, spend and wins without touching the input."""
    _check_state(state)
    groups = state["groups"]
    return {
        "groups": len(groups),
        "spent": {key: groups[key]["spent"] for key in sorted(groups)},
        "wins": {key: state["wins"][key] for key in sorted(state["wins"])},
        "ads_left": sum(groups[key]["ads"] - groups[key]["spent"] for key in groups),
    }