import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from callbox.users import MAIN, Member, UserStore  # noqa: E402

ME, PAL, A, B, C = "100", "200", "300", "400", "500"


def roster(*ids, me=ME):
    return [Member(id=i, join_seq=n, discord_name=f"user{i}", is_self=(i == me))
            for n, i in enumerate(ids)]


def duo_store():
    s = UserStore()
    s.add_group("duo", min_members=2, follow_source="My Cam", others_needed=1)
    s.update_person(ME, group="duo")
    s.update_person(PAL, group="duo", nickname="Sam")
    return s


class Ordering(unittest.TestCase):
    def test_join_order_with_defaults(self):
        s = UserStore()
        lu = s.lineup(roster(A, ME, B))
        self.assertEqual(lu.groups[MAIN], [ME, A, B])  # you default to 1, others 3

    def test_you_have_a_priority_like_everyone(self):
        s = UserStore()
        s.update_person(ME, priority=3)
        s.update_person(B, priority=1)
        lu = s.lineup(roster(ME, A, B))
        self.assertEqual(lu.groups[MAIN], [B, ME, A])

    def test_ties_go_to_earliest_join(self):
        s = UserStore()
        s.update_person(C, priority=2)
        s.update_person(A, priority=2)
        lu = s.lineup(roster(ME, C, A))
        self.assertEqual(lu.groups[MAIN], [ME, C, A])

    def test_priority_clamped(self):
        s = UserStore()
        self.assertEqual(s.update_person(A, priority=9)["priority"], 5)
        self.assertEqual(s.update_person(A, priority=0)["priority"], 1)

    def test_default_priority_setting(self):
        s = UserStore()
        s.set_setting("default_priority", 5)
        s.update_person(A, priority=4)
        lu = s.lineup(roster(ME, B, A))
        self.assertEqual(lu.groups[MAIN], [ME, A, B])


class Blocking(unittest.TestCase):
    def test_blocked_removed_and_not_counted(self):
        s = UserStore()
        s.update_person(A, blocked=True)
        lu = s.lineup(roster(ME, A))
        self.assertEqual(lu.groups[MAIN], [ME])
        self.assertFalse(lu.open[MAIN])

    def test_alone_is_closed_one_other_opens(self):
        s = UserStore()
        self.assertFalse(s.lineup(roster(ME)).open[MAIN])
        self.assertTrue(s.lineup(roster(ME, A)).open[MAIN])


class Groups(unittest.TestCase):
    def test_duo_rides_cam_and_main_holds_rest(self):
        s = duo_store()
        lu = s.lineup(roster(ME, PAL, A, B))
        self.assertEqual(lu.groups["duo"], [ME, PAL])
        self.assertEqual(lu.groups[MAIN], [A, B])
        self.assertTrue(lu.open["duo"])
        self.assertTrue(lu.open[MAIN])

    def test_duo_only_main_closes(self):
        s = duo_store()
        lu = s.lineup(roster(ME, PAL))
        self.assertTrue(lu.open["duo"])
        self.assertFalse(lu.open[MAIN])

    def test_pal_absent_you_go_back_to_main(self):
        s = duo_store()
        lu = s.lineup(roster(ME, A))
        self.assertEqual(lu.groups["duo"], [])
        self.assertFalse(lu.open["duo"])
        self.assertEqual(lu.groups[MAIN], [ME, A])
        self.assertIn(ME, lu.fell_back)

    def test_cam_hidden_duo_drops_into_main(self):
        s = duo_store()
        s.update_person(A, priority=1)
        lu = s.lineup(roster(ME, A, PAL), hidden_sources={"My Cam"})
        self.assertFalse(lu.open["duo"])
        self.assertEqual(lu.groups[MAIN], [ME, A, PAL])  # ME p1 joined first
        self.assertTrue(lu.open[MAIN])

    def test_blocked_duo_member_breaks_duo(self):
        s = duo_store()
        s.update_person(PAL, blocked=True)
        lu = s.lineup(roster(ME, PAL, A))
        self.assertEqual(lu.groups[MAIN], [ME, A])

    def test_delete_group_sends_people_to_main(self):
        s = duo_store()
        s.delete_group("duo")
        self.assertEqual(s.group_of(PAL), MAIN)
        self.assertNotIn("duo", s.groups())

    def test_rename_group_keeps_members_and_order(self):
        s = duo_store()
        s.add_group("zz")
        s.rename_group("duo", "pair")
        self.assertEqual(s.groups(), [MAIN, "pair", "zz"])
        self.assertEqual(s.group_of(PAL), "pair")

    def test_main_protected(self):
        s = UserStore()
        with self.assertRaises(ValueError):
            s.delete_group(MAIN)
        with self.assertRaises(ValueError):
            s.rename_group(MAIN, "x")
        with self.assertRaises(ValueError):
            s.add_group(MAIN)

    def test_unknown_group_falls_to_main(self):
        s = UserStore()
        self.assertEqual(s.update_person(A, group="nope")["group"], MAIN)


class MainThreshold(unittest.TestCase):
    def test_main_uses_strip_tab_setting(self):
        s = UserStore()
        self.assertFalse(s.lineup(roster(ME, A), main_others_needed=2).open[MAIN])
        self.assertTrue(s.lineup(roster(ME, A, B), main_others_needed=2).open[MAIN])

    def test_new_group_has_source_and_strip_fields(self):
        s = UserStore()
        s.add_group("duo", source_name="Call Strip (duo)")
        cfg = s.group_cfg("duo")
        self.assertEqual(cfg["source_name"], "Call Strip (duo)")
        self.assertEqual(cfg["strip"], {})


class Names(unittest.TestCase):
    def test_nickname_overrides_then_falls_back(self):
        s = UserStore()
        s.update_person(A, nickname="  Bestie ")
        self.assertEqual(s.display_name(A, "discordname"), "Bestie")
        s.update_person(A, nickname="")
        self.assertEqual(s.display_name(A, "discordname"), "discordname")

    def test_saved_name_used_when_offline(self):
        s = UserStore()
        s.update_person(A, priority=2)
        s.remember_name(A, "lastseen")
        self.assertEqual(s.display_name(A), "lastseen")


class Persistence(unittest.TestCase):
    def test_on_change_fires_and_data_is_plain_dict(self):
        hits = []
        data = {}
        s = UserStore(data, on_change=lambda: hits.append(1))
        s.update_person(A, priority=2)
        s.add_group("duo")
        self.assertEqual(len(hits), 2)
        self.assertEqual(data["people"][A]["priority"], 2)
        reloaded = UserStore(data)
        self.assertEqual(reloaded.priority_of(A), 2)

    def test_migrate_v030_looks(self):
        s = UserStore()
        n = s.migrate_looks_people({A: {"scale": 1.2, "zoom": 2, "fx": .5,
                                        "fy": .3, "name": "Alice"}})
        self.assertEqual(n, 1)
        self.assertEqual(s.looks_of(A), {"scale": 1.2, "zoom": 2, "fx": .5, "fy": .3})
        self.assertEqual(s.display_name(A), "Alice")


if __name__ == "__main__":
    unittest.main()
