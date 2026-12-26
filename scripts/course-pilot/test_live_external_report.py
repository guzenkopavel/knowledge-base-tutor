import sqlite3

from latency_external_report import slot_report


def test_c4_rejects_inverted_sound_content_and_unbound_result():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE dispatch(route,state,reserve)")
    row = dict(arm="D",profile="F",kind="personal")
    source = dict(valid=True,outcome="ok",memory="ready",semanticState="ready",
                  acoustic="verified",fullCursor=True,semanticMatch=True,bindingVerified=True,
                  marks=dict(submit=0,reply=2,sound=4293.1,content=4290.2,end=5000))
    def report():
        return slot_report(row,source,db,0,0)
    assert report()["usefulWordVerified"]
    assert not report()["c4Eligible"]
    source["marks"]["sound"] = 4290.2
    assert report()["c4Eligible"]
    for key,value in (("bindingVerified",False),("dispatchViolation",True),
                      ("errorType","RuntimeError"),("memory","pending"),("outcome","lost")):
        old = source.get(key)
        source[key] = value
        assert not report()["c4Eligible"]
        source[key] = old
    db.close()
