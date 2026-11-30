"""Public smoke tests for the Protected Audience auction."""

from __future__ import annotations

import pytest

from pax import advance, auction, eligible, key_of, parse_bid, parse_group, summary

KEY_A = "https://a.example/alpha"
KEY_B = "https://b.example/beta"
KEY_C = "https://c.example/gamma"
KEY_D = "https://d.example/delta"

BID_A = "group=https://a.example/alpha;ad=ad-1;bid=100"
BID_B = "group=https://b.example/beta;ad=ad-1;bid=90"
BID_C = "group=https://c.example/gamma;ad=ad-2;bid=200"
BID_D = "group=https://d.example/delta;ad=ad-2;bid=300"


def _group(expires_at, ads=5, spent=0):
    return {"expires_at": expires_at, "ads": ads, "spent": spent}


def _state(groups=None, wins=None):
    return {"groups": dict(groups or {}), "wins": dict(wins or {})}


def test_group_descriptor_is_normalised() -> None:
    group = parse_group("HTTPS://Ads.Example:443/|Spotlight|exp=1700|ads=6")
    assert group["owner"] == "https://ads.example"
    assert group["name"] == "Spotlight"
    assert group["expires_at"] == 1700
    assert group["ads"] == 6
    assert group["warnings"] == []
    duplicate = parse_group("https://ads.example|spotlight|ads=6|ads=9|exp=1700|zz=1")
    assert duplicate["ads"] == 6
    assert duplicate["warnings"] == ["duplicate:ads", "unknown:zz"]
    assert parse_group("https://ads.example|spotlight|exp=1700")["ads"] == 1


def test_bid_parsing_folds_the_group_key() -> None:
    bid = parse_bid("group=HTTPS://Ads.Example:443/SpotLight;ad=ad-07;bid=120")
    assert bid == {"key": "https://ads.example/spotlight", "ad": "ad-07", "bid": 120}
    assert key_of("https://ads.example", "SpotLight") == "https://ads.example/spotlight"
    with pytest.raises(ValueError):
        parse_bid("group=https://ads.example/spotlight;ad=ad-7;bid=5000")
    with pytest.raises(ValueError):
        parse_bid("group=https://ads.example/spotlight;ad=ad-7")


def test_eligibility_covers_expiry_and_budget() -> None:
    bid = {"key": KEY_A, "ad": "ad-1", "bid": 10}
    state = _state({KEY_A: _group(1700, ads=2)})
    assert eligible(state, bid, 1700) == {"ok": True, "codes": []}
    assert eligible(state, bid, 1701) == {"ok": False, "codes": ["group-expired"]}
    blocked = _state({KEY_A: _group(1800, ads=2, spent=2)})
    assert eligible(blocked, bid, 1600) == {"ok": False, "codes": ["ad-budget-exhausted"]}
    assert eligible(_state(), bid, 1600) == {"ok": False, "codes": ["unknown-group"]}


def test_auction_awards_second_price_to_the_best_anonymous_bid() -> None:
    state = _state(
        {
            KEY_A: _group(1800),
            KEY_B: _group(1800),
            KEY_C: _group(1800),
            KEY_D: _group(1500),
        }
    )
    result = auction(state, [BID_A, BID_B, BID_C, BID_D], 1600)
    assert result["codes"] == []
    assert result["winner"] == KEY_A
    assert result["ad"] == "ad-1"
    assert result["price"] == 90
    assert result["state"]["groups"][KEY_A]["spent"] == 1
    rows = {(row["group"], row["ad"]): (row["outcome"], row["reason"]) for row in result["reports"]}
    assert rows[(KEY_B, "ad-1")] == ("loss", "outbid")
    assert rows[(KEY_C, "ad-2")] == ("loss", "k-anonymity")
    assert rows[(KEY_D, "ad-2")] == ("loss", "group-expired")
    assert len(result["reports"]) == 4


def test_summary_and_advance_follow_the_award() -> None:
    state = _state({KEY_A: _group(1800), KEY_B: _group(1800)})
    result = auction(state, ["group=https://a.example/alpha;ad=ad-1;bid=100", "group=https://b.example/beta;ad=ad-1;bid=60"], 1600)
    report = summary(result["state"])
    assert report["groups"] == 2
    assert report["spent"] == {KEY_A: 1, KEY_B: 0}
    assert report["wins"] == {KEY_A: 1}
    assert report["ads_left"] == 9
    assert state["groups"][KEY_A]["spent"] == 0
    assert advance(result["state"], 1800)["dropped"] == ()
    gone = advance(result["state"], 1801)
    assert gone["dropped"] == (KEY_A, KEY_B)
    assert gone["state"] == {"groups": {}, "wins": {KEY_A: 1}}
    assert advance(gone["state"], 1900)["dropped"] == ()