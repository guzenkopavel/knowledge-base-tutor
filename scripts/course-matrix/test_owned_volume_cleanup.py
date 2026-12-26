import copy
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

from coordinator import GlobalStop
from owned_volume_cleanup import cleanup_pg, cleanup_other, DATA, INIT
import matrix_lifecycle as continuation

OWNER = str(uuid4())
NAME = "persea-latency5-matrix2-pg"
CID = "a" * 64
VID = "b" * 64
PROVISION = Path("/repo/deploy/postgres/provision.sh")


def fixture():
    container = dict(id=CID, name="/"+NAME, created="2026-01-01T00:00:01.123456789Z",
        labels={"persea.diag":OWNER}, declared={DATA:{}}, image="pgvector/pgvector:pg17",
        binds=[str(PROVISION)+":"+INIT+":ro"], hostMounts=None, volumesFrom=None,
        mounts=[dict(Type="volume",Name=VID,Destination=DATA,RW=True,Driver="local"),
                dict(Type="bind",Source=str(PROVISION),Destination=INIT,RW=False)])
    volume=dict(name=VID,created="2026-01-01T00:00:01Z",driver="local",scope="local",
                labels={"com.docker.volume.anonymous":""})
    return container,volume


class Docker:
    def __init__(self):
        self.container,self.volume=fixture()
        self.calls=[]
        self.removed=False
        self.preserved=False
        self.fail=None

    def __call__(self, args, **kw):
        self.calls.append(args)
        assert kw["timeout"]==15 and kw["capture_output"] and kw["text"]
        if self.fail=="timeout":
            raise subprocess.TimeoutExpired(args,15)
        if self.fail=="daemon":
            return subprocess.CompletedProcess(args,1,"","Cannot connect to the Docker daemon")
        if args[:3]==["docker","container","inspect"]:
            assert args[-1]==NAME
            return subprocess.CompletedProcess(args,0,json.dumps(self.container),"")
        if args[:3]==["docker","volume","inspect"]:
            assert args[-1]==VID
            if self.removed and not self.preserved and self.fail!="still_present":
                return subprocess.CompletedProcess(args,1,"","Error response from daemon: get "+VID+": no such volume")
            return subprocess.CompletedProcess(args,0,json.dumps(self.volume),"")
        if args==["docker","container","rm","--force",CID]:
            self.removed=True; self.preserved=True
            return subprocess.CompletedProcess(args,0,CID,"")
        if args==["docker","container","rm","--force","--volumes",CID]:
            self.removed=True
            return subprocess.CompletedProcess(args,0,CID,"")
        raise AssertionError(args)


class Tests(unittest.TestCase):
    def test_owned_implicit_volume(self):
        docker=Docker()
        cleanup_pg(NAME,OWNER,True,PROVISION,docker)
        self.assertTrue(docker.removed)
        self.assertEqual(len(docker.calls),4)
        self.assertFalse(any(a[1:3] in (["volume","rm"],["volume","ls"],["system","prune"])
                             for a in docker.calls))

    def test_unproven_drain_retains_volume_and_signals(self):
        docker=Docker()
        self.assertTrue(cleanup_pg(NAME,OWNER,True,PROVISION,docker,preserve=True))
        self.assertTrue(docker.preserved)
        self.assertFalse(any("--volumes" in a for a in docker.calls))
        life=object.__new__(continuation.Lifecycle)
        life.owner=OWNER; life._volume_armed=True; life.quiet=False
        with patch.object(continuation,"docker_names",side_effect=[{continuation.PREFIX+"-pg"},set()]), \
             patch("owned_volume_cleanup.cleanup_pg",return_value=True) as pg:
            with self.assertRaisesRegex(GlobalStop,"volume retained"):
                life._cleanup_owned()
            self.assertTrue(pg.call_args.kwargs["preserve"])

    def test_no_arm_no_inspection(self):
        docker=Docker()
        for owner,armed in ((OWNER,False),("invalid",True),(str(uuid4()).upper(),True)):
            with self.assertRaises(GlobalStop):
                cleanup_pg(NAME,owner,armed,PROVISION,docker)
        self.assertFalse(docker.calls)

    def test_reject_unproven_container(self):
        for field,value in (("id","bad"),("name","/other"),("labels",{"persea.diag":str(uuid4())}),
            ("declared",{DATA:{}, "/other":{}}),("image","other"),
            ("binds",[str(PROVISION)+":"+INIT+":rw"]),("hostMounts",[{"Source":VID}]),
            ("volumesFrom",["other"])):
            with self.subTest(field=field):
                docker=Docker(); docker.container[field]=value
                with self.assertRaises(GlobalStop): cleanup_pg(NAME,OWNER,True,PROVISION,docker)
                self.assertFalse(docker.removed)

    def test_reject_unexpected_mounts(self):
        for change in (
            lambda m:m.append(copy.deepcopy(m[0])),
            lambda m:m[0].update(Name="named-volume"),
            lambda m:m[0].update(Destination="/wrong"),
            lambda m:m[0].update(RW=False),
            lambda m:m[0].update(Driver="remote"),
            lambda m:m[1].update(Source="/other"),
            lambda m:m[1].update(RW=True),
        ):
            docker=Docker(); change(docker.container["mounts"])
            with self.assertRaises(GlobalStop): cleanup_pg(NAME,OWNER,True,PROVISION,docker)
            self.assertFalse(docker.removed)

    def test_reject_unproven_volume(self):
        for field,value in (("name","other"),("labels",{}),("labels",None),("driver","nfs"),
            ("scope","global"),("created","2020-01-01T00:00:00Z"),("created",None)):
            with self.subTest(field=field):
                docker=Docker(); docker.volume[field]=value
                with self.assertRaises(GlobalStop): cleanup_pg(NAME,OWNER,True,PROVISION,docker)
                self.assertFalse(docker.removed)

    def test_transport_failure_and_unproven_removal(self):
        for failure in ("timeout","daemon","still_present"):
            docker=Docker(); docker.fail=failure
            with self.assertRaises(GlobalStop): cleanup_pg(NAME,OWNER,True,PROVISION,docker)
            self.assertEqual(docker.removed,failure=="still_present")

    def test_other_resources_never_remove_volumes(self):
        calls=[]
        def run(args,**kw):
            calls.append(args)
            if args[2]=="inspect":
                return subprocess.CompletedProcess(args,0,json.dumps(dict(id=CID,labels={"persea.diag":OWNER})),"")
            return subprocess.CompletedProcess(args,0,"","")
        for kind in ("container","network"): cleanup_other(kind,"owned",OWNER,run)
        self.assertEqual(calls[1],["docker","container","rm","--force",CID])
        self.assertEqual(calls[3],["docker","network","rm",CID])
        self.assertFalse(any("--volumes" in a for a in calls))

    def test_no_cleanup_of_inherited_pg_and_missing_owned_pg(self):
        life=object.__new__(continuation.Lifecycle)
        life.owner=OWNER; life._volume_armed=False; life.quiet=True
        with patch.object(continuation,"docker_names",side_effect=[{NAME},set()]), \
             patch("owned_volume_cleanup.cleanup_pg",side_effect=GlobalStop("not armed")):
            with self.assertRaises(GlobalStop): life._cleanup_owned()
        life._volume_armed=True
        with patch.object(continuation,"docker_names",side_effect=[set(),set()]), \
             patch("owned_volume_cleanup.cleanup_pg") as pg:
            with self.assertRaises(GlobalStop): life._cleanup_owned()
            pg.assert_not_called()


if __name__=="__main__":
    unittest.main()
