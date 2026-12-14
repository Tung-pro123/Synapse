import unittest

from services.ai_engine.community_policy import community_response_route


class CommunityResponsePolicyTests(unittest.TestCase):
    def test_absa_labels_drive_lookup_for_the_same_text(self):
        text = "Phim hay nhưng app cứ đứng hình. Tập 1 chiếu lúc mấy giờ?"
        opinion = {"status": "labeled", "intents": ["opinion"]}
        schedule = {"status": "labeled", "intents": ["opinion", "schedule_question"]}
        self.assertEqual(community_response_route(text, opinion), "skip")
        self.assertEqual(community_response_route(text, schedule), "lookup")
        self.assertEqual(community_response_route(text, {"status": "uncertain"}), "review")

    def test_moderation_and_privacy_take_priority(self):
        schedule = {"status": "labeled", "intents": ["schedule_question"]}
        self.assertEqual(community_response_route("Tập 1 khi nào chiếu?", schedule, is_spoiler=True), "skip")
        self.assertEqual(community_response_route("Tập 1 khi nào chiếu?", schedule, moderation_status="removed"), "skip")
        self.assertEqual(community_response_route("Tập 1 khi nào chiếu? Mình bị trừ tiền hai lần.", schedule), "handoff")
