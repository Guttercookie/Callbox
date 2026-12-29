import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from callbox.roster import Roster  # noqa: E402
from callbox.users import Member, UserStore  # noqa: E402
from callbox.venues import VenueStore  # noqa: E402


class Venues(unittest.TestCase):
    def store(self):
        v = VenueStore()
        v.add("Classroom")
        v.update("Classroom", scenes=["Class"],
                 seats=[{"x": 0.2, "y": 0.6, "s": 1}, {"x": 0.5, "y": 0.6, "s": 1}])
        v.add("Theater")
        v.update("Theater", scenes=["Movie"], seats=[{"x": 0.5, "y": 0.9, "s": 2}])
        return v

    def test_scene_lookup(self):
        v = self.store()
        self.assertEqual(v.for_scene("Class"), "Classroom")
        self.assertEqual(v.for_scene("Movie"), "Theater")
        self.assertIsNone(v.for_scene("Live PIP"))
        self.assertIsNone(v.for_scene(None))

    def test_scene_belongs_to_one_venue(self):
        v = self.store()
        v.update("Theater", scenes=["Movie", "Class"])
        self.assertEqual(v.for_scene("Class"), "Theater")
        self.assertEqual(v.get("Classroom")["scenes"], [])

    def test_fill_order_and_overflow(self):
        v = self.store()
        out = v.seat("Classroom", ["a", "b", "c", "d"])
        self.assertEqual([o["seat"] for o in out], [1, 2, 0, 0])
        self.assertEqual((out[0]["x"], out[1]["x"]), (0.2, 0.5))
        self.assertEqual([o["x"] for o in out[2:]], [round(1 / 3, 4), round(2 / 3, 4)])
        self.assertTrue(all(o["y"] == 0.97 for o in out[2:]))

    def test_spill_lane_off(self):
        v = self.store()
        v.update("Classroom", spill=False)
        out = v.seat("Classroom", ["a", "b", "c", "d"])
        self.assertEqual([o["id"] for o in out], ["a", "b"])

    def test_seats_are_cleaned(self):
        v = VenueStore()
        v.add("X")
        v.update("X", seats=[{"x": "bad", "y": 5, "s": 99}])
        seat = v.get("X")["seats"][0]
        self.assertEqual((seat["x"], seat["y"], seat["s"]), (0.5, 1.3, 4.0))
        self.assertTrue(seat["id"])

    def test_row_layers(self):
        v = VenueStore()
        v.add("T")
        v.update("T", layers=[{"path": "front.png", "depth": "0.7"}, {"path": "x.png", "depth": "bad"}])
        self.assertEqual(v.get("T")["layers"], [{"path": "front.png", "depth": 0.7},
                                                {"path": "x.png", "depth": 0.8}])
        v2 = VenueStore({"settings": {}, "list": {"Old": {"scenes": ["S"]}}})   # saved before layers existed
        self.assertEqual(v2.get("Old")["layers"], [])

    def test_rename_and_delete(self):
        v = self.store()
        v.rename("Theater", "Cinema")
        self.assertEqual(v.for_scene("Movie"), "Cinema")
        with self.assertRaises(ValueError):
            v.rename("Cinema", "Classroom")
        v.delete("Cinema")
        self.assertIsNone(v.for_scene("Movie"))

    def test_settings_fall_back(self):
        v = VenueStore({"settings": {"hop_mode": "once"}, "list": {}})
        self.assertEqual(v.settings()["hop_mode"], "once")
        self.assertEqual(v.settings()["turn_deg"], 32)


class Rows(unittest.TestCase):
    def test_row_seats_and_numbering(self):
        v = VenueStore()
        v.add("T")
        v.update("T", rows=[{"id": "back", "y": 0.6, "x0": 0.1, "x1": 0.9, "n": 3},
                            {"id": "front", "y": 0.8, "x0": 0.2, "x1": 0.8, "n": 2}],
                 seats=[{"id": "solo", "x": 0.5, "y": 0.4}])
        nums = [(x["id"], x["num"]) for x in v.get("T")["seats_all"]]
        self.assertEqual(nums, [("front.0", 1), ("front.1", 2), ("back.0", 3), ("back.1", 4),
                                ("back.2", 5), ("solo", 6)])
        v.update("T", fill="back")
        self.assertEqual(v.get("T")["seats_all"][0]["id"], "solo")
        self.assertEqual(v.get("T")["seats_all"][1]["x"], 0.1)

    def test_ids_survive_row_resize_and_picks_follow(self):
        v = VenueStore()
        v.add("T")
        v.update("T", seating="picked", rows=[{"id": "r", "y": 0.8, "x0": 0.1, "x1": 0.9, "n": 4}])
        v.assign("T", "amy", "r.3")
        v.assign("T", "bob", "r.1")
        v.update("T", rows=[{"id": "r", "y": 0.7, "x0": 0.1, "x1": 0.9, "n": 3}])   # r.3 is gone
        self.assertEqual(v.get("T")["assign"], {"bob": "r.1"})

    def test_picked_seating_and_spill(self):
        v = VenueStore()
        v.add("T")
        v.update("T", seating="picked", spill=False, rows=[{"id": "r", "y": 0.8, "x0": 0.1, "x1": 0.9, "n": 3}])
        v.assign("T", "amy", "r.2")
        out = v.seat("T", ["bob", "amy", "cat"])
        self.assertEqual([(o["id"], o["seat_id"]) for o in out], [("amy", "r.2")])
        v.update("T", spill=True)
        out = v.seat("T", ["bob", "amy", "cat"])
        self.assertEqual([o["id"] for o in out if o["seat"] == 0], ["bob", "cat"])

    def test_assign_moves_people(self):
        v = VenueStore()
        v.add("T")
        v.update("T", rows=[{"id": "r", "y": 0.8, "x0": 0.1, "x1": 0.9, "n": 3}])
        v.assign("T", "amy", "r.0")
        v.assign("T", "bob", "r.0")          # bob takes it, amy loses it
        v.assign("T", "bob", "r.1")          # bob moves; r.0 is free again
        self.assertEqual(v.get("T")["assign"], {"bob": "r.1"})

    def test_who_can_take_a_seat(self):
        v = VenueStore()
        v.add("T")
        v.update("T", rows=[{"id": "r", "y": 0.8, "x0": 0.1, "x1": 0.9, "n": 3}])
        v.assign("T", "amy", "r.0")
        friends = {"amy", "fred"}
        here = {"amy", "fred", "zed"}
        args = dict(present=here, friends=friends, left_at={}, now=1000.0)
        self.assertEqual(v.can_take("T", "r.0", "fred", "friend", **args), (False, "taken"))
        self.assertEqual(v.can_take("T", "r.0", "zed", "sm", **args)[0], True)
        # amy leaves: friends can take her seat; others wait out the 5 minute hold
        args = dict(present={"fred", "zed"}, friends=friends, left_at={"amy": 900.0}, now=1000.0)
        self.assertEqual(v.can_take("T", "r.0", "fred", "friend", **args), (True, ""))
        self.assertEqual(v.can_take("T", "r.0", "zed", "everyone", **args), (False, "held"))
        args["now"] = 900.0 + 301
        self.assertEqual(v.can_take("T", "r.0", "zed", "everyone", **args), (True, ""))
        self.assertEqual(v.can_take("T", "nope", "zed", "admin", **args), (False, "no such seat"))

    def test_layer_line_becomes_behind_switch(self):
        data = {"settings": {}, "list": {"T": {
            "layers": [{"path": "front.png", "depth": 0.7}],
            "rows": [{"id": "back", "y": 0.64, "x0": 0.1, "x1": 0.9, "n": 3},
                     {"id": "front", "y": 0.75, "x0": 0.1, "x1": 0.9, "n": 3}]}}}
        v = VenueStore(data)
        rows = {r["id"]: r["behind"] for r in v.get("T")["rows"]}
        self.assertEqual(rows, {"back": 0, "front": None})
        out = {o["seat_id"]: o["behind"] for o in v.seat("T", ["a", "b", "c", "d"])}
        self.assertEqual(out["back.0"], 0)
        self.assertIsNone(out["front.0"])
        # deleting the layer clears switches that point past the end
        v.update("T", layers=[])
        self.assertTrue(all(r["behind"] is None for r in v.get("T")["rows"]))

    def test_old_configs_get_ids(self):
        data = {"settings": {}, "list": {"Old": {"seats": [{"x": 0.2, "y": 0.7, "s": 1}]}}}
        v = VenueStore(data)
        self.assertTrue(data["list"]["Old"]["seats"][0]["id"])
        self.assertEqual(v.get("Old")["seats_all"][0]["id"], data["list"]["Old"]["seats"][0]["id"])


class Pictures(unittest.TestCase):
    def test_bake_keeps_size_and_adds_edge(self):
        from PIL import Image
        from callbox import pictures as P
        art = Image.new("RGBA", (300, 600), (0, 0, 0, 0))
        art.paste((200, 50, 50, 255), (100, 100, 200, 500))
        out = P.bake(art, 10, "#ffffff", False)
        self.assertEqual(out.size, (P.OUT, P.OUT))
        # the edge is white and sits just outside the art
        box = out.getchannel("A").point(lambda v: 255 if v > 128 else 0).getbbox()
        self.assertTrue(box[0] > 0 and box[2] < P.OUT)
        mid_y = P.OUT // 2
        row = [out.getpixel((x, mid_y)) for x in range(P.OUT)]
        first = next(i for i, p in enumerate(row) if p[3] > 200)
        self.assertGreater(min(row[first + 1][:3]), 230)

    def test_circle_is_round(self):
        from PIL import Image
        from callbox import pictures as P
        c = P.circle(Image.new("RGB", (800, 400), (10, 200, 10)))
        self.assertEqual(c.size, (P.OUT, P.OUT))
        self.assertEqual(c.getpixel((2, 2))[3], 0)
        self.assertEqual(c.getpixel((P.OUT // 2, P.OUT // 2))[3], 255)

    def test_only_cache_names_are_served(self):
        from callbox.pictures import PictureStore
        ps = PictureStore.__new__(PictureStore)
        self.assertIsNone(ps.path_for("../config.json"))
        self.assertIsNone(ps.path_for("x/../../a.png"))
        self.assertIsNone(ps.path_for("nope.png"))


class Roles(unittest.TestCase):
    def test_roles(self):
        u = UserStore()
        u.update_person("a", role="friend")
        u.update_person("b", role="sm")
        u.update_person("c", role="king")
        self.assertTrue(u.is_friend("a") and u.is_friend("b") and not u.is_friend("c"))
        self.assertTrue(u.is_sm("b") and not u.is_sm("a"))
        self.assertEqual(u.friend_ids(), {"a", "b"})


class VenueOrder(unittest.TestCase):
    def test_priority_then_join_ignoring_groups_and_blocked(self):
        u = UserStore()
        u.add_group("duo")
        u.update_person("y", group="duo", priority=2)
        u.update_person("x", blocked=True)
        ms = [Member("a", 0), Member("me", 1, is_self=True), Member("x", 2), Member("y", 3)]
        self.assertEqual(u.venue_order(ms), ["me", "y", "a"])

    def test_mic_ignore(self):
        u = UserStore()
        self.assertFalse(u.mic_ignored("a"))
        u.update_person("a", mic_ignore=1)
        self.assertTrue(u.mic_ignored("a"))


class MuteDeafen(unittest.TestCase):
    def test_voice_state_flags_and_updates(self):
        vs = {"user": {"id": "5", "username": "a"}, "voice_state": {"self_mute": True}}
        m = Roster.member_from_voice_state(vs)
        self.assertTrue(m["muted"]) ; self.assertFalse(m["deafened"])
        r = Roster()
        seen = []
        r.subscribe(lambda s: seen.append(s))
        r.set_channel("c", "VC", [m])
        r.update(Roster.member_from_voice_state({"user": {"id": "5", "username": "a"},
                                                 "voice_state": {"deaf": True}}))
        me = r.snapshot()["members"][0]
        self.assertTrue(me["deafened"]) ; self.assertFalse(me["muted"])
        n = len(seen)
        r.update(Roster.member_from_voice_state({"user": {"id": "5", "username": "a"},
                                                 "voice_state": {"deaf": True}}))
        self.assertEqual(len(seen), n)      # nothing changed, no update sent

    def test_status_pictures(self):
        from callbox import pictures as P
        idle = P.bake(P.demo_picture("demo-1", "Test 1"), 10, "#ffffff", False)
        mute = P.status_variant(idle, "mute")
        self.assertEqual(mute.size, idle.size)
        c = (P.OUT // 2, P.OUT // 3)
        self.assertLess(sum(mute.getpixel(c)[:3]), sum(idle.getpixel(c)[:3]))   # dimmed


class Speaking(unittest.TestCase):
    def test_only_people_in_the_call_and_cleared_on_leave(self):
        r = Roster()
        seen = []
        r.subscribe_speaking(lambda ids: seen.append(set(ids)))
        r.set_channel("c", "VC", [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}])
        r.set_speaking("zz", True)          # not in the call
        r.set_speaking("a", True)
        r.set_speaking("a", True)           # no change, no event
        self.assertEqual(seen, [{"a"}])
        r.remove("a")
        self.assertEqual(seen[-1], set())
        r.set_speaking("b", True)
        r.clear_channel()
        self.assertEqual(seen[-1], set())


if __name__ == "__main__":
    unittest.main()
