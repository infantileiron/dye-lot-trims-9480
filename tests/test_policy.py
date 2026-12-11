from app.domain.contracts import COMMANDS, DEMOS, POLICY, RECORDS
from app.access import Actor
from app.errors import BusinessError, Conflict, Forbidden
from tests.support import CatalogCase, EDITOR, PREVIEWER, VIEWER, nonempty_example


class PolicyTests(CatalogCase):
    def test_preview_can_be_compared_with_measured_live_state(self):
        generation = self.seed()
        query, _ = nonempty_example()
        reference = self.catalog.search(PREVIEWER, query)["items"]
        top = reference[0]["id"] if reference else None
        preview = self.catalog.preview(PREVIEWER, {"examples": [[query, top], [query, "intentionally-wrong"]]})
        self.assertEqual(preview["total"], 2)
        self.assertEqual(preview["matched"], 1)
        actual = self.catalog.search(VIEWER, query)
        self.assertEqual(preview["checksum"], actual["snapshot"])
        self.assertEqual(actual["generation"], generation)

    def test_editor_can_stage_but_cannot_publish(self):
        generation = self.seed()
        staged = self.edit("stage", {"policy": dict(POLICY, test_revision=True)}, "stage", EDITOR)
        self.assertGreater(staged["revision"], 1)
        with self.assertRaises(Forbidden):
            self.edit("publish", {"revision": staged["revision"], "expected_generation": generation}, "permission", EDITOR)
        self.assertEqual(self.catalog.status()["generation"], generation)

    def test_invalid_preview_examples_rejected(self):
        self.seed()
        for examples in ([], [[{"text": "arbitrary"}, object()]], [[DEMOS[0][0]]]):
            with self.subTest(examples=examples), self.assertRaises(BusinessError):
                self.catalog.preview(EDITOR, {"examples": examples})

    def test_draft_change_after_preview_blocks_cas_publish(self):
        generation = self.seed()
        preview = self.catalog.preview(EDITOR, {})
        record = RECORDS[0]
        self.edit("ingest", {"events": [{"id": record["id"], "sequence": 2, "record": record}]}, "new-input")
        with self.assertRaisesRegex(Conflict, "Draft changed"):
            self.edit("publish", {"revision": preview["revision"], "expected_generation": generation,
                                  "expected_high_water": preview["high_water"]}, "stale-preview")
        self.assertEqual(self.catalog.status()["generation"], generation)

    def test_policy_content_deduplicates_replays(self):
        generation = self.seed()
        policy = dict(POLICY, test_revision="candidate")
        first = self.edit("stage", {"policy": policy}, "first")
        reversed_keys = dict(reversed(list(policy.items())))
        self.assertEqual(first, self.edit("stage", {"policy": reversed_keys}, "second"))
        self.assertEqual(self.catalog.status()["generation"], generation)

    def test_preview_checksum_binds_example_set_and_publishes_matching_case(self):
        generation = self.seed()
        actor = Actor(PREVIEWER.name, "publisher")
        query, _ = nonempty_example()
        ranked = self.catalog.search(actor, query)["items"]
        top = ranked[0]["id"] if ranked else None
        staged = self.edit("stage", {"policy": {**POLICY, "test_preview_checksum": True}}, "stage")
        examples = [[query, top]]
        preview = self.catalog.preview(actor, {"revision": staged["revision"], "examples": examples})
        payload = {"revision": staged["revision"], "expected_generation": generation,
                   "expected_high_water": preview["high_water"], "expected_checksum": preview["checksum"],
                   "expected_preview_checksum": preview["preview_checksum"], "require_match": True}
        with self.assertRaisesRegex(Conflict, "Draft changed"):
            self.edit("publish", {**payload, "examples": [[query, "intentionally-wrong"]]}, "changed-example", actor)
        with self.assertRaisesRegex(Conflict, "Draft changed"):
            self.edit("publish", {**payload, "expected_checksum": "0" * 64, "examples": examples},
                      "wrong-document-digest", actor)
        result = self.edit("publish", {**payload, "examples": examples}, "matching-example", actor)
        self.assertGreater(result["generation"], generation)

    def test_strict_example_checked_before_release(self):
        generation = self.seed()
        query, _ = nonempty_example()
        body = {"revision": 1, "expected_generation": generation, "require_match": True,
                "examples": [[query, "intentionally-wrong"]]}
        with self.assertRaisesRegex(Conflict, "failed requested release checks"):
            self.edit("publish", body, "failed-fixture")
        self.assertEqual(self.catalog.status()["generation"], generation)

    def test_workflow_cannot_accidentally_promote_a_pending_draft(self):
        generation = self.seed()
        record = RECORDS[0]
        self.edit("ingest", {"events": [{"id": record["id"], "sequence": 2, "record": record}]}, "draft")
        payload = {"command": next(iter(COMMANDS)), "expected_generation": generation, "payload": {}}
        with self.assertRaisesRegex(Conflict, "draft differs"):
            self.edit("operate", payload, "draft-conflict")
        self.assertEqual(self.catalog.status()["generation"], generation)


MAIN_EXAMPLE = next(query for query, expected in DEMOS if expected == "RL-411")
NEARBY_EXAMPLE = next(query for query, expected in DEMOS if expected == "RL-421")
RIGHT_HAND_EXAMPLE = next(query for query, expected in DEMOS if expected == "RL-425")


class SampleReleasePreviewTests(CatalogCase):
    """放行预演按衣签数实物，同一衣签的多次扫描与多张有效签样单仍是一件事物。"""

    def four_garments(self, fourth_sheet="RL-411"):
        return [
            {"tag": "G-1", "query": MAIN_EXAMPLE, "expected": "RL-411"},
            {"tag": "G-2", "query": NEARBY_EXAMPLE, "expected": "RL-421"},
            {"tag": "G-3", "query": RIGHT_HAND_EXAMPLE, "expected": "RL-425"},
            {"tag": "G-4", "query": MAIN_EXAMPLE, "expected": fourth_sheet},
        ]

    def test_is_reports_three_of_four_when_one_garment_is_mispaired(self):
        self.seed()
        preview = self.catalog.preview(PREVIEWER, {"examples": self.four_garments("RL-421")})
        self.assertEqual((preview["total"], preview["matched"]), (4, 3))
        failed = [case for case in preview["cases"] if not case["pass"]]
        self.assertEqual([case["tag"] for case in failed], ["G-4"])

    def test_rescans_of_one_garment_tag_do_not_add_pieces(self):
        self.seed()
        examples = self.four_garments() + [
            {"tag": "G-1", "query": MAIN_EXAMPLE, "expected": "RL-411"} for _ in range(12)]
        preview = self.catalog.preview(PREVIEWER, {"examples": examples})
        self.assertEqual((preview["total"], preview["matched"]), (4, 4))

    def test_same_color_and_style_garments_with_distinct_tags_are_separate_pieces(self):
        self.seed()
        examples = [{"tag": "G-A", "query": MAIN_EXAMPLE, "expected": "RL-411"},
                    {"tag": "G-B", "query": MAIN_EXAMPLE, "expected": "RL-411"}]
        preview = self.catalog.preview(PREVIEWER, {"examples": examples})
        self.assertEqual((preview["total"], preview["matched"]), (2, 2))
        self.assertEqual({case["tag"] for case in preview["cases"]}, {"G-A", "G-B"})

    def test_eighty_sheets_with_two_signoffs_for_one_tag_stay_four_pieces(self):
        self.seed()
        examples = self.four_garments()[:3] + [
            {"tag": "G-4", "query": MAIN_EXAMPLE,
             "signoffs": {"display": "RL-411", "after-sales": "RL-421"}}]
        examples += [{"tag": "G-1", "query": MAIN_EXAMPLE, "expected": "RL-411"} for _ in range(76)]
        self.assertEqual(len(examples), 80)
        preview = self.catalog.preview(PREVIEWER, {"examples": examples})
        self.assertEqual((preview["total"], preview["matched"]), (4, 4))
        fourth = next(case for case in preview["cases"] if case["tag"] == "G-4")
        self.assertEqual(fourth["source"], "display")

    def test_either_signoff_place_can_carry_the_garment(self):
        self.seed()
        examples = self.four_garments()[:3] + [
            {"tag": "G-4", "query": MAIN_EXAMPLE,
             "signoffs": [{"expected": "RL-411", "source": "display"},
                          {"expected": "RL-421", "source": "after-sales"}]}]
        preview = self.catalog.preview(PREVIEWER, {"examples": examples})
        self.assertEqual((preview["total"], preview["matched"]), (4, 4))
        fourth = next(case for case in preview["cases"] if case["tag"] == "G-4")
        # Adopting the after-sales sheet still releases one physical garment.
        self.assertEqual(fourth["source"], "display")
        shipped = self.catalog.preview(PREVIEWER, {"examples": examples[:3] + [
            {"tag": "G-4", "query": NEARBY_EXAMPLE,
             "signoffs": {"display": "RL-411", "after-sales": "RL-421"}}]})
        adopted = next(case for case in shipped["cases"] if case["tag"] == "G-4")
        self.assertEqual((adopted["pass"], adopted["source"]), (True, "after-sales"))

    def test_explicit_ruling_names_the_sheet_the_release_sheet_adopted(self):
        self.seed()
        drop_off = [{"tag": "G-4", "query": NEARBY_EXAMPLE,
                     "signoffs": {"display": "RL-411", "after-sales": "RL-421"}}]
        display = self.catalog.preview(PREVIEWER, {"examples": [
            {**drop_off[0], "adopted": "display"}]})["cases"][0]
        after_sales = self.catalog.preview(PREVIEWER, {"examples": [
            {**drop_off[0], "adopted": "after-sales"}]})["cases"][0]
        self.assertEqual((display["pass"], display["source"]), (True, "display"))
        self.assertEqual((after_sales["pass"], after_sales["source"]), (True, "after-sales"))

    def test_numeric_garment_tag_still_identifies_one_piece(self):
        self.seed()
        preview = self.catalog.preview(PREVIEWER, {"examples": [
            {"tag": 2024, "query": MAIN_EXAMPLE, "expected": "RL-411"},
            {"tag": 2024, "query": MAIN_EXAMPLE, "expected": "RL-411"}]})
        self.assertEqual((preview["total"], preview["matched"]), (1, 1))
        self.assertEqual(preview["cases"][0]["tag"], "2024")

    def test_neither_signoff_place_matching_fails_the_garment(self):
        self.seed()
        preview = self.catalog.preview(PREVIEWER, {"examples": [{
            "tag": "G-4", "query": MAIN_EXAMPLE,
            "signoffs": {"display": "RL-421", "after-sales": "RL-425"}}]})
        self.assertEqual((preview["total"], preview["matched"]), (1, 0))

    def test_withdrawn_draft_rejects_a_stale_preview_slip(self):
        generation = self.seed()
        staged = self.edit("stage", {"policy": {**POLICY, "release_batch": "new"}}, "stage")["revision"]
        examples = self.four_garments()
        preview = self.catalog.preview(PREVIEWER, {"revision": staged, "examples": examples})
        self.edit("ingest", {"events": [{"id": "RL-411", "sequence": 2, "withdrawn": True}]}, "withdraw")
        slip = {"revision": staged, "expected_generation": generation,
                "expected_high_water": preview["high_water"], "expected_checksum": preview["checksum"],
                "expected_preview_checksum": preview["preview_checksum"],
                "require_match": True, "examples": examples}
        with self.assertRaisesRegex(Conflict, "Draft changed"):
            self.edit("publish", slip, "stale-slip")
        self.assertEqual(self.catalog.status()["generation"], generation)
        self.assertEqual(self.catalog.search(VIEWER, MAIN_EXAMPLE)["items"][0]["id"], "RL-411")

    def test_retrying_the_same_release_slip_creates_no_new_generation(self):
        generation = self.seed()
        staged = self.edit("stage", {"policy": {**POLICY, "release_batch": "retry"}}, "stage")["revision"]
        examples = self.four_garments()[:3] + [
            {"tag": "G-4", "query": MAIN_EXAMPLE,
             "signoffs": {"display": "RL-411", "after-sales": "RL-421"}}]
        preview = self.catalog.preview(PREVIEWER, {"revision": staged, "examples": examples})
        slip = {"revision": staged, "expected_generation": generation,
                "expected_high_water": preview["high_water"], "expected_checksum": preview["checksum"],
                "expected_preview_checksum": preview["preview_checksum"],
                "require_match": True, "examples": examples}
        released = self.edit("publish", slip, "release")
        self.assertGreater(released["generation"], generation)
        self.assertEqual((released["total"], released["matched"]), (4, 4))
        adopted = next(row for row in released["garments"] if row["tag"] == "G-4")
        self.assertEqual(adopted["source"], "display")
        self.assertEqual(self.edit("publish", slip, "release"), released)
        self.assertEqual(len([item for item in self.catalog.info(PREVIEWER)["releases"]
                              if item["generation"] > generation]), 1)
