"""Проверка временной семантики примеров API без сервера и сетевой доставки."""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, reset_tzpath

import tzdata
import yaml


def moment(text):
    return datetime.fromisoformat(text)


def check_zones():
    reset_tzpath(())  # Использовать версию IANA из установленного пакета tzdata.
    berlin = ZoneInfo("Europe/Berlin")
    novosibirsk = ZoneInfo("Asia/Novosibirsk")
    utc = timezone.utc
    midnight = datetime(2026, 12, 5, tzinfo=novosibirsk)
    assert midnight.astimezone(utc) == moment("2026-12-04T17:00:00+00:00")
    at_ten = datetime(2026, 12, 5, 10, tzinfo=berlin)
    assert at_ten.astimezone(novosibirsk).isoformat() == "2026-12-05T16:00:00+07:00"
    assert at_ten.astimezone(utc).hour == 9
    for month, day, hours, possible_utc_hours in [(3, 29, 23, set()), (10, 25, 25, {0, 1})]:
        start = datetime(2026, month, day, tzinfo=berlin)
        length = (start + timedelta(days=1)).astimezone(utc) - start.astimezone(utc)
        assert length == timedelta(hours=hours)
        wall = datetime(2026, month, day, 2, 30)
        candidates = {wall.replace(tzinfo=berlin, fold=f).astimezone(utc) for f in (0, 1)}
        valid = {t for t in candidates if t.astimezone(berlin).replace(tzinfo=None) == wall}
        assert {t.hour for t in valid} == possible_utc_hours and all(t.minute == 30 for t in valid)
    start_day = date(2026, 12, 4)
    assert date(2027, 2, start_day.day) - start_day == timedelta(days=62)


def check_walkthrough(flow, examples):
    for suffix in [[], *flow["alternatives"].values()]:
        version = 9
        previous = None
        for step in flow["prefix"] + suffix:
            request = examples[step["input"]]
            response = examples[step["output"]]
            now = moment(step["server_now"])
            assert previous is None or previous <= now, step
            previous = now
            if step["op"] == "applyCommand" and "stamp" in response:
                assert request.get("if_version", version) == version, step
                version += 1
            if "stamp" in response:
                assert response["stamp"]["version"] == version, step
            if "clock" in response:
                clock = response["clock"]
                cutoff = moment(clock["known_at"])
                assert moment(clock["as_of"]) == now and cutoff <= now, step
                assert now.astimezone(ZoneInfo(clock["zone"])).date().isoformat() == clock["local_date"], step
                for hit in response.get("hits", []):
                    assert moment(hit["revised_at"]) <= cutoff, step
                    assert moment(hit["evidence"]["recorded_at"]) <= cutoff, step
                for block in response.get("blocks", []):
                    for source in block["evidence"]:
                        assert moment(source["recorded_at"]) <= cutoff, step
            if "rendered" in response:
                assert moment(response["expires_at"]) > now, step
                assert json.loads(response["rendered"]) == [b["text"] for b in response["blocks"]], step
                assert response["used_tokens"] <= request["budget"]["tokens"], step
            if response.get("state") == "polled":
                assert moment(response["as_of"]) == now, step
                assert all(moment(o["due_at"]) <= now < moment(o["deliver_before"]) for o in response["items"]), step


def check_cutoffs(e):
    before, boundary, after = [e[k + "Packet"] for k in ("BeforeMidnight", "AtMidnight", "AfterMidnight")]
    until = moment(e["ShortToday"]["fact"]["effective_until"])
    assert moment(before["clock"]["as_of"]) < until == moment(boundary["clock"]["as_of"]) < moment(after["clock"]["as_of"])
    assert moment(before["expires_at"]) == until
    assert before["blocks"][0]["use"] == "apply_silently"
    assert all(b["record_id"] != before["blocks"][0]["record_id"] for p in (boundary, after) for b in p["blocks"])
    assert e["ExpiredAnchor"]["anchor_packet_id"] == before["packet_id"]
    assert e["ExpiredPacket"]["code"] == "stale_context"
    unknown = e["OutcomeUnknownPacket"]["blocks"][0]
    assert (unknown["time"]["status"], unknown["use"]) == ("outcome_unknown", "may_ask")
    known = e["ThenKnownPacket"]
    corrected = e["ThenCorrectedPacket"]
    assert known["clock"]["view"]["valid_at"] == corrected["clock"]["view"]["valid_at"]
    assert known["blocks"][0]["time"]["status"] == "planned"
    late = corrected["blocks"][0]["evidence"][0]
    assert moment(late["at"]) < moment(known["clock"]["known_at"]) < moment(late["recorded_at"])
    assert late["ref"] == e["LateCancellationAck"]["source"]
    for k in ("NowCorrectedPacket", "ThenCorrectedPacket"):
        block = e[k]["blocks"][0]
        assert block["record_rev"] == 2 and block["time"]["status"] == "cancelled"
    legacy = e["AlreadyKnownPlan"]
    assert legacy["clock"]["view"]["mode"] == "known"
    assert legacy["hits"][0]["time"]["when"]["date"] > legacy["clock"]["known_at"][:10]
    assert legacy["hits"][0]["record_rev"] == 1
    assert e["OtherPrivatePast"]["hits"] == e["GoneEvenInPast"]["hits"] == []
    assert e["OtherPrivatePast"]["clock"]["previous_contact_at"] is None


def check_dispatch(e):
    item = e["DuePollResult"]["items"][0]
    claim = e["TakeResult"]
    ack = e["ConfirmDelivery"]
    assert not e["EarlyPollResult"]["items"] and not e["PollAfterResult"]["items"]
    assert item == claim["item"] and moment(claim["send_before"]) <= moment(item["deliver_before"])
    assert claim["state"] == "handed_off" and e["ConfirmDeliveryResult"]["state"] == "delivered"
    assert ack["occurrence_id"] == item["occurrence_id"] and ack["attempt_id"] == claim["attempt_id"]
    assert ack["channel_receipt"] and e["UncertainReceipt"]["state"] == "unknown"
    assert not e["NoSecondOffer"]["items"]
    assert e["CompetingClaim"]["attempt_id"] != claim["attempt_id"]
    assert e["ClaimGoneResult"]["code"] == "not_found" and e["RecheckStoppedResult"]["code"] == "forbidden"
    assert e["ClarifyTime"]["code"] == "time_ambiguous" and not e["NothingDue"]["items"]
    moved = e["MovedDuePage"]["items"][0]
    assert moved["record_rev"] == item["record_rev"] + 1 and moved["occurrence_id"] != item["occurrence_id"]
    assert moved["due_at"] == e["MoveReminder"]["fact"]["when"]["at"]


if __name__ == "__main__":
    api = yaml.safe_load(Path(__file__).with_name("openapi.yaml").read_text())
    flow = api["x-time-walkthrough"]
    examples = {name: entry["value"] for name, entry in api["components"]["examples"].items()}
    check_zones()
    check_walkthrough(flow, examples)
    check_cutoffs(examples)
    check_dispatch(examples)
    print(f"OK: {len(flow['alternatives'])} временных сценариев после общего префикса, IANA {tzdata.IANA_VERSION}.")
