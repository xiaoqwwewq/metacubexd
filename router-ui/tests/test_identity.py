import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import identity
from agent.db import DB


class IdentityTest(unittest.TestCase):
    def test_uid_uses_full_node_fingerprint(self):
        node = {
            "name": "n1",
            "type": "ss",
            "server": "1.1.1.1",
            "port": 443,
            "cipher": "aes-128-gcm",
        }
        clean = {k: v for k, v in node.items() if k != "name"}
        raw = json.dumps(
            ["cf", clean], sort_keys=True, ensure_ascii=False, default=str
        )
        fp = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]
        self.assertEqual(identity.node_fingerprint("cf", node), fp)
        self.assertEqual(
            identity.node_uid("cf", node),
            hashlib.sha1(("%s|%s" % ("cf", fp)).encode("utf-8")).hexdigest()[:24],
        )

    def test_name_is_not_part_of_fingerprint(self):
        a = {"name": "a", "type": "ss", "server": "1.1.1.1", "port": 443}
        b = {"name": "b", "type": "ss", "server": "1.1.1.1", "port": 443}
        self.assertEqual(
            identity.node_fingerprint("cf", a), identity.node_fingerprint("cf", b)
        )

    def test_endpoint_fp_matches_legacy_sha1(self):
        node = {"type": "vmess", "server": "2.2.2.2", "port": 8443}
        expected = hashlib.sha1("cf|vmess|2.2.2.2|8443".encode("utf-8")).hexdigest()[:16]
        self.assertEqual(identity.endpoint_fp("cf", node), expected)

    def test_provider_changes_identity(self):
        node = {"type": "ss", "server": "1.1.1.1", "port": 443}
        self.assertNotEqual(
            identity.node_uid("cf", node), identity.node_uid("other", node)
        )


class DbUidColumnTest(unittest.TestCase):
    def test_insert_samples_fills_uid_from_resolver(self):
        tmp = tempfile.mkdtemp()
        db = DB(os.path.join(tmp, "agent.db"))
        db.uid_resolver = lambda node: "u-n1" if node == "n1" else ""
        row = ("n1", "fp1", "cf", "url", 100, 120, 1, "kernel")
        self.assertEqual(db.insert_samples([row]), 1)
        self.assertEqual(db.latest_samples("n1", "url", 1)[-1]["uid"], "u-n1")
        row9 = ("n2", "fp2", "cf", "url", 101, 130, 1, "kernel", "u-n2")
        db.insert_samples([row9])
        self.assertEqual(db.latest_samples("n2", "url", 1)[-1]["uid"], "u-n2")
        self.assertEqual(db.latest_samples("n9", "url", 1), [])
        db.close()


class DbMigrationTest(unittest.TestCase):
    """Opening an old database (samples without uid) must migrate cleanly."""

    def test_old_samples_table_gains_uid_and_index(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "agent.db")
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE samples ("
            "node TEXT NOT NULL, fp TEXT DEFAULT '', provider TEXT DEFAULT '',"
            " url TEXT NOT NULL, ts INTEGER NOT NULL, delay INTEGER,"
            " ok INTEGER NOT NULL, source TEXT NOT NULL,"
            " PRIMARY KEY (node, url, ts, source))"
        )
        conn.execute(
            "INSERT INTO samples(node, fp, provider, url, ts, delay, ok, source)"
            " VALUES('n1','','','u',1,100,1,'kernel')"
        )
        conn.commit()
        conn.close()

        db = DB(path)
        cols = [r[1] for r in db.conn.execute("PRAGMA table_info(samples)")]
        self.assertIn("uid", cols)
        idx = [r[1] for r in db.conn.execute("PRAGMA index_list(samples)")]
        self.assertIn("idx_samples_uid_ts", idx)
        self.assertEqual(db.latest_samples("n1", "u", 1)[-1]["uid"], "")
        db.close()
if __name__ == "__main__":
    unittest.main()
