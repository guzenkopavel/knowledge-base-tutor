import sqlite3

import pytest

import latency_dialogue_report as report


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "OLD", tmp_path)
    db = sqlite3.connect(tmp_path / "cost.sqlite")
    db.executescript("""
        CREATE TABLE billing_window(seq INTEGER PRIMARY KEY,run TEXT,through_id INTEGER,
            covered INTEGER,router_micro INTEGER,xai_bound INTEGER,key_tag TEXT,checked INTEGER);
        CREATE TABLE dispatch(run TEXT,route TEXT,state TEXT,actual INTEGER);
        INSERT INTO dispatch VALUES ('owner','memory','unknown',NULL),
            ('owner','memory','unknown',NULL),('owner','tutor','unknown',NULL);
        INSERT INTO billing_window VALUES (1,'owner',1,1,10,0,'source',1),
            (2,'owner',3,3,32,0,'source',2);
    """)
    db.commit()
    db.close()
    return tmp_path / "cost.sqlite"


def test_fixed_billing_window_ignores_later_activity(ledger):
    with sqlite3.connect(ledger) as db:
        db.execute("INSERT INTO dispatch VALUES ('other','tutor','dispatched',NULL)")
        db.execute("INSERT INTO billing_window VALUES (3,'other',4,4,99,0,'other',3)")
    spent, routes = report.billing_snapshot({"through": 1, "last": 1, "spent": 10}, 3,
                                           {"memory": 1, "tutor": 1})
    assert (spent, routes) == (32, {"memory": 1, "tutor": 1})


@pytest.mark.parametrize("sql", [
    "UPDATE dispatch SET state='dispatched' WHERE rowid=2",
    "UPDATE dispatch SET actual=1 WHERE rowid=2",
    "UPDATE dispatch SET run='other' WHERE rowid=2",
    "UPDATE dispatch SET route='other' WHERE rowid=2",
    "UPDATE billing_window SET covered=2 WHERE seq=2",
    "UPDATE billing_window SET key_tag='other' WHERE seq=2",
    "UPDATE billing_window SET checked=0 WHERE seq=2",
])
def test_billing_rejects_uncovered_or_untrusted_history(ledger, sql):
    with sqlite3.connect(ledger) as db:
        db.execute(sql)
    with pytest.raises(ValueError):
        report.billing_snapshot({"through": 1, "last": 1, "spent": 10}, 3,
                                {"memory": 1, "tutor": 1})
